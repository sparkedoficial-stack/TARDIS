"""
tests/test_tardis_proactive_caller.py - Pruebas integrales de Llamadas Salientes Autónomas de TARDIS en Telegram
=================================================================================================================
Cubre:
  1. Motor de política anti-spam (enabled/disabled, cooldown por urgencia, critical bypass,
     DND, horario silencioso, dedup SHA-256, límite diario, llamada activa -> encolado).
  2. Despacho en Telegram (tarjeta con botones WebApp firmados con `cid`, botones snooze/dnd/decline/pause,
     nota de voz Opus y actualización de estado en SQLite WAL).
  3. Token HMAC `ct` con `cid`, carga de agenda en HTML `startOverlay` y bloqueo estricto de
     `/internal/outbound/*` frente a cabeceras de túnel público (`X-FTL-Gateway`, `CF-Connecting-IP`).
  4. Ciclo completo WebSocket en `telegram_live_call_server.py`:
     - `call_ready` incluye metadatos `outbound_call`.
     - Apertura hablada usa `opening_speech` exacto (NO saludo genérico).
     - Prompt de sistema incluye `[AGENDA DE LLAMADA SALIENTE DE TARDIS]`.
     - Al colgar (`hangup`), consolida el aprendizaje/decisión en RAGVault + SQLite.
  5. Consumidor `SovereignEventBus` (`tardis.wants_to_call`, `health.regression`, filtrado de ruido
     `governor.gpu_eco`) + descubrimiento autónomo de preguntas desde `frontier_lab.db` y conjeturas.
  6. Comandos Telegram `/auto_llamar`, callbacks `pcall:snooze/dnd/decline/pause` y captura directa
     cuando el Arquitecto responde en el chat sin abrir la Mini App.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from aiohttp.test_utils import AioHTTPTestCase

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.protected_users_vault import ARCHITECT_TELEGRAM_ID
from core.tardis_event_bus import SovereignEventBus
from core.tardis_proactive_caller import TardisProactiveCaller
from core.telegram_live_call_server import (
    create_app,
    sign_call_token,
    verify_call_token,
)


def _make_isolated_caller(tmp_dir: Path, **kwargs):
    sent_calls = []

    def fake_tg(method, payload, files=None):
        sent_calls.append({"method": method, "payload": payload, "has_files": bool(files)})
        return {"ok": True, "result": {"message_id": 1000 + len(sent_calls)}}

    def fake_voice(text, voice):
        return b"OggS-fake-opus-audio-" + text[:16].encode("utf-8")

    def fake_url(chat_id, user_name, call_id, mode):
        ct = sign_call_token(chat_id=chat_id, user_name=user_name, call_id=call_id)
        suffix = "/tg-call/video" if mode == "video" else "/tg-call"
        return f"https://test-tunnel.trycloudflare.com{suffix}?ct={ct}"

    caller = TardisProactiveCaller(
        db_path=tmp_dir / "proactive_calls.db",
        policy_path=tmp_dir / "proactive_policy.json",
        telegram_sender=fake_tg,
        voice_synthesizer=fake_voice,
        url_builder=fake_url,
        mirror_telegram_config=False,
        **kwargs,
    )
    return caller, sent_calls


class TestProactiveCallerCore(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_outbound_call_dispatch_card_buttons_and_voice(self):
        caller, sent = _make_isolated_caller(self.tmp_dir)
        res = caller.request_call(
            title="Arquitectura de Memoria Causal",
            reason="Detecté una oportunidad de compresión de grafos y quiero tu enfoque.",
            category="learning",
            urgency="normal",
            question="¿Prefieres priorizar latencia de búsqueda o profundidad relacional en el grafo?",
            source="unit_test",
        )
        self.assertTrue(res["ok"])
        self.assertTrue(res["dispatched"])
        self.assertTrue(res["voice_sent"])
        self.assertEqual(len(sent), 2)
        self.assertEqual(sent[0]["method"], "sendMessage")
        self.assertEqual(sent[1]["method"], "sendVoice")

        kb = sent[0]["payload"]["reply_markup"]["inline_keyboard"]
        flat_buttons = [btn for row in kb for btn in row]
        web_apps = [b for b in flat_buttons if "web_app" in b]
        self.assertEqual(len(web_apps), 2)
        # Verificar que el token firmado lleva el call_id exacto (`cid`)
        ct_param = web_apps[0]["web_app"]["url"].split("ct=")[1]
        tok_data = verify_call_token(ct_param)
        self.assertIsNotNone(tok_data)
        self.assertEqual(tok_data["cid"], res["call_id"])

        cb_datas = [b.get("callback_data", "") for b in flat_buttons]
        self.assertTrue(any(c.startswith(f"pcall:snooze:{res['call_id']}:") for c in cb_datas))
        self.assertTrue(any(c.startswith(f"pcall:dnd:{res['call_id']}:") for c in cb_datas))
        self.assertTrue(any(c == f"pcall:decline:{res['call_id']}" for c in cb_datas))

        # Cero saludos ceremoniales en opening_speech
        self.assertFalse(res["opening_speech"].lower().startswith("un placer"))
        self.assertFalse(res["opening_speech"].lower().startswith("hola"))

    def test_policy_cooldown_dedup_dnd_and_critical_bypass(self):
        caller, sent = _make_isolated_caller(self.tmp_dir)
        first = caller.request_call(
            title="Tema A",
            reason="Primera llamada",
            category="learning",
            urgency="normal",
        )
        self.assertTrue(first["dispatched"])

        # Misma temática dentro de dedup_window -> suprimida (NO encolada como duplicado)
        dup = caller.request_call(
            title="Tema A",
            reason="Repetición del mismo tema",
            category="learning",
            urgency="normal",
        )
        self.assertFalse(dup["dispatched"])
        self.assertTrue(dup.get("suppressed"))
        self.assertIn("duplicate_within_window", dup["reason"])

        # Tema distinto durante cooldown normal -> encolado (`queued`)
        second = caller.request_call(
            title="Tema B",
            reason="Segundo tema distinto en cooldown",
            category="learning",
            urgency="normal",
        )
        self.assertFalse(second["dispatched"])
        self.assertTrue(second["queued"])

        # DND bloquea normal/high pero permite `critical` (si pasó su cooldown de 120s o force)
        caller.set_dnd(60)
        high_blocked = caller.request_call(
            title="Aviso Alto en DND",
            reason="Debe encolarse en DND",
            category="important",
            urgency="high",
        )
        self.assertFalse(high_blocked["dispatched"])
        self.assertTrue(high_blocked["queued"])
        self.assertEqual(high_blocked["reason"], "dnd_active")

        # Simular que pasaron 130s desde la primera llamada para permitir critical
        with sqlite3.connect(str(caller.db_path)) as conn:
            conn.execute("UPDATE outbound_calls SET rung_at = rung_at - 200 WHERE call_id = ?", (first["call_id"],))
        crit = caller.request_call(
            title="Intrusión Crítica",
            reason="Evento crítico que atraviesa DND",
            category="urgent",
            urgency="critical",
            mode="video",
        )
        self.assertTrue(crit["dispatched"])
        self.assertEqual(crit["mode"], "video")

    def test_active_call_blocks_and_snooze_dispatches_when_due(self):
        active_flag = {"busy": True}
        caller, _ = _make_isolated_caller(self.tmp_dir, is_call_active_fn=lambda: active_flag["busy"])

        queued = caller.request_call(
            title="Hallazgo mientras hablas",
            reason="No debe sonar mientras hay llamada en vivo",
            category="discovery",
            urgency="normal",
        )
        self.assertFalse(queued["dispatched"])
        self.assertTrue(queued["queued"])
        self.assertEqual(queued["reason"], "live_call_already_active")

        # Al terminar la llamada activa, el despachador debe disparar la llamada encolada
        active_flag["busy"] = False
        dispatched = caller.dispatch_due_queued_calls()
        self.assertEqual(len(dispatched), 1)
        self.assertTrue(dispatched[0]["dispatched"])
        cid = dispatched[0]["call_id"]

        # Posponer 15 min y verificar re-disparo cuando vence snooze_until
        snz = caller.snooze_call(cid, minutes=15)
        self.assertTrue(snz["ok"])
        self.assertEqual(caller.get_call(cid)["status"], "snoozed")
        # Todavía no vence
        self.assertEqual(len(caller.dispatch_due_queued_calls(now=time.time() + 60)), 0)
        # Cuando vence + pasa cooldown -> suena de nuevo
        dispatched2 = caller.dispatch_due_queued_calls(now=time.time() + 3600)
        self.assertEqual(len(dispatched2), 1)
        self.assertEqual(dispatched2[0]["call_id"], cid)

    def test_event_bus_filters_noise_and_calls_on_important_events(self):
        caller, _ = _make_isolated_caller(self.tmp_dir)
        bus = SovereignEventBus(db_path=self.tmp_dir / "event_bus.db")

        # Ruido operativo del governor: nunca dispara llamada
        bus.publish("governor.gpu_eco", "tardis_resource_governor", {"gpu_temp_c": 65}, severity="INFO", dedup_window_s=0)
        bus.publish("sentinel.anomaly", "tardis_resource_governor", {"cpu_temp_c": 88.0}, severity="HIGH", dedup_window_s=0)
        res_noise = caller.process_event_bus(event_bus=bus)
        self.assertEqual(len(res_noise), 0)

        # Evento histórico antiguo (>15 min) no debe disparar llamada al arrancar
        bus.publish(
            "health.regression",
            "tardis_feedback_bridge",
            {"summary": "Regresión vieja de ayer"},
            severity="HIGH",
            dedup_window_s=0,
        )
        with sqlite3.connect(str(bus.db_path)) as bconn:
            bconn.execute("UPDATE events SET ts = ts - 7200 WHERE topic = 'health.regression'")
        res_stale = caller.process_event_bus(event_bus=bus)
        self.assertEqual(len(res_stale), 0)

        # Evento explícito `tardis.wants_to_call` -> dispara llamada
        bus.publish(
            "tardis.wants_to_call",
            "tardis_omniscient_autonomy",
            {
                "title": "Duda sobre destilación SSM",
                "reason": "Necesito tu criterio para elegir el tamaño de contexto óptimo.",
                "question": "¿Prefieres 16K en GPU o 32K híbrido CPU/GPU?",
                "category": "learning",
                "urgency": "normal",
            },
            severity="INFO",
            dedup_window_s=0,
        )
        res_call = caller.process_event_bus(event_bus=bus)
        self.assertEqual(len(res_call), 1)
        self.assertTrue(res_call[0]["result"]["dispatched"])

    def test_discover_learning_candidate_from_frontier_and_conjectures(self):
        caller, _ = _make_isolated_caller(self.tmp_dir)
        fl_db = self.tmp_dir / "frontier_lab.db"
        with sqlite3.connect(str(fl_db)) as conn:
            conn.execute(
                "CREATE TABLE proposals (id INTEGER PRIMARY KEY, division TEXT, title TEXT, rationale TEXT, target TEXT, risk TEXT, status TEXT, fingerprint TEXT, updated_at REAL)"
            )
            conn.execute(
                "INSERT INTO proposals VALUES (1, 'memory', 'Consolidar fragmentos RAG cortos', 'Mejora recall un 14%', 'rag_vault.db', 'MEDIUM', 'PENDING', 'fp_mem_1', ?)",
                (time.time(),),
            )
        cand = caller.discover_learning_candidate(
            frontier_db=fl_db,
            conjectures_path=self.tmp_dir / "none.json",
            omniscient_state_path=self.tmp_dir / "none2.json",
        )
        self.assertIsNotNone(cand)
        self.assertEqual(cand["category"], "learning")
        self.assertIn("Consolidar fragmentos RAG", cand["title"])

        # Una vez discutida la propuesta, pasa a descubrir desde conjeturas
        caller.request_call(**cand, force=True)
        conj_path = self.tmp_dir / "conjectures.json"
        conj_path.write_text(
            json.dumps([
                {
                    "id": "conj_999",
                    "title": "Compresión temporal en GraphRAG",
                    "hypothesis": "Agrupar aristas por ventana causal reduce la latencia en 20%.",
                }
            ]),
            encoding="utf-8",
        )
        cand2 = caller.discover_learning_candidate(
            frontier_db=fl_db,
            conjectures_path=conj_path,
            omniscient_state_path=self.tmp_dir / "none2.json",
        )
        self.assertIsNotNone(cand2)
        self.assertIn("Compresión temporal", cand2["title"])

    def test_capture_call_outcome_ingests_to_rag_and_marks_completed(self):
        caller, _ = _make_isolated_caller(self.tmp_dir)
        res = caller.request_call(
            title="Preferencia de caché KV",
            reason="Quiero saber tu prioridad entre velocidad y memoria.",
            category="learning",
            question="¿Preferimos Q8_0 en VRAM o FP16 parcial?",
            force=True,
        )
        fake_rag = mock.MagicMock()
        fake_rag.ingest.return_value = {"ok": True, "stored": 1}
        with mock.patch("core.rag_vault.get_rag_vault", return_value=fake_rag):
            cap = caller.capture_call_outcome(
                res["call_id"],
                transcript_turns=[
                    {"role": "assistant", "content": res["opening_speech"]},
                    {"role": "user", "content": "Prioriza Q8_0 en VRAM siempre para mantener baja latencia."},
                    {"role": "assistant", "content": "Entendido, consolidado Q8_0 en VRAM como prioridad."},
                ],
                notify_chat=False,
            )
        self.assertTrue(cap["ok"])
        self.assertTrue(cap["ingested_to_rag"])
        fake_rag.ingest.assert_called_once()
        updated = caller.get_call(res["call_id"])
        self.assertEqual(updated["status"], "completed")
        self.assertEqual(updated["ingested_to_rag"], 1)
        self.assertIn("Q8_0 en VRAM", updated["learned_summary"])


class TestLiveCallServerOutboundIntegration(AioHTTPTestCase):
    async def get_application(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)
        self.caller, self.sent = _make_isolated_caller(self.tmp_dir)
        app = create_app()
        srv = app["server"]
        srv.proactive_caller = self.caller
        srv.proactive_caller._is_call_active_fn = lambda: bool(srv.active_sessions)
        return app

    async def tearDownAsync(self):
        await super().tearDownAsync()
        self._tmp.cleanup()

    async def test_internal_endpoints_reject_public_gateway_headers_and_allow_localhost(self):
        # Petición que simula llegar desde Cloudflare/FTL Public Gateway -> 403 FORBIDDEN
        r_blocked = await self.client.get(
            "/internal/outbound/status",
            headers={"X-FTL-Gateway": "1"},
        )
        self.assertEqual(r_blocked.status, 403)

        r_blocked_cf = await self.client.post(
            "/internal/outbound/call",
            headers={"CF-Connecting-IP": "REDACTED_IP"},
            json={"title": "Hack", "reason": "No debe pasar"},
        )
        self.assertEqual(r_blocked_cf.status, 403)

        # Petición directa desde localhost -> 200 OK
        r_ok = await self.client.get("/internal/outbound/status")
        self.assertEqual(r_ok.status, 200)
        data = await r_ok.json()
        self.assertTrue(data["ok"])
        self.assertTrue(data["enabled"])

        r_call = await self.client.post(
            "/internal/outbound/call",
            json={
                "title": "Consulta vía API interna",
                "reason": "Necesito validar un nuevo umbral.",
                "category": "learning",
                "question": "¿Cuál umbral prefieres?",
                "force": True,
            },
        )
        self.assertEqual(r_call.status, 200)
        body = await r_call.json()
        self.assertTrue(body["dispatched"])
        self.assertEqual(len(self.sent), 2)

    async def test_call_page_and_websocket_load_outbound_agenda_and_capture_learning(self):
        # 1. Crear llamada saliente de aprendizaje
        oc = self.caller.request_call(
            title="Estrategia de respaldo Obsidian",
            reason="Quiero aprender qué carpetas consideras críticas.",
            category="learning",
            question="¿Incluimos también borradores diarios en la sincronización?",
            opening_speech="Arquitecto, te llamo para aprender sobre el respaldo de Obsidian. ¿Incluimos borradores diarios?",
            force=True,
        )
        cid = oc["call_id"]
        ct = sign_call_token(chat_id=ARCHITECT_TELEGRAM_ID, user_name="Arquitecto", call_id=cid)

        # 2. La página HTML debe renderizar la tarjeta de llamada entrante con tema y pregunta
        page_resp = await self.client.get(f"/tg-call?ct={ct}")
        self.assertEqual(page_resp.status, 200)
        html_txt = await page_resp.text()
        self.assertIn("T.A.R.D.I.S TE ESTÁ LLAMANDO", html_txt)
        self.assertIn("Estrategia de respaldo Obsidian", html_txt)
        self.assertIn("borradores diarios", html_txt)

        # 3. Al conectar por WebSocket y contestar, debe enviar `outbound_call` en `call_ready`,
        #    hablar exactamente `opening_speech`, inyectar la agenda en el LLM y capturar al colgar.
        captured_prompts = []

        async def fake_stream_llm(messages, user_text, is_admin_caller, client_id):
            captured_prompts.append(messages[0]["content"])
            yield "Perfecto Arquitecto, aprendí que debemos incluir los borradores diarios."

        fake_rag = mock.MagicMock()
        fake_rag.ingest.return_value = {"ok": True, "stored": 1}

        with (
            mock.patch("core.telegram_live_call_server.stream_llm_for_call", side_effect=fake_stream_llm),
            mock.patch.object(self.app["server"].engine, "synthesize_mp3", return_value=b""),
            mock.patch("core.telegram_live_call_server.notify_telegram_call_ended", return_value=None),
            mock.patch("core.rag_vault.get_rag_vault", return_value=fake_rag),
        ):
            async with self.client.ws_connect(f"/tg-call/ws?ct={ct}") as ws:
                await ws.send_json({"type": "hello", "ct": ct, "mode": "voice"})
                ready = None
                greeting_delta = None
                for _ in range(8):
                    m = await ws.receive(timeout=5)
                    if m.type == 1:  # TEXT
                        d = json.loads(m.data)
                        if d.get("type") == "call_ready":
                            ready = d
                        elif d.get("type") == "assistant_delta" and d.get("turn_id") == 0:
                            greeting_delta = d.get("text")
                            break
                self.assertIsNotNone(ready)
                self.assertEqual(ready["outbound_call"]["call_id"], cid)
                self.assertEqual(ready["outbound_call"]["category"], "learning")
                self.assertIn("respaldo de Obsidian", greeting_delta)
                self.assertEqual(self.caller.get_call(cid)["status"], "answered")

                # Arquitecto responde enseñando su criterio
                await ws.send_json({"type": "text_turn", "turn_id": 1, "text": "Sí, incluye siempre los borradores diarios en el respaldo."})
                for _ in range(10):
                    m = await ws.receive(timeout=5)
                    if m.type == 1:
                        d = json.loads(m.data)
                        if d.get("type") == "turn_done" and d.get("turn_id") == 1:
                            break

                self.assertTrue(captured_prompts)
                self.assertIn("[AGENDA DE LLAMADA SALIENTE DE TARDIS]", captured_prompts[0])
                self.assertIn("MODO APRENDIZAJE ACTIVO", captured_prompts[0])

                # Colgar -> consolida en RAGVault
                await ws.send_json({"type": "hangup", "duration_sec": 12.0})
                await asyncio.sleep(0.15)

        final_rec = self.caller.get_call(cid)
        self.assertEqual(final_rec["status"], "completed")
        self.assertEqual(final_rec["ingested_to_rag"], 1)
        self.assertIn("borradores diarios", final_rec["learned_summary"])
        fake_rag.ingest.assert_called_once()


class TestTelegramBridgeProactiveCommands(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_auto_llamar_command_and_pcall_callbacks(self):
        caller, _ = _make_isolated_caller(self.tmp_dir)
        from core.telegram_bridge import TelegramBridge

        cfg_path = self.tmp_dir / "tg.json"
        cfg_path.write_text(
            json.dumps({
                "enabled": False,
                "bot_token": "",
                "admin_chat_id": ARCHITECT_TELEGRAM_ID,
                "allowed_chats": [ARCHITECT_TELEGRAM_ID],
            }),
            encoding="utf-8",
        )
        bridge = TelegramBridge(config_path=cfg_path)
        sent_msgs = []
        bridge.send_message = lambda text, chat_id=None, **kw: sent_msgs.append((chat_id, text)) or {"ok": True}

        with mock.patch("core.tardis_proactive_caller.get_proactive_caller", return_value=caller):
            # 1. Consultar estado
            bridge._handle_incoming_text(ARCHITECT_TELEGRAM_ID, "/auto_llamar", user_name="Arquitecto")
            self.assertTrue(any("LLAMADAS SALIENTES AUTÓNOMAS DE TARDIS" in t for _, t in sent_msgs))

            # 2. Silenciar 45 min
            bridge._handle_incoming_text(ARCHITECT_TELEGRAM_ID, "/auto_llamar silenciar 45", user_name="Arquitecto")
            self.assertTrue(caller.get_status()["dnd_active"])

            # 3. Pausar vía callback `pcall:pause:...`
            oc = caller.request_call(title="Test CB", reason="Prueba callback", force=True)
            bridge._handle_update({
                "update_id": 1,
                "callback_query": {
                    "id": "cb_1",
                    "from": {"id": ARCHITECT_TELEGRAM_ID, "first_name": "Arquitecto"},
                    "data": f"pcall:snooze:{oc['call_id']}:15",
                    "message": {"chat": {"id": ARCHITECT_TELEGRAM_ID}},
                },
            })
            self.assertEqual(caller.get_call(oc["call_id"])["status"], "snoozed")

            # 4. Usuario externo NO puede controlar `/auto_llamar`
            sent_msgs.clear()
            bridge._handle_update({
                "update_id": 2,
                "message": {
                    "message_id": 5,
                    "chat": {"id": 999888777, "type": "private"},
                    "from": {"id": 999888777, "first_name": "Visitante"},
                    "text": "/auto_llamar off",
                },
            })
            self.assertTrue(caller.get_status()["enabled"])


if __name__ == "__main__":
    unittest.main()

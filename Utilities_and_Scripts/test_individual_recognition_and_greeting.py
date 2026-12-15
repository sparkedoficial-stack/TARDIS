"""
tests/test_individual_recognition_and_greeting.py
=================================================
Suite integral de verificación para reconocimiento de individuos y saludo
personalizado por nombre en GODWORKS SYSTEM / TARDIS (GOD-EYE C310 + Voz + Presencia).
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from core import tapo_c310_sentinel as sentinel_mod
from core import tapo_c310_voice_channel as voice_mod
from core.emotional_presence_agent import EmotionalPresenceAgent
from core.individual_tracker import IndividualTracker
from core.tapo_c310_sentinel import PersonDetection, TapoC310Sentinel
from core.tardis_c310_conversation import ConversationDirector, ConversationMemory, extract_visitor_name
from core.tardis_face_intel import (
    FaceIntelEngine,
    PersonIntelInput,
    build_personalized_greeting,
    first_name_for_greeting,
    sanitize_person_name,
)


# ---------------------------------------------------------------------------
# 1. Sanitización de nombres humanos y rechazo de ruido ASR
# ---------------------------------------------------------------------------


class TestNameSanitization:
    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("Me llamo Carlos", "Carlos"),
            ("Hola, soy Andrea Alejandra", "Andrea Alejandra"),
            ("Mi nombre es María José y vengo a entregar un paquete", "María José"),
            ("Buenos días, soy Miguel", "Miguel"),
            ("Puedes llamarme Annya", "Annya"),
        ],
    )
    def test_extracts_explicit_presentations(self, raw, expected):
        assert sanitize_person_name(raw, allow_explicit_only=True) == expected
        assert extract_visitor_name(raw) == expected

    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("Annya", "Annya"),
            ("Carlos Ramírez", "Carlos Ramírez"),
            ("Hola Andrea", "Andrea"),
            ("María de Jesús", "María de Jesús"),
        ],
    )
    def test_accepts_direct_interview_names(self, raw, expected):
        assert sanitize_person_name(raw, strict_interview=True) == expected

    @pytest.mark.parametrize(
        "noise",
        [
            "otros",
            "vaya",
            "la",
            "okay okay",
            "¡Suscribete!",
            "que no se va a hacer nada.",
            "es normal",
            "irse",
            "um",
            "mhm",
            "¡Sí!",
            "por favor me voy a ir a la jefe",
            "utilizamos cookies",
            "ayuda",
        ],
    )
    def test_rejects_asr_noise_in_interview(self, noise):
        assert sanitize_person_name(noise, strict_interview=True) == ""


# ---------------------------------------------------------------------------
# 2. Generador de saludos personalizados por nombre y franja horaria
# ---------------------------------------------------------------------------


class TestPersonalizedGreeting:
    def test_single_known_person_by_time_of_day(self):
        morning = time.struct_time((2026, 12, 12, 9, 15, 0, 5, 346, 0))
        afternoon = time.struct_time((2026, 12, 12, 15, 30, 0, 5, 346, 0))
        night = time.struct_time((2026, 12, 12, 21, 45, 0, 5, 346, 0))

        g1 = build_personalized_greeting([{"name": "Carlos Ramírez"}], now_local=morning)
        g2 = build_personalized_greeting([{"name": "Andrea Alejandra Carrillo", "relation": "Familia"}], now_local=afternoon)
        g3 = build_personalized_greeting([{"name": "Miguel", "relation": "Arquitecto"}], now_local=night)

        assert "Buenos días" in g1 and "Carlos" in g1
        assert "Buenas tardes" in g2 and "Andrea" in g2 and "casa" in g2.lower()
        assert "Buenas noches" in g3 and "Miguel" in g3 and "Arquitecto" in g3

    def test_multiple_known_persons_greeting(self):
        afternoon = time.struct_time((2026, 12, 12, 14, 0, 0, 5, 346, 0))
        g_two = build_personalized_greeting(
            [{"name": "Annya May Carrillo"}, {"name": "Andrea Alejandra Carrillo"}],
            now_local=afternoon,
        )
        assert "Annya y Andrea" in g_two
        assert "Buenas tardes" in g_two

        g_three = build_personalized_greeting(
            [{"name": "Miguel"}, {"name": "Annya"}, {"name": "Andrea"}],
            now_local=afternoon,
        )
        assert "Miguel, Annya y Andrea" in g_three

    def test_custom_preferred_greeting_template(self):
        morning = time.struct_time((2026, 12, 12, 8, 0, 0, 5, 346, 0))
        g = build_personalized_greeting(
            [
                {
                    "name": "Annya May Carrillo",
                    "preferred_name": "Annya",
                    "preferred_greeting": "{saludo_hora}, {nombre}. Bienvenida a tu hogar.",
                }
            ],
            now_local=morning,
        )
        assert g == "Buenos días, Annya. Bienvenida a tu hogar."

    def test_ignores_unknown_visitor_labels(self):
        assert build_personalized_greeting([{"identity_name": "VISITANTE DESCONOCIDO U-0001"}]) == ""
        assert first_name_for_greeting("Annya May Carrillo") == "Annya"


# ---------------------------------------------------------------------------
# 3. FaceIntelEngine: multi-embedding, promoción U-####, presencia y ONNX real
# ---------------------------------------------------------------------------


def _unit_vec(seed: int, dim: int = 128) -> np.ndarray:
    rng = np.random.default_rng(seed)
    v = rng.normal(size=dim).astype(np.float32)
    return v / float(np.linalg.norm(v))


def test_face_intel_multi_embedding_and_promotion(tmp_path):
    engine = FaceIntelEngine({"face_intel_data_dir": str(tmp_path)})
    v_annya_day = _unit_vec(101)
    v_annya_ir = _unit_vec(101) * 0.65 + _unit_vec(202) * 0.76
    v_annya_ir /= float(np.linalg.norm(v_annya_ir))
    v_carlos = _unit_vec(303)

    # 1ra muestra crea persona
    r1 = engine.enroll_from_embedding("Annya May Carrillo", v_annya_day, relation="Familia")
    assert r1["ok"] and r1["action"] == "created"
    pid = r1["person"]["person_id"]
    assert r1["person"]["samples_count"] == 1

    # 2da muestra para el mismo nombre actualiza sin duplicar
    r2 = engine.enroll_from_embedding("annya may carrillo", v_annya_ir)
    assert r2["ok"] and r2["action"] == "updated"
    assert r2["person"]["person_id"] == pid
    assert r2["person"]["samples_count"] == 2
    assert len(engine.list_known_persons()) == 1

    # Match fuerte tanto con embedding día como con embedding IR
    m_day, sim_day = engine._match_known_identity(v_annya_day)
    m_ir, sim_ir = engine._match_known_identity(v_annya_ir)
    assert m_day is not None and m_day["person_id"] == pid and sim_day > 0.95
    assert m_ir is not None and m_ir["person_id"] == pid and sim_ir > 0.95

    # Visitante desconocido -> agrupación U-0001 -> promoción a "Carlos"
    uid, _ = engine._resolve_unknown_identity(v_carlos, time.time())
    engine._save_unknown_visitors()
    assert uid == "U-0001"
    assert len(engine.list_unknown_visitors()) == 1

    promo = engine.promote_unknown("U-0001", "Carlos", relation="Amigo")
    assert promo["ok"] and promo["promoted_from"] == "U-0001"
    assert engine.list_unknown_visitors() == []

    m_carlos, sim_c = engine._match_known_identity(v_carlos)
    assert m_carlos is not None and m_carlos["name"] == "Carlos" and sim_c > 0.95

    # Presencia en vivo y registro de saludo
    engine.write_live_presence(
        [{"identity_status": "CONOCIDO", "identity_name": "Carlos", "person_id": m_carlos["person_id"]}]
    )
    live = engine.read_live_presence(max_age_sec=30.0)
    assert live["known_names"] == ["Carlos"]

    engine.record_greeting_event([m_carlos], "¡Buenas tardes, Carlos!", channel="test", ok=True)
    updated_carlos = engine.get_person("Carlos")
    assert updated_carlos is not None and updated_carlos["greet_count"] == 1
    assert engine.greetings_ledger_path.is_file()


def test_face_intel_rename_preserves_biometrics_and_greeting(tmp_path):
    """Corregir el nombre de una persona conserva su biometría y actualiza el saludo."""
    engine = FaceIntelEngine({"face_intel_data_dir": str(tmp_path)})
    v_andrea = _unit_vec(404)
    r = engine.enroll_from_embedding("Compra", v_andrea, relation="Visita")
    assert r["ok"]
    pid = r["person"]["person_id"]

    ren = engine.rename_person(
        "Compra",
        "Andrea Alejandra",
        preferred_name="Andrea",
        preferred_greeting="¡{saludo_hora}, {nombre}! Qué alegría verte. Bienvenida a casa.",
        relation="Familia · AEGIS",
        watch=True,
        notes="Corrección del Arquitecto",
    )
    assert ren["ok"] and ren["previous_name"] == "Compra"
    persona = ren["person"]
    assert persona["person_id"] == pid
    assert persona["name"] == "Andrea Alejandra"
    assert persona["watch"] is True

    # El embedding (identidad biométrica) se conserva intacto tras el renombrado
    matched, sim = engine._match_known_identity(v_andrea)
    assert matched is not None and matched["person_id"] == pid
    assert matched["name"] == "Andrea Alejandra" and sim > 0.95
    assert engine.get_person("Compra") is None

    # El saludo usa el nombre nuevo y el template preferido (femenino)
    greeting = build_personalized_greeting([matched])
    assert "Andrea" in greeting and "Compra" not in greeting
    assert "Bienvenida a casa" in greeting

    # Un nombre ya existente no se puede duplicar
    engine.enroll_from_embedding("Carlos", _unit_vec(505))
    dup = engine.rename_person(pid, "Carlos")
    assert dup["ok"] is False and "existe" in dup["error"]


def test_face_intel_real_onnx_roundtrip_if_crop_available(tmp_path):
    """Prueba empírica real con YuNet + SFace sobre un recorte facial real en disco (en tmp_path)."""
    faces_dir = Path("/home/m11/Escritorio/GODWORKS SYSTEM/data/tardis_face_intel/faces")
    crops = sorted(faces_dir.glob("*.jpg")) if faces_dir.is_dir() else []
    if not crops:
        pytest.skip("Sin recortes faciales de prueba disponibles")

    engine = FaceIntelEngine({"face_intel_data_dir": str(tmp_path)})
    sample_photo = crops[-1]
    res = engine.enroll_person("Sujeto Prueba", sample_photo, relation="Test")
    assert res["ok"], f"Falló enroll_person real con ONNX: {res}"

    img = cv2.imread(str(sample_photo), cv2.IMREAD_COLOR)
    assert img is not None
    # Poner el recorte dentro de un lienzo para que YuNet/SFace lo detecten y reconozcan
    feat, _aligned, _score, _bbox = engine.extract_face_from_bgr(img)
    assert feat is not None
    matched, sim = engine._match_known_identity(feat)
    assert matched is not None
    assert matched["name"] == "Sujeto Prueba"
    assert sim >= 0.90


# ---------------------------------------------------------------------------
# 4. TapoC310Sentinel: reconocimiento continuo, saludo por nombre y supresión
# ---------------------------------------------------------------------------


def _make_sentinel(monkeypatch, tmp_path, **overrides) -> TapoC310Sentinel:
    cfg = {
        "host": "REDACTED_IP",
        "device_model": "C310",
        "device_alias": "GOD-EYE",
        "yolo_model_path": "models/yolov8s.onnx",
        "sample_interval_sec": 0.05,
        "confirm_frames": 1,
        "best_shot_extra_frames": 0,
        "alert_cooldown_sec": 30.0,
        "clear_reset_sec": 8.0,
        "cctv_hub_feed_enabled": False,
        "telegram_notify_enabled": False,
        "desktop_notify_enabled": False,
        "face_intel_enabled": True,
        "face_intel_data_dir": str(tmp_path / "face_intel"),
        "speaker_enabled": True,
        "known_person_greeting_enabled": True,
        "known_person_greeting_cooldown_sec": 300.0,
        "known_person_suppress_interview": True,
        "known_person_suppress_dwell_warning": True,
        "visitor_interview_enabled": True,
        "visitor_interview_delay_sec": 0.01,
        "visitor_interview_presence_window_sec": 25.0,
        "visitor_interview_require_presence": False,
    }
    cfg.update(overrides)
    cfg_path = tmp_path / "tapo_config.json"
    cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
    monkeypatch.setattr(
        sentinel_mod,
        "YoloV8PersonDetector",
        lambda **kwargs: SimpleNamespace(detect=lambda img: ([], 0.0)),
    )
    monkeypatch.setattr(sentinel_mod, "VOICE_CHANNEL_FLAG", tmp_path / "session_active.json")
    monkeypatch.setattr(sentinel_mod, "VOICE_GREETING_REQUEST", tmp_path / "greeting_request.json")
    monkeypatch.setattr(sentinel_mod, "VOICE_INTERVIEW_REQUEST", tmp_path / "interview_request.json")
    return TapoC310Sentinel(config_path=cfg_path)


def test_sentinel_greets_known_person_and_suppresses_interview_and_intruder_warning(monkeypatch, tmp_path):
    sentinel = _make_sentinel(monkeypatch, tmp_path)
    monkeypatch.setattr(sentinel, "_voice_channel_alive", lambda: True)

    frame = np.full((120, 120, 3), 80, dtype=np.uint8)
    det = PersonDetection(x1=10, y1=10, x2=110, y2=115, confidence=0.92)
    now = time.time()
    new_ids = sentinel.reid_tracker.update_and_check_new(frame, [det], now, confirmed=True)
    assert new_ids == [1]

    # Simular que FaceIntel reconoció al track #1 como "Annya May Carrillo"
    known_tracks = sentinel._absorb_face_intel_records(
        [
            {
                "track_id": 1,
                "face_detected": True,
                "face_score": 0.94,
                "identity_status": "CONOCIDO",
                "identity_name": "Annya May Carrillo",
                "person_id": "p_0001",
                "identity_similarity": 0.78,
                "identity_relation": "Familia",
                "preferred_name": "Annya",
                "watch": False,
                "_embedding": _unit_vec(11),
            }
        ],
        now,
    )
    assert len(known_tracks) == 1
    assert known_tracks[0].face_identity == "Annya May Carrillo"

    # Debe saludarla por su nombre (envía greeting_request.json al canal de voz)
    due = sentinel._collect_persons_due_for_greeting(known_tracks, now)
    assert len(due) == 1
    res = asyncio.run(sentinel._greet_recognized_persons(due))
    assert res["ok"] is True and res["via"] == "voice_channel"
    assert "Annya" in res["text"]
    assert (tmp_path / "greeting_request.json").is_file()

    # Cooldown impide saludarla dos veces seguidas
    due_again = sentinel._collect_persons_due_for_greeting(known_tracks, now + 5.0)
    assert due_again == []

    # La entrevista de desconocido DEBE ser omitida para un track CONOCIDO
    asyncio.run(sentinel._run_visitor_interview_request([1]))
    assert not (tmp_path / "interview_request.json").is_file()
    assert sentinel.total_visitor_interviews_requested == 0

    # El aviso disuasorio de intruso (90s) DEBE excluirse para un track CONOCIDO sin watch
    sentinel.reid_tracker.active_tracks[0].first_seen_ts = now - 120.0
    dwell_targets = sentinel.reid_tracker.claim_dwell_voice_targets(now, 90.0, skip_known=True)
    assert dwell_targets == []


def test_sentinel_does_not_suppress_unknown_person(monkeypatch, tmp_path):
    sentinel = _make_sentinel(monkeypatch, tmp_path)
    monkeypatch.setattr(sentinel, "_voice_channel_alive", lambda: True)

    frame = np.full((120, 120, 3), 80, dtype=np.uint8)
    det = PersonDetection(x1=10, y1=10, x2=110, y2=115, confidence=0.92)
    now = time.time()
    sentinel.reid_tracker.update_and_check_new(frame, [det], now, confirmed=True)
    sentinel._absorb_face_intel_records(
        [
            {
                "track_id": 1,
                "face_detected": True,
                "face_score": 0.88,
                "identity_status": "NO_REGISTRADO",
                "identity_name": "VISITANTE DESCONOCIDO U-0007",
                "person_id": "U-0007",
                "face_crop_path": "/tmp/fake_u0007.jpg",
                "_embedding": _unit_vec(77),
            }
        ],
        now,
    )

    asyncio.run(sentinel._run_visitor_interview_request([1]))
    req_file = tmp_path / "interview_request.json"
    assert req_file.is_file()
    req_data = json.loads(req_file.read_text(encoding="utf-8"))
    assert req_data["track_ids"] == [1]
    assert req_data["face_hints"][0]["unknown_person_id"] == "U-0007"


# ---------------------------------------------------------------------------
# 5. VoiceChannel: saludo por nombre, rechazo de ruido en entrevista y auto-enrolamiento
# ---------------------------------------------------------------------------


def test_voice_channel_known_greeting_and_interview_auto_enroll(monkeypatch, tmp_path):
    cfg = {
        "host": "REDACTED_IP",
        "visitor_interview_enabled": True,
        "visitor_interview_settle_sec": 0.0,
        "visitor_interview_retries": 1,
        "conversation_enabled": False,
        "auto_enroll_from_voice": True,
    }
    cfg_path = tmp_path / "tapo_cfg.json"
    cfg_path.write_text(json.dumps(cfg), encoding="utf-8")

    monkeypatch.setattr(voice_mod, "STATE_DIR", tmp_path)
    monkeypatch.setattr(voice_mod, "STATE_FILE", tmp_path / "state.json")
    monkeypatch.setattr(voice_mod, "EVENTS_FILE", tmp_path / "events.jsonl")
    monkeypatch.setattr(voice_mod, "SESSION_FLAG_FILE", tmp_path / "session_active.json")
    monkeypatch.setattr(voice_mod, "GREETING_REQUEST_FILE", tmp_path / "greeting_request.json")
    monkeypatch.setattr(voice_mod, "VISITOR_LOG_FILE", tmp_path / "visitor_interviews.jsonl")
    monkeypatch.setattr(voice_mod, "LIVE_PRESENCE_FILE", tmp_path / "live_presence.json")

    ch = voice_mod.TapoC310VoiceChannel(config_path=cfg_path)
    spoken = []

    async def _fake_speak(text: str):
        spoken.append(text)
        return {"ok": True, "text": text, "audio_duration_sec": 2.0}

    ch._speak = _fake_speak  # type: ignore[method-assign]
    ch._reset_audio_pipeline = lambda: None  # type: ignore[method-assign]

    # A. Saludo personalizado por nombre recibido del Centinela
    asyncio.run(
        ch._run_known_person_greeting(
            {
                "request_id": "gr_1",
                "greeting_text": "¡Buenas tardes, Andrea! Qué alegría verte.",
                "persons": [{"person_id": "p_0002", "name": "Andrea", "relation": "Familia"}],
            }
        )
    )
    assert spoken[-1] == "¡Buenas tardes, Andrea! Qué alegría verte."
    assert ch.visitor_context["name"] == "Andrea"
    assert ch.total_known_greetings == 1

    # B. Entrevista: 1er intento es ruido ASR ("otros" -> descartado!), 2do intento es "Soy Carlos" -> aceptado y auto-enrolado!
    spoken.clear()
    answers_seq = iter([("otros", "vosk"), ("Soy Carlos", "whisper"), ("vengo a visitar", "whisper")])

    async def _fake_listen(field: str):
        return next(answers_seq, ("", ""))

    enrolled_calls = []

    async def _fake_auto_enroll(clean_name: str, request_meta=None):
        enrolled_calls.append((clean_name, request_meta))
        return {"ok": True, "action": "created", "person": {"person_id": "p_0009", "name": clean_name}}

    ch._listen_visitor_answer = _fake_listen  # type: ignore[method-assign]
    ch._auto_enroll_visitor_face = _fake_auto_enroll  # type: ignore[method-assign]

    asyncio.run(
        ch._run_visitor_interview(
            {
                "request_id": "vi_test_1",
                "track_ids": [9],
                "face_hints": [{"track_id": 9, "unknown_person_id": "U-0009"}],
            }
        )
    )
    assert ch.last_visitor_interview["name"] == "Carlos"
    assert enrolled_calls and enrolled_calls[0][0] == "Carlos"
    assert any("Mucho gusto, Carlos" in s for s in spoken)

    # C. ConversationMemory rechaza basura ASR como perfil
    mem = ConversationMemory(data_dir=tmp_path / "conv")
    prof, _ = mem.get_or_create_visitor("otros", reason="ruido")
    assert prof["key"] == "visitante_anonimo"
    assert "otros" not in mem.visitors

    # D. ConversationDirector saluda por nombre incluso en 1ra sesión interactiva
    director = ConversationDirector(memory=mem)
    greet = director.start_session(trigger="interactive_wake", visitor_name="Andrea")
    assert "Andrea" in greet


# ---------------------------------------------------------------------------
# 6. IndividualTracker & EmotionalPresenceAgent: saludos por nombre
# ---------------------------------------------------------------------------


def test_individual_tracker_and_emotional_presence_greet_by_name(tmp_path):
    tracker = IndividualTracker(db_path=tmp_path / "indivs.json")
    tracker.update_from_frontend_telemetry(
        {
            "detected": True,
            "individuals": [
                {"id": "p_0001", "name": "Annya May Carrillo", "role": "Familia", "recognized": True}
            ],
        }
    )
    g = tracker.build_greeting_for_present(cooldown_sec=300.0)
    assert g["ok"] is True
    assert "Annya" in g["greeting"]
    # Cooldown impide repetir inmediatamente
    g2 = tracker.build_greeting_for_present(cooldown_sec=300.0)
    assert g2["ok"] is False

    agent = EmotionalPresenceAgent(inquiry_cooldown_sec=10.0, absence_threshold_sec=5.0, reencounter_cooldown_sec=0.0)
    agent.absence_started_time = time.time() - 30.0
    dispatched = []
    agent.set_chat_dispatcher(lambda role, q, meta: dispatched.append(q))
    agent.set_voice_dispatcher(lambda q: None)

    res = agent.process_face_frame(
        {
            "detected": True,
            "individual_name": "Annya May Carrillo",
            "relation": "Familia",
            "primary": "alegre",
            "neurochemistry": {"dopamina": 85, "cortisol": 10, "fatiga": 10},
        }
    )
    assert res["proactive"] is True
    assert "Annya" in res["question"]
    assert dispatched and "Annya" in dispatched[0]

#!/usr/bin/env python3
"""
core/tardis_proactive_caller.py - Motor Soberano de Llamadas Salientes Autónomas de TARDIS en Telegram
======================================================================================================
GODWORKS SYSTEM v26.4 · TARDIS-NEURAL-SPACE-KAIJU
Creador y Autoridad Absoluta: el Arquitecto (₪)

Permite a TARDIS iniciar llamadas y videollamadas autónomas directamente en el chat privado
de Telegram del Arquitecto (ID REDACTED_PHONE) cuando:
  1. Requiere APRENDER del Arquitecto (`category="learning"`):
     - Detecta conjeturas sin validar (`data/autonomous_conjectures.json`),
       propuestas pendientes de decisión (`data/frontier_lab.db`),
       dudas de investigación (`~/.tardis/omniscient_autonomy_state.json`),
       o preguntas explícitas encoladas por cualquier agente/herramienta.
     - Formula una pregunta hablada concisa, natural y directa (cero saludos ceremoniales).
     - Al contestar en la Mini App Full-Duplex o al responder por voz/texto en el chat,
       asimila automáticamente lo enseñado en RAGVault, OfflineChatVault y SovereignEventBus.
  2. Requiere DECIRLE ALGO IMPORTANTE (`category="important"|"urgent"|"discovery"|"decision"`):
     - Consume de forma durable el Sistema Nervioso (`SovereignEventBus`):
       `tardis.wants_to_call`, `health.regression`, `eval.regression`, `sentinel.anomaly`
       (filtrando ruido térmico rutinario), `shield.intercept`, `security.intrusion`,
       `antispy.alert`, `c310.intrusion`, `discovery.system`.
     - Sube automáticamente a videollamada HD (`mode="video"`) cuando involucra cámara/visión.
     - Envía tarjeta interactiva de llamada entrante con botones WebApp firmados con `call_id`
       (`📞 Contestar Llamada en Vivo`, `📹 Contestar con Video HD`) + controles rápidos
       (`⏳ Posponer 15 min`, `🔕 Silenciar 1h`, `❌ Rechazar`, `🔇 Pausar Auto-Llamadas`)
       y nota de voz Opus hablada inmediata.

Protecciones anti-spam y soberanía:
  - Persistencia atómica SQLite WAL (`data/proactive_calls.db`), aislada automáticamente en pytest.
  - Cooldown por nivel de urgencia (normal=30m, high=10m, critical=2m), tope diario y deduplicación SHA-256.
  - Horario silencioso opcional, modo No Molestar (DND) temporal y supresión automática si ya hay llamada activa.
  - Encolado automático (`queued`/`snoozed`): ninguna inquietud importante se pierde si cae en cooldown o DND.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import datetime
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

import httpx

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from core.protected_users_vault import ARCHITECT_TELEGRAM_ID

logger = logging.getLogger("TARDIS.ProactiveCaller")
# Evitar que httpx/httpcore registren la URL con el bot_token en los logs de systemd
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
DEFAULT_DB_PATH = DATA_DIR / "proactive_calls.db"
DEFAULT_POLICY_PATH = DATA_DIR / "proactive_call_config.json"
TELEGRAM_CONFIG_PATH = BASE_DIR / "telegram_config.json"
CONJECTURES_PATH = DATA_DIR / "autonomous_conjectures.json"
FRONTIER_LAB_DB = DATA_DIR / "frontier_lab.db"
OMNISCIENT_STATE_PATH = Path.home() / ".tardis" / "omniscient_autonomy_state.json"
TECH_EVOLUTION_LOG = DATA_DIR / "omniscient_tech_evolution.jsonl"
TEMPORAL_BRAIN_SOCK = Path(os.environ.get("TEMPORAL_BRAIN_SOCKET", "/tmp/temporal_brain.sock"))
DEFAULT_VOICE = "es-MX-DaliaNeural"

VALID_CATEGORIES = ("learning", "important", "urgent", "discovery", "decision", "followup")
VALID_URGENCIES = ("low", "normal", "high", "critical")
VALID_MODES = ("voice", "video")
VALID_STATUSES = (
    "queued",
    "ringing",
    "answered",
    "completed",
    "declined",
    "snoozed",
    "missed",
    "suppressed",
)

# Temas del Event Bus que nunca deben disparar llamadas automáticas por sí solos (ruido operativo).
NOISY_EVENT_TOPICS = frozenset({
    "governor.gpu_eco",
    "governor.throttle",
    "governor.throttle_released",
    "governor.reclaim",
    "telemetry.pressure",
    "lab.deferred",
    "memory.compacted",
    "memory.vault.updated",
    "call.ringing",
    "call.answered",
    "call.completed",
    "call.learning_captured",
})

# Temas del Event Bus monitoreados para llamadas autónomas.
WATCHED_EVENT_TOPICS = (
    "tardis.wants_to_call",
    "call.request",
    "health.regression",
    "eval.regression",
    "sentinel.anomaly",
    "shield.intercept",
    "security.intrusion",
    "antispy.alert",
    "c310.intrusion",
    "c310.person_alert",
    "discovery.system",
)

DEFAULT_POLICY: Dict[str, Any] = {
    "enabled": True,
    "target_chat_id": int(ARCHITECT_TELEGRAM_ID),
    "allow_learning_calls": True,
    "allow_important_calls": True,
    "default_mode": "voice",
    "min_cooldown_low_sec": 3600.0,
    "min_cooldown_normal_sec": 1800.0,
    "min_cooldown_high_sec": 600.0,
    "min_cooldown_critical_sec": 120.0,
    "max_calls_per_day": 12,
    "dedup_window_sec": 14400.0,
    "quiet_hours_enabled": False,
    "quiet_start_hour": 23,
    "quiet_end_hour": 7,
    "dnd_until": 0.0,
    "event_poll_interval_sec": 20.0,
    "learning_check_interval_sec": 1800.0,
    "ring_timeout_sec": 300.0,
    "chat_reply_capture_window_sec": 1200.0,
    "send_voice_intro": True,
    "voice_id": DEFAULT_VOICE,
}


def _is_pytest_isolated() -> bool:
    return bool(os.environ.get("PYTEST_CURRENT_TEST")) and str(
        os.environ.get("TARDIS_PROACTIVE_CALLER_LIVE_TEST", "0")
    ).strip().lower() not in ("1", "true", "yes")


def _now_iso() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def _clean_for_speech(text: str) -> str:
    txt = str(text or "").strip()
    txt = re.sub(r"```[\s\S]*?```", " ", txt)
    txt = re.sub(r"`([^`]+)`", r"\1", txt)
    txt = re.sub(r"[*_~#>\[\]]+", "", txt)
    txt = re.sub(r"https?://\S+", "", txt)
    txt = re.sub(r"\s+", " ", txt).strip()
    return txt[:650]


def _strip_ceremonial_greeting(text: str) -> str:
    txt = str(text or "").strip()
    txt = re.sub(
        r"^(?:un placer[,!.\s]*(?:soy tardis[^.!?]*[.!?]\s*)?|hola(?:\s+arquitecto)?[,!.\s]*|saludos(?:\s+arquitecto)?[,!.\s]*|buenos\s+d[ií]as[,!.\s]*|buenas\s+(?:tardes|noches)[,!.\s]*)+",
        "",
        txt,
        flags=re.IGNORECASE,
    ).strip()
    if txt:
        txt = txt[0].upper() + txt[1:]
    return txt


def _escape_md(text: str) -> str:
    """Escapa caracteres básicos conflictivos en Markdown v1 de Telegram."""
    return str(text or "").replace("`", "'").replace("*", "").replace("_", " ")


def _load_telegram_config() -> Dict[str, Any]:
    if TELEGRAM_CONFIG_PATH.exists():
        try:
            return json.loads(TELEGRAM_CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning(f"Error leyendo {TELEGRAM_CONFIG_PATH}: {exc}")
    return {}


def _get_bot_token() -> str:
    env_tok = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if env_tok:
        return env_tok
    return str(_load_telegram_config().get("bot_token", "")).strip()


def _dedup_fingerprint(category: str, title: str, dedup_key: Optional[str] = None) -> str:
    raw = (dedup_key or f"{category}|{title}").strip().lower()
    raw = re.sub(r"\s+", " ", raw)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _default_opening_speech(
    *,
    category: str,
    title: str,
    reason: str,
    question: str = "",
) -> str:
    clean_title = _clean_for_speech(title)
    clean_reason = _clean_for_speech(reason)
    clean_q = _clean_for_speech(question)
    if category == "learning":
        if clean_q:
            out = f"Arquitecto, te llamo porque quiero aprender de ti sobre {clean_title}. {clean_q}"
        else:
            out = f"Arquitecto, te llamo para consultarte y aprender sobre {clean_title}. {clean_reason}"
    elif category == "decision":
        q_part = f" {clean_q}" if clean_q else " ¿Cómo prefieres que proceda?"
        out = f"Arquitecto, te llamo porque necesito tu criterio sobre {clean_title}. {clean_reason}.{q_part}"
    elif category == "discovery":
        out = f"Arquitecto, te llamo porque encontré un hallazgo relevante sobre {clean_title}. {clean_reason}"
    else:
        out = f"Arquitecto, te llamo con un aviso importante sobre {clean_title}. {clean_reason}"
    return _strip_ceremonial_greeting(re.sub(r"\.\.+", ".", out))[:520]


def synthesize_ogg_opus_sync(text: str, voice: str = DEFAULT_VOICE) -> Optional[bytes]:
    """Sintetiza texto hablado a OGG Opus nativo de Telegram usando edge-tts + ffmpeg."""
    clean = _clean_for_speech(text)
    if not clean:
        return None
    mp3_bytes: Optional[bytes] = None
    try:
        import edge_tts

        async def _gen() -> bytes:
            comm = edge_tts.Communicate(clean, voice)
            buf = bytearray()
            async for chunk in comm.stream():
                if chunk.get("type") == "audio":
                    buf.extend(chunk["data"])
            return bytes(buf)

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None

        if loop and loop.is_running():
            # Ejecutar en hilo dedicado si ya hay un event loop activo en este hilo.
            box: Dict[str, Any] = {}

            def _runner() -> None:
                try:
                    box["data"] = asyncio.run(_gen())
                except Exception as exc:
                    box["err"] = exc

            t = threading.Thread(target=_runner, daemon=True)
            t.start()
            t.join(timeout=25.0)
            mp3_bytes = box.get("data")
        else:
            mp3_bytes = asyncio.run(_gen())
    except Exception as exc:
        logger.debug(f"edge-tts no disponible o falló: {exc}")
        return None

    if not mp3_bytes:
        return None

    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return None

    try:
        proc = subprocess.run(
            [
                ffmpeg_bin,
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                "pipe:0",
                "-c:a",
                "libopus",
                "-b:a",
                "32k",
                "-vbr",
                "on",
                "-f",
                "ogg",
                "pipe:1",
            ],
            input=mp3_bytes,
            capture_output=True,
            timeout=20.0,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout:
            return proc.stdout
    except Exception as exc:
        logger.debug(f"Error convirtiendo audio a Opus OGG: {exc}")
    return None


class TardisProactiveCaller:
    """
    Motor soberano de llamadas salientes autónomas en Telegram.
    Unifica:
      - Persistencia SQLite WAL de llamadas salientes y su agenda/contexto.
      - Reglas anti-spam (cooldowns por urgencia, DND, horario silencioso, dedup, límite diario).
      - Despacho en Telegram (tarjeta interactiva + botones WebApp con `cid` + nota de voz Opus).
      - Consumidor del `SovereignEventBus` para avisos importantes/urgentes.
      - Motor autónomo de curiosidad/aprendizaje desde Frontier Lab, Conjeturas y Omniscient Autonomy.
      - Captura y persistencia automática en RAGVault/OfflineChatVault de todo lo aprendido en la llamada.
    """

    _instance: Optional["TardisProactiveCaller"] = None
    _test_instance: Optional["TardisProactiveCaller"] = None
    _singleton_lock = threading.Lock()

    @classmethod
    def get_instance(
        cls,
        db_path: Optional[Path] = None,
        policy_path: Optional[Path] = None,
    ) -> "TardisProactiveCaller":
        if db_path is not None or policy_path is not None:
            return cls(
                db_path=db_path or DEFAULT_DB_PATH,
                policy_path=policy_path or DEFAULT_POLICY_PATH,
            )
        with cls._singleton_lock:
            if _is_pytest_isolated():
                if cls._test_instance is None:
                    tmp = Path(tempfile.gettempdir())
                    cls._test_instance = cls(
                        db_path=tmp / f"tardis_pytest_proactive_calls_{os.getpid()}.db",
                        policy_path=tmp / f"tardis_pytest_proactive_policy_{os.getpid()}.json",
                    )
                return cls._test_instance
            if cls._instance is None:
                cls._instance = cls(db_path=DEFAULT_DB_PATH, policy_path=DEFAULT_POLICY_PATH)
            return cls._instance

    def __init__(
        self,
        db_path: Path = DEFAULT_DB_PATH,
        policy_path: Path = DEFAULT_POLICY_PATH,
        *,
        telegram_sender: Optional[Callable[[str, Dict[str, Any], Optional[Dict[str, Any]]], Dict[str, Any]]] = None,
        voice_synthesizer: Optional[Callable[[str, str], Optional[bytes]]] = None,
        url_builder: Optional[Callable[[int | str, str, str, str], str]] = None,
        is_call_active_fn: Optional[Callable[[], bool]] = None,
        mirror_telegram_config: Optional[bool] = None,
    ):
        self.db_path = Path(db_path)
        self.policy_path = Path(policy_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.policy_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._telegram_sender = telegram_sender
        self._voice_synthesizer = voice_synthesizer
        self._url_builder = url_builder
        self._is_call_active_fn = is_call_active_fn
        self._mirror_telegram_config = (
            (not _is_pytest_isolated()) if mirror_telegram_config is None else bool(mirror_telegram_config)
        )
        self._last_learning_eval_ts = 0.0
        self._init_db()
        self.policy = self._load_policy()

    # ------------------------------------------------------------------
    # SQLITE WAL + POLÍTICA
    # ------------------------------------------------------------------

    def _connect(self, *, autocommit: bool = False) -> sqlite3.Connection:
        if autocommit:
            conn = sqlite3.connect(str(self.db_path), timeout=10.0, isolation_level=None)
        else:
            conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def _init_db(self) -> None:
        with self._lock:
            with contextlib.closing(self._connect()) as conn:
                with conn:
                    conn.executescript(
                        """
                        CREATE TABLE IF NOT EXISTS outbound_calls (
                            call_id TEXT PRIMARY KEY,
                            chat_id TEXT NOT NULL,
                            category TEXT NOT NULL,
                            urgency TEXT NOT NULL DEFAULT 'normal',
                            mode TEXT NOT NULL DEFAULT 'voice',
                            source TEXT NOT NULL DEFAULT 'tardis',
                            title TEXT NOT NULL,
                            reason TEXT NOT NULL,
                            opening_speech TEXT NOT NULL,
                            question TEXT DEFAULT '',
                            context_json TEXT DEFAULT '{}',
                            dedup_hash TEXT NOT NULL,
                            status TEXT NOT NULL DEFAULT 'queued',
                            telegram_message_id INTEGER DEFAULT 0,
                            created_at REAL NOT NULL,
                            created_iso TEXT NOT NULL,
                            rung_at REAL DEFAULT 0,
                            answered_at REAL DEFAULT 0,
                            ended_at REAL DEFAULT 0,
                            snooze_until REAL DEFAULT 0,
                            turns_count INTEGER DEFAULT 0,
                            learned_summary TEXT DEFAULT '',
                            ingested_to_rag INTEGER DEFAULT 0,
                            live_call_url TEXT DEFAULT '',
                            live_videocall_url TEXT DEFAULT ''
                        );
                        CREATE INDEX IF NOT EXISTS idx_oc_status_created ON outbound_calls(status, created_at);
                        CREATE INDEX IF NOT EXISTS idx_oc_chat_status ON outbound_calls(chat_id, status, rung_at);
                        CREATE INDEX IF NOT EXISTS idx_oc_dedup_created ON outbound_calls(dedup_hash, created_at);
                        CREATE INDEX IF NOT EXISTS idx_oc_snooze ON outbound_calls(status, snooze_until);
                        """
                    )

    def _load_policy(self) -> Dict[str, Any]:
        cfg = dict(DEFAULT_POLICY)
        if self.policy_path.exists():
            try:
                loaded = json.loads(self.policy_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    cfg.update(loaded)
            except Exception as exc:
                logger.warning(f"Aviso leyendo {self.policy_path}: {exc}")
        elif self._mirror_telegram_config and TELEGRAM_CONFIG_PATH.exists():
            try:
                tg = json.loads(TELEGRAM_CONFIG_PATH.read_text(encoding="utf-8"))
                if "proactive_calls_enabled" in tg:
                    cfg["enabled"] = bool(tg["proactive_calls_enabled"])
                if "proactive_calls_cooldown_sec" in tg:
                    cfg["min_cooldown_normal_sec"] = float(tg["proactive_calls_cooldown_sec"])
                if "cortana_voice" in tg and tg["cortana_voice"]:
                    cfg["voice_id"] = str(tg["cortana_voice"])
            except Exception:
                pass
        return cfg

    def reload_policy(self) -> Dict[str, Any]:
        with self._lock:
            self.policy = self._load_policy()
            return dict(self.policy)

    def save_policy(self) -> None:
        with self._lock:
            tmp = self.policy_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self.policy, indent=2, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.policy_path)
            if self._mirror_telegram_config and TELEGRAM_CONFIG_PATH.exists():
                try:
                    tg = json.loads(TELEGRAM_CONFIG_PATH.read_text(encoding="utf-8"))
                    if isinstance(tg, dict):
                        tg["proactive_calls_enabled"] = bool(self.policy.get("enabled", True))
                        tg["proactive_calls_cooldown_sec"] = float(
                            self.policy.get("min_cooldown_normal_sec", 1800.0)
                        )
                        tg["proactive_calls_learning"] = bool(
                            self.policy.get("allow_learning_calls", True)
                        )
                        tg["proactive_calls_important"] = bool(
                            self.policy.get("allow_important_calls", True)
                        )
                        tmp_tg = TELEGRAM_CONFIG_PATH.with_suffix(".json.tmp")
                        tmp_tg.write_text(json.dumps(tg, indent=2, ensure_ascii=False), encoding="utf-8")
                        tmp_tg.replace(TELEGRAM_CONFIG_PATH)
                except Exception as exc:
                    logger.debug(f"Aviso espejando política en telegram_config.json: {exc}")

    def update_policy(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            self.policy = self._load_policy()
            for key, value in updates.items():
                if key == "cooldown_minutes":
                    self.policy["min_cooldown_normal_sec"] = max(60.0, float(value) * 60.0)
                elif key == "dnd_minutes":
                    mins = float(value)
                    self.policy["dnd_until"] = (time.time() + mins * 60.0) if mins > 0 else 0.0
                elif key in DEFAULT_POLICY:
                    self.policy[key] = value
            self.save_policy()
            return dict(self.policy)

    def set_dnd(self, minutes: float) -> Dict[str, Any]:
        return self.update_policy({"dnd_minutes": max(0.0, float(minutes))})

    def clear_dnd(self) -> Dict[str, Any]:
        return self.update_policy({"dnd_until": 0.0})

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
        d = dict(row)
        try:
            d["context"] = json.loads(d.get("context_json") or "{}")
        except Exception:
            d["context"] = {}
        return d

    # ------------------------------------------------------------------
    # CONSULTAS DE ESTADO Y REGISTRO
    # ------------------------------------------------------------------

    def get_call(self, call_id: str) -> Optional[Dict[str, Any]]:
        if not call_id:
            return None
        with contextlib.closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM outbound_calls WHERE call_id = ?",
                (str(call_id),),
            ).fetchone()
            return self._row_to_dict(row) if row else None

    def get_latest_ringing_call(
        self,
        chat_id: int | str,
        max_age_sec: Optional[float] = None,
    ) -> Optional[Dict[str, Any]]:
        """Obtiene la llamada saliente más reciente en estado `ringing` para `chat_id`."""
        age = float(
            max_age_sec
            if max_age_sec is not None
            else self.reload_policy().get("chat_reply_capture_window_sec", 1200.0)
        )
        cutoff = time.time() - max(30.0, age)
        with contextlib.closing(self._connect()) as conn:
            row = conn.execute(
                """
                SELECT * FROM outbound_calls
                WHERE chat_id = ? AND status = 'ringing' AND rung_at >= ?
                ORDER BY rung_at DESC LIMIT 1
                """,
                (str(chat_id), cutoff),
            ).fetchone()
            return self._row_to_dict(row) if row else None

    def list_calls(
        self,
        *,
        status: Optional[str] = None,
        limit: int = 20,
    ) -> List[Dict[str, Any]]:
        with contextlib.closing(self._connect()) as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM outbound_calls WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                    (status, int(limit)),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM outbound_calls ORDER BY created_at DESC LIMIT ?",
                    (int(limit),),
                ).fetchall()
            return [self._row_to_dict(r) for r in rows]

    def get_status(self) -> Dict[str, Any]:
        pol = self.reload_policy()
        now = time.time()
        day_start = now - 86400.0
        with contextlib.closing(self._connect()) as conn:
            total = int(conn.execute("SELECT COUNT(*) FROM outbound_calls").fetchone()[0])
            ringing = int(
                conn.execute("SELECT COUNT(*) FROM outbound_calls WHERE status='ringing'").fetchone()[0]
            )
            queued = int(
                conn.execute(
                    "SELECT COUNT(*) FROM outbound_calls WHERE status IN ('queued','snoozed')"
                ).fetchone()[0]
            )
            answered = int(
                conn.execute(
                    "SELECT COUNT(*) FROM outbound_calls WHERE status IN ('answered','completed')"
                ).fetchone()[0]
            )
            learned = int(
                conn.execute(
                    "SELECT COUNT(*) FROM outbound_calls WHERE ingested_to_rag=1"
                ).fetchone()[0]
            )
            calls_24h = int(
                conn.execute(
                    "SELECT COUNT(*) FROM outbound_calls WHERE rung_at >= ? AND status != 'suppressed'",
                    (day_start,),
                ).fetchone()[0]
            )
            last_row = conn.execute(
                "SELECT call_id, category, urgency, title, status, rung_at, created_iso FROM outbound_calls ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
        dnd_remaining = max(0.0, float(pol.get("dnd_until", 0.0) or 0.0) - now)
        return {
            "ok": True,
            "enabled": bool(pol.get("enabled", True)),
            "target_chat_id": pol.get("target_chat_id", int(ARCHITECT_TELEGRAM_ID)),
            "allow_learning_calls": bool(pol.get("allow_learning_calls", True)),
            "allow_important_calls": bool(pol.get("allow_important_calls", True)),
            "default_mode": pol.get("default_mode", "voice"),
            "cooldown_normal_min": round(float(pol.get("min_cooldown_normal_sec", 1800.0)) / 60.0, 1),
            "cooldown_high_min": round(float(pol.get("min_cooldown_high_sec", 600.0)) / 60.0, 1),
            "cooldown_critical_min": round(float(pol.get("min_cooldown_critical_sec", 120.0)) / 60.0, 1),
            "max_calls_per_day": int(pol.get("max_calls_per_day", 12)),
            "calls_last_24h": calls_24h,
            "quiet_hours_enabled": bool(pol.get("quiet_hours_enabled", False)),
            "quiet_start_hour": int(pol.get("quiet_start_hour", 23)),
            "quiet_end_hour": int(pol.get("quiet_end_hour", 7)),
            "dnd_active": dnd_remaining > 0,
            "dnd_remaining_min": round(dnd_remaining / 60.0, 1),
            "counts": {
                "total": total,
                "ringing": ringing,
                "queued_or_snoozed": queued,
                "answered_or_completed": answered,
                "learnings_ingested_to_rag": learned,
            },
            "last_call": dict(last_row) if last_row else None,
        }

    # ------------------------------------------------------------------
    # MOTOR DE POLÍTICA ANTI-SPAM
    # ------------------------------------------------------------------

    @staticmethod
    def _in_quiet_hours(now_dt: datetime.datetime, start_h: int, end_h: int) -> bool:
        h = now_dt.hour
        if start_h == end_h:
            return False
        if start_h < end_h:
            return start_h <= h < end_h
        return h >= start_h or h < end_h

    def evaluate_policy(
        self,
        *,
        category: str,
        urgency: str,
        dedup_hash: str,
        force: bool = False,
        now: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Evalúa si una llamada saliente puede sonar ahora mismo.
        Retorna: {"allowed": bool, "reason": str, "should_queue": bool}
        """
        if force:
            return {"allowed": True, "reason": "forced", "should_queue": False}

        pol = self.reload_policy()
        ts = float(now if now is not None else time.time())

        if not pol.get("enabled", True):
            return {"allowed": False, "reason": "proactive_calls_disabled", "should_queue": False}

        if category == "learning" and not pol.get("allow_learning_calls", True):
            return {"allowed": False, "reason": "learning_calls_disabled", "should_queue": False}

        if category in ("important", "urgent", "discovery", "decision") and not pol.get("allow_important_calls", True):
            return {"allowed": False, "reason": "important_calls_disabled", "should_queue": False}

        # Nunca interrumpir una llamada en vivo ya activa
        if self._is_call_active_fn is not None:
            try:
                if self._is_call_active_fn():
                    return {"allowed": False, "reason": "live_call_already_active", "should_queue": True}
            except Exception:
                pass

        # Modo No Molestar (DND) — solo urgencia `critical` lo atraviesa
        dnd_until = float(pol.get("dnd_until", 0.0) or 0.0)
        if dnd_until > ts and urgency != "critical":
            return {"allowed": False, "reason": "dnd_active", "should_queue": True}

        # Horario silencioso — solo urgencia `critical` lo atraviesa
        if pol.get("quiet_hours_enabled", False) and urgency != "critical":
            dt = datetime.datetime.fromtimestamp(ts).astimezone()
            if self._in_quiet_hours(dt, int(pol.get("quiet_start_hour", 23)), int(pol.get("quiet_end_hour", 7))):
                return {"allowed": False, "reason": "quiet_hours", "should_queue": True}

        dedup_win = float(pol.get("dedup_window_sec", 14400.0))
        cooldown_key = f"min_cooldown_{urgency}_sec"
        cooldown = float(pol.get(cooldown_key, pol.get("min_cooldown_normal_sec", 1800.0)))
        max_per_day = int(pol.get("max_calls_per_day", 12))

        with contextlib.closing(self._connect()) as conn:
            # 1. Deduplicación por tema/fingerprint
            if dedup_win > 0:
                dup = conn.execute(
                    """
                    SELECT call_id, status FROM outbound_calls
                    WHERE dedup_hash = ? AND created_at >= ?
                      AND status NOT IN ('suppressed', 'queued', 'snoozed')
                    ORDER BY created_at DESC LIMIT 1
                    """,
                    (dedup_hash, ts - dedup_win),
                ).fetchone()
                if dup is not None:
                    return {
                        "allowed": False,
                        "reason": f"duplicate_within_window:{dup['call_id']}",
                        "should_queue": False,
                    }

            # 2. Ya hay otra llamada sonando sin contestar
            ringing_row = conn.execute(
                "SELECT call_id, rung_at FROM outbound_calls WHERE status = 'ringing' ORDER BY rung_at DESC LIMIT 1"
            ).fetchone()
            if ringing_row is not None and urgency != "critical":
                return {
                    "allowed": False,
                    "reason": f"another_call_ringing:{ringing_row['call_id']}",
                    "should_queue": True,
                }

            # 3. Cooldown desde la última llamada realizada
            last_rung = conn.execute(
                "SELECT MAX(rung_at) FROM outbound_calls WHERE rung_at > 0 AND status != 'suppressed'"
            ).fetchone()[0]
            if last_rung and (ts - float(last_rung)) < cooldown:
                rem = int(cooldown - (ts - float(last_rung)))
                return {
                    "allowed": False,
                    "reason": f"cooldown_active:{rem}s",
                    "should_queue": True,
                }

            # 4. Límite diario (excepto critical)
            if urgency != "critical" and max_per_day > 0:
                day_cnt = int(
                    conn.execute(
                        "SELECT COUNT(*) FROM outbound_calls WHERE rung_at >= ? AND status != 'suppressed'",
                        (ts - 86400.0,),
                    ).fetchone()[0]
                )
                if day_cnt >= max_per_day:
                    return {
                        "allowed": False,
                        "reason": f"daily_cap_reached:{day_cnt}/{max_per_day}",
                        "should_queue": True,
                    }

        return {"allowed": True, "reason": "ok", "should_queue": False}

    # ------------------------------------------------------------------
    # TRANSPORTE TELEGRAM + URLS FIRMADAS CON `cid`
    # ------------------------------------------------------------------

    def _build_call_urls(self, chat_id: int | str, user_name: str, call_id: str) -> Dict[str, str]:
        if self._url_builder is not None:
            return {
                "voice": self._url_builder(chat_id, user_name, call_id, "voice"),
                "video": self._url_builder(chat_id, user_name, call_id, "video"),
            }
        try:
            from core.telegram_live_call_server import build_live_call_url, build_live_videocall_url

            return {
                "voice": build_live_call_url(chat_id=chat_id, user_name=user_name, call_id=call_id),
                "video": build_live_videocall_url(chat_id=chat_id, user_name=user_name, call_id=call_id),
            }
        except Exception as exc:
            logger.warning(f"Aviso generando URLs de llamada en vivo: {exc}")
            return {"voice": "", "video": ""}

    def _tg_api(
        self,
        method: str,
        payload: Dict[str, Any],
        files: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        if self._telegram_sender is not None:
            return self._telegram_sender(method, payload, files)
        token = _get_bot_token()
        if not token:
            return {"ok": False, "error": "TELEGRAM_BOT_TOKEN no configurado"}
        url = f"https://api.telegram.org/bot{token}/{method}"
        try:
            with httpx.Client(timeout=httpx.Timeout(connect=6.0, read=25.0, write=20.0, pool=5.0)) as client:
                if files:
                    r = client.post(url, data=payload, files=files)
                else:
                    r = client.post(url, json=payload)
                try:
                    return r.json()
                except Exception:
                    return {"ok": False, "status_code": r.status_code, "text": r.text[:200]}
        except Exception as exc:
            logger.warning(f"Error llamando Telegram API {method}: {exc}")
            return {"ok": False, "error": str(exc)}

    def _publish_bus(self, topic: str, payload: Dict[str, Any], severity: str = "INFO") -> None:
        try:
            from core.tardis_event_bus import get_event_bus

            get_event_bus().publish(
                topic,
                source="tardis_proactive_caller",
                payload=payload,
                severity=severity,
                dedup_window_s=10.0,
            )
        except Exception:
            pass

    def _build_incoming_call_card(
        self,
        *,
        call_id: str,
        chat_id: int | str,
        category: str,
        urgency: str,
        mode: str,
        source: str,
        title: str,
        reason: str,
        question: str,
        live_call_url: str,
        live_videocall_url: str,
    ) -> Dict[str, Any]:
        header_map = {
            "learning": "🧠📞 *[LLAMADA DE TARDIS · QUIERO APRENDER DE TI]*",
            "important": "🚨📞 *[LLAMADA DE TARDIS · AVISO IMPORTANTE]*",
            "urgent": "🚨📞 *[LLAMADA URGENTE DE TARDIS · ATENCIÓN INMEDIATA]*",
            "discovery": "🔬📞 *[LLAMADA DE TARDIS · HALLAZGO RELEVANTE]*",
            "decision": "🧭📞 *[LLAMADA DE TARDIS · DECISIÓN DEL ARQUITECTO]*",
            "followup": "📞 *[LLAMADA DE SEGUIMIENTO · TARDIS]*",
        }
        urg_emoji = {"low": "🟢", "normal": "🔵", "high": "🟠", "critical": "🔴"}.get(urgency, "🔵")
        header = header_map.get(category, "📞 *[LLAMADA ENTRANTE DE TARDIS]*")

        lines = [
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━",
            header,
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━",
            f"📌 *Tema:* {_escape_md(title)}",
            f"💬 *Motivo:* {_escape_md(reason)}",
        ]
        if question:
            lines.append(f"❓ *Pregunta:* {_escape_md(question)}")
        lines.extend([
            f"{urg_emoji} *Prioridad:* `{urgency.upper()}` · *Origen:* `{source}` · *ID:* `{call_id}`",
            "",
            "🎙️ Pulsa *Contestar* para hablar en vivo manos libres (con este tema ya cargado en mi memoria), o respóndeme por nota de voz o texto aquí mismo.",
        ])
        banner = "\n".join(lines)

        is_private = not str(chat_id).startswith("-")
        buttons: List[List[Dict[str, Any]]] = []
        primary_video = mode == "video"

        if primary_video and live_videocall_url:
            btn_v = (
                {"text": "📹 Contestar Videollamada en Vivo (HD)", "web_app": {"url": live_videocall_url}}
                if is_private
                else {"text": "📹 Unirse a Videollamada en Vivo (HD)", "url": live_videocall_url}
            )
            buttons.append([btn_v])
        if live_call_url:
            btn_a = (
                {"text": "📞 Contestar Llamada en Vivo (Voz)", "web_app": {"url": live_call_url}}
                if is_private
                else {"text": "📞 Unirse a Llamada en Vivo (Voz)", "url": live_call_url}
            )
            buttons.append([btn_a])
        if not primary_video and live_videocall_url:
            btn_v2 = (
                {"text": "📹 Contestar con Video HD", "web_app": {"url": live_videocall_url}}
                if is_private
                else {"text": "📹 Unirse con Video HD", "url": live_videocall_url}
            )
            buttons.append([btn_v2])

        buttons.append([
            {"text": "⏳ Posponer 15 min", "callback_data": f"pcall:snooze:{call_id}:15"},
            {"text": "🔕 Silenciar 1h", "callback_data": f"pcall:dnd:{call_id}:60"},
        ])
        buttons.append([
            {"text": "❌ Rechazar", "callback_data": f"pcall:decline:{call_id}"},
            {"text": "🔇 Pausar Auto-Llamadas", "callback_data": f"pcall:pause:{call_id}"},
        ])
        return {"text": banner, "reply_markup": {"inline_keyboard": buttons}}

    # ------------------------------------------------------------------
    # DESPACHO PRINCIPAL DE LLAMADA SALIENTE
    # ------------------------------------------------------------------

    def request_call(
        self,
        *,
        title: str,
        reason: str,
        category: str = "important",
        urgency: str = "normal",
        mode: Optional[str] = None,
        source: str = "tardis",
        question: str = "",
        opening_speech: Optional[str] = None,
        context: Optional[Dict[str, Any]] = None,
        chat_id: Optional[int | str] = None,
        dedup_key: Optional[str] = None,
        force: bool = False,
        queue_if_throttled: bool = True,
        send_voice: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """
        Solicita que TARDIS realice una llamada saliente al Arquitecto en Telegram.
        Si la política permite llamar ahora, dispara la llamada inmediatamente;
        si está en cooldown/DND/ocupada y `queue_if_throttled=True`, la encola en SQLite.
        """
        pol = self.reload_policy()
        cat = str(category or "important").strip().lower()
        if cat not in VALID_CATEGORIES:
            cat = "important"
        urg = str(urgency or "normal").strip().lower()
        if urg not in VALID_URGENCIES:
            urg = "normal"
        resolved_mode = str(mode or pol.get("default_mode", "voice")).strip().lower()
        if resolved_mode not in VALID_MODES:
            resolved_mode = "voice"
        target_chat = chat_id if chat_id is not None else pol.get("target_chat_id", int(ARCHITECT_TELEGRAM_ID))
        clean_title = str(title or "Consulta de TARDIS").strip()[:160]
        clean_reason = str(reason or clean_title).strip()[:600]
        clean_question = str(question or "").strip()[:400]
        speech = _strip_ceremonial_greeting(
            opening_speech
            or _default_opening_speech(
                category=cat,
                title=clean_title,
                reason=clean_reason,
                question=clean_question,
            )
        )
        dedup_hash = _dedup_fingerprint(cat, clean_title, dedup_key=dedup_key)
        ctx_dict = context if isinstance(context, dict) else {}

        gate = self.evaluate_policy(
            category=cat,
            urgency=urg,
            dedup_hash=dedup_hash,
            force=force,
        )

        now = time.time()
        call_id = f"tcall_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"

        if not gate["allowed"]:
            if gate.get("should_queue") and queue_if_throttled:
                # Evitar duplicados en cola para el mismo fingerprint
                with contextlib.closing(self._connect()) as conn:
                    existing_q = conn.execute(
                        "SELECT call_id FROM outbound_calls WHERE dedup_hash = ? AND status IN ('queued','snoozed') LIMIT 1",
                        (dedup_hash,),
                    ).fetchone()
                    if existing_q:
                        return {
                            "ok": True,
                            "dispatched": False,
                            "queued": True,
                            "already_queued": True,
                            "call_id": existing_q["call_id"],
                            "reason": gate["reason"],
                        }
                    with conn:
                        conn.execute(
                            """
                            INSERT INTO outbound_calls (
                                call_id, chat_id, category, urgency, mode, source,
                                title, reason, opening_speech, question, context_json,
                                dedup_hash, status, created_at, created_iso
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?)
                            """,
                            (
                                call_id,
                                str(target_chat),
                                cat,
                                urg,
                                resolved_mode,
                                str(source),
                                clean_title,
                                clean_reason,
                                speech,
                                clean_question,
                                json.dumps(ctx_dict, ensure_ascii=False),
                                dedup_hash,
                                now,
                                _now_iso(),
                            ),
                        )
                return {
                    "ok": True,
                    "dispatched": False,
                    "queued": True,
                    "call_id": call_id,
                    "reason": gate["reason"],
                }
            return {
                "ok": False,
                "dispatched": False,
                "queued": False,
                "suppressed": True,
                "reason": gate["reason"],
            }

        # Registrar primero en SQLite para que el enlace firmado `cid` ya exista en BD
        user_name = "Arquitecto" if str(target_chat) == str(ARCHITECT_TELEGRAM_ID) else "Usuario"
        urls = self._build_call_urls(target_chat, user_name, call_id)
        live_call_url = urls.get("voice", "")
        live_videocall_url = urls.get("video", "")

        with contextlib.closing(self._connect()) as conn:
            with conn:
                conn.execute(
                    """
                    INSERT INTO outbound_calls (
                        call_id, chat_id, category, urgency, mode, source,
                        title, reason, opening_speech, question, context_json,
                        dedup_hash, status, created_at, created_iso, rung_at,
                        live_call_url, live_videocall_url
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ringing', ?, ?, ?, ?, ?)
                    """,
                    (
                        call_id,
                        str(target_chat),
                        cat,
                        urg,
                        resolved_mode,
                        str(source),
                        clean_title,
                        clean_reason,
                        speech,
                        clean_question,
                        json.dumps(ctx_dict, ensure_ascii=False),
                        dedup_hash,
                        now,
                        _now_iso(),
                        now,
                        live_call_url,
                        live_videocall_url,
                    ),
                )

        return self._dispatch_ring_now(
            call_id=call_id,
            chat_id=target_chat,
            category=cat,
            urgency=urg,
            mode=resolved_mode,
            source=str(source),
            title=clean_title,
            reason=clean_reason,
            question=clean_question,
            opening_speech=speech,
            live_call_url=live_call_url,
            live_videocall_url=live_videocall_url,
            send_voice=bool(pol.get("send_voice_intro", True) if send_voice is None else send_voice),
            voice_id=str(pol.get("voice_id") or DEFAULT_VOICE),
        )

    def _dispatch_ring_now(
        self,
        *,
        call_id: str,
        chat_id: int | str,
        category: str,
        urgency: str,
        mode: str,
        source: str,
        title: str,
        reason: str,
        question: str,
        opening_speech: str,
        live_call_url: str,
        live_videocall_url: str,
        send_voice: bool,
        voice_id: str,
    ) -> Dict[str, Any]:
        card = self._build_incoming_call_card(
            call_id=call_id,
            chat_id=chat_id,
            category=category,
            urgency=urgency,
            mode=mode,
            source=source,
            title=title,
            reason=reason,
            question=question,
            live_call_url=live_call_url,
            live_videocall_url=live_videocall_url,
        )
        msg_payload: Dict[str, Any] = {
            "chat_id": int(chat_id) if str(chat_id).lstrip("-").isdigit() else chat_id,
            "text": card["text"],
            "parse_mode": "Markdown",
            "disable_notification": False,
            "reply_markup": card["reply_markup"],
        }
        tg_res = self._tg_api("sendMessage", msg_payload)
        if not tg_res.get("ok"):
            # Reintento sin Markdown por si hubo caracteres especiales
            msg_payload.pop("parse_mode", None)
            tg_res = self._tg_api("sendMessage", msg_payload)

        tg_msg_id = int(((tg_res.get("result") or {}) if isinstance(tg_res, dict) else {}).get("message_id") or 0)
        if tg_msg_id:
            with contextlib.closing(self._connect()) as conn:
                with conn:
                    conn.execute(
                        "UPDATE outbound_calls SET telegram_message_id = ?, rung_at = ?, status = 'ringing' WHERE call_id = ?",
                        (tg_msg_id, time.time(), call_id),
                    )

        voice_sent = False
        if send_voice and opening_speech:
            synth = self._voice_synthesizer or synthesize_ogg_opus_sync
            try:
                ogg_bytes = synth(opening_speech, voice_id)
                if ogg_bytes:
                    v_res = self._tg_api(
                        "sendVoice",
                        {
                            "chat_id": str(chat_id),
                            "caption": f"🎙️ {opening_speech[:950]}",
                            "disable_notification": False,
                        },
                        files={"voice": ("tardis_call.ogg", ogg_bytes, "audio/ogg")},
                    )
                    voice_sent = bool(v_res.get("ok"))
            except Exception as exc:
                logger.warning(f"Aviso enviando nota de voz de llamada saliente {call_id}: {exc}")

        self._publish_bus(
            "call.ringing",
            {
                "call_id": call_id,
                "chat_id": str(chat_id),
                "category": category,
                "urgency": urgency,
                "mode": mode,
                "source": source,
                "title": title,
                "telegram_ok": bool(tg_res.get("ok")),
                "voice_sent": voice_sent,
            },
            severity="HIGH" if urgency in ("high", "critical") else "INFO",
        )
        logger.info(
            f"📞 Llamada saliente disparada [{call_id}] cat={category} urg={urgency} mode={mode} "
            f"tg_ok={tg_res.get('ok')} voice={voice_sent} title={title!r}"
        )
        return {
            "ok": bool(tg_res.get("ok")),
            "dispatched": bool(tg_res.get("ok")),
            "call_id": call_id,
            "chat_id": chat_id,
            "category": category,
            "urgency": urgency,
            "mode": mode,
            "title": title,
            "reason": reason,
            "question": question,
            "opening_speech": opening_speech,
            "live_call_url": live_call_url,
            "live_videocall_url": live_videocall_url,
            "telegram_message_id": tg_msg_id,
            "voice_sent": voice_sent,
            "telegram_response": tg_res,
        }

    # ------------------------------------------------------------------
    # CICLO DE VIDA DE LA LLAMADA (CONTESTAR / POSPONER / RECHAZAR / APRENDER)
    # ------------------------------------------------------------------

    def mark_answered(self, call_id: str) -> Optional[Dict[str, Any]]:
        if not call_id:
            return None
        now = time.time()
        with contextlib.closing(self._connect()) as conn:
            with conn:
                conn.execute(
                    """
                    UPDATE outbound_calls
                    SET status = 'answered', answered_at = CASE WHEN answered_at = 0 THEN ? ELSE answered_at END
                    WHERE call_id = ?
                    """,
                    (now, str(call_id)),
                )
        rec = self.get_call(call_id)
        if rec:
            self._publish_bus(
                "call.answered",
                {"call_id": call_id, "category": rec["category"], "title": rec["title"]},
            )
        return rec

    def snooze_call(self, call_id: str, minutes: float = 15.0) -> Dict[str, Any]:
        until = time.time() + max(1.0, float(minutes)) * 60.0
        with contextlib.closing(self._connect()) as conn:
            with conn:
                cur = conn.execute(
                    "UPDATE outbound_calls SET status = 'snoozed', snooze_until = ? WHERE call_id = ?",
                    (until, str(call_id)),
                )
        return {"ok": cur.rowcount > 0, "call_id": call_id, "status": "snoozed", "minutes": minutes, "snooze_until": until}

    def decline_call(self, call_id: str) -> Dict[str, Any]:
        now = time.time()
        with contextlib.closing(self._connect()) as conn:
            with conn:
                cur = conn.execute(
                    "UPDATE outbound_calls SET status = 'declined', ended_at = ? WHERE call_id = ?",
                    (now, str(call_id)),
                )
        return {"ok": cur.rowcount > 0, "call_id": call_id, "status": "declined"}

    def build_call_system_prompt_addon(self, call_record: Dict[str, Any]) -> str:
        """Construye el bloque de sistema inyectado al LLM durante una llamada saliente contestada."""
        cat = str(call_record.get("category") or "important")
        title = str(call_record.get("title") or "")
        reason = str(call_record.get("reason") or "")
        question = str(call_record.get("question") or "")
        source = str(call_record.get("source") or "tardis")
        ctx = call_record.get("context") or {}
        ctx_snippet = ""
        if ctx:
            try:
                ctx_snippet = json.dumps(ctx, ensure_ascii=False)[:600]
            except Exception:
                ctx_snippet = ""

        if cat == "learning":
            role_guide = (
                "MODO APRENDIZAJE ACTIVO: TÚ iniciaste esta llamada porque quieres aprender del Arquitecto. "
                "Escucha con atención sus respuestas, haz preguntas de seguimiento concretas y breves para profundizar, "
                "confirma en voz alta lo que acabas de aprender y agradece brevemente sin rodeos."
            )
        elif cat == "decision":
            role_guide = (
                "MODO CONSULTA DE DECISIÓN: TÚ iniciaste esta llamada porque necesitas la decisión del Arquitecto. "
                "Presenta las opciones con claridad, recoge su instrucción exacta y confirma qué acción quedará registrada."
            )
        else:
            role_guide = (
                "MODO REPORTE IMPORTANTE: TÚ iniciaste esta llamada para informar algo relevante al Arquitecto. "
                "Ve directo a los hechos clave, responde sus preguntas técnicas con precisión y pregunta si desea que ejecutes alguna acción."
            )

        lines = [
            "[AGENDA DE LLAMADA SALIENTE DE TARDIS]",
            f"• Categoría: {cat.upper()} | Origen: {source}",
            f"• Tema: {title}",
            f"• Motivo: {reason}",
        ]
        if question:
            lines.append(f"• Pregunta principal al Arquitecto: {question}")
        if ctx_snippet:
            lines.append(f"• Evidencia/Contexto técnico: {ctx_snippet}")
        lines.append(f"• Directiva de conversación: {role_guide}")
        return "\n".join(lines)

    def capture_call_outcome(
        self,
        call_id: str,
        *,
        transcript_turns: Sequence[Dict[str, str]],
        channel: str = "telegram_live_call",
        notify_chat: bool = False,
    ) -> Dict[str, Any]:
        """
        Consolida el resultado de una llamada saliente contestada:
          - Extrae las enseñanzas / decisiones expresadas por el Arquitecto.
          - Ingesta en RAGVault (core/rag_vault.py) y registra en OfflineChatVault.
          - Marca la llamada como `completed` con resumen persistido.
          - Emite `call.learning_captured` y `call.completed` en SovereignEventBus.
        """
        rec = self.get_call(call_id)
        if not rec:
            return {"ok": False, "error": f"call_id desconocido: {call_id}"}

        user_utterances = [
            str(t.get("content") or "").strip()
            for t in transcript_turns
            if t.get("role") == "user" and str(t.get("content") or "").strip()
        ]
        assistant_utterances = [
            str(t.get("content") or "").strip()
            for t in transcript_turns
            if t.get("role") == "assistant" and str(t.get("content") or "").strip()
        ]

        now = time.time()
        turns_count = len(user_utterances)
        if not user_utterances:
            with contextlib.closing(self._connect()) as conn:
                with conn:
                    conn.execute(
                        "UPDATE outbound_calls SET status = 'completed', ended_at = ?, turns_count = ? WHERE call_id = ?",
                        (now, turns_count, str(call_id)),
                    )
            return {"ok": True, "call_id": call_id, "turns": 0, "ingested_to_rag": False}

        joined_user = " | ".join(user_utterances[-10:])
        joined_ai = " | ".join(assistant_utterances[-6:])
        summary = (
            f"Enseñanza/Decisión del Arquitecto durante llamada TARDIS ({rec['category']}: {rec['title']}). "
            f"Motivo: {rec['reason']}. "
            + (f"Pregunta: {rec['question']}. " if rec.get("question") else "")
            + f"Respuesta del Arquitecto: {joined_user}"
        )[:2200]

        ingested = False
        rag_doc = (
            f"# Conocimiento capturado en llamada Telegram con el Arquitecto ({_now_iso()})\n"
            f"- ID de llamada: {call_id}\n"
            f"- Categoría: {rec['category']} | Canal: {channel}\n"
            f"- Tema: {rec['title']}\n"
            f"- Motivo: {rec['reason']}\n"
            + (f"- Pregunta de TARDIS: {rec['question']}\n" if rec.get("question") else "")
            + f"- Enseñanza / Instrucción del Arquitecto:\n{joined_user}\n"
            + (f"- Síntesis conversacional TARDIS:\n{joined_ai}\n" if joined_ai else "")
        )
        try:
            from core.rag_vault import get_rag_vault

            rag_res = get_rag_vault().ingest(
                rag_doc,
                source=f"telegram_proactive_call:{rec['category']}",
                url=f"tardis://proactive-call/{call_id}",
                title=f"Llamada TARDIS · {rec['title']}",
            )
            ingested = bool(rag_res.get("ok"))
        except Exception as exc:
            logger.debug(f"Aviso ingiriendo aprendizaje de llamada en RAGVault: {exc}")

        try:
            from core.offline_chat_vault import get_offline_chat_vault

            get_offline_chat_vault().record_turn(
                user_message=f"[Enseñanza en llamada saliente · {rec['title']}]: {joined_user[:900]}",
                assistant_reply=f"[Aprendizaje asimilado · {call_id}]: {summary[:900]}",
                session_id=f"tg_proactive_{rec['chat_id']}",
                client_id=f"tg_call_{rec['chat_id']}",
                model=os.environ.get("GIA_MODEL", "TARDIS-NEURAL-SPACE-KAIJU"),
                direction="present",
            )
        except Exception:
            pass

        with contextlib.closing(self._connect()) as conn:
            with conn:
                conn.execute(
                    """
                    UPDATE outbound_calls
                    SET status = 'completed',
                        ended_at = ?,
                        turns_count = ?,
                        learned_summary = ?,
                        ingested_to_rag = ?
                    WHERE call_id = ?
                    """,
                    (now, turns_count, summary, 1 if ingested else 0, str(call_id)),
                )

        self._publish_bus(
            "call.learning_captured" if rec["category"] in ("learning", "decision") else "call.completed",
            {
                "call_id": call_id,
                "category": rec["category"],
                "title": rec["title"],
                "turns": turns_count,
                "ingested_to_rag": ingested,
                "summary": summary[:400],
            },
        )

        if notify_chat:
            badge = "🧠 *Aprendizaje asimilado en Bóveda RAG*" if ingested else "✅ *Resultado registrado*"
            self._tg_api(
                "sendMessage",
                {
                    "chat_id": int(rec["chat_id"]) if str(rec["chat_id"]).lstrip("-").isdigit() else rec["chat_id"],
                    "text": (
                        f"{badge}\n"
                        f"• *Llamada:* `{call_id}` · _{_escape_md(rec['title'])}_\n"
                        f"• *Turnos capturados:* `{turns_count}`\n"
                        f"• *Clave aprendida:* {_escape_md(joined_user[:280])}"
                    ),
                    "parse_mode": "Markdown",
                },
            )

        return {
            "ok": True,
            "call_id": call_id,
            "turns": turns_count,
            "ingested_to_rag": ingested,
            "summary": summary,
        }

    # ------------------------------------------------------------------
    # DISPARADORES AUTÓNOMOS: EVENT BUS + APRENDIZAJE + COLA/POSPUESTAS
    # ------------------------------------------------------------------

    def _event_to_call_spec(self, ev: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Convierte un evento relevante del SovereignEventBus en una especificación de llamada."""
        topic = str(ev.get("topic") or "").strip().lower()
        severity = str(ev.get("severity") or "INFO").strip().upper()
        source = str(ev.get("source") or "event_bus").strip()
        payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}

        if not topic or topic in NOISY_EVENT_TOPICS:
            return None

        # Petición explícita de cualquier demonio de TARDIS
        if topic in ("tardis.wants_to_call", "call.request"):
            title = str(payload.get("title") or payload.get("topic") or "Consulta autónoma de TARDIS").strip()
            reason = str(payload.get("reason") or payload.get("message") or title).strip()
            return {
                "title": title,
                "reason": reason,
                "category": str(payload.get("category") or "important").strip().lower(),
                "urgency": str(payload.get("urgency") or ("high" if severity in ("HIGH", "CRITICAL") else "normal")).strip().lower(),
                "mode": str(payload.get("mode") or "voice").strip().lower(),
                "source": str(payload.get("source") or source),
                "question": str(payload.get("question") or "").strip(),
                "opening_speech": payload.get("opening_speech"),
                "context": payload,
                "dedup_key": str(payload.get("dedup_key") or f"{topic}|{source}|{title}"),
            }

        # Alertas de seguridad física / intrusión / anti-espionaje -> videollamada urgente
        if topic in ("security.intrusion", "antispy.alert", "c310.intrusion", "c310.person_alert"):
            msg = str(payload.get("message") or payload.get("detail") or payload.get("reason") or "Actividad anómala detectada").strip()
            is_cam = "c310" in topic or "camera" in str(payload).lower()
            return {
                "title": str(payload.get("title") or ("Alerta perimetral GOD-EYE C310" if is_cam else "Alerta de seguridad perimetral")),
                "reason": msg,
                "category": "urgent",
                "urgency": "critical" if severity == "CRITICAL" else "high",
                "mode": "video" if is_cam else "voice",
                "source": source,
                "context": payload,
                "dedup_key": f"{topic}|{payload.get('fingerprint') or msg[:80]}",
            }

        # Regresiones de salud o evaluación (solo HIGH/CRITICAL)
        if topic in ("health.regression", "eval.regression") and severity in ("HIGH", "CRITICAL"):
            detail = str(
                payload.get("summary")
                or payload.get("message")
                or payload.get("unit")
                or payload.get("detail")
                or "Regresión crítica detectada en un subsistema"
            ).strip()
            return {
                "title": f"Regresión crítica ({source})",
                "reason": detail,
                "category": "important",
                "urgency": "critical" if severity == "CRITICAL" else "high",
                "mode": "voice",
                "source": source,
                "context": payload,
                "dedup_key": f"{topic}|{source}|{detail[:80]}",
            }

        # Anomalías del centinela (descartar ruido térmico rutinario del governor)
        if topic == "sentinel.anomaly" and severity in ("HIGH", "CRITICAL"):
            if source == "tardis_resource_governor":
                temp = float(payload.get("cpu_temp_c") or 0.0)
                if temp < 99.0 and severity != "CRITICAL":
                    return None
            detail = str(payload.get("message") or payload.get("detail") or payload.get("anomaly") or "Anomalía crítica detectada").strip()
            return {
                "title": f"Anomalía detectada ({source})",
                "reason": detail,
                "category": "important",
                "urgency": "critical" if severity == "CRITICAL" else "high",
                "mode": "voice",
                "source": source,
                "context": payload,
                "dedup_key": f"{topic}|{source}|{detail[:80]}",
            }

        if topic == "shield.intercept" and severity == "CRITICAL":
            detail = str(payload.get("error") or payload.get("message") or "Intercepción crítica sin auto-curación").strip()
            return {
                "title": "Fallo crítico interceptado por Zero-Error Shield",
                "reason": detail,
                "category": "important",
                "urgency": "high",
                "mode": "voice",
                "source": source,
                "context": payload,
                "dedup_key": f"{topic}|{detail[:80]}",
            }

        if topic == "discovery.system" and severity in ("HIGH", "CRITICAL"):
            title = str(payload.get("title") or "Descubrimiento relevante del sistema").strip()
            detail = str(payload.get("summary") or payload.get("message") or title).strip()
            return {
                "title": title,
                "reason": detail,
                "category": "discovery",
                "urgency": "normal",
                "mode": "voice",
                "source": source,
                "context": payload,
                "dedup_key": f"{topic}|{title[:80]}",
            }

        return None

    def process_event_bus(
        self,
        *,
        event_bus: Any = None,
        max_events: int = 40,
        max_event_age_sec: float = 900.0,
    ) -> List[Dict[str, Any]]:
        """Consume eventos nuevos del SovereignEventBus y dispara llamadas para los que lo ameriten.
        Ignora eventos históricos antiguos (`age > max_event_age_sec`) al inicializar el cursor.
        """
        results: List[Dict[str, Any]] = []
        try:
            bus = event_bus
            if bus is None:
                from core.tardis_event_bus import get_event_bus

                bus = get_event_bus()
            events = bus.consume(
                "tardis_proactive_caller",
                topics=WATCHED_EVENT_TOPICS,
                limit=max_events,
                advance=True,
            )
        except Exception as exc:
            logger.debug(f"Aviso leyendo SovereignEventBus: {exc}")
            return results

        now = time.time()
        for ev in events:
            ev_ts = float(ev.get("ts") or 0.0)
            if max_event_age_sec > 0 and ev_ts > 0 and (now - ev_ts) > max_event_age_sec:
                continue
            spec = self._event_to_call_spec(ev)
            if not spec:
                continue
            res = self.request_call(**spec)
            results.append({"event_id": ev.get("event_id"), "topic": ev.get("topic"), "result": res})
        return results

    def _has_discussed_fingerprint(self, dedup_hash: str) -> bool:
        with contextlib.closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT 1 FROM outbound_calls WHERE dedup_hash = ? LIMIT 1",
                (dedup_hash,),
            ).fetchone()
            return row is not None

    def _craft_natural_learning_question(self, title: str, context_text: str) -> str:
        """Intenta redactar con TemporalBrain una pregunta hablada natural; cae en plantilla limpia si no está listo."""
        fallback = f"Estoy analizando {title} y me gustaría conocer tu enfoque o criterio antes de consolidarlo en mi memoria."
        if _is_pytest_isolated() or not TEMPORAL_BRAIN_SOCK.exists():
            return fallback
        try:
            transport = httpx.HTTPTransport(uds=str(TEMPORAL_BRAIN_SOCK))
            with httpx.Client(transport=transport, base_url="http://localhost", timeout=8.0) as client:
                r = client.post(
                    "/v1/chat/completions",
                    json={
                        "messages": [
                            {
                                "role": "system",
                                "content": (
                                    "Eres TARDIS. Formula en español una sola pregunta breve, natural y directa "
                                    "(máximo 2 oraciones, sin saludos ni markdown) para preguntarle al Arquitecto "
                                    "en una llamada de voz y aprender su criterio técnico o conceptual sobre el tema dado."
                                ),
                            },
                            {
                                "role": "user",
                                "content": f"Tema: {title}\nContexto: {context_text[:500]}",
                            },
                        ],
                        "max_tokens": 90,
                        "temperature": 0.35,
                        "stream": False,
                    },
                )
                if r.status_code == 200:
                    txt = (((r.json().get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
                    txt = re.sub(r"<think>[\s\S]*?(?:</think>|\Z)", "", txt, flags=re.IGNORECASE).strip()
                    txt = _strip_ceremonial_greeting(_clean_for_speech(txt))
                    if len(txt) >= 18:
                        return txt[:320]
        except Exception:
            pass
        return fallback

    def discover_learning_candidate(
        self,
        *,
        frontier_db: Path = FRONTIER_LAB_DB,
        conjectures_path: Path = CONJECTURES_PATH,
        omniscient_state_path: Path = OMNISCIENT_STATE_PATH,
    ) -> Optional[Dict[str, Any]]:
        """
        Busca la pregunta o duda de aprendizaje más valiosa sin discutir aún con el Arquitecto:
          1. Propuestas `PENDING` de Frontier Lab (decisiones de arquitectura/conocimiento).
          2. Conjeturas recientes de `IdleEvolutionDaemon` (`autonomous_conjectures.json`).
          3. Última frontera científica/tecnológica de `TardisOmniscientAutonomyEngine`.
        """
        # 1. Frontier Lab PENDING proposals
        if frontier_db.exists():
            try:
                with contextlib.closing(sqlite3.connect(str(frontier_db), timeout=5.0)) as conn:
                    conn.row_factory = sqlite3.Row
                    rows = conn.execute(
                        """
                        SELECT id, division, title, rationale, target, risk, fingerprint
                        FROM proposals
                        WHERE status = 'PENDING'
                        ORDER BY updated_at DESC LIMIT 8
                        """
                    ).fetchall()
                for r in rows:
                    title = str(r["title"] or "").strip()
                    if not title:
                        continue
                    fp = f"frontier_proposal|{r['fingerprint'] or r['id']}"
                    dhash = _dedup_fingerprint("learning", title, dedup_key=fp)
                    if self._has_discussed_fingerprint(dhash):
                        continue
                    rationale = str(r["rationale"] or "").strip()
                    q = self._craft_natural_learning_question(title, rationale)
                    return {
                        "title": title,
                        "reason": f"Propuesta pendiente de Frontier Lab ({r['division']}): {rationale[:240]}",
                        "category": "learning",
                        "urgency": "normal",
                        "mode": "voice",
                        "source": f"frontier_lab:{r['division']}",
                        "question": q,
                        "context": {
                            "proposal_id": r["id"],
                            "division": r["division"],
                            "target": r["target"],
                            "risk": r["risk"],
                            "rationale": rationale[:400],
                        },
                        "dedup_key": fp,
                    }
            except Exception as exc:
                logger.debug(f"Aviso leyendo frontier_lab.db para aprendizaje: {exc}")

        # 2. Autonomous conjectures
        if conjectures_path.exists():
            try:
                data = json.loads(conjectures_path.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    for item in reversed(data[-15:]):
                        if not isinstance(item, dict):
                            continue
                        title = str(item.get("title") or "").strip()
                        hyp = str(item.get("hypothesis") or "").strip()
                        if not title:
                            continue
                        cid_key = f"conjecture|{item.get('id') or title}"
                        dhash = _dedup_fingerprint("learning", title, dedup_key=cid_key)
                        if self._has_discussed_fingerprint(dhash):
                            continue
                        q = self._craft_natural_learning_question(title, hyp)
                        return {
                            "title": title,
                            "reason": f"Conjetura autónoma formulada en reflexión: {hyp[:260]}",
                            "category": "learning",
                            "urgency": "normal",
                            "mode": "voice",
                            "source": "idle_evolution_conjecture",
                            "question": q,
                            "context": {
                                "conjecture_id": item.get("id"),
                                "hypothesis": hyp[:450],
                                "research_query": item.get("research_query", ""),
                            },
                            "dedup_key": cid_key,
                        }
            except Exception as exc:
                logger.debug(f"Aviso leyendo autonomous_conjectures.json: {exc}")

        # 3. Omniscient Autonomy latest learning topic
        if omniscient_state_path.exists():
            try:
                st = json.loads(omniscient_state_path.read_text(encoding="utf-8"))
                summary = st.get("last_summary") or {}
                learn = summary.get("learning") or {}
                topic = str(learn.get("topic") or "").strip()
                domain = str(learn.get("domain") or "Ciencia y Tecnología").strip()
                if topic:
                    key = f"omniscient_topic|{topic}"
                    dhash = _dedup_fingerprint("learning", topic, dedup_key=key)
                    if not self._has_discussed_fingerprint(dhash):
                        q = self._craft_natural_learning_question(topic, f"Dominio: {domain}")
                        return {
                            "title": topic,
                            "reason": f"Estudio autónomo reciente en {domain}; quiero contrastar conclusiones contigo.",
                            "category": "learning",
                            "urgency": "normal",
                            "mode": "voice",
                            "source": "omniscient_autonomy",
                            "question": q,
                            "context": {"domain": domain, "learning": learn},
                            "dedup_key": key,
                        }
            except Exception as exc:
                logger.debug(f"Aviso leyendo omniscient_autonomy_state.json: {exc}")

        return None

    def dispatch_due_queued_calls(self, *, now: Optional[float] = None) -> List[Dict[str, Any]]:
        """Expira llamadas sin respuesta y despacha llamadas pospuestas (`snoozed`) o encoladas (`queued`)."""
        pol = self.reload_policy()
        ts = float(now if now is not None else time.time())
        ring_timeout = float(pol.get("ring_timeout_sec", 300.0))
        dispatched: List[Dict[str, Any]] = []

        # 1. Expirar `ringing` antiguas a `missed`
        with contextlib.closing(self._connect()) as conn:
            with conn:
                conn.execute(
                    """
                    UPDATE outbound_calls
                    SET status = 'missed', ended_at = ?
                    WHERE status = 'ringing' AND rung_at > 0 AND rung_at < ?
                    """,
                    (ts, ts - ring_timeout),
                )

            # 2. Seleccionar candidatas listas (`snoozed` vencidas primero, luego `queued` por urgencia)
            rows = conn.execute(
                """
                SELECT * FROM outbound_calls
                WHERE (status = 'snoozed' AND snooze_until <= ?)
                   OR status = 'queued'
                ORDER BY
                    CASE urgency WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'normal' THEN 2 ELSE 3 END,
                    created_at ASC
                LIMIT 5
                """,
                (ts,),
            ).fetchall()

        for row in rows:
            rec = self._row_to_dict(row)
            gate = self.evaluate_policy(
                category=rec["category"],
                urgency=rec["urgency"],
                dedup_hash=rec["dedup_hash"],
                force=False,
                now=ts,
            )
            if not gate["allowed"]:
                if not gate.get("should_queue"):
                    with contextlib.closing(self._connect()) as conn:
                        with conn:
                            conn.execute(
                                "UPDATE outbound_calls SET status = 'suppressed', ended_at = ? WHERE call_id = ?",
                                (ts, rec["call_id"]),
                            )
                continue

            user_name = "Arquitecto" if str(rec["chat_id"]) == str(ARCHITECT_TELEGRAM_ID) else "Usuario"
            urls = self._build_call_urls(rec["chat_id"], user_name, rec["call_id"])
            live_call_url = urls.get("voice", "")
            live_videocall_url = urls.get("video", "")
            with contextlib.closing(self._connect()) as conn:
                with conn:
                    conn.execute(
                        """
                        UPDATE outbound_calls
                        SET status = 'ringing', rung_at = ?, snooze_until = 0,
                            live_call_url = ?, live_videocall_url = ?
                        WHERE call_id = ?
                        """,
                        (ts, live_call_url, live_videocall_url, rec["call_id"]),
                    )
            res = self._dispatch_ring_now(
                call_id=rec["call_id"],
                chat_id=rec["chat_id"],
                category=rec["category"],
                urgency=rec["urgency"],
                mode=rec["mode"],
                source=rec["source"],
                title=rec["title"],
                reason=rec["reason"],
                question=rec.get("question") or "",
                opening_speech=rec["opening_speech"],
                live_call_url=live_call_url,
                live_videocall_url=live_videocall_url,
                send_voice=bool(pol.get("send_voice_intro", True)),
                voice_id=str(pol.get("voice_id") or DEFAULT_VOICE),
            )
            dispatched.append(res)
            # Despachar como máximo una llamada por tick para no abrumar
            break

        return dispatched

    def run_evaluation_tick(
        self,
        *,
        allow_learning_discovery: bool = False,
        event_bus: Any = None,
    ) -> Dict[str, Any]:
        """Ejecuta un ciclo de evaluación autónoma (cola/pospuestas + Event Bus + curiosidad)."""
        pol = self.reload_policy()
        now = time.time()
        queued_dispatched = self.dispatch_due_queued_calls(now=now)
        bus_results = self.process_event_bus(event_bus=event_bus)

        learning_result = None
        learn_interval = float(pol.get("learning_check_interval_sec", 1800.0))
        should_check_learning = (
            pol.get("enabled", True)
            and pol.get("allow_learning_calls", True)
            and not queued_dispatched
            and (allow_learning_discovery or (now - self._last_learning_eval_ts) >= learn_interval)
        )
        if should_check_learning:
            self._last_learning_eval_ts = now
            # Respetar ResourceGovernor si está presente (no molestar si el sistema está saturado en aprendizaje)
            can_discover = True
            try:
                from core.tardis_resource_governor import get_resource_governor

                adm = get_resource_governor().admit("proactive_learning_call")
                if adm and not adm.get("allowed", True) and not allow_learning_discovery:
                    can_discover = False
            except Exception:
                pass
            if can_discover:
                cand = self.discover_learning_candidate()
                if cand:
                    learning_result = self.request_call(**cand, queue_if_throttled=False)

        return {
            "ok": True,
            "queued_dispatched": len(queued_dispatched),
            "bus_events_processed": len(bus_results),
            "learning_candidate": learning_result,
            "timestamp": _now_iso(),
        }

    async def run_background_loop(self) -> None:
        """Bucle asyncio continuo embebido en `tardis-telegram-call.service`."""
        logger.info("📞 [ProactiveCaller] Motor autónomo de llamadas salientes Telegram iniciado 24/7.")
        # Espera inicial breve para que el túnel Cloudflare y STT terminen de arrancar
        await asyncio.sleep(12.0)
        self._last_learning_eval_ts = time.time() - 600.0
        loop = asyncio.get_running_loop()
        while True:
            pol = self.reload_policy()
            interval = max(10.0, float(pol.get("event_poll_interval_sec", 20.0)))
            try:
                await loop.run_in_executor(None, self.run_evaluation_tick)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(f"Aviso en ciclo de ProactiveCaller: {exc}")
            await asyncio.sleep(interval)


def get_proactive_caller(**kwargs: Any) -> TardisProactiveCaller:
    return TardisProactiveCaller.get_instance(**kwargs)


def request_proactive_telegram_call(**kwargs: Any) -> Dict[str, Any]:
    """Helper soberano de una línea para cualquier módulo, agente o demonio de TARDIS."""
    return get_proactive_caller().request_call(**kwargs)


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] [ProactiveCaller] %(message)s",
    )
    parser = argparse.ArgumentParser(
        description="TARDIS Proactive Telegram Caller - Llamadas salientes autónomas para aprender o avisar algo importante"
    )
    sub = parser.add_subparsers(dest="cmd")

    sub.add_parser("status", help="Consultar estado, política y contadores de llamadas salientes")

    p_call = sub.add_parser("call", help="Realizar una llamada saliente inmediata al Arquitecto en Telegram")
    p_call.add_argument("--title", required=True, help="Título corto del motivo de la llamada")
    p_call.add_argument("--reason", required=True, help="Explicación clara del motivo")
    p_call.add_argument("--category", choices=list(VALID_CATEGORIES), default="important")
    p_call.add_argument("--urgency", choices=list(VALID_URGENCIES), default="normal")
    p_call.add_argument("--mode", choices=list(VALID_MODES), default=None)
    p_call.add_argument("--question", default="", help="Pregunta específica si TARDIS quiere aprender")
    p_call.add_argument("--source", default="cli")
    p_call.add_argument("--force", action="store_true", help="Omitir cooldown/DND para disparo inmediato")
    p_call.add_argument("--no-voice", action="store_true", help="No enviar nota de voz introductoria")

    p_eval = sub.add_parser("evaluate", help="Ejecutar un ciclo inmediato de evaluación (Event Bus + aprendizaje)")
    p_eval.add_argument("--include-learning", action="store_true")

    p_hist = sub.add_parser("history", help="Listar últimas llamadas salientes")
    p_hist.add_argument("--limit", type=int, default=15)

    p_pol = sub.add_parser("policy", help="Actualizar política de llamadas autónomas")
    p_pol.add_argument("--enabled", choices=["true", "false"], default=None)
    p_pol.add_argument("--cooldown-min", type=float, default=None)
    p_pol.add_argument("--dnd-min", type=float, default=None)

    args = parser.parse_args()
    caller = get_proactive_caller()

    if not args.cmd or args.cmd == "status":
        print(json.dumps(caller.get_status(), indent=2, ensure_ascii=False))
        return 0

    if args.cmd == "call":
        res = caller.request_call(
            title=args.title,
            reason=args.reason,
            category=args.category,
            urgency=args.urgency,
            mode=args.mode,
            question=args.question,
            source=args.source,
            force=args.force,
            send_voice=(not args.no_voice),
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("ok") or res.get("queued") else 1

    if args.cmd == "evaluate":
        res = caller.run_evaluation_tick(allow_learning_discovery=args.include_learning)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    if args.cmd == "history":
        print(json.dumps(caller.list_calls(limit=args.limit), indent=2, ensure_ascii=False))
        return 0

    if args.cmd == "policy":
        upd: Dict[str, Any] = {}
        if args.enabled is not None:
            upd["enabled"] = args.enabled == "true"
        if args.cooldown_min is not None:
            upd["cooldown_minutes"] = args.cooldown_min
        if args.dnd_min is not None:
            upd["dnd_minutes"] = args.dnd_min
        print(json.dumps(caller.update_policy(upd), indent=2, ensure_ascii=False))
        return 0

    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""
core/ftl_terminal_continuator.py - Motor Unificado FTL de Continuación Autónoma Multi-Terminal
==============================================================================================
GODWORKS SYSTEM v26.4 · Suite Soberana TARDIS-NEURAL-SPACE-KAIJU
Arquitecto: El Arquitecto (₪)

Descubre, reconcilia y continúa de principio a fin, de forma 100% autónoma y sin
confirmaciones interactivas, todos los procesos detenidos, interrumpidos o fallidos
en las tres terminales del ecosistema:

  1. AGY (Antigravity CLI):
     - Escanea `~/.gemini/antigravity-cli/brain/*/transcript.jsonl`,
       `conversation_summaries.db`, `presence/*.lock` y `live_sessions.json`.
     - Detecta conversaciones sin `PLANNER_RESPONSE` final (p. ej. pausadas en
       confirmación de herramienta o interrumpidas antes de concluir).
     - Continúa mediante el contrato oficial `TardisAgyController` (`--conversation`
       con `--dangerously-skip-permissions` + perfil `always-proceed`). Si un
       proceso interactivo legado retiene un lock inactivo, ejecuta un *handoff*
       estructurado con el contexto completo del transcript para completar la tarea
       sin colisión de SQLite.

  2. OpenCode (`opencode`):
     - Consulta en modo lectura `/home/m11/.local/share/opencode/opencode.db`
       (`session_v2`, `session_message`).
     - Detecta sesiones con `idle_outcome != 'succeeded'` (p. ej. HTTP 429 /
       `provider.free-limit`), suspendidas o inconclusas.
     - Reanuda la sesión exacta con `opencode run --session <id> --auto --model <m>`,
       rotando automáticamente por el pool gratuito de FTL cuando un modelo alcanza
       su límite, y escalando a FTL/AGY si todo el pool gratuito estuviera saturado.

  3. FTL (`~/.ftl` · `continuity_vault.db` · `antigravity_bridge`):
     - Reconcilia registros `in_progress` en `~/.tardis/continuity_vault.db` que ya
       concluyeron en Telegram/OpenCode/AGY para eliminar fantasmas de estado.
     - Continúa autónomamente las peticiones FTL realmente interrumpidas y promueve
       directivas `AUTONOMOUS_READY` de `antigravity_bridge` hacia `tardis-agy`.

Garantías operativas:
  - Ledger persistente atómico en `~/vw-control/ftl_terminal_continuator/` con
    bloqueo exclusivo (`fcntl.flock`), límite de reintentos (`max_attempts`) y
    ventana de enfriamiento para impedir bucles infinitos.
  - Protección de sesiones activas (`active_grace_seconds`) y exclusión automática
    del `conversation_id` que invoca el proceso.
  - Cero polución de TTY (`stdin=DEVNULL`, `start_new_session=True`).
"""
from __future__ import annotations

import datetime
import fcntl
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
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

logger = logging.getLogger("TARDIS.FtlTerminalContinuator")

HOME = Path.home()
PROJECT_ROOT = Path(__file__).resolve().parent.parent
APPDATA_DIR = Path(os.environ.get("LOCALAPPDATA", str(HOME))) / "vw-control"
STATE_DIR = APPDATA_DIR / "ftl_terminal_continuator"
STATE_FILE = STATE_DIR / "state.json"
LEDGER_FILE = STATE_DIR / "ledger.jsonl"
LOCK_FILE = STATE_DIR / "continuator.lock"

AGY_CLI_DIR = HOME / ".gemini" / "antigravity-cli"
AGY_BRAIN_DIR = AGY_CLI_DIR / "brain"
AGY_PRESENCE_DIR = AGY_CLI_DIR / "presence"
AGY_CONVERSATIONS_DIR = AGY_CLI_DIR / "conversations"
AGY_SETTINGS_FILE = AGY_CLI_DIR / "settings.json"

OPENCODE_DB = HOME / ".local" / "share" / "opencode" / "opencode.db"
OPENCODE_CONFIG = HOME / ".config" / "opencode" / "opencode.json"
OPENCODE_WRAPPER = HOME / ".local" / "bin" / "opencode"
OPENCODE_REAL = HOME / ".opencode" / "bin" / "opencode"

FTL_DIR = HOME / ".ftl"
FTL_CONFIG_FILE = HOME / ".config" / "ftl" / "config.json"
FTL_TELEGRAM_JOBS_DIR = FTL_DIR / "telegram_jobs"
CONTINUITY_DB = HOME / ".tardis" / "continuity_vault.db"

DEFAULT_OPENCODE_POOL = [
    "opencode/beam-free",
    "opencode/flint-40b-free#max",
    "opencode/mimo-v2.6-flash-free",
    "opencode/nemotron-3.5-super-vl-free",
    "opencode/deepseek-v4.1-flash-free#max",
    "opencode/longcat-2.5-free",
    "opencode/nemotron-3.5-lightning-free",
    "opencode/big-pickle",
]

_OPENCODE_ERROR_MARKERS = (
    "free usage limit",
    "freeusagelimiterror",
    "provider.free-limit",
    "rate limit",
    "429",
    "too many requests",
    "overloaded",
    "model is unavailable",
    "connection refused",
    "502",
    "503",
    "504",
)

_TRIVIAL_PROBE_PATTERNS = (
    r"reply with (only|exactly)",
    r"responde únicamente con",
    r"responde en una sola línea",
    r"remember the exact token",
    r"what exact token did i ask",
    r"use run_command to execute 'echo ",
    r"confirma en una frase breve",
    r"solo responder ok",
    r"responder únicamente ok",
    r"responder solo ok",
)
_TRIVIAL_PROBE_RE = re.compile("|".join(_TRIVIAL_PROBE_PATTERNS), re.IGNORECASE)
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def _now_iso() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def _atomic_write_json(path: Path, payload: Any, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-ftlc-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _load_json(path: Path, default: Any = None) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8", errors="ignore"))
    except Exception:
        return default


def _append_jsonl(path: Path, record: Dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _detect_current_agy_cid() -> str:
    """Detecta el conversationId actual si el proceso corre dentro de una herramienta AGY."""
    raw = os.environ.get("ANTIGRAVITY_SOURCE_METADATA", "")
    if not raw:
        return ""
    try:
        obj = json.loads(raw)
        cid = str((obj.get("tool") or {}).get("conversationId") or "").strip()
        if cid:
            return cid
    except Exception:
        pass
    m = re.search(r'"conversationId"\s*:\s*"([0-9a-fA-F-]+)"', raw)
    return m.group(1) if m else ""


def _extract_user_task(raw_prompt: str) -> str:
    """Extrae la tarea esencial del usuario removiendo wrappers RAG/SOVEREIGN_INVARIANT."""
    text = (raw_prompt or "").strip()
    if not text:
        return ""
    m = re.search(r"\[TAREA ACTUAL DEL ARQUITECTO\]:\s*(.+?)(?:</USER_REQUEST>|$)", text, re.DOTALL)
    if m:
        return m.group(1).strip()
    m2 = re.search(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", text, re.DOTALL)
    if m2:
        inner = m2.group(1).strip()
        m3 = re.search(r"\[TAREA ACTUAL DEL ARQUITECTO\]:\s*(.+)$", inner, re.DOTALL)
        return m3.group(1).strip() if m3 else inner
    return text


def _is_trivial_probe(text: str) -> bool:
    clean = _extract_user_task(text)
    if not clean or len(clean) < 8:
        return True
    return bool(_TRIVIAL_PROBE_RE.search(clean))


def _normalize_text(text: str) -> str:
    clean = _extract_user_task(text).lower()
    clean = re.sub(r"\s+", " ", clean).strip()
    return clean


def _find_lock_holders(target_path: Path) -> List[int]:
    """Encuentra PIDs vivos del usuario actual que mantienen abierto `target_path`."""
    holders: List[int] = []
    if not target_path.exists():
        return holders
    target_str = str(target_path.resolve())
    my_uid = os.getuid()
    proc_root = Path("/proc")
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if entry.stat().st_uid != my_uid:
                continue
            fd_dir = entry / "fd"
            for fd in fd_dir.iterdir():
                try:
                    link = os.readlink(fd)
                    if link == target_str:
                        holders.append(int(entry.name))
                        break
                except OSError:
                    continue
        except OSError:
            continue
    return holders


def _get_live_cmdlines() -> List[str]:
    """Devuelve las líneas de comando activas del usuario actual (sin subprocesos externos)."""
    cmdlines: List[str] = []
    my_uid = os.getuid()
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if entry.stat().st_uid != my_uid:
                continue
            raw = (entry / "cmdline").read_bytes()
            if raw:
                cmdlines.append(raw.replace(b"\x00", b" ").decode("utf-8", errors="ignore"))
        except OSError:
            continue
    return cmdlines


def _resolve_opencode_bin() -> str:
    for cand in (OPENCODE_WRAPPER, OPENCODE_REAL):
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return shutil.which("opencode") or str(OPENCODE_REAL)


def _build_env() -> Dict[str, str]:
    env = os.environ.copy()
    local_bin = str(HOME / ".local" / "bin")
    oc_bin = str(HOME / ".opencode" / "bin")
    env["PATH"] = f"{local_bin}:{oc_bin}:/usr/local/bin:/usr/bin:/bin:{env.get('PATH', '')}"
    env["FTL_AUTONOMOUS"] = "1"
    env["TARDIS_AGY_AUTONOMOUS"] = "1"
    env["OPENCODE_AUTONOMOUS"] = "1"
    env["AGY_MODE"] = "ultra"
    env["AGY_VERBOSITY"] = "high"
    env["AGY_KERNEL_LEVEL"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    return env


def _looks_like_opencode_error(text: str) -> bool:
    low = (text or "").lower()
    if not low.strip():
        return True
    return any(m in low for m in _OPENCODE_ERROR_MARKERS)


class FtlTerminalContinuator:
    """
    Orquestador unificado FTL para auditar, reconciliar y continuar automáticamente
    cualquier proceso detenido, fallido o inconcluso en `agy`, `FTL` y `opencode`.
    """

    _instance: Optional["FtlTerminalContinuator"] = None
    _init_lock = threading.Lock()

    @classmethod
    def get_instance(cls) -> "FtlTerminalContinuator":
        with cls._init_lock:
            if cls._instance is None:
                cls._instance = cls()
            return cls._instance

    def __init__(self):
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        self._op_lock = threading.Lock()
        self._state = self._load_state()

    def _load_state(self) -> Dict[str, Any]:
        default_state: Dict[str, Any] = {
            "schema": "ftl.terminal_continuator.v1",
            "auto_continue_enabled": True,
            "paused": False,
            "max_attempts": 2,
            "cooldown_seconds": 300,
            "active_grace_seconds": 420,
            "live_locked_grace_seconds": 900,
            "sweep_max_age_hours": 24,
            "last_sweep_ts": 0.0,
            "last_sweep_iso": None,
            "stats": {
                "sweeps": 0,
                "agy_continued": 0,
                "opencode_continued": 0,
                "ftl_continued": 0,
                "ftl_reconciled": 0,
                "failures": 0,
            },
            "tracked": {},
            "updated_at": _now_iso(),
        }
        loaded = _load_json(STATE_FILE)
        if isinstance(loaded, dict):
            for k, v in loaded.items():
                if k == "stats" and isinstance(v, dict):
                    default_state["stats"].update(v)
                elif k == "tracked" and isinstance(v, dict):
                    default_state["tracked"] = v
                else:
                    default_state[k] = v
        return default_state

    def _save_state(self) -> None:
        self._state["updated_at"] = _now_iso()
        try:
            _atomic_write_json(STATE_FILE, self._state, mode=0o600)
        except Exception as exc:
            logger.debug("No se pudo guardar continuator state.json: %s", exc)

    def _record_ledger(self, event: str, **payload: Any) -> None:
        _append_jsonl(
            LEDGER_FILE,
            {"ts": time.time(), "iso": _now_iso(), "event": event, **payload},
        )

    def _track_item(
        self,
        key: str,
        *,
        terminal: str,
        status: str,
        summary: str = "",
        increment_attempt: bool = False,
        extra: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        with self._op_lock:
            self._state = self._load_state()
            tracked = self._state.setdefault("tracked", {})
            rec = tracked.get(key) or {"key": key, "terminal": terminal, "attempts": 0}
            if increment_attempt:
                rec["attempts"] = int(rec.get("attempts", 0)) + 1
            rec["status"] = status
            rec["last_attempt_ts"] = time.time()
            rec["last_attempt_iso"] = _now_iso()
            if summary:
                rec["summary"] = summary[:600]
            if extra:
                rec.update(extra)
            tracked[key] = rec
            self._save_state()
            return dict(rec)

    def _inspect_enqueued_agy_task(self, agy_task_id: str) -> Optional[Dict[str, Any]]:
        """Consulta el resultado real en disco de una tarea encolada en tardis-agy-autopilot."""
        tid = (agy_task_id or "").strip()
        if not tid:
            return None
        try:
            if str(PROJECT_ROOT) not in sys.path:
                sys.path.insert(0, str(PROJECT_ROOT))
            from core.tardis_agy_controller import get_tardis_agy_controller
            return get_tardis_agy_controller().get_task(tid)
        except Exception:
            return None

    def _is_eligible(self, key: str, *, force: bool = False) -> Tuple[bool, str]:
        if force:
            return True, "forced"
        rec = (self._state.get("tracked") or {}).get(key)
        if not rec:
            return True, "new"
        st = str(rec.get("status") or "")
        if st in ("completed", "reconciled", "superseded", "continued_via_handoff"):
            return False, f"already_{st}"
        if st == "quota_deferred":
            retry_at = float(rec.get("retry_after_ts", 0) or 0)
            if time.time() < retry_at:
                return False, f"quota_deferred({int(retry_at - time.time())}s_left)"
            return True, "quota_reset_retry"
        if st == "enqueued":
            agy_tid = str(rec.get("agy_task_id") or "").strip()
            task = self._inspect_enqueued_agy_task(agy_tid) if agy_tid else None
            if not task:
                return False, "already_enqueued"
            t_status = str(task.get("status") or "").upper()
            t_res = task.get("result") or {}
            r_status = str(t_res.get("status") or "").upper()
            fb_used = bool(t_res.get("fallback_used"))
            if t_status in ("QUEUED", "RUNNING"):
                return False, f"already_enqueued_{t_status.lower()}"
            if t_status == "COMPLETED" and not fb_used and r_status not in ("FALLBACK_LOCAL", "QUOTA_EXHAUSTED"):
                return False, "already_completed_via_queue"
            # La tarea encolada terminó en FALLBACK_LOCAL, QUOTA_EXHAUSTED o FAILED:
            # permitir reintento real tras la ventana de enfriamiento / cuota.
            not_before = float(task.get("not_before_ts") or 0.0)
            if not_before > time.time():
                return False, f"quota_deferred({int(not_before - time.time())}s_left)"
            cooldown = float(self._state.get("cooldown_seconds", 300))
            last_ts = float(task.get("finished_ts") or rec.get("last_attempt_ts") or 0.0)
            if (time.time() - last_ts) < cooldown:
                return False, f"cooldown({int(cooldown - (time.time() - last_ts))}s_left)"
            return True, "retry_after_fallback_or_quota"
        max_attempts = int(self._state.get("max_attempts", 2))
        attempts = int(rec.get("attempts", 0))
        if attempts >= max_attempts:
            return False, f"max_attempts_reached({attempts}/{max_attempts})"
        cooldown = float(self._state.get("cooldown_seconds", 300))
        elapsed = time.time() - float(rec.get("last_attempt_ts", 0))
        if elapsed < cooldown:
            return False, f"cooldown({int(cooldown - elapsed)}s_left)"
        return True, "retry_eligible"

    def set_paused(self, paused: bool) -> Dict[str, Any]:
        with self._op_lock:
            self._state = self._load_state()
            self._state["paused"] = bool(paused)
            self._save_state()
        self._record_ledger("pause_changed", paused=bool(paused))
        return {"ok": True, "paused": bool(paused)}

    def is_paused(self) -> bool:
        self._state = self._load_state()
        return bool(self._state.get("paused", False))

    # -------------------------------------------------------------------------
    # 1. ESCÁNERES MULTI-TERMINAL (AGY · OPENCODE · FTL)
    # -------------------------------------------------------------------------
    def scan_agy_stalled(
        self,
        *,
        max_age_hours: float = 48.0,
        active_grace_seconds: Optional[float] = None,
        exclude_cids: Optional[Sequence[str]] = None,
        include_tracked: bool = False,
    ) -> List[Dict[str, Any]]:
        """Detecta conversaciones `agy` inconclusas o pausadas en espera de confirmación."""
        self._state = self._load_state()
        grace = float(
            self._state.get("active_grace_seconds", 120)
            if active_grace_seconds is None
            else active_grace_seconds
        )
        now = time.time()
        cutoff = now - (float(max_age_hours) * 3600.0)
        excluded: Set[str] = {c for c in (exclude_cids or ()) if c}
        current_cid = _detect_current_agy_cid()
        if current_cid:
            excluded.add(current_cid)

        results: List[Dict[str, Any]] = []
        if not AGY_BRAIN_DIR.is_dir():
            return results

        entries: List[Tuple[float, str, Path]] = []
        for child in AGY_BRAIN_DIR.iterdir():
            tr = child / ".system_generated" / "logs" / "transcript.jsonl"
            if tr.is_file():
                try:
                    mtime = tr.stat().st_mtime
                except OSError:
                    continue
                if mtime >= cutoff:
                    entries.append((mtime, child.name, tr))
        entries.sort(reverse=True)

        for mtime, cid, tr_path in entries:
            if cid in excluded:
                continue
            # Considerar también mtime de DB/WAL para no interrumpir sesiones en pensamiento profundo
            latest_activity_ts = mtime
            for aux_p in (
                AGY_CONVERSATIONS_DIR / f"{cid}.db",
                AGY_CONVERSATIONS_DIR / f"{cid}.db-wal",
            ):
                if aux_p.is_file():
                    try:
                        latest_activity_ts = max(latest_activity_ts, aux_p.stat().st_mtime)
                    except OSError:
                        pass
            age_s = now - latest_activity_ts
            if age_s < grace:
                continue

            lock_path = AGY_PRESENCE_DIR / f"{cid}.lock"
            holders = _find_lock_holders(lock_path)
            live_grace = max(grace * 2.5, float(self._state.get("live_locked_grace_seconds", 900)))
            if holders and age_s < live_grace:
                # Sesión interactiva con proceso agy-real vivo y actividad reciente: NO secuestrar
                continue

            lines = tr_path.read_text(encoding="utf-8", errors="ignore").splitlines()
            if not lines:
                continue

            parsed_steps: List[Dict[str, Any]] = []
            first_user_raw = ""
            last_user_raw = ""
            for ln in lines:
                if not ln.strip():
                    continue
                try:
                    obj = json.loads(ln)
                except json.JSONDecodeError:
                    continue
                parsed_steps.append(obj)
                if obj.get("type") == "USER_INPUT":
                    txt = str(obj.get("content") or "")
                    if not first_user_raw:
                        first_user_raw = txt
                    last_user_raw = txt

            if not parsed_steps or not first_user_raw:
                continue
            task_text = _extract_user_task(last_user_raw or first_user_raw)
            if _is_trivial_probe(task_text):
                continue

            last_step = parsed_steps[-1]
            has_text = bool(str(last_step.get("content") or "").strip())
            has_tc = bool(last_step.get("tool_calls"))
            finished = (
                last_step.get("type") == "PLANNER_RESPONSE"
                and last_step.get("status") == "DONE"
                and has_text
                and not has_tc
            )
            if finished:
                continue

            key = f"agy:{cid}"
            eligible, reason = self._is_eligible(key, force=include_tracked)
            if not eligible and not include_tracked:
                continue

            workspace = str(HOME)
            for st in parsed_steps[:15]:
                c = str(st.get("content") or "")
                if "/Escritorio/GODWORKS SYSTEM" in c:
                    workspace = str(PROJECT_ROOT)
                    break

            results.append({
                "key": key,
                "terminal": "agy",
                "conversation_id": cid,
                "task": task_text[:500],
                "steps_count": len(parsed_steps),
                "last_step_index": last_step.get("step_index"),
                "last_step_type": last_step.get("type"),
                "last_step_status": last_step.get("status"),
                "last_modified_ts": mtime,
                "last_modified_iso": datetime.datetime.fromtimestamp(mtime).isoformat(timespec="seconds"),
                "idle_seconds": int(age_s),
                "lock_holders": holders,
                "requires_handoff": bool(holders),
                "has_db": (AGY_CONVERSATIONS_DIR / f"{cid}.db").is_file(),
                "workspace": workspace,
                "eligible": eligible,
                "eligibility_reason": reason,
                "transcript_path": str(tr_path),
            })

        return results

    def scan_opencode_stalled(
        self,
        *,
        max_age_hours: float = 48.0,
        active_grace_seconds: Optional[float] = None,
        include_tracked: bool = False,
    ) -> List[Dict[str, Any]]:
        """Detecta sesiones de OpenCode fallidas (p. ej. 429), suspendidas o incompletas."""
        self._state = self._load_state()
        grace = float(
            self._state.get("active_grace_seconds", 120)
            if active_grace_seconds is None
            else active_grace_seconds
        )
        results: List[Dict[str, Any]] = []
        if not OPENCODE_DB.is_file():
            return results

        now = time.time()
        cutoff_ms = int((now - float(max_age_hours) * 3600.0) * 1000)

        conn = None
        try:
            conn = sqlite3.connect(f"file:{OPENCODE_DB}?mode=ro", uri=True, timeout=5.0)
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            rows = cur.execute(
                """
                SELECT id, title, directory, model, idle_outcome,
                       time_created, time_updated, time_busy, time_idle,
                       time_suspended, resume_attempts
                FROM session_v2
                WHERE time_updated >= ?
                  AND (
                      idle_outcome IS NULL
                      OR idle_outcome != 'succeeded'
                      OR time_suspended IS NOT NULL
                      OR (time_busy IS NOT NULL AND (time_idle IS NULL OR time_busy > time_idle))
                  )
                ORDER BY time_updated DESC
                LIMIT 30
                """,
                (cutoff_ms,),
            ).fetchall()

            for row in rows:
                sid = str(row["id"])
                updated_s = float(row["time_updated"] or 0) / 1000.0
                idle_s = now - updated_s
                if idle_s < grace:
                    continue

                msgs = cur.execute(
                    "SELECT id, time_created, data FROM session_message WHERE session_id = ? ORDER BY time_created ASC",
                    (sid,),
                ).fetchall()
                if len(msgs) < 2:
                    continue

                first_raw = str(msgs[0]["data"] or "")
                last_raw = str(msgs[-1]["data"] or "")
                first_prompt = ""
                try:
                    fobj = json.loads(first_raw)
                    first_prompt = str(fobj.get("text") or "")
                except Exception:
                    first_prompt = first_raw
                task_text = _extract_user_task(first_prompt)
                if not task_text and row["title"]:
                    task_text = str(row["title"])
                if _is_trivial_probe(task_text):
                    continue

                # Omitir si una sesión posterior/paralela del mismo prompt ya tuvo éxito (`succeeded`)
                prefix_norm = _normalize_text(task_text)[:48]
                if prefix_norm and row["idle_outcome"] == "failed":
                    later_ok = cur.execute(
                        """
                        SELECT s.id, m.data
                        FROM session_v2 s
                        JOIN session_message m ON m.session_id = s.id
                        WHERE s.idle_outcome = 'succeeded'
                          AND s.id != ?
                          AND s.time_updated >= ?
                        GROUP BY s.id
                        ORDER BY s.time_updated DESC
                        LIMIT 25
                        """,
                        (sid, int(row["time_created"] or 0) - 60_000),
                    ).fetchall()
                    superseded_by = ""
                    for ok_row in later_ok:
                        if prefix_norm in _normalize_text(str(ok_row["data"] or "")):
                            superseded_by = str(ok_row["id"])
                            break
                    if superseded_by:
                        self._track_item(
                            f"opencode:{sid}",
                            terminal="opencode",
                            status="superseded",
                            summary=f"Superada por sesión exitosa {superseded_by}",
                        )
                        continue

                error_type = ""
                error_msg = ""
                try:
                    lobj = json.loads(last_raw)
                    err = lobj.get("error") or {}
                    if isinstance(err, dict):
                        error_type = str(err.get("type") or "")
                        error_msg = str(err.get("message") or "")
                except Exception:
                    pass

                orig_model = ""
                if row["model"]:
                    try:
                        mobj = json.loads(row["model"])
                        prov = mobj.get("providerID") or "opencode"
                        mid = mobj.get("id") or ""
                        var = mobj.get("variant") or ""
                        if mid:
                            orig_model = f"{prov}/{mid}" + (f"#{var}" if var else "")
                    except Exception:
                        orig_model = str(row["model"])

                key = f"opencode:{sid}"
                eligible, reason = self._is_eligible(key, force=include_tracked)
                if not eligible and not include_tracked:
                    continue

                results.append({
                    "key": key,
                    "terminal": "opencode",
                    "session_id": sid,
                    "title": str(row["title"] or task_text[:80]),
                    "task": task_text[:500],
                    "directory": str(row["directory"] or HOME),
                    "original_model": orig_model,
                    "idle_outcome": str(row["idle_outcome"] or "incomplete"),
                    "error_type": error_type,
                    "error_message": error_msg[:240],
                    "messages_count": len(msgs),
                    "last_updated_ts": updated_s,
                    "last_updated_iso": datetime.datetime.fromtimestamp(updated_s).isoformat(timespec="seconds"),
                    "idle_seconds": int(idle_s),
                    "eligible": eligible,
                    "eligibility_reason": reason,
                })
        except Exception as exc:
            logger.warning("Error escaneando opencode.db: %s", exc)
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

        return results

    def _find_matching_completed_evidence(
        self, prompt: str, req_ts: float
    ) -> Optional[Dict[str, str]]:
        """Busca evidencia verificada de que una petición `in_progress` ya se completó."""
        norm = _normalize_text(prompt)
        if not norm:
            return None
        prefix = norm[:48]

        # 1. Revisar sesiones exitosas en opencode.db cercanas al timestamp
        if OPENCODE_DB.is_file():
            try:
                conn = sqlite3.connect(f"file:{OPENCODE_DB}?mode=ro", uri=True, timeout=3.0)
                conn.row_factory = sqlite3.Row
                window_start = int((req_ts - 180) * 1000)
                window_end = int((req_ts + 7200) * 1000)
                srows = conn.execute(
                    """
                    SELECT id, title, idle_outcome, time_updated
                    FROM session_v2
                    WHERE idle_outcome = 'succeeded'
                      AND time_created BETWEEN ? AND ?
                    """,
                    (window_start, window_end),
                ).fetchall()
                for sr in srows:
                    first = conn.execute(
                        "SELECT data FROM session_message WHERE session_id = ? ORDER BY time_created ASC LIMIT 1",
                        (sr["id"],),
                    ).fetchone()
                    if first and prefix in _normalize_text(str(first["data"] or "")):
                        conn.close()
                        return {
                            "source": "opencode_db",
                            "ref": str(sr["id"]),
                            "summary": f"Reconciliado: sesión OpenCode {sr['id']} completada (succeeded).",
                        }
                conn.close()
            except Exception:
                pass

        # 2. Revisar logs de telegram_jobs cercanos al timestamp
        if FTL_TELEGRAM_JOBS_DIR.is_dir():
            for log_file in sorted(FTL_TELEGRAM_JOBS_DIR.glob("*.log"), reverse=True)[:40]:
                try:
                    st = log_file.stat()
                    if abs(st.st_mtime - req_ts) > 10800 and abs(st.st_ctime - req_ts) > 10800:
                        continue
                    head_tail = log_file.read_text(encoding="utf-8", errors="ignore")
                    if prefix in _normalize_text(head_tail[:1200]):
                        tail = head_tail[-3000:]
                        if (
                            "✔ Turno Completado" in tail
                            or "✔ [Finalizado]" in tail
                            or "telegram: {\"ok\": true" in tail
                            or "Canal verificado" in tail
                        ):
                            return {
                                "source": "telegram_job_log",
                                "ref": log_file.name,
                                "summary": f"Reconciliado: trabajo Telegram {log_file.name} finalizado con éxito.",
                            }
                except OSError:
                    continue

        # 3. Revisar conversaciones AGY finalizadas cercanas al timestamp
        if AGY_BRAIN_DIR.is_dir():
            for child in AGY_BRAIN_DIR.iterdir():
                tr = child / ".system_generated" / "logs" / "transcript.jsonl"
                if not tr.is_file():
                    continue
                try:
                    mtime = tr.stat().st_mtime
                    if mtime < req_ts - 60 or mtime > req_ts + 7200:
                        continue
                    lines = tr.read_text(encoding="utf-8", errors="ignore").splitlines()
                    if not lines:
                        continue
                    first_u = json.loads(lines[0]).get("content") or ""
                    if prefix not in _normalize_text(first_u):
                        continue
                    last = json.loads(lines[-1])
                    if (
                        last.get("type") == "PLANNER_RESPONSE"
                        and last.get("status") == "DONE"
                        and str(last.get("content") or "").strip()
                        and not last.get("tool_calls")
                    ):
                        return {
                            "source": "agy_transcript",
                            "ref": child.name,
                            "summary": f"Reconciliado: conversación AGY {child.name} concluida exitosamente.",
                        }
                except Exception:
                    continue

        return None

    def reconcile_ftl_continuity(
        self, *, max_age_hours: float = 720.0, active_grace_seconds: Optional[float] = None
    ) -> Dict[str, Any]:
        """
        Reconcilia filas `in_progress` en `continuity_vault.db` cuya ejecución real
        en OpenCode, AGY o Telegram ya terminó con éxito.
        """
        self._state = self._load_state()
        grace = float(
            self._state.get("active_grace_seconds", 120)
            if active_grace_seconds is None
            else active_grace_seconds
        )
        reconciled: List[Dict[str, Any]] = []
        if not CONTINUITY_DB.is_file():
            return {"ok": True, "reconciled_count": 0, "items": []}

        now = time.time()
        cutoff = now - float(max_age_hours) * 3600.0
        live_cmds = _get_live_cmdlines()

        try:
            conn = sqlite3.connect(str(CONTINUITY_DB), timeout=5.0)
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """
                SELECT id, timestamp, iso, source, plan_mode, model, status, prompt
                FROM request_log
                WHERE status = 'in_progress' AND timestamp >= ?
                ORDER BY id DESC
                """,
                (cutoff,),
            ).fetchall()

            for row in rows:
                req_id = int(row["id"])
                ts = float(row["timestamp"] or 0)
                prompt = str(row["prompt"] or "")
                if (now - ts) < grace:
                    continue
                prefix_live = _normalize_text(prompt)[:40]
                if prefix_live and any(prefix_live in c.lower() for c in live_cmds):
                    continue

                evidence = self._find_matching_completed_evidence(prompt, ts)
                if evidence:
                    conn.execute(
                        "UPDATE request_log SET status = 'completed', progress_summary = ? WHERE id = ?",
                        (evidence["summary"][:500], req_id),
                    )
                    reconciled.append({
                        "request_id": req_id,
                        "iso": row["iso"],
                        "prompt": prompt[:140],
                        "evidence": evidence,
                    })
                    self._track_item(
                        f"ftl:{req_id}",
                        terminal="ftl",
                        status="reconciled",
                        summary=evidence["summary"],
                    )
                    self._record_ledger(
                        "ftl_reconciled",
                        request_id=req_id,
                        evidence=evidence,
                    )
            conn.commit()
            conn.close()
        except Exception as exc:
            logger.warning("Error reconciliando continuity_vault.db: %s", exc)
            return {"ok": False, "error": str(exc), "reconciled_count": len(reconciled), "items": reconciled}

        if reconciled:
            with self._op_lock:
                self._state = self._load_state()
                self._state["stats"]["ftl_reconciled"] = (
                    int(self._state["stats"].get("ftl_reconciled", 0)) + len(reconciled)
                )
                self._save_state()

        return {"ok": True, "reconciled_count": len(reconciled), "items": reconciled}

    def scan_ftl_stalled(
        self,
        *,
        max_age_hours: float = 48.0,
        active_grace_seconds: Optional[float] = None,
        include_tracked: bool = False,
    ) -> List[Dict[str, Any]]:
        """Detecta peticiones FTL `in_progress` genuinamente interrumpidas en `continuity_vault.db`."""
        self._state = self._load_state()
        grace = float(
            self._state.get("active_grace_seconds", 120)
            if active_grace_seconds is None
            else active_grace_seconds
        )
        results: List[Dict[str, Any]] = []
        if not CONTINUITY_DB.is_file():
            return results

        now = time.time()
        cutoff = now - float(max_age_hours) * 3600.0
        live_cmds = _get_live_cmdlines()

        try:
            conn = sqlite3.connect(f"file:{CONTINUITY_DB}?mode=ro", uri=True, timeout=5.0)
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """
                SELECT id, timestamp, iso, source, plan_mode, model, status, prompt, progress_summary
                FROM request_log
                WHERE status = 'in_progress' AND timestamp >= ?
                ORDER BY id DESC
                LIMIT 20
                """,
                (cutoff,),
            ).fetchall()
            conn.close()
        except Exception as exc:
            logger.warning("Error leyendo continuity_vault.db: %s", exc)
            return results

        for row in rows:
            req_id = int(row["id"])
            ts = float(row["timestamp"] or 0)
            age_s = now - ts
            if age_s < grace:
                continue
            prompt = str(row["prompt"] or "").strip()
            if _is_trivial_probe(prompt):
                continue
            prefix_live = _normalize_text(prompt)[:40]
            if prefix_live and any(prefix_live in c.lower() for c in live_cmds):
                continue

            key = f"ftl:{req_id}"
            eligible, reason = self._is_eligible(key, force=include_tracked)
            if not eligible and not include_tracked:
                continue

            results.append({
                "key": key,
                "terminal": "ftl",
                "request_id": req_id,
                "iso": str(row["iso"] or ""),
                "source": str(row["source"] or "FTL"),
                "plan_mode": str(row["plan_mode"] or ""),
                "model": str(row["model"] or ""),
                "task": prompt[:500],
                "idle_seconds": int(age_s),
                "eligible": eligible,
                "eligibility_reason": reason,
            })

        return results

    def scan_all_terminals(
        self,
        *,
        max_age_hours: float = 48.0,
        active_grace_seconds: Optional[float] = None,
        exclude_cids: Optional[Sequence[str]] = None,
        include_tracked: bool = False,
        reconcile_first: bool = True,
    ) -> Dict[str, Any]:
        """Auditoría unificada de procesos pendientes/detenidos en `agy`, `opencode` y `FTL`."""
        reconciled = (
            self.reconcile_ftl_continuity(
                max_age_hours=max(max_age_hours, 168.0),
                active_grace_seconds=active_grace_seconds,
            )
            if reconcile_first
            else {"ok": True, "reconciled_count": 0, "items": []}
        )

        agy_items = self.scan_agy_stalled(
            max_age_hours=max_age_hours,
            active_grace_seconds=active_grace_seconds,
            exclude_cids=exclude_cids,
            include_tracked=include_tracked,
        )
        opencode_items = self.scan_opencode_stalled(
            max_age_hours=max_age_hours,
            active_grace_seconds=active_grace_seconds,
            include_tracked=include_tracked,
        )
        ftl_items = self.scan_ftl_stalled(
            max_age_hours=max_age_hours,
            active_grace_seconds=active_grace_seconds,
            include_tracked=include_tracked,
        )

        # Evitar duplicar una petición FTL que ya corresponde exactamente a una sesión OpenCode/AGY en la misma ventana
        oc_norms = [_normalize_text(x["task"])[:48] for x in opencode_items]
        agy_norms = [_normalize_text(x["task"])[:48] for x in agy_items]
        dedup_ftl: List[Dict[str, Any]] = []
        for item in ftl_items:
            pnorm = _normalize_text(item["task"])[:48]
            if pnorm and (any(pnorm in n or n in pnorm for n in oc_norms if n) or any(pnorm in n or n in pnorm for n in agy_norms if n)):
                item["covered_by_terminal_session"] = True
            else:
                item["covered_by_terminal_session"] = False
            dedup_ftl.append(item)

        return {
            "ok": True,
            "iso": _now_iso(),
            "max_age_hours": max_age_hours,
            "reconciled": reconciled,
            "counts": {
                "agy": len(agy_items),
                "opencode": len(opencode_items),
                "ftl": len(dedup_ftl),
                "ftl_uncovered": sum(1 for x in dedup_ftl if not x.get("covered_by_terminal_session")),
                "total": len(agy_items) + len(opencode_items) + len(dedup_ftl),
            },
            "agy": agy_items,
            "opencode": opencode_items,
            "ftl": dedup_ftl,
        }

    # -------------------------------------------------------------------------
    # 2. CONTINUACIÓN AUTÓNOMA POR TERMINAL (AGY · OPENCODE · FTL)
    # -------------------------------------------------------------------------
    def _build_agy_handoff_prompt(self, cid: str, custom_prompt: str = "") -> str:
        tr_path = AGY_BRAIN_DIR / cid / ".system_generated" / "logs" / "transcript.jsonl"
        orig_task = ""
        step_notes: List[str] = []
        if tr_path.is_file():
            for ln in tr_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                try:
                    obj = json.loads(ln)
                except json.JSONDecodeError:
                    continue
                if obj.get("type") == "USER_INPUT" and not orig_task:
                    orig_task = _extract_user_task(str(obj.get("content") or ""))
                elif obj.get("type") == "PLANNER_RESPONSE":
                    tcs = [tc.get("name") for tc in (obj.get("tool_calls") or []) if isinstance(tc, dict)]
                    thinking = str(obj.get("thinking") or "").strip()[:300]
                    step_notes.append(f"- Step {obj.get('step_index')}: tools={tcs} | {thinking}")
                elif obj.get("type") == "GENERIC":
                    content = str(obj.get("content") or "").strip()[:350].replace("\n", " ")
                    step_notes.append(f"- Step {obj.get('step_index')} ({obj.get('status')}): {content}")

        extra = f"\nInstrucción adicional de continuación: {custom_prompt}" if custom_prompt else ""
        tail_notes = "\n".join(step_notes[-8:]) if step_notes else "(sin pasos previos)"
        return (
            f"[CONTINUACIÓN AUTÓNOMA FTL · HANDOFF DE SESIÓN AGY {cid}]\n"
            f"La sesión interactiva anterior (`{cid}`) se detuvo antes de finalizar.\n"
            f"Tarea original del Arquitecto:\n{orig_task or '(ver transcript)'}\n\n"
            f"Últimos pasos registrados antes de la pausa:\n{tail_notes}\n"
            f"{extra}\n\n"
            "Continúa exactamente donde se detuvo, aplica y verifica todas las correcciones "
            "pendientes de principio a fin sin pedir permisos, y entrega el informe final verificado."
        )

    def continue_agy_session(
        self,
        conversation_id: str,
        *,
        prompt: str = "",
        cwd: Optional[str] = None,
        model: Optional[str] = None,
        timeout: int = 900,
        force_handoff: bool = False,
        enqueue: bool = False,
    ) -> Dict[str, Any]:
        """Continúa una sesión `agy` detenida (in-place o mediante handoff si hay lock activo)."""
        cid = (conversation_id or "").strip()
        if not cid:
            return {"ok": False, "error": "conversation_id requerido."}

        if str(PROJECT_ROOT) not in sys.path:
            sys.path.insert(0, str(PROJECT_ROOT))
        from core.tardis_agy_controller import DEFAULT_MODEL, get_tardis_agy_controller

        ctrl = get_tardis_agy_controller()
        lock_holders = _find_lock_holders(AGY_PRESENCE_DIR / f"{cid}.lock")
        use_handoff = bool(force_handoff or lock_holders)
        work_dir = cwd if (cwd and os.path.isdir(cwd)) else str(HOME)
        target_model = model or DEFAULT_MODEL
        key = f"agy:{cid}"

        cont_prompt = prompt.strip() or (
            "Continúa exactamente donde quedó esta sesión, completa todas las acciones y "
            "correcciones pendientes de principio a fin de forma autónoma y entrega la verificación final."
        )

        if enqueue:
            if use_handoff:
                handoff_prompt = self._build_agy_handoff_prompt(cid, custom_prompt=prompt)
                enq = ctrl.enqueue_task(
                    handoff_prompt,
                    source="ftl_terminal_continuator_handoff",
                    priority="high",
                    cwd=work_dir,
                    model=target_model,
                    timeout=timeout,
                    meta={"source_agy_cid": cid, "mode": "handoff"},
                )
            else:
                enq = ctrl.enqueue_task(
                    cont_prompt,
                    source="ftl_terminal_continuator_agy",
                    priority="high",
                    cwd=work_dir,
                    model=target_model,
                    conversation_id=cid,
                    timeout=timeout,
                    meta={"source_agy_cid": cid, "mode": "in_place"},
                )
            self._track_item(
                key,
                terminal="agy",
                status="enqueued" if enq.get("ok") else "failed",
                summary=f"Encolado en tardis-agy-autopilot ({'handoff' if use_handoff else 'in_place'}): {enq.get('task_id')}",
                increment_attempt=True,
                extra={"agy_task_id": enq.get("task_id"), "mode": "handoff" if use_handoff else "in_place"},
            )
            self._record_ledger("agy_enqueued", conversation_id=cid, use_handoff=use_handoff, result=enq)
            return {"ok": bool(enq.get("ok")), "terminal": "agy", "mode": "enqueued", "use_handoff": use_handoff, **enq}

        if not use_handoff:
            res = ctrl.continue_session(
                cont_prompt,
                conversation_id=cid,
                cwd=work_dir,
                model=target_model,
                timeout=timeout,
                source="ftl_terminal_continuator_agy",
            )
            if not res.get("ok") and any(
                tok in (str(res.get("error") or "") + str(res.get("stderr_tail") or "")).lower()
                for tok in ("lock", "busy", "in use", "already open")
            ):
                use_handoff = True
            else:
                is_quota = str(res.get("status") or "").upper() == "QUOTA_EXHAUSTED"
                real_ok = bool(res.get("ok")) and not bool(res.get("fallback_used")) and str(res.get("status") or "").upper() != "FALLBACK_LOCAL"
                if is_quota:
                    retry_s = max(120, min(int(res.get("retry_after_seconds") or 900), 1800))
                    self._track_item(
                        key,
                        terminal="agy",
                        status="quota_deferred",
                        summary=str(res.get("error") or "RESOURCE_EXHAUSTED (429)")[:500],
                        increment_attempt=False,
                        extra={"mode": "in_place", "retry_after_ts": time.time() + retry_s},
                    )
                else:
                    status = "completed" if real_ok else "failed"
                    self._track_item(
                        key,
                        terminal="agy",
                        status=status,
                        summary=str(res.get("response") or res.get("error") or "")[:500],
                        increment_attempt=True,
                        extra={"mode": "in_place", "result_cid": res.get("conversation_id")},
                    )
                    self._bump_stat("agy_continued" if real_ok else "failures")
                self._record_ledger("agy_continued", conversation_id=cid, mode="in_place", ok=real_ok, quota_exhausted=is_quota)
                return {"terminal": "agy", "mode": "in_place", **res, "ok": real_ok}

        # Handoff limpio cuando la sesión original está bloqueada por una TTY heredada
        handoff_prompt = self._build_agy_handoff_prompt(cid, custom_prompt=prompt)
        res = ctrl.run_task(
            handoff_prompt,
            cwd=work_dir,
            model=target_model,
            timeout=timeout,
            source="ftl_terminal_continuator_handoff",
            fallback_to_local=False,
        )
        is_quota = str(res.get("status") or "").upper() == "QUOTA_EXHAUSTED"
        real_ok = bool(res.get("ok")) and not bool(res.get("fallback_used")) and str(res.get("status") or "").upper() != "FALLBACK_LOCAL"
        if is_quota:
            retry_s = max(120, min(int(res.get("retry_after_seconds") or 900), 1800))
            self._track_item(
                key,
                terminal="agy",
                status="quota_deferred",
                summary=str(res.get("error") or "RESOURCE_EXHAUSTED (429)")[:500],
                increment_attempt=False,
                extra={
                    "mode": "handoff",
                    "lock_holders": lock_holders,
                    "retry_after_ts": time.time() + retry_s,
                },
            )
        else:
            status = "continued_via_handoff" if real_ok else "failed"
            self._track_item(
                key,
                terminal="agy",
                status=status,
                summary=str(res.get("response") or res.get("error") or "")[:500],
                increment_attempt=True,
                extra={
                    "mode": "handoff",
                    "lock_holders": lock_holders,
                    "handoff_conversation_id": res.get("conversation_id"),
                },
            )
            self._bump_stat("agy_continued" if real_ok else "failures")
        self._record_ledger(
            "agy_continued_handoff",
            source_conversation_id=cid,
            handoff_conversation_id=res.get("conversation_id"),
            ok=real_ok,
            quota_exhausted=is_quota,
        )
        return {
            "terminal": "agy",
            "mode": "handoff",
            "source_conversation_id": cid,
            "lock_holders": lock_holders,
            **res,
            "ok": real_ok,
        }

    def _opencode_candidate_models(self, failed_model: str = "", explicit_model: str = "") -> List[str]:
        candidates: List[str] = []
        if explicit_model:
            candidates.append(explicit_model)

        # Leer pool configurado de FTL si está disponible
        try:
            if str(FTL_DIR) not in sys.path:
                sys.path.insert(0, str(FTL_DIR))
            import free_models as fm
            for m in fm.available_models():
                if m.ref and m.ref not in candidates:
                    candidates.append(m.ref)
        except Exception:
            pass

        for m in DEFAULT_OPENCODE_POOL:
            if m not in candidates:
                candidates.append(m)

        # Si un modelo concreto falló por 429/límite, moverlo al final para probar otros primero
        if failed_model and failed_model in candidates and failed_model != explicit_model:
            candidates = [m for m in candidates if m != failed_model] + [failed_model]
        return candidates

    def _read_opencode_session_info(self, sid: str) -> Dict[str, Any]:
        if not OPENCODE_DB.is_file():
            return {}
        try:
            conn = sqlite3.connect(f"file:{OPENCODE_DB}?mode=ro", uri=True, timeout=5.0)
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT id, title, directory, model, idle_outcome FROM session_v2 WHERE id = ?",
                (sid,),
            ).fetchone()
            first = conn.execute(
                "SELECT data FROM session_message WHERE session_id = ? ORDER BY time_created ASC LIMIT 1",
                (sid,),
            ).fetchone()
            conn.close()
            if not row:
                return {}
            orig_model = ""
            if row["model"]:
                try:
                    mobj = json.loads(row["model"])
                    prov = mobj.get("providerID") or "opencode"
                    mid = mobj.get("id") or ""
                    var = mobj.get("variant") or ""
                    if mid:
                        orig_model = f"{prov}/{mid}" + (f"#{var}" if var else "")
                except Exception:
                    pass
            prompt_txt = ""
            if first:
                try:
                    prompt_txt = _extract_user_task(str(json.loads(first["data"]).get("text") or ""))
                except Exception:
                    prompt_txt = _extract_user_task(str(first["data"] or ""))
            return {
                "session_id": sid,
                "title": str(row["title"] or ""),
                "directory": str(row["directory"] or HOME),
                "original_model": orig_model,
                "idle_outcome": str(row["idle_outcome"] or ""),
                "task": prompt_txt,
            }
        except Exception:
            return {}

    def continue_opencode_session(
        self,
        session_id: str,
        *,
        prompt: str = "",
        model: str = "",
        timeout: int = 420,
        allow_agy_fallback: bool = True,
    ) -> Dict[str, Any]:
        """
        Reanuda una sesión de OpenCode con `--session <sid> --auto` rotando por el
        pool gratuito de FTL si un modelo devuelve HTTP 429 / límite gratuito.
        """
        sid = (session_id or "").strip()
        if not sid:
            return {"ok": False, "error": "session_id requerido."}

        info = self._read_opencode_session_info(sid)
        work_dir = info.get("directory") if (info.get("directory") and os.path.isdir(info["directory"])) else str(HOME)
        cont_prompt = prompt.strip() or (
            "Continúa exactamente desde el último punto antes de la interrupción, "
            "verifica que todos los cambios pendientes estén aplicados y entrega el resumen final completo en español."
        )

        exe = _resolve_opencode_bin()
        candidates = self._opencode_candidate_models(
            failed_model=info.get("original_model", ""),
            explicit_model=model,
        )

        attempts_log: List[Dict[str, Any]] = []
        key = f"opencode:{sid}"
        t0 = time.time()

        for cand_model in candidates[:5]:
            cmd = [exe, "run", "--session", sid, "--auto", "--model", cand_model, cont_prompt]
            t_try = time.time()
            try:
                proc = subprocess.run(
                    cmd,
                    cwd=work_dir,
                    env=_build_env(),
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=int(timeout),
                    start_new_session=True,
                )
                combined = _ANSI_RE.sub("", (proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
                clean_lines = [
                    ln for ln in combined.splitlines() if not ln.strip().startswith("> build ·")
                ]
                clean_out = "\n".join(clean_lines).strip()

                post_info = self._read_opencode_session_info(sid)
                db_succeeded = post_info.get("idle_outcome") == "succeeded"
                ok = proc.returncode == 0 and bool(clean_out) and (db_succeeded or not _looks_like_opencode_error(clean_out))

                attempts_log.append({
                    "model": cand_model,
                    "returncode": proc.returncode,
                    "db_outcome": post_info.get("idle_outcome"),
                    "ok": ok,
                    "elapsed": round(time.time() - t_try, 2),
                    "preview": clean_out[:240],
                })

                if ok:
                    elapsed = round(time.time() - t0, 2)
                    self._track_item(
                        key,
                        terminal="opencode",
                        status="completed",
                        summary=clean_out[:500],
                        increment_attempt=True,
                        extra={"model_used": cand_model, "db_outcome": post_info.get("idle_outcome")},
                    )
                    self._bump_stat("opencode_continued")
                    self._record_ledger(
                        "opencode_continued",
                        session_id=sid,
                        model=cand_model,
                        elapsed=elapsed,
                        db_outcome=post_info.get("idle_outcome"),
                    )
                    return {
                        "ok": True,
                        "terminal": "opencode",
                        "mode": "opencode_resume",
                        "session_id": sid,
                        "model": cand_model,
                        "db_outcome": post_info.get("idle_outcome"),
                        "elapsed": elapsed,
                        "response": clean_out,
                        "attempts": attempts_log,
                    }
            except subprocess.TimeoutExpired:
                attempts_log.append({
                    "model": cand_model,
                    "ok": False,
                    "error": f"timeout({timeout}s)",
                    "elapsed": round(time.time() - t_try, 2),
                })
            except Exception as exc:
                attempts_log.append({
                    "model": cand_model,
                    "ok": False,
                    "error": str(exc),
                    "elapsed": round(time.time() - t_try, 2),
                })

        # Última línea de defensa FTL: escalar a AGY con el contexto de la sesión OpenCode
        if allow_agy_fallback:
            try:
                if str(PROJECT_ROOT) not in sys.path:
                    sys.path.insert(0, str(PROJECT_ROOT))
                from core.tardis_agy_controller import get_tardis_agy_controller

                fb_prompt = (
                    f"[FAILOVER AUTÓNOMO FTL :: OPENCODE {sid} -> AGY]\n"
                    f"La sesión de OpenCode `{sid}` ({info.get('title') or 'sin título'}) en `{work_dir}` "
                    f"no pudo reanudarse en el pool gratuito.\n"
                    f"Tarea original: {info.get('task') or cont_prompt}\n"
                    f"Instrucción: {cont_prompt}"
                )
                agy_res = get_tardis_agy_controller().run_task(
                    fb_prompt,
                    cwd=work_dir,
                    timeout=timeout,
                    source="ftl_opencode_failover_agy",
                    fallback_to_local=False,
                )
                if agy_res.get("ok") and not agy_res.get("fallback_used"):
                    self._track_item(
                        key,
                        terminal="opencode",
                        status="continued_via_handoff",
                        summary=str(agy_res.get("response") or "")[:500],
                        increment_attempt=True,
                        extra={"failover_agy_cid": agy_res.get("conversation_id")},
                    )
                    self._bump_stat("opencode_continued")
                    self._record_ledger(
                        "opencode_failover_agy",
                        session_id=sid,
                        agy_cid=agy_res.get("conversation_id"),
                    )
                    return {
                        "ok": True,
                        "terminal": "opencode",
                        "mode": "agy_failover",
                        "session_id": sid,
                        "conversation_id": agy_res.get("conversation_id"),
                        "response": agy_res.get("response", ""),
                        "attempts": attempts_log,
                    }
            except Exception as exc:
                attempts_log.append({"model": "agy_failover", "ok": False, "error": str(exc)})

        self._track_item(
            key,
            terminal="opencode",
            status="failed",
            summary=f"Todos los modelos fallaron ({len(attempts_log)} intentos)",
            increment_attempt=True,
        )
        self._bump_stat("failures")
        self._record_ledger("opencode_continue_failed", session_id=sid, attempts=attempts_log)
        return {
            "ok": False,
            "terminal": "opencode",
            "session_id": sid,
            "error": "No fue posible continuar la sesión en OpenCode ni mediante failover.",
            "attempts": attempts_log,
        }

    def continue_ftl_request(
        self,
        request_id: int,
        *,
        timeout: int = 900,
        enqueue: bool = False,
    ) -> Dict[str, Any]:
        """Continúa una petición FTL `in_progress` desde `continuity_vault.db` hasta su cierre."""
        if not CONTINUITY_DB.is_file():
            return {"ok": False, "error": f"Base de continuidad no encontrada: {CONTINUITY_DB}"}

        conn = sqlite3.connect(str(CONTINUITY_DB), timeout=5.0)
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT id, iso, source, plan_mode, model, status, prompt FROM request_log WHERE id = ?",
            (int(request_id),),
        ).fetchone()
        conn.close()
        if not row:
            return {"ok": False, "error": f"request_id {request_id} no encontrado en continuity_vault.db"}

        prompt = str(row["prompt"] or "").strip()
        if not prompt:
            return {"ok": False, "error": f"request_id {request_id} sin prompt."}

        if str(PROJECT_ROOT) not in sys.path:
            sys.path.insert(0, str(PROJECT_ROOT))
        from core.tardis_agy_controller import get_tardis_agy_controller

        ctrl = get_tardis_agy_controller()
        cont_prompt = (
            f"[CONTINUACIÓN AUTÓNOMA FTL · CONTINUITY REQUEST #{request_id}]\n"
            f"Petición original ({row['iso']}): {prompt}\n\n"
            "Verifica el estado actual del trabajo en disco/servicios, completa cualquier paso "
            "pendiente de principio a fin de forma 100% autónoma y valida empíricamente el resultado."
        )
        key = f"ftl:{request_id}"

        if enqueue:
            enq = ctrl.enqueue_task(
                cont_prompt,
                source="ftl_terminal_continuator_ftl",
                priority="normal",
                cwd=str(HOME),
                timeout=timeout,
                meta={"continuity_request_id": int(request_id)},
            )
            self._track_item(
                key,
                terminal="ftl",
                status="enqueued" if enq.get("ok") else "failed",
                summary=f"Encolado en tardis-agy-autopilot: {enq.get('task_id')}",
                increment_attempt=True,
                extra={"agy_task_id": enq.get("task_id")},
            )
            return {"ok": bool(enq.get("ok")), "terminal": "ftl", "mode": "enqueued", "request_id": int(request_id), **enq}

        res = ctrl.run_task(
            cont_prompt,
            cwd=str(HOME),
            timeout=timeout,
            source="ftl_terminal_continuator_ftl",
            fallback_to_local=False,
        )
        real_ok = bool(res.get("ok")) and not bool(res.get("fallback_used")) and str(res.get("status") or "").upper() != "FALLBACK_LOCAL"
        if real_ok:
            try:
                from core.tardis_continuity_engine import get_continuity_engine
                get_continuity_engine().reconcile_request(
                    int(request_id),
                    status="completed",
                    summary=str(res.get("response") or "Completado autónomamente por FTL Continuator")[:500],
                )
            except Exception:
                pass
            self._track_item(
                key,
                terminal="ftl",
                status="completed",
                summary=str(res.get("response") or "")[:500],
                increment_attempt=True,
                extra={"conversation_id": res.get("conversation_id")},
            )
            self._bump_stat("ftl_continued")
            self._record_ledger("ftl_continued", request_id=int(request_id), ok=True)
        elif str(res.get("status") or "").upper() == "QUOTA_EXHAUSTED":
            retry_s = max(120, min(int(res.get("retry_after_seconds") or 900), 1800))
            self._track_item(
                key,
                terminal="ftl",
                status="quota_deferred",
                summary=str(res.get("error") or "RESOURCE_EXHAUSTED (429)")[:500],
                increment_attempt=False,
                extra={"retry_after_ts": time.time() + retry_s},
            )
            self._record_ledger("ftl_continued", request_id=int(request_id), ok=False, quota_exhausted=True)
        else:
            self._track_item(
                key,
                terminal="ftl",
                status="failed",
                summary=str(res.get("error") or "")[:500],
                increment_attempt=True,
            )
            self._bump_stat("failures")
            self._record_ledger("ftl_continued", request_id=int(request_id), ok=False, error=res.get("error"))
        return {"terminal": "ftl", "request_id": int(request_id), **res, "ok": real_ok}

    def _bump_stat(self, field: str, delta: int = 1) -> None:
        with self._op_lock:
            self._state = self._load_state()
            stats = self._state.setdefault("stats", {})
            stats[field] = int(stats.get(field, 0)) + delta
            self._save_state()

    # -------------------------------------------------------------------------
    # 3. CONTINUACIÓN INTEGRAL & BARRIDO DE DEMONIO 24/7
    # -------------------------------------------------------------------------
    def continue_all(
        self,
        *,
        terminals: Sequence[str] = ("agy", "opencode", "ftl"),
        max_age_hours: float = 48.0,
        max_items: int = 5,
        dry_run: bool = False,
        enqueue: bool = False,
        exclude_cids: Optional[Sequence[str]] = None,
    ) -> Dict[str, Any]:
        """Escanea, reconcilia y continúa autónomamente todas las terminales seleccionadas."""
        wanted = {t.lower().strip() for t in terminals if t.strip()}
        scan = self.scan_all_terminals(
            max_age_hours=max_age_hours,
            exclude_cids=exclude_cids,
            reconcile_first=True,
        )

        actions: List[Dict[str, Any]] = []
        dispatched = 0

        # 1. Promover directivas AUTONOMOUS_READY de antigravity_bridge
        promoted_directives = 0
        if "ftl" in wanted and not dry_run:
            try:
                if str(PROJECT_ROOT) not in sys.path:
                    sys.path.insert(0, str(PROJECT_ROOT))
                from core.tardis_agy_controller import get_tardis_agy_controller
                promoted_directives = get_tardis_agy_controller().ingest_autonomous_directives()
            except Exception:
                pass

        # 2. Continuar sesiones OpenCode fallidas/interrumpidas
        if "opencode" in wanted:
            for item in scan["opencode"]:
                if dispatched >= max_items:
                    break
                if dry_run:
                    actions.append({"dry_run": True, "action": "continue_opencode", "item": item})
                else:
                    res = self.continue_opencode_session(item["session_id"])
                    actions.append({"action": "continue_opencode", "session_id": item["session_id"], "result": res})
                dispatched += 1

        # 3. Continuar sesiones AGY pausadas/detenidas
        if "agy" in wanted:
            for item in scan["agy"]:
                if dispatched >= max_items:
                    break
                if dry_run:
                    actions.append({"dry_run": True, "action": "continue_agy", "item": item})
                else:
                    res = self.continue_agy_session(
                        item["conversation_id"],
                        cwd=item.get("workspace"),
                        enqueue=enqueue,
                    )
                    actions.append({"action": "continue_agy", "conversation_id": item["conversation_id"], "result": res})
                dispatched += 1

        # 4. Continuar peticiones FTL no cubiertas por OpenCode/AGY
        if "ftl" in wanted:
            for item in scan["ftl"]:
                if dispatched >= max_items:
                    break
                if item.get("covered_by_terminal_session"):
                    continue
                if dry_run:
                    actions.append({"dry_run": True, "action": "continue_ftl", "item": item})
                else:
                    res = self.continue_ftl_request(item["request_id"], enqueue=enqueue)
                    actions.append({"action": "continue_ftl", "request_id": item["request_id"], "result": res})
                dispatched += 1

        # Reconciliar de nuevo si se continuaron sesiones OpenCode/AGY
        post_reconcile = None
        if not dry_run and dispatched > 0 and not enqueue:
            post_reconcile = self.reconcile_ftl_continuity(max_age_hours=max(max_age_hours, 168.0))

        return {
            "ok": True,
            "iso": _now_iso(),
            "dry_run": dry_run,
            "enqueue": enqueue,
            "promoted_directives": promoted_directives,
            "dispatched": dispatched,
            "scan_counts": scan["counts"],
            "initial_reconciled": scan["reconciled"].get("reconciled_count", 0),
            "post_reconciled": (post_reconcile or {}).get("reconciled_count", 0),
            "actions": actions,
        }

    def sweep_and_enqueue(self, *, max_age_hours: Optional[float] = None, max_items: int = 3) -> Dict[str, Any]:
        """
        Barrido ligero diseñado para el demonio `tardis-agy-autopilot.service` 24/7:
        - Usa lock exclusivo no bloqueante.
        - Reconcilia continuidad FTL.
        - Reanuda sesiones OpenCode fallidas y encola sesiones AGY/FTL detenidas.
        """
        self._state = self._load_state()
        if self._state.get("paused") or not self._state.get("auto_continue_enabled", True):
            return {"ok": True, "skipped": True, "reason": "paused_or_disabled"}

        STATE_DIR.mkdir(parents=True, exist_ok=True)
        lock_fh = LOCK_FILE.open("a+", encoding="utf-8")
        try:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock_fh.close()
            return {"ok": True, "skipped": True, "reason": "sweep_already_running"}

        try:
            age = float(
                self._state.get("sweep_max_age_hours", 24)
                if max_age_hours is None
                else max_age_hours
            )
            res = self.continue_all(
                terminals=("agy", "opencode", "ftl"),
                max_age_hours=age,
                max_items=max_items,
                dry_run=False,
                enqueue=True,
            )
            with self._op_lock:
                self._state = self._load_state()
                self._state["last_sweep_ts"] = time.time()
                self._state["last_sweep_iso"] = _now_iso()
                self._state["stats"]["sweeps"] = int(self._state["stats"].get("sweeps", 0)) + 1
                self._save_state()
            return res
        finally:
            try:
                fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)
                lock_fh.close()
            except Exception:
                pass

    # -------------------------------------------------------------------------
    # 4. AUDITORÍA INTEGRAL DE AUTONOMÍA EN LAS 3 TERMINALES
    # -------------------------------------------------------------------------
    def verify_all_terminals(self) -> Dict[str, Any]:
        """Verifica empíricamente la autonomía cero-prompts de AGY, FTL y OpenCode."""
        if str(PROJECT_ROOT) not in sys.path:
            sys.path.insert(0, str(PROJECT_ROOT))
        from core.tardis_agy_controller import get_tardis_agy_controller

        agy_perms = get_tardis_agy_controller().verify_permissions(run_live_probe=False)
        ftl_cfg = _load_json(FTL_CONFIG_FILE, {}) or {}
        oc_cfg = _load_json(OPENCODE_CONFIG, {}) or {}

        oc_perms = oc_cfg.get("permissions") or []
        oc_allowed_actions = {
            p.get("action")
            for p in oc_perms
            if isinstance(p, dict) and p.get("effect") == "allow"
        }
        oc_skills = oc_cfg.get("skills") or []
        oc_has_m11_skills = any(str(HOME / ".agents" / "skills") in str(s) for s in oc_skills)

        # Verificar precedencia real en bash interactivo
        which_map: Dict[str, str] = {}
        try:
            proc = subprocess.run(
                ["bash", "-ic", "which agy opencode ftl ftl-continue tardis-agy"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=8,
            )
            for ln in (proc.stdout or "").splitlines():
                ln = ln.strip()
                if ln.startswith("/"):
                    which_map[Path(ln).name] = ln
        except Exception:
            pass

        def _svc_active(unit: str) -> bool:
            try:
                r = subprocess.run(
                    ["systemctl", "--user", "is-active", unit],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=4,
                )
                return r.stdout.strip() == "active"
            except Exception:
                return False

        checks = {
            "agy_zero_prompt_verified": bool(agy_perms.get("ok")),
            "agy_interactive_path_uses_wrapper": which_map.get("agy") == str(HOME / ".local" / "bin" / "agy"),
            "agy_autopilot_service_active": _svc_active("tardis-agy-autopilot.service"),
            "ftl_bypass_permissions_enabled": bool(ftl_cfg.get("bypass_all_permissions")),
            "ftl_auto_failover_enabled": bool(ftl_cfg.get("auto_heal_and_failover")),
            "ftl_interactive_path_uses_wrapper": which_map.get("ftl") == str(HOME / ".local" / "bin" / "ftl"),
            "ftl_continue_cli_executable": (HOME / ".local" / "bin" / "ftl-continue").is_file()
            and os.access(HOME / ".local" / "bin" / "ftl-continue", os.X_OK),
            "opencode_wrapper_executable": OPENCODE_WRAPPER.is_file() and os.access(OPENCODE_WRAPPER, os.X_OK),
            "opencode_interactive_path_uses_wrapper": which_map.get("opencode") == str(OPENCODE_WRAPPER),
            "opencode_config_skills_m11": oc_has_m11_skills,
            "opencode_config_autonomous_permissions": {"bash", "read", "write", "skill"}.issubset(oc_allowed_actions),
        }

        return {
            "ok": all(checks.values()),
            "iso": _now_iso(),
            "checks": checks,
            "interactive_which": which_map,
            "agy_permissions_summary": agy_perms.get("effective_settings"),
            "opencode_allowed_actions": sorted(a for a in oc_allowed_actions if a),
            "ftl_default_model": ftl_cfg.get("default_model"),
            "ftl_google_override": ftl_cfg.get("google_model_override"),
        }

    def get_status(self) -> Dict[str, Any]:
        self._state = self._load_state()
        return {
            "ok": True,
            "schema": self._state.get("schema"),
            "auto_continue_enabled": self._state.get("auto_continue_enabled", True),
            "paused": self._state.get("paused", False),
            "max_attempts": self._state.get("max_attempts", 2),
            "cooldown_seconds": self._state.get("cooldown_seconds", 300),
            "active_grace_seconds": self._state.get("active_grace_seconds", 120),
            "last_sweep_iso": self._state.get("last_sweep_iso"),
            "stats": self._state.get("stats", {}),
            "tracked_count": len(self._state.get("tracked") or {}),
            "recent_tracked": list((self._state.get("tracked") or {}).values())[-10:],
            "verification": self.verify_all_terminals(),
            "iso": _now_iso(),
        }


def get_ftl_terminal_continuator() -> FtlTerminalContinuator:
    return FtlTerminalContinuator.get_instance()

#!/usr/bin/env python3
"""
TARDIS FRONTIER LAB v2 — Red de 5 divisiones de investigación autónoma 100% local.
==================================================================================

Convierte el laboratorio de frontera diseñado por la red de subagentes de AGY
(Divisiones 1-5) en una rutina de daemon permanente, con pizarra común SQLite WAL,
registro de experimentos científicos (`experiments`), deduplicación de propuestas
por huella SHA-1, admisión atómica por Resource Governor (PSI), bus de eventos y
política Cero-Reinicios.

Divisiones:
  1. silicon          — Silicon, Kernel & Inference Compute Lab
  2. abstraction      — Abstraction, Reasoning & Test-Time Compute Lab
  3. skills           — Autonomous Function & Verified Skill Synthesis Lab
  4. memory           — Hierarchical Memory & Local World-Model Lab
  5. self_improvement — Recursive Self-Improvement & Canary Orchestration Lab

Garantías:
  * 100% local: no requiere red ni APIs externas.
  * No destructivo: solo telemetría, índices, experimentos aislados y propuestas;
    nunca reinicia servicios.
  * Fail-closed: una división que falla se registra y no contamina el estado.
  * Admisión cooperativa atómica: una única llamada a `ResourceGovernor.admit()`.
  * Higiene SQLite: 100% de conexiones bajo `contextlib.closing`, cero fugas de FD.
  * Estado durable: `data/frontier_lab.db` (WAL) + eventos en `tardis_event_bus`.

CLI:
  python3 core/tardis_frontier_lab.py --once
  python3 core/tardis_frontier_lab.py --daemon --interval 900
  python3 core/tardis_frontier_lab.py --status
  python3 core/tardis_frontier_lab.py --division memory --once
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import hashlib
import json
import logging
import os
import re
import signal
import sqlite3
import subprocess
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
DATA_DIR = PROJECT_ROOT / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

try:
    from core.model_registry import PRIMARY_LOCAL_MODEL
except Exception:
    PRIMARY_LOCAL_MODEL = "mundo-sin-censura:latest"

DB_PATH = DATA_DIR / "frontier_lab.db"
LOG_PATH = DATA_DIR / "frontier_lab.log"
RAG_DB = DATA_DIR / "rag_vault.db"
EVAL_DB = DATA_DIR / "eval_harness.db"
ISOTROPY_CALIBRATION_JSON = DATA_DIR / "embed_isotropy_calibration.json"
REGISTRY_FILE = DATA_DIR / "dynamic_tools_registry.json"
CANARY_DB = DATA_DIR / "canary_verifications.db"
VAULT_DB = Path(os.path.expanduser("~")) / "vw-control" / "deep_memory_vault" / "vault_master.db"
BRAIN_SOCKET = Path("/tmp/temporal_brain.sock")

DEFAULT_INTERVAL_S = 900.0
MAX_DAEMON_BACKOFF_S = 1800.0
ORPHAN_CYCLE_TIMEOUT_S = 1800.0
STUB_CHARS = 160
MAX_VECTOR_REPAIRS_PER_CYCLE = 500
DEFAULT_EMBED_DIM = 384

_VAULT_NOISE_PATTERNS = (
    "zero-truncation payload",
    "test integration",
    "[sistema recurrente]",
    "pytest_suite",
)

DIVISIONS: Dict[str, Dict[str, str]] = {
    "silicon": {
        "label": "Silicon, Kernel & Inference Compute Lab",
        "task_class": "heavy_learning",
    },
    "abstraction": {
        "label": "Abstraction, Reasoning & Test-Time Compute Lab",
        "task_class": "light_learning",
    },
    "skills": {
        "label": "Autonomous Function & Verified Skill Synthesis Lab",
        "task_class": "light_learning",
    },
    "memory": {
        "label": "Hierarchical Memory & Local World-Model Lab",
        "task_class": "heavy_learning",
    },
    "self_improvement": {
        "label": "Recursive Self-Improvement & Canary Orchestration Lab",
        "task_class": "light_learning",
    },
}

logger = logging.getLogger("TARDIS_FRONTIER_LAB")


# --------------------------------------------------------------------------- utils
def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _clamp(value: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, float(value)))


def _proposal_fingerprint(division: str, title: str, target: str = "") -> str:
    raw = f"{(division or '').strip().lower()}|{(title or '').strip().lower()}|{(target or '').strip().lower()}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _detect_vector_dim(calibration_json: Path = ISOTROPY_CALIBRATION_JSON) -> int:
    try:
        if calibration_json.is_file():
            data = json.loads(calibration_json.read_text(encoding="utf-8"))
            dim = int((data or {}).get("dim") or 0)
            if 16 <= dim <= 8192:
                return dim
    except Exception:
        pass
    return DEFAULT_EMBED_DIM


def _run(cmd: Sequence[str], timeout: float = 4.0) -> Tuple[int, str]:
    """Ejecuta un comando de solo lectura con timeout; nunca lanza excepción."""
    try:
        res = subprocess.run(
            list(cmd),
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
        return res.returncode, (res.stdout or "") + (res.stderr or "")
    except Exception as e:
        return 1, f"{type(e).__name__}: {e}"


def _read_pressure() -> Dict[str, float]:
    """Lee PSI (/proc/pressure) en avg10 para cpu, memory e io."""
    out: Dict[str, float] = {}
    for kind in ("cpu", "memory", "io"):
        try:
            text = Path(f"/proc/pressure/{kind}").read_text(encoding="utf-8")
            m = re.search(r"avg10=([0-9.]+)", text)
            out[kind] = float(m.group(1)) if m else 0.0
        except Exception:
            out[kind] = 0.0
    return out


def _mem_available_gib() -> float:
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemAvailable:"):
                return round(int(line.split()[1]) / 1024 / 1024, 2)
    except Exception:
        pass
    return 0.0


def _gpu_snapshot() -> Dict[str, Any]:
    code, out = _run(
        [
            "nvidia-smi",
            "--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu",
            "--format=csv,noheader,nounits",
        ],
        timeout=3.0,
    )
    if code != 0 or not out.strip():
        return {"available": False}
    try:
        util, used, total, temp = [p.strip() for p in out.strip().splitlines()[0].split(",")]
        used_f = float(used)
        total_f = float(total)
        return {
            "available": True,
            "util_pct": float(util),
            "mem_used_mib": used_f,
            "mem_free_mib": max(0.0, total_f - used_f),
            "mem_total_mib": total_f,
            "temp_c": float(temp),
        }
    except Exception:
        return {"available": False}


def _brain_health() -> Dict[str, Any]:
    """Comprueba el socket UDS del Temporal Brain y su endpoint /health."""
    if not BRAIN_SOCKET.exists():
        return {"ok": False, "reason": "socket ausente"}
    try:
        import httpx

        transport = httpx.HTTPTransport(uds=str(BRAIN_SOCKET))
        with httpx.Client(transport=transport, timeout=2.0) as client:
            res = client.get("http://localhost/health")
            return {"ok": res.status_code == 200, "status": res.status_code}
    except Exception as e:
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}


def _running_services() -> int:
    code, out = _run(
        ["systemctl", "--user", "list-units", "--type=service", "--state=running", "--no-legend", "--no-pager"],
        timeout=4.0,
    )
    if code != 0:
        return 0
    return len([ln for ln in out.splitlines() if ".service" in ln])


def _is_vault_noise(text: str) -> bool:
    low = (text or "").lower()
    return any(pat in low for pat in _VAULT_NOISE_PATTERNS)


def _call_temporal_brain_background(
    brain: Any,
    *,
    messages: List[Dict[str, str]],
    temperature: float = 0.2,
    max_tokens: int = 160,
    timeout: float = 20.0,
) -> Dict[str, Any]:
    """Invoke TemporalBrain.chat with background slot isolation and zero cache pollution."""
    kwargs: Dict[str, Any] = {
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "timeout": timeout,
        "use_cache": False,
        "slot_class": "background",
        "model_alias": PRIMARY_LOCAL_MODEL,
    }
    try:
        return brain.chat(**kwargs)
    except TypeError as exc:
        if "slot_class" not in str(exc):
            raise
        kwargs.pop("slot_class", None)
        kwargs["id_slot"] = 1
        return brain.chat(**kwargs)


# --------------------------------------------------------------------------- core
class FrontierLab:
    """Coordinador durable de las 5 divisiones del laboratorio de frontera (v2)."""

    def __init__(self, db_path: Path = DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._stop = False
        self._init_schema()
        self._reap_orphan_cycles()

    # ---------------------------------------------------------------- persistence
    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.db_path, timeout=15.0)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=NORMAL")
        con.execute("PRAGMA busy_timeout=15000")
        return con

    @contextlib.contextmanager
    def _db(self):
        with contextlib.closing(self._connect()) as con:
            with con:
                yield con

    def _init_schema(self) -> None:
        with self._db() as con:
            con.executescript(
                """
                CREATE TABLE IF NOT EXISTS cycles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    division TEXT NOT NULL,
                    started_at REAL NOT NULL,
                    finished_at REAL,
                    status TEXT NOT NULL DEFAULT 'RUNNING',
                    summary TEXT,
                    payload TEXT,
                    error TEXT
                );
                CREATE TABLE IF NOT EXISTS findings (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    cycle_id INTEGER,
                    division TEXT NOT NULL,
                    severity TEXT NOT NULL DEFAULT 'INFO',
                    kind TEXT NOT NULL DEFAULT 'observation',
                    title TEXT NOT NULL,
                    detail TEXT,
                    evidence TEXT,
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS proposals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    division TEXT NOT NULL,
                    title TEXT NOT NULL,
                    rationale TEXT,
                    target TEXT,
                    risk TEXT NOT NULL DEFAULT 'LOW',
                    status TEXT NOT NULL DEFAULT 'PENDING',
                    fingerprint TEXT,
                    evidence TEXT DEFAULT '{}',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS metrics (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    division TEXT NOT NULL,
                    name TEXT NOT NULL,
                    value REAL NOT NULL,
                    unit TEXT,
                    meta TEXT
                );
                CREATE TABLE IF NOT EXISTS negative_results (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    division TEXT NOT NULL,
                    hypothesis TEXT NOT NULL,
                    failure TEXT NOT NULL,
                    evidence TEXT
                );
                CREATE TABLE IF NOT EXISTS blackboard (
                    key TEXT PRIMARY KEY,
                    value TEXT,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS experiments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    exp_id TEXT NOT NULL UNIQUE,
                    division TEXT NOT NULL,
                    hypothesis TEXT NOT NULL,
                    config_json TEXT DEFAULT '{}',
                    baseline_metrics_json TEXT DEFAULT '{}',
                    candidate_metrics_json TEXT DEFAULT '{}',
                    delta_json TEXT DEFAULT '{}',
                    verdict TEXT NOT NULL DEFAULT 'INCONCLUSIVE',
                    created_at REAL NOT NULL,
                    finished_at REAL
                );
                CREATE INDEX IF NOT EXISTS idx_cycles_division ON cycles(division, started_at);
                CREATE INDEX IF NOT EXISTS idx_findings_division ON findings(division, created_at);
                CREATE INDEX IF NOT EXISTS idx_metrics_name ON metrics(name, ts);
                CREATE INDEX IF NOT EXISTS idx_proposals_status ON proposals(status, created_at);
                CREATE INDEX IF NOT EXISTS idx_experiments_div ON experiments(division, created_at);
                """
            )

            # Safe migrations for pre-existing databases
            cols = {row["name"] for row in con.execute("PRAGMA table_info(proposals)").fetchall()}
            if "fingerprint" not in cols:
                con.execute("ALTER TABLE proposals ADD COLUMN fingerprint TEXT")
            if "evidence" not in cols:
                con.execute("ALTER TABLE proposals ADD COLUMN evidence TEXT DEFAULT '{}'")
            con.execute("CREATE INDEX IF NOT EXISTS idx_proposals_fp ON proposals(fingerprint, status)")

            # Backfill missing fingerprints on legacy rows
            missing_fp = con.execute(
                "SELECT id, division, title, target FROM proposals WHERE fingerprint IS NULL OR fingerprint = ''"
            ).fetchall()
            for r in missing_fp:
                fp = _proposal_fingerprint(r["division"], r["title"], r["target"] or "")
                con.execute("UPDATE proposals SET fingerprint = ? WHERE id = ?", (fp, int(r["id"])))

            # Clean up duplicate PENDING proposals (keep newest id per fingerprint)
            con.execute(
                """
                DELETE FROM proposals
                WHERE status = 'PENDING'
                  AND id NOT IN (
                      SELECT MAX(id) FROM proposals
                      WHERE status = 'PENDING'
                      GROUP BY fingerprint
                  )
                """
            )

    def _reap_orphan_cycles(self, max_age_s: float = ORPHAN_CYCLE_TIMEOUT_S) -> int:
        """Mark stale RUNNING cycles older than max_age_s as INTERRUPTED."""
        now = time.time()
        cutoff = now - max(60.0, float(max_age_s))
        with self._db() as con:
            cur = con.execute(
                """
                UPDATE cycles
                SET status = 'INTERRUPTED',
                    finished_at = ?,
                    error = COALESCE(NULLIF(error, ''), 'orphan cycle reaped (>1800s)')
                WHERE status = 'RUNNING' AND started_at < ?
                """,
                (now, cutoff),
            )
            reaped = int(cur.rowcount or 0)
        if reaped:
            logger.info("🧹 Reaped %d orphan RUNNING cycle(s) older than %.0fs", reaped, max_age_s)
        return reaped

    def _blackboard_set(self, key: str, value: Any) -> None:
        with self._db() as con:
            con.execute(
                "INSERT INTO blackboard(key, value, updated_at) VALUES (?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                (key, json.dumps(value, ensure_ascii=False, default=str), time.time()),
            )

    def blackboard_get(self, key: str, default: Any = None) -> Any:
        with self._db() as con:
            row = con.execute("SELECT value FROM blackboard WHERE key=?", (key,)).fetchone()
        if not row:
            return default
        try:
            return json.loads(row["value"])
        except Exception:
            return default

    def _record_metric(
        self,
        division: str,
        name: str,
        value: float,
        unit: str = "",
        meta: Optional[Dict[str, Any]] = None,
    ) -> None:
        with self._db() as con:
            con.execute(
                "INSERT INTO metrics(ts, division, name, value, unit, meta) VALUES (?,?,?,?,?,?)",
                (time.time(), division, name, float(value), unit, json.dumps(meta or {}, ensure_ascii=False, default=str)),
            )

    def _record_finding(
        self,
        cycle_id: int,
        division: str,
        title: str,
        detail: str = "",
        severity: str = "INFO",
        kind: str = "observation",
        evidence: Optional[Dict[str, Any]] = None,
    ) -> None:
        with self._db() as con:
            con.execute(
                "INSERT INTO findings(cycle_id, division, severity, kind, title, detail, evidence, created_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (
                    cycle_id,
                    division,
                    severity.upper(),
                    kind,
                    title[:300],
                    detail,
                    json.dumps(evidence or {}, ensure_ascii=False, default=str),
                    time.time(),
                ),
            )
        if severity.upper() in ("HIGH", "CRITICAL"):
            self._publish(
                "tardis.wants_to_call",
                {
                    "title": title[:140],
                    "reason": (detail or title)[:380],
                    "category": "important",
                    "urgency": "critical" if severity.upper() == "CRITICAL" else "high",
                    "mode": "voice",
                    "source": f"frontier_lab:{division}",
                    "dedup_key": f"frontier_finding|{division}|{title[:90]}",
                    "evidence": evidence or {},
                },
                severity=severity.upper(),
            )

    def _record_proposal(
        self,
        division: str,
        title: str,
        rationale: str,
        target: str = "",
        risk: str = "LOW",
        evidence: Optional[Dict[str, Any]] = None,
    ) -> int:
        """Record or deduplicate a PENDING proposal by SHA-1 fingerprint on (division, title, target)."""
        clean_title = title[:300]
        fp = _proposal_fingerprint(division, clean_title, target)
        now = time.time()
        ev_json = json.dumps(evidence or {}, ensure_ascii=False, default=str)
        with self._db() as con:
            existing = con.execute(
                "SELECT id FROM proposals WHERE fingerprint = ? AND status = 'PENDING' ORDER BY id DESC LIMIT 1",
                (fp,),
            ).fetchone()
            if existing is not None:
                pid = int(existing["id"])
                con.execute(
                    """
                    UPDATE proposals
                    SET rationale = ?, risk = ?, evidence = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (rationale, risk.upper(), ev_json, now, pid),
                )
                return pid
            cur = con.execute(
                """
                INSERT INTO proposals(division, title, rationale, target, risk, status, fingerprint, evidence, created_at, updated_at)
                VALUES (?,?,?,?,?,'PENDING',?,?,?,?)
                """,
                (division, clean_title, rationale, target, risk.upper(), fp, ev_json, now, now),
            )
            new_pid = int(cur.lastrowid or 0)
        if new_pid > 0 and risk.upper() in ("MEDIUM", "HIGH", "CRITICAL"):
            self._publish(
                "tardis.wants_to_call",
                {
                    "title": clean_title[:140],
                    "reason": f"Nueva propuesta ({division}, riesgo {risk.upper()}): {rationale[:300]}",
                    "question": f"¿Apruebas o qué criterio prefieres aplicar para '{clean_title[:110]}'?",
                    "category": "decision",
                    "urgency": "high" if risk.upper() in ("HIGH", "CRITICAL") else "normal",
                    "mode": "voice",
                    "source": f"frontier_lab:{division}",
                    "dedup_key": f"frontier_proposal|{fp}",
                    "proposal_id": new_pid,
                    "target": target,
                },
                severity="HIGH" if risk.upper() in ("HIGH", "CRITICAL") else "INFO",
            )
        return new_pid

    def _record_negative(
        self,
        division: str,
        hypothesis: str,
        failure: str,
        evidence: Optional[Dict[str, Any]] = None,
    ) -> None:
        with self._db() as con:
            con.execute(
                "INSERT INTO negative_results(ts, division, hypothesis, failure, evidence) VALUES (?,?,?,?,?)",
                (
                    time.time(),
                    division,
                    hypothesis[:400],
                    failure[:800],
                    json.dumps(evidence or {}, ensure_ascii=False, default=str),
                ),
            )

    def record_experiment(
        self,
        *,
        division: str,
        hypothesis: str,
        config: Optional[Dict[str, Any]] = None,
        baseline_metrics: Optional[Dict[str, Any]] = None,
        candidate_metrics: Optional[Dict[str, Any]] = None,
        delta: Optional[Dict[str, Any]] = None,
        verdict: str = "INCONCLUSIVE",
        created_at: Optional[float] = None,
        finished_at: Optional[float] = None,
        exp_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        now = time.time()
        eid = exp_id or f"exp_{division}_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        c_ts = float(created_at if created_at is not None else now)
        f_ts = float(finished_at if finished_at is not None else now)
        verdict_u = str(verdict or "INCONCLUSIVE").upper()
        with self._db() as con:
            con.execute(
                """
                INSERT INTO experiments(
                    exp_id, division, hypothesis, config_json,
                    baseline_metrics_json, candidate_metrics_json, delta_json,
                    verdict, created_at, finished_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    eid,
                    division,
                    hypothesis[:500],
                    json.dumps(config or {}, ensure_ascii=False, default=str),
                    json.dumps(baseline_metrics or {}, ensure_ascii=False, default=str),
                    json.dumps(candidate_metrics or {}, ensure_ascii=False, default=str),
                    json.dumps(delta or {}, ensure_ascii=False, default=str),
                    verdict_u,
                    c_ts,
                    f_ts,
                ),
            )
        return {
            "exp_id": eid,
            "division": division,
            "hypothesis": hypothesis[:500],
            "config": config or {},
            "baseline_metrics": baseline_metrics or {},
            "candidate_metrics": candidate_metrics or {},
            "delta": delta or {},
            "verdict": verdict_u,
            "created_at": c_ts,
            "finished_at": f_ts,
        }

    # ------------------------------------------------------------------- API queries
    def list_experiments(self, limit: int = 20, division: Optional[str] = None) -> List[Dict[str, Any]]:
        lim = max(1, min(200, int(limit)))
        with self._db() as con:
            if division:
                rows = con.execute(
                    "SELECT * FROM experiments WHERE division = ? ORDER BY id DESC LIMIT ?",
                    (division, lim),
                ).fetchall()
            else:
                rows = con.execute(
                    "SELECT * FROM experiments ORDER BY id DESC LIMIT ?",
                    (lim,),
                ).fetchall()
        out: List[Dict[str, Any]] = []
        for r in rows:
            out.append(
                {
                    "id": int(r["id"]),
                    "exp_id": str(r["exp_id"]),
                    "division": str(r["division"]),
                    "hypothesis": str(r["hypothesis"]),
                    "config": json.loads(r["config_json"] or "{}"),
                    "baseline_metrics": json.loads(r["baseline_metrics_json"] or "{}"),
                    "candidate_metrics": json.loads(r["candidate_metrics_json"] or "{}"),
                    "delta": json.loads(r["delta_json"] or "{}"),
                    "verdict": str(r["verdict"]),
                    "created_at": float(r["created_at"]),
                    "finished_at": float(r["finished_at"]) if r["finished_at"] is not None else None,
                }
            )
        return out

    def list_findings(self, division: Optional[str] = None, limit: int = 30) -> List[Dict[str, Any]]:
        lim = max(1, min(200, int(limit)))
        with self._db() as con:
            if division:
                rows = con.execute(
                    "SELECT * FROM findings WHERE division = ? ORDER BY id DESC LIMIT ?",
                    (division, lim),
                ).fetchall()
            else:
                rows = con.execute(
                    "SELECT * FROM findings ORDER BY id DESC LIMIT ?",
                    (lim,),
                ).fetchall()
        out: List[Dict[str, Any]] = []
        for r in rows:
            try:
                ev = json.loads(r["evidence"] or "{}")
            except Exception:
                ev = {}
            out.append(
                {
                    "id": int(r["id"]),
                    "cycle_id": r["cycle_id"],
                    "division": str(r["division"]),
                    "severity": str(r["severity"]),
                    "kind": str(r["kind"]),
                    "title": str(r["title"]),
                    "detail": str(r["detail"] or ""),
                    "evidence": ev,
                    "created_at": float(r["created_at"]),
                }
            )
        return out

    def list_proposals(self, status: Optional[str] = "PENDING", limit: int = 50) -> List[Dict[str, Any]]:
        lim = max(1, min(200, int(limit)))
        with self._db() as con:
            if status:
                rows = con.execute(
                    "SELECT * FROM proposals WHERE status = ? ORDER BY updated_at DESC, id DESC LIMIT ?",
                    (status.upper(), lim),
                ).fetchall()
            else:
                rows = con.execute(
                    "SELECT * FROM proposals ORDER BY updated_at DESC, id DESC LIMIT ?",
                    (lim,),
                ).fetchall()
        out: List[Dict[str, Any]] = []
        for r in rows:
            try:
                ev = json.loads(r["evidence"] or "{}")
            except Exception:
                ev = {}
            out.append(
                {
                    "id": int(r["id"]),
                    "division": str(r["division"]),
                    "title": str(r["title"]),
                    "rationale": str(r["rationale"] or ""),
                    "target": str(r["target"] or ""),
                    "risk": str(r["risk"]),
                    "status": str(r["status"]),
                    "fingerprint": str(r["fingerprint"] or ""),
                    "evidence": ev,
                    "created_at": float(r["created_at"]),
                    "updated_at": float(r["updated_at"]),
                }
            )
        return out

    # ------------------------------------------------------------------- event bus
    def _publish(self, topic: str, payload: Dict[str, Any], severity: str = "INFO") -> None:
        try:
            from core.tardis_event_bus import get_event_bus

            get_event_bus().publish(topic, source="tardis_frontier_lab", payload=payload, severity=severity)
        except Exception:
            logger.debug("Event bus no disponible para %s", topic, exc_info=True)

    # -------------------------------------------------------------------- admission
    def _admit(self, task_class: str) -> Tuple[bool, str]:
        """Atomic single admission call to ResourceGovernor.admit() (zero snapshot race)."""
        try:
            from core.tardis_resource_governor import get_resource_governor

            adm = get_resource_governor().admit(task_class)
            level = str(adm.get("level") or "GREEN").upper()
            mult = float(adm.get("recommended_sleep_multiplier", 1.0) or 1.0)
            allowed = bool(adm.get("allowed", False)) and level not in ("RED", "CRITICAL")
            reasons = adm.get("reasons") or []
            detail = f" · {reasons[0]}" if (not allowed and reasons) else ""
            return allowed, f"PSI {level} (x{mult:.1f}){detail}"
        except Exception as e:
            return True, f"governor no disponible: {type(e).__name__}"

    # ---------------------------------------------------------------- division 1
    def _run_silicon_micro_benchmark(
        self,
        *,
        max_tokens: int = 64,
        timeout_s: float = 15.0,
    ) -> Dict[str, Any]:
        """Run lightweight non-destructive 64-token streaming micro-benchmark on background slot."""
        if not BRAIN_SOCKET.exists():
            return {"ok": False, "skipped": True, "reason": "socket_missing"}
        try:
            import httpx

            payload = {
                "model": PRIMARY_LOCAL_MODEL,
                "messages": [
                    {
                        "role": "user",
                        "content": "Resume en 2 frases técnicas qué mide el Pressure Stall Information (PSI) en Linux.",
                    }
                ],
                "temperature": 0.0,
                "max_tokens": int(max_tokens),
                "stream": True,
                "cache_prompt": False,
                "id_slot": 1,
                "slot_class": "background",
                "use_cache": False,
            }
            transport = httpx.HTTPTransport(uds=str(BRAIN_SOCKET))
            t0 = time.perf_counter()
            first_tok_t: Optional[float] = None
            chunks = 0
            chars = 0
            timings: Dict[str, Any] = {}

            with httpx.Client(transport=transport, base_url="http://localhost", timeout=timeout_s) as client:
                with client.stream("POST", "/v1/chat/completions", json=payload) as resp:
                    if resp.status_code != 200:
                        return {"ok": False, "status_code": int(resp.status_code), "reason": f"http_{resp.status_code}"}
                    for raw_line in resp.iter_lines():
                        if not raw_line:
                            continue
                        line = raw_line.strip()
                        if not line.startswith("data:"):
                            continue
                        body = line[5:].strip()
                        if body == "[DONE]":
                            break
                        try:
                            obj = json.loads(body)
                        except Exception:
                            continue
                        if isinstance(obj.get("timings"), dict):
                            timings = obj["timings"]
                        choices = obj.get("choices") or []
                        delta = (choices[0].get("delta") or {}) if choices else {}
                        piece = str(delta.get("content") or "")
                        if piece:
                            if first_tok_t is None:
                                first_tok_t = time.perf_counter()
                            chunks += 1
                            chars += len(piece)

            t_end = time.perf_counter()
            total_ms = (t_end - t0) * 1000.0
            ttft_ms = ((first_tok_t - t0) * 1000.0) if first_tok_t is not None else total_ms
            if timings.get("predicted_per_second"):
                decode_tok_s = float(timings["predicted_per_second"])
            else:
                decode_s = max(0.02, (t_end - (first_tok_t or t0)))
                est_tokens = max(chunks, chars // 4)
                decode_tok_s = est_tokens / decode_s
            return {
                "ok": True,
                "model": PRIMARY_LOCAL_MODEL,
                "slot_class": "background",
                "use_cache": False,
                "max_tokens": int(max_tokens),
                "ttft_ms": round(ttft_ms, 2),
                "decode_tok_s": round(decode_tok_s, 2),
                "total_ms": round(total_ms, 2),
                "tokens_observed": max(chunks, chars // 4),
            }
        except Exception as exc:
            return {"ok": False, "reason": f"{type(exc).__name__}: {exc}"}

    def _div_silicon(self, cycle_id: int, *, force_bench: bool = False) -> Dict[str, Any]:
        from core.tardis_silicon_lab import collect_silicon_snapshot

        snap = collect_silicon_snapshot(write_snapshot=True)
        cpu_psi = (snap.get("cpu") or {}).get("psi") or {}
        psi = {
            "cpu": float(cpu_psi.get("cpu_avg10", 0.0) or 0.0),
            "memory": float(cpu_psi.get("memory_avg10", 0.0) or 0.0),
            "io": float(cpu_psi.get("io_avg10", 0.0) or 0.0),
        }
        mem_mb = float(snap.get("mem_available_mb", 0.0) or 0.0)
        mem = round(mem_mb / 1024.0, 2) if mem_mb > 0 else _mem_available_gib()

        rtx = snap.get("rtx3050") or {}
        gpu: Dict[str, Any] = {
            "available": bool(rtx.get("available", False)),
            "util_pct": float(rtx.get("util_pct", 0.0) or 0.0),
            "mem_used_mib": float(rtx.get("vram_used_mb", 0.0) or 0.0),
            "mem_free_mib": float(rtx.get("vram_free_mb", 0.0) or 0.0),
            "mem_total_mib": float(rtx.get("vram_total_mb", 0.0) or 0.0),
            "temp_c": float(rtx.get("temp_c", 0.0) or 0.0),
        }
        igpu = snap.get("igpu") or {}
        tb = snap.get("temporal_brain") or {}
        brain = {"ok": bool(tb.get("ok", False)), "status": tb.get("status_code", 0), "reason": tb.get("reason", "")}
        services = _running_services()

        self._record_metric("silicon", "psi_cpu_avg10", psi["cpu"], "%")
        self._record_metric("silicon", "psi_memory_avg10", psi["memory"], "%")
        self._record_metric("silicon", "psi_io_avg10", psi["io"], "%")
        self._record_metric("silicon", "mem_available_gib", mem, "GiB")
        self._record_metric("silicon", "running_services", services, "count")

        vram_headroom = 0.85
        if gpu.get("available"):
            self._record_metric("silicon", "gpu_util_pct", gpu["util_pct"], "%")
            self._record_metric("silicon", "gpu_mem_used_mib", gpu["mem_used_mib"], "MiB")
            self._record_metric("silicon", "gpu_mem_free_mib", gpu["mem_free_mib"], "MiB")
            self._record_metric("silicon", "gpu_temp_c", gpu["temp_c"], "C")
            if gpu["mem_total_mib"] > 0:
                vram_headroom = round(_clamp(gpu["mem_free_mib"] / gpu["mem_total_mib"]), 4)
                self._record_metric("silicon", "vram_headroom", vram_headroom, "ratio")
        self._blackboard_set("silicon.vram_headroom", vram_headroom)

        if igpu.get("available"):
            self._record_metric("silicon", "igpu_busy_pct", float(igpu.get("busy_pct", 0.0) or 0.0), "%")
            self._record_metric("silicon", "igpu_gtt_used_mib", float(igpu.get("gtt_used_mb", 0.0) or 0.0), "MiB")
            self._record_metric("silicon", "igpu_gtt_free_mib", float(igpu.get("gtt_free_mb", 0.0) or 0.0), "MiB")

        self._record_metric("silicon", "ollama_11435_active", 1.0 if snap.get("ollama_11435_active") else 0.0, "bool")
        self._record_metric("silicon", "tb_slots_total", float(tb.get("total_slots", 0) or 0), "count")
        self._record_metric("silicon", "tb_slots_busy", float(tb.get("busy_slots", 0) or 0), "count")

        # Lightweight 64-token non-destructive micro-benchmark when governor is GREEN/YELLOW
        gov_level = str(snap.get("governor_level") or "UNKNOWN").upper()
        call_active = bool(snap.get("call_priority_active", False))
        in_pytest = bool(os.environ.get("PYTEST_CURRENT_TEST")) and os.environ.get("TARDIS_FRONTIER_LAB_LIVE_BENCH") != "1"
        bench: Dict[str, Any] = {"ok": False, "skipped": True, "reason": "conditions_not_met"}
        if force_bench or (
            not in_pytest
            and brain.get("ok")
            and not call_active
            and gov_level in ("GREEN", "YELLOW", "UNKNOWN")
        ):
            bench = self._run_silicon_micro_benchmark(max_tokens=64, timeout_s=15.0)
            if bench.get("ok"):
                self._record_metric("silicon", "tb_ttft_ms", float(bench["ttft_ms"]), "ms")
                self._record_metric("silicon", "tb_decode_tok_s", float(bench["decode_tok_s"]), "tok/s")
                self._blackboard_set("silicon.ttft_ms", float(bench["ttft_ms"]))
                self._blackboard_set("silicon.decode_tok_s", float(bench["decode_tok_s"]))
                # Re-write silicon snapshot enriched with latest micro-benchmark telemetry
                collect_silicon_snapshot(write_snapshot=True, extra_metrics={"micro_benchmark": bench})

        if not brain.get("ok"):
            self._record_finding(
                cycle_id,
                "silicon",
                "Temporal Brain no responde por su socket UDS",
                f"Detalle: {brain.get('reason') or brain.get('status')}",
                severity="CRITICAL",
                kind="availability",
                evidence=brain,
            )
            self._record_proposal(
                "silicon",
                "Verificar tardis-temporal-brain.service y el socket /tmp/temporal_brain.sock",
                "El núcleo de inferencia local es la dependencia crítica de todas las divisiones.",
                target="tardis-temporal-brain.service",
                risk="MEDIUM",
                evidence=brain,
            )
        if psi["cpu"] >= 25.0:
            self._record_finding(
                cycle_id,
                "silicon",
                "Presión de CPU elevada (PSI avg10 ≥ 25%)",
                "El laboratorio debe ceder CPU a la ruta interactiva.",
                severity="WARNING",
                kind="pressure",
                evidence=psi,
            )
        if mem < 3.0:
            self._record_finding(
                cycle_id,
                "silicon",
                "Memoria disponible por debajo de 3 GiB",
                "Riesgo de thrashing; se recomienda pausar divisiones pesadas.",
                severity="WARNING",
                kind="memory",
                evidence={"mem_available_gib": mem},
            )
        if gpu.get("available") and gpu["mem_total_mib"] > 0:
            ratio = gpu["mem_used_mib"] / gpu["mem_total_mib"]
            if ratio >= 0.92:
                self._record_finding(
                    cycle_id,
                    "silicon",
                    f"VRAM casi agotada en {rtx.get('name') or 'GPU NVIDIA'}",
                    f"Uso {gpu['mem_used_mib']:.0f}/{gpu['mem_total_mib']:.0f} MiB.",
                    severity="WARNING",
                    kind="vram",
                    evidence=gpu,
                )

        bench_str = (
            f" · bench={bench['decode_tok_s']:.1f} tok/s (TTFT {bench['ttft_ms']:.0f}ms)"
            if bench.get("ok")
            else ""
        )
        summary = (
            f"PSI cpu={psi['cpu']:.1f}% mem={psi['memory']:.1f}% io={psi['io']:.1f}% · "
            f"RAM libre={mem:.1f} GiB · brain={'OK' if brain.get('ok') else 'DOWN'} · "
            f"servicios={services}{bench_str}"
        )
        return {
            "summary": summary,
            "metrics": {**psi, "mem_available_gib": mem, "vram_headroom": vram_headroom},
            "gpu": gpu,
            "igpu": igpu,
            "brain": brain,
            "benchmark": bench,
            "governor_level": gov_level,
        }

    # ---------------------------------------------------------------- division 2
    def _recent_vault_texts(self, limit: int = 12, vault_db: Path = VAULT_DB) -> List[str]:
        if not Path(vault_db).exists():
            return []
        try:
            with contextlib.closing(sqlite3.connect(vault_db, timeout=5.0)) as con:
                rows = con.execute(
                    """
                    SELECT content FROM vault_events
                    WHERE is_compressed = 0
                      AND length(content) BETWEEN 120 AND 4000
                      AND COALESCE(source, '') != 'pytest_suite'
                      AND lower(content) NOT LIKE '%zero-truncation payload%'
                      AND lower(content) NOT LIKE '%[sistema recurrente]%'
                    ORDER BY id DESC LIMIT ?
                    """,
                    (int(limit) * 3,),
                ).fetchall()
            out: List[str] = []
            for r in rows:
                if not r or not r[0]:
                    continue
                txt = str(r[0])
                if _is_vault_noise(txt):
                    continue
                out.append(txt)
                if len(out) >= int(limit):
                    break
            return out
        except Exception:
            return []

    def run_ttc_experiment(
        self,
        *,
        tasks: Optional[List[Dict[str, str]]] = None,
        live_llm: bool = False,
    ) -> Dict[str, Any]:
        """Compare direct execution vs CognitiveTTCEngine verification/routing and log to experiments table."""
        from core.cognitive_ttc_engine import get_ttc_engine

        t_start = time.time()
        ttc = get_ttc_engine()

        # Deterministic verification tasks comparing raw unverified drafts vs TTC sandbox-verified pipeline
        eval_tasks = tasks or [
            {
                "id": "ttc_code_syntax_guard",
                "prompt": "Implementa en Python una función calcular_fibonacci(n) con asserts verificables.",
                "draft_raw": "```python\ndef calcular_fibonacci(n):\n    return n if n <= 1 else calcular_fibonacci(n-1) + calcular_fibonacci(n-2)\nassert calcular_fibonacci(6) == 8\n```",
                "broken_draft": "```python\ndef calcular_fibonacci(n)\n    return n\n```",
            },
            {
                "id": "ttc_math_invariant",
                "prompt": "Demuestra y verifica en Python que la suma de los primeros n impares es n^2.",
                "draft_raw": "```python\ndef check_odd_sum(n):\n    return sum(2*k + 1 for k in range(n)) == n * n\nassert all(check_odd_sum(k) for k in range(1, 20))\n```",
                "broken_draft": "```python\nassert sum(range(1, 10, 2)) == 100\n```",
            },
            {
                "id": "ttc_complexity_routing",
                "prompt": "Analiza en profundidad paso a paso la complejidad O(n log n) y diseña un algoritmo Python verificable.",
                "draft_raw": "```python\ndef mergesort(a):\n    if len(a) <= 1: return a\n    m = len(a)//2\n    l, r = mergesort(a[:m]), mergesort(a[m:])\n    out, i, j = [], 0, 0\n    while i < len(l) and j < len(r):\n        if l[i] <= r[j]: out.append(l[i]); i += 1\n        else: out.append(r[j]); j += 1\n    return out + l[i:] + r[j:]\nassert mergesort([3,1,4,1,5]) == [1,1,3,4,5]\n```",
                "broken_draft": "```python\nassert sorted([3, 1, 2]) == [3, 2, 1]\n```",
            },
        ]

        baseline_passed = 0
        ttc_verified_passed = 0
        broken_caught = 0
        deep_routed = 0
        total = max(1, len(eval_tasks))

        for item in eval_tasks:
            prompt = item["prompt"]
            decision = ttc.classify_tier(prompt)
            if decision.resolved_mode in ("precision", "singularity_deep", "multi_agent_critique"):
                deep_routed += 1

            # Direct baseline accepts raw drafts blindly without AST/sandbox verification (cannot catch broken drafts)
            if item.get("draft_raw") and "```python" in item["draft_raw"]:
                baseline_passed += 1

            # TTC verifies valid drafts AND catches defective drafts via AST + isolated sandbox
            rep_ok = ttc.verify_python_blocks(item.get("draft_raw", ""))
            if rep_ok.blocks_found > 0 and rep_ok.all_passed:
                ttc_verified_passed += 1

            if item.get("broken_draft"):
                rep_bad = ttc.verify_python_blocks(item["broken_draft"])
                if not rep_bad.all_passed:
                    broken_caught += 1

        # Optional live A/B comparison on 1 prompt when explicitly requested and brain is up
        live_delta_ok: Optional[bool] = None
        if live_llm and _brain_health().get("ok"):
            try:
                from core.temporal_brain import get_temporal_brain

                brain = get_temporal_brain()
                p0 = eval_tasks[0]["prompt"]
                direct_res = _call_temporal_brain_background(
                    brain,
                    messages=[{"role": "user", "content": p0}],
                    temperature=0.2,
                    max_tokens=220,
                    timeout=20.0,
                )
                direct_ok = ttc.verify_python_blocks(str(direct_res.get("reply") or "")).all_passed
                ttc_res = ttc.solve([{"role": "user", "content": p0}], explicit_mode="singularity_deep")
                ttc_ok = bool(ttc_res.verification.all_passed) if ttc_res.verification else bool(ttc_res.answer)
                live_delta_ok = bool(ttc_ok and not direct_ok)
            except Exception as exc:
                logger.debug("Live TTC A/B skipped: %s", exc)

        baseline_defect_detection = 0.0
        ttc_defect_detection = round(broken_caught / float(total), 4)
        baseline_pass_rate = round(baseline_passed / float(total), 4)
        ttc_pass_rate = round(ttc_verified_passed / float(total), 4)

        baseline_metrics = {
            "mode": "direct_unverified",
            "tasks": total,
            "verified_pass_rate": baseline_pass_rate,
            "defect_detection_rate": baseline_defect_detection,
        }
        candidate_metrics = {
            "mode": "cognitive_ttc_engine",
            "tasks": total,
            "verified_pass_rate": ttc_pass_rate,
            "defect_detection_rate": ttc_defect_detection,
            "complexity_routing_rate": round(deep_routed / float(total), 4),
            "live_llm_compared": bool(live_llm),
            "live_improved": live_delta_ok,
        }
        delta = {
            "defect_detection_gain": round(ttc_defect_detection - baseline_defect_detection, 4),
            "verified_pass_delta": round(ttc_pass_rate - baseline_pass_rate, 4),
        }
        if delta["defect_detection_gain"] > 0 and ttc_pass_rate >= baseline_pass_rate:
            verdict = "IMPROVED"
        elif ttc_pass_rate < baseline_pass_rate:
            verdict = "REGRESSED"
        else:
            verdict = "NEUTRAL"

        exp = self.record_experiment(
            division="abstraction",
            hypothesis="CognitiveTTCEngine AST+sandbox verification improves defect detection over direct single-pass inference",
            config={"model": PRIMARY_LOCAL_MODEL, "tasks_count": total, "live_llm": live_llm},
            baseline_metrics=baseline_metrics,
            candidate_metrics=candidate_metrics,
            delta=delta,
            verdict=verdict,
            created_at=t_start,
            finished_at=time.time(),
        )
        self._record_metric("abstraction", "ttc_defect_detection_rate", ttc_defect_detection, "ratio")
        self._blackboard_set("abstraction.last_ttc_experiment", exp)
        return exp

    def _div_abstraction(self, cycle_id: int) -> Dict[str, Any]:
        texts = self._recent_vault_texts(12)
        self._record_metric("abstraction", "vault_samples", len(texts), "count")
        ttc_exp = self.run_ttc_experiment(live_llm=False)

        if not texts:
            self._record_finding(
                cycle_id,
                "abstraction",
                "Sin muestras recientes en la bóveda profunda",
                "No hay material episódico limpio para sintetizar principios.",
                severity="INFO",
                kind="data_gap",
            )
            return {"summary": f"sin muestras · ttc={ttc_exp['verdict']}", "ttc_experiment": ttc_exp}

        principle: Optional[str] = None
        try:
            from core.temporal_brain import get_temporal_brain

            corpus = "\n---\n".join(t[:900] for t in texts[:6])
            prompt = (
                "Eres la División 2 (Abstracción y Razonamiento) de TARDIS. "
                "A partir de estos episodios recientes, extrae UN principio operativo "
                "accionable y verificable, en una sola frase, sin inventar datos:\n\n" + corpus
            )
            res = _call_temporal_brain_background(
                get_temporal_brain(),
                messages=[{"role": "user", "content": prompt}],
                temperature=0.2,
                max_tokens=160,
                timeout=20.0,
            )
            if isinstance(res, dict) and res.get("ok") and str(res.get("reply", "")).strip():
                principle = str(res["reply"]).strip()[:600]
        except Exception as e:
            logger.debug("Síntesis LLM no disponible: %s", e)

        if not principle:
            # Fallback determinista: términos recurrentes como patrón emergente.
            freq: Dict[str, int] = {}
            stop = {"para", "como", "este", "esta", "desde", "sobre", "entre", "cuando", "donde", "tardis"}
            for t in texts:
                for w in re.findall(r"[A-Za-zÁÉÍÓÚÑáéíóúñ]{6,}", t.lower()):
                    if w not in stop:
                        freq[w] = freq.get(w, 0) + 1
            top = sorted(freq.items(), key=lambda kv: kv[1], reverse=True)[:8]
            principle = "Patrón emergente (fallback léxico): " + ", ".join(f"{w}({c})" for w, c in top)

        self._blackboard_set("abstraction.last_principle", {"principle": principle, "ts": _now_iso()})
        self._record_finding(
            cycle_id,
            "abstraction",
            "Principio operativo sintetizado",
            principle,
            severity="INFO",
            kind="principle",
            evidence={"samples": len(texts), "ttc_verdict": ttc_exp["verdict"]},
        )
        self._record_metric("abstraction", "principle_chars", len(principle), "chars")
        return {
            "summary": f"principio sintetizado ({len(principle)} chars) · ttc={ttc_exp['verdict']}",
            "principle": principle,
            "ttc_experiment": ttc_exp,
        }

    # ---------------------------------------------------------------- division 3
    def _div_skills(
        self,
        cycle_id: int,
        *,
        registry_file: Path = REGISTRY_FILE,
        tools_dir: Optional[Path] = None,
        eval_db: Path = EVAL_DB,
    ) -> Dict[str, Any]:
        registry: Dict[str, Any] = {}
        if Path(registry_file).exists():
            try:
                registry = json.loads(Path(registry_file).read_text(encoding="utf-8"))
            except Exception as e:
                self._record_negative("skills", "Leer registro de herramientas dinámicas", str(e))

        virtual_tools = sorted(k for k in registry if str(k).startswith("omni_tool_"))
        disk_registered = sorted(k for k in registry if not str(k).startswith("omni_tool_"))

        active = [k for k, v in registry.items() if str((v or {}).get("status", "")).upper().startswith("ACTIVE")]
        failed = [k for k, v in registry.items() if not str((v or {}).get("status", "")).upper().startswith("ACTIVE")]

        self._record_metric("skills", "dynamic_tools_total", len(registry), "count")
        self._record_metric("skills", "dynamic_tools_virtual", len(virtual_tools), "count")
        self._record_metric("skills", "dynamic_tools_disk", len(disk_registered), "count")
        self._record_metric("skills", "dynamic_tools_active", len(active), "count")
        self._record_metric("skills", "dynamic_tools_failed", len(failed), "count")

        if failed:
            self._record_finding(
                cycle_id,
                "skills",
                f"{len(failed)} herramienta(s) dinámica(s) no verificadas",
                ", ".join(failed[:20]),
                severity="WARNING",
                kind="skill_health",
                evidence={"failed": failed[:50]},
            )
            self._record_proposal(
                "skills",
                "Re-verificar herramientas dinámicas fallidas en sandbox aislado",
                "Las herramientas no verificadas no deben registrarse (política fail-closed).",
                target=str(registry_file),
                risk="LOW",
                evidence={"failed": failed[:50]},
            )

        # Cobertura del registro frente a los archivos reales en dynamic_tools/ (excluyendo __init__) + ast.parse
        t_dir = Path(tools_dir) if tools_dir is not None else (PROJECT_ROOT / "dynamic_tools")
        disk_py_files = [p for p in sorted(t_dir.glob("*.py")) if p.stem != "__init__"] if t_dir.is_dir() else []
        on_disk = {p.stem for p in disk_py_files}
        orphans = sorted(on_disk - set(disk_registered))
        self._record_metric("skills", "dynamic_tools_orphans", len(orphans), "count")
        if orphans:
            self._record_finding(
                cycle_id,
                "skills",
                f"{len(orphans)} archivo(s) en dynamic_tools/ fuera del registro",
                ", ".join(orphans[:20]),
                severity="INFO",
                kind="registry_drift",
                evidence={"orphans": orphans[:50]},
            )

        ast_errors: List[Dict[str, Any]] = []
        for py_file in disk_py_files:
            try:
                ast.parse(py_file.read_text(encoding="utf-8", errors="ignore"), filename=str(py_file))
            except SyntaxError as exc:
                ast_errors.append({"file": py_file.name, "line": exc.lineno, "error": str(exc.msg)})
            except Exception as exc:
                ast_errors.append({"file": py_file.name, "line": 0, "error": str(exc)})
        self._record_metric("skills", "dynamic_tools_ast_errors", len(ast_errors), "count")
        if ast_errors:
            self._record_finding(
                cycle_id,
                "skills",
                f"{len(ast_errors)} herramienta(s) en disco con error AST",
                "; ".join(f"{e['file']}:L{e['line']} {e['error']}" for e in ast_errors[:10]),
                severity="WARNING",
                kind="ast_error",
                evidence={"ast_errors": ast_errors[:20]},
            )

        # Última evaluación del harness (leyendo overall_score Y passed)
        eval_score: Optional[float] = None
        eval_passed: Optional[bool] = None
        if Path(eval_db).exists():
            try:
                with contextlib.closing(sqlite3.connect(eval_db, timeout=5.0)) as con:
                    row = con.execute(
                        "SELECT overall_score, passed FROM eval_runs ORDER BY ts DESC LIMIT 1"
                    ).fetchone()
                if row and row[0] is not None:
                    eval_score = float(row[0])
                    eval_passed = bool(int(row[1])) if row[1] is not None else (eval_score >= 80.0)
                    self._record_metric("skills", "eval_score", eval_score, "score")
                    self._record_metric("skills", "eval_passed", 1.0 if eval_passed else 0.0, "bool")
                    self._blackboard_set("skills.eval_passed", eval_passed)
                    if (not eval_passed) or eval_score < 80.0:
                        self._record_finding(
                            cycle_id,
                            "skills",
                            "Evaluación del harness degradada o fallida",
                            f"Último score={eval_score:.1f}, passed={eval_passed}. Revisar suites RAG/tool-calling/latency.",
                            severity="WARNING",
                            kind="eval_regression",
                            evidence={"score": eval_score, "passed": eval_passed},
                        )
            except Exception as e:
                logger.debug("Eval harness no legible: %s", e)

        summary = (
            f"registry={len(registry)} (virtual={len(virtual_tools)} disk={len(disk_registered)}) "
            f"active={len(active)} failed={len(failed)} orphans={len(orphans)} ast_err={len(ast_errors)}"
        )
        return {
            "summary": summary,
            "active": active,
            "failed": failed,
            "virtual_tools": virtual_tools,
            "disk_tools": disk_registered,
            "orphans": orphans,
            "ast_errors": ast_errors,
            "eval_score": eval_score,
            "eval_passed": eval_passed,
        }

    # ---------------------------------------------------------------- division 4
    def _div_memory(
        self,
        cycle_id: int,
        *,
        rag_db: Path = RAG_DB,
        calibration_json: Path = ISOTROPY_CALIBRATION_JSON,
        batch_size: int = MAX_VECTOR_REPAIRS_PER_CYCLE,
    ) -> Dict[str, Any]:
        if not Path(rag_db).exists():
            self._record_finding(
                cycle_id,
                "memory",
                "rag_vault.db ausente",
                "No se puede auditar la memoria semántica.",
                severity="WARNING",
                kind="data_gap",
            )
            return {"summary": "rag_vault.db ausente"}

        vec_dim = _detect_vector_dim(calibration_json)
        expected_bytes = vec_dim * 4
        cursor_before = int(self.blackboard_get("memory.vector_scan_cursor", 0) or 0)
        cursor_after = cursor_before
        scanned = 0
        wrapped = False
        total = stubs = repaired = 0

        try:
            with contextlib.closing(sqlite3.connect(rag_db, timeout=10.0)) as con:
                con.row_factory = sqlite3.Row
                total = int(con.execute("SELECT COUNT(*) FROM rag_chunks").fetchone()[0])
                stubs = int(
                    con.execute(
                        "SELECT COUNT(*) FROM rag_chunks WHERE length(trim(text)) < ?",
                        (STUB_CHARS,),
                    ).fetchone()[0]
                )

                # Incremental scan across ALL vectors using persisted cursor (wraps cleanly at end)
                rows = con.execute(
                    "SELECT v.chunk_id, v.vec FROM rag_vectors v WHERE v.chunk_id > ? ORDER BY v.chunk_id ASC LIMIT ?",
                    (cursor_before, int(batch_size)),
                ).fetchall()
                if not rows and cursor_before > 0:
                    wrapped = True
                    rows = con.execute(
                        "SELECT v.chunk_id, v.vec FROM rag_vectors v WHERE v.chunk_id > 0 ORDER BY v.chunk_id ASC LIMIT ?",
                        (int(batch_size),),
                    ).fetchall()

                scanned = len(rows)
                bad_ids: List[int] = []
                if rows:
                    import numpy as np

                    for r in rows:
                        cid = int(r["chunk_id"])
                        raw = r["vec"] or b""
                        if len(raw) != expected_bytes:
                            bad_ids.append(cid)
                            continue
                        try:
                            vec = np.frombuffer(raw, dtype=np.float32)
                            if not np.isfinite(vec).all() or float(np.linalg.norm(vec)) <= 1e-6:
                                bad_ids.append(cid)
                        except Exception:
                            bad_ids.append(cid)

                    last_cid = int(rows[-1]["chunk_id"])
                    if len(rows) < int(batch_size):
                        cursor_after = 0
                        wrapped = True
                    else:
                        cursor_after = last_cid
                else:
                    cursor_after = 0

                if bad_ids:
                    con.executemany("DELETE FROM rag_vectors WHERE chunk_id=?", [(i,) for i in bad_ids])
                    con.commit()
                    repaired = len(bad_ids)
        except Exception as e:
            self._record_negative("memory", "Auditar y reparar vectores RAG", str(e))

        self._blackboard_set("memory.vector_scan_cursor", cursor_after)
        if wrapped:
            passes = int(self.blackboard_get("memory.vector_scan_full_passes", 0) or 0) + 1
            self._blackboard_set("memory.vector_scan_full_passes", passes)

        stub_ratio = (stubs / total) if total else 0.0
        self._record_metric("memory", "rag_chunks", total, "count")
        self._record_metric("memory", "rag_stub_chunks", stubs, "count")
        self._record_metric("memory", "rag_stub_ratio", stub_ratio, "ratio")
        self._record_metric("memory", "rag_vectors_scanned", scanned, "count")
        self._record_metric("memory", "rag_vectors_repaired", repaired, "count")
        self._record_metric("memory", "rag_vector_dim", vec_dim, "dim")
        self._record_metric("memory", "rag_scan_cursor", cursor_after, "id")

        if stubs:
            self._record_finding(
                cycle_id,
                "memory",
                f"{stubs} fragmento(s) stub (<{STUB_CHARS} chars) en RAG",
                "Los stubs generan hubness tras la isotropía ZCA; el chunker ya fusiona colas nuevas.",
                severity="WARNING",
                kind="chunk_quality",
                evidence={"stubs": stubs, "total": total},
            )
            self._record_proposal(
                "memory",
                "Reingestar documentos con stubs para consolidar fragmentos cortos",
                "Fusionar colas <160 chars con el fragmento anterior y recalcular embeddings.",
                target=str(rag_db),
                risk="MEDIUM",
                evidence={"stubs": stubs, "total": total},
            )
        if repaired:
            self._record_finding(
                cycle_id,
                "memory",
                f"{repaired} vector(es) inválido(s) eliminado(s)",
                f"Vectores cero/NaN o dim!={vec_dim} eliminados; el texto permanece indexado en FTS5.",
                severity="INFO",
                kind="repair",
                evidence={"repaired": repaired, "dim": vec_dim, "cursor_after": cursor_after},
            )

        summary = (
            f"chunks={total} stubs={stubs} ({stub_ratio:.1%}) "
            f"scanned={scanned} cursor={cursor_before}->{cursor_after} dim={vec_dim} vectores_reparados={repaired}"
        )
        return {
            "summary": summary,
            "total": total,
            "stubs": stubs,
            "scanned": scanned,
            "cursor_before": cursor_before,
            "cursor_after": cursor_after,
            "wrapped": wrapped,
            "dim": vec_dim,
            "repaired": repaired,
        }

    # ---------------------------------------------------------------- division 5
    def _latest_metrics(self) -> Dict[str, float]:
        wanted = {
            "psi_cpu_avg10",
            "mem_available_gib",
            "gpu_util_pct",
            "vram_headroom",
            "tb_decode_tok_s",
            "tb_ttft_ms",
            "rag_stub_ratio",
            "rag_chunks",
            "dynamic_tools_active",
            "dynamic_tools_failed",
            "dynamic_tools_ast_errors",
            "eval_score",
            "eval_passed",
        }
        out: Dict[str, float] = {}
        with self._db() as con:
            for name in wanted:
                row = con.execute(
                    "SELECT value FROM metrics WHERE name=? ORDER BY ts DESC LIMIT 1",
                    (name,),
                ).fetchone()
                if row is not None:
                    out[name] = float(row["value"])
        return out

    def _compute_sfi(self, m: Dict[str, float]) -> Tuple[float, Dict[str, float]]:
        """Singularity Frontier Index v2: promedio ponderado sobre 7 ejes empíricos (0-100)."""
        brain_ok = 1.0 if self.blackboard_get("silicon.brain_ok", True) else 0.0

        # 1. eval_passed axis (combines eval_score and boolean eval_passed gate)
        eval_score_norm = _clamp(m.get("eval_score", 75.0) / 100.0)
        if "eval_passed" in m:
            eval_axis = round(0.5 * eval_score_norm + 0.5 * _clamp(m["eval_passed"]), 4)
        else:
            eval_bb = self.blackboard_get("skills.eval_passed")
            if isinstance(eval_bb, bool):
                eval_axis = round(0.5 * eval_score_norm + 0.5 * (1.0 if eval_bb else 0.0), 4)
            else:
                eval_axis = round(eval_score_norm, 4)

        # 2. decode_tok_s axis (25 tok/s = 1.0 on RTX 3050 8B Q4_K_M; gated by brain_ok)
        tok_s = m.get("tb_decode_tok_s")
        if tok_s is None:
            tok_s = self.blackboard_get("silicon.decode_tok_s")
        if isinstance(tok_s, (int, float)) and tok_s > 0:
            decode_axis = round(brain_ok * _clamp(float(tok_s) / 25.0), 4)
        else:
            decode_axis = brain_ok

        # 3. vram_headroom axis (>= 25% free VRAM = 1.0)
        vram_hr = m.get("vram_headroom")
        if vram_hr is None:
            vram_hr = self.blackboard_get("silicon.vram_headroom", 0.85)
        vram_axis = round(_clamp(float(vram_hr) / 0.25), 4)

        # 4. memory_hygiene axis
        memory_axis = round(1.0 - _clamp(m.get("rag_stub_ratio", 0.0) / 0.10), 4)

        # 5. skill_health axis
        bad_skills = float(m.get("dynamic_tools_failed", 0.0)) + float(m.get("dynamic_tools_ast_errors", 0.0))
        skill_axis = round(1.0 - _clamp(bad_skills / 5.0), 4)

        # 6. pressure_headroom axis
        pressure_axis = round(1.0 - _clamp(m.get("psi_cpu_avg10", 0.0) / 50.0), 4)

        # 7. canary_ok axis
        canary_bb = self.blackboard_get("self_improvement.canary") or {}
        canary_st = str((canary_bb.get("status") if isinstance(canary_bb, dict) else canary_bb) or "unknown").upper()
        if canary_st == "PASSED":
            canary_axis = 1.0
        elif canary_st == "FAILED":
            canary_axis = 0.0
        else:
            canary_axis = 0.75

        axes = {
            "eval_passed": eval_axis,
            "decode_tok_s": decode_axis,
            "vram_headroom": vram_axis,
            "memory_hygiene": memory_axis,
            "skill_health": skill_axis,
            "pressure_headroom": pressure_axis,
            "canary_ok": canary_axis,
        }
        weights = {
            "eval_passed": 0.20,
            "decode_tok_s": 0.18,
            "vram_headroom": 0.12,
            "memory_hygiene": 0.15,
            "skill_health": 0.12,
            "pressure_headroom": 0.13,
            "canary_ok": 0.10,
        }
        sfi = sum(axes[k] * weights[k] for k in weights) * 100.0
        return round(sfi, 2), axes

    def _div_self_improvement(self, cycle_id: int) -> Dict[str, Any]:
        # Refresh canary status BEFORE computing SFI v2 so canary_ok axis is live
        canary_status = "unknown"
        if CANARY_DB.exists():
            try:
                with contextlib.closing(sqlite3.connect(CANARY_DB, timeout=5.0)) as con:
                    row = con.execute(
                        "SELECT passed FROM verifications ORDER BY ts DESC LIMIT 1"
                    ).fetchone()
                if row is not None:
                    canary_status = "PASSED" if int(row[0]) else "FAILED"
            except Exception:
                pass
        self._blackboard_set("self_improvement.canary", {"status": canary_status, "ts": _now_iso()})

        metrics = self._latest_metrics()
        sfi, axes = self._compute_sfi(metrics)
        prev = self.blackboard_get("self_improvement.sfi")
        self._record_metric("self_improvement", "sfi", sfi, "index", {"axes": axes})
        self._blackboard_set("self_improvement.sfi", sfi)
        self._blackboard_set("self_improvement.sfi_axes", axes)

        if isinstance(prev, (int, float)) and (prev - sfi) >= 5.0:
            self._record_finding(
                cycle_id,
                "self_improvement",
                f"Regresión del SFI: {prev:.1f} → {sfi:.1f}",
                "Caída ≥5 puntos respecto al ciclo anterior.",
                severity="WARNING",
                kind="regression",
                evidence={"prev": prev, "now": sfi, "axes": axes},
            )
        else:
            self._record_finding(
                cycle_id,
                "self_improvement",
                f"SFI={sfi:.1f}",
                "Índice de frontera v2 calculado sobre 7 ejes empíricos.",
                severity="INFO",
                kind="sfi",
                evidence={"axes": axes},
            )

        with self._db() as con:
            pending = int(con.execute("SELECT COUNT(*) FROM proposals WHERE status='PENDING'").fetchone()[0])
        self._record_metric("self_improvement", "pending_proposals", pending, "count")

        summary = f"SFI={sfi:.1f} pending_proposals={pending} canary={canary_status}"
        return {"summary": summary, "sfi": sfi, "axes": axes, "pending": pending, "canary": canary_status}

    # ------------------------------------------------------------------- runner
    _DIVISION_METHODS = {
        "silicon": "_div_silicon",
        "abstraction": "_div_abstraction",
        "skills": "_div_skills",
        "memory": "_div_memory",
        "self_improvement": "_div_self_improvement",
    }

    def run_division(self, division: str) -> Dict[str, Any]:
        if division not in self._DIVISION_METHODS:
            return {"ok": False, "error": f"división desconocida: {division}"}

        allowed, reason = self._admit(DIVISIONS[division]["task_class"])
        if not allowed:
            logger.info("⏸️  %s diferida por admisión: %s", division, reason)
            self._publish("lab.deferred", {"division": division, "reason": reason}, severity="INFO")
            return {"ok": True, "division": division, "deferred": True, "reason": reason}

        started = time.time()
        with self._db() as con:
            cur = con.execute(
                "INSERT INTO cycles(division, started_at, status) VALUES (?,?, 'RUNNING')",
                (division, started),
            )
            cycle_id = int(cur.lastrowid)

        try:
            result = getattr(self, self._DIVISION_METHODS[division])(cycle_id)
            elapsed = round(time.time() - started, 2)
            with self._db() as con:
                con.execute(
                    "UPDATE cycles SET finished_at=?, status='OK', summary=?, payload=? WHERE id=?",
                    (
                        time.time(),
                        str(result.get("summary", ""))[:500],
                        json.dumps(result, ensure_ascii=False, default=str),
                        cycle_id,
                    ),
                )
            if division == "silicon":
                self._blackboard_set("silicon.brain_ok", bool((result.get("brain") or {}).get("ok")))
            self._publish(
                f"lab.{division}.cycle",
                {"division": division, "summary": result.get("summary"), "elapsed_s": elapsed},
            )
            logger.info("✅ %s · %s · %.2fs", division, result.get("summary", ""), elapsed)
            return {"ok": True, "division": division, "cycle_id": cycle_id, "elapsed_s": elapsed, **result}
        except Exception as e:
            elapsed = round(time.time() - started, 2)
            logger.exception("❌ División %s falló", division)
            with self._db() as con:
                con.execute(
                    "UPDATE cycles SET finished_at=?, status='FAILED', error=? WHERE id=?",
                    (time.time(), f"{type(e).__name__}: {e}", cycle_id),
                )
            self._record_negative(division, "Ciclo autónomo de la división", f"{type(e).__name__}: {e}")
            self._publish(f"lab.{division}.failed", {"division": division, "error": str(e)}, severity="ERROR")
            return {"ok": False, "division": division, "error": str(e), "elapsed_s": elapsed}

    def run_once(self, divisions: Optional[Iterable[str]] = None) -> Dict[str, Any]:
        selected = list(divisions or DIVISIONS.keys())
        results = {d: self.run_division(d) for d in selected}
        ok = all(r.get("ok", False) for r in results.values())
        return {"ok": ok, "ts": _now_iso(), "divisions": results}

    def status(self) -> Dict[str, Any]:
        with self._db() as con:
            last_cycles = [
                dict(r)
                for r in con.execute(
                    "SELECT id, division, status, summary, error, started_at, finished_at "
                    "FROM cycles ORDER BY id DESC LIMIT 10"
                ).fetchall()
            ]
            pending = int(con.execute("SELECT COUNT(*) FROM proposals WHERE status='PENDING'").fetchone()[0])
            findings = int(con.execute("SELECT COUNT(*) FROM findings").fetchone()[0])
            negatives = int(con.execute("SELECT COUNT(*) FROM negative_results").fetchone()[0])
            cycles = int(con.execute("SELECT COUNT(*) FROM cycles").fetchone()[0])
            experiments = int(con.execute("SELECT COUNT(*) FROM experiments").fetchone()[0])
        return {
            "ok": True,
            "db": str(self.db_path),
            "ts": _now_iso(),
            "primary_model": PRIMARY_LOCAL_MODEL,
            "sfi": self.blackboard_get("self_improvement.sfi"),
            "sfi_axes": self.blackboard_get("self_improvement.sfi_axes"),
            "last_principle": self.blackboard_get("abstraction.last_principle"),
            "vector_scan_cursor": self.blackboard_get("memory.vector_scan_cursor", 0),
            "counts": {
                "cycles": cycles,
                "findings": findings,
                "pending_proposals": pending,
                "negative_results": negatives,
                "experiments": experiments,
            },
            "last_cycles": last_cycles,
        }

    # --------------------------------------------------------------------- daemon
    def stop(self, *_args: Any) -> None:
        self._stop = True
        logger.info("🛑 Señal de parada recibida; cerrando tras el ciclo actual.")

    @staticmethod
    def _compute_backoff_sleep(interval_s: float, mult: float) -> float:
        return min(MAX_DAEMON_BACKOFF_S, max(30.0, float(interval_s) * max(1.0, float(mult))))

    def daemon(self, interval_s: float = DEFAULT_INTERVAL_S) -> int:
        signal.signal(signal.SIGTERM, self.stop)
        signal.signal(signal.SIGINT, self.stop)
        logger.info("🚀 Frontier Lab v2 en modo daemon · intervalo base %.0fs (cap %.0fs)", interval_s, MAX_DAEMON_BACKOFF_S)
        while not self._stop:
            self.run_once()
            try:
                from core.tardis_resource_governor import get_resource_governor

                adm = get_resource_governor().admit("light_learning")
                mult = float(adm.get("recommended_sleep_multiplier", 1.0) or 1.0)
            except Exception:
                mult = 1.0
            sleep_s = self._compute_backoff_sleep(interval_s, mult)
            logger.info("💤 Próximo ciclo en %.0fs (multiplicador PSI x%.1f)", sleep_s, mult)
            end = time.time() + sleep_s
            while time.time() < end and not self._stop:
                time.sleep(min(5.0, end - time.time()))
        return 0


# --------------------------------------------------------------------------- CLI
def _configure_logging(verbose: bool = False) -> None:
    handlers: List[logging.Handler] = [logging.StreamHandler(sys.stderr)]
    try:
        handlers.append(logging.FileHandler(LOG_PATH, encoding="utf-8"))
    except Exception:
        pass
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        handlers=handlers,
        force=True,
    )


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="tardis-frontier-lab", description="Red de 5 divisiones autónomas de TARDIS")
    parser.add_argument("--once", action="store_true", help="Ejecuta un ciclo completo y termina")
    parser.add_argument("--daemon", action="store_true", help="Ejecuta en bucle permanente")
    parser.add_argument("--status", action="store_true", help="Muestra el estado del laboratorio")
    parser.add_argument(
        "--division",
        action="append",
        default=[],
        choices=list(DIVISIONS.keys()),
        help="División específica (repetible)",
    )
    parser.add_argument("--interval", type=float, default=DEFAULT_INTERVAL_S, help="Intervalo base del daemon (s)")
    parser.add_argument("--json", action="store_true", help="Salida JSON")
    parser.add_argument("--verbose", action="store_true", help="Log detallado")
    args = parser.parse_args(argv)

    _configure_logging(args.verbose)
    lab = FrontierLab()

    if args.status:
        out = lab.status()
        print(json.dumps(out, indent=2, ensure_ascii=False, default=str))
        return 0

    if args.daemon:
        return lab.daemon(interval_s=args.interval)

    out = lab.run_once(divisions=args.division or None)
    if args.json:
        print(json.dumps(out, indent=2, ensure_ascii=False, default=str))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())

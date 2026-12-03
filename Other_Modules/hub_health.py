#!/usr/bin/env python3
"""
core/hub_health.py - Comprobación real del estado de los subsistemas del Master Hub
===================================================================================
El catálogo del Hub declaraba `status: online` para los 32 subsistemas sin comprobar
nada: había unidades systemd inactivas y un módulo marcado con una GPU que no produce
vídeo. Este módulo sustituye la etiqueta por un sondeo en paralelo con caché corta.

Estados:
  online    - responde con 2xx en < umbral
  degraded  - responde 2xx pero lento, o 4xx inesperado
  offline   - no responde (timeout / conexión rechazada) o la unidad exigida está caída
  unknown   - sin sonda definida

No abre conexiones de red exteriores: sólo loopback y unidades systemd de usuario.
"""
from __future__ import annotations

import json
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, Optional

API = "http://127.0.0.1:8757"
TIMEOUT = 4.0
SLOW_MS = 3000
CACHE_TTL = 10.0
MAX_WORKERS = 6
TRANSIENT_RETRIES = 1
RETRY_BACKOFF_S = 0.25

# id del catálogo -> (path HTTP opcional, unidad systemd opcional).
# Las unidades son unidades --user; None = no aplica.
PROBES: Dict[str, Dict[str, Optional[str]]] = {
    "chat": {"http": "/health", "unit": "tardis"},
    "users": {"http": "/api/admin/users", "unit": None},
    "client": {"http": "/client", "unit": "client-gateway"},
    "boveda": {"http": "/api/vault/status", "unit": None},
    "price_sentinel": {"http": "http://127.0.0.1:8787/", "unit": "tardis-price-sentinel"},
    "terminal_pty": {"http": "http://127.0.0.1:7681/terminal/", "unit": "ftl-web-terminal"},
    "ftl_portal": {"http": "http://127.0.0.1:8765/", "unit": "ftl-web-portal"},
    "sensors": {"http": "/api/sensors/presence_status", "unit": None},
    "holodeck": {"http": "/holodeck", "unit": None},
    "shield": {"http": "/api/cyberdefense/status", "unit": None},
    "benchmark": {"http": "/benchmark", "unit": None},
    "safety": {"http": "/api/kaiju_safety/status", "unit": None},
    "gods_eye": {"http": "/api/gods_eye/status", "unit": None},
    "curiosity_debater": {"http": "/api/autonomous/status", "unit": "tardis-curiosity-debater"},
    "video_v_engine": {"http": "/video_engine", "unit": None},
    "video_vp_engine": {"http": "/video_pixelart", "unit": None},
    "agent_colony": {"http": "/api/colony", "unit": "tardis"},
    "scientific_researcher": {"http": "/scientific_researcher", "unit": None},
    "blender_3d": {"http": "/blender_animator", "unit": None},
    "airplay_monitor": {"http": "127.0.0.1:7000", "unit": "uxplay-airplay"},
    "idle_daemon": {"http": "/api/idle/status", "unit": None},
    "adaptation_sys": {"http": "/api/adaptation/modules", "unit": None},
    "quantum_explorer": {"http": "/api/autonomous/status", "unit": None},
    "advanced_telemetry": {"http": "/api/telemetry", "unit": None},
    "embeddings_srv": {"http": "/embeddings", "unit": "tardis-embed-brain"},
    "supervisor_thermal": {"http": "/supervisor", "unit": "tardis-supervisor"},
    "system_optimizer": {"http": "/api/system/capabilities", "unit": None},
    "background_subsystem": {"http": "/api/autonomous/status", "unit": None},
    "quantum_bridge": {"http": "/api/bridge/status", "unit": "tardis"},
    "companion_overlay": {"http": "/companion", "unit": None},
    "hybrid_synergy": {"http": "/api/synergy/status", "unit": None},
    "music_maestro": {"http": "/api/music/status", "unit": "tardis-music-maestro"},
    "visual_intelligence": {"http": "/api/visual_intelligence/status", "unit": "tardis-visual-intelligence"},
    "aegis_shield": {"http": "/api/aegis/status", "unit": None},
    "cyber_recursive": {"http": "/api/cyber_recursive/status", "unit": "tardis-cyber-evolve"},
    "tapo_c310_sentinel": {"http": "/api/tapo/status", "unit": "tardis-tapo-c310-sentinel"},
    "voice_program": {"http": "/api/voice_program/status", "unit": None},
    "continuity_matrix": {"http": "/api/continuity/status", "unit": None},
    "resource_governor": {"http": "/api/governor/status", "unit": "tardis-resource-governor"},
    "event_bus": {"http": "/api/bus/stats", "unit": None},
    "canary_verifier": {"http": "/api/canary/history", "unit": None},
    "semantic_cache": {"http": "/api/cache/stats", "unit": None},
    "eval_harness": {"http": "/api/eval/status", "unit": None},
    "memory_compactor": {"http": "/api/compactor/status", "unit": None},
    "agy_coevolution": {"http": "/api/coevolution/status", "unit": "tardis-agy-coevolution"},
    "mundo_sin_censura": {"http": "/api/mundo_sin_censura/status", "unit": None},
    "frontier_lab": {"http": "/api/frontier_lab/status", "unit": "tardis-frontier-lab"},
    "silicon_lab": {"http": "/api/silicon_lab/status", "unit": None},
    "cas_kaiju": {"http": "http://127.0.0.1:8770/health", "unit": "cas-kaiju"},
    "temporal_brain": {"http": "uds:/tmp/temporal_brain.sock", "unit": "tardis-temporal-brain"},
    "ollama": {"http": "http://127.0.0.1:11434/api/tags", "unit": "ollama"},
    "ollama_voice": {"http": "http://127.0.0.1:11435/api/tags", "unit": "tardis-ollama-voice"},
    "zero_error_shield": {"http": None, "unit": "tardis-zero-error-shield"},
    "omniscient_autonomy": {"http": None, "unit": "tardis-omniscient-autonomy"},
    "singularity_kernel": {"http": None, "unit": "tardis-singularity-kernel"},
}

_cache: Dict[str, Any] = {"ts": 0.0, "data": None}
_cache_lock = threading.Lock()


def _unit_active(unit: str) -> bool:
    try:
        res = subprocess.run(
            ["systemctl", "--user", "is-active", unit],
            capture_output=True, text=True, timeout=2.0, stdin=subprocess.DEVNULL,
        )
        return res.stdout.strip() == "active"
    except Exception:
        return False


def _batch_units_active(probes: Dict[str, Dict[str, Optional[str]]]) -> Dict[str, bool]:
    """Consulta el estado activo de todas las unidades systemd en un único subproceso."""
    units = sorted({str(spec["unit"]) for spec in probes.values() if spec.get("unit")})
    if not units:
        return {}
    try:
        res = subprocess.run(
            ["systemctl", "--user", "is-active", *units],
            capture_output=True, text=True, timeout=3.0, stdin=subprocess.DEVNULL,
        )
        lines = [ln.strip() for ln in (res.stdout or "").splitlines() if ln.strip()]
        if len(lines) == len(units):
            return {u: (st == "active") for u, st in zip(units, lines)}
    except Exception:
        pass
    return {u: _unit_active(u) for u in units}


def _probe_one(
    sid: str,
    spec: Dict[str, Optional[str]],
    *,
    unit_states: Optional[Dict[str, bool]] = None,
) -> Dict[str, Any]:
    out: Dict[str, Any] = {"id": sid, "status": "unknown", "latency_ms": None, "detail": ""}
    unit = spec.get("unit")
    if unit:
        out["unit"] = unit
        if unit_states is not None and unit in unit_states:
            out["unit_active"] = bool(unit_states[unit])
        else:
            out["unit_active"] = _unit_active(unit)
    path = spec.get("http")
    if not path:
        # Sin endpoint HTTP: el estado lo decide su unidad systemd.
        if unit:
            out["status"] = "online" if out.get("unit_active") else "offline"
        return out
    if path.startswith("uds:"):
        # Sonda HTTP /health sobre socket UNIX (p. ej. Temporal Brain).
        sock_path = Path(path[4:])
        t0 = time.perf_counter()
        if not sock_path.exists():
            out["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
            out["status"] = "offline"
            out["detail"] = "SocketNotFound"
            return out
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(min(2.0, TIMEOUT))
                s.connect(str(sock_path))
                s.sendall(b"GET /health HTTP/1.0\r\nHost: localhost\r\n\r\n")
                data = s.recv(1024).decode("utf-8", errors="ignore")
            ms = round((time.perf_counter() - t0) * 1000, 1)
            out["latency_ms"] = ms
            first_line = data.splitlines()[0] if data else ""
            if " 200 " in first_line:
                out["http"] = 200
                out["status"] = "degraded" if ms > SLOW_MS else "online"
            else:
                out["status"] = "degraded"
                out["detail"] = first_line[:80] or "InvalidUDSResponse"
        except Exception as e:
            out["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
            out["status"] = "offline"
            out["detail"] = type(e).__name__
        if out.get("unit_active") is False and out["status"] == "online":
            out["status"] = "degraded"
            out["detail"] = (out.get("detail") or "") + f" unidad {unit} inactiva"
        return out
    if "://" not in path and ":" in path:
        # Puerto directo (p. ej. AirPlay RAOP): se comprueba que acepte conexión.
        host, port = path.split(":", 1)
        t0 = time.perf_counter()
        try:
            with socket.create_connection((host, int(port)), timeout=1.5):
                out["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
                out["status"] = "online"
        except Exception as e:
            out["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
            out["status"] = "offline" if unit is None else ("online" if out.get("unit_active") else "offline")
            out["detail"] = type(e).__name__
        return out
    url = path if path.startswith("http") else API + path
    attempts = 1 + max(0, int(TRANSIENT_RETRIES))
    for attempt in range(attempts):
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(url, timeout=TIMEOUT) as resp:
                ms = round((time.perf_counter() - t0) * 1000, 1)
                out["latency_ms"] = ms
                out["http"] = resp.status
                out["detail"] = ""
                if 200 <= resp.status < 300:
                    out["status"] = "degraded" if ms > SLOW_MS else "online"
                else:
                    out["status"] = "degraded"
                    out["detail"] = f"HTTP {resp.status}"
            break
        except urllib.error.HTTPError as e:
            ms = round((time.perf_counter() - t0) * 1000, 1)
            out.update({"latency_ms": ms, "http": e.code})
            # 404/405 en la ruta declarada significa que el subsistema no expone nada ahí.
            out["status"] = "degraded" if e.code < 500 else "offline"
            out["detail"] = f"HTTP {e.code}"
            break
        except Exception as e:
            reason = getattr(e, "reason", None)
            is_refused = isinstance(e, ConnectionRefusedError) or isinstance(reason, ConnectionRefusedError)
            if not is_refused and attempt + 1 < attempts:
                time.sleep(RETRY_BACKOFF_S)
                continue
            out["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
            out["status"] = "offline"
            out["detail"] = type(e).__name__
            break
    if out.get("unit_active") is False and out["status"] == "online":
        # Responde por la API pero su unidad está caída: puede ser un path servido por el
        # propio API. Lo marcamos degradado para que el operador lo vea.
        out["status"] = "degraded"
        out["detail"] = (out.get("detail") or "") + f" unidad {unit} inactiva"
    return out


def hub_health(force: bool = False) -> Dict[str, Any]:
    with _cache_lock:
        now = time.time()
        if not force and _cache["data"] and (now - _cache["ts"]) < CACHE_TTL:
            return _cache["data"]
        unit_states = _batch_units_active(PROBES)
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
            results = list(
                pool.map(
                    lambda kv: _probe_one(kv[0], kv[1], unit_states=unit_states),
                    PROBES.items(),
                )
            )
        by_id = {r["id"]: r for r in results}
        counts: Dict[str, int] = {}
        for r in results:
            counts[r["status"]] = counts.get(r["status"], 0) + 1
        ts_done = time.time()
        data = {
            "ok": True,
            "timestamp": ts_done,
            "counts": counts,
            "subsystems": by_id,
        }
        _cache.update({"ts": ts_done, "data": data})
        return data


__all__ = ["hub_health", "PROBES"]

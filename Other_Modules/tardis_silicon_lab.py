#!/usr/bin/env python3
"""
TARDIS Silicon & Inference Lab — Sovereign Hardware & Inference Telemetry Profiler.

Collects live silicon & inference telemetry across:
  - NVIDIA RTX 3050 (via governor snapshot + nvidia-smi fallback)
  - AMD Ryzen iGPU (sysfs busy/temp/VRAM/GTT)
  - CPU topology, load average, thermals & Ring 0 PSI (/proc/pressure)
  - TemporalBrain UDS (/tmp/temporal_brain.sock -> /health, /props, /slots)
  - Ollama CPU (:11434) and GPU Voice (:11435) lanes
  - Resource Governor snapshot (/run/user/1000/tardis_governor.json)

Atomically writes `/run/user/1000/tardis_silicon_lab.json` for fast <1ms
consumption by Frontier Lab, Master Hub dashboards, and Ring 0 monitors.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

try:
    from core.model_registry import PRIMARY_LOCAL_MODEL
except Exception:
    PRIMARY_LOCAL_MODEL = "mundo-sin-censura:latest"

GOV_SNAP = Path("/run/user/1000/tardis_governor.json")
OUT_SNAP = Path("/run/user/1000/tardis_silicon_lab.json")
IGPU_BASE = Path("/sys/class/drm/card1/device")
TEMPORAL_BRAIN_SOCK = Path("/tmp/temporal_brain.sock")


def _read_igpu() -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "available": IGPU_BASE.exists(),
        "busy_pct": 0.0,
        "temp_c": 0.0,
        "vram_used_mb": 0.0,
        "gtt_used_mb": 0.0,
        "gtt_total_mb": 0.0,
        "gtt_free_mb": 0.0,
    }
    try:
        if not IGPU_BASE.exists():
            return out
        for name, key, div in (
            ("gpu_busy_percent", "busy_pct", 1.0),
            ("mem_info_vram_used", "vram_used_mb", 1024 * 1024),
            ("mem_info_gtt_used", "gtt_used_mb", 1024 * 1024),
            ("mem_info_gtt_total", "gtt_total_mb", 1024 * 1024),
        ):
            f = IGPU_BASE / name
            if f.exists():
                try:
                    out[key] = round(float(f.read_text().strip()) / div, 1)
                except ValueError:
                    pass
        out["gtt_free_mb"] = round(max(0.0, out["gtt_total_mb"] - out["gtt_used_mb"]), 1)
        hw = IGPU_BASE / "hwmon"
        if hw.exists():
            for d in hw.glob("hwmon*"):
                tf = d / "temp1_input"
                if tf.exists():
                    try:
                        out["temp_c"] = round(float(tf.read_text().strip()) / 1000.0, 1)
                    except ValueError:
                        pass
                    break
    except Exception:
        pass
    return out


def _read_governor() -> Dict[str, Any]:
    try:
        if GOV_SNAP.exists():
            data = json.loads(GOV_SNAP.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _read_rtx3050_direct() -> Dict[str, Any]:
    """Direct nvidia-smi fallback when governor snapshot is absent or incomplete (RTX 4050/3050)."""
    try:
        res = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=utilization.gpu,memory.used,memory.free,memory.total,temperature.gpu,pstate,power.draw,name",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=3.0,
            stdin=subprocess.DEVNULL,
        )
        if res.returncode != 0 or not res.stdout.strip():
            return {"available": False}
        parts = [p.strip() for p in res.stdout.strip().splitlines()[0].split(",")]
        if len(parts) < 5:
            return {"available": False}
        util = float(parts[0])
        used = float(parts[1])
        free = float(parts[2])
        total = float(parts[3])
        temp = float(parts[4])
        pstate = parts[5] if len(parts) > 5 else ""
        try:
            power_w = round(float(parts[6]), 1) if len(parts) > 6 else 0.0
        except ValueError:
            power_w = 0.0
        name = parts[7] if len(parts) > 7 else "NVIDIA GeForce RTX 4050 Laptop GPU"
        return {
            "available": True,
            "name": name,
            "util_pct": round(util, 1),
            "vram_used_mb": round(used, 1),
            "vram_free_mb": round(free, 1),
            "vram_total_mb": round(total, 1),
            "vram_used_pct": round((used / total) * 100.0, 1) if total > 0 else 0.0,
            "temp_c": round(temp, 1),
            "pstate": pstate,
            "power_w": power_w,
        }
    except Exception:
        return {"available": False}


def _read_cpu_psi_and_topology(gov: Dict[str, Any]) -> Dict[str, Any]:
    """Collect CPU topology, load average, power profile, and /proc/pressure PSI."""
    psi_live: Dict[str, Dict[str, float]] = {}
    for kind in ("cpu", "memory", "io"):
        entry = {"some_avg10": 0.0, "some_avg60": 0.0}
        try:
            text = Path(f"/proc/pressure/{kind}").read_text(encoding="utf-8")
            m10 = re.search(r"avg10=([0-9.]+)", text)
            m60 = re.search(r"avg60=([0-9.]+)", text)
            if m10:
                entry["some_avg10"] = float(m10.group(1))
            if m60:
                entry["some_avg60"] = float(m60.group(1))
        except Exception:
            pass
        psi_live[kind] = entry

    gov_cpu = gov.get("cpu") if isinstance(gov.get("cpu"), dict) else {}
    load1 = float(gov_cpu.get("load1", 0.0) or 0.0)
    load5 = float(gov_cpu.get("load5", 0.0) or 0.0)
    load15 = float(gov_cpu.get("load15", 0.0) or 0.0)
    if load1 == 0.0:
        try:
            load1, load5, load15 = (round(v, 2) for v in os.getloadavg())
        except Exception:
            pass

    return {
        "cores": int(gov_cpu.get("cores") or os.cpu_count() or 1),
        "load1": load1,
        "load5": load5,
        "load15": load15,
        "temp_c": float(gov_cpu.get("temp_c", 0.0) or 0.0),
        "power_profile": str(gov_cpu.get("power_profile") or ""),
        "scaling_driver": str(gov_cpu.get("scaling_driver") or ""),
        "scaling_governor": str(gov_cpu.get("scaling_governor") or ""),
        "psi": {
            "cpu_avg10": psi_live["cpu"]["some_avg10"],
            "cpu_avg60": float((gov_cpu.get("psi") or {}).get("some_avg60", psi_live["cpu"]["some_avg60"])),
            "memory_avg10": psi_live["memory"]["some_avg10"],
            "memory_avg60": psi_live["memory"]["some_avg60"],
            "io_avg10": psi_live["io"]["some_avg10"],
            "io_avg60": psi_live["io"]["some_avg60"],
        },
    }


def _read_mem_available_mb(gov: Dict[str, Any]) -> float:
    gov_mem = gov.get("memory") if isinstance(gov.get("memory"), dict) else {}
    avail = float(gov_mem.get("available_mb", 0.0) or 0.0)
    if avail > 0.0:
        return round(avail, 1)
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemAvailable:"):
                return round(int(line.split()[1]) / 1024.0, 1)
    except Exception:
        pass
    return 0.0


def _query_ollama_ps(port: int, timeout: float = 2.0) -> List[Dict[str, Any]]:
    try:
        import urllib.request

        with urllib.request.urlopen(f"http://127.0.0.1:{int(port)}/api/ps", timeout=timeout) as r:
            data = json.loads(r.read())
            models = data.get("models", []) or []
            return [m for m in models if isinstance(m, dict)]
    except Exception:
        return []


def _query_ollama_11435() -> list:
    return _query_ollama_ps(11435)


def _probe_temporal_brain(sock_path: Path = TEMPORAL_BRAIN_SOCK, timeout: float = 2.0) -> Dict[str, Any]:
    """Probe TemporalBrain UDS (/health, /props, /slots) without blocking."""
    info: Dict[str, Any] = {
        "socket_exists": sock_path.exists(),
        "ok": False,
        "status_code": 0,
        "primary_model": PRIMARY_LOCAL_MODEL,
        "model_alias": PRIMARY_LOCAL_MODEL,
        "n_ctx": 0,
        "total_slots": 0,
        "busy_slots": 0,
        "idle_slots": 0,
        "slots": [],
    }
    if not sock_path.exists():
        info["reason"] = "socket_missing"
        return info
    try:
        import httpx

        transport = httpx.HTTPTransport(uds=str(sock_path))
        with httpx.Client(transport=transport, base_url="http://localhost", timeout=timeout) as client:
            rh = client.get("/health")
            info["status_code"] = int(rh.status_code)
            info["ok"] = rh.status_code == 200

            try:
                rp = client.get("/props")
                if rp.status_code == 200:
                    pdata = rp.json() or {}
                    dgs = pdata.get("default_generation_settings") or {}
                    info["n_ctx"] = int(dgs.get("n_ctx") or pdata.get("n_ctx") or 0)
                    info["total_slots"] = int(pdata.get("total_slots") or 0)
                    raw_alias = str(pdata.get("model_alias") or "").strip()
                    if raw_alias:
                        info["model_alias"] = raw_alias
            except Exception:
                pass

            try:
                rs = client.get("/slots")
                if rs.status_code == 200:
                    sdata = rs.json()
                    if isinstance(sdata, list):
                        compact_slots = []
                        busy = 0
                        for sl in sdata:
                            if not isinstance(sl, dict):
                                continue
                            is_proc = bool(sl.get("is_processing", False))
                            if is_proc:
                                busy += 1
                            compact_slots.append(
                                {
                                    "id": sl.get("id"),
                                    "is_processing": is_proc,
                                    "n_ctx": int(sl.get("n_ctx") or 0),
                                }
                            )
                        info["slots"] = compact_slots
                        info["total_slots"] = len(compact_slots) or info["total_slots"]
                        info["busy_slots"] = busy
                        info["idle_slots"] = max(0, len(compact_slots) - busy)
            except Exception:
                pass
    except Exception as exc:
        info["reason"] = f"{type(exc).__name__}: {exc}"
    return info


def _atomic_write_snapshot(snap: Dict[str, Any], out_path: Path = OUT_SNAP) -> bool:
    tmp = out_path.with_name(f"{out_path.name}.{os.getpid()}.tmp")
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(snap, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, out_path)
        return True
    except Exception:
        try:
            if tmp.exists():
                tmp.unlink()
        except Exception:
            pass
        return False


def collect_silicon_snapshot(
    *,
    write_snapshot: bool = True,
    out_path: Optional[Path] = None,
    extra_metrics: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Collect unified Silicon & Inference Lab snapshot and atomically persist to tmpfs."""
    gov = _read_governor()
    igpu = _read_igpu()
    cpu = _read_cpu_psi_and_topology(gov)
    ollama_11434 = _query_ollama_ps(11434)
    ollama_11435 = _query_ollama_ps(11435)
    tb = _probe_temporal_brain()

    gov_gpu = gov.get("gpu") if isinstance(gov.get("gpu"), dict) else {}
    if gov_gpu and float(gov_gpu.get("vram_total_mb", 0.0) or 0.0) > 0.0:
        v_used = float(gov_gpu.get("vram_used_mb", 0.0) or 0.0)
        v_total = float(gov_gpu.get("vram_total_mb", 0.0) or 0.0)
        v_free = float(gov_gpu.get("vram_free_mb", max(0.0, v_total - v_used)) or 0.0)
        rtx3050: Dict[str, Any] = {
            "available": bool(gov_gpu.get("available", True)),
            "name": str(gov_gpu.get("name") or "NVIDIA GeForce RTX 4050 Laptop GPU"),
            "temp_c": float(gov_gpu.get("temp_c", 0.0) or 0.0),
            "util_pct": float(gov_gpu.get("util_pct", 0.0) or 0.0),
            "vram_free_mb": round(v_free, 1),
            "vram_used_mb": round(v_used, 1),
            "vram_total_mb": round(v_total, 1),
            "vram_used_pct": round((v_used / v_total) * 100.0, 1) if v_total > 0 else 0.0,
            "pstate": str(gov_gpu.get("pstate") or ""),
            "power_w": float(gov_gpu.get("power_w", 0.0) or 0.0),
        }
    else:
        direct_gpu = _read_rtx3050_direct()
        rtx3050 = {
            "available": bool(direct_gpu.get("available", False)),
            "name": str(direct_gpu.get("name") or gov_gpu.get("name") or "NVIDIA GeForce RTX 4050 Laptop GPU"),
            "temp_c": float(direct_gpu.get("temp_c", gov_gpu.get("temp_c", 0.0)) or 0.0),
            "util_pct": float(direct_gpu.get("util_pct", gov_gpu.get("util_pct", 0.0)) or 0.0),
            "vram_free_mb": float(direct_gpu.get("vram_free_mb", gov_gpu.get("vram_free_mb", 0.0)) or 0.0),
            "vram_used_mb": float(direct_gpu.get("vram_used_mb", gov_gpu.get("vram_used_mb", 0.0)) or 0.0),
            "vram_total_mb": float(direct_gpu.get("vram_total_mb", gov_gpu.get("vram_total_mb", 0.0)) or 0.0),
            "vram_used_pct": float(direct_gpu.get("vram_used_pct", 0.0) or 0.0),
            "pstate": str(direct_gpu.get("pstate", gov_gpu.get("pstate", "")) or ""),
            "power_w": float(direct_gpu.get("power_w", 0.0) or 0.0),
        }

    mem_avail_mb = _read_mem_available_mb(gov)
    swap_used_mb = float((gov.get("memory") or {}).get("swap_used_mb", 0.0) or 0.0)

    snap: Dict[str, Any] = {
        "ok": True,
        "schema": "tardis.silicon_lab.v2",
        "ts": time.time(),
        "iso": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "primary_model": PRIMARY_LOCAL_MODEL,
        "governor_level": str(gov.get("level") or "UNKNOWN"),
        "call_priority_active": bool(gov.get("call_priority_active", False)),
        "cpu_psi60": cpu["psi"]["cpu_avg60"],
        "cpu": cpu,
        "mem_available_mb": mem_avail_mb,
        "swap_used_mb": swap_used_mb,
        "gpu": rtx3050,
        "rtx3050": rtx3050,
        "igpu": igpu,
        "temporal_brain": tb,
        "temporal_brain_sock": bool(tb["socket_exists"]),
        "ollama_11434_models": [m.get("name") for m in ollama_11434 if m.get("name")],
        "ollama_11434_active": bool(ollama_11434),
        "ollama_11435_models": [m.get("name") for m in ollama_11435 if m.get("name")],
        "ollama_11435_active": bool(ollama_11435),
        "hypotheses_pending": ["H-VULKAN-VLM", "H-KV-QUANT", "H-SPEC-NGRAM", "H-SPEC-R1", "H-BATCH-SAMPLING"],
        "sandbox_active": False,
    }
    if extra_metrics:
        snap.update(extra_metrics)

    if write_snapshot:
        _atomic_write_snapshot(snap, out_path=out_path or OUT_SNAP)
    return snap


def run_once() -> Dict[str, Any]:
    return collect_silicon_snapshot(write_snapshot=True)


def run_daemon(interval: float = 30.0) -> int:
    import signal

    stop = {"v": False}

    def _h(s, f):
        stop["v"] = True

    signal.signal(signal.SIGTERM, _h)
    signal.signal(signal.SIGINT, _h)
    while not stop["v"]:
        try:
            run_once()
        except Exception:
            pass
        time.sleep(max(5.0, float(interval)))
    return 0


def main() -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="tardis-silicon-lab")
    ap.add_argument("cmd", nargs="?", default="once", choices=("once", "daemon"))
    ap.add_argument("--interval", type=float, default=30.0)
    args = ap.parse_args()
    if args.cmd == "daemon":
        return run_daemon(args.interval)
    print(json.dumps(run_once(), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

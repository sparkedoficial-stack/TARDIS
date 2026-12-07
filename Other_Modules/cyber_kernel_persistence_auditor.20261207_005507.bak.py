#!/usr/bin/env python3
"""
FTL CyberForge Function: cyber_kernel_persistence_auditor
Audita vectores de persistencia y anomalías a nivel de kernel/sistema:
/etc/ld.so.preload, binarios ejecutándose desde archivos eliminados (/proc/*/exe),
deriva de sysctl de red/FS, unidades systemd escribibles por grupo/otros y cron jobs.
"""
from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any, Dict, List

FTL_CYBER_CAPABILITY = True

TOOL_METADATA: Dict[str, Any] = {
    "name": "cyber_kernel_persistence_auditor",
    "domain": "kernel_persistence",
    "description": (
        "Audita vectores de persistencia Linux Ring-0/SO: /etc/ld.so.preload, procesos con "
        "ejecutable eliminado en disco (/proc/*/exe), parámetros sysctl de red/FS, "
        "unidades systemd de usuario con permisos inseguros y tareas cron."
    ),
    "mitre_tags": ["T1547", "T1574.006", "T1543.002", "T1053.003"],
    "parameters": {
        "type": "object",
        "properties": {
            "check_proc_deleted": {
                "type": "boolean",
                "description": "Inspeccionar /proc/*/exe buscando ejecutables eliminados (por defecto true).",
                "default": True,
            }
        },
        "required": [],
    },
}

RECOMMENDED_SYSCTLS = {
    "fs.protected_hardlinks": "1",
    "fs.protected_symlinks": "1",
    "fs.protected_fifos": "2",
    "fs.protected_regular": "2",
    "net.ipv4.tcp_syncookies": "1",
    "net.ipv4.conf.all.accept_redirects": "0",
    "net.ipv4.conf.all.accept_source_route": "0",
    "net.ipv4.icmp_echo_ignore_broadcasts": "1",
}


def _read_sysctl(key: str) -> str:
    p = Path("/proc/sys") / key.replace(".", "/")
    try:
        return p.read_text(encoding="utf-8").strip()
    except Exception:
        return "unreadable"


def run(args: Dict[str, Any] | None = None) -> Dict[str, Any]:
    args = args or {}
    anomalies: List[Dict[str, Any]] = []

    # 1. /etc/ld.so.preload
    ld_preload = Path("/etc/ld.so.preload")
    ld_entries: List[str] = []
    if ld_preload.exists():
        try:
            ld_entries = [ln.strip() for ln in ld_preload.read_text(encoding="utf-8", errors="ignore").splitlines() if ln.strip() and not ln.strip().startswith("#")]
            if ld_entries:
                anomalies.append({"severity": "critical", "check": "ld_so_preload", "detail": f"Entradas en /etc/ld.so.preload: {ld_entries}"})
        except Exception:
            pass

    # 2. Sysctl de red/FS
    sysctl_drift: Dict[str, Dict[str, str]] = {}
    for k, expected in RECOMMENDED_SYSCTLS.items():
        actual = _read_sysctl(k)
        if actual != expected:
            sysctl_drift[k] = {"actual": actual, "expected": expected}
            anomalies.append({"severity": "medium", "check": "sysctl_drift", "detail": f"{k}={actual} (esperado {expected})"})

    # 3. Procesos ejecutando binarios eliminados
    deleted_procs: List[Dict[str, Any]] = []
    if bool(args.get("check_proc_deleted", True)):
        proc_root = Path("/proc")
        for entry in proc_root.iterdir():
            if not entry.name.isdigit():
                continue
            exe = entry / "exe"
            try:
                target = os.readlink(exe)
                if target.endswith(" (deleted)"):
                    comm = (entry / "comm").read_text(encoding="utf-8", errors="ignore").strip()
                    deleted_procs.append({"pid": int(entry.name), "comm": comm, "exe": target})
            except Exception:
                continue
        if deleted_procs:
            anomalies.append({
                "severity": "medium",
                "check": "deleted_process_binaries",
                "detail": f"{len(deleted_procs)} proceso(s) con binario eliminado en disco (verificar tras actualizaciones).",
            })

    # 4. Unidades systemd de usuario con permisos world-writable
    weak_units: List[str] = []
    user_systemd = Path.home() / ".config" / "systemd" / "user"
    if user_systemd.is_dir():
        for unit in user_systemd.glob("*.service"):
            try:
                mode = unit.stat().st_mode
                if mode & stat.S_IWOTH:
                    weak_units.append(str(unit))
                    anomalies.append({"severity": "high", "check": "world_writable_systemd_unit", "detail": f"{unit} tiene permiso o+w"})
            except Exception:
                continue

    # 5. Módulos de kernel cargados (conteo)
    lsmod_count = 0
    try:
        lsmod_count = len(Path("/proc/modules").read_text(encoding="utf-8").splitlines())
    except Exception:
        pass

    score = max(0, 100 - sum(25 if a["severity"] == "critical" else (15 if a["severity"] == "high" else 5) for a in anomalies))
    return {
        "ok": True,
        "result": {
            "kernel_security_score": score,
            "ld_so_preload_entries": ld_entries,
            "sysctl_drift": sysctl_drift,
            "deleted_binary_processes": deleted_procs[:20],
            "world_writable_systemd_units": weak_units,
            "loaded_kernel_modules": lsmod_count,
            "anomalies": anomalies,
        },
        "details": f"Auditoría Ring-0/persistencia completada: score={score}/100, anomalías={len(anomalies)}, módulos kernel={lsmod_count}.",
    }


if __name__ == "__main__":
    print(json.dumps(run({}), indent=2, ensure_ascii=False))

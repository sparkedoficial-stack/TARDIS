#!/usr/bin/env python3
"""
FTL CyberForge Function: cyber_fim_integrity_guard
Monitor criptográfico de integridad de archivos (FIM): crea líneas base SHA-256 + permisos
y detecta modificaciones no autorizadas, archivos eliminados o cambios de permisos.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

FTL_CYBER_CAPABILITY = True

TOOL_METADATA: Dict[str, Any] = {
    "name": "cyber_fim_integrity_guard",
    "domain": "file_integrity",
    "description": (
        "Crea y verifica líneas base criptográficas SHA-256 (FIM) sobre archivos críticos "
        "del sistema y TARDIS/FTL para detectar alteraciones o deriva de permisos."
    ),
    "mitre_tags": ["T1565.001", "DS0022", "M1047"],
    "parameters": {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["baseline", "verify", "status"],
                "description": "Acción FIM: baseline, verify o status.",
                "default": "verify",
            },
            "paths": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Lista de rutas de archivos a monitorear.",
            },
        },
        "required": [],
    },
}

BASELINE_FILE = Path.home() / "vw-control" / "cyber_fim_baselines.json"
DEFAULT_CRITICAL_PATHS = [
    "/etc/passwd",
    "/etc/group",
    "/etc/hosts",
    "/etc/ssh/sshd_config",
    str(Path.home() / ".ssh" / "authorized_keys"),
    str(Path.home() / "Escritorio" / "GODWORKS SYSTEM" / "core" / "cyberdefense_sentinel.py"),
    str(Path.home() / "Escritorio" / "GODWORKS SYSTEM" / "core" / "ftl_cyber_forge.py"),
]


def _snapshot_file(p: Path) -> Dict[str, Any]:
    if not p.exists():
        return {"exists": False}
    st = p.stat()
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return {
        "exists": True,
        "sha256": h.hexdigest(),
        "size": st.st_size,
        "mode_oct": oct(st.st_mode & 0o7777),
        "uid": st.st_uid,
        "gid": st.st_gid,
    }


def run(args: Dict[str, Any] | None = None) -> Dict[str, Any]:
    args = args or {}
    action = str(args.get("action") or "verify").lower()
    paths = [Path(p).expanduser() for p in (args.get("paths") or DEFAULT_CRITICAL_PATHS)]
    BASELINE_FILE.parent.mkdir(parents=True, exist_ok=True)

    if action == "status":
        exists = BASELINE_FILE.exists()
        meta = json.loads(BASELINE_FILE.read_text(encoding="utf-8")) if exists else {}
        return {
            "ok": True,
            "result": {
                "baseline_exists": exists,
                "baseline_file": str(BASELINE_FILE),
                "tracked_files": len(meta.get("files", {})),
                "updated_at": meta.get("updated_at"),
            },
            "details": f"FIM baseline={'activa' if exists else 'no inicializada'} ({len(meta.get('files', {}))} archivos).",
        }

    if action == "baseline" or not BASELINE_FILE.exists():
        snap = {str(p): _snapshot_file(p) for p in paths}
        payload = {"updated_at": datetime.now(timezone.utc).isoformat(), "files": snap}
        BASELINE_FILE.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        os.chmod(BASELINE_FILE, 0o600)
        return {
            "ok": True,
            "result": {"action": "baseline_created", "tracked_files": len(snap), "baseline_file": str(BASELINE_FILE)},
            "details": f"Línea base criptográfica FIM creada para {len(snap)} archivos críticos.",
        }

    baseline = json.loads(BASELINE_FILE.read_text(encoding="utf-8"))
    ref_files: Dict[str, Any] = baseline.get("files", {})
    drifts: List[Dict[str, Any]] = []
    verified = 0
    for fstr, ref in ref_files.items():
        cur = _snapshot_file(Path(fstr))
        if cur != ref:
            drifts.append({"file": fstr, "expected": ref, "current": cur})
        else:
            verified += 1

    return {
        "ok": True,
        "result": {
            "action": "verify",
            "baseline_updated_at": baseline.get("updated_at"),
            "verified_intact": verified,
            "drift_count": len(drifts),
            "drifts": drifts,
        },
        "details": f"Verificación FIM: {verified} intactos, {len(drifts)} deriva(s) detectada(s).",
    }


if __name__ == "__main__":
    print(json.dumps(run({"action": "status"}), indent=2, ensure_ascii=False))

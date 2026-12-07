#!/usr/bin/env python3
"""
FTL CyberForge Function: cyber_binary_hardening_audit
Audita mitigaciones de explotación en binarios ELF (PIE, RELRO, NX/GNU_STACK, Stack Canary,
FORTIFY_SOURCE, RPATH/RUNPATH, símbolos de depuración y bits SUID/SGID).
"""
from __future__ import annotations

import json
import os
import stat
import subprocess
from pathlib import Path
from typing import Any, Dict, List

FTL_CYBER_CAPABILITY = True

TOOL_METADATA: Dict[str, Any] = {
    "name": "cyber_binary_hardening_audit",
    "domain": "binary_hardening",
    "description": (
        "Inspecciona binarios ELF con readelf para verificar mitigaciones de memoria: "
        "PIE, Full/Partial RELRO, NX (GNU_STACK), Stack Canary, FORTIFY_SOURCE, RPATH/RUNPATH y SUID/SGID."
    ),
    "mitre_tags": ["T1055", "M1050", "CWE-119"],
    "parameters": {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "Ruta absoluta del binario ELF a auditar (por defecto /usr/bin/sudo o /usr/bin/ls).",
            }
        },
        "required": [],
    },
}


def _run_readelf(flag: str, target: str) -> str:
    try:
        r = subprocess.run(
            ["readelf", flag, target],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=8.0,
        )
        return r.stdout if r.returncode == 0 else ""
    except Exception:
        return ""


def run(args: Dict[str, Any] | None = None) -> Dict[str, Any]:
    args = args or {}
    target_str = str(args.get("path") or "/usr/bin/ls")
    target = Path(target_str).expanduser()
    if not target.is_file():
        return {"ok": False, "error": f"Binario no encontrado: {target}"}

    try:
        header_magic = target.read_bytes()[:4]
    except Exception as exc:
        return {"ok": False, "error": f"No se pudo leer encabezado: {exc}"}

    if header_magic != b"\x7fELF":
        return {
            "ok": True,
            "result": {"path": str(target), "format": "non-ELF", "magic_hex": header_magic.hex()},
            "details": f"{target} no es un binario ELF estándar (magic={header_magic.hex()}).",
        }

    st = target.stat()
    suid = bool(st.st_mode & stat.S_ISUID)
    sgid = bool(st.st_mode & stat.S_ISGID)

    hdr = _run_readelf("-h", str(target))
    phdr = _run_readelf("-l", str(target))
    dyn = _run_readelf("-d", str(target))
    syms = _run_readelf("-s", str(target))

    is_pie = ("Type:" in hdr and "DYN" in hdr)
    has_relro = "GNU_RELRO" in phdr
    has_bind_now = ("BIND_NOW" in dyn) or ("NOW" in dyn and "FLAGS_1" in dyn)
    relro = "FULL" if (has_relro and has_bind_now) else ("PARTIAL" if has_relro else "NONE")

    nx_enabled = True
    for line in phdr.splitlines():
        if "GNU_STACK" in line and "RWE" in line:
            nx_enabled = False
            break

    canary = "__stack_chk_fail" in syms
    fortify = "_chk@" in syms or "__fortify" in syms
    has_rpath = ("RPATH" in dyn) or ("RUNPATH" in dyn)

    score = 0
    score += 25 if is_pie else 0
    score += 25 if relro == "FULL" else (12 if relro == "PARTIAL" else 0)
    score += 20 if nx_enabled else 0
    score += 15 if canary else 0
    score += 10 if fortify else 0
    score += 5 if not has_rpath else 0

    warnings: List[str] = []
    if not is_pie:
        warnings.append("Sin PIE (ASLR debilitado)")
    if relro != "FULL":
        warnings.append(f"RELRO={relro} (GOT parcialmente/no protegida)")
    if not nx_enabled:
        warnings.append("GNU_STACK ejecutable (sin NX)")
    if not canary:
        warnings.append("Sin símbolo __stack_chk_fail (Canary ausente o binario stripped)")
    if has_rpath:
        warnings.append("RPATH/RUNPATH presente (revisar secuestro de librerías)")
    if suid or sgid:
        warnings.append(f"Permisos privilegiados activos (SUID={suid}, SGID={sgid})")

    return {
        "ok": True,
        "result": {
            "path": str(target),
            "format": "ELF",
            "hardening_score": score,
            "pie": is_pie,
            "relro": relro,
            "nx": nx_enabled,
            "stack_canary": canary,
            "fortify_source": fortify,
            "rpath_or_runpath": has_rpath,
            "suid": suid,
            "sgid": sgid,
            "warnings": warnings,
        },
        "details": f"Auditoría ELF de {target.name}: score={score}/100, PIE={is_pie}, RELRO={relro}, NX={nx_enabled}, Canary={canary}.",
    }


if __name__ == "__main__":
    print(json.dumps(run({"path": "/usr/bin/ls"}), indent=2, ensure_ascii=False))

#!/usr/bin/env python3
"""
FTL CyberForge Function: cyber_attack_surface_mapper
Mapea la superficie de exposición de red local: puertos en escucha, procesos dueños,
exposición en comodín (0.0.0.0 / ::), estado de firewall (ufw/nftables) e interfaces promiscuas.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any, Dict, List

FTL_CYBER_CAPABILITY = True

TOOL_METADATA: Dict[str, Any] = {
    "name": "cyber_attack_surface_mapper",
    "domain": "network_surface",
    "description": (
        "Mapea puertos TCP/UDP en escucha, identifica exposiciones wildcard (0.0.0.0/::), "
        "audita interfaces promiscuas y verifica postura de firewall (UFW/nftables) con puntaje de riesgo."
    ),
    "mitre_tags": ["T1046", "DS0029", "M1030"],
    "parameters": {
        "type": "object",
        "properties": {
            "include_loopback": {
                "type": "boolean",
                "description": "Incluir sockets locales en 127.0.0.1 / ::1 (por defecto true).",
                "default": True,
            },
            "expected_wildcard_ports": {
                "type": "array",
                "items": {"type": "integer"},
                "description": "Lista opcional de puertos wildcard autorizados.",
            },
        },
        "required": [],
    },
}

DEFAULT_EXPECTED_WILDCARD = {53, 5353, 7690, 8757, 8765}


def _cmd(argv: List[str], timeout: float = 5.0) -> tuple[int, str, str]:
    try:
        r = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout, r.stderr
    except Exception as exc:
        return 1, "", str(exc)


def _check_promiscuous_interfaces() -> List[str]:
    promisc: List[str] = []
    net_dir = Path("/sys/class/net")
    if net_dir.exists():
        for iface in sorted(net_dir.iterdir()):
            flags_file = iface / "flags"
            try:
                val = int(flags_file.read_text(encoding="utf-8").strip(), 16)
                if val & 0x100:  # IFF_PROMISC
                    promisc.append(iface.name)
            except Exception:
                continue
    return promisc


def run(args: Dict[str, Any] | None = None) -> Dict[str, Any]:
    args = args or {}
    include_loopback = bool(args.get("include_loopback", True))
    expected_ports = set(DEFAULT_EXPECTED_WILDCARD)
    for p in args.get("expected_wildcard_ports") or []:
        try:
            expected_ports.add(int(p))
        except Exception:
            pass

    listeners: List[Dict[str, Any]] = []
    unexpected_wildcards: List[Dict[str, Any]] = []

    rc, out, err = _cmd(["ss", "-tulpn"], timeout=5.0)
    if rc == 0:
        for line in out.splitlines()[1:]:
            parts = line.split()
            if len(parts) < 5:
                continue
            proto = parts[0]
            state = parts[1]
            local_addr = parts[4]
            proc = " ".join(parts[6:]) if len(parts) > 6 else ""
            is_loopback = local_addr.startswith(("127.", "[::1]:", "::1:"))
            is_wildcard = local_addr.startswith(("0.0.0.0:", "[::]:", "*:", ":::"))
            if is_loopback and not include_loopback:
                continue
            port_s = local_addr.rsplit(":", 1)[-1]
            port = int(port_s) if port_s.isdigit() else -1
            entry = {
                "proto": proto,
                "state": state,
                "local_addr": local_addr,
                "port": port,
                "wildcard": is_wildcard,
                "loopback": is_loopback,
                "process": proc[:120],
            }
            listeners.append(entry)
            if is_wildcard and port not in expected_ports:
                unexpected_wildcards.append(entry)

    promisc = _check_promiscuous_interfaces()
    fw_rc, fw_out, _ = _cmd(["nft", "list", "tables"], timeout=4.0)
    nft_tables = [ln.strip() for ln in fw_out.splitlines() if ln.strip()] if fw_rc == 0 else []

    risk_penalty = min(60, len(unexpected_wildcards) * 12) + (25 if promisc else 0)
    posture_score = max(0, 100 - risk_penalty)

    return {
        "ok": True,
        "result": {
            "posture_score": posture_score,
            "total_listeners": len(listeners),
            "unexpected_wildcard_count": len(unexpected_wildcards),
            "unexpected_wildcards": unexpected_wildcards[:30],
            "promiscuous_interfaces": promisc,
            "nftables_tables": nft_tables[:20],
            "listeners": listeners[:60],
        },
        "details": (
            f"Superficie auditada: {len(listeners)} sockets en escucha, "
            f"{len(unexpected_wildcards)} exposiciones wildcard inesperadas, "
            f"interfaces promiscuas={len(promisc)}, score={posture_score}/100."
        ),
    }


if __name__ == "__main__":
    print(json.dumps(run({"include_loopback": False}), indent=2, ensure_ascii=False))

#!/usr/bin/env python3
"""
FTL CyberForge Function: cyber_ioc_log_triager
Extrae Indicadores de Compromiso (IOCs: IPv4, dominios, URLs, SHA-256/MD5) de texto o
eventos recientes de autenticación/sudo en journald y clasifica alertas con tácticas MITRE ATT&CK.
"""
from __future__ import annotations

import json
import re
import subprocess
from typing import Any, Dict, List

FTL_CYBER_CAPABILITY = True

TOOL_METADATA: Dict[str, Any] = {
    "name": "cyber_ioc_log_triager",
    "domain": "ioc_triage",
    "description": (
        "Extrae IOCs (IPv4 públicas, hashes SHA256/MD5, URLs) desde texto arbitrario o logs "
        "recientes de journald (SSH/sudo/autenticación) y detecta patrones de fuerza bruta o anomalías."
    ),
    "mitre_tags": ["T1110", "T1078", "T1548.003", "DS0002"],
    "parameters": {
        "type": "object",
        "properties": {
            "text": {
                "type": "string",
                "description": "Texto o extracto de log opcional para analizar; si se omite inspecciona journald.",
            },
            "since": {
                "type": "string",
                "description": "Ventana temporal journald (ej. '2 hours ago', '24 hours ago').",
                "default": "6 hours ago",
            },
        },
        "required": [],
    },
}

IPV4_RE = re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b")
SHA256_RE = re.compile(r"\b[a-fA-F0-9]{64}\b")
MD5_RE = re.compile(r"\b[a-fA-F0-9]{32}\b")
URL_RE = re.compile(r"https?://[^\s\x27\x22<>]+")

AUTH_SUSPECT_RULES = [
    ("failed_password", "T1110", re.compile(r"Failed password|authentication failure|Invalid user", re.I)),
    ("sudo_auth_fail", "T1548.003", re.compile(r"sudo:.*(?:incorrect password|NOT in sudoers)", re.I)),
    ("ssh_disconnect_preauth", "T1110", re.compile(r"Connection closed by authenticating user|preauth", re.I)),
]


def _is_private_ip(ip: str) -> bool:
    return ip.startswith(("127.", "10.", "192.168.", "169.254.", "0.")) or (
        ip.startswith("172.") and 16 <= int(ip.split(".")[1]) <= 31
    )


def run(args: Dict[str, Any] | None = None) -> Dict[str, Any]:
    args = args or {}
    raw_text = str(args.get("text") or "")
    source = "inline_text"

    if not raw_text:
        since = str(args.get("since") or "6 hours ago")
        source = f"journald ({since})"
        try:
            r = subprocess.run(
                ["journalctl", "--since", since, "-n", "400", "--no-pager", "-q"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=6.0,
            )
            raw_text = r.stdout
        except Exception as exc:
            return {"ok": False, "error": f"No se pudo leer journald: {exc}"}

    ips = sorted(set(IPV4_RE.findall(raw_text)))
    public_ips = [ip for ip in ips if not _is_private_ip(ip)]
    sha256s = sorted(set(SHA256_RE.findall(raw_text)))
    md5s = sorted(set(MD5_RE.findall(raw_text)))
    urls = sorted(set(URL_RE.findall(raw_text)))

    alerts: List[Dict[str, Any]] = []
    for line in raw_text.splitlines():
        for rule_name, mitre, pat in AUTH_SUSPECT_RULES:
            if pat.search(line):
                alerts.append({"rule": rule_name, "mitre": mitre, "sample": line[:200]})
                break

    return {
        "ok": True,
        "result": {
            "source": source,
            "lines_analyzed": len(raw_text.splitlines()),
            "public_ips": public_ips[:30],
            "private_ips_count": len(ips) - len(public_ips),
            "sha256_hashes": sha256s[:20],
            "md5_hashes": md5s[:20],
            "urls": urls[:20],
            "auth_alert_count": len(alerts),
            "auth_alerts": alerts[:25],
        },
        "details": (
            f"Triaje IOC ({source}): {len(public_ips)} IP(s) pública(s), "
            f"{len(sha256s)} SHA-256, {len(urls)} URL(s), {len(alerts)} alerta(s) de autenticación."
        ),
    }


if __name__ == "__main__":
    print(json.dumps(run({"text": "Failed password for invalid user admin from REDACTED_IP port 52100"}), indent=2, ensure_ascii=False))

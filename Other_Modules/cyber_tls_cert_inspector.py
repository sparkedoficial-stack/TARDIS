#!/usr/bin/env python3
"""
FTL CyberForge Function: cyber_tls_cert_inspector
Audita postura TLS/SSL de un host autorizado: versión de protocolo, suite criptográfica,
validez del certificado, días hasta expiración, emisor y nombres SAN.
"""
from __future__ import annotations

import json
import socket
import ssl
from datetime import datetime, timezone
from typing import Any, Dict

FTL_CYBER_CAPABILITY = True

TOOL_METADATA: Dict[str, Any] = {
    "name": "cyber_tls_cert_inspector",
    "domain": "tls_crypto",
    "description": (
        "Realiza una inspección pasiva de handshake TLS/SSL sobre un endpoint autorizado, "
        "reportando protocolo negociado, cifrado, SAN, emisor y días restantes de vigencia."
    ),
    "mitre_tags": ["CWE-295", "CWE-326", "M1041"],
    "parameters": {
        "type": "object",
        "properties": {
            "host": {"type": "string", "description": "Hostname o IP a inspeccionar."},
            "port": {"type": "integer", "description": "Puerto TLS (por defecto 443).", "default": 443},
            "timeout": {"type": "number", "description": "Timeout en segundos (por defecto 5.0).", "default": 5.0},
        },
        "required": [],
    },
}


def run(args: Dict[str, Any] | None = None) -> Dict[str, Any]:
    args = args or {}
    host = str(args.get("host") or "").strip()
    port = int(args.get("port", 443))
    timeout = float(args.get("timeout", 5.0))

    if not host:
        return {
            "ok": True,
            "result": {
                "mode": "self_check",
                "openssl_version": ssl.OPENSSL_VERSION,
                "has_tls13": getattr(ssl, "HAS_TLSv1_3", False),
            },
            "details": f"Motor TLS operativo ({ssl.OPENSSL_VERSION}, TLSv1.3={getattr(ssl, 'HAS_TLSv1_3', False)}). Proporciona 'host' para auditar un endpoint.",
        }

    ctx = ssl.create_default_context()
    try:
        with socket.create_connection((host, port), timeout=timeout) as sock:
            with ctx.wrap_socket(sock, server_hostname=host) as ssock:
                cert = ssock.getpeercert() or {}
                cipher = ssock.cipher()
                proto = ssock.version()

        not_after = cert.get("notAfter", "")
        days_left = None
        if not_after:
            exp_dt = datetime.strptime(not_after, "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
            days_left = int((exp_dt - datetime.now(timezone.utc)).total_seconds() // 86400)

        san = [v for k, v in cert.get("subjectAltName", ()) if k == "DNS"]
        subject = dict(x[0] for x in cert.get("subject", ()))
        issuer = dict(x[0] for x in cert.get("issuer", ()))

        grade = "A"
        if proto not in ("TLSv1.3", "TLSv1.2"):
            grade = "C"
        elif days_left is not None and days_left < 15:
            grade = "B"

        return {
            "ok": True,
            "result": {
                "host": host,
                "port": port,
                "grade": grade,
                "protocol": proto,
                "cipher": cipher[0] if cipher else "",
                "cipher_bits": cipher[2] if cipher else 0,
                "subject_cn": subject.get("commonName", ""),
                "issuer_o": issuer.get("organizationName", issuer.get("commonName", "")),
                "not_after": not_after,
                "days_until_expiry": days_left,
                "san_count": len(san),
                "san_sample": san[:10],
            },
            "details": f"TLS {host}:{port} -> {proto} ({cipher[0] if cipher else 'n/a'}), expira en {days_left} días, grado {grade}.",
        }
    except Exception as exc:
        return {"ok": False, "error": f"Fallo inspeccionando TLS en {host}:{port}: {exc}"}


if __name__ == "__main__":
    print(json.dumps(run({}), indent=2, ensure_ascii=False))

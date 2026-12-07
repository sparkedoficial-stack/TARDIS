#!/usr/bin/env python3
"""
tardis_node_beta_daemon.py — Daemon Satélite Soberano para Nodo Beta (omarchy-2.local / iMac 14,1)
==================================================================================================
GODWORKS SYSTEM v26.4 · Extensión de Cómputo, Memoria y Alta Disponibilidad TARDIS

Biblioteca estándar pura de Python 3 (consumo <20 MiB RAM).
Expone en 0.0.0.0:8757 el contrato REST esperado por core/tardis_distributed_mesh.py:
  - GET  /api/ping      -> RTT sub-milisegundo
  - GET  /api/status    -> CPU, carga, RAM, disco, modelos Ollama, versión
  - GET  /api/health    -> alias enriquecido de /api/status
  - POST /api/exec      -> ejecución remota restringida a IPs LAN del Nodo Alfa
  - POST /api/reprogram -> recarga/actualización de estado satélite (solo Nodo Alfa)

Además envía heartbeats periódicos al Failover Hub en http://REDACTED_IP:8758/api/cluster/register.
"""
from __future__ import annotations

import http.server
import json
import os
import platform
import shutil
import socket
import socketserver
import subprocess
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, Set

VERSION = "26.4-omarchy2"
HOST = os.environ.get("NODE_BETA_BIND", "0.0.0.0")
PORT = int(os.environ.get("NODE_BETA_PORT", "8757"))
OLLAMA_URL = os.environ.get("NODE_BETA_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
PRIMARY_HUB_URL = os.environ.get("TARDIS_PRIMARY_HUB", "http://REDACTED_IP:8758").rstrip("/")
STORAGE_DIR = Path(os.environ.get("NODE_BETA_STORAGE", "/opt/imac-cluster-storage"))

ALLOWED_EXEC_IPS: Set[str] = {
    ip.strip()
    for ip in os.environ.get(
        "NODE_BETA_ALLOWED_IPS",
        "127.0.0.1,::1,REDACTED_IP,REDACTED_IP",
    ).split(",")
    if ip.strip()
}

START_TS = time.time()


def _read_meminfo() -> Dict[str, float]:
    total_kb = avail_kb = 0
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemTotal:"):
                total_kb = int(line.split()[1])
            elif line.startswith("MemAvailable:"):
                avail_kb = int(line.split()[1])
    except Exception:
        pass
    return {
        "total_mb": round(total_kb / 1024.0, 1),
        "available_mb": round(avail_kb / 1024.0, 1),
        "total_gb": round(total_kb / (1024.0 * 1024.0), 2),
        "available_gb": round(avail_kb / (1024.0 * 1024.0), 2),
    }


def _read_disk() -> Dict[str, float]:
    target = str(STORAGE_DIR if STORAGE_DIR.exists() else Path("/"))
    try:
        du = shutil.disk_usage(target)
        return {
            "path": target,
            "total_gb": round(du.total / (1024**3), 2),
            "free_gb": round(du.free / (1024**3), 2),
            "used_gb": round(du.used / (1024**3), 2),
        }
    except Exception:
        return {"path": target, "total_gb": 0.0, "free_gb": 0.0, "used_gb": 0.0}


def _ollama_models() -> list[str]:
    try:
        with urllib.request.urlopen(f"{OLLAMA_URL}/api/tags", timeout=1.5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return [m.get("name", "") for m in data.get("models", []) if m.get("name")]
    except Exception:
        return []


def collect_status() -> Dict[str, Any]:
    cores = os.cpu_count() or 4
    try:
        load_avg = [round(x, 2) for x in os.getloadavg()]
    except Exception:
        load_avg = [0.0, 0.0, 0.0]
    mem = _read_meminfo()
    disk = _read_disk()
    models = _ollama_models()
    return {
        "ok": True,
        "version": VERSION,
        "node_id": "node_beta_omarchy2",
        "hostname": socket.gethostname(),
        "os": platform.platform(),
        "uptime_s": round(time.time() - START_TS, 1),
        "cpu": {
            "cores": cores,
            "load_avg": load_avg,
        },
        "memory": mem,
        "disk": disk,
        "ollama_online": bool(models) or _tcp_open("127.0.0.1", 11434),
        "models": models,
        "storage_ready": STORAGE_DIR.exists(),
        "timestamp": time.time(),
    }


def _tcp_open(host: str, port: int, timeout: float = 0.4) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except Exception:
        return False


class ThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class NodeBetaHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return

    def _client_ip(self) -> str:
        ip = self.client_address[0]
        if ip.startswith("::ffff:"):
            ip = ip[7:]
        return ip

    def _send_json(self, code: int, payload: Dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0].rstrip("/") or "/"
        if path in ("/api/ping", "/ping"):
            self._send_json(200, {"ok": True, "node": socket.gethostname(), "version": VERSION, "ts": time.time()})
            return
        if path in ("/api/status", "/api/health", "/health", "/"):
            self._send_json(200, collect_status())
            return
        self._send_json(404, {"ok": False, "error": f"Ruta no encontrada: {path}"})

    def do_POST(self) -> None:
        path = self.path.split("?", 1)[0].rstrip("/")
        client_ip = self._client_ip()
        if client_ip not in ALLOWED_EXEC_IPS:
            self._send_json(403, {"ok": False, "error": f"IP no autorizada para ejecución remota: {client_ip}"})
            return

        length = int(self.headers.get("Content-Length", "0") or 0)
        body_raw = self.rfile.read(min(length, 262144)) if length > 0 else b"{}"
        try:
            body = json.loads(body_raw.decode("utf-8"))
        except Exception:
            self._send_json(400, {"ok": False, "error": "JSON inválido"})
            return

        if path == "/api/exec":
            cmd = str(body.get("command") or "").strip()
            timeout = max(1, min(300, int(body.get("timeout", 60))))
            if not cmd:
                self._send_json(400, {"ok": False, "error": "Parámetro 'command' requerido"})
                return
            t0 = time.perf_counter()
            try:
                proc = subprocess.run(
                    ["bash", "-lc", cmd],
                    capture_output=True,
                    text=True,
                    timeout=timeout,
                    stdin=subprocess.DEVNULL,
                )
                self._send_json(
                    200,
                    {
                        "ok": proc.returncode == 0,
                        "returncode": proc.returncode,
                        "stdout": proc.stdout[-65536:],
                        "stderr": proc.stderr[-16384:],
                        "elapsed_s": round(time.perf_counter() - t0, 3),
                    },
                )
            except subprocess.TimeoutExpired:
                self._send_json(408, {"ok": False, "returncode": 124, "error": f"Timeout ({timeout}s)"})
            except Exception as exc:
                self._send_json(500, {"ok": False, "returncode": -1, "error": str(exc)})
            return

        if path == "/api/reprogram":
            self._send_json(200, {"ok": True, "reloaded": True, "status": collect_status()})
            return

        self._send_json(404, {"ok": False, "error": f"Ruta POST no encontrada: {path}"})


def _heartbeat_loop() -> None:
    """Anuncia el nodo al Failover Hub de la estación principal periódicamente."""
    while True:
        try:
            st = collect_status()
            payload = {
                "node_id": "omarchy2_imac14_1",
                "name": f"Node Beta ({st['hostname']})",
                "ip": "REDACTED_IP",
                "port": PORT,
                "ollama_url": "http://REDACTED_IP:11434",
                "cpu": st["cpu"],
                "ram_total_gb": st["memory"]["total_gb"],
                "ram_available_gb": st["memory"]["available_gb"],
                "disk_free_gb": st["disk"]["free_gb"],
                "gpu": "Intel Iris Pro Graphics 5200 (Haswell GT3e)",
                "models": st["models"],
                "online": True,
                "version": VERSION,
            }
            req = urllib.request.Request(
                f"{PRIMARY_HUB_URL}/api/cluster/register",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "User-Agent": f"TARDIS-NodeBeta/{VERSION}"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=2.0):
                pass
        except Exception:
            pass
        time.sleep(20.0)


def main() -> None:
    threading.Thread(target=_heartbeat_loop, daemon=True, name="node-beta-heartbeat").start()
    server = ThreadingHTTPServer((HOST, PORT), NodeBetaHandler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""
core/live_stream_broker.py - Fan-out único y adaptativo del stream GOD-EYE C310.

Problema que resuelve
---------------------
Antes, cada cliente de `/tg-cam/ws` abría su propia conexión WebSocket contra el
hub del Centinela (:8797) y cada sesión de videollamada pedía un snapshot HTTP
cada 160 ms. Eso multiplicaba la transcodificación JPEG, saturaba la CPU y, sobre
todo, llenaba los buffers del túnel Cloudflare: un cliente lento bloqueaba al
resto y el video se detenía.

Este broker mantiene **una sola** conexión upstream contra el Centinela y
reparte el último fotograma a todos los suscriptores con una cola de tamaño 1:
si un cliente no puede seguir el ritmo, se descarta el fotograma viejo y se
entrega siempre el más reciente. El resultado es latencia acotada, cero
acumulación de buffers y un uso de CPU constante independientemente del número
de espectadores.

También expone telemetría agregada (FPS real, bytes/s, descartes, reconexiones)
para el endpoint `/tg-call/media-stats`.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from typing import Any, Dict, List, Optional, Tuple

import aiohttp
from aiohttp import WSMsgType

logger = logging.getLogger("TARDIS.LiveStreamBroker")

SENTINEL_HUB_URL = os.environ.get("TARDIS_C310_HUB_URL", "http://127.0.0.1:8797").rstrip("/")


def _env_int(name: str, default: int, low: int, high: int) -> int:
    try:
        return max(low, min(high, int(os.environ.get(name, str(default)))))
    except Exception:
        return default


# Perfil upstream por defecto: 480 px @ 5 fps / calidad 45 ≈ 26 KB/fotograma
# (~1.0 Mbps en base64). Es el perfil de RESPALDO cuando HLS no está disponible;
# la vía principal es H.264 720p @ 12 fps (~1.2 Mbps) servido por segmentos.
DEFAULT_WIDTH = _env_int("TARDIS_CAM_WS_WIDTH", 480, 320, 1280)
DEFAULT_QUALITY = _env_int("TARDIS_CAM_WS_QUALITY", 45, 30, 85)
DEFAULT_FPS = _env_int("TARDIS_CAM_WS_FPS", 5, 2, 15)
DEFAULT_HUD = os.environ.get("TARDIS_CAM_WS_HUD", "1").strip() not in ("0", "false", "no", "off")


class CameraStreamBroker:
    """Una conexión al hub C310, N suscriptores, cola de 1 fotograma por cliente."""

    def __init__(
        self,
        upstream_url: str = SENTINEL_HUB_URL,
        width: int = DEFAULT_WIDTH,
        quality: int = DEFAULT_QUALITY,
        fps: int = DEFAULT_FPS,
        hud: bool = DEFAULT_HUD,
    ) -> None:
        self.upstream_url = upstream_url.rstrip("/")
        self.width = width
        self.quality = quality
        self.fps = fps
        self.hud = hud
        self._task: Optional[asyncio.Task] = None
        self._stop = asyncio.Event()
        self._subs: Dict[int, Tuple[asyncio.Queue, bool, str]] = {}
        self._lock = asyncio.Lock()
        self.connected = False
        self.latest_meta: Dict[str, Any] = {}
        self.latest_frame: Optional[bytes] = None
        self.latest_ts = 0.0
        self.seq = 0
        self.reconnects = 0
        self.frames_total = 0
        self.bytes_total = 0
        self.dropped_total = 0
        self.last_error = ""
        self._fps_window: List[Tuple[float, int]] = []
        self._idle_since = time.time()

    # ------------------------------------------------------------------
    # Ciclo de vida
    # ------------------------------------------------------------------
    async def start(self) -> None:
        if self._task is None or self._task.done():
            self._stop.clear()
            self._task = asyncio.create_task(self._run(), name="camera-stream-broker")

    async def stop(self) -> None:
        self._stop.set()
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
        self._task = None
        self.connected = False

    async def _run(self) -> None:
        backoff = 1.0
        while not self._stop.is_set():
            try:
                url = (
                    f"{self.upstream_url.replace('http://', 'ws://').replace('https://', 'wss://')}"
                    f"/c310/ws?hud={1 if self.hud else 0}"
                    f"&width={self.width}&fps={self.fps}&quality={self.quality}"
                )
                timeout = aiohttp.ClientTimeout(total=None, sock_connect=5, sock_read=35)
                async with aiohttp.ClientSession(timeout=timeout) as sess:
                    async with sess.ws_connect(url, heartbeat=20, max_msg_size=8 * 1024 * 1024) as ws:
                        self.connected = True
                        self.last_error = ""
                        backoff = 1.0
                        logger.info(
                            "Broker C310 conectado (%dx? @ %sfps q%s)",
                            self.width,
                            self.fps,
                            self.quality,
                        )
                        async for msg in ws:
                            if self._stop.is_set():
                                break
                            if msg.type == WSMsgType.TEXT:
                                try:
                                    data = json.loads(msg.data)
                                except Exception:
                                    continue
                                if isinstance(data, dict):
                                    self.latest_meta = data
                                    if data.get("stream_connected") is not None:
                                        self.connected = bool(data.get("stream_connected"))
                            elif msg.type == WSMsgType.BINARY:
                                self._publish(bytes(msg.data))
                            elif msg.type in (WSMsgType.CLOSE, WSMsgType.CLOSING, WSMsgType.CLOSED):
                                break
                            elif msg.type == WSMsgType.ERROR:
                                break
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.last_error = str(exc)
                logger.debug("Broker C310 interrumpido: %s", exc)
            finally:
                self.connected = False
            self.reconnects += 1
            if self._stop.is_set():
                break
            await asyncio.sleep(backoff)
            backoff = min(30.0, backoff * 1.8)

    # ------------------------------------------------------------------
    # Publicación / suscripciones
    # ------------------------------------------------------------------
    def _publish(self, jpeg: bytes) -> None:
        if not jpeg:
            return
        now = time.time()
        self.seq += 1
        self.latest_frame = jpeg
        self.latest_ts = now
        self.frames_total += 1
        self.bytes_total += len(jpeg)
        self._fps_window.append((now, len(jpeg)))
        self._fps_window = [(t, n) for (t, n) in self._fps_window if now - t <= 5.0]
        self._idle_since = now

        for q, _meta_only, _cid in list(self._subs.values()):
            try:
                if q.full():
                    try:
                        q.get_nowait()
                        self.dropped_total += 1
                    except asyncio.QueueEmpty:
                        pass
                q.put_nowait((dict(self.latest_meta), jpeg))
            except Exception:
                pass

    async def subscribe(self, client_id: str = "", meta_only: bool = False) -> asyncio.Queue:
        """Devuelve una cola de 1 elemento; siempre entrega el último fotograma."""
        q: asyncio.Queue = asyncio.Queue(maxsize=1)
        async with self._lock:
            self._subs[id(q)] = (q, bool(meta_only), client_id)
        await self.start()
        # Empujar el último fotograma disponible para arranque inmediato.
        if self.latest_frame is not None:
            try:
                q.put_nowait((dict(self.latest_meta), self.latest_frame))
            except Exception:
                pass
        return q

    async def unsubscribe(self, q: asyncio.Queue) -> None:
        async with self._lock:
            self._subs.pop(id(q), None)

    async def set_profile(self, width: Optional[int] = None, quality: Optional[int] = None, fps: Optional[int] = None) -> None:
        """Ajusta el perfil upstream. Si cambia, reconecta para aplicarlo."""
        new_w = max(320, min(1280, int(width))) if width else self.width
        new_q = max(30, min(85, int(quality))) if quality else self.quality
        new_f = max(2, min(15, int(fps))) if fps else self.fps
        if (new_w, new_q, new_f) == (self.width, self.quality, self.fps):
            return
        self.width, self.quality, self.fps = new_w, new_q, new_f
        logger.info("Broker C310 reconfigurado: %dx? @ %sfps q%s", new_w, new_f, new_q)
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
        self._task = None
        if self.subscriber_count() > 0:
            await self.start()

    def latest(self) -> Tuple[Dict[str, Any], Optional[bytes]]:
        return dict(self.latest_meta), self.latest_frame

    def subscriber_count(self) -> int:
        return len(self._subs)

    def stats(self) -> Dict[str, Any]:
        now = time.time()
        window = self._fps_window
        fps = 0.0
        kbps = 0.0
        if len(window) >= 2:
            span = max(0.001, window[-1][0] - window[0][0])
            fps = (len(window) - 1) / span
            kbps = (sum(n for _, n in window) * 8.0) / span / 1000.0
        return {
            "connected": self.connected,
            "upstream": self.upstream_url,
            "profile": {
                "width": self.width,
                "fps": self.fps,
                "quality": self.quality,
                "hud": self.hud,
            },
            "subscribers": self.subscriber_count(),
            "seq": self.seq,
            "frames_total": self.frames_total,
            "bytes_total": self.bytes_total,
            "dropped_total": self.dropped_total,
            "reconnects": self.reconnects,
            "fps_5s": round(fps, 2),
            "kbps_5s": round(kbps, 1),
            "frame_kb": round(len(self.latest_frame) / 1024.0, 1) if self.latest_frame else 0.0,
            "latest_age_sec": round(now - self.latest_ts, 2) if self.latest_ts else None,
            "last_error": self.last_error,
        }


_BROKER: Optional[CameraStreamBroker] = None


def get_camera_stream_broker() -> CameraStreamBroker:
    global _BROKER
    if _BROKER is None:
        _BROKER = CameraStreamBroker()
    return _BROKER

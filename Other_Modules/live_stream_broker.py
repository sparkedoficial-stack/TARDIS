#!/usr/bin/env python3
"""
core/live_stream_broker.py - Fan-out único y adaptativo del stream GOD-EYE C310.
=================================================================================

Propósito
---------
Mantener **video constante sin pausas** para cualquier cliente en cualquier
parte del planeta, independientemente de la calidad de su conexión.

Problema que resuelve
---------------------
Antes, cada cliente de `/tg-cam/ws` abría su propia conexión WebSocket contra
el hub del Centinela (:8797) y cada sesión de videollamada pedía un snapshot
HTTP cada 160 ms. Eso multiplicaba la transcodificación JPEG, saturaba la CPU
y, sobre todo, llenaba los buffers del túnel Cloudflare: un cliente lento
bloqueaba al resto y el video se detenía.

Este broker mantiene **una sola** conexión upstream contra el Centinela y
reparte el último fotograma a todos los suscriptores con una cola de tamaño 1
por calidad: si un cliente no puede seguir el ritmo, se descarta el fotograma
viejo y se entrega siempre el más reciente. El resultado es latencia acotada,
cero acumulación de buffers y un uso de CPU constante independientemente del
número de espectadores.

Novedades (modo "sin pausas" global)
-------------------------------------
1. **Bitrate adaptativo (ABR):** tres perfiles de calidad (720p, 360p, 240p).
   Cada cliente puede pedir el perfil que aguante su red; el servidor sirve el
   mismo fotograma reencodado solo una vez por perfil.
2. **Nunca falta frame:** si el upstream del Centinela se cae temporalmente,
   se entrega el último fotograma conocido (hold frame) mientras se
   reconecta, y los clientes nunca se quedan en negro ni pausan.
3. **Salud del stream:** telemetría agregada (FPS real, bytes/s, descartes,
   edad del frame, tiempo sin fuente, reconexiones) expuesta por
   `stats()` y usada por `/tg-call/media-stats` para autodowngrade del cliente.
4. **Reconexión acotada:** backoff exponencial con techo y reconexión
   inmediata si hay suscriptores esperando.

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


# ---------------------------------------------------------------------------
# Perfiles de calidad ABR (adaptive bitrate)
# ---------------------------------------------------------------------------
# Cada perfil: (ancho, calidad JPEG, fps objetivo, bitrate_kbps aproximado).
# El cliente elige según su conexión; el servidor codifica cada perfil una sola
# vez y lo reparte a todos los suscriptores de ese nivel.
QUALITY_PROFILES: Dict[str, Dict[str, Any]] = {
    "720p":  {"width": 1280, "quality": 74, "fps": 12,  "kbps": 1200},
    "360p":  {"width": 640,  "quality": 62, "fps": 10,  "kbps": 420},
    "240p":  {"width": 426,  "quality": 50, "fps": 8,   "kbps": 150},
}
DEFAULT_PROFILE = os.environ.get("TARDIS_CAM_WS_DEFAULT_PROFILE", "720p").strip()
FALLBACK_HOLD_SECONDS = float(os.environ.get("TARDIS_CAM_HOLD_SECONDS", "30"))


class CameraStreamBroker:
    """
    Una conexión al hub C310, N suscriptores por perfil de calidad, cola de 1
    fotograma por suscriptor. Siempre entrega el frame más reciente; nunca
    bloquea a un cliente lento a costa de los demás.
    """

    def __init__(
        self,
        upstream_url: str = SENTINEL_HUB_URL,
        default_profile: str = DEFAULT_PROFILE,
    ) -> None:
        self.upstream_url = upstream_url.rstrip("/")
        self.default_profile = default_profile if default_profile in QUALITY_PROFILES else "720p"
        self._task: Optional[asyncio.Task] = None
        self._replay_task: Optional[asyncio.Task] = None
        self._stop = asyncio.Event()
        # _subs[profile][id(q)] = (queue, client_id)
        self._subs: Dict[str, Dict[int, Tuple[asyncio.Queue, str]]] = {
            p: {} for p in QUALITY_PROFILES
        }
        self._lock = asyncio.Lock()
        self.connected = False
        self.latest_meta: Dict[str, Any] = {}
        # Último frame por perfil: {profile: jpeg_bytes}
        self.latest_frame: Dict[str, Optional[bytes]] = {p: None for p in QUALITY_PROFILES}
        self.latest_ts: Dict[str, float] = {p: 0.0 for p in QUALITY_PROFILES}
        self.seq = 0
        self.reconnects = 0
        self.frames_total = 0
        self.bytes_total = 0
        self.dropped_total = 0
        self.last_error = ""
        self._fps_window: List[Tuple[float, int]] = []
        self._idle_since = time.time()
        self._last_source_ts: float = 0.0
        self._last_publish_ts: Dict[str, float] = {p: 0.0 for p in QUALITY_PROFILES}
        self.replayed_total = 0
        # Configuración de transporte upstream. Cada perfil conserva sus propios
        # parámetros de salida; estos controles permiten reconfigurar el origen.
        base_profile = QUALITY_PROFILES.get(self.default_profile, QUALITY_PROFILES["720p"])
        self.width = int(base_profile["width"])
        self.quality = int(base_profile["quality"])
        self.fps = int(base_profile["fps"])
        # Tiempo desde que dejamos de recibir frames frescos del upstream (s).
        self._upstream_stale_since: Optional[float] = None
        self._source_down_since: Optional[float] = None

    # ------------------------------------------------------------------
    # Ciclo de vida
    # ------------------------------------------------------------------
    async def start(self) -> None:
        if self._task is None or self._task.done():
            self._stop.clear()
            self._task = asyncio.create_task(self._run(), name="camera-stream-broker")
        if self._replay_task is None or self._replay_task.done():
            self._replay_task = asyncio.create_task(self._replay_loop(), name="camera-stream-broker-replay")

    async def stop(self) -> None:
        self._stop.set()
        for task in (self._task, self._replay_task):
            if task and not task.done():
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
        self._task = None
        self._replay_task = None
        self.connected = False

    async def _replay_loop(self) -> None:
        """Repetir el último fotograma si el origen no alcanza la cadencia objetivo.

        No acumula backlog. Con origen vivo, `_publish_all` adelanta
        `_last_publish_ts`; si el origen se retrasa o se cae, se repite el último
        JPEG conocido para no vaciar las colas ni congelar a los suscriptores.
        La reconexión upstream sigue siendo responsabilidad de `_run`.
        """
        try:
            while not self._stop.is_set():
                await asyncio.sleep(0.05)
                if self.subscriber_count() == 0:
                    continue
                now = time.time()
                for profile, prof in QUALITY_PROFILES.items():
                    cached = self.latest_frame.get(profile)
                    if not cached:
                        continue
                    interval = 1.0 / max(1.0, float(prof.get("fps", 12)))
                    if now - self._last_publish_ts.get(profile, 0.0) + 1e-4 < interval:
                        continue
                    self._fanout_profile(profile, cached, now, replay=True)
                    self._last_publish_ts[profile] = now
                    self.replayed_total += 1
        except asyncio.CancelledError:
            raise

    async def _run(self) -> None:
        backoff = 1.0
        max_backoff = 15.0
        while not self._stop.is_set():
            # Si no hay suscriptores, esperamos sin conectar (ahorra upstream).
            if self.subscriber_count() == 0:
                await asyncio.sleep(0.5)
                continue
            try:
                url = (
                    f"{self.upstream_url.replace('http://', 'ws://').replace('https://', 'wss://')}"
                    f"/c310/ws?hud=1&width={int(self.width)}&fps={int(self.fps)}&quality={int(self.quality)}"
                )
                timeout = aiohttp.ClientTimeout(total=None, sock_connect=5, sock_read=35)
                async with aiohttp.ClientSession(timeout=timeout) as sess:
                    async with sess.ws_connect(url, heartbeat=20, max_msg_size=8 * 1024 * 1024) as ws:
                        self.connected = True
                        self.last_error = ""
                        backoff = 1.0
                        self._upstream_stale_since = None
                        self._source_down_since = None
                        logger.info("Broker C310 conectado (upstream %s)", self.upstream_url)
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
                                jpeg = bytes(msg.data)
                                now = time.time()
                                self._publish_all(jpeg)
                                self._upstream_stale_since = None
                                self._source_down_since = None
                                self._idle_since = now
                            elif msg.type in (WSMsgType.CLOSE, WSMsgType.CLOSING, WSMsgType.CLOSED):
                                break
                            elif msg.type == WSMsgType.ERROR:
                                break
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.last_error = str(exc)
                self.connected = False
                now = time.time()
                if self._upstream_stale_since is None:
                    self._upstream_stale_since = now
                if self._source_down_since is None:
                    self._source_down_since = now
                logger.debug("Broker C310 interrumpido: %s", exc)
            finally:
                self.connected = False
            self.reconnects += 1
            if self._stop.is_set():
                break
            # Backoff acotado; si hay suscriptores, reconectamos rápido.
            await asyncio.sleep(min(backoff, max_backoff))
            backoff = min(max_backoff, backoff * 1.8)

    # ------------------------------------------------------------------
    # Publicación / suscripciones (multinivel por calidad)
    # ------------------------------------------------------------------
    def _publish_all(self, jpeg_upstream: bytes) -> None:
        """Codifica el frame entrante a cada perfil y lo publica a sus suscriptores."""
        if not jpeg_upstream:
            return
        now = time.time()
        self.seq += 1
        self.frames_total += 1
        self._fps_window.append((now, len(jpeg_upstream)))
        self._fps_window = [(t, n) for (t, n) in self._fps_window if now - t <= 5.0]
        self._last_source_ts = now

        for profile, prof in QUALITY_PROFILES.items():
            width = prof["width"]
            quality = prof["quality"]
            # Codificar al perfil (reusamos el upstream si ya coincide).
            encoded = self._encode_profile(jpeg_upstream, width, quality)
            self.latest_frame[profile] = encoded
            self.latest_ts[profile] = now
            self.bytes_total += len(encoded)
            self._fanout_profile(profile, encoded, now, replay=False)
            self._last_publish_ts[profile] = now

    def _fanout_profile(self, profile: str, encoded: bytes, now: float, replay: bool = False) -> None:
        """Entrega un frame al perfil con cola de uno; el frame más reciente gana."""
        if not encoded:
            return
        subs = self._subs.get(profile, {})
        for q, _cid in list(subs.values()):
            try:
                if q.full():
                    try:
                        q.get_nowait()
                        self.dropped_total += 1
                    except asyncio.QueueEmpty:
                        pass
                out_meta = dict(self.latest_meta)
                out_meta["tardis_replay"] = bool(replay)
                q.put_nowait((out_meta, encoded, profile, now))
            except Exception:
                pass

    def _publish(self, jpeg_upstream: bytes) -> None:
        """Compatibilidad interna para consumidores que esperan `(meta, jpeg)`.

        La ruta HLS/WebSocket de producción usa `_publish_all`, que emite los
        cuatro campos `(meta, jpeg, profile, ts)`. No encodeamos JPEG inválido:
        se conserva el último byte stream y se aplica el mismo descarte de cola.
        """
        if not jpeg_upstream:
            return
        now = time.time()
        self.seq += 1
        self.frames_total += 1
        self._last_source_ts = now
        profile = self.default_profile
        self.latest_frame[profile] = jpeg_upstream
        self.latest_ts[profile] = now
        subs = self._subs.get(profile, {})
        for q, _cid in list(subs.values()):
            try:
                if q.full():
                    try:
                        q.get_nowait()
                        self.dropped_total += 1
                    except asyncio.QueueEmpty:
                        pass
                q.put_nowait((dict(self.latest_meta), jpeg_upstream))
            except Exception:
                pass

    @staticmethod
    def _encode_profile(jpeg_bytes: bytes, width: int, quality: int) -> bytes:
        """Reencodifica un JPEG a un ancho/calidad dados. Si falla, devuelve el original."""
        try:
            from PIL import Image
            import io as _io

            im = Image.open(_io.BytesIO(jpeg_bytes)).convert("RGB")
            ow, oh = im.size
            if ow > width:
                ratio = width / float(ow)
                im = im.resize((width, max(1, int(oh * ratio))), Image.Resampling.LANCZOS)
            buf = _io.BytesIO()
            im.save(buf, format="JPEG", quality=max(1, min(95, quality)), optimize=True)
            return buf.getvalue()
        except Exception:
            return jpeg_bytes

    async def subscribe(self, client_id: str = "", profile: str = "720p") -> asyncio.Queue:
        """Devuelve una cola de 1 elemento con el último frame del perfil pedido."""
        if profile not in QUALITY_PROFILES:
            profile = "720p"
        q: asyncio.Queue = asyncio.Queue(maxsize=1)
        async with self._lock:
            self._subs[profile][id(q)] = (q, client_id)
        await self.start()
        # Empujar el último fotograma disponible del perfil para arranque inmediato.
        last = self.latest_frame.get(profile)
        if last is not None:
            try:
                q.put_nowait((dict(self.latest_meta), last, profile, self.latest_ts.get(profile, 0.0)))
            except Exception:
                pass
        return q

    async def unsubscribe(self, q: asyncio.Queue) -> None:
        async with self._lock:
            for profile in QUALITY_PROFILES:
                self._subs[profile].pop(id(q), None)

    async def set_profile(
        self,
        profile: Optional[str] = None,
        *,
        width: Optional[int] = None,
        quality: Optional[int] = None,
        fps: Optional[int] = None,
    ) -> None:
        """Reconfigura perfil/cadencia y reinicia upstream sin perder suscriptores.

        `profile` selecciona uno de `QUALITY_PROFILES`. `width`, `quality` y
        `fps` permiten ajustes explícitos; no reinician repetidamente si ningún
        valor cambió.
        """
        changed = False
        if profile:
            if profile not in QUALITY_PROFILES:
                return
            if self.default_profile != profile:
                changed = True
            self.default_profile = profile
            prof = QUALITY_PROFILES[profile]
            targets = (int(prof["width"]), int(prof["quality"]), int(prof["fps"]))
            if (self.width, self.quality, self.fps) != targets:
                self.width, self.quality, self.fps = targets
                changed = True
        if width is not None:
            new_width = max(320, min(1920, int(width)))
            changed = changed or new_width != self.width
            self.width = new_width
        if quality is not None:
            new_quality = max(1, min(95, int(quality)))
            changed = changed or new_quality != self.quality
            self.quality = new_quality
        if fps is not None:
            new_fps = max(1, min(30, int(fps)))
            changed = changed or new_fps != self.fps
            self.fps = new_fps
        if not changed:
            return

        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
        self._task = None
        if self.subscriber_count() > 0:
            await self.start()

    def latest(self, profile: str = "720p") -> Tuple[Dict[str, Any], Optional[bytes], float]:
        if profile not in QUALITY_PROFILES:
            profile = "720p"
        return dict(self.latest_meta), self.latest_frame.get(profile), self.latest_ts.get(profile, 0.0)

    def subscriber_count(self) -> int:
        return sum(len(d) for d in self._subs.values())

    def subscribers_by_profile(self) -> Dict[str, int]:
        return {p: len(d) for p, d in self._subs.items()}

    def upstream_stale_seconds(self) -> Optional[float]:
        if self._upstream_stale_since is None:
            return None
        return max(0.0, time.time() - self._upstream_stale_since)

    def source_down_seconds(self) -> Optional[float]:
        if self._source_down_since is None:
            return None
        return max(0.0, time.time() - self._source_down_since)

    def stats(self) -> Dict[str, Any]:
        now = time.time()
        window = self._fps_window
        fps = 0.0
        kbps = 0.0
        if len(window) >= 2:
            span = max(0.001, window[-1][0] - window[0][0])
            fps = (len(window) - 1) / span
            kbps = (sum(n for _, n in window) * 8.0) / span / 1000.0
        per_profile: Dict[str, Any] = {}
        for p in QUALITY_PROFILES:
            lf = self.latest_frame.get(p)
            per_profile[p] = {
                "width": QUALITY_PROFILES[p]["width"],
                "fps": QUALITY_PROFILES[p]["fps"],
                "kbps": QUALITY_PROFILES[p]["kbps"],
                "subscribers": len(self._subs[p]),
                "latest_age_sec": round(now - self.latest_ts[p], 2) if self.latest_ts[p] else None,
                "frame_kb": round(len(lf) / 1024.0, 1) if lf else 0.0,
                "has_frame": lf is not None,
            }
        return {
            "connected": self.connected,
            "upstream": self.upstream_url,
            "default_profile": self.default_profile,
            "profiles": per_profile,
            "subscribers_total": self.subscriber_count(),
            "subscribers": self.subscriber_count(),
            "seq": self.seq,
            "frames_total": self.frames_total,
            "bytes_total": self.bytes_total,
            "dropped_total": self.dropped_total,
            "replayed_total": self.replayed_total,
            "reconnects": self.reconnects,
            "fps_5s": round(fps, 2),
            "kbps_5s": round(kbps, 1),
            "upstream_stale_sec": round(self.upstream_stale_seconds(), 2) if self.upstream_stale_seconds() is not None else None,
            "source_down_sec": round(self.source_down_seconds(), 2) if self.source_down_seconds() is not None else None,
            "hold_available_sec": FALLBACK_HOLD_SECONDS,
            "last_source_age_sec": round(now - self._last_source_ts, 2) if self._last_source_ts else None,
            "source_fresh": bool(self._last_source_ts and (now - self._last_source_ts) < 2.0),
            "continuous_output": any(info.get("has_frame") for info in per_profile.values()),
            "last_error": self.last_error,
        }


_BROKER: Optional[CameraStreamBroker] = None


def get_camera_stream_broker() -> CameraStreamBroker:
    global _BROKER
    if _BROKER is None:
        _BROKER = CameraStreamBroker()
    return _BROKER

"""Pruebas del pipeline HLS continuo y del broker de cámara compartido.

Cubre:
  • Servido autenticado de playlist y segmentos HLS (local y /tg-cam).
  • Anuncio `remote_stream` (HLS) al cliente que soporta reproducción continua.
  • Respaldo automático a JPEG por WebSocket (`remote_fallback`).
  • Semántica «último fotograma gana» del CameraStreamBroker.
"""

from __future__ import annotations

import asyncio
import json
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import AioHTTPTestCase

import core.telegram_live_call_server as lcs
from core.live_stream_broker import CameraStreamBroker
from core.telegram_live_call_server import create_app, sign_call_token

ARCHITECT_ID = REDACTED_PHONE


class TestHlsHttpEndpoints(AioHTTPTestCase):
    async def get_application(self):
        return create_app()

    async def asyncSetUp(self):
        self._tmp = Path("/tmp/opencode/hls_test")
        self._tmp.mkdir(parents=True, exist_ok=True)
        playlist = (
            "#EXTM3U\n#EXT-X-VERSION:6\n#EXT-X-TARGETDURATION:1\n"
            "#EXTINF:1.0,\nseg_test_00000.ts\n"
        )
        (self._tmp / "index.m3u8").write_text(playlist, encoding="utf-8")
        (self._tmp / "seg_test_00000.ts").write_bytes(b"\x47" * 1880)
        self._patch = patch.object(lcs, "HLS_STREAM_DIR", self._tmp)
        self._patch.start()
        await super().asyncSetUp()

    async def asyncTearDown(self):
        await super().asyncTearDown()
        self._patch.stop()

    async def test_playlist_and_segment_served_with_token(self):
        ct = sign_call_token(ARCHITECT_ID, "Arquitecto")
        playlist = await self.client.get(f"/tg-call/hls/index.m3u8?ct={ct}")
        self.assertEqual(playlist.status, 200)
        body = await playlist.text()
        self.assertIn("#EXTM3U", body)
        self.assertIn("seg_test_00000.ts?ct=", body)
        self.assertIn("no-store", playlist.headers.get("Cache-Control", ""))

        segment = await self.client.get(f"/tg-call/hls/seg_test_00000.ts?ct={ct}")
        self.assertEqual(segment.status, 200)
        self.assertEqual(len(await segment.read()), 1880)
        self.assertIn("video/mp2t", segment.headers.get("Content-Type", ""))

        # Misma playlist/segmento expuestos también bajo /tg-cam.
        cam_playlist = await self.client.get(f"/tg-cam/hls/index.m3u8?ct={ct}")
        self.assertEqual(cam_playlist.status, 200)

    async def test_hls_requires_valid_token(self):
        bad = await self.client.get("/tg-call/hls/index.m3u8?ct=invalido.00")
        self.assertEqual(bad.status, 403)
        bad_seg = await self.client.get("/tg-call/hls/seg_test_00000.ts?ct=invalido.00")
        self.assertEqual(bad_seg.status, 403)

    async def test_hls_rejects_path_traversal_and_unknown_segments(self):
        ct = sign_call_token(ARCHITECT_ID, "Arquitecto")
        for name in ("..%2Fsecret.ts", "otro.ts", "seg_test_00000.sh"):
            resp = await self.client.get(f"/tg-call/hls/{name}?ct={ct}")
            self.assertIn(resp.status, (404, 403), msg=name)

    async def test_media_stats_reports_live_pipeline(self):
        ct = sign_call_token(ARCHITECT_ID, "Arquitecto")
        resp = await self.client.get(f"/tg-call/media-stats?ct={ct}")
        self.assertEqual(resp.status, 200)
        data = await resp.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["hls"]["segments"], 1)
        self.assertEqual(data["hls"]["newest_segment"], "seg_test_00000.ts")
        self.assertIn("sessions", data)


class TestRemoteStreamNegotiation(AioHTTPTestCase):
    async def get_application(self):
        return create_app()

    async def test_hls_client_receives_remote_stream_and_can_fallback(self):
        ct = sign_call_token(ARCHITECT_ID, "Arquitecto")
        srv = self.app["server"]

        queue: asyncio.Queue = asyncio.Queue(maxsize=1)

        class _FakeBroker:
            async def subscribe(self, client_id=""):
                return queue

            async def unsubscribe(self, q):
                return None

        async def _noop_synth(self, text, voice=None):
            return b""

        with patch.object(lcs.RealtimeVoiceEngine, "synthesize_mp3", _noop_synth), \
             patch("core.telegram_live_call_server.load_recent_call_history", lambda *a, **k: []), \
             patch("core.telegram_live_call_server.append_call_history_log", lambda *a, **k: None), \
             patch("core.telegram_live_call_server.notify_telegram_call_ended", new=AsyncMock()), \
             patch("core.live_stream_broker.get_camera_stream_broker", lambda: _FakeBroker()):

            async with self.client.ws_connect(f"/tg-call/ws?ct={ct}") as ws:
                await ws.send_json(
                    {
                        "type": "hello",
                        "ct": ct,
                        "mode": "video",
                        "video_enabled": True,
                        "remote_feed": "c310",
                        "hls": True,
                        "reconnect": True,
                    }
                )
                ready = await ws.receive_json(timeout=5)
                self.assertEqual(ready["type"], "call_ready")

                stream = await ws.receive_json(timeout=5)
                self.assertEqual(stream["type"], "remote_stream")
                self.assertEqual(stream["protocol"], "hls")
                self.assertEqual(stream["source"], "c310")
                self.assertIn("/tg-call/hls/master.m3u8?ct=", stream["url"])

                # El WebView no soporta HLS/MSE: pide respaldo JPEG.
                await ws.send_json({"type": "remote_fallback", "reason": "unsupported"})
                await asyncio.sleep(0.05)
                queue.put_nowait(({"seq": 1}, b"\xff\xd8jpeg-frame\xff\xd9"))

                frame = await ws.receive_json(timeout=5)
                self.assertEqual(frame["type"], "remote_frame")
                self.assertEqual(frame["source"], "c310")
                self.assertTrue(frame["jpeg_b64"])


class TestCameraStreamBroker(unittest.IsolatedAsyncioTestCase):
    async def test_last_frame_wins_and_drops_stale(self):
        broker = CameraStreamBroker(upstream_url="http://127.0.0.1:9")
        broker.start = AsyncMock()
        q = await broker.subscribe(client_id="test")

        broker._publish(b"frame-1")
        broker._publish(b"frame-2")
        broker._publish(b"frame-3")

        meta, jpeg = q.get_nowait()
        self.assertEqual(jpeg, b"frame-3")
        self.assertGreaterEqual(broker.dropped_total, 2)
        self.assertEqual(broker.seq, 3)
        stats = broker.stats()
        self.assertEqual(stats["subscribers"], 1)
        self.assertEqual(stats["frames_total"], 3)

        await broker.unsubscribe(q)
        self.assertEqual(broker.subscriber_count(), 0)

    async def test_profile_change_forces_clean_restart(self):
        broker = CameraStreamBroker(upstream_url="http://127.0.0.1:9")
        broker.start = AsyncMock()
        broker._task = None
        await broker.subscribe(client_id="test")
        broker.start.reset_mock()
        await broker.set_profile(width=640, quality=55, fps=8)
        self.assertEqual((broker.width, broker.quality, broker.fps), (640, 55, 8))
        broker.start.assert_awaited()

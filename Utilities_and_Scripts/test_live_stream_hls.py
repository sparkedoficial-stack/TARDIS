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

    async def test_master_playlist_rewrites_variant_tokens(self):
        ct = sign_call_token(ARCHITECT_ID, "Arquitecto")
        (self._tmp / "master.m3u8").write_text(
            "#EXTM3U\n"
            "#EXT-X-STREAM-INF:BANDWIDTH=1550000,RESOLUTION=1280x720,FRAME-RATE=12\n"
            "index.m3u8\n"
            "#EXT-X-STREAM-INF:BANDWIDTH=560000,RESOLUTION=640x360,FRAME-RATE=10\n"
            "index_low.m3u8\n",
            encoding="utf-8",
        )
        resp = await self.client.get(f"/tg-call/hls/master.m3u8?ct={ct}")
        self.assertEqual(resp.status, 200)
        text = await resp.text()
        self.assertIn("index.m3u8?ct=", text)
        self.assertIn("index_low.m3u8?ct=", text)

        # La ruta compatible index.m3u8 debe seguir sirviendo la variante 720p,
        # nunca el master (evita recursión master→index→master).
        media = await self.client.get(f"/tg-call/hls/index.m3u8?ct={ct}")
        media_text = await media.text()
        self.assertIn("#EXTINF", media_text)
        self.assertNotIn("#EXT-X-STREAM-INF", media_text)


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


class TestContinuousVideoContract(unittest.TestCase):
    def test_local_video_frames_are_constant_and_hls_loads_abr_master(self):
        from core.videocall_webapp_ui import render_live_call_and_video_html

        html = render_live_call_and_video_html(
            initial_ct="ct-test",
            default_voice="x",
            available_voices=[],
            initial_mode="video",
        )
        self.assertIn("FRAME_INTERVAL_MS = 1000 / 12", html)
        self.assertNotIn("let changed = true", html)
        self.assertNotIn("if (changed)", html)
        self.assertNotIn("document.hidden ? 1000", html)
        self.assertIn("startHlsFeed(msg.url, currentProfile);", html)
        self.assertIn("hlsPlayer.nextLevel = nextIdx;", html)

    def test_global_stream_watchdog_and_gapless_audio_contract(self):
        """El cliente debe recuperarse de un stall y encadenar la voz sin huecos."""
        from core.telegram_live_call_server import (
            AVAILABLE_VOICES,
            DEFAULT_VOICE,
            render_camera_webapp_html,
        )
        from core.videocall_webapp_ui import render_live_call_and_video_html

        call_html = render_live_call_and_video_html(
            initial_ct="ct-test",
            default_voice=DEFAULT_VOICE,
            available_voices=AVAILABLE_VOICES,
            initial_mode="video",
        )
        for marker in (
            "startHlsWatchdog",
            "nudgeHlsToLiveEdge",
            "enqueueAiAudio",
            "pumpAudioQueue",
            "nextAudioTime",
            "audioGeneration",
        ):
            self.assertIn(marker, call_html)
        cam_html = render_camera_webapp_html("ct-test")
        for marker in ("startLiveWatchdog", "nudgeLiveVideo", "mjpegRetryMs", "liveImg.onerror"):
            self.assertIn(marker, cam_html)

    def test_ffmpeg_hls_uses_constant_frame_rate_and_atomic_segments(self):
        from core.tapo_c310_sentinel import BoundedTapoStreamer

        streamer = BoundedTapoStreamer(
            tapo=None,
            audio=[],
            quality="HD",
            mode="pipe",
            hls_output_dir="/tmp/opencode/hls_cfr_test",
        )
        # El test `test_encoder_keeps_twelve_second_window` construye sin hls_output_dir;
        # aquí forzamos la salida HLS sin iniciar procesos.
        cmd = streamer.build_ffmpeg_cmd()
        self.assertGreaterEqual(cmd.count("-fps_mode"), 1)
        fps_idx = cmd.index("-fps_mode")
        self.assertEqual(cmd[fps_idx + 1], "cfr")
        hls_idx = cmd.index("-hls_flags")
        self.assertIn("temp_file", cmd[hls_idx + 1].split("+"))
        self.assertIn("independent_segments", cmd[hls_idx + 1].split("+"))


class TestCameraStreamBrokerReplay(unittest.IsolatedAsyncioTestCase):
    async def test_replays_last_frame_without_accumulating_stale_frames(self):
        broker = CameraStreamBroker(upstream_url="http://127.0.0.1:9")
        broker.start = AsyncMock()
        q = await broker.subscribe(client_id="replay", profile="720p")

        original = b"\xff\xd8constant-frame\xff\xd9"
        broker._publish_all(original)
        initial = q.get_nowait()
        self.assertEqual(len(initial), 4)
        while not q.empty():
            q.get_nowait()
        broker._last_publish_ts["720p"] = 0.0

        replay_task = asyncio.create_task(broker._replay_loop())
        try:
            replayed = await asyncio.wait_for(q.get(), timeout=1.0)
        finally:
            replay_task.cancel()
            try:
                await replay_task
            except asyncio.CancelledError:
                pass

        self.assertTrue(replayed[1])
        self.assertTrue(replayed[0].get("tardis_replay"))
        self.assertLessEqual(q.qsize(), 1)
        await broker.unsubscribe(q)


class TestHlsGlobalStreamResilience(AioHTTPTestCase):
    """Garantías de continuidad del video para clientes en cualquier red/país."""

    async def get_application(self):
        return create_app()

    async def asyncSetUp(self):
        self._tmp = Path("/tmp/opencode/hls_test_resilience")
        self._tmp.mkdir(parents=True, exist_ok=True)
        for stale in self._tmp.glob("*.m3u8"):
            stale.unlink(missing_ok=True)
        playlist = (
            "#EXTM3U\n#EXT-X-VERSION:6\n#EXT-X-TARGETDURATION:1\n"
            "#EXTINF:1.0,\nseg_test_00000.ts\n"
        )
        (self._tmp / "index.m3u8").write_text(playlist, encoding="utf-8")
        (self._tmp / "index_low.m3u8").write_text(playlist, encoding="utf-8")
        (self._tmp / "seg_test_00000.ts").write_bytes(b"\x47" * 1880)
        self._patch = patch.object(lcs, "HLS_STREAM_DIR", self._tmp)
        self._patch.start()
        await super().asyncSetUp()

    async def asyncTearDown(self):
        await super().asyncTearDown()
        self._patch.stop()

    async def test_master_is_synthesized_when_encoder_has_not_written_it(self):
        """Sin master (reinicio del centinela) el cliente debe seguir viendo HLS, no caer a JPEG."""
        ct = sign_call_token(ARCHITECT_ID, "Arquitecto")
        self.assertFalse((self._tmp / "master.m3u8").exists())
        resp = await self.client.get(f"/tg-call/hls/master.m3u8?ct={ct}")
        self.assertEqual(resp.status, 200)
        body = await resp.text()
        self.assertIn("#EXT-X-STREAM-INF", body)
        self.assertIn("index.m3u8?ct=", body)
        self.assertIn("index_low.m3u8?ct=", body)

    async def test_missing_variant_returns_parseable_retry_playlist(self):
        """Mientras ffmpeg publica el primer segmento se sirve una playlist válida reintentable.

        Diseño vigente (sin pausas): HTTP 200 con playlist EVENT de espera
        vacía; hls.js la acepta y sigue sondeando sin error fatal, en lugar
        de un 503 que agota reintentos y fuerza el respaldo JPEG.
        """
        ct = sign_call_token(ARCHITECT_ID, "Arquitecto")
        resp = await self.client.get(f"/tg-call/hls/index_slow.m3u8?ct={ct}")
        self.assertEqual(resp.status, 200)
        body = await resp.text()
        self.assertIn("#EXT-X-TARGETDURATION:", body)
        self.assertIn("#EXT-X-MEDIA-SEQUENCE:0", body)
        self.assertIn("#EXT-X-PLAYLIST-TYPE:EVENT", body)

    async def test_segment_kept_in_memory_after_encoder_rotation(self):
        """Un segmento borrado por la rotación de ffmpeg se sirve desde caché, no 404."""
        ct = sign_call_token(ARCHITECT_ID, "Arquitecto")
        first = await self.client.get(f"/tg-call/hls/seg_test_00000.ts?ct={ct}")
        self.assertEqual(first.status, 200)
        self.assertEqual(first.headers.get("X-TARDIS-Segment"), "origin")

        # ffmpeg rota la ventana y elimina el fichero del disco.
        (self._tmp / "seg_test_00000.ts").unlink()

        retry = await self.client.get(f"/tg-call/hls/seg_test_00000.ts?ct={ct}")
        self.assertEqual(retry.status, 200)
        self.assertEqual(retry.headers.get("X-TARDIS-Segment"), "cache")
        self.assertEqual(len(await retry.read()), 1880)

    async def test_playlist_cached_when_file_vanishes_mid_rotation(self):
        """Si la playlist desaparece un instante, se sirve la última válida (no una vacía)."""
        ct = sign_call_token(ARCHITECT_ID, "Arquitecto")
        first = await self.client.get(f"/tg-call/hls/index.m3u8?ct={ct}")
        self.assertEqual(first.status, 200)
        self.assertEqual(first.headers.get("X-TARDIS-Playlist"), "live")

        (self._tmp / "index.m3u8").unlink()

        second = await self.client.get(f"/tg-call/hls/index.m3u8?ct={ct}")
        self.assertEqual(second.status, 200)
        self.assertEqual(second.headers.get("X-TARDIS-Playlist"), "cached")
        self.assertIn("seg_test_00000.ts", await second.text())

    async def test_media_stats_exposes_segment_cache(self):
        ct = sign_call_token(ARCHITECT_ID, "Arquitecto")
        await self.client.get(f"/tg-call/hls/seg_test_00000.ts?ct={ct}")
        resp = await self.client.get(f"/tg-call/media-stats?ct={ct}")
        data = await resp.json()
        self.assertIn("segment_cache", data)
        self.assertGreaterEqual(data["segment_cache"]["segments_cached"], 1)


class TestHlsEncoderWindow(unittest.IsolatedAsyncioTestCase):
    def test_encoder_keeps_twelve_second_window(self):
        """La ventana de segmentos debe cubrir hipos de red móvil/global (>=10 s)."""
        from core.tapo_c310_sentinel import BoundedTapoStreamer

        streamer = BoundedTapoStreamer(
            tapo=None,
            audio=[],
            quality="HD",
            mode="pipe",
            hls_output_dir="/tmp/opencode/hls_window_test",
        )
        cmd = streamer.build_ffmpeg_cmd()
        idx = cmd.index("-hls_list_size")
        self.assertGreaterEqual(int(cmd[idx + 1]), 10)
        self.assertEqual(streamer.hls_list_size, 12)

    def test_encoder_retains_segments_beyond_playlist_window(self):
        """Los segmentos deben sobrevivir en disco tras salir del playlist."""
        from core.tapo_c310_sentinel import BoundedTapoStreamer

        streamer = BoundedTapoStreamer(
            tapo=None,
            audio=[],
            quality="HD",
            mode="pipe",
            hls_output_dir="/tmp/opencode/hls_delete_threshold_test",
        )
        cmd = streamer.build_ffmpeg_cmd()
        self.assertIn("-hls_delete_threshold", cmd)
        idx = cmd.index("-hls_delete_threshold")
        self.assertGreaterEqual(int(cmd[idx + 1]), 4)
        flags_idx = cmd.index("-hls_flags")
        self.assertIn("omit_endlist", cmd[flags_idx + 1].split("+"))

    def test_client_buffer_matches_encoder_window(self):
        """hls.js no puede amortiguar más de lo que dura la ventana del codificador."""
        from core.telegram_live_call_server import (
            AVAILABLE_VOICES,
            DEFAULT_VOICE,
            render_camera_webapp_html,
        )
        from core.videocall_webapp_ui import render_live_call_and_video_html

        call_html = render_live_call_and_video_html(
            initial_ct="ct-test",
            default_voice=DEFAULT_VOICE,
            available_voices=AVAILABLE_VOICES,
            initial_mode="video",
        )
        cam_html = render_camera_webapp_html("ct-test")
        for html in (call_html, cam_html):
            self.assertIn("maxBufferLength: 12,", html)
            self.assertIn("liveSyncDurationCount: 3,", html)

    async def test_stall_watchdog_aborts_frozen_playlist(self):
        """Una cámara congelada debe reconectar en lugar de dejar el video parado."""
        from core.tapo_c310_sentinel import TapoC310Sentinel

        playlist = Path("/tmp/opencode/hls_stall_test.m3u8")
        playlist.write_text("#EXTM3U\n", encoding="utf-8")
        stub = type("_Stub", (), {"_stop_event": asyncio.Event()})()

        with self.assertRaises(TimeoutError):
            await asyncio.wait_for(
                TapoC310Sentinel._hls_stall_watchdog(
                    stub, playlist, stall_sec=0.3, poll_sec=0.1, grace_sec=0.2
                ),
                timeout=3.0,
            )

    async def test_stall_watchdog_allows_advancing_playlist(self):
        """Un playlist que avanza con normalidad nunca debe provocar reconexión."""
        from core.tapo_c310_sentinel import TapoC310Sentinel

        playlist = Path("/tmp/opencode/hls_advance_test.m3u8")
        playlist.write_text("#EXTM3U\n", encoding="utf-8")
        stub = type("_Stub", (), {"_stop_event": asyncio.Event()})()
        task = asyncio.create_task(
            TapoC310Sentinel._hls_stall_watchdog(
                stub, playlist, stall_sec=0.5, poll_sec=0.1, grace_sec=0.0
            )
        )
        for i in range(6):
            playlist.write_text(f"#EXTM3U {i}\n", encoding="utf-8")
            await asyncio.sleep(0.12)
        self.assertFalse(task.done())
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

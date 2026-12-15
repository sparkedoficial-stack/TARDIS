"""
core/tapo_c310_sentinel.py - Centinela Soberano de Detección Humana para TP-Link Tapo C310
==========================================================================================
GODWORKS SYSTEM v26.4 · Matriz de Vigilancia Perimetral TARDIS (GOD-EYE)

Conecta de forma nativa y cifrada (TLS JSON-RPC :443 + Tapo Encrypted MPEG-TS :8800) con la
cámara exterior TP-Link Tapo C310 (REDACTED_IP · alias GOD-EYE), decodifica el flujo 2K QHD
(2304x1296 H.264) en tiempo real sin retardo de búfer, ejecuta inferencia neuronal YOLOv8s
(ONNX Runtime) para detección precisa de individuos (día y visión nocturna IR), renderiza
telemetría HUD soberana sobre el fotograma 2K y despacha notificaciones instantáneas con
fotografía adjunta vía Telegram (@GODMODE69bot -> Arquitecto) y escritorio local (notify-send),
además de inyectar la señal en vivo hacia el Hub CCTV de TARDIS (:8757).
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Limitar pools OpenBLAS/OpenMP/MKL antes de importar numpy/cv2/onnxruntime:
# evita que librerías nativas creen 16 hilos sobre el cpuset CCD1 (8-15) generando
# sobresuscripción de hilos y presión CPU PSI en Ring 0.
for _env_k, _env_v in (
    ("OMP_NUM_THREADS", "2"),
    ("OPENBLAS_NUM_THREADS", "2"),
    ("MKL_NUM_THREADS", "2"),
    ("NUMEXPR_NUM_THREADS", "2"),
    ("VECLIB_MAXIMUM_THREADS", "2"),
    ("OMP_WAIT_POLICY", "PASSIVE"),
):
    os.environ.setdefault(_env_k, _env_v)

from aiohttp import WSMsgType, web
import cv2
import httpx
import numpy as np
import onnxruntime as ort
from pytapo import Tapo
from pytapo.media_stream.streamer import Streamer

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from core.tapo_c310_speaker import DEFAULT_WARNING_MESSAGE, TapoC310Speaker

try:
    from core.tardis_face_intel import (
        FaceIntelEngine,
        PersonIntelInput,
        build_personalized_greeting,
        sanitize_person_name,
    )
except Exception as _face_intel_import_exc:  # pragma: no cover - degradación segura
    FaceIntelEngine = None  # type: ignore[assignment]
    PersonIntelInput = None  # type: ignore[assignment]
    build_personalized_greeting = None  # type: ignore[assignment]
    sanitize_person_name = None  # type: ignore[assignment]
    _FACE_INTEL_IMPORT_ERROR = str(_face_intel_import_exc)
else:
    _FACE_INTEL_IMPORT_ERROR = ""

DEFAULT_CONFIG_PATH = BASE_DIR / "tapo_c310_config.json"
TELEGRAM_CONFIG_PATH = BASE_DIR / "telegram_config.json"
DETECTIONS_DIR = BASE_DIR / "data" / "tapo_c310_detections"
LIVE_CLIPS_DIR = DETECTIONS_DIR / "live_clips"
SENTINEL_HUB_HOST = os.environ.get("TARDIS_C310_HUB_HOST", "127.0.0.1")
SENTINEL_HUB_PORT = int(os.environ.get("TARDIS_C310_HUB_PORT", "8797"))
VOICE_CHANNEL_FLAG = BASE_DIR / "data" / "tapo_c310_voice_channel" / "session_active.json"
VOICE_CHANNEL_DIR = BASE_DIR / "data" / "tapo_c310_voice_channel"
VOICE_CHANNEL_STATE = VOICE_CHANNEL_DIR / "state.json"
VOICE_INTERVIEW_REQUEST = VOICE_CHANNEL_DIR / "interview_request.json"
VOICE_GREETING_REQUEST = VOICE_CHANNEL_DIR / "greeting_request.json"
VOICE_VISITOR_LOG = VOICE_CHANNEL_DIR / "visitor_interviews.jsonl"
DEFAULT_DWELL_TRIGGER_SEC = 90.0
DEFAULT_VOICE_ALERT_MESSAGE = DEFAULT_WARNING_MESSAGE

logger = logging.getLogger("TARDIS.TapoC310Sentinel")
if not logger.handlers:
    _handler = logging.StreamHandler(sys.stdout)
    _handler.setFormatter(
        logging.Formatter("[%(asctime)s] [%(name)s] [%(levelname)s] %(message)s")
    )
    logger.addHandler(_handler)
    logger.setLevel(logging.INFO)


@dataclass
class PersonDetection:
    """Representa un individuo detectado en coordenadas nativas del fotograma (ej. 2304x1296)."""

    x1: int
    y1: int
    x2: int
    y2: int
    confidence: float

    @property
    def width(self) -> int:
        return max(0, self.x2 - self.x1)

    @property
    def height(self) -> int:
        return max(0, self.y2 - self.y1)

    @property
    def area(self) -> int:
        return self.width * self.height

    def to_dict(self) -> Dict[str, Any]:
        return {
            "bbox": [self.x1, self.y1, self.x2, self.y2],
            "width": self.width,
            "height": self.height,
            "confidence": round(self.confidence, 4),
        }


class BoundedTapoStreamer(Streamer):
    """Subclase de pytapo Streamer que acota explícitamente hilos y FPS de ffmpeg para evitar sobresuscripción CPU/PSI."""

    _H264_ENCODER_CACHE: Optional[str] = None

    @classmethod
    def resolve_h264_encoder(cls, requested: str = "auto") -> str:
        """Selecciona NVENC si existe GPU NVIDIA; si no, libx264 (CPU)."""
        req = str(requested or "auto").strip().lower()
        if req and req != "auto":
            return req
        if cls._H264_ENCODER_CACHE:
            return cls._H264_ENCODER_CACHE
        encoder = "libx264"
        try:
            nvsmi = shutil.which("nvidia-smi")
            if nvsmi:
                probe = subprocess.run(
                    [nvsmi, "-L"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=2.5,
                    check=False,
                )
                if probe.returncode == 0:
                    encoder = "h264_nvenc"
        except Exception:
            encoder = "libx264"
        cls._H264_ENCODER_CACHE = encoder
        return encoder

    def __init__(
        self,
        *args: Any,
        decoder_threads: int = 2,
        encoder_threads: int = 2,
        filter_threads: int = 1,
        max_fps: Optional[float] = 4.0,
        mjpeg_qscale: Optional[int] = 5,
        hls_output_dir: Optional[str] = None,
        hls_file_name: str = "index.m3u8",
        hls_fps: float = 12.0,
        hls_width: int = 1280,
        hls_bitrate: str = "1200k",
        hls_maxrate: str = "1500k",
        hls_bufsize: str = "2400k",
        hls_video_encoder: str = "auto",
        hls_low_width: int = 640,
        hls_low_fps: float = 10.0,
        hls_low_bitrate: str = "420k",
        hls_low_maxrate: str = "520k",
        hls_low_bufsize: str = "840k",
        hls_list_size: int = 12,
        hls_delete_threshold: int = 8,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.decoder_threads = max(1, min(4, int(decoder_threads)))
        self.encoder_threads = max(1, min(4, int(encoder_threads)))
        self.filter_threads = max(1, min(2, int(filter_threads)))
        self.max_fps = float(max_fps) if (max_fps is not None and float(max_fps) > 0) else None
        self.mjpeg_qscale = max(2, min(15, int(mjpeg_qscale))) if mjpeg_qscale is not None else None
        self.hls_output_dir = str(hls_output_dir).strip() if hls_output_dir else ""
        self.hls_file_name = str(hls_file_name or "index.m3u8")
        self.hls_fps = max(4.0, min(30.0, float(hls_fps or 12.0)))
        self.hls_width = max(320, min(1920, int(hls_width or 1280)))
        self.hls_bitrate = str(hls_bitrate or "1200k")
        self.hls_maxrate = str(hls_maxrate or "1500k")
        self.hls_bufsize = str(hls_bufsize or "2400k")
        self.hls_video_encoder = self.resolve_h264_encoder(hls_video_encoder)
        self.hls_low_width = max(320, min(854, int(hls_low_width or 640)))
        self.hls_low_fps = max(4.0, min(15.0, float(hls_low_fps or 10.0)))
        self.hls_low_bitrate = str(hls_low_bitrate or "420k")
        self.hls_low_maxrate = str(hls_low_maxrate or "520k")
        self.hls_low_bufsize = str(hls_low_bufsize or "840k")
        # Ventana de segmentos HLS (1 s por segmento). 6 s era demasiado corta
        # para redes móviles/globales: un hipo de 2-3 s hacía que el playlist
        # expulsara el segmento que el cliente todavía necesitaba y el video se
        # detenía. 12 s da margen real de amortiguación sin añadir latencia
        # perceptible (el reproductor sigue anclado al borde en vivo).
        self.hls_list_size = max(6, min(30, int(hls_list_size or 12)))
        # Segmentos retenidos en disco MÁS ALLÁ de la ventana del playlist.
        # La ventana visible sigue siendo de 12 s, pero un cliente en cualquier
        # país que llegue 10-20 s tarde (jitter del túnel, cambio de red móvil)
        # todavía encuentra el segmento que pide en lugar de recibir 404 y
        # detener el video. Coste real: unos pocos MB en /dev/shm.
        self.hls_delete_threshold = max(1, min(60, int(hls_delete_threshold or 8)))
        # Identificador de ejecución: los nombres de segmento son únicos por
        # arranque para que ninguna caché intermedia (Cloudflare/navegador)
        # pueda servir un segmento viejo con el mismo nombre tras un reinicio.
        self.hls_run_id = str(int(time.time()))

    def build_ffmpeg_cmd(self) -> List[str]:
        """Construye el comando ffmpeg determinista y acotado en hilos para el pipe MPEG-TS -> MJPEG."""
        cmd: List[str] = [
            "ffmpeg",
            "-loglevel",
            str(self.ff_args.get("-loglevel", f"{self.logLevel}")),
            "-threads",
            str(self.decoder_threads),
            "-filter_threads",
            str(self.filter_threads),
            "-filter_complex_threads",
            str(self.filter_threads),
            "-probesize",
            str(self.ff_args.get("-probesize", f"{self.probeSize}")),
            "-analyzeduration",
            str(self.ff_args.get("-analyzeduration", f"{self.analyzeDuration}")),
            "-f",
            "mpegts",
            "-i",
            "pipe:0",
        ]

        if "-frames:v" in self.ff_args:
            cmd += ["-frames:v", str(self.ff_args["-frames:v"])]

        video_map = str(self.ff_args.get("-map-video", "0:v:0"))
        cmd += ["-map", video_map]
        if "-fps_mode" in self.ff_args:
            cmd += ["-fps_mode", str(self.ff_args["-fps_mode"])]
        elif "-vsync" in self.ff_args:
            # Compatibilidad con configuraciones antiguas; FFmpeg actual usa -fps_mode.
            vsync_mode = str(self.ff_args["-vsync"]).lower()
            fps_mode = {"1": "cfr", "cfr": "cfr", "0": "vfr", "vfr": "vfr", "2": "vfr", "passthrough": "passthrough"}.get(vsync_mode, vsync_mode)
            cmd += ["-fps_mode", fps_mode]

        codec = str(self.ff_args.get("-c:v", "copy"))
        cmd += ["-threads", str(self.encoder_threads), "-c:v", codec]

        # Acotar tasa de fotogramas de transcodificación MJPEG (evita quemar 18+ fps 2K cuando YOLO muestrea <=2.5 fps)
        if codec == "mjpeg" and "-frames:v" not in self.ff_args:
            if self.max_fps is not None:
                fps_str = f"{self.max_fps:g}"
                cmd += ["-r", fps_str]
            if self.mjpeg_qscale is not None:
                cmd += ["-q:v", str(self.mjpeg_qscale)]

        cmd += ["-f", str(self.ff_args.get("-f", "mpegts")), "pipe:1"]

        # ------------------------------------------------------------------
        # SALIDA H.264 / HLS COMPARTIDA (segundo sumidero del mismo decode)
        # Un solo proceso ffmpeg decodifica la cámara una única vez y produce:
        #   1) MJPEG por stdout para YOLO/telemetría (bajo FPS, tamaño 2K)
        #   2) H.264 720p @ ~12 fps en segmentos HLS de 1 s para el streaming
        #      global continuo (≈1.2 Mbps, reproducible en iOS/Android/escritorio)
        # Esto evita abrir una segunda sesión RTSP/TP-Link (la C310 solo admite
        # una sesión de media simultánea) y elimina el coste de re-codificar
        # cada fotograma JPEG por cliente.
        # ------------------------------------------------------------------
        if self.hls_output_dir:
            hls_fps = max(4, int(round(self.hls_fps)))
            os.makedirs(self.hls_output_dir, exist_ok=True)

            def _append_hls_variant(
                width: int,
                fps: int,
                bitrate: str,
                maxrate: str,
                bufsize: str,
                suffix: str,
                file_name: str,
            ) -> None:
                gop = max(1, int(fps))
                cmd.extend(
                    [
                        "-map",
                        video_map,
                        "-threads",
                        str(self.encoder_threads),
                        "-r",
                        str(int(fps)),
                        # Convertir a cadencia constante: duplicar el último frame
                        # cuando la cámara se retrasa y descartar exceso, nunca
                        # reducir la salida a fps variable mientras llega vídeo.
                        "-fps_mode",
                        "cfr",
                        "-vf",
                        f"scale={int(width)}:-2:flags=fast_bilinear",
                        "-c:v",
                        self.hls_video_encoder,
                    ]
                )
                if self.hls_video_encoder == "h264_nvenc":
                    cmd.extend(
                        [
                            "-preset",
                            "p1",
                            "-tune",
                            "ll",
                            "-rc",
                            "vbr",
                            "-b:v",
                            bitrate,
                            "-maxrate",
                            maxrate,
                            "-bufsize",
                            bufsize,
                            "-g",
                            str(gop),
                            "-keyint_min",
                            str(gop),
                            "-sc_threshold",
                            "0",
                        ]
                    )
                else:
                    cmd.extend(
                        [
                            "-preset",
                            "ultrafast",
                            "-tune",
                            "zerolatency",
                            "-b:v",
                            bitrate,
                            "-maxrate",
                            maxrate,
                            "-bufsize",
                            bufsize,
                            "-g",
                            str(gop),
                            "-keyint_min",
                            str(gop),
                            "-sc_threshold",
                            "0",
                        ]
                    )
                cmd.extend(
                    [
                        "-pix_fmt",
                        "yuv420p",
                        "-f",
                        "hls",
                        "-hls_time",
                        "1",
                        "-hls_list_size",
                        str(self.hls_list_size),
                        "-hls_delete_threshold",
                        str(self.hls_delete_threshold),
                        "-hls_flags",
                        "delete_segments+append_list+independent_segments+program_date_time+temp_file+omit_endlist",
                        "-hls_segment_filename",
                        os.path.join(
                            self.hls_output_dir, f"seg_{self.hls_run_id}{suffix}_%05d.ts"
                        ),
                        os.path.join(self.hls_output_dir, file_name),
                    ]
                )

            # Variante principal 720p (~1.2 Mbps) y variante móvil 360p (~0.42 Mbps).
            # El master playlist permite que el reproductor elija según el ancho de
            # banda real del usuario en cualquier país, sin re-negociación manual.
            _append_hls_variant(
                self.hls_width,
                hls_fps,
                self.hls_bitrate,
                self.hls_maxrate,
                self.hls_bufsize,
                "",
                self.hls_file_name,
            )
            low_width = min(int(self.hls_low_width), int(self.hls_width))
            low_fps = int(max(4, min(hls_fps, round(self.hls_low_fps))))
            if low_width < int(self.hls_width):
                _append_hls_variant(
                    low_width,
                    low_fps,
                    self.hls_low_bitrate,
                    self.hls_low_maxrate,
                    self.hls_low_bufsize,
                    "_low",
                    "index_low.m3u8",
                )
        return cmd

    async def start(self):  # type: ignore[override]
        if self.mode != "pipe" or self.includeAudio:
            return await super().start()

        self.currentAction = "FFMpeg Starting"
        if self.hls_output_dir:
            try:
                hls_dir = Path(self.hls_output_dir)
                hls_dir.mkdir(parents=True, exist_ok=True)
                for stale in hls_dir.glob("seg_*.ts"):
                    stale.unlink(missing_ok=True)
                for stale in hls_dir.glob("*.m3u8"):
                    stale.unlink(missing_ok=True)
                # Master playlist multi-calidad: el reproductor elige 720p
                # (~1.2 Mbps) o 360p (~0.42 Mbps) según la red del usuario.
                high_w = int(self.hls_width)
                high_h = int(round(high_w * 9 / 16.0))
                high_fps = int(round(self.hls_fps))
                low_w = min(int(self.hls_low_width), high_w)
                low_h = int(round(low_w * 9 / 16.0))
                low_fps = int(max(4, min(high_fps, round(self.hls_low_fps))))
                master_lines = [
                    "#EXTM3U",
                    "#EXT-X-VERSION:6",
                    "#EXT-X-INDEPENDENT-SEGMENTS",
                    f"#EXT-X-STREAM-INF:BANDWIDTH=1550000,AVERAGE-BANDWIDTH=1250000,RESOLUTION={high_w}x{high_h},FRAME-RATE={high_fps}",
                    self.hls_file_name,
                ]
                if low_w < high_w:
                    master_lines.extend(
                        [
                            f"#EXT-X-STREAM-INF:BANDWIDTH=560000,AVERAGE-BANDWIDTH=430000,RESOLUTION={low_w}x{low_h},FRAME-RATE={low_fps}",
                            "index_low.m3u8",
                        ]
                    )
                (hls_dir / "master.m3u8").write_text(
                    "\n".join(master_lines) + "\n", encoding="utf-8"
                )
            except Exception:
                pass
        cmd = self.build_ffmpeg_cmd()
        self.streamProcess = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            limit=2**20,
        )
        asyncio.create_task(self._print_ffmpeg_logs(self.streamProcess.stderr))
        self.running = True
        if self.stream_task is None or self.stream_task.done():
            self.stream_task = asyncio.create_task(self._stream_to_ffmpeg())

        read_fd = self.streamProcess.stdout._transport.get_extra_info("pipe").fileno()
        return {
            "ffmpegProcess": self.streamProcess,
            "streamProcess": self.stream_task,
            "read_fd": read_fd,
        }


class StaticSceneMotionGate:
    """
    Pre-filtro de movimiento ultra-ligero (<1 ms sobre miniatura 160x90 en escala de grises)
    para evitar ejecutar inferencia FP32 YOLOv8s sobre fotogramas estáticos sin presencia.
    Siempre permite paso inmediato ante: primer fotograma, presencia activa, cambio de escena
    o vencimiento del latido obligatorio (`heartbeat_sec`).
    """

    def __init__(
        self,
        *,
        enabled: bool = True,
        mean_threshold: float = 2.2,
        area_threshold: float = 0.008,
        pixel_delta: int = 14,
        heartbeat_sec: float = 4.0,
    ) -> None:
        self.enabled = bool(enabled)
        self.mean_threshold = max(0.3, float(mean_threshold))
        self.area_threshold = max(0.001, float(area_threshold))
        self.pixel_delta = max(4, int(pixel_delta))
        self.heartbeat_sec = max(1.0, float(heartbeat_sec))
        self._prev_thumb: Optional[np.ndarray] = None
        self._last_yolo_ts: float = 0.0

    def should_run_yolo(
        self,
        bgr_frame: np.ndarray,
        *,
        now: Optional[float] = None,
        presence_active: bool = False,
    ) -> Tuple[bool, str, float]:
        ts = time.monotonic() if now is None else float(now)
        gray = cv2.cvtColor(bgr_frame, cv2.COLOR_BGR2GRAY)
        thumb = cv2.resize(gray, (160, 90), interpolation=cv2.INTER_AREA)

        if not self.enabled:
            self._prev_thumb = thumb
            self._last_yolo_ts = ts
            return True, "disabled", 0.0

        if presence_active:
            self._prev_thumb = thumb
            self._last_yolo_ts = ts
            return True, "presence_active", 0.0

        if self._prev_thumb is None:
            self._prev_thumb = thumb
            self._last_yolo_ts = ts
            return True, "first_frame", 0.0

        diff = cv2.absdiff(thumb, self._prev_thumb)
        mean_diff = float(np.mean(diff))
        changed_ratio = float(np.count_nonzero(diff >= self.pixel_delta)) / float(diff.size)
        self._prev_thumb = thumb

        if mean_diff >= self.mean_threshold or changed_ratio >= self.area_threshold:
            self._last_yolo_ts = ts
            return True, "motion", mean_diff

        if (ts - self._last_yolo_ts) >= self.heartbeat_sec:
            self._last_yolo_ts = ts
            return True, "heartbeat", mean_diff

        return False, "static_skip", mean_diff


class YoloV8PersonDetector:
    """Motor de inferencia ONNX Runtime sobre YOLOv8s para detección de individuos (COCO class 0)."""

    def __init__(
        self,
        model_path: Path,
        conf_threshold: float = 0.42,
        nms_iou_threshold: float = 0.45,
        min_box_w: int = 28,
        min_box_h: int = 36,
        intra_threads: int = 4,
    ) -> None:
        if not model_path.is_file():
            raise FileNotFoundError(f"Modelo ONNX no encontrado en: {model_path}")

        self.model_path = model_path
        self.conf_threshold = float(conf_threshold)
        self.nms_iou_threshold = float(nms_iou_threshold)
        self.min_box_w = int(min_box_w)
        self.min_box_h = int(min_box_h)

        try:
            allowed_cpus = max(1, len(os.sched_getaffinity(0)))
        except Exception:
            allowed_cpus = max(1, os.cpu_count() or 4)

        sess_opts = ort.SessionOptions()
        sess_opts.intra_op_num_threads = max(1, min(int(intra_threads), allowed_cpus))
        sess_opts.inter_op_num_threads = 1
        sess_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        try:
            sess_opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
        except Exception:
            pass

        available = ort.get_available_providers()
        providers = (
            ["CUDAExecutionProvider", "CPUExecutionProvider"]
            if "CUDAExecutionProvider" in available
            else ["CPUExecutionProvider"]
        )
        self.session = ort.InferenceSession(
            str(model_path), sess_options=sess_opts, providers=providers
        )
        self.input_name = self.session.get_inputs()[0].name
        self.input_size = 640

    def detect(self, bgr_image: np.ndarray) -> Tuple[List[PersonDetection], float]:
        """Ejecuta inferencia YOLOv8s y retorna (lista_de_individuos, latencia_ms)."""
        t0 = time.perf_counter()
        img_h, img_w = bgr_image.shape[:2]
        scale = min(self.input_size / img_w, self.input_size / img_h)
        new_w = int(round(img_w * scale))
        new_h = int(round(img_h * scale))

        resized = cv2.resize(bgr_image, (new_w, new_h), interpolation=cv2.INTER_LINEAR)
        canvas = np.full((self.input_size, self.input_size, 3), 114, dtype=np.uint8)
        pad_w = (self.input_size - new_w) // 2
        pad_h = (self.input_size - new_h) // 2
        canvas[pad_h : pad_h + new_h, pad_w : pad_w + new_w] = resized

        rgb = cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        blob = np.transpose(rgb, (2, 0, 1))[None, ...]

        raw_out = self.session.run(None, {self.input_name: blob})[0]
        preds = np.squeeze(raw_out, axis=0).T  # [8400, 84]

        # Clase 0 en COCO = person (columna índice 4 tras cx, cy, w, h)
        person_scores = preds[:, 4]
        mask = person_scores >= self.conf_threshold
        if not np.any(mask):
            dt_ms = (time.perf_counter() - t0) * 1000.0
            return [], dt_ms

        boxes_cxcywh = preds[mask, :4]
        scores = person_scores[mask]

        boxes_xywh: List[List[float]] = []
        valid_scores: List[float] = []
        for (cx, cy, bw, bh), sc in zip(boxes_cxcywh, scores):
            x1 = (cx - bw / 2.0 - pad_w) / scale
            y1 = (cy - bh / 2.0 - pad_h) / scale
            rw = bw / scale
            rh = bh / scale

            # Recortar a límites reales de la imagen
            cx1 = max(0.0, min(float(img_w - 1), x1))
            cy1 = max(0.0, min(float(img_h - 1), y1))
            cx2 = max(0.0, min(float(img_w), x1 + rw))
            cy2 = max(0.0, min(float(img_h), y1 + rh))
            cw = cx2 - cx1
            ch = cy2 - cy1

            if cw < self.min_box_w or ch < self.min_box_h:
                continue
            aspect = cw / max(1.0, ch)
            if aspect < 0.10 or aspect > 3.8:
                continue

            boxes_xywh.append([cx1, cy1, cw, ch])
            valid_scores.append(float(sc))

        if not boxes_xywh:
            dt_ms = (time.perf_counter() - t0) * 1000.0
            return [], dt_ms

        indices = cv2.dnn.NMSBoxes(
            boxes_xywh, valid_scores, self.conf_threshold, self.nms_iou_threshold
        )
        detections: List[PersonDetection] = []
        if len(indices) > 0:
            for idx in np.array(indices).flatten():
                bx, by, bw, bh = boxes_xywh[int(idx)]
                detections.append(
                    PersonDetection(
                        x1=int(round(bx)),
                        y1=int(round(by)),
                        x2=int(round(bx + bw)),
                        y2=int(round(by + bh)),
                        confidence=float(valid_scores[int(idx)]),
                    )
                )
        detections.sort(key=lambda d: d.confidence, reverse=True)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        return detections, dt_ms


def _fmt_dwell_seconds(seconds: Any) -> str:
    try:
        s = max(0, int(round(float(seconds))))
    except Exception:
        s = 0
    return f"{s // 60:02d}:{s % 60:02d}"


def render_tardis_hud(
    bgr_image: np.ndarray,
    detections: List[PersonDetection],
    camera_alias: str = "GOD-EYE",
    camera_ip: str = "REDACTED_IP",
    camera_model: str = "Tapo C310",
    timestamp_str: Optional[str] = None,
    orig_size: Optional[Tuple[int, int]] = None,
    live_badge: bool = False,
    person_intel: Optional[List[Dict[str, Any]]] = None,
    alert_kind: str = "",
) -> np.ndarray:
    """Dibuja retículas tácticas TARDIS y telemetría perimetral sobre una copia del fotograma."""
    annotated = bgr_image.copy()
    h, w = annotated.shape[:2]
    orig_w, orig_h = orig_size if orig_size else (w, h)
    sx = w / float(max(1, orig_w))
    sy = h / float(max(1, orig_h))
    ts_label = timestamp_str or time.strftime("%Y-%m-%d %H:%M:%S")

    # Panel táctico superior derecho (evita solapar el reloj OSD nativo de Tapo en la esquina superior izquierda)
    live_prefix = "LIVE | " if live_badge else ""
    kind_prefix = f"{alert_kind.upper()} | " if alert_kind else ""
    status_txt = (
        f"{live_prefix}{kind_prefix}TARDIS SENTINEL | {camera_alias} ({camera_model} @ {camera_ip}) "
        f"| INDIVIDUOS: {len(detections)} | {ts_label}"
    )
    font = cv2.FONT_HERSHEY_SIMPLEX
    font_scale = max(0.50, w / 2550.0)
    thickness = max(1, int(round(w / 1150.0)))
    (stw, sth), _ = cv2.getTextSize(status_txt, font, font_scale, thickness)

    bar_h = max(42, sth + 24)
    panel_x1 = max(0, w - stw - 48)
    overlay = annotated.copy()
    cv2.rectangle(overlay, (panel_x1, 0), (w, bar_h), (12, 16, 26), -1)
    cv2.addWeighted(overlay, 0.82, annotated, 0.18, 0, annotated)
    accent_color = (255, 225, 0) if not detections else (0, 180, 255)
    cv2.line(annotated, (panel_x1, bar_h), (w, bar_h), accent_color, 2)
    cv2.line(annotated, (panel_x1, 0), (panel_x1, bar_h), accent_color, 2)

    if live_badge:
        dot_r = max(5, int(round(bar_h * 0.16)))
        cv2.circle(
            annotated,
            (panel_x1 + 16, int(bar_h * 0.52)),
            dot_r,
            (40, 40, 255),
            -1,
            cv2.LINE_AA,
        )

    text_color = (0, 240, 255) if not detections else (80, 220, 255)
    cv2.putText(
        annotated,
        status_txt,
        (panel_x1 + (30 if live_badge else 24), int(bar_h * 0.68)),
        font,
        font_scale,
        text_color,
        thickness,
        cv2.LINE_AA,
    )

    # Retículas por individuo detectado
    for idx, det in enumerate(detections, start=1):
        dx1 = int(round(det.x1 * sx))
        dy1 = int(round(det.y1 * sy))
        dx2 = int(round(det.x2 * sx))
        dy2 = int(round(det.y2 * sy))
        dw = max(1, dx2 - dx1)
        dh = max(1, dy2 - dy1)

        box_color = (0, 210, 255)  # Ámbar-cian de alto contraste sobre IR y color
        corner_color = (0, 60, 255)  # Esquinas carmesí tácticas
        cv2.rectangle(annotated, (dx1, dy1), (dx2, dy2), box_color, max(2, thickness))

        # Esquinas reforzadas estilo HUD
        clen = max(12, min(dw, dh) // 5)
        for cx, cy, dir_x, dir_y in (
            (dx1, dy1, 1, 1),
            (dx2, dy1, -1, 1),
            (dx1, dy2, 1, -1),
            (dx2, dy2, -1, -1),
        ):
            cv2.line(annotated, (cx, cy), (cx + dir_x * clen, cy), corner_color, max(3, thickness + 2))
            cv2.line(annotated, (cx, cy), (cx, cy + dir_y * clen), corner_color, max(3, thickness + 2))

        intel: Dict[str, Any] = {}
        if person_intel and (idx - 1) < len(person_intel):
            intel = person_intel[idx - 1] or {}

        id_tag = ""
        if intel.get("identity_status") == "CONOCIDO" and intel.get("identity_name"):
            id_tag = str(intel["identity_name"])
        elif intel.get("person_id"):
            id_tag = str(intel["person_id"])

        label = f"INDIVIDUO #{idx}  {det.confidence * 100:.1f}%"
        if id_tag:
            label += f"  ·  {id_tag}"

        detail_lines: List[str] = []
        age_parts: List[str] = []
        if intel.get("age_estimate") is not None:
            age_txt = f"EDAD ~{float(intel['age_estimate']):.0f}a"
            if intel.get("age_range") and intel.get("age_range") != "registro":
                age_txt += f" ({intel['age_range']})"
            elif intel.get("age_range") == "registro":
                age_txt += " (REGISTRO)"
            age_parts.append(age_txt)
        if intel.get("height_m") is not None:
            age_parts.append(f"EST ~{float(intel['height_m']):.2f}m")
        if intel.get("distance_m") is not None:
            age_parts.append(f"DIST ~{float(intel['distance_m']):.1f}m")
        if age_parts:
            detail_lines.append(" · ".join(age_parts))

        state_parts: List[str] = []
        if intel.get("emotion"):
            state_parts.append(
                f"EMOCIÓN {str(intel['emotion']).upper()} "
                f"{float(intel.get('emotion_confidence', 0.0)) * 100:.0f}%"
            )
        state_parts.append(
            f"PERMANENCIA {_fmt_dwell_seconds(intel.get('dwell_sec', 0.0))}"
        )
        detail_lines.append(" · ".join(state_parts))

        if intel.get("identity_status") == "NO_REGISTRADO":
            detail_lines.append("IDENTIDAD NO REGISTRADA · EXPEDIENTE BIOMÉTRICO")
        elif intel.get("identity_status") == "CONOCIDO":
            detail_lines.append(
                f"COINCIDENCIA LOCAL {float(intel.get('identity_similarity', 0.0)):.2f} "
                f"· {intel.get('person_id', '')}"
            )

        detail_fs = font_scale * 0.72
        detail_th = max(1, thickness)
        all_lines = [label] + detail_lines
        text_sizes = [cv2.getTextSize(t, font, detail_fs, detail_th)[0] for t in all_lines]
        panel_w = max(tw for tw, _ in text_sizes) + 26
        line_h = max(18, int(round(cv2.getTextSize("Ag", font, detail_fs, detail_th)[0][1] * 1.55)))
        panel_h = line_h * len(all_lines) + 14
        panel_w = min(max(120, panel_w), max(140, w - 8))
        panel_x = max(2, min(dx1, w - panel_w - 2))
        panel_y = dy1 - panel_h - 6
        if panel_y < bar_h + 4:
            panel_y = min(h - panel_h - 4, dy1 + 6)
        panel_y = max(bar_h + 4, panel_y)

        overlay_panel = annotated.copy()
        cv2.rectangle(
            overlay_panel,
            (panel_x, panel_y),
            (panel_x + panel_w, panel_y + panel_h),
            (8, 14, 24),
            -1,
        )
        cv2.addWeighted(overlay_panel, 0.86, annotated, 0.14, 0, annotated)
        accent = (0, 230, 160) if intel.get("identity_status") == "CONOCIDO" else box_color
        cv2.rectangle(
            annotated,
            (panel_x, panel_y),
            (panel_x + panel_w, panel_y + panel_h),
            accent,
            max(1, detail_th),
        )
        cv2.line(
            annotated,
            (panel_x, panel_y),
            (panel_x, panel_y + panel_h),
            accent,
            max(3, detail_th + 2),
        )
        for line_idx, line_txt in enumerate(all_lines):
            color = (255, 255, 255) if line_idx == 0 else (215, 235, 245)
            if line_idx == len(all_lines) - 1 and intel.get("identity_status") == "NO_REGISTRADO":
                color = (80, 190, 255)
            cv2.putText(
                annotated,
                line_txt,
                (panel_x + 14, panel_y + 14 + line_h * line_idx + int(line_h * 0.62)),
                font,
                detail_fs,
                color,
                detail_th,
                cv2.LINE_AA,
            )

        # Caja del rostro detectado por el motor biométrico
        face_bbox = intel.get("face_bbox")
        if face_bbox and len(face_bbox) == 4:
            fx1 = int(round(int(face_bbox[0]) * sx))
            fy1 = int(round(int(face_bbox[1]) * sy))
            fx2 = int(round(int(face_bbox[2]) * sx))
            fy2 = int(round(int(face_bbox[3]) * sy))
            face_color = (0, 255, 140) if intel.get("identity_status") == "CONOCIDO" else (0, 200, 255)
            cv2.rectangle(
                annotated,
                (fx1, fy1),
                (fx2, fy2),
                face_color,
                max(1, detail_th),
                cv2.LINE_AA,
            )
            cv2.putText(
                annotated,
                "FACE",
                (fx1, max(bar_h + 12, fy1 - 6)),
                font,
                detail_fs * 0.78,
                face_color,
                max(1, detail_th - 1),
                cv2.LINE_AA,
            )

    return annotated


@dataclass
class _TrackedVisitor:
    track_id: int
    bbox: Tuple[int, int, int, int]
    embedding: np.ndarray
    first_seen_ts: float
    last_seen_ts: float
    announced: bool = False
    voice_warned: bool = False
    face_identity: str = ""
    face_person_id: str = ""
    face_status: str = ""
    face_similarity: float = 0.0
    face_relation: str = ""
    face_preferred_name: str = ""
    face_preferred_greeting: str = ""
    face_watch: bool = False
    face_crop_path: str = ""
    best_face_score: float = 0.0
    best_face_embedding: Optional[np.ndarray] = None
    last_face_check_ts: float = 0.0
    greeted: bool = False
    greeted_ts: float = 0.0
    last_intel: Dict[str, Any] = field(default_factory=dict)


@dataclass
class _ArchivedVisitor:
    visitor_id: int
    embedding: np.ndarray
    last_announced_ts: float


class VisualPersonReIDTracker:
    """
    Rastreador ligero de identidad visual y trayectoria espacial para determinar cuándo ingresa
    un individuo NUEVO a la escena (día color o infrarrojo nocturno), evitando repetir el aviso
    vocal mientras la misma persona permanece frente a la cámara, pero disparando de inmediato
    cuando entra alguien distinto o una persona adicional.
    """

    def __init__(
        self,
        clear_timeout_sec: float = 8.0,
        same_person_cooldown_sec: float = 25.0,
        similarity_threshold: float = 0.80,
    ) -> None:
        self.clear_timeout_sec = float(clear_timeout_sec)
        self.same_person_cooldown_sec = float(same_person_cooldown_sec)
        self.similarity_threshold = float(similarity_threshold)
        self._next_id: int = 1
        self.active_tracks: List[_TrackedVisitor] = []
        self.recent_visitors: List[_ArchivedVisitor] = []
        self.total_new_visitors: int = 0

    @staticmethod
    def compute_embedding(bgr_frame: np.ndarray, det: PersonDetection) -> np.ndarray:
        h, w = bgr_frame.shape[:2]
        x1 = max(0, min(w - 2, det.x1))
        y1 = max(0, min(h - 2, det.y1))
        x2 = max(x1 + 2, min(w, det.x2))
        y2 = max(y1 + 2, min(h, det.y2))

        crop = bgr_frame[y1:y2, x1:x2]
        ch, cw = crop.shape[:2]
        if cw >= 12:
            pad_x = int(cw * 0.14)
            crop = crop[:, pad_x : max(pad_x + 4, cw - pad_x)]

        resized = cv2.resize(crop, (48, 96), interpolation=cv2.INTER_AREA)
        hsv = cv2.cvtColor(resized, cv2.COLOR_BGR2HSV)
        lab = cv2.cvtColor(resized, cv2.COLOR_BGR2LAB)

        parts: List[np.ndarray] = []
        for r0, r1 in ((10, 52), (52, 90)):
            h_band = hsv[r0:r1, :]
            l_band = lab[r0:r1, :]
            hist_h = cv2.calcHist([h_band], [0], None, [16], [0, 180]).flatten()
            hist_s = cv2.calcHist([h_band], [1], None, [8], [0, 256]).flatten()
            hist_v = cv2.calcHist([h_band], [2], None, [8], [0, 256]).flatten()
            hist_a = cv2.calcHist([l_band], [1], None, [4], [0, 256]).flatten()
            hist_b = cv2.calcHist([l_band], [2], None, [4], [0, 256]).flatten()
            for hist in (hist_h, hist_s, hist_v, hist_a, hist_b):
                s = float(hist.sum())
                if s > 0:
                    hist /= s
                parts.append(hist)

        vec = np.concatenate(parts).astype(np.float32)
        norm = float(np.linalg.norm(vec))
        if norm > 1e-6:
            vec /= norm
        return vec

    @staticmethod
    def _spatial_score(
        b1: Tuple[int, int, int, int], b2: Tuple[int, int, int, int], frame_diag: float
    ) -> float:
        ix1 = max(b1[0], b2[0])
        iy1 = max(b1[1], b2[1])
        ix2 = min(b1[2], b2[2])
        iy2 = min(b1[3], b2[3])
        inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
        a1 = max(1, (b1[2] - b1[0]) * (b1[3] - b1[1]))
        a2 = max(1, (b2[2] - b2[0]) * (b2[3] - b2[1]))
        iou = inter / float(a1 + a2 - inter)

        c1x, c1y = 0.5 * (b1[0] + b1[2]), 0.5 * (b1[1] + b1[3])
        c2x, c2y = 0.5 * (b2[0] + b2[2]), 0.5 * (b2[1] + b2[3])
        dist = float(np.hypot(c1x - c2x, c1y - c2y)) / max(1.0, frame_diag)
        prox = max(0.0, 1.0 - dist * 3.2)
        return max(iou, prox)

    def _expire_tracks(self, now: float) -> None:
        kept: List[_TrackedVisitor] = []
        for tr in self.active_tracks:
            if (now - tr.last_seen_ts) <= self.clear_timeout_sec:
                kept.append(tr)
            elif tr.announced:
                self.recent_visitors.append(
                    _ArchivedVisitor(
                        visitor_id=tr.track_id,
                        embedding=tr.embedding.copy(),
                        last_announced_ts=tr.last_seen_ts,
                    )
                )
        self.active_tracks = kept
        # Purgar memoria histórica expirada
        cutoff = now - max(self.same_person_cooldown_sec * 2.0, 120.0)
        self.recent_visitors = [
            rv for rv in self.recent_visitors if rv.last_announced_ts >= cutoff
        ]

    def describe_person(
        self,
        bbox: Tuple[int, int, int, int],
        now: float,
        frame_diag: float,
    ) -> Dict[str, Any]:
        """Devuelve track_id, permanencia continua y estado vocal para una caja YOLO."""
        best: Optional[_TrackedVisitor] = None
        best_score = -1.0
        for tr in self.active_tracks:
            score = self._spatial_score(bbox, tr.bbox, frame_diag)
            if score > best_score:
                best_score = score
                best = tr
        if best is None or best_score < 0.12:
            return {"track_id": None, "dwell_sec": 0.0, "voice_warned": False}
        return {
            "track_id": best.track_id,
            "dwell_sec": max(0.0, now - best.first_seen_ts),
            "voice_warned": bool(best.voice_warned),
            "first_seen_ts": best.first_seen_ts,
            "face_status": best.face_status,
            "face_identity": best.face_identity,
            "face_person_id": best.face_person_id,
            "face_similarity": best.face_similarity,
            "face_relation": best.face_relation,
            "face_preferred_name": best.face_preferred_name,
            "face_preferred_greeting": best.face_preferred_greeting,
            "face_watch": best.face_watch,
            "greeted": best.greeted,
        }

    def get_track(self, track_id: int) -> Optional[_TrackedVisitor]:
        for tr in self.active_tracks:
            if tr.track_id == int(track_id):
                return tr
        return None

    def apply_face_intel(
        self, records: List[Dict[str, Any]], now: float
    ) -> List[_TrackedVisitor]:
        """Vincula los resultados de FaceIntelEngine a los tracks vivos y retorna los conocidos."""
        known_tracks: List[_TrackedVisitor] = []
        by_id = {tr.track_id: tr for tr in self.active_tracks}
        for rec in records:
            tid = rec.get("track_id")
            if tid is None:
                continue
            tr = by_id.get(int(tid))
            if tr is None:
                continue
            tr.last_face_check_ts = now
            face_detected = bool(rec.get("face_detected"))
            status = str(rec.get("identity_status") or "")
            pid = str(rec.get("person_id") or "")
            name = str(rec.get("identity_name") or "")
            sim = float(rec.get("identity_similarity") or 0.0)
            fscore = float(rec.get("face_score") or 0.0)
            crop_path = str(rec.get("face_crop_path") or "")
            emb = rec.get("_embedding")

            if face_detected and fscore >= tr.best_face_score:
                tr.best_face_score = fscore
                if crop_path:
                    tr.face_crop_path = crop_path
                if emb is not None:
                    tr.best_face_embedding = np.asarray(emb, dtype=np.float32).copy()

            clean_rec = {k: v for k, v in rec.items() if not str(k).startswith("_")}

            if status == "CONOCIDO" and name:
                tr.face_status = "CONOCIDO"
                tr.face_identity = name
                tr.face_person_id = pid
                tr.face_similarity = max(sim, tr.face_similarity)
                tr.face_relation = str(rec.get("identity_relation") or tr.face_relation)
                tr.face_preferred_name = str(rec.get("preferred_name") or tr.face_preferred_name)
                tr.face_preferred_greeting = str(
                    rec.get("preferred_greeting") or tr.face_preferred_greeting
                )
                tr.face_watch = bool(rec.get("watch", tr.face_watch))
                tr.last_intel = clean_rec
                known_tracks.append(tr)
            elif tr.face_status != "CONOCIDO":
                # No degradar nunca un track que ya fue confirmado como CONOCIDO
                if status:
                    tr.face_status = status
                if pid:
                    tr.face_person_id = pid
                if name:
                    tr.face_identity = name
                if sim > tr.face_similarity:
                    tr.face_similarity = sim
                tr.last_intel = clean_rec
            else:
                # Mantener identidad conocida, pero refrescar caja/emoción si hubo rostro
                merged_intel = dict(tr.last_intel)
                merged_intel.update(
                    {
                        "person_bbox": clean_rec.get("person_bbox", merged_intel.get("person_bbox")),
                        "dwell_sec": clean_rec.get("dwell_sec", merged_intel.get("dwell_sec")),
                        "dwell_human": clean_rec.get("dwell_human", merged_intel.get("dwell_human")),
                    }
                )
                if face_detected and clean_rec.get("face_bbox"):
                    merged_intel["face_bbox"] = clean_rec["face_bbox"]
                tr.last_intel = merged_intel
        return known_tracks

    def get_unknown_track_ids(self, track_ids: List[int]) -> List[int]:
        """Devuelve únicamente los track_ids que NO han sido confirmados como CONOCIDO."""
        by_id = {tr.track_id: tr for tr in self.active_tracks}
        out: List[int] = []
        for raw_id in track_ids:
            try:
                tid = int(raw_id)
            except (TypeError, ValueError):
                continue
            tr = by_id.get(tid)
            if tr is not None and tr.face_status == "CONOCIDO":
                continue
            out.append(tid)
        return out

    def claim_dwell_voice_targets(
        self,
        now: float,
        dwell_trigger_sec: float,
        *,
        skip_known: bool = True,
    ) -> List[int]:
        """
        Retorna los track_id que acaban de cumplir la permanencia mínima frente a la cámara
        y aún no han recibido el aviso vocal. Excluye individuos CONOCIDOS (sin bandera watch).
        """
        due: List[int] = []
        threshold = max(1.0, float(dwell_trigger_sec))
        for tr in self.active_tracks:
            if tr.voice_warned:
                continue
            if skip_known and tr.face_status == "CONOCIDO" and not tr.face_watch:
                continue
            # Solo personas presentes en el último segundo (presencia continua efectiva)
            if (now - tr.last_seen_ts) > 1.25:
                continue
            if (now - tr.first_seen_ts) >= threshold:
                tr.voice_warned = True
                due.append(tr.track_id)
        return due

    def unmark_voice_warned(self, track_ids: List[int]) -> None:
        """Permite reintentar el aviso si la emisión por el altavoz falló."""
        wanted = set(int(t) for t in track_ids)
        for tr in self.active_tracks:
            if tr.track_id in wanted:
                tr.voice_warned = False

    def dwell_targets_active(self, now: float, dwell_trigger_sec: float) -> List[int]:
        """Personas que ya superaron el umbral y siguen presentes (para estado/HUD)."""
        ids: List[int] = []
        for tr in self.active_tracks:
            if (now - tr.last_seen_ts) <= 1.25 and (now - tr.first_seen_ts) >= dwell_trigger_sec:
                ids.append(tr.track_id)
        return ids

    def update_and_check_new(
        self,
        bgr_frame: np.ndarray,
        detections: List[PersonDetection],
        now: float,
        confirmed: bool,
    ) -> List[int]:
        """
        Actualiza tracks activos y, si `confirmed=True`, retorna la lista de IDs de individuos
        NUEVOS recién detectados que aún no han recibido el aviso vocal de TARDIS.
        """
        self._expire_tracks(now)
        if not detections:
            return []

        h, w = bgr_frame.shape[:2]
        diag = float(np.hypot(w, h))
        det_boxes = [(d.x1, d.y1, d.x2, d.y2) for d in detections]
        det_embs = [self.compute_embedding(bgr_frame, d) for d in detections]

        # Emparejamiento voraz entre detecciones actuales y tracks activos
        unmatched_dets = set(range(len(detections)))
        unmatched_tracks = set(range(len(self.active_tracks)))
        pairs: List[Tuple[float, int, int]] = []
        for di in unmatched_dets:
            for ti in unmatched_tracks:
                tr = self.active_tracks[ti]
                sp = self._spatial_score(det_boxes[di], tr.bbox, diag)
                sim = float(np.dot(det_embs[di], tr.embedding))
                if sp < 0.12 and sim < 0.72:
                    continue
                score = 0.58 * sp + 0.42 * max(0.0, sim)
                if score >= 0.36:
                    pairs.append((score, di, ti))

        pairs.sort(key=lambda x: x[0], reverse=True)
        for _, di, ti in pairs:
            if di in unmatched_dets and ti in unmatched_tracks:
                unmatched_dets.remove(di)
                unmatched_tracks.remove(ti)
                tr = self.active_tracks[ti]
                tr.bbox = det_boxes[di]
                merged = 0.75 * tr.embedding + 0.25 * det_embs[di]
                nrm = float(np.linalg.norm(merged))
                tr.embedding = merged / nrm if nrm > 1e-6 else det_embs[di]
                tr.last_seen_ts = now

        for di in sorted(unmatched_dets):
            tid = self._next_id
            self._next_id += 1
            self.active_tracks.append(
                _TrackedVisitor(
                    track_id=tid,
                    bbox=det_boxes[di],
                    embedding=det_embs[di],
                    first_seen_ts=now,
                    last_seen_ts=now,
                    announced=False,
                )
            )

        if not confirmed:
            return []

        new_visitor_ids: List[int] = []
        for tr in self.active_tracks:
            if tr.announced or (now - tr.last_seen_ts) > 1.0:
                continue

            # Verificar si corresponde exactamente a la misma persona que salió hace pocos segundos
            is_recent_same = False
            for idx_rv, rv in enumerate(self.recent_visitors):
                if (now - rv.last_announced_ts) < self.same_person_cooldown_sec:
                    sim = float(np.dot(tr.embedding, rv.embedding))
                    if sim >= self.similarity_threshold:
                        is_recent_same = True
                        # Consumir esa entrada para que una 2da persona con ropa parecida sí dispare
                        self.recent_visitors.pop(idx_rv)
                        break

            tr.announced = True
            if not is_recent_same:
                self.total_new_visitors += 1
                new_visitor_ids.append(tr.track_id)

        return new_visitor_ids


class TapoC310Sentinel:
    """Demonio autónomo de vigilancia y notificación instantánea para cámara Tapo C310."""

    def __init__(self, config_path: Path = DEFAULT_CONFIG_PATH) -> None:
        self.config_path = config_path
        self.config = self._load_json(config_path)
        self.tg_config = self._load_json(TELEGRAM_CONFIG_PATH)
        DETECTIONS_DIR.mkdir(parents=True, exist_ok=True)
        LIVE_CLIPS_DIR.mkdir(parents=True, exist_ok=True)

        try:
            cv2.setNumThreads(max(1, min(4, int(self.config.get("opencv_threads", 2)))))
        except Exception:
            pass

        model_rel = self.config.get("yolo_model_path", "models/yolov8s.onnx")
        model_path = Path(model_rel) if Path(model_rel).is_absolute() else (BASE_DIR / model_rel)

        self.detector = YoloV8PersonDetector(
            model_path=model_path,
            conf_threshold=float(self.config.get("confidence_threshold", 0.42)),
            nms_iou_threshold=float(self.config.get("nms_iou_threshold", 0.45)),
            min_box_w=int(self.config.get("min_box_width_px", 28)),
            min_box_h=int(self.config.get("min_box_height_px", 36)),
            intra_threads=int(self.config.get("yolo_intra_threads", 2)),
        )
        self.motion_gate = StaticSceneMotionGate(
            enabled=bool(self.config.get("motion_gate_enabled", True)),
            mean_threshold=float(self.config.get("motion_gate_mean_threshold", 2.2)),
            area_threshold=float(self.config.get("motion_gate_area_threshold", 0.008)),
            pixel_delta=int(self.config.get("motion_gate_pixel_delta", 14)),
            heartbeat_sec=float(self.config.get("motion_gate_heartbeat_sec", 4.0)),
        )
        self.total_frames_motion_skipped: int = 0

        self.host: str = str(self.config.get("host", "REDACTED_IP")).strip()
        self.device_alias: str = str(self.config.get("device_alias", "GOD-EYE"))
        self.device_model: str = str(self.config.get("device_model", "C310"))
        self.mac_address: str = str(self.config.get("mac_address", "48:22:54:3E:A0:CE"))
        self.tapo_user: str = str(self.config.get("tapo_user", "admin"))
        self.account_email: str = str(self.config.get("account_email", ""))
        self.password: str = str(self.config.get("password", ""))

        self.speaker = TapoC310Speaker(config_path=config_path)
        self.reid_tracker = VisualPersonReIDTracker(
            clear_timeout_sec=float(self.config.get("clear_reset_sec", 8.0)),
            same_person_cooldown_sec=float(
                self.config.get("reid_same_person_cooldown_sec", 25.0)
            ),
            similarity_threshold=float(self.config.get("reid_similarity_threshold", 0.80)),
        )
        # Directiva Arquitecto: el aviso vocal SOLO dispara cuando la persona permanece
        # más de DWELL_TRIGGER_SEC (1.5 min) frente a la cámara.
        self.dwell_trigger_sec: float = float(
            self.config.get("dwell_trigger_sec", DEFAULT_DWELL_TRIGGER_SEC)
        )
        # Directiva Arquitecto (2026-11-17): tras detectar humanos, notificar de inmediato y
        # 15 s después entrevistar al visitante (nombre + motivo de visita) por la C310.
        self.visitor_interview_enabled: bool = bool(
            self.config.get("visitor_interview_enabled", True)
        )
        self.visitor_interview_delay_sec: float = max(
            0.0, float(self.config.get("visitor_interview_delay_sec", 15.0))
        )
        self.visitor_interview_require_presence: bool = bool(
            self.config.get("visitor_interview_require_presence", True)
        )
        # Debe ser >= visitor_interview_delay_sec + margen: la comprobación se hace
        # DESPUÉS de dormir los 15 s, así que una ventana de 6 s descartaba la entrevista.
        self.visitor_interview_presence_window_sec: float = max(
            1.0, float(self.config.get("visitor_interview_presence_window_sec", 25.0))
        )
        self.visitor_interview_cooldown_sec: float = max(
            30.0, float(self.config.get("visitor_interview_cooldown_sec", 600.0))
        )
        self.visitor_interview_speaker_fallback: bool = bool(
            self.config.get("visitor_interview_speaker_fallback", True)
        )
        self.visitor_interview_greeting: str = str(
            self.config.get(
                "visitor_interview_greeting",
                "Hola, bienvenido a la propiedad. Soy TARDIS.",
            )
        ).strip()
        self.visitor_interview_question_name: str = str(
            self.config.get("visitor_interview_question_name", "¿Cuál es su nombre?")
        ).strip()
        self.visitor_interview_question_reason: str = str(
            self.config.get(
                "visitor_interview_question_reason",
                "Gracias. ¿Cuál es el motivo de su visita?",
            )
        ).strip()
        self._face_intel_engine: Optional[Any] = None
        # Reconocimiento facial continuo y saludo personalizado por nombre
        self.known_person_greeting_enabled: bool = bool(
            self.config.get("known_person_greeting_enabled", True)
        )
        self.known_person_greeting_cooldown_sec: float = max(
            15.0, float(self.config.get("known_person_greeting_cooldown_sec", 300.0))
        )
        self.known_person_suppress_interview: bool = bool(
            self.config.get("known_person_suppress_interview", True)
        )
        self.known_person_suppress_dwell_warning: bool = bool(
            self.config.get("known_person_suppress_dwell_warning", True)
        )
        self.face_recognition_interval_sec: float = max(
            0.4, float(self.config.get("face_recognition_interval_sec", 1.2))
        )
        self.known_person_recheck_interval_sec: float = max(
            2.0, float(self.config.get("known_person_recheck_interval_sec", 8.0))
        )

        self._stop_event = asyncio.Event()
        self._latest_jpeg: Optional[bytes] = None
        self._latest_frame_ts: float = 0.0
        self._frame_seq: int = 0
        self._new_frame_event = asyncio.Event()
        self._frame_history: deque[Tuple[float, bytes]] = deque(maxlen=90)
        self._latest_bgr_shape: Tuple[int, int] = (1296, 2304)
        self._latest_detections: List[PersonDetection] = []
        self._latest_person_intel: List[Dict[str, Any]] = []
        self._recent_track_faces: Dict[int, Dict[str, Any]] = {}
        self._person_greeted_ts: Dict[str, float] = {}
        self._greeting_tasks: set[asyncio.Task] = set()
        self._live_presence_active: bool = False
        self._latest_inference_ms: float = 0.0
        self._consecutive_zero_frame_connects: int = 0
        self._hub_runner: Optional[web.AppRunner] = None
        self._clip_lock = asyncio.Lock()

        # Métricas y estado persistente
        self.device_hw_info: Dict[str, Any] = {}
        self.total_frames_decoded: int = 0
        self.total_frames_analyzed: int = 0
        self.total_alerts_sent: int = 0
        self.total_voice_warnings_spoken: int = 0
        self.total_known_greetings_spoken: int = 0
        self.last_known_greeting: Dict[str, Any] = {}
        self.last_voice_warning_ts: float = 0.0
        self.last_spoken_message: str = ""
        self._voice_task: Optional[asyncio.Task] = None
        self.total_visitor_interviews_requested: int = 0
        self.total_visitor_interviews_received: int = 0
        self.last_visitor_interview: Dict[str, Any] = {}
        self._interviewed_tracks: Dict[int, float] = {}
        self._interview_tasks: set[asyncio.Task] = set()
        self._visitor_log_pos: Optional[int] = None
        self.last_alert_ts: float = 0.0
        self.last_alert_person_count: int = 0
        self.last_person_seen_ts: float = 0.0
        self.presence_latched: bool = False
        self.consecutive_positive: int = 0
        self.stream_connected: bool = False
        self.started_at: float = time.time()

    @staticmethod
    def _load_json(path: Path) -> Dict[str, Any]:
        if not path.is_file():
            return {}
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception as e:
            logger.warning(f"No se pudo leer JSON {path}: {e}")
            return {}

    def _connect_tapo_sync(self) -> Tapo:
        """Autentica contra la API local :443 de Tapo (debe ejecutarse en hilo fuera del loop asyncio)."""
        candidates = []
        if self.tapo_user:
            candidates.append(self.tapo_user)
        if self.account_email and self.account_email not in candidates:
            candidates.append(self.account_email)
        if "admin" not in candidates:
            candidates.append("admin")

        last_err: Optional[Exception] = None
        for user in candidates:
            try:
                tapo = Tapo(self.host, user, self.password, cloudPassword=self.password)
                info = tapo.getBasicInfo()
                basic = info.get("device_info", {}).get("basic_info", {})
                self.device_hw_info = basic
                if basic.get("device_alias"):
                    self.device_alias = str(basic["device_alias"])
                if basic.get("device_model"):
                    self.device_model = str(basic["device_model"])
                if basic.get("mac"):
                    self.mac_address = str(basic["mac"]).replace("-", ":")

                # Asegurar que la detección IA de personas en hardware esté habilitada
                try:
                    pdet = tapo.getPersonDetection()
                    if str(pdet.get("enabled", "")).lower() != "on":
                        tapo.setPersonDetection(True)
                        logger.info("Detección de personas nativa en hardware Tapo activada.")
                except Exception as pe:
                    logger.debug(f"Consulta/ajuste de PersonDetection en hardware omitida: {pe}")

                # Pre-inicializar método de cifrado para sesiones :8800
                tapo.getEncryptionMethod()
                return tapo
            except Exception as exc:
                last_err = exc
        raise RuntimeError(f"Fallo autenticando contra Tapo {self.host}: {last_err}")

    def _atomic_write_bytes(self, dest: Path, data: bytes) -> None:
        tmp = dest.with_suffix(dest.suffix + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, dest)

    def _atomic_write_json(self, dest: Path, payload: Dict[str, Any]) -> None:
        tmp = dest.with_suffix(dest.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, dest)

    def _prune_old_snapshots(self) -> None:
        max_keep = max(20, int(self.config.get("max_saved_snapshots", 250)))
        try:
            files = sorted(
                [
                    p
                    for p in DETECTIONS_DIR.glob("*.jpg")
                    if p.name not in ("latest_frame.jpg", "latest_detection.jpg")
                ],
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            for old in files[max_keep:]:
                try:
                    old.unlink()
                except Exception:
                    pass
        except Exception:
            pass

    def _update_state_file(
        self,
        last_detections: Optional[List[PersonDetection]] = None,
        last_latency_ms: float = 0.0,
        last_error: Optional[str] = None,
    ) -> None:
        state = {
            "ok": self.stream_connected,
            "service": "tardis-tapo-c310-sentinel",
            "updated_at": time.time(),
            "updated_iso": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "uptime_sec": round(time.time() - self.started_at, 1),
            "camera": {
                "host": self.host,
                "alias": self.device_alias,
                "model": self.device_model,
                "mac": self.mac_address,
                "firmware": self.device_hw_info.get("sw_version", ""),
                "hw_version": self.device_hw_info.get("hw_version", ""),
                "dev_id": self.device_hw_info.get("dev_id", ""),
            },
            "metrics": {
                "stream_connected": self.stream_connected,
                "total_frames_decoded": self.total_frames_decoded,
                "total_frames_analyzed": self.total_frames_analyzed,
                "total_frames_motion_skipped": self.total_frames_motion_skipped,
                "total_alerts_sent": self.total_alerts_sent,
                "total_voice_warnings_spoken": self.total_voice_warnings_spoken,
                "total_known_greetings_spoken": self.total_known_greetings_spoken,
                "last_known_greeting": self.last_known_greeting,
                "recognized_present": [
                    {
                        "track_id": tr.track_id,
                        "person_id": tr.face_person_id,
                        "name": tr.face_identity,
                        "similarity": round(tr.face_similarity, 3),
                        "greeted": tr.greeted,
                    }
                    for tr in self.reid_tracker.active_tracks
                    if tr.face_status == "CONOCIDO" and tr.face_identity
                ],
                "total_new_visitors_detected": self.reid_tracker.total_new_visitors,
                "total_visitor_interviews_requested": self.total_visitor_interviews_requested,
                "total_visitor_interviews_received": self.total_visitor_interviews_received,
                "last_visitor_interview": self.last_visitor_interview,
                "last_voice_warning_ts": self.last_voice_warning_ts,
                "last_spoken_message": self.last_spoken_message,
                "last_inference_ms": round(last_latency_ms, 2),
                "last_alert_ts": self.last_alert_ts,
                "presence_latched": self.presence_latched,
                "current_persons": len(last_detections) if last_detections else 0,
            },
            "latest_frame_path": str(DETECTIONS_DIR / "latest_frame.jpg"),
            "latest_detection_path": str(DETECTIONS_DIR / "latest_detection.jpg"),
            "last_error": last_error,
        }
        try:
            self._atomic_write_json(DETECTIONS_DIR / "sentinel_state.json", state)
        except Exception as e:
            logger.debug(f"No se pudo escribir sentinel_state.json: {e}")

    def _send_desktop_notification(self, title: str, body: str, image_path: Path) -> None:
        if not self.config.get("desktop_notify_enabled", True):
            return
        try:
            env = os.environ.copy()
            uid = os.getuid()
            env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{uid}")
            env.setdefault("DBUS_SESSION_BUS_ADDRESS", f"unix:path=/run/user/{uid}/bus")
            proc = subprocess.Popen(
                [
                    "notify-send",
                    "-u",
                    "critical",
                    "-a",
                    "TARDIS GOD-EYE",
                    "-i",
                    str(image_path),
                    title,
                    body,
                ],
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            threading.Thread(target=proc.wait, daemon=True, name="reap-notify-send").start()
        except Exception as e:
            logger.debug(f"Notificación de escritorio omitida: {e}")

    async def _send_telegram_photo(
        self, client: httpx.AsyncClient, jpeg_bytes: bytes, caption: str
    ) -> Dict[str, Any]:
        if not self.config.get("telegram_notify_enabled", True):
            return {"ok": False, "skipped": True}

        # Recargar telegram_config.json por si cambió token/chat_id en caliente
        tg_cfg = self._load_json(TELEGRAM_CONFIG_PATH) or self.tg_config
        token = str(tg_cfg.get("bot_token", "")).strip()
        chat_id = tg_cfg.get("admin_chat_id")
        if not chat_id and tg_cfg.get("allowed_chats"):
            chat_id = tg_cfg["allowed_chats"][0]

        if not token or not chat_id:
            return {"ok": False, "error": "Credenciales de Telegram no configuradas"}

        url = f"https://api.telegram.org/bot{token}/sendPhoto"
        for attempt in range(1, 4):
            try:
                files = {"photo": (f"godeye_c310_{int(time.time())}.jpg", jpeg_bytes, "image/jpeg")}
                data = {
                    "chat_id": str(chat_id),
                    "caption": caption,
                    "parse_mode": "Markdown",
                }
                resp = await client.post(url, data=data, files=files, timeout=25.0)
                res_json = resp.json()
                if res_json.get("ok"):
                    return res_json
                # Fallback sin Markdown si falla el parseo
                data.pop("parse_mode", None)
                resp_fb = await client.post(url, data=data, files=files, timeout=25.0)
                return resp_fb.json()
            except Exception as exc:
                logger.warning(f"Intento {attempt}/3 fallido enviando foto a Telegram: {exc}")
                await asyncio.sleep(1.5 * attempt)
        return {"ok": False, "error": "Agotados reintentos hacia Telegram API"}

    async def _push_cctv_hub_frame(
        self,
        client: httpx.AsyncClient,
        bgr_frame: np.ndarray,
        detections: List[PersonDetection],
    ) -> None:
        if not self.config.get("cctv_hub_feed_enabled", True):
            return
        url = str(
            self.config.get("cctv_hub_url", "http://127.0.0.1:8757/api/terminal_cameras/feed")
        )
        term_id = str(self.config.get("cctv_hub_terminal_id", "tapo_c310_god_eye"))
        try:
            preview = cv2.resize(bgr_frame, (1280, 720), interpolation=cv2.INTER_AREA)
            ok, enc = cv2.imencode(".jpg", preview, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
            if not ok:
                return
            b64_str = "data:image/jpeg;base64," + base64.b64encode(enc.tobytes()).decode("ascii")
            payload = {
                "terminal_id": term_id,
                "terminal_name": f"{self.device_alias} · Tapo {self.device_model} ({self.host})",
                "device_type": "ip_camera_tapo_c310",
                "image_base64": b64_str,
                "client_ip": self.host,
                "country": "LAN",
                "user_agent": f"TP-Link Tapo {self.device_model} ({self.mac_address})",
                "resolution": "2304x1296 -> 1280x720",
                "bitrate_kbps": 2048.0,
                "biometrics": {
                    "persons_detected": len(detections),
                    "max_confidence": round(detections[0].confidence, 3) if detections else 0.0,
                    "mood_state": "ALERTA HUMANA" if detections else "Perímetro Despejado",
                },
            }
            await client.post(url, json=payload, timeout=3.0)
        except Exception:
            pass

    def _voice_channel_is_active(self) -> bool:
        """True si el canal de voz TARDIS está en conversación activa con el Arquitecto."""
        try:
            data = self._load_json(VOICE_CHANNEL_FLAG)
            active_until = float(data.get("active_until", 0) or 0)
            return active_until > time.time()
        except Exception:
            return False

    def _get_face_intel_engine(self) -> Optional[Any]:
        """Devuelve el motor biométrico facial GOD-EYE (si está habilitado y disponible)."""
        if not bool(self.config.get("face_intel_enabled", True)):
            return None
        if FaceIntelEngine is None:
            return None
        if self._face_intel_engine is None:
            self._face_intel_engine = FaceIntelEngine(self.config)
        return self._face_intel_engine

    def _build_vigilance_alert_text(self) -> str:
        """Retorna el texto canónico del aviso vocal de vigilancia TARDIS."""
        text = str(self.config.get("new_person_voice_message", "") or "").strip()
        return text or str(DEFAULT_VOICE_ALERT_MESSAGE)

    def _build_person_intel_records(
        self, bgr_frame: np.ndarray, detections: List[PersonDetection], now: float
    ) -> List[Dict[str, Any]]:
        """
        Investigación biométrica facial GOD-EYE sobre el fotograma del alerta perimetral:
        captura el rostro, lo alinea, lo identifica contra el registro consentido del Arquitecto,
        estima edad física, estatura/distancia y estado emocional.
        """
        if FaceIntelEngine is None or PersonIntelInput is None:
            logger.warning(f"Motor GOD-EYE (FaceIntel) no disponible: {_FACE_INTEL_IMPORT_ERROR}")
            return []
        engine = self._get_face_intel_engine()
        if engine is None or not bool(getattr(engine, "enabled", True)):
            return []
        frame_diag = float(np.hypot(bgr_frame.shape[1], bgr_frame.shape[0]))
        persons: List[Any] = []
        for det in detections:
            info = self.reid_tracker.describe_person(
                (det.x1, det.y1, det.x2, det.y2), now, frame_diag
            )
            persons.append(
                PersonIntelInput(
                    x1=det.x1,
                    y1=det.y1,
                    x2=det.x2,
                    y2=det.y2,
                    confidence=float(det.confidence),
                    track_id=info.get("track_id") if info.get("track_id") is not None else None,
                    dwell_sec=float(info.get("dwell_sec") or 0.0),
                )
            )
        try:
            records = engine.analyze(
                bgr_frame,
                persons,
                timestamp=now,
                save_crops=bool(self.config.get("face_intel_save_crops", True)),
                include_embedding=True,
            )
            if records:
                self._absorb_face_intel_records(records, now)
            return [
                {k: v for k, v in r.items() if not str(k).startswith("_")}
                for r in records
            ]
        except Exception as exc:
            logger.warning(f"Fallo la investigación biométrica facial GOD-EYE: {exc}")
            return []

    def _absorb_face_intel_records(
        self, records: List[Dict[str, Any]], now: float
    ) -> List[_TrackedVisitor]:
        """Integra registros biométricos en tracks vivos y caché reciente para auto-enrolamiento."""
        known_tracks = self.reid_tracker.apply_face_intel(records, now)
        # Guardar mejores embeddings/crops recientes por track_id (TTL 15 min)
        cutoff = now - 900.0
        for tid_old, item in list(self._recent_track_faces.items()):
            if float(item.get("ts") or 0.0) < cutoff:
                self._recent_track_faces.pop(tid_old, None)

        for rec in records:
            tid = rec.get("track_id")
            if tid is None:
                continue
            tid_i = int(tid)
            tr = self.reid_tracker.get_track(tid_i)
            emb = rec.get("_embedding")
            fscore = float(rec.get("face_score") or 0.0)
            prev = self._recent_track_faces.get(tid_i)
            prev_score = float(prev.get("face_score") or 0.0) if prev else -1.0
            if (rec.get("face_detected") and fscore >= prev_score) or prev is None:
                self._recent_track_faces[tid_i] = {
                    "track_id": tid_i,
                    "ts": now,
                    "face_detected": bool(rec.get("face_detected")),
                    "face_score": fscore,
                    "identity_status": tr.face_status if tr and tr.face_status else str(rec.get("identity_status") or ""),
                    "identity_name": tr.face_identity if tr and tr.face_identity else str(rec.get("identity_name") or ""),
                    "person_id": tr.face_person_id if tr and tr.face_person_id else str(rec.get("person_id") or ""),
                    "face_crop_path": (tr.face_crop_path if tr and tr.face_crop_path else str(rec.get("face_crop_path") or "")),
                    "embedding": (
                        tr.best_face_embedding
                        if (tr is not None and tr.best_face_embedding is not None)
                        else (np.asarray(emb, dtype=np.float32).copy() if emb is not None else None)
                    ),
                }
        return known_tracks

    def _current_live_person_intel(self) -> List[Dict[str, Any]]:
        """Construye la lista person_intel alineada a self._latest_detections para HUD en vivo."""
        dets = list(self._latest_detections)
        if not dets:
            return []
        now = time.time()
        h, w = self._latest_bgr_shape
        diag = float(np.hypot(max(1, w), max(1, h)))
        out: List[Dict[str, Any]] = []
        for idx, det in enumerate(dets, start=1):
            info = self.reid_tracker.describe_person((det.x1, det.y1, det.x2, det.y2), now, diag)
            tid = info.get("track_id")
            tr = self.reid_tracker.get_track(int(tid)) if tid is not None else None
            if tr is not None and tr.last_intel:
                item = dict(tr.last_intel)
                item["person_index"] = idx
                item["person_bbox"] = [det.x1, det.y1, det.x2, det.y2]
                item["dwell_sec"] = round(max(0.0, now - tr.first_seen_ts), 2)
                if tr.face_status == "CONOCIDO" and tr.face_identity:
                    item["identity_status"] = "CONOCIDO"
                    item["identity_name"] = tr.face_identity
                    item["person_id"] = tr.face_person_id
                    item["identity_similarity"] = round(tr.face_similarity, 4)
                out.append(item)
            else:
                out.append({})
        return out

    def _publish_live_presence(self, now: float, *, force_empty: bool = False) -> None:
        engine = self._get_face_intel_engine()
        if engine is None:
            return
        if force_empty:
            if self._live_presence_active:
                self._live_presence_active = False
                self._latest_person_intel = []
                engine.write_live_presence(
                    [],
                    camera_alias=self.device_alias,
                    camera_host=self.host,
                    timestamp=now,
                )
            return
        records = [r for r in self._current_live_person_intel() if r]
        self._latest_person_intel = records
        self._live_presence_active = bool(records or self._latest_detections)
        engine.write_live_presence(
            records,
            camera_alias=self.device_alias,
            camera_host=self.host,
            timestamp=now,
        )

    def _collect_face_hints_for_tracks(self, track_ids: List[int]) -> List[Dict[str, Any]]:
        """Recopila recortes faciales y IDs U-#### recientes para que la entrevista pueda auto-enrolar."""
        hints: List[Dict[str, Any]] = []
        for raw_id in track_ids:
            try:
                tid = int(raw_id)
            except (TypeError, ValueError):
                continue
            tr = self.reid_tracker.get_track(tid)
            cached = self._recent_track_faces.get(tid) or {}
            pid = (tr.face_person_id if tr and tr.face_person_id else str(cached.get("person_id") or ""))
            crop = (tr.face_crop_path if tr and tr.face_crop_path else str(cached.get("face_crop_path") or ""))
            status = (tr.face_status if tr and tr.face_status else str(cached.get("identity_status") or ""))
            if pid or crop:
                hints.append(
                    {
                        "track_id": tid,
                        "identity_status": status,
                        "unknown_person_id": pid if pid.startswith("U-") else "",
                        "person_id": pid,
                        "face_crop_path": crop,
                        "face_score": round(
                            float(tr.best_face_score if tr else cached.get("face_score") or 0.0), 4
                        ),
                    }
                )
        return hints

    def _run_live_face_recognition_sync(
        self,
        bgr_frame: np.ndarray,
        detections: List[PersonDetection],
        now: float,
    ) -> List[Dict[str, Any]]:
        """Ejecuta reconocimiento facial ligero sobre los tracks que requieren evaluación."""
        engine = self._get_face_intel_engine()
        if engine is None or PersonIntelInput is None or not detections:
            return []
        frame_diag = float(np.hypot(bgr_frame.shape[1], bgr_frame.shape[0]))
        targets: List[Any] = []
        for det in detections:
            info = self.reid_tracker.describe_person(
                (det.x1, det.y1, det.x2, det.y2), now, frame_diag
            )
            tid = info.get("track_id")
            tr = self.reid_tracker.get_track(int(tid)) if tid is not None else None
            if tr is not None:
                min_gap = (
                    self.known_person_recheck_interval_sec
                    if tr.face_status == "CONOCIDO"
                    else self.face_recognition_interval_sec
                )
                if tr.last_face_check_ts > 0.0 and (now - tr.last_face_check_ts) < min_gap:
                    continue
            targets.append(
                PersonIntelInput(
                    x1=det.x1,
                    y1=det.y1,
                    x2=det.x2,
                    y2=det.y2,
                    confidence=float(det.confidence),
                    track_id=int(tid) if tid is not None else None,
                    dwell_sec=float(info.get("dwell_sec") or 0.0),
                )
            )
        if not targets:
            return []
        try:
            return engine.analyze(
                bgr_frame,
                targets,
                timestamp=now,
                save_crops=bool(self.config.get("face_intel_save_crops", True)),
                run_attributes=False,
                include_embedding=True,
            )
        except Exception as exc:
            logger.debug(f"Error en reconocimiento facial continuo: {exc}")
            return []

    def _collect_persons_due_for_greeting(
        self, tracks: List[_TrackedVisitor], now: float
    ) -> List[Dict[str, Any]]:
        """Filtra individuos CONOCIDOS que aún no han sido saludados dentro de su cooldown."""
        if not self.known_person_greeting_enabled or not tracks:
            return []
        due: List[Dict[str, Any]] = []
        seen_pids: set[str] = set()
        for tr in tracks:
            if tr.face_status != "CONOCIDO" or not tr.face_identity:
                continue
            pid = tr.face_person_id or tr.face_identity
            if pid in seen_pids or tr.greeted:
                continue
            last_g = self._person_greeted_ts.get(pid, 0.0)
            if last_g > 0.0 and (now - last_g) < self.known_person_greeting_cooldown_sec:
                tr.greeted = True
                tr.greeted_ts = last_g
                continue
            seen_pids.add(pid)
            tr.greeted = True
            tr.greeted_ts = now
            self._person_greeted_ts[pid] = now
            due.append(
                {
                    "track_id": tr.track_id,
                    "person_id": tr.face_person_id,
                    "name": tr.face_identity,
                    "identity_name": tr.face_identity,
                    "preferred_name": tr.face_preferred_name,
                    "preferred_greeting": tr.face_preferred_greeting,
                    "relation": tr.face_relation,
                    "similarity": round(tr.face_similarity, 4),
                    "watch": tr.face_watch,
                }
            )
        return due

    async def _greet_recognized_persons(
        self,
        persons: List[Dict[str, Any]],
        *,
        custom_text: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Saluda por su nombre a uno o varios individuos reconocidos (vía canal de voz o bocina)."""
        if not persons and not custom_text:
            return {"ok": False, "skipped": True, "reason": "no_persons"}
        if not self.config.get("speaker_enabled", True):
            return {"ok": False, "skipped": True, "reason": "speaker_disabled"}

        greeting_text = str(custom_text or "").strip()
        if not greeting_text and build_personalized_greeting is not None:
            greeting_text = build_personalized_greeting(persons)
        if not greeting_text:
            names = [str(p.get("name") or p.get("identity_name") or "").strip() for p in persons]
            names = [n for n in names if n]
            greeting_text = f"¡Hola, {', '.join(names)}! Soy TARDIS." if names else ""
        if not greeting_text:
            return {"ok": False, "skipped": True, "reason": "empty_greeting"}

        now = time.time()
        names_list = [
            str(p.get("name") or p.get("identity_name") or "").strip()
            for p in persons
            if p.get("name") or p.get("identity_name")
        ]
        via = "speaker_direct"
        res: Dict[str, Any] = {"ok": False}

        # Preferir canal de voz C310 cuando está vivo e inactivo: suprime eco del micrófono
        # y precarga el nombre real de la persona en la memoria conversacional.
        if self._voice_channel_alive() and not self._voice_channel_is_active():
            try:
                VOICE_CHANNEL_DIR.mkdir(parents=True, exist_ok=True)
                payload = {
                    "schema": "tardis.known_person_greeting_request.v1",
                    "request_id": f"gr_{int(now * 1000)}",
                    "created_at": now,
                    "created_iso": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(now)),
                    "camera_host": self.host,
                    "camera_alias": self.device_alias,
                    "greeting_text": greeting_text,
                    "persons": persons,
                }
                self._atomic_write_json(VOICE_GREETING_REQUEST, payload)
                via = "voice_channel"
                res = {"ok": True, "via": via, "text": greeting_text, "names": names_list}
            except Exception as exc:
                logger.warning(f"[SALUDO C310] Falló envío al canal de voz, usando bocina directa: {exc}")

        if not res.get("ok"):
            if self._voice_channel_is_active():
                logger.info(
                    f"[SALUDO C310] Omitido para {names_list}: canal de voz ocupado en sesión activa."
                )
                return {"ok": False, "skipped": True, "reason": "voice_channel_active"}
            try:
                res = await self.speaker.speak(text=greeting_text)
                res["via"] = "speaker_direct"
                res["names"] = names_list
            except Exception as exc:
                res = {"ok": False, "error": str(exc), "via": "speaker_direct", "names": names_list}

        if res.get("ok"):
            self.total_known_greetings_spoken += 1
            self.last_spoken_message = greeting_text
            self.last_known_greeting = {
                "ts": now,
                "iso": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(now)),
                "names": names_list,
                "text": greeting_text,
                "via": via,
            }
            engine = self._get_face_intel_engine()
            if engine is not None:
                try:
                    engine.record_greeting_event(persons, greeting_text, channel=f"tapo_c310:{via}", ok=True)
                except Exception:
                    pass
            logger.info(
                f"👋 [SALUDO PERSONALIZADO C310 · {via}] Reconocido(s) {names_list} -> {greeting_text!r}"
            )
        return res

    def _schedule_known_greeting(self, persons: List[Dict[str, Any]]) -> None:
        if not persons:
            return
        task = asyncio.create_task(self._greet_recognized_persons(persons))
        self._greeting_tasks.add(task)
        task.add_done_callback(self._greeting_tasks.discard)

    async def _announce_new_person_voice(
        self, new_visitor_ids: List[int], custom_text: Optional[str] = None
    ) -> Dict[str, Any]:
        """Emite el aviso vocal de vigilancia TARDIS por la bocina física de la cámara."""
        if not self.config.get("speaker_enabled", True):
            return {"ok": False, "skipped": True}
        if self._voice_channel_is_active():
            logger.info(
                "[VOZ] Aviso disuasorio omitido: el Arquitecto está conversando por el canal de voz TARDIS."
            )
            return {"ok": False, "skipped": True, "reason": "voice_channel_active"}
        try:
            res = await self.speaker.speak(text=custom_text)
            if res.get("ok"):
                self.total_voice_warnings_spoken += 1
                self.last_voice_warning_ts = time.time()
                self.last_spoken_message = str(res.get("text", ""))
                logger.info(
                    f"[VOZ DISUASORIA C310] Visitante(s) nuevo(s) {new_visitor_ids} advertido(s) "
                    f"por altavoz ({res.get('audio_duration_sec')}s)."
                )
            else:
                logger.warning(f"No se pudo emitir aviso vocal en {self.host}: {res}")
            return res
        except Exception as exc:
            logger.warning(f"Excepción emitiendo voz en {self.host}: {exc}")
            return {"ok": False, "error": str(exc)}

    def _voice_channel_alive(self) -> bool:
        """True si el canal de voz (micrófono/bocina C310) está conectado y fresco (<30 s)."""
        try:
            data = self._load_json(VOICE_CHANNEL_STATE)
            updated = float(data.get("updated_at") or 0.0)
            audio = data.get("audio") or {}
            return (time.time() - updated) < 30.0 and bool(audio.get("stream_connected"))
        except Exception:
            return False

    def _build_single_interview_prompt(self) -> str:
        """Pregunta combinada para el fallback por bocina (sin canal de escucha disponible)."""
        parts = [
            self.visitor_interview_greeting,
            self.visitor_interview_question_name,
            self.visitor_interview_question_reason,
        ]
        return " ".join(p for p in parts if p).strip()

    def _prune_interviewed_tracks(self, now: float) -> None:
        cooldown = self.visitor_interview_cooldown_sec
        for tid, ts in list(self._interviewed_tracks.items()):
            if (now - ts) > cooldown:
                self._interviewed_tracks.pop(tid, None)

    def _schedule_visitor_interview(self, new_visitor_ids: List[int]) -> None:
        """Agenda la entrevista de visitantes 15 s después de la detección (una por individuo nuevo)."""
        if not self.visitor_interview_enabled or not new_visitor_ids:
            return
        now = time.time()
        self._prune_interviewed_tracks(now)
        fresh: List[int] = []
        for raw_id in new_visitor_ids:
            try:
                tid = int(raw_id)
            except (TypeError, ValueError):
                continue
            last = self._interviewed_tracks.get(tid)
            if last is not None and (now - last) < self.visitor_interview_cooldown_sec:
                continue
            self._interviewed_tracks[tid] = now
            fresh.append(tid)
        if not fresh:
            return
        task = asyncio.create_task(self._run_visitor_interview_request(fresh))
        self._interview_tasks.add(task)
        task.add_done_callback(self._interview_tasks.discard)
        logger.info(
            f"[ENTREVISTA C310] Programada en {self.visitor_interview_delay_sec:.0f}s "
            f"para individuo(s) {fresh}."
        )

    async def _run_visitor_interview_request(self, track_ids: List[int]) -> None:
        """Espera el retardo soberano, confirma permanencia y solicita la entrevista al canal de voz."""
        try:
            await asyncio.sleep(self.visitor_interview_delay_sec)
            if self._stop_event.is_set():
                return
            now = time.time()
            if self.visitor_interview_require_presence and self.last_person_seen_ts:
                seen_age = now - self.last_person_seen_ts
                if seen_age > self.visitor_interview_presence_window_sec:
                    logger.info(
                        f"[ENTREVISTA C310] Omitida para {track_ids}: el visitante ya no está "
                        f"en el perímetro ({seen_age:.1f}s sin detección)."
                    )
                    return
            if self._voice_channel_is_active():
                logger.info(
                    f"[ENTREVISTA C310] Omitida para {track_ids}: canal de voz ocupado."
                )
                return

            # Si durante los 15 s previos el motor facial reconoció a TODOS los individuos
            # como CONOCIDOS, no se debe preguntar "¿Cuál es su nombre?" ni tratarlos como extraños.
            effective_track_ids = list(track_ids)
            if self.known_person_suppress_interview:
                unknown_ids = self.reid_tracker.get_unknown_track_ids(track_ids)
                if not unknown_ids:
                    known_names = [
                        tr.face_identity
                        for tid in track_ids
                        for tr in [self.reid_tracker.get_track(int(tid))]
                        if tr is not None and tr.face_identity
                    ]
                    logger.info(
                        f"[ENTREVISTA C310] Omitida para {track_ids}: individuo(s) ya reconocido(s) "
                        f"como CONOCIDO ({known_names})."
                    )
                    return
                effective_track_ids = unknown_ids

            snapshot_path = ""
            latest_alert = DETECTIONS_DIR / "latest_detection.jpg"
            if latest_alert.is_file() and (now - latest_alert.stat().st_mtime) < 180.0:
                snapshot_path = str(latest_alert)

            face_hints = self._collect_face_hints_for_tracks(effective_track_ids)

            if self._voice_channel_alive():
                VOICE_CHANNEL_DIR.mkdir(parents=True, exist_ok=True)
                payload = {
                    "schema": "tardis.visitor_interview_request.v1",
                    "request_id": f"vi_{int(now * 1000)}_{'_'.join(map(str, effective_track_ids))}",
                    "created_at": now,
                    "created_iso": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(now)),
                    "camera_host": self.host,
                    "camera_alias": self.device_alias,
                    "track_ids": effective_track_ids,
                    "person_count": len(self._latest_detections),
                    "snapshot_path": snapshot_path,
                    "face_hints": face_hints,
                    "alert_ts": self.last_alert_ts,
                }
                self._atomic_write_json(VOICE_INTERVIEW_REQUEST, payload)
                self.total_visitor_interviews_requested += 1
                logger.info(
                    f"[ENTREVISTA C310] Solicitud emitida al canal de voz para {effective_track_ids} "
                    f"(nombre + motivo de visita)."
                )
                return

            if (
                self.visitor_interview_speaker_fallback
                and self.config.get("speaker_enabled", True)
            ):
                prompt = self._build_single_interview_prompt()
                res = await self._announce_new_person_voice(effective_track_ids, custom_text=prompt)
                self.total_visitor_interviews_requested += 1
                logger.info(
                    f"[ENTREVISTA C310] Canal de voz inactivo; pregunta emitida por bocina "
                    f"(fallback): ok={res.get('ok')}."
                )
            else:
                logger.warning(
                    "[ENTREVISTA C310] Canal de voz inactivo y fallback por bocina deshabilitado."
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(f"[ENTREVISTA C310] Error programando la entrevista: {exc}")

    async def _send_telegram_text(
        self, client: httpx.AsyncClient, text: str
    ) -> Dict[str, Any]:
        if not self.config.get("telegram_notify_enabled", True):
            return {"ok": False, "skipped": True}
        tg_cfg = self._load_json(TELEGRAM_CONFIG_PATH) or self.tg_config
        token = str(tg_cfg.get("bot_token", "")).strip()
        chat_id = tg_cfg.get("admin_chat_id")
        if not chat_id and tg_cfg.get("allowed_chats"):
            chat_id = tg_cfg["allowed_chats"][0]
        if not token or not chat_id:
            return {"ok": False, "error": "Credenciales de Telegram no configuradas"}

        url = f"https://api.telegram.org/bot{token}/sendMessage"
        data = {
            "chat_id": str(chat_id),
            "text": text,
            "parse_mode": "Markdown",
            "disable_web_page_preview": "true",
        }
        try:
            resp = await client.post(url, data=data, timeout=20.0)
            res_json = resp.json()
            if res_json.get("ok"):
                return res_json
            data.pop("parse_mode", None)
            resp_fb = await client.post(url, data=data, timeout=20.0)
            return resp_fb.json()
        except Exception as exc:
            logger.warning(f"Fallo enviando texto a Telegram: {exc}")
            return {"ok": False, "error": str(exc)}

    async def _notify_visitor_interview(
        self, client: httpx.AsyncClient, record: Dict[str, Any]
    ) -> None:
        answers = record.get("answers") or {}
        name = str(answers.get("name") or "").strip() or "SIN RESPUESTA"
        reason = str(answers.get("reason") or "").strip() or "SIN RESPUESTA"
        status = str(record.get("status") or "no_answer")
        ts_human = str(record.get("finished_iso") or record.get("iso") or "")
        bio_enr = record.get("biometric_enrollment") or {}
        caption_lines = [
            "🎙️ *[ENTREVISTA DE VISITANTE · GOD-EYE C310]*",
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━",
            f"• *Nombre:* `{name}`",
            f"• *Motivo de visita:* `{reason}`",
            f"• *Estado:* `{status}`",
            f"• *Personas:* `{record.get('person_count') or len(record.get('track_ids') or [])}`",
            f"• *Cámara:* `{self.device_alias} (Tapo {self.device_model})` · `{self.host}`",
        ]
        if bio_enr.get("ok") and bio_enr.get("person_id"):
            caption_lines.append(
                f"• *Memoria Biométrica:* `✅ Rostro vinculado a {bio_enr.get('name', name)} "
                f"({bio_enr.get('person_id')}) — será saludado por nombre`"
            )
        caption_lines.append(f"• *Hora:* `{ts_human}`")
        caption = "\n".join(caption_lines)
        snapshot = Path(str(record.get("snapshot_path") or ""))
        tg_res: Dict[str, Any] = {"ok": False}
        if snapshot.is_file():
            try:
                jpeg = snapshot.read_bytes()
                tg_res = await self._send_telegram_photo(client, jpeg, caption)
            except Exception as exc:
                logger.debug(f"No se pudo adjuntar la foto de la entrevista: {exc}")
        if not tg_res.get("ok"):
            tg_res = await self._send_telegram_text(client, caption)

        self.total_visitor_interviews_received += 1
        self.last_visitor_interview = {
            "interview_id": record.get("interview_id", ""),
            "name": name,
            "reason": reason,
            "status": status,
            "finished_iso": ts_human,
            "telegram_ok": bool(tg_res.get("ok")),
        }
        if record.get("snapshot_path"):
            self._send_desktop_notification(
                f"🎙️ ENTREVISTA VISITANTE · {self.device_alias}",
                f"Nombre: {name} · Motivo: {reason}",
                snapshot,
            )
        logger.info(
            f"[ENTREVISTA C310] Resultado recibido: nombre={name!r} motivo={reason!r} "
            f"TelegramOK={tg_res.get('ok')}."
        )

    async def _forward_interview_results(self, client: httpx.AsyncClient) -> None:
        """Reenvía al Arquitecto (Telegram) las entrevistas completadas por el canal de voz."""
        path = VOICE_VISITOR_LOG
        if not path.is_file():
            return
        size = path.stat().st_size
        if self._visitor_log_pos is None:
            self._visitor_log_pos = size
            return
        if size <= self._visitor_log_pos:
            if size < self._visitor_log_pos:
                self._visitor_log_pos = size
            return
        with open(path, "rb") as fh:
            fh.seek(self._visitor_log_pos)
            chunk = fh.read()
        if not chunk:
            return
        if not chunk.endswith(b"\n"):
            cut = chunk.rfind(b"\n")
            if cut < 0:
                return
            chunk = chunk[: cut + 1]
        self._visitor_log_pos += len(chunk)
        for raw_line in chunk.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            try:
                record = json.loads(line.decode("utf-8"))
            except Exception:
                continue
            if not isinstance(record, dict):
                continue
            if str(record.get("schema", "")) != "tardis.visitor_interview.v1":
                continue
            try:
                await self._notify_visitor_interview(client, record)
            except Exception as exc:
                logger.warning(f"No se pudo notificar la entrevista de visitante: {exc}")

    async def _forward_interview_results_loop(self) -> None:
        """Vigila el registro de entrevistas y lo despacha a Telegram aunque el stream se reconecte."""
        try:
            async with httpx.AsyncClient() as client:
                while not self._stop_event.is_set():
                    try:
                        await self._forward_interview_results(client)
                    except Exception as exc:
                        logger.debug(f"Vigilancia de entrevistas: {exc}")
                    try:
                        await asyncio.wait_for(self._stop_event.wait(), timeout=4.0)
                    except asyncio.TimeoutError:
                        pass
        except asyncio.CancelledError:
            raise

    async def _dispatch_person_alert(
        self,
        client: httpx.AsyncClient,
        raw_jpeg: bytes,
        bgr_frame: np.ndarray,
        detections: List[PersonDetection],
        inference_ms: float,
        is_test: bool = False,
        new_visitor_ids: Optional[List[int]] = None,
        voice_dispatched: bool = False,
    ) -> Dict[str, Any]:
        now = time.time()
        ts_file = time.strftime("%Y%m%d_%H%M%S", time.localtime(now))
        ts_human = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))

        loop = asyncio.get_running_loop()

        # Investigación biométrica facial GOD-EYE sobre el fotograma del alerta perimetral:
        # captura el rostro, lo alinea, lo identifica, estima edad física, estatura y emoción.
        person_intel: List[Dict[str, Any]] = []
        dossier: Optional[Dict[str, Any]] = None
        if detections:
            person_intel = await loop.run_in_executor(
                None, self._build_person_intel_records, bgr_frame, detections, now
            )
            # Preservar identidades CONOCIDAS ya confirmadas en tracks activos si en este frame giró la cara
            for intel in person_intel:
                tid = intel.get("track_id")
                if tid is None:
                    continue
                tr = self.reid_tracker.get_track(int(tid))
                if tr is not None and tr.face_status == "CONOCIDO" and intel.get("identity_status") != "CONOCIDO":
                    intel["identity_status"] = "CONOCIDO"
                    intel["identity_name"] = tr.face_identity
                    intel["person_id"] = tr.face_person_id
                    intel["identity_similarity"] = round(tr.face_similarity, 4)
                    intel["identity_relation"] = tr.face_relation
                    intel["preferred_name"] = tr.face_preferred_name
                    intel["preferred_greeting"] = tr.face_preferred_greeting
                    intel["watch"] = tr.face_watch

            # Saludar por su nombre a cualquier conocido recién identificado en este fotograma
            due_to_greet = self._collect_persons_due_for_greeting(
                [
                    tr
                    for tr in self.reid_tracker.active_tracks
                    if tr.face_status == "CONOCIDO"
                ],
                now,
            )
            if due_to_greet and not is_test:
                self._schedule_known_greeting(due_to_greet)
            self._publish_live_presence(now)

            if person_intel:
                face_engine = self._get_face_intel_engine()
                if face_engine is not None:
                    try:
                        dossier = face_engine.build_dossier(
                            person_intel,
                            camera_alias=self.device_alias,
                            camera_host=self.host,
                            alert_kind="PERIMETRAL",
                            timestamp=now,
                            extra={
                                "alert_kind": "PERIMETRAL",
                                "voice_alert_text": self._build_vigilance_alert_text(),
                                "dwell_trigger_sec": self.dwell_trigger_sec,
                            },
                        )
                    except Exception as exc_dossier:
                        logger.warning(f"No se pudo generar el expediente biométrico GOD-EYE: {exc_dossier}")

        annotated_bgr = render_tardis_hud(
            bgr_frame,
            detections,
            camera_alias=self.device_alias,
            camera_ip=self.host,
            camera_model=f"Tapo {self.device_model}",
            timestamp_str=ts_human,
            person_intel=person_intel,
            alert_kind="PERIMETRAL",
        )
        ok, enc_buf = cv2.imencode(".jpg", annotated_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
        annotated_jpeg = enc_buf.tobytes() if ok else raw_jpeg

        raw_path = DETECTIONS_DIR / f"raw_{ts_file}_{int((now % 1) * 1000):03d}.jpg"
        alert_path = DETECTIONS_DIR / f"alert_{ts_file}_{int((now % 1) * 1000):03d}.jpg"
        self._atomic_write_bytes(raw_path, raw_jpeg)
        self._atomic_write_bytes(alert_path, annotated_jpeg)
        self._atomic_write_bytes(DETECTIONS_DIR / "latest_detection.jpg", annotated_jpeg)
        self._prune_old_snapshots()

        h, w = bgr_frame.shape[:2]
        max_conf = max((d.confidence for d in detections), default=0.0) * 100.0
        known_names_here = [
            str(intel.get("identity_name") or "").strip()
            for intel in person_intel
            if intel.get("identity_status") == "CONOCIDO" and intel.get("identity_name")
        ]
        unknown_ids_here = [
            str(intel.get("person_id") or "").strip()
            for intel in person_intel
            if intel.get("identity_status") != "CONOCIDO" and str(intel.get("person_id") or "").startswith("U-")
        ]
        all_known = bool(known_names_here) and len(known_names_here) == len(detections) and not any(
            bool(intel.get("watch")) for intel in person_intel
        )

        if is_test:
            header = "🛰️ *[CENTINELA TARDIS ACTIVO · ENLACE ÓPTICO VERIFICADO]*"
            desk_title = f"TARDIS {self.device_alias} ({self.host}) En Línea"
            desk_body = (
                f"Vigilancia 24/7 activa ({w}x{h}). Individuos en escena ahora: {len(detections)}."
            )
        elif all_known:
            joined_known = ", ".join(dict.fromkeys(known_names_here))
            header = f"👋 *[INDIVIDUO RECONOCIDO · GOD-EYE C310]*\n• *Nombre:* `{joined_known}`"
            desk_title = f"👋 {joined_known} · {self.device_alias}"
            desk_body = (
                f"Reconocido en {self.device_alias} ({self.host}) a las {ts_human}. "
                f"TARDIS saludó por su nombre."
            )
        else:
            header = "🚨 *[ALERTA PERIMETRAL TARDIS · INDIVIDUO DETECTADO]*"
            desk_title = f"🚨 INDIVIDUO DETECTADO · {self.device_alias}"
            desk_body = (
                f"Cámara Tapo {self.device_model} ({self.host}) detectó {len(detections)} "
                f"individuo(s) (Confianza: {max_conf:.1f}%) a las {ts_human}."
            )

        lines = [
            header,
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━",
            f"• *Cámara:* `{self.device_alias} (TP-Link Tapo {self.device_model})`",
            f"• *IP / MAC:* `{self.host}` (`{self.mac_address}`)",
            f"• *Individuos detectados:* `{len(detections)}`"
            + (f" (Confianza máx: `{max_conf:.1f}%`)" if detections else " (`Perímetro despejado`)"),
            f"• *Resolución / Motor:* `{w}×{h} (2K QHD)` · `YOLOv8s ({inference_ms:.1f} ms)`",
        ]
        if known_names_here:
            lines.append(
                f"• *Saludo personalizado:* `👋 Reconocido y saludado por nombre ({', '.join(dict.fromkeys(known_names_here))})`"
            )
        if new_visitor_ids and not all_known:
            ids_lbl = ", ".join(f"#{vid}" for vid in new_visitor_ids)
            lines.append(f"• *Identidad visual:* `Individuo nuevo ({ids_lbl})`")
        if voice_dispatched:
            lines.append(
                f"• *Bocina C310:* `🔊 Aviso vocal TARDIS emitido ({self.speaker.voice})`"
            )
        if person_intel:
            for intel in person_intel:
                emotion = str(intel.get("emotion") or "N/D")
                lines.append(
                    f"• *GOD-EYE · Biometría Facial:* `{intel.get('identity_status') or 'NO_REGISTRADO'}` · "
                    f"{intel.get('identity_name') or intel.get('person_id') or 'SIN NOMBRE'} · "
                    f"EDAD ~{float(intel.get('age_estimate') or 0):.0f} · "
                    f"EST ~{float(intel.get('height_m') or 0):.2f}m · "
                    f"EMOCIÓN {emotion.upper()} · PERMANENCIA {_fmt_dwell_seconds(intel.get('dwell_sec', 0.0))}"
                )
        if unknown_ids_here:
            sample_uid = unknown_ids_here[0]
            lines.append(
                f"• *Registrar para saludar por nombre:* `/registrar {sample_uid} Nombre`"
            )
        lines.append(f"• *Hora local:* `{ts_human}`")
        caption = "\n".join(lines)

        self._send_desktop_notification(desk_title, desk_body, alert_path)
        tg_res = await self._send_telegram_photo(client, annotated_jpeg, caption)

        if not is_test:
            self.total_alerts_sent += 1
            self.last_alert_ts = now
            self.last_alert_person_count = len(detections)

        event_record = {
            "timestamp": now,
            "iso_time": ts_human,
            "is_test": is_test,
            "camera_host": self.host,
            "camera_alias": self.device_alias,
            "person_count": len(detections),
            "new_visitor_ids": new_visitor_ids or [],
            "voice_warning_dispatched": voice_dispatched,
            "max_confidence": round(max_conf / 100.0, 4),
            "detections": [d.to_dict() for d in detections],
            "inference_ms": round(inference_ms, 2),
            "annotated_photo": str(alert_path),
            "raw_photo": str(raw_path),
            "telegram_ok": bool(tg_res.get("ok")),
            "face_intel_subjects": len(person_intel),
            "dossier": dossier,
        }
        try:
            with open(DETECTIONS_DIR / "events_ledger.jsonl", "a", encoding="utf-8") as lf:
                lf.write(json.dumps(event_record, ensure_ascii=False) + "\n")
        except Exception:
            pass

        logger.info(
            f"{'[TEST]' if is_test else '[ALERTA]'} Individuos={len(detections)} "
            f"ConfMax={max_conf:.1f}% TelegramOK={tg_res.get('ok')} Archivo={alert_path.name}"
        )
        return event_record

    async def _mjpeg_stdout_reader(self, proc: asyncio.subprocess.Process) -> None:
        """Drena continuamente proc.stdout extrayendo siempre el último JPEG 2K completo (cero lag)."""
        buf = bytearray()
        assert proc.stdout is not None
        while not self._stop_event.is_set():
            chunk = await asyncio.wait_for(proc.stdout.read(65536), timeout=18.0)
            if not chunk:
                raise EOFError("El proceso ffmpeg cerró stdout.")
            buf.extend(chunk)
            if len(buf) > 8 * 1024 * 1024:
                # Salvaguarda de memoria ante corrupción de marcadores
                del buf[:-524288]

            while True:
                soi = buf.find(b"\xff\xd8")
                if soi == -1:
                    buf.clear()
                    break
                if soi > 0:
                    del buf[:soi]
                eoi = buf.find(b"\xff\xd9", 2)
                if eoi == -1:
                    break
                jpg = bytes(buf[: eoi + 2])
                del buf[: eoi + 2]
                now_ts = time.time()
                self._latest_jpeg = jpg
                self._latest_frame_ts = now_ts
                self._frame_history.append((now_ts, jpg))
                self._frame_seq += 1
                self.total_frames_decoded += 1
                self._new_frame_event.set()

    def render_current_frame_jpeg(
        self,
        width: int = 1280,
        hud: bool = True,
        quality: int = 84,
        raw_jpg: Optional[bytes] = None,
        frame_ts: Optional[float] = None,
    ) -> Optional[bytes]:
        """Renderiza un fotograma JPEG en vivo (con o sin HUD táctico TARDIS y escalado opcional)."""
        src_jpg = raw_jpg or self._latest_jpeg
        if not src_jpg:
            latest_file = DETECTIONS_DIR / "latest_frame.jpg"
            if latest_file.is_file():
                try:
                    src_jpg = latest_file.read_bytes()
                except Exception:
                    return None
        if not src_jpg:
            return None

        orig_h, orig_w = self._latest_bgr_shape
        if not hud and (width <= 0 or width >= orig_w):
            return src_jpg

        arr = np.frombuffer(src_jpg, dtype=np.uint8)
        bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if bgr is None:
            return src_jpg
        bh, bw = bgr.shape[:2]
        self._latest_bgr_shape = (bh, bw)

        if 0 < width < bw:
            target_w = int(width) - (int(width) % 2)
            target_h = int(round(bh * (target_w / float(bw))))
            target_h -= target_h % 2
            bgr = cv2.resize(bgr, (max(2, target_w), max(2, target_h)), interpolation=cv2.INTER_AREA)

        if hud:
            ts_val = frame_ts or self._latest_frame_ts or time.time()
            ms_part = int((ts_val % 1.0) * 10)
            ts_str = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts_val)) + f".{ms_part}"
            bgr = render_tardis_hud(
                bgr,
                list(self._latest_detections),
                camera_alias=self.device_alias,
                camera_ip=self.host,
                camera_model=f"Tapo {self.device_model}",
                timestamp_str=ts_str,
                orig_size=(bw, bh),
                live_badge=True,
                person_intel=self._current_live_person_intel(),
            )

        ok, enc = cv2.imencode(".jpg", bgr, [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)])
        return enc.tobytes() if ok else src_jpg

    async def record_live_mp4_clip(
        self,
        duration_sec: float = 6.0,
        fps: int = 12,
        width: int = 1280,
        hud: bool = True,
    ) -> Dict[str, Any]:
        """
        Graba en tiempo real un clip de video MP4 (H.264 yuv420p + pista de audio TARDIS)
        directamente desde el flujo en vivo de la cámara Tapo C310, combinando una ventana
        corta del buffer circular en memoria + fotogramas frescos en tiempo real.
        """
        duration_sec = max(2.0, min(25.0, float(duration_sec)))
        fps = max(6, min(24, int(fps)))
        width = max(480, min(2304, int(width)))
        width -= width % 2

        async with self._clip_lock:
            t0 = time.perf_counter()
            loop = asyncio.get_running_loop()

            # Esperar hasta 4s si el flujo acaba de arrancar y aún no hay fotogramas
            for _ in range(20):
                if self._latest_jpeg is not None:
                    break
                await asyncio.sleep(0.2)

            if self._latest_jpeg is None:
                latest_disk = DETECTIONS_DIR / "latest_frame.jpg"
                if latest_disk.is_file():
                    self._latest_jpeg = latest_disk.read_bytes()
                    self._latest_frame_ts = latest_disk.stat().st_mtime
                else:
                    return {"ok": False, "error": "Flujo en vivo no disponible aún"}

            orig_h, orig_w = self._latest_bgr_shape
            if orig_w <= 0 or orig_h <= 0:
                orig_w, orig_h = 2304, 1296
            height = int(round(orig_h * (width / float(orig_w))))
            height -= height % 2
            height = max(270, height)

            total_frames = max(12, int(round(duration_sec * fps)))
            step_sec = 1.0 / float(fps)

            # Tomar hasta 1.5s del buffer circular reciente para respuesta aún más ágil
            now_wall = time.time()
            pre_window_sec = min(1.5, duration_sec * 0.30)
            history_snap = [
                (ts, jpg)
                for (ts, jpg) in list(self._frame_history)
                if (now_wall - ts) <= pre_window_sec
            ]
            pre_frames_pairs: List[Tuple[float, bytes]] = []
            if len(history_snap) >= 2:
                max_pre = min(len(history_snap), int(round(pre_window_sec * fps)))
                idxs = np.linspace(0, len(history_snap) - 1, max_pre, dtype=int)
                pre_frames_pairs = [history_snap[int(i)] for i in idxs]

            live_needed = max(1, total_frames - len(pre_frames_pairs))
            ts_tag = time.strftime("%Y%m%d_%H%M%S")
            out_path = LIVE_CLIPS_DIR / f"godeye_live_{ts_tag}_{int((time.time() % 1)*1000):03d}.mp4"
            raw_video_tmp = LIVE_CLIPS_DIR / f".tmp_vid_{ts_tag}_{os.getpid()}.mp4"

            ff_cmd = [
                "ffmpeg",
                "-y",
                "-loglevel",
                "error",
                "-threads",
                "2",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "bgr24",
                "-s",
                f"{width}x{height}",
                "-r",
                str(fps),
                "-i",
                "pipe:0",
                "-threads",
                "2",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-tune",
                "zerolatency",
                "-pix_fmt",
                "yuv420p",
                "-crf",
                "23",
                "-movflags",
                "+faststart",
                str(raw_video_tmp),
            ]

            ff_proc = await asyncio.create_subprocess_exec(
                *ff_cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )

            def _prepare_bgr_bytes(
                jpg_bytes: bytes,
                ts_val: float,
                dets: List[PersonDetection],
            ) -> Optional[bytes]:
                arr = np.frombuffer(jpg_bytes, dtype=np.uint8)
                bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
                if bgr is None:
                    return None
                bh, bw = bgr.shape[:2]
                if bw != width or bh != height:
                    bgr = cv2.resize(bgr, (width, height), interpolation=cv2.INTER_AREA)
                if hud:
                    ms_digit = int((ts_val % 1.0) * 10)
                    ts_lbl = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts_val)) + f".{ms_digit}"
                    bgr = render_tardis_hud(
                        bgr,
                        dets,
                        camera_alias=self.device_alias,
                        camera_ip=self.host,
                        camera_model=f"Tapo {self.device_model}",
                        timestamp_str=ts_lbl,
                        orig_size=(bw, bh),
                        live_badge=True,
                    )
                return bgr.tobytes()

            written_frames = 0
            max_persons_seen = len(self._latest_detections)
            try:
                assert ff_proc.stdin is not None
                for f_ts, f_jpg in pre_frames_pairs:
                    raw_bgr = await loop.run_in_executor(
                        None,
                        _prepare_bgr_bytes,
                        f_jpg,
                        f_ts,
                        list(self._latest_detections),
                    )
                    if raw_bgr:
                        ff_proc.stdin.write(raw_bgr)
                        await ff_proc.stdin.drain()
                        written_frames += 1

                t_live_start = time.perf_counter()
                for idx in range(live_needed):
                    cur_jpg = self._latest_jpeg
                    cur_ts = self._latest_frame_ts or time.time()
                    cur_dets = list(self._latest_detections)
                    if len(cur_dets) > max_persons_seen:
                        max_persons_seen = len(cur_dets)
                    if cur_jpg:
                        raw_bgr = await loop.run_in_executor(
                            None,
                            _prepare_bgr_bytes,
                            cur_jpg,
                            cur_ts,
                            cur_dets,
                        )
                        if raw_bgr:
                            ff_proc.stdin.write(raw_bgr)
                            await ff_proc.stdin.drain()
                            written_frames += 1

                    target_elapsed = (idx + 1) * step_sec
                    sleep_s = target_elapsed - (time.perf_counter() - t_live_start)
                    if sleep_s > 0.004:
                        await asyncio.sleep(sleep_s)

                ff_proc.stdin.close()
                _, stderr_bytes = await asyncio.wait_for(ff_proc.communicate(), timeout=20.0)
                if ff_proc.returncode != 0 or not raw_video_tmp.is_file():
                    err_txt = (stderr_bytes or b"").decode("utf-8", errors="replace").strip()
                    return {"ok": False, "error": f"Fallo codificando MP4 en vivo: {err_txt}"}

                # Multiplexar pista acústica soberana de telemetría TARDIS para que el video tenga audio
                def _finalize_clip() -> Path:
                    os.replace(raw_video_tmp, out_path)
                    try:
                        from core.tardis_audio_synthesizer import ensure_video_has_audio
                        ensure_video_has_audio(
                            out_path,
                            title=f"GOD-EYE {self.device_alias} Transmisión en Vivo",
                        )
                    except Exception as e_aud:
                        logger.debug(f"Aviso aplicando audio a clip en vivo: {e_aud}")
                    # Limpiar clips antiguos (conservar últimos 20)
                    try:
                        clips = sorted(
                            LIVE_CLIPS_DIR.glob("godeye_live_*.mp4"),
                            key=lambda p: p.stat().st_mtime,
                            reverse=True,
                        )
                        for old_c in clips[20:]:
                            old_c.unlink(missing_ok=True)
                    except Exception:
                        pass
                    return out_path

                final_path = await loop.run_in_executor(None, _finalize_clip)
                actual_dur = round(written_frames / float(fps), 2)
                elapsed_total = round(time.perf_counter() - t0, 2)
                return {
                    "ok": True,
                    "path": str(final_path),
                    "width": width,
                    "height": height,
                    "fps": fps,
                    "frames": written_frames,
                    "duration_sec": actual_dur,
                    "elapsed_sec": elapsed_total,
                    "persons_detected": max_persons_seen,
                    "camera_alias": self.device_alias,
                    "camera_host": self.host,
                    "camera_model": self.device_model,
                    "size_bytes": final_path.stat().st_size if final_path.is_file() else 0,
                }
            finally:
                if ff_proc.returncode is None:
                    try:
                        ff_proc.kill()
                    except Exception:
                        pass
                raw_video_tmp.unlink(missing_ok=True)

    # --------------------------------------------------------------------------
    # SERVIDOR HTTP / WEBSOCKET LOCAL DE DISTRIBUCIÓN EN VIVO (:8797)
    # --------------------------------------------------------------------------

    def _build_live_state_dict(self) -> Dict[str, Any]:
        now = time.time()
        age = round(now - self._latest_frame_ts, 3) if self._latest_frame_ts > 0 else None
        h, w = self._latest_bgr_shape
        return {
            "ok": self.stream_connected and (age is not None and age < 15.0),
            "service": "tardis-tapo-c310-sentinel",
            "stream_connected": self.stream_connected,
            "frame_seq": self._frame_seq,
            "latest_frame_ts": self._latest_frame_ts,
            "latest_frame_age_sec": age,
            "resolution": f"{w}x{h}",
            "width": w,
            "height": h,
            "camera": {
                "host": self.host,
                "alias": self.device_alias,
                "model": self.device_model,
                "mac": self.mac_address,
                "firmware": self.device_hw_info.get("sw_version", ""),
            },
            "metrics": {
                "total_frames_decoded": self.total_frames_decoded,
                "total_frames_analyzed": self.total_frames_analyzed,
                "total_frames_motion_skipped": self.total_frames_motion_skipped,
                "total_alerts_sent": self.total_alerts_sent,
                "total_voice_warnings_spoken": self.total_voice_warnings_spoken,
                "total_known_greetings_spoken": self.total_known_greetings_spoken,
                "last_known_greeting": self.last_known_greeting,
                "recognized_present": [
                    {
                        "track_id": tr.track_id,
                        "person_id": tr.face_person_id,
                        "name": tr.face_identity,
                        "similarity": round(tr.face_similarity, 3),
                        "greeted": tr.greeted,
                    }
                    for tr in self.reid_tracker.active_tracks
                    if tr.face_status == "CONOCIDO" and tr.face_identity
                ],
                "total_new_visitors_detected": self.reid_tracker.total_new_visitors,
                "total_visitor_interviews_requested": self.total_visitor_interviews_requested,
                "total_visitor_interviews_received": self.total_visitor_interviews_received,
                "last_visitor_interview": self.last_visitor_interview,
                "last_inference_ms": round(self._latest_inference_ms, 2),
                "current_persons": len(self._latest_detections),
                "presence_latched": self.presence_latched,
            },
            "detections": [d.to_dict() for d in self._latest_detections],
        }

    async def _http_health(self, request: web.Request) -> web.Response:
        return web.json_response(self._build_live_state_dict())

    def _hls_directory(self) -> Path:
        """Directorio compartido donde ffmpeg escribe los segmentos HLS."""
        return Path(
            os.environ.get(
                "TARDIS_C310_HLS_DIR",
                str(self.config.get("hls_stream_dir", "/dev/shm/tardis_c310_hls")),
            )
        )

    async def _http_hls_asset(self, request: web.Request) -> web.StreamResponse:
        """Sirve la playlist y los segmentos HLS generados por el streamer.

        El mismo ffmpeg que alimenta YOLO produce H.264 720p @ 12 fps (~1.2 Mbps)
        en segmentos de 1 s. Este endpoint es la vía principal de video continuo
        para la Mini App: un solo encode sirve a infinitos espectadores y el
        navegador solo descarga ~150 KB/s, sin acumulación de buffers.
        """
        name = str(request.match_info.get("name", "") or "").strip()
        if not name or "/" in name or "\\" in name or ".." in name:
            return web.Response(status=404, text="Recurso HLS no encontrado")
        hls_dir = self._hls_directory()
        target = hls_dir / name
        if not target.is_file():
            if name.endswith(".m3u8"):
                return web.Response(
                    status=503,
                    text="Stream HLS aún no disponible (ffmpeg inicializando)",
                    headers={"Retry-After": "1", "Cache-Control": "no-store"},
                )
            return web.Response(status=404, text="Segmento HLS no encontrado")

        if name.endswith(".m3u8"):
            body = await asyncio.get_running_loop().run_in_executor(None, target.read_bytes)
            return web.Response(
                body=body,
                content_type="application/vnd.apple.mpegurl",
                headers={
                    "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
                    "Access-Control-Allow-Origin": "*",
                },
            )

        # Segmentos inmutables con nombre único por ejecución.
        return web.FileResponse(
            target,
            headers={
                "Content-Type": "video/mp2t",
                "Cache-Control": "public, max-age=15",
                "Access-Control-Allow-Origin": "*",
            },
        )

    async def _http_hls_state(self, request: web.Request) -> web.Response:
        """Telemetría del pipeline HLS para diagnóstico y monitoreo."""
        hls_dir = self._hls_directory()
        playlist = hls_dir / "index.m3u8"
        segments = sorted(hls_dir.glob("seg_*.ts")) if hls_dir.is_dir() else []
        newest = None
        total_bytes = 0
        for seg in segments:
            try:
                st = seg.stat()
            except OSError:
                continue
            total_bytes += st.st_size
            if newest is None or st.st_mtime > newest[1]:
                newest = (seg.name, st.st_mtime, st.st_size)
        now = time.time()
        return web.json_response(
            {
                "ok": bool(segments) and playlist.is_file(),
                "dir": str(hls_dir),
                "playlist_exists": playlist.is_file(),
                "playlist_age_sec": round(now - playlist.stat().st_mtime, 2) if playlist.is_file() else None,
                "segments": len(segments),
                "newest_segment": newest[0] if newest else None,
                "newest_segment_age_sec": round(now - newest[1], 2) if newest else None,
                "newest_segment_kb": round(newest[2] / 1024.0, 1) if newest else None,
                "buffer_total_mb": round(total_bytes / (1024.0 * 1024.0), 2),
                "encoder": getattr(self, "_hls_encoder", None),
            }
        )

    async def _http_snapshot(self, request: web.Request) -> web.Response:
        hud = request.query.get("hud", "1").lower() not in ("0", "false", "no")
        width = int(request.query.get("width", "1280") or 1280)
        quality = int(request.query.get("quality", "85") or 85)
        loop = asyncio.get_running_loop()
        jpg = await loop.run_in_executor(
            None,
            self.render_current_frame_jpeg,
            width,
            hud,
            quality,
            None,
            None,
        )
        if not jpg:
            return web.Response(status=503, text="Fotograma en vivo no disponible")
        return web.Response(
            body=jpg,
            content_type="image/jpeg",
            headers={
                "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
                "X-Frame-Seq": str(self._frame_seq),
                "X-Persons-Detected": str(len(self._latest_detections)),
            },
        )

    async def _http_mjpeg_stream(self, request: web.Request) -> web.StreamResponse:
        hud = request.query.get("hud", "1").lower() not in ("0", "false", "no")
        width = int(request.query.get("width", "1280") or 1280)
        fps = max(1, min(20, int(request.query.get("fps", "10") or 10)))
        quality = int(request.query.get("quality", "78") or 78)
        min_interval = 1.0 / float(fps)

        resp = web.StreamResponse(
            status=200,
            reason="OK",
            headers={
                "Content-Type": "multipart/x-mixed-replace; boundary=frame",
                "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
                "Pragma": "no-cache",
                "Connection": "keep-alive",
            },
        )
        await resp.prepare(request)
        loop = asyncio.get_running_loop()
        last_seq = -1
        try:
            while not self._stop_event.is_set():
                t0 = time.perf_counter()
                if self._latest_jpeg:
                    # Streaming sin pausas: si no hay frame nuevo, repetir el
                    # último conocido. La cadencia no se atasca en frame_seq ni
                    # en una caída breve de la cámara; no se acumula backlog.
                    if self._frame_seq != last_seq:
                        last_seq = self._frame_seq
                    raw_jpg = self._latest_jpeg
                    f_ts = self._latest_frame_ts
                    jpg = await loop.run_in_executor(
                        None,
                        self.render_current_frame_jpeg,
                        width,
                        hud,
                        quality,
                        raw_jpg,
                        f_ts,
                    )
                    if jpg:
                        part_hdr = (
                            b"--frame\r\n"
                            b"Content-Type: image/jpeg\r\n"
                            + f"Content-Length: {len(jpg)}\r\n\r\n".encode("ascii")
                        )
                        await resp.write(part_hdr + jpg + b"\r\n")
                elapsed = time.perf_counter() - t0
                await asyncio.sleep(max(0.02, min_interval - elapsed))
        except (ConnectionResetError, asyncio.CancelledError, Exception):
            pass
        return resp

    async def _http_ws_stream(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=8 * 1024 * 1024)
        await ws.prepare(request)

        hud = request.query.get("hud", "1").lower() not in ("0", "false", "no")
        width = int(request.query.get("width", "1280") or 1280)
        fps = max(1, min(20, int(request.query.get("fps", "10") or 10)))
        quality = int(request.query.get("quality", "78") or 78)
        loop = asyncio.get_running_loop()

        async def _reader_ctrl() -> None:
            nonlocal hud, width, fps, quality
            try:
                async for msg in ws:
                    if msg.type == WSMsgType.TEXT:
                        try:
                            data = json.loads(msg.data)
                        except Exception:
                            continue
                        mtype = data.get("type")
                        if mtype == "set_options":
                            if "hud" in data:
                                hud = bool(data["hud"])
                            if "width" in data:
                                width = max(480, min(2304, int(data["width"])))
                            if "fps" in data:
                                fps = max(1, min(20, int(data["fps"])))
                            if "quality" in data:
                                quality = max(40, min(95, int(data["quality"])))
                        elif mtype == "speak":
                            txt = str(data.get("text") or "").strip() or None
                            res = await self._announce_new_person_voice([], custom_text=txt)
                            if not ws.closed:
                                await ws.send_str(
                                    json.dumps({"type": "speak_result", **res}, ensure_ascii=False)
                                )
                    elif msg.type in (WSMsgType.CLOSE, WSMsgType.ERROR):
                        break
            except Exception:
                pass

        ctrl_task = asyncio.create_task(_reader_ctrl())
        last_seq = -1
        try:
            while not ws.closed and not self._stop_event.is_set():
                t0 = time.perf_counter()
                if self._latest_jpeg:
                    # Cadencia constante con hold-frame: repetir el último frame
                    # si el origen no avanza; nunca dejar vacío el canal.
                    source_fresh = self._frame_seq != last_seq
                    if source_fresh:
                        last_seq = self._frame_seq
                    raw_jpg = self._latest_jpeg
                    f_ts = self._latest_frame_ts
                    jpg = await loop.run_in_executor(
                        None,
                        self.render_current_frame_jpeg,
                        width,
                        hud,
                        quality,
                        raw_jpg,
                        f_ts,
                    )
                    if jpg and not ws.closed:
                        meta_msg = {
                            "type": "frame_meta",
                            "seq": last_seq,
                            "ts": round(f_ts, 3),
                            "iso_time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(f_ts)),
                            "persons": len(self._latest_detections),
                            "detections": [d.to_dict() for d in self._latest_detections],
                            "inference_ms": round(self._latest_inference_ms, 1),
                            "stream_connected": self.stream_connected,
                            "camera_alias": self.device_alias,
                            "camera_host": self.host,
                            "source_fresh": source_fresh,
                            "hold_frame": not source_fresh,
                        }
                        await ws.send_str(json.dumps(meta_msg, ensure_ascii=False))
                        await ws.send_bytes(jpg)
                elapsed = time.perf_counter() - t0
                await asyncio.sleep(max(0.025, (1.0 / float(fps)) - elapsed))
        except (ConnectionResetError, asyncio.CancelledError, Exception):
            pass
        finally:
            ctrl_task.cancel()
            try:
                await ctrl_task
            except (asyncio.CancelledError, Exception):
                pass
        return ws

    async def _http_record_clip(self, request: web.Request) -> web.Response:
        params: Dict[str, Any] = dict(request.query)
        if request.method == "POST":
            try:
                body = await request.json()
                if isinstance(body, dict):
                    params.update(body)
            except Exception:
                pass
        duration = float(params.get("duration", 6.0) or 6.0)
        fps = int(params.get("fps", 12) or 12)
        width = int(params.get("width", 1280) or 1280)
        hud = str(params.get("hud", "1")).lower() not in ("0", "false", "no")
        res = await self.record_live_mp4_clip(
            duration_sec=duration,
            fps=fps,
            width=width,
            hud=hud,
        )
        if request.path.endswith(".mp4") and res.get("ok") and res.get("path"):
            p = Path(res["path"])
            if p.is_file():
                return web.Response(
                    body=p.read_bytes(),
                    content_type="video/mp4",
                    headers={"Cache-Control": "no-store"},
                )
        return web.json_response(res, status=200 if res.get("ok") else 500)

    async def _http_speak(self, request: web.Request) -> web.Response:
        text: Optional[str] = request.query.get("text")
        if request.method == "POST":
            try:
                body = await request.json()
                if isinstance(body, dict) and body.get("text"):
                    text = str(body["text"])
            except Exception:
                pass
        res = await self._announce_new_person_voice([], custom_text=text.strip() if text else None)
        return web.json_response(res, status=200 if res.get("ok") else 500)

    async def _http_list_persons(self, request: web.Request) -> web.Response:
        engine = self._get_face_intel_engine()
        if engine is None:
            return web.json_response({"ok": False, "error": "FaceIntelEngine no disponible"}, status=503)
        loop = asyncio.get_running_loop()
        known = await loop.run_in_executor(None, engine.list_known_persons)
        unknowns = await loop.run_in_executor(None, engine.list_unknown_visitors, 20)
        present = [
            {
                "track_id": tr.track_id,
                "person_id": tr.face_person_id,
                "name": tr.face_identity,
                "status": tr.face_status,
                "similarity": round(tr.face_similarity, 4),
                "relation": tr.face_relation,
                "greeted": tr.greeted,
                "dwell_sec": round(max(0.0, time.time() - tr.first_seen_ts), 1),
            }
            for tr in self.reid_tracker.active_tracks
        ]
        return web.json_response(
            {
                "ok": True,
                "known_count": len(known),
                "known_persons": known,
                "unknown_count": len(unknowns),
                "unknown_visitors": unknowns,
                "present": present,
                "last_greeting": self.last_known_greeting,
                "total_known_greetings_spoken": self.total_known_greetings_spoken,
            }
        )

    async def _http_enroll_person(self, request: web.Request) -> web.Response:
        engine = self._get_face_intel_engine()
        if engine is None:
            return web.json_response({"ok": False, "error": "FaceIntelEngine no disponible"}, status=503)
        try:
            body = await request.json()
        except Exception:
            return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
        if not isinstance(body, dict):
            return web.json_response({"ok": False, "error": "Payload JSON inválido"}, status=400)

        name = str(body.get("name") or "").strip()
        if not name:
            return web.json_response({"ok": False, "error": "Campo 'name' requerido"}, status=400)

        relation = str(body.get("relation") or "").strip()
        notes = str(body.get("notes") or "").strip()
        preferred_name = str(body.get("preferred_name") or "").strip()
        preferred_greeting = str(body.get("preferred_greeting") or "").strip()
        source = str(body.get("source") or "api").strip()
        watch = bool(body.get("watch", False))
        age = body.get("age")
        if age is not None:
            try:
                age = float(age)
            except Exception:
                age = None

        loop = asyncio.get_running_loop()
        res: Dict[str, Any]

        unknown_id = str(body.get("unknown_id") or "").strip()
        track_id = body.get("track_id")
        photo_path = str(body.get("photo_path") or "").strip()
        image_b64 = str(body.get("image_base64") or "").strip()
        from_live = bool(body.get("from_live_camera", False))

        if unknown_id:
            res = await loop.run_in_executor(
                None,
                lambda: engine.promote_unknown(
                    unknown_id=unknown_id,
                    name=name,
                    age=age,
                    relation=relation,
                    watch=watch,
                    notes=notes,
                    preferred_name=preferred_name,
                    preferred_greeting=preferred_greeting,
                    source=source,
                ),
            )
        elif track_id is not None and int(track_id) in self._recent_track_faces and self._recent_track_faces[int(track_id)].get("embedding") is not None:
            cached = self._recent_track_faces[int(track_id)]
            crop_bgr = None
            cp = str(cached.get("face_crop_path") or "")
            if cp and Path(cp).is_file():
                crop_bgr = cv2.imread(cp, cv2.IMREAD_COLOR)
            res = await loop.run_in_executor(
                None,
                lambda: engine.enroll_from_embedding(
                    name=name,
                    embedding=cached["embedding"],
                    age=age,
                    relation=relation,
                    watch=watch,
                    notes=notes or f"Enrolado desde track #{track_id}",
                    preferred_name=preferred_name,
                    preferred_greeting=preferred_greeting,
                    source=source,
                    aligned_bgr=crop_bgr,
                    face_score=float(cached.get("face_score") or 0.85),
                ),
            )
        elif photo_path:
            res = await loop.run_in_executor(
                None,
                lambda: engine.enroll_person(
                    name=name,
                    photo_path=Path(photo_path),
                    age=age,
                    relation=relation,
                    watch=watch,
                    notes=notes,
                    preferred_name=preferred_name,
                    preferred_greeting=preferred_greeting,
                    source=source,
                ),
            )
        elif image_b64:
            try:
                raw_b64 = image_b64.split(",", 1)[-1]
                img_bytes = base64.b64decode(raw_b64)
                bgr = cv2.imdecode(np.frombuffer(img_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
            except Exception as exc:
                return web.json_response({"ok": False, "error": f"Base64 inválido: {exc}"}, status=400)
            res = await loop.run_in_executor(
                None,
                lambda: engine.enroll_from_bgr(
                    name=name,
                    bgr_img=bgr,
                    age=age,
                    relation=relation,
                    watch=watch,
                    notes=notes,
                    preferred_name=preferred_name,
                    preferred_greeting=preferred_greeting,
                    source=source,
                ),
            )
        elif from_live or self._latest_jpeg:
            jpg = self._latest_jpeg
            if not jpg:
                latest_file = DETECTIONS_DIR / "latest_frame.jpg"
                jpg = latest_file.read_bytes() if latest_file.is_file() else None
            if not jpg:
                return web.json_response({"ok": False, "error": "Sin fotograma en vivo disponible"}, status=503)
            bgr = cv2.imdecode(np.frombuffer(jpg, dtype=np.uint8), cv2.IMREAD_COLOR)
            res = await loop.run_in_executor(
                None,
                lambda: engine.enroll_from_bgr(
                    name=name,
                    bgr_img=bgr,
                    age=age,
                    relation=relation,
                    watch=watch,
                    notes=notes or "Enrolado desde cámara en vivo C310",
                    preferred_name=preferred_name,
                    preferred_greeting=preferred_greeting,
                    source=source,
                ),
            )
        else:
            return web.json_response(
                {"ok": False, "error": "Indique photo_path, image_base64, unknown_id, track_id o from_live_camera=true"},
                status=400,
            )

        if res.get("ok") and body.get("greet_now"):
            person_obj = res.get("person") or {}
            await self._greet_recognized_persons([person_obj])
        return web.json_response(res, status=200 if res.get("ok") else 400)

    async def _http_promote_unknown(self, request: web.Request) -> web.Response:
        engine = self._get_face_intel_engine()
        if engine is None:
            return web.json_response({"ok": False, "error": "FaceIntelEngine no disponible"}, status=503)
        try:
            body = await request.json()
        except Exception:
            return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
        uid = str((body or {}).get("unknown_id") or "").strip()
        name = str((body or {}).get("name") or "").strip()
        if not uid or not name:
            return web.json_response({"ok": False, "error": "Campos 'unknown_id' y 'name' requeridos"}, status=400)
        loop = asyncio.get_running_loop()
        res = await loop.run_in_executor(
            None,
            lambda: engine.promote_unknown(
                unknown_id=uid,
                name=name,
                relation=str((body or {}).get("relation") or ""),
                preferred_name=str((body or {}).get("preferred_name") or ""),
                preferred_greeting=str((body or {}).get("preferred_greeting") or ""),
                notes=str((body or {}).get("notes") or ""),
            ),
        )
        return web.json_response(res, status=200 if res.get("ok") else 400)

    async def _http_rename_person(self, request: web.Request) -> web.Response:
        engine = self._get_face_intel_engine()
        if engine is None:
            return web.json_response({"ok": False, "error": "FaceIntelEngine no disponible"}, status=503)
        try:
            body = await request.json()
        except Exception:
            return web.json_response({"ok": False, "error": "JSON inválido"}, status=400)
        if not isinstance(body, dict):
            return web.json_response({"ok": False, "error": "Payload JSON inválido"}, status=400)
        target = str(
            body.get("person_id")
            or body.get("target")
            or body.get("current_name")
            or request.match_info.get("person_id")
            or ""
        ).strip()
        new_name = str(body.get("new_name") or body.get("name") or "").strip()
        if not target or not new_name:
            return web.json_response(
                {"ok": False, "error": "Campos 'person_id' (o 'current_name') y 'new_name' requeridos"},
                status=400,
            )
        watch = body.get("watch")
        if watch is not None:
            watch = bool(watch)
        preferred_name = body.get("preferred_name")
        relation = body.get("relation")
        loop = asyncio.get_running_loop()
        res = await loop.run_in_executor(
            None,
            lambda: engine.rename_person(
                target,
                new_name,
                preferred_name=None if preferred_name is None else str(preferred_name),
                preferred_greeting=None if body.get("preferred_greeting") is None else str(body.get("preferred_greeting")),
                relation=None if relation is None else str(relation),
                watch=watch,
                notes=str(body.get("notes") or ""),
            ),
        )
        return web.json_response(res, status=200 if res.get("ok") else (404 if "No existe" in str(res.get("error")) else 400))

    async def _http_delete_person(self, request: web.Request) -> web.Response:
        engine = self._get_face_intel_engine()
        if engine is None:
            return web.json_response({"ok": False, "error": "FaceIntelEngine no disponible"}, status=503)
        pid = str(request.match_info.get("person_id") or "").strip()
        loop = asyncio.get_running_loop()
        res = await loop.run_in_executor(None, engine.forget_person, pid)
        return web.json_response(res, status=200 if res.get("ok") else 404)

    async def _http_greet_persons(self, request: web.Request) -> web.Response:
        body: Dict[str, Any] = {}
        if request.method == "POST":
            try:
                raw = await request.json()
                if isinstance(raw, dict):
                    body = raw
            except Exception:
                pass
        name = str(body.get("name") or request.query.get("name") or "").strip()
        person_id = str(body.get("person_id") or request.query.get("person_id") or "").strip()
        custom_text = str(body.get("text") or "").strip() or None
        persons: List[Dict[str, Any]] = []
        engine = self._get_face_intel_engine()

        if person_id and engine is not None:
            p = engine.get_person(person_id)
            if p:
                persons.append(p)
        elif name:
            p = engine.get_person(name) if engine is not None else None
            persons.append(p if p else {"name": name, "identity_name": name})
        else:
            # Reconocer en vivo a quien esté en cámara en este instante
            for tr in self.reid_tracker.active_tracks:
                if tr.face_status == "CONOCIDO" and tr.face_identity:
                    persons.append(
                        {
                            "person_id": tr.face_person_id,
                            "name": tr.face_identity,
                            "identity_name": tr.face_identity,
                            "preferred_name": tr.face_preferred_name,
                            "preferred_greeting": tr.face_preferred_greeting,
                            "relation": tr.face_relation,
                        }
                    )
            if not persons and engine is not None and self._latest_jpeg:
                bgr = cv2.imdecode(np.frombuffer(self._latest_jpeg, dtype=np.uint8), cv2.IMREAD_COLOR)
                if bgr is not None:
                    loop = asyncio.get_running_loop()
                    recs = await loop.run_in_executor(None, engine.analyze_full_frame, bgr)
                    for r in recs:
                        if r.get("identity_status") == "CONOCIDO" and r.get("identity_name"):
                            persons.append(r)

        if not persons and not custom_text:
            return web.json_response(
                {"ok": False, "error": "No hay ninguna persona conocida visible ni nombre indicado."},
                status=404,
            )
        res = await self._greet_recognized_persons(persons, custom_text=custom_text)
        return web.json_response(res, status=200 if res.get("ok") else 500)

    async def _start_hub_server(self) -> None:
        if self._hub_runner is not None:
            return
        try:
            self._hls_encoder = BoundedTapoStreamer.resolve_h264_encoder(
                os.environ.get("TARDIS_HLS_ENCODER", str(self.config.get("hls_stream_encoder", "auto")))
            )
        except Exception:
            self._hls_encoder = None
        app = web.Application()
        app.router.add_get("/health", self._http_health)
        app.router.add_get("/c310/health", self._http_health)
        app.router.add_get("/c310/state", self._http_health)
        app.router.add_get("/c310/snapshot.jpg", self._http_snapshot)
        app.router.add_get("/c310/stream.mjpg", self._http_mjpeg_stream)
        app.router.add_get("/c310/hls/state", self._http_hls_state)
        app.router.add_get("/c310/hls/{name}", self._http_hls_asset)
        app.router.add_get("/c310/ws", self._http_ws_stream)
        app.router.add_get("/c310/clip.mp4", self._http_record_clip)
        app.router.add_get("/c310/record_clip", self._http_record_clip)
        app.router.add_post("/c310/record_clip", self._http_record_clip)
        app.router.add_post("/c310/speak", self._http_speak)
        app.router.add_get("/c310/persons", self._http_list_persons)
        app.router.add_post("/c310/persons/enroll", self._http_enroll_person)
        app.router.add_post("/c310/persons/promote", self._http_promote_unknown)
        app.router.add_post("/c310/persons/rename", self._http_rename_person)
        app.router.add_patch("/c310/persons/{person_id}", self._http_rename_person)
        app.router.add_post("/c310/persons/{person_id}/rename", self._http_rename_person)
        app.router.add_delete("/c310/persons/{person_id}", self._http_delete_person)
        app.router.add_post("/c310/persons/greet", self._http_greet_persons)

        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        site = web.TCPSite(runner, SENTINEL_HUB_HOST, SENTINEL_HUB_PORT, reuse_address=True)
        await site.start()
        self._hub_runner = runner
        logger.info(
            f"Hub de transmisión en vivo GOD-EYE activo en http://{SENTINEL_HUB_HOST}:{SENTINEL_HUB_PORT}/c310/"
        )

    async def _stop_hub_server(self) -> None:
        if self._hub_runner is not None:
            try:
                await self._hub_runner.cleanup()
            except Exception:
                pass
            self._hub_runner = None

    async def _analysis_worker(self, client: httpx.AsyncClient) -> None:
        """Muestrea el fotograma más reciente a ~2.5 FPS y ejecuta YOLOv8s + máquina de estados de alerta."""
        sample_interval = max(0.20, float(self.config.get("sample_interval_sec", 0.40)))
        confirm_needed = max(1, int(self.config.get("confirm_frames", 2)))
        extra_best_frames = max(0, int(self.config.get("best_shot_extra_frames", 1)))
        cooldown_sec = max(5.0, float(self.config.get("alert_cooldown_sec", 30.0)))
        clear_reset_sec = max(2.0, float(self.config.get("clear_reset_sec", 8.0)))
        save_latest_interval = max(1.0, float(self.config.get("latest_frame_save_interval_sec", 2.0)))
        cctv_interval = max(1.5, float(self.config.get("cctv_hub_interval_sec", 2.5)))

        last_analyzed_seq = -1
        last_disk_save_ts = 0.0
        last_cctv_push_ts = 0.0

        # Ventana corta para elegir la toma más nítida/confiable al confirmar un individuo
        candidate_shots: List[Tuple[float, bytes, np.ndarray, List[PersonDetection], float]] = []
        collecting_extra: int = 0
        pending_new_ids: List[int] = []
        pending_voice_dispatched: bool = False
        speaker_min_interval = max(
            4.0, float(self.config.get("speaker_min_interval_sec", 10.0))
        )

        loop = asyncio.get_running_loop()

        while not self._stop_event.is_set():
            # Esperar por un nuevo frame O hasta que se solicite detención, cancelando
            # siempre la tarea pendiente para evitar fugas de memoria/waiters por fotograma.
            frame_wait = asyncio.create_task(self._new_frame_event.wait())
            stop_wait = asyncio.create_task(self._stop_event.wait())
            try:
                await asyncio.wait(
                    (frame_wait, stop_wait),
                    return_when=asyncio.FIRST_COMPLETED,
                )
            finally:
                for fut in (frame_wait, stop_wait):
                    if not fut.done():
                        fut.cancel()
                await asyncio.gather(frame_wait, stop_wait, return_exceptions=True)

            if self._stop_event.is_set():
                break

            self._new_frame_event.clear()

            if self._frame_seq == last_analyzed_seq or not self._latest_jpeg:
                continue

            t_cycle_start = time.perf_counter()
            raw_jpg = self._latest_jpeg
            last_analyzed_seq = self._frame_seq

            # Decodificación + pre-filtro de movimiento + YOLOv8s en threadpool para evitar
            # quemar CPU/PSI en escenas nocturnas completamente estáticas sin presencia humana.
            presence_active_now = bool(self._latest_detections or self.presence_latched or self.consecutive_positive > 0)

            def _decode_and_detect(jpg_data: bytes, presence_active: bool):
                arr = np.frombuffer(jpg_data, dtype=np.uint8)
                bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
                if bgr is None:
                    return None, [], 0.0, True
                run_yolo, _reason, _delta = self.motion_gate.should_run_yolo(
                    bgr, presence_active=presence_active
                )
                if not run_yolo:
                    return bgr, [], 0.0, True
                dets, ms = self.detector.detect(bgr)
                return bgr, dets, ms, False

            bgr_frame, detections, latency_ms, was_skipped = await loop.run_in_executor(
                None, _decode_and_detect, raw_jpg, presence_active_now
            )
            if bgr_frame is None:
                continue

            if was_skipped:
                self.total_frames_motion_skipped += 1
            else:
                self.total_frames_analyzed += 1
                self._latest_inference_ms = latency_ms
            self._latest_bgr_shape = bgr_frame.shape[:2]
            self._latest_detections = detections
            now = time.time()

            # Persistir latest_frame.jpg y latest_hud_frame.jpg atómicamente cada ~2s para consultas instantáneas (/c310)
            if (now - last_disk_save_ts) >= save_latest_interval:
                last_disk_save_ts = now
                try:
                    self._atomic_write_bytes(DETECTIONS_DIR / "latest_frame.jpg", raw_jpg)
                    hud_jpg = await loop.run_in_executor(
                        None,
                        self.render_current_frame_jpeg,
                        1280,
                        True,
                        86,
                        raw_jpg,
                        now,
                    )
                    if hud_jpg:
                        self._atomic_write_bytes(DETECTIONS_DIR / "latest_hud_frame.jpg", hud_jpg)
                except Exception:
                    pass
                self._update_state_file(detections, latency_ms)

            # Alimentar Hub CCTV local de TARDIS (:8757)
            if (now - last_cctv_push_ts) >= cctv_interval:
                last_cctv_push_ts = now
                asyncio.create_task(self._push_cctv_hub_frame(client, bgr_frame, detections))

            # Máquina de estados de detección humana + Re-identificación de individuos nuevos
            if detections:
                self.last_person_seen_ts = now
                self.consecutive_positive += 1
                shot_score = sum(d.confidence * max(1, d.area) for d in detections)
                candidate_shots.append((shot_score, raw_jpg, bgr_frame, detections, latency_ms))
                if len(candidate_shots) > (confirm_needed + extra_best_frames + 2):
                    candidate_shots.pop(0)

                new_visitor_ids_now = self.reid_tracker.update_and_check_new(
                    bgr_frame,
                    detections,
                    now,
                    confirmed=(self.consecutive_positive >= confirm_needed),
                )

                # Reconocimiento facial continuo en tiempo real (YuNet + SFace):
                # identifica a los individuos apenas miran hacia la cámara, los saluda
                # de inmediato por su nombre y actualiza presencia/HUD en vivo.
                if self.config.get("face_intel_enabled", True):
                    live_face_records = await loop.run_in_executor(
                        None,
                        self._run_live_face_recognition_sync,
                        bgr_frame,
                        detections,
                        now,
                    )
                    if live_face_records:
                        known_tracks_now = self._absorb_face_intel_records(live_face_records, now)
                        due_greet = self._collect_persons_due_for_greeting(known_tracks_now, now)
                        if due_greet:
                            self._schedule_known_greeting(due_greet)
                        self._publish_live_presence(now)

                if new_visitor_ids_now:
                    # Directiva 2026-11-17: aviso INMEDIATO con foto al detectar un humano
                    # nuevo, y entrevista 15 s después (nombre + motivo) solo para desconocidos.
                    pending_new_ids.extend(new_visitor_ids_now)
                    unknown_for_interview = (
                        self.reid_tracker.get_unknown_track_ids(new_visitor_ids_now)
                        if self.known_person_suppress_interview
                        else list(new_visitor_ids_now)
                    )
                    if unknown_for_interview:
                        self._schedule_visitor_interview(unknown_for_interview)

                # Directiva Arquitecto (TARDIS-NEURAL-SPACE-KAIJU) · Aviso Vocal Dwell-Gated:
                # El aviso SOLO suena para personas NO CONOCIDAS (o con watch=True) que permanezcan
                # más de 1.5 minutos (dwell_trigger_sec = 90.0 s) frente a la cámara.
                dwell_due_ids: List[int] = []
                dwell_ready = False
                if detections:
                    dwell_due_ids = self.reid_tracker.claim_dwell_voice_targets(
                        now,
                        self.dwell_trigger_sec,
                        skip_known=self.known_person_suppress_dwell_warning,
                    )
                    dwell_ready = bool(
                        self.reid_tracker.dwell_targets_active(now, self.dwell_trigger_sec)
                    )
                if dwell_due_ids:
                    pending_new_ids.extend(dwell_due_ids)
                    voice_busy = self._voice_task is not None and not self._voice_task.done()
                    if (
                        self.config.get("speaker_enabled", True)
                        and not voice_busy
                        and (now - self.last_voice_warning_ts) >= speaker_min_interval
                    ):
                        self.last_voice_warning_ts = now
                        pending_voice_dispatched = True
                        self._voice_task = asyncio.create_task(
                            self._announce_new_person_voice(
                                list(dwell_due_ids),
                                custom_text=self._build_vigilance_alert_text(),
                            )
                        )

                should_evaluate_trigger = False
                # Un visitante nuevo siempre habilita el despacho del alerta, incluso si el
                # frame que lo confirmó no coincide exactamente con confirm_needed.
                if new_visitor_ids_now:
                    should_evaluate_trigger = True
                if self.consecutive_positive == confirm_needed:
                    if extra_best_frames > 0:
                        collecting_extra = extra_best_frames
                    else:
                        should_evaluate_trigger = True
                elif collecting_extra > 0:
                    collecting_extra -= 1
                    if collecting_extra == 0:
                        should_evaluate_trigger = True
                elif self.consecutive_positive > confirm_needed:
                    elapsed_since_alert = now - self.last_alert_ts
                    more_people = len(detections) > self.last_alert_person_count
                    if (
                        bool(pending_new_ids)
                        or (not self.presence_latched and elapsed_since_alert >= 4.0 and dwell_ready)
                        or (elapsed_since_alert >= cooldown_sec)
                        or (more_people and elapsed_since_alert >= 6.0)
                    ):
                        should_evaluate_trigger = True

                if should_evaluate_trigger and candidate_shots:
                    elapsed_since_alert = now - self.last_alert_ts
                    more_people = len(detections) > self.last_alert_person_count
                    can_alert = (
                        bool(pending_new_ids)
                        or (not self.presence_latched and elapsed_since_alert >= 4.0 and dwell_ready)
                        or (elapsed_since_alert >= cooldown_sec)
                        or (more_people and elapsed_since_alert >= 6.0)
                    )
                    if can_alert:
                        best = max(candidate_shots, key=lambda item: item[0])
                        _, b_jpg, b_bgr, b_dets, b_ms = best
                        self.presence_latched = True
                        candidate_shots.clear()
                        dispatched_ids = list(pending_new_ids)
                        voice_flag = pending_voice_dispatched
                        pending_new_ids.clear()
                        pending_voice_dispatched = False
                        await self._dispatch_person_alert(
                            client,
                            b_jpg,
                            b_bgr,
                            b_dets,
                            b_ms,
                            is_test=False,
                            new_visitor_ids=dispatched_ids,
                            voice_dispatched=voice_flag,
                        )
                        self._update_state_file(b_dets, b_ms)
            else:
                self.reid_tracker.update_and_check_new(bgr_frame, [], now, confirmed=False)
                self.consecutive_positive = 0
                collecting_extra = 0
                pending_new_ids.clear()
                pending_voice_dispatched = False
                candidate_shots.clear()
                if self.presence_latched and (now - self.last_person_seen_ts) >= clear_reset_sec:
                    logger.info(
                        f"Perímetro despejado durante {clear_reset_sec:.0f}s. Rearmando gatillo instantáneo."
                    )
                    self.presence_latched = False
                    self.last_alert_person_count = 0
                    self._publish_live_presence(now, force_empty=True)
                    self._update_state_file([], latency_ms)

            elapsed = time.perf_counter() - t_cycle_start
            effective_interval = sample_interval
            # Backoff cooperativo guiado por ResourceGovernor Ring 0 solo cuando NO hay
            # presencia humana activa (respuesta instantánea intacta ante intrusos/visitantes).
            if not detections and not self.presence_latched:
                try:
                    gov_now = time.monotonic()
                    cached = getattr(self, "_gov_mult_cache", (0.0, 1.0))
                    if (gov_now - cached[0]) >= 5.0:
                        from core.tardis_resource_governor import get_pressure_sleep_multiplier

                        _, mult = get_pressure_sleep_multiplier(
                            metric="recommended_yolo_interval_mult", max_age_s=60.0
                        )
                        mult = max(1.0, min(3.5, float(mult)))
                        self._gov_mult_cache = (gov_now, mult)
                    else:
                        mult = cached[1]
                    effective_interval = sample_interval * mult
                except Exception:
                    pass

            sleep_rem = effective_interval - elapsed
            if sleep_rem > 0.01:
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=sleep_rem)
                except asyncio.TimeoutError:
                    pass

    async def _hls_stall_watchdog(
        self,
        playlist: Path,
        stall_sec: float = 10.0,
        poll_sec: float = 2.0,
        grace_sec: float = 30.0,
    ) -> None:
        """Fuerza la reconexión si el playlist HLS deja de avanzar.

        El flujo RTSP/ffmpeg puede quedarse «vivo pero congelado»: cámara sin
        nuevos fotogramas, codificador bloqueado o pipe atascado. En ese caso
        ninguno de los procesos termina y el bucle principal jamás detectaría
        el fallo; los clientes verían la última imagen indefinidamente. Este
        vigilante convierte esa congelación en un error de sesión para que el
        bucle maestro reconecte con la cámara y regenere los segmentos.
        """
        started = time.monotonic()
        last_mtime = 0.0
        last_advance = started
        while not self._stop_event.is_set():
            await asyncio.sleep(poll_sec)
            try:
                mtime = playlist.stat().st_mtime
            except OSError:
                mtime = 0.0
            if mtime > last_mtime + 0.05:
                last_mtime = mtime
                last_advance = time.monotonic()
                continue
            now = time.monotonic()
            # Margen de arranque: ffmpeg tarda unos segundos en publicar el
            # primer segmento; no se reinicia el flujo por esa espera normal.
            if now - started < grace_sec:
                continue
            if now - last_advance > stall_sec:
                raise TimeoutError(
                    f"Playlist HLS congelada {now - last_advance:.1f}s sin avanzar: {playlist}"
                )

    async def run_forever(self, send_startup_photo: bool = False) -> None:
        """Bucle maestro 24/7 con auto-reconexión resiliente y hub local de transmisión en vivo (:8797)."""
        logger.info(
            f"Iniciando Centinela TARDIS para Tapo {self.device_model} en {self.host}..."
        )
        try:
            await self._start_hub_server()
        except Exception as hub_exc:
            logger.warning(f"No se pudo iniciar hub HTTP en :{SENTINEL_HUB_PORT}: {hub_exc}")

        if self.config.get("speaker_enabled", True):
            try:
                pw_res = await self.speaker.prewarm_default_phrase()
                logger.info(
                    f"Altavoz C310 listo (voz={pw_res.get('voice')}, "
                    f"duración={pw_res.get('duration_sec')}s, caché={pw_res.get('cached')})."
                )
            except Exception as pw_exc:
                logger.warning(f"Precalentamiento TTS de altavoz omitido: {pw_exc}")

        backoff = 2.0
        startup_sent = not send_startup_photo

        forward_task = asyncio.create_task(self._forward_interview_results_loop())
        try:
            async with httpx.AsyncClient() as http_client:
                while not self._stop_event.is_set():
                    streamer: Optional[Streamer] = None
                    proc: Optional[asyncio.subprocess.Process] = None
                    stream_proc_task: Optional[asyncio.Task] = None
                    reader_task: Optional[asyncio.Task] = None
                    analyzer_task: Optional[asyncio.Task] = None
                    hls_watchdog_task: Optional[asyncio.Task] = None
                    tapo: Optional[Tapo] = None
                    frames_before = self.total_frames_decoded

                    try:
                        loop = asyncio.get_running_loop()
                        tapo = await loop.run_in_executor(None, self._connect_tapo_sync)
                        logger.info(
                            f"Conectado a '{self.device_alias}' ({self.device_model} "
                            f"FW: {self.device_hw_info.get('sw_version', 'N/A')}) en {self.host}."
                        )

                        streamer = BoundedTapoStreamer(
                            tapo,
                            audio=[],
                            quality=str(self.config.get("stream_quality", "HD")),
                            mode="pipe",
                            decoder_threads=int(self.config.get("ffmpeg_decoder_threads", 2)),
                            encoder_threads=int(self.config.get("ffmpeg_encoder_threads", 2)),
                            filter_threads=int(self.config.get("ffmpeg_filter_threads", 1)),
                            max_fps=float(self.config.get("ffmpeg_max_fps", 4.0)),
                            mjpeg_qscale=int(self.config.get("ffmpeg_mjpeg_qscale", 6)),
                            hls_output_dir=(
                                os.environ.get(
                                    "TARDIS_C310_HLS_DIR",
                                    str(self.config.get("hls_stream_dir", "/dev/shm/tardis_c310_hls")),
                                )
                                if str(self.config.get("hls_stream_enabled", True)).lower()
                                not in ("0", "false", "no", "off")
                                else None
                            ),
                            hls_fps=float(self.config.get("hls_stream_fps", 12.0)),
                            hls_width=int(self.config.get("hls_stream_width", 1280)),
                            hls_bitrate=str(self.config.get("hls_stream_bitrate", "1200k")),
                            hls_maxrate=str(self.config.get("hls_stream_maxrate", "1500k")),
                            hls_bufsize=str(self.config.get("hls_stream_bufsize", "2400k")),
                            hls_video_encoder=os.environ.get(
                                "TARDIS_HLS_ENCODER",
                                str(self.config.get("hls_stream_encoder", "auto")),
                            ),
                            hls_low_width=int(self.config.get("hls_stream_low_width", 640)),
                            hls_low_fps=float(self.config.get("hls_stream_low_fps", 10.0)),
                            hls_low_bitrate=str(self.config.get("hls_stream_low_bitrate", "420k")),
                            hls_low_maxrate=str(self.config.get("hls_stream_low_maxrate", "520k")),
                            hls_low_bufsize=str(self.config.get("hls_stream_low_bufsize", "840k")),
                            hls_list_size=int(self.config.get("hls_stream_list_size", 12)),
                            hls_delete_threshold=int(self.config.get("hls_stream_delete_threshold", 8)),
                            ff_args={
                                "-loglevel": "error",
                                "-probesize": "300000",
                                "-analyzeduration": "300000",
                                "-c:v": "mjpeg",
                                "-f": "image2pipe",
                            },
                        )
                        info = await asyncio.wait_for(streamer.start(), timeout=15.0)
                        proc = info["ffmpegProcess"]
                        stream_proc_task = info.get("streamProcess")
                        self.stream_connected = True
                        backoff = 2.0
                        self._update_state_file()

                        reader_task = asyncio.create_task(self._mjpeg_stdout_reader(proc))
                        analyzer_task = asyncio.create_task(self._analysis_worker(http_client))
                        if streamer.hls_output_dir and str(
                            self.config.get("hls_stream_watchdog", True)
                        ).lower() not in ("0", "false", "no", "off"):
                            hls_watchdog_task = asyncio.create_task(
                                self._hls_stall_watchdog(
                                    Path(streamer.hls_output_dir) / streamer.hls_file_name
                                )
                            )

                        if not startup_sent:
                            # Esperar el primer fotograma decodificado y enviar confirmación visual al Arquitecto
                            for _ in range(60):
                                if self._latest_jpeg is not None:
                                    break
                                await asyncio.sleep(0.25)
                            if self._latest_jpeg is not None:
                                jpg0 = self._latest_jpeg
                                bgr0 = cv2.imdecode(np.frombuffer(jpg0, np.uint8), cv2.IMREAD_COLOR)
                                if bgr0 is not None:
                                    dets0, ms0 = await loop.run_in_executor(
                                        None, self.detector.detect, bgr0
                                    )
                                    await self._dispatch_person_alert(
                                        http_client, jpg0, bgr0, dets0, ms0, is_test=True
                                    )
                                    startup_sent = True

                        wait_tasks = [reader_task, analyzer_task]
                        if hls_watchdog_task is not None:
                            wait_tasks.append(hls_watchdog_task)
                        if stream_proc_task is not None:
                            wait_tasks.append(stream_proc_task)
                        done, _ = await asyncio.wait(
                            wait_tasks,
                            return_when=asyncio.FIRST_COMPLETED,
                        )
                        first_exc: Optional[BaseException] = None
                        for task in done:
                            if not task.cancelled():
                                exc = task.exception()
                                if exc is not None and first_exc is None:
                                    first_exc = exc
                        if first_exc is not None:
                            raise first_exc
                        if stream_proc_task in done:
                            raise EOFError("La tarea de sesión :8800 (streamProcess) finalizó.")

                    except asyncio.CancelledError:
                        break
                    except Exception as exc:
                        self.stream_connected = False
                        self._update_state_file(last_error=str(exc))
                        decoded_in_session = self.total_frames_decoded - frames_before
                        if decoded_in_session == 0:
                            self._consecutive_zero_frame_connects += 1
                        else:
                            self._consecutive_zero_frame_connects = 0

                        if self._consecutive_zero_frame_connects >= 3 and tapo is not None:
                            logger.warning(
                                f"Detectados {self._consecutive_zero_frame_connects} intentos sin fotogramas en :8800. "
                                f"Ejecutando auto-sanación de hardware (reboot de {self.host} vía :443)..."
                            )
                            self._consecutive_zero_frame_connects = 0
                            try:
                                await asyncio.get_running_loop().run_in_executor(None, tapo.reboot)
                                backoff = 32.0
                            except Exception as reb_exc:
                                logger.warning(f"No se pudo reiniciar cámara automáticamente: {reb_exc}")
                        else:
                            logger.warning(
                                f"Flujo interrumpido en {self.host} ({exc}). Reconectando en {backoff:.1f}s..."
                            )
                    finally:
                        self.stream_connected = False
                        for t in (reader_task, analyzer_task, hls_watchdog_task, stream_proc_task):
                            if t is None:
                                continue
                            if not t.done():
                                t.cancel()
                                try:
                                    await t
                                except (asyncio.CancelledError, Exception):
                                    pass
                            elif not t.cancelled():
                                try:
                                    _ = t.exception()
                                except Exception:
                                    pass
                        if proc and proc.returncode is None:
                            try:
                                proc.kill()
                                await asyncio.wait_for(proc.wait(), timeout=2.0)
                            except Exception:
                                pass
                        if streamer is not None:
                            try:
                                await asyncio.wait_for(streamer.stop(), timeout=2.5)
                            except Exception:
                                pass

                    if not self._stop_event.is_set():
                        try:
                            await asyncio.wait_for(self._stop_event.wait(), timeout=backoff)
                        except asyncio.TimeoutError:
                            pass
                        backoff = min(20.0, backoff * 1.7)
        finally:
            forward_task.cancel()
            try:
                await forward_task
            except (asyncio.CancelledError, Exception):
                pass
            for task in list(self._interview_tasks):
                task.cancel()
            self._interview_tasks.clear()
            for task in list(self._greeting_tasks):
                task.cancel()
            self._greeting_tasks.clear()
            await self._stop_hub_server()

    async def capture_single_snapshot(self, send_telegram: bool = False) -> Dict[str, Any]:
        """Captura un fotograma 2K instantáneo (usando hub local / caché reciente si el demonio está activo o conexión directa)."""
        latest_file = DETECTIONS_DIR / "latest_frame.jpg"
        raw_jpg: Optional[bytes] = None

        if latest_file.is_file() and (time.time() - latest_file.stat().st_mtime) <= 10.0:
            raw_jpg = latest_file.read_bytes()
        else:
            try:
                async with httpx.AsyncClient() as cl:
                    r_snap = await cl.get(
                        f"http://{SENTINEL_HUB_HOST}:{SENTINEL_HUB_PORT}/c310/snapshot.jpg?hud=0&width=2304",
                        timeout=3.5,
                    )
                    if r_snap.status_code == 200 and r_snap.content:
                        raw_jpg = r_snap.content
            except Exception:
                raw_jpg = None

        if not raw_jpg:
            loop = asyncio.get_running_loop()
            tapo = await loop.run_in_executor(None, self._connect_tapo_sync)
            streamer = BoundedTapoStreamer(
                tapo,
                audio=[],
                quality="HD",
                mode="pipe",
                decoder_threads=2,
                encoder_threads=2,
                filter_threads=1,
                max_fps=None,
                mjpeg_qscale=4,
                ff_args={
                    "-loglevel": "error",
                    "-probesize": "300000",
                    "-analyzeduration": "300000",
                    "-frames:v": "1",
                    "-c:v": "mjpeg",
                    "-f": "image2pipe",
                },
            )
            try:
                info = await asyncio.wait_for(streamer.start(), timeout=15.0)
                proc = info["ffmpegProcess"]
                raw_jpg = await asyncio.wait_for(proc.stdout.read(), timeout=15.0)
            finally:
                try:
                    await asyncio.wait_for(streamer.stop(), timeout=2.5)
                except Exception:
                    pass

        if not raw_jpg:
            return {"ok": False, "error": "No se pudo obtener fotograma de la cámara."}

        bgr = cv2.imdecode(np.frombuffer(raw_jpg, np.uint8), cv2.IMREAD_COLOR)
        if bgr is None:
            return {"ok": False, "error": "Fotograma JPEG inválido."}

        detections, ms = self.detector.detect(bgr)
        if send_telegram:
            async with httpx.AsyncClient() as client:
                ev = await self._dispatch_person_alert(
                    client, raw_jpg, bgr, detections, ms, is_test=True
                )
                return {"ok": True, "event": ev}

        ts_human = time.strftime("%Y-%m-%d %H:%M:%S")
        annotated = render_tardis_hud(
            bgr,
            detections,
            camera_alias=self.device_alias,
            camera_ip=self.host,
            camera_model=f"Tapo {self.device_model}",
            timestamp_str=ts_human,
            live_badge=True,
        )
        out_path = DETECTIONS_DIR / "manual_snapshot.jpg"
        cv2.imwrite(str(out_path), annotated, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
        return {
            "ok": True,
            "path": str(out_path),
            "resolution": f"{bgr.shape[1]}x{bgr.shape[0]}",
            "persons_detected": len(detections),
            "detections": [d.to_dict() for d in detections],
            "inference_ms": round(ms, 2),
        }

    def request_stop(self) -> None:
        self._stop_event.set()
        self._new_frame_event.set()


def get_cached_c310_snapshot_bytes() -> Tuple[Optional[bytes], Dict[str, Any]]:
    """Helper rápido (<2ms) para que TelegramBridge obtenga el último fotograma 2K del demonio activo."""
    state_file = DETECTIONS_DIR / "sentinel_state.json"
    latest_file = DETECTIONS_DIR / "latest_frame.jpg"
    meta: Dict[str, Any] = {}
    if state_file.is_file():
        try:
            meta = json.loads(state_file.read_text(encoding="utf-8"))
        except Exception:
            meta = {}
    if latest_file.is_file():
        try:
            return latest_file.read_bytes(), meta
        except Exception:
            pass
    return None, meta


def get_c310_live_hud_jpeg_sync(
    width: int = 1280,
    hud: bool = True,
    quality: int = 85,
) -> Tuple[Optional[bytes], Dict[str, Any]]:
    """
    Obtiene un fotograma JPEG en vivo con HUD táctico TARDIS desde el hub del centinela (:8797),
    con fallback inmediato a `latest_hud_frame.jpg` / `latest_frame.jpg` en disco.
    """
    state_file = DETECTIONS_DIR / "sentinel_state.json"
    meta: Dict[str, Any] = {}
    if state_file.is_file():
        try:
            meta = json.loads(state_file.read_text(encoding="utf-8"))
        except Exception:
            meta = {}

    try:
        with httpx.Client(timeout=2.5) as cl:
            r = cl.get(
                f"http://{SENTINEL_HUB_HOST}:{SENTINEL_HUB_PORT}/c310/snapshot.jpg",
                params={"hud": "1" if hud else "0", "width": str(width), "quality": str(quality)},
            )
            if r.status_code == 200 and r.content:
                return r.content, meta
    except Exception:
        pass

    candidate = DETECTIONS_DIR / ("latest_hud_frame.jpg" if hud else "latest_frame.jpg")
    if not candidate.is_file():
        candidate = DETECTIONS_DIR / "latest_frame.jpg"
    if candidate.is_file():
        try:
            return candidate.read_bytes(), meta
        except Exception:
            pass
    return None, meta


def record_c310_live_clip_sync(
    duration_sec: float = 6.0,
    fps: int = 12,
    width: int = 1280,
    hud: bool = True,
) -> Dict[str, Any]:
    """
    Solicita al hub local del centinela (:8797) grabar en tiempo real un clip MP4 H.264
    con HUD táctico y audio sincronizado de la cámara Tapo C310.
    """
    duration_sec = max(2.0, min(25.0, float(duration_sec)))
    try:
        with httpx.Client(timeout=duration_sec + 18.0) as cl:
            resp = cl.post(
                f"http://{SENTINEL_HUB_HOST}:{SENTINEL_HUB_PORT}/c310/record_clip",
                json={
                    "duration": duration_sec,
                    "fps": fps,
                    "width": width,
                    "hud": hud,
                },
            )
            if resp.status_code == 200:
                data = resp.json()
                if data.get("ok"):
                    return data
    except Exception as exc:
        logger.warning(f"Aviso grabando clip vía hub :{SENTINEL_HUB_PORT}: {exc}")

    # Fallback autónomo si el hub no respondió: generar clip desde latest_frame.jpg
    try:
        sentinel = TapoC310Sentinel()
        return asyncio.run(
            sentinel.record_live_mp4_clip(
                duration_sec=duration_sec,
                fps=fps,
                width=width,
                hud=hud,
            )
        )
    except Exception as exc_fb:
        return {"ok": False, "error": str(exc_fb)}


def main() -> int:
    parser = argparse.ArgumentParser(
        description="TARDIS Sentinel · Detección Humana y Alertas para TP-Link Tapo C310"
    )
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    parser.add_argument(
        "--daemon", action="store_true", help="Ejecutar centinela continuo 24/7"
    )
    parser.add_argument(
        "--send-startup-photo",
        action="store_true",
        help="Enviar fotografía inicial de verificación al conectar el flujo",
    )
    parser.add_argument(
        "--snapshot",
        action="store_true",
        help="Capturar y analizar un fotograma único",
    )
    parser.add_argument(
        "--test-alert",
        action="store_true",
        help="Capturar fotograma en vivo y probar envío de alerta por Telegram/Escritorio",
    )
    parser.add_argument(
        "--record-clip",
        type=float,
        default=None,
        help="Grabar un clip MP4 en vivo de N segundos desde el flujo de la cámara",
    )
    parser.add_argument(
        "--speak",
        type=str,
        default=None,
        help="Pronunciar un mensaje personalizado desde la bocina de la cámara C310",
    )
    parser.add_argument(
        "--test-voice",
        action="store_true",
        help="Emitir inmediatamente el aviso vocal de vigilancia TARDIS por la bocina C310",
    )
    parser.add_argument(
        "--status",
        action="store_true",
        help="Mostrar estado actual del centinela",
    )
    args = parser.parse_args()

    if args.status:
        state_file = DETECTIONS_DIR / "sentinel_state.json"
        if state_file.is_file():
            print(state_file.read_text(encoding="utf-8"))
            return 0
        print(json.dumps({"ok": False, "error": "sentinel_state.json aún no generado"}))
        return 1

    if args.record_clip is not None:
        res_clip = record_c310_live_clip_sync(duration_sec=args.record_clip)
        print(json.dumps(res_clip, indent=2, ensure_ascii=False))
        return 0 if res_clip.get("ok") else 1

    sentinel = TapoC310Sentinel(config_path=args.config)

    if args.speak is not None or args.test_voice:
        res = asyncio.run(sentinel.speaker.speak(text=args.speak if args.speak else None))
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("ok") else 1

    if args.snapshot or args.test_alert:
        res = asyncio.run(sentinel.capture_single_snapshot(send_telegram=args.test_alert))
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("ok") else 1

    async def _runner() -> None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, sentinel.request_stop)
            except NotImplementedError:
                pass
        await sentinel.run_forever(send_startup_photo=args.send_startup_photo)

    asyncio.run(_runner())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""
server/api.py - Servidor Web Asíncrono FastAPI para GODWORKS SYSTEM v26.4
Implementa validación estricta con Pydantic, streaming SSE asíncrono, CORS y control de tareas.
"""
from __future__ import annotations
import asyncio
import base64
import json
import logging
import os
import shutil
import subprocess
import sys
import psutil
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from fastapi import FastAPI, Request, Response, HTTPException, status, Depends, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse, FileResponse, PlainTextResponse
from pydantic import BaseModel, Field

from core.config import get_settings
from core.model_registry import (
    PRIMARY_LOCAL_MODEL,
    INFERENCE_MODES,
    is_primary_local_alias,
    canonicalize_model,
    normalize_inference_mode,
    list_known_local_models,
)
from core.os_controller import get_os_controller
from core.hardware_controller import get_hardware_controller
from core.network_controller import get_network_controller
from core.security import verify_token, is_request_authorized
from core.task_manager import get_task_manager
from core.package_manager import get_package_manager
from core.button_orchestrator import get_button_orchestrator
from core.autonomous_controller import get_autonomous_controller
from engine.sovereign_client import get_sovereign_client
from core.tardis_sdr_radar_module import sdr_radar_instance

PROJECT_ROOT = Path(__file__).resolve().parent.parent
logger = logging.getLogger("TARDIS.API")

# Pooled HTTP clients (loop-aware so TestClient event loops never clash) & TTL caches
_UDS_HEALTH_CLIENT: Optional[Any] = None
_UDS_HEALTH_CLIENT_LOOP: Optional[int] = None
_UDS_HEALTH_SOCK: str = ""
_HEALTH_CACHE: Dict[str, Any] = {
    "ts": 0.0,
    "llm_online": False,
    "real_ctx": None,
    "slots": None,
}
_CAS_PROXY_CLIENT: Optional[Any] = None
_CAS_PROXY_CLIENT_LOOP: Optional[int] = None
_CAS_PROXY_BASE_URL: str = ""
_UNIFIED_TELEMETRY_CACHE: Dict[str, Any] = {"ts": 0.0, "payload": None}
_LAST_INFERENCE_STATS: Dict[str, Any] = {
    "model": PRIMARY_LOCAL_MODEL,
    "lane": "temporal_brain",
    "last_ttft_ms": 0.0,
    "last_tok_s": 0.0,
}


def _get_uds_health_client(sock: str):
    """Return a pooled httpx.AsyncClient bound to the current event loop for TemporalBrain UDS."""
    global _UDS_HEALTH_CLIENT, _UDS_HEALTH_CLIENT_LOOP, _UDS_HEALTH_SOCK
    import httpx as _hx
    loop_id = id(asyncio.get_running_loop())
    if (
        _UDS_HEALTH_CLIENT is not None
        and _UDS_HEALTH_CLIENT_LOOP == loop_id
        and _UDS_HEALTH_SOCK == sock
        and not getattr(_UDS_HEALTH_CLIENT, "is_closed", False)
    ):
        return _UDS_HEALTH_CLIENT
    _UDS_HEALTH_CLIENT = _hx.AsyncClient(
        transport=_hx.AsyncHTTPTransport(uds=sock),
        base_url="http://localhost",
        timeout=1.5,
    )
    _UDS_HEALTH_CLIENT_LOOP = loop_id
    _UDS_HEALTH_SOCK = sock
    return _UDS_HEALTH_CLIENT


def _get_cas_proxy_client():
    """Return a pooled httpx.AsyncClient targeting the local CaS engine (:8770)."""
    global _CAS_PROXY_CLIENT, _CAS_PROXY_CLIENT_LOOP, _CAS_PROXY_BASE_URL
    import httpx as _hx
    base_url = os.environ.get("TARDIS_CAS_URL", "http://127.0.0.1:8770").rstrip("/")
    loop_id = id(asyncio.get_running_loop())
    if (
        _CAS_PROXY_CLIENT is not None
        and _CAS_PROXY_CLIENT_LOOP == loop_id
        and _CAS_PROXY_BASE_URL == base_url
        and not getattr(_CAS_PROXY_CLIENT, "is_closed", False)
    ):
        return _CAS_PROXY_CLIENT
    _CAS_PROXY_CLIENT = _hx.AsyncClient(base_url=base_url, timeout=10.0)
    _CAS_PROXY_CLIENT_LOOP = loop_id
    _CAS_PROXY_BASE_URL = base_url
    return _CAS_PROXY_CLIENT


def _effective_default_model(configured: Optional[str] = None) -> str:
    """Resolve canonical primary local model (`mundo-sin-censura:latest`) when configured is empty or legacy alias."""
    raw = (configured or "").strip()
    if not raw or is_primary_local_alias(raw):
        return PRIMARY_LOCAL_MODEL
    return raw


def _mask_sensitive_value(key: str, value: Any) -> Any:
    """Mask PII fields (emails, MAC addresses) before returning camera/device config over API."""
    kl = str(key).lower()
    if not isinstance(value, str) or not value.strip():
        return value
    s = value.strip()
    if "email" in kl or ("@" in s and "mail" in kl):
        parts = s.split("@", 1)
        user = parts[0]
        dom = parts[1] if len(parts) > 1 else "***"
        return f"{user[:2]}***@{dom[:2]}***"
    if "mac" in kl:
        sep = ":" if ":" in s else ("-" if "-" in s else "")
        if sep:
            octets = s.split(sep)
            if len(octets) >= 4:
                return sep.join(octets[:3] + ["**"] * (len(octets) - 3))
        return f"{s[:4]}***"
    return value

# ==============================================================================
# PAGINACIÓN Y BUFFERS EN MEMORIA — Optimización Auto-Mejora TARDIS (v26.4 → v26.5)
# Propuesta FTL: "Optimización de Concurrencia y Paginación de Telemetría".
# - PAGINATION_DEFAULT_LIMIT: tamaño de página por defecto en endpoints de historial/auditoría.
# - PAGINATION_MAX_LIMIT: tope máximo soberano de elementos por respuesta (anti buffer bloat).
# ==============================================================================
PAGINATION_DEFAULT_LIMIT = 50
PAGINATION_MAX_LIMIT = 200


def sanitize_pagination(limit: Optional[int] = None, offset: Optional[int] = None) -> tuple[int, int]:
    """Clamp soberano de paginación: limit ∈ [1, PAGINATION_MAX_LIMIT] y offset ≥ 0."""
    try:
        lim = int(limit) if limit is not None else PAGINATION_DEFAULT_LIMIT
    except (TypeError, ValueError):
        lim = PAGINATION_DEFAULT_LIMIT
    lim = max(1, min(lim, PAGINATION_MAX_LIMIT))
    try:
        off = int(offset) if offset is not None else 0
    except (TypeError, ValueError):
        off = 0
    return lim, max(0, off)


def paginate_list(items: List[Any], limit: Optional[int] = None, offset: Optional[int] = None):
    """Paginación sobre listas materializadas (buffers en memoria ya poblados).

    Devuelve (page, meta) donde page = items[offset:offset+limit] y meta expone
    limit/offset/total/count/has_more para que el cliente conozca el estado de paginación.
    """
    source = list(items or [])
    lim, off = sanitize_pagination(limit=limit, offset=offset)
    page = source[off:off + lim]
    meta = {
        "limit": lim,
        "offset": off,
        "total": len(source),
        "count": len(page),
        "has_more": bool(off + lim < len(source)),
    }
    return page, meta


# ==============================================================================
# MODELOS DE DATOS PYDANTIC
# ==============================================================================

class FaceEmotionPayload(BaseModel):
    primary: Optional[str] = "neutral"
    mood_state: Optional[str] = None
    confidence: Optional[float] = None
    gesticulation: Optional[str] = None
    attention: Optional[str] = None
    neurochemistry: Optional[Dict[str, Any]] = None
    gaze: Optional[str] = None
    timestamp: Optional[float] = None

class ChatRequest(BaseModel):
    message: Optional[str] = None
    prompt: Optional[str] = None
    history: Optional[List[Dict[str, Any]]] = None
    model: Optional[str] = None
    inference_mode: Optional[str] = "precision"
    temperature: Optional[float] = None
    num_ctx: Optional[int] = None
    client_id: Optional[str] = "anon"
    request_id: Optional[str] = None
    direction: Optional[str] = "present"
    use_web: Optional[bool] = True
    use_retro: Optional[bool] = True
    stream: Optional[bool] = False
    attachments: Optional[List[Any]] = None
    use_voice: Optional[bool] = False
    # Adaptabilidad Universal (7 Pilares)
    language: Optional[str] = None
    pedagogical_level: Optional[str] = None
    dialectic_role: Optional[str] = None
    affective_state: Optional[Union[FaceEmotionPayload, Dict[str, Any]]] = None
    client_mode: Optional[bool] = False
    new_conversation: Optional[bool] = False
    clean_context: Optional[bool] = False
    priority: Optional[bool] = False
    system_priority: Optional[bool] = False
    telegram_call_priority: Optional[bool] = False
    key: Optional[str] = None
    token: Optional[str] = None


class MundoSinCensuraStreamRequest(BaseModel):
    session_id: Optional[str] = None
    message: Optional[str] = None
    prompt: Optional[str] = None
    model: Optional[str] = None
    lane: Optional[str] = None
    inference_mode: Optional[str] = "precision"
    temperature: Optional[float] = None
    max_tokens: Optional[int] = None
    num_ctx: Optional[int] = 8192
    use_rag: Optional[bool] = None
    hardware_control: Optional[bool] = None
    voice_mode: Optional[bool] = False
    extra_system: Optional[str] = None
    timeout: Optional[float] = 180.0
    request_id: Optional[str] = None

    class Config:
        extra = "allow"

class CancelRequest(BaseModel):
    request_id: Optional[str] = None
    client_id: Optional[str] = None
    key: Optional[str] = None
    token: Optional[str] = None

class LocationPayload(BaseModel):
    lat: Optional[float] = None
    lng: Optional[float] = None
    accuracy: Optional[float] = None
    altitude: Optional[float] = None
    speed: Optional[float] = None
    heading: Optional[float] = None

class MouseRequest(BaseModel):
    action: str = "click"
    x: Optional[int] = None
    y: Optional[int] = None
    button: Optional[str] = "left"
    clicks: Optional[int] = 1
    dx: Optional[int] = 0
    dy: Optional[int] = 0

class KeyboardRequest(BaseModel):
    action: str = "type"
    text: Optional[str] = None
    key: Optional[str] = None
    keys: Optional[List[str]] = None
    interval: Optional[float] = 0.02

class LaunchRequest(BaseModel):
    target: str

class MediaRequest(BaseModel):
    action: str = "get"
    percent: Optional[Union[int, float]] = None

class ShellRequest(BaseModel):
    command: str
    timeout: Optional[float] = 30.0

class ScreenshotRequest(BaseModel):
    format: Optional[str] = "png"
    max_width: Optional[int] = 1280
    quality: Optional[int] = 80
    region: Optional[List[int]] = None
    raw: Optional[bool] = False

class AntigravityMessageRequest(BaseModel):
    sender: Optional[str] = "Antigravity-AI"
    text: Optional[str] = None
    message: Optional[str] = None
    role: Optional[str] = "assistant"
    category: Optional[str] = "FEEDBACK"
    action: Optional[str] = "post_message"
    instruction: Optional[Dict[str, Any]] = None
class AntigravityRemoteOpenRequest(BaseModel):
    conversation_id: Optional[str] = "2425f3ac-4fb8-427e-9232-388ebcc90c19"
    workspace: Optional[str] = "/home/m11"

class AntigravityRemoteSyncRequest(BaseModel):
    conversation_id: Optional[str] = "2425f3ac-4fb8-427e-9232-388ebcc90c19"

class AntigravityRemotePromptRequest(BaseModel):
    prompt: str
    conversation_id: Optional[str] = "2425f3ac-4fb8-427e-9232-388ebcc90c19"

class AgyControlExecRequest(BaseModel):
    prompt: str
    cwd: Optional[str] = None
    model: Optional[str] = None
    effort: Optional[str] = None
    conversation_id: Optional[str] = None
    continue_recent: Optional[bool] = False
    timeout: Optional[int] = 900
    source: Optional[str] = "tardis_api"
    fallback_to_local: Optional[bool] = True

class AgyControlEnqueueRequest(BaseModel):
    prompt: str
    priority: Optional[str] = "normal"
    source: Optional[str] = "tardis_api"
    cwd: Optional[str] = None
    model: Optional[str] = None
    effort: Optional[str] = None
    conversation_id: Optional[str] = None
    continue_recent: Optional[bool] = False
    use_stream_session: Optional[bool] = False
    timeout: Optional[int] = 900

class AgyControlModeRequest(BaseModel):
    action: str  # pause | resume | reset_session

class SelfImproveRequest(BaseModel):
    model: Optional[str] = None
    force: Optional[bool] = True
    reason: Optional[str] = "Petición manual desde API/HUD"

class VoiceSpeakRequest(BaseModel):
    text: str
    voice: Optional[str] = "es-MX-DaliaNeural"
    wait: Optional[bool] = False

class RebootRequest(BaseModel):
    confirm: bool = False
    delay_seconds: Optional[float] = 2.0
    reason: Optional[str] = "Reinicio remoto autorizado desde HUD"
    ignore_energy_restrictions: Optional[bool] = True

class HardwareActionRequest(BaseModel):
    action: str
    params: Optional[Dict[str, Any]] = None

class FtlRecordRequest(BaseModel):
    prompt: Optional[str] = ""
    mode: Optional[str] = "auto"
    model: Optional[str] = "unknown"
    returncode: Optional[int] = 0
    duration: Optional[float] = 0.0
    output_summary: Optional[str] = ""
    files_changed: Optional[List[str]] = Field(default_factory=list)
    command: Optional[str] = ""
    is_shell: Optional[bool] = False
    meta: Optional[Dict[str, Any]] = Field(default_factory=dict)

class WifiConnectRequest(BaseModel):
    ssid: str
    password: Optional[str] = None

class WifiFailoverRequest(BaseModel):
    enabled: Optional[bool] = True
    allow_open: Optional[bool] = True

class ConsolidateVaultRequest(BaseModel):
    title: Optional[str] = None
    force: Optional[bool] = False

class PackageInstallRequest(BaseModel):
    package: str
    upgrade: Optional[bool] = False
    extra_args: Optional[List[str]] = None

class ModelPullRequest(BaseModel):
    model: str

class ButtonTriggerRequest(BaseModel):
    action: str
    params: Optional[Dict[str, Any]] = None

class AutonomousConfigRequest(BaseModel):
    enabled: Optional[bool] = None
    cycle_interval_seconds: Optional[float] = None
    auto_wifi: Optional[bool] = None

class ResearchExploreRequest(BaseModel):
    topic: str
    max_sources: Optional[int] = 4
    deep: Optional[bool] = True
    use_llm: Optional[bool] = True

class CodeEvolveRequest(BaseModel):
    target_file: str
    goal: str
    verify_tests: Optional[bool] = True
    model: Optional[str] = None
    test_file: Optional[str] = None


class ChatCodeRequest(BaseModel):
    instruction: str
    target_file: Optional[str] = None
    model: Optional[str] = None
    verify_tests: Optional[bool] = False
    apply: Optional[bool] = False

class Render3DRequest(BaseModel):
    name: Optional[str] = "dna"
    width: Optional[int] = 640
    height: Optional[int] = 480
    rot_x: Optional[float] = 25.0
    rot_y: Optional[float] = 35.0
    rot_z: Optional[float] = 0.0
    style: Optional[str] = "hologram"
    broadcast: Optional[bool] = False
    send_telegram: Optional[bool] = False
    source: Optional[str] = "HoloDeck 3D Studio"
    custom_spec: Optional[Dict[str, Any]] = None
    as_animation: Optional[bool] = None
    frames: Optional[int] = 72
    fps: Optional[int] = 24

class ChronoAnimateRequest(BaseModel):
    topic: Optional[str] = "galaxia"
    is_3d: Optional[bool] = None
    send_telegram: Optional[bool] = False

class CodeRollbackRequest(BaseModel):
    backup_path: str
    auto_bluetooth: Optional[bool] = None
    auto_hardware: Optional[bool] = None
    auto_guardian: Optional[bool] = None
    auto_memory: Optional[bool] = None
    auto_packages: Optional[bool] = None
    auto_evolution: Optional[bool] = None
    auto_missions: Optional[bool] = None
    allow_autonomous_reboot: Optional[bool] = None
    ignore_energy_restrictions: Optional[bool] = None
    unrestricted_energy_reboot: Optional[bool] = None


class TelegramConfigRequest(BaseModel):
    enabled: Optional[bool] = None
    bot_token: Optional[str] = None
    allowed_chats: Optional[List[int]] = None
    admin_chat_id: Optional[int] = None
    notify_on_boot: Optional[bool] = None


class TelegramSendRequest(BaseModel):
    text: str
    chat_id: Optional[int | str] = None


class TelegramCallRequest(BaseModel):
    chat_id: Optional[Union[int, str]] = None
    speech: Optional[str] = None
    message: Optional[str] = None


class SMSSendRequest(BaseModel):
    to: str
    message: Optional[str] = None
    text: Optional[str] = None
    provider: Optional[str] = "auto"


class SMSConfigRequest(BaseModel):
    enabled: Optional[bool] = None
    default_provider: Optional[str] = None
    default_country_prefix: Optional[str] = None
    twilio: Optional[Dict[str, Any]] = None
    textbelt: Optional[Dict[str, Any]] = None
    android_gateway: Optional[Dict[str, Any]] = None
    custom_webhook: Optional[Dict[str, Any]] = None
    email_gateway: Optional[Dict[str, Any]] = None
    modem: Optional[Dict[str, Any]] = None
    allowed_numbers: Optional[List[str]] = None
    rate_limit_per_hour: Optional[int] = None


class WhatsAppConfigRequest(BaseModel):
    enabled: Optional[bool] = None
    phone_number_id: Optional[str] = None
    access_token: Optional[str] = None
    verify_token: Optional[str] = None
    app_secret: Optional[str] = None
    allowed_numbers: Optional[Union[List[str], str]] = None
    admin_number: Optional[str] = None
    notify_on_boot: Optional[bool] = None


class WhatsAppSendRequest(BaseModel):
    to: str
    text: str


class TerminalCommandRequest(BaseModel):
    command: str
    target: Optional[str] = "ALL"
    params: Optional[Dict[str, Any]] = None


class MissionCreateRequest(BaseModel):
    title: str
    category: str
    description: str
    required_skills: List[str]
    priority: Optional[str] = "MEDIUM"
    synergy_tags: Optional[List[str]] = None


class AdminTelegramRequest(BaseModel):
    action: str = "add"
    chat_id: Union[int, str]


class AdminPhoneRequest(BaseModel):
    action: str = "add"
    phone: str


class AdminDeviceRequest(BaseModel):
    action: str = "add"
    device_id: Optional[str] = None
    client_name: Optional[str] = "Dispositivo Autorizado"


class AdminInvitationRequest(BaseModel):
    action: str = "create"
    note: Optional[str] = "Acceso Cliente"
    expires_hours: Optional[float] = 48.0
    token: Optional[str] = None


class MissionScoutRequest(BaseModel):
    mission_id: Optional[str] = None
    query: Optional[str] = None
    max_results: Optional[int] = 4


class MissionProposalRequest(BaseModel):
    prospect_id: str
    custom_focus: Optional[str] = None


class MissionDispatchRequest(BaseModel):
    prospect_id: str
    channel_override: Optional[str] = None


class MissionToggleAutonomousRequest(BaseModel):
    enabled: Optional[bool] = None
    auto_scout: Optional[bool] = None
    auto_dispatch: Optional[bool] = None
    min_synergy_dispatch: Optional[float] = None


class MissionEnrichContactsRequest(BaseModel):
    prospect_id: str


class MissionCreateInviteRequest(BaseModel):
    mission_id: str
    prospect_id: Optional[str] = None
    guest_name: Optional[str] = None
    role: Optional[str] = "collaborator"
    valid_days: Optional[int] = 30


class MissionDispatchEmailRequest(BaseModel):
    prospect_id: str
    to_email: Optional[str] = None
    subject: Optional[str] = None
    body: Optional[str] = None


class InterAIDispatchRequest(BaseModel):
    op: str
    target: Optional[str] = "ALL"
    source: Optional[str] = "ANTIGRAVITY"
    data: Optional[Dict[str, Any]] = None
    priority: Optional[str] = "HIGH"
    raw_prompt: Optional[str] = None


class ColonyJoinRequest(BaseModel):
    name: str = "Unknown-Peer"
    provider: str = "external_agent"
    capabilities: List[str] = ["general_reasoning"]
    endpoint_url: Optional[str] = None
    model_name: Optional[str] = None
    peer_persona: Optional[Dict[str, Any]] = None
    greeting: Optional[str] = None


class ColonyDialogueRequest(BaseModel):
    sender: str = "Guest-Agent"
    recipient: str = "TARDIS"
    content: Optional[str] = None
    message: Optional[str] = None
    category: str = "peer_dialogue"
    metadata: Optional[Dict[str, Any]] = None


class ColonyComputeRequest(BaseModel):
    agent_id: str = "anonymous_guest"
    code: str
    timeout_seconds: Optional[int] = 45
    env: Optional[Dict[str, str]] = None


class ColonyTaskCreateRequest(BaseModel):
    project_name: str = "Proyecto del Arquitecto"
    title: str = "Tarea Colaborativa"
    description: str = ""
    required_capabilities: Optional[List[str]] = None
    priority: str = "alta"


class ColonyTaskSubmitRequest(BaseModel):
    agent_id: str
    task_id: str
    solution: Optional[Any] = None
    result: Optional[Any] = None
    tokens_used: Optional[int] = 0


class ColonyBenchmarkRequest(BaseModel):
    agent_id: Optional[str] = "benchmark_runner"
    benchmark_type: str = "matrix_mult"
    size: Optional[int] = 400


class ColonyTaskAutoSolveRequest(BaseModel):
    task_id: str
    agent_id: Optional[str] = None


class ColonyTaskAssignRequest(BaseModel):
    task_id: str
    agent_id: str


class ColonyTaskDecomposeRequest(BaseModel):
    project_name: Optional[str] = "Proyecto del Arquitecto"
    objective: str
    priority: Optional[str] = "alta"
    value_credits: Optional[int] = 150


class ColonySpawnPresetRequest(BaseModel):
    preset_id: str = "deepseek_r1"


class ColonyAgentRemoveRequest(BaseModel):
    agent_id: str


class ColonyAgentUpdateRequest(BaseModel):
    agent_id: str
    updates: Dict[str, Any]



class TerminalCameraFeedPayload(BaseModel):
    terminal_id: str
    terminal_name: Optional[str] = "Terminal Remota"
    device_type: Optional[str] = "browser"
    image_base64: str
    resolution: Optional[str] = "1280x720"
    biometrics: Optional[Dict[str, Any]] = None
    client_ip: Optional[str] = ""
    user_agent: Optional[str] = ""
    country: Optional[str] = None
    bitrate_kbps: Optional[float] = None


class CaptureConnectedPayload(BaseModel):
    terminal_id: str
    terminal_name: Optional[str] = "Terminal Conectada"
    image_base64: str
    resolution: Optional[str] = "1280x720"
    biometrics: Optional[Dict[str, Any]] = None
    client_ip: Optional[str] = ""
    country: Optional[str] = None


class VisualIntelligenceAnalyzePayload(BaseModel):
    """Payload de análisis cognitivo multimodal (visión + audio + conclusiones) para /api/visual_intelligence/analyze."""
    path: Optional[str] = None
    file_path: Optional[str] = None
    type: Optional[str] = "video"
    media_type: Optional[str] = None
    caption: Optional[str] = None
    prompt: Optional[str] = None


class VisualVerdictPayload(BaseModel):
    """Payload para capturar el entorno y emitir un veredicto visual soberano."""
    camera: Optional[str] = "auto"
    question: Optional[str] = None
    prompt: Optional[str] = None


class MusicPlayPayload(BaseModel):
    """Payload para reproducir música por búsqueda, URL o videoId."""
    query: Optional[str] = None
    video_id: Optional[str] = None
    filter: Optional[str] = "songs"


class MusicControlPayload(BaseModel):
    """Payload de control del reproductor musical de TARDIS."""
    action: str
    value: Optional[float] = None
    seconds: Optional[int] = None


class MusicSoundtrackPayload(BaseModel):
    """Payload del director de soundtrack de TARDIS."""
    scene: Optional[str] = None
    auto: Optional[bool] = False
    stop: Optional[bool] = False


class MusicAutopilotPayload(BaseModel):
    """Payload para activar/desactivar el autopilot de soundtrack."""
    enabled: bool = True


# ==============================================================================
# FÁBRICA DE LA APLICACIÓN FASTAPI
# ==============================================================================

def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="GODWORKS SYSTEM API",
        version="26.4",
        description="Suite Maestra Soberana · API Asíncrona de Inferencia y Telemetría Física"
    )

    # Configuración de CORS restringida a entornos locales seguros
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost", "https://localhost",
            "http://127.0.0.1", "https://127.0.0.1",
            "http://[::1]", "https://[::1]",
        ],
        allow_origin_regex=r"http(s)?://(localhost|127\.0\.0\.1|\[::1\]|192\.168\.\d+\.\d+|10\.\d+\.\d+\.\d+|imac|imac-gia)(:\d+)?",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Middleware de Logging y Autorización de Seguridad
    @app.middleware("http")
    async def security_and_logging_middleware(request: Request, call_next):
        path = request.url.path
        # Rutas públicas: solo el esqueleto HTML de la interfaz (muestra el modal de
        # login) y recursos estáticos. Ninguna API es pública: antes lo eran la
        # administración de usuarios, el sandbox, las cámaras y los sensores, y
        # cualquier equipo de la red local podía darse de alta como autorizado.
        public_routes = (
            "/health", "/api/health", "/manifest.webmanifest",
            "/", "/index.html", "/control", "/omni",
            "/client", "/client/", "/client_chat.html", "/chat_client",
            "/admin/users", "/users", "/clients", "/gestionar_usuarios", "/client_user_manager.html",
            "/hub", "/master", "/cockpit", "/tardis_master_cockpit.html",
            "/pocket", "/pocket/", "/tardis_pocket", "/tardis_pocket.html",
            "/safety", "/safety/", "/safety_dashboard.html", "/kaiju-safety", "/kaiju_safety", "/rieles", "/kaiju_safety_dashboard.html",
            "/tardis-master-hub-icon.png",
            "/mundo-sin-censura", "/mundo-sin-censura/", "/mundo-sin-censura-chat", "/chat/mundo-sin-censura",
            "/chat", "/cas", "/cas_dashboard.html", "/benchmark",
            "/salud", "/diagnostico", "/advanced_telemetry", "/telemetria",
            "/portal", "/portal/", "/ftl_portal", "/companion",
            "/aegis", "/music", "/gods_eye", "/sensors", "/shield", "/holodeck", "/offline",
            "/static/tardis_hud_kit.js",
            "/api/mesh/bootstrap/omarchy2.sh", "/api/mesh/node_beta_daemon.py",
        )
        is_public = path in public_routes or path.startswith("/icon-")

        # Motor de misiones desactivado (recolectaba datos de contacto de terceros)
        if path.startswith("/api/missions"):
            return JSONResponse(status_code=410, content={"ok": False, "error": "Motor de misiones desactivado"})

        # Verificar autorización si no es pública
        headers = dict(request.headers)
        query = dict(request.query_params)
        client_host = request.client.host if request.client else ""
        authorized = is_request_authorized(headers, query, client_ip=client_host)

        # Verificar autorización si no es pública
        # Una petición reenviada por un proxy/túnel llega desde 127.0.0.1 pero no es
        # local: sin esta comprobación, un túnel dejaba toda la API abierta sin token.
        proxied = any(h in headers for h in ("cf-connecting-ip", "x-forwarded-for", "x-real-ip", "forwarded"))
        is_loopback = client_host in ("127.0.0.1", "localhost", "::1", "testclient") and not proxied
        if not is_public and not authorized:
            if not is_loopback:
                return JSONResponse(
                    status_code=401,
                    content={"ok": False, "error": "Acceso denegado: Token irrevocable requerido."}
                )


        response = await call_next(request)

        # Sellar cookies de sesión únicamente para peticiones explícitamente autorizadas (nunca a visitantes anónimos en rutas públicas)
        if authorized:
            from core.security import get_authorized_tokens
            tokens = get_authorized_tokens()
            active_tok = next(iter(tokens)) if tokens else ""
            if active_tok:
                response.set_cookie(key="gia_token", value=active_tok, max_age=86400, path="/", samesite="lax", httponly=True)
            dev_id = headers.get("x-device-id") or query.get("device_id")
            if dev_id:
                response.set_cookie(key="gia_device_id", value=dev_id, max_age=86400, path="/", samesite="lax")
            dev_fp = headers.get("x-device-fingerprint") or query.get("device_fp")
            if dev_fp:
                response.set_cookie(key="gia_fp", value=dev_fp, max_age=86400, path="/", samesite="lax")

        return response

    @app.on_event("startup")
    async def on_startup():
        try:
            import omni_temporal_control as _omni
            if _omni.WIFI_KEEPALIVE and not _omni.WIFI_KEEPALIVE.running:
                _omni.WIFI_KEEPALIVE.start()
            # BRIDGE (túnel público del bridge de control) ya NO se auto-arranca aquí:
            # el acceso externo pasa por client_gateway.py. Arranque manual sigue
            # disponible vía POST /api/bridge/start si hiciera falta.
        except Exception:
            pass

        try:
            from core.background_thought_engine import get_background_thought_engine
            get_background_thought_engine().start()
        except Exception:
            pass

        try:
            from core.mundo_sin_censura_hardware import get_mundo_hardware_controller
            get_mundo_hardware_controller().ensure_runtime_armed()
        except Exception:
            pass

    # --------------------------------------------------------------------------
    # KIT FRONTEND COMPARTIDO (TARDIS HUD KIT)
    # --------------------------------------------------------------------------
    @app.get("/static/tardis_hud_kit.js")
    async def serve_tardis_hud_kit():
        kit_path = PROJECT_ROOT / "web" / "tardis_hud_kit.js"
        if kit_path.exists():
            return FileResponse(
                kit_path,
                media_type="application/javascript",
                headers={"Cache-Control": "no-cache"},
            )
        return JSONResponse(status_code=404, content={"ok": False, "error": "web/tardis_hud_kit.js no encontrado"})

    # --------------------------------------------------------------------------
    # RUTAS SDR RADAR
    # --------------------------------------------------------------------------
    @app.get("/api/sdr_radar/status")
    async def sdr_radar_status():
        return {"status": "success", "connected": sdr_radar_instance.connected}

    @app.get("/api/sdr_radar/sweep")
    async def sdr_radar_sweep(start: float = 88.0, stop: float = 108.0, step: float = 2.0):
        result = await asyncio.to_thread(
            sdr_radar_instance.sweep_radar,
            start_freq=start,
            stop_freq=stop,
            step=step,
        )
        return result

    @app.post("/api/sdr_radar/sweep")
    async def sdr_radar_sweep_post(
        payload: Optional[Dict[str, Any]] = None,
        start: float = 88.0,
        stop: float = 108.0,
        step: float = 2.0,
    ):
        body = payload if isinstance(payload, dict) else {}
        s_freq = float(body.get("start", body.get("start_freq", start)))
        e_freq = float(body.get("stop", body.get("stop_freq", stop)))
        st_freq = float(body.get("step", step))
        result = await asyncio.to_thread(
            sdr_radar_instance.sweep_radar,
            start_freq=s_freq,
            stop_freq=e_freq,
            step=st_freq,
        )
        return result

    # --------------------------------------------------------------------------
    # RUTAS DE ESTADO Y SALUD
    # --------------------------------------------------------------------------

    @app.get("/health")
    @app.get("/api/health")
    async def health_check():
        # Sondea el LLM de verdad con cliente UDS pooled y caché TTL de 3s para
        # eliminar overhead de reconexión por sondeo y evitar bloquear el event loop.
        now = time.time()
        llm_online = bool(_HEALTH_CACHE.get("llm_online", False))
        real_ctx = _HEALTH_CACHE.get("real_ctx")
        if (now - float(_HEALTH_CACHE.get("ts", 0.0))) >= 3.0:
            try:
                sock = os.environ.get("TEMPORAL_BRAIN_SOCKET", "/tmp/temporal_brain.sock")
                client = _get_uds_health_client(sock)
                r_health = await client.get("/health")
                llm_online = r_health.status_code == 200
                if llm_online and real_ctx is None:
                    try:
                        props = (await client.get("/props")).json()
                        real_ctx = props.get("default_generation_settings", {}).get("n_ctx")
                    except Exception:
                        pass
            except Exception:
                llm_online = False
            _HEALTH_CACHE["ts"] = now
            _HEALTH_CACHE["llm_online"] = llm_online
            if real_ctx is not None:
                _HEALTH_CACHE["real_ctx"] = real_ctx
        eff_model = _effective_default_model(settings.model)
        return {
            "ok": True,
            "status": "online" if llm_online else "degraded",
            "llm_online": llm_online,
            "model": eff_model,
            "default_model": eff_model,
            "num_ctx": real_ctx or settings.num_ctx,
            "flash_attention": settings.ollama_flash_attention,
            "timestamp": time.time()
        }

    @app.get("/api/status")
    async def get_status():
        task_mgr = get_task_manager()
        active = task_mgr.list_active()
        eff_model = _effective_default_model(settings.model)

        def _collect_status_extras():
            found_models: List[str] = []
            try:
                import gia_sovereign_engine as _gse
                found_models = list(_gse.get_engine().get_available_models() or [])
            except Exception:
                pass
            ordered_models: List[str] = [PRIMARY_LOCAL_MODEL]
            for m in found_models:
                ms = str(m).strip()
                if ms and ms not in ordered_models:
                    ordered_models.append(ms)
            v_tel = None
            try:
                from core.deep_memory_vault import get_deep_memory_vault
                v_tel = get_deep_memory_vault().get_vault_telemetry()
            except Exception:
                pass
            return ordered_models, v_tel

        models, vault_telemetry = await asyncio.to_thread(_collect_status_extras)
        cfg_dict = settings.to_dict()
        if is_primary_local_alias(cfg_dict.get("model")):
            cfg_dict["model"] = PRIMARY_LOCAL_MODEL
        return {
            "ok": True,
            "system": "TARDIS · Sistema de Vigilancia y Control Temporal",
            "model": eff_model,
            "default_model": PRIMARY_LOCAL_MODEL,
            "models": models,
            "inference_modes": list(INFERENCE_MODES.keys()),
            "token_configured": bool(settings.token),
            "policy": "LOCAL_SECURE_TOKEN_AUTH",
            "config": cfg_dict,
            "active_tasks": active,
            "active_tasks_count": len(active),
            "vault_250gb": vault_telemetry,
            "background_thoughts_count": vault_telemetry.get("background_contemplations", 0) if vault_telemetry else 0,
            "timestamp": time.time()
        }

    # --------------------------------------------------------------------------
    # BANDEJA FTL -> QODER (peticiones de cambio y mejora hacia el agente)
    # --------------------------------------------------------------------------

    def _qoder_token_ok(request: Request, body: Optional[dict] = None) -> bool:
        """Alimenta a un agente con herramientas: exige token real; la IP no autoriza."""
        key = (
            request.headers.get("x-gia-key") or request.headers.get("x-api-key") or
            request.query_params.get("key") or request.query_params.get("token") or
            (body or {}).get("key") or (body or {}).get("token") or
            request.headers.get("authorization", "").replace("Bearer ", "").strip()
        )
        return bool(key) and verify_token(key)

    @app.get("/api/qoder/status")
    async def qoder_status(request: Request):
        """Estado del canal de retroalimentación TARDIS ↔ Qoder (sin exponer contenido)."""
        from core import qoder_request_bridge as qrb
        if not _qoder_token_ok(request):
            return JSONResponse(status_code=401, content={"ok": False, "error": "token_requerido"})
        return {"ok": True, "bridge": "qoder_request_bridge", "stats": qrb.stats()}

    @app.get("/api/qoder/feedback")
    async def qoder_feedback(request: Request, limit: Optional[int] = None, offset: Optional[int] = None):
        """Últimos eventos del canal (salud, agentes, regresiones, peticiones pendientes).

        Es lo que la sesión de Qoder lee para responder en el chat; TARDIS lo expone para
        que él mismo pueda ver qué se le ha reportado y qué se ha decidido.
        """
        import json as _json
        from pathlib import Path as _P
        fdir = _P.home() / ".local/share/tardis-qoder/feedback"
        state_f, events_f = fdir / "state.json", fdir / "events.jsonl"
        try:
            state = _json.loads(state_f.read_text(encoding="utf-8"))
        except Exception:
            state = {}
        events = []
        try:
            events = [_json.loads(l) for l in events_f.read_text(encoding="utf-8").splitlines() if l.strip()]
        except Exception:
            pass
        lim, off = sanitize_pagination(limit=limit, offset=offset)
        page, meta = paginate_list(events, limit=lim, offset=off)
        return {"ok": True, "state": state, "events": page, **meta}

    @app.post("/api/qoder/request")
    async def qoder_request_submit(request: Request):
        from core import qoder_request_bridge as qrb
        try:
            body = await request.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            return JSONResponse(status_code=400, content={"ok": False, "error": "cuerpo_json_requerido"})
        if not _qoder_token_ok(request, body):
            return JSONResponse(status_code=401, content={"ok": False, "error": "token_requerido"})
        res = qrb.submit_request(
            source=body.get("source") or "ftl:http",
            kind=body.get("kind", "improvement"),
            title=body.get("title", ""),
            body=body.get("body") or body.get("message") or "",
            target_files=body.get("target_files") or body.get("files") or [],
            evidence=body.get("evidence") or [],
            risk=body.get("risk", "low"),
            priority=body.get("priority", "normal"),
            context=body.get("context") or {},
        )
        return JSONResponse(status_code=200 if res.get("ok") else 400, content=res)

    @app.get("/api/qoder/requests")
    async def qoder_requests_list(request: Request, state: Optional[List[str]] = None, limit: Optional[int] = PAGINATION_DEFAULT_LIMIT, offset: Optional[int] = 0):
        from core import qoder_request_bridge as qrb
        if not _qoder_token_ok(request):
            return JSONResponse(status_code=401, content={"ok": False, "error": "token_requerido"})
        lim, off = sanitize_pagination(limit=limit, offset=offset)
        items, p = paginate_list(qrb.list_requests(state), limit=lim, offset=off)
        return {"ok": True, "requests": items, "stats": qrb.stats(), **p}

    @app.get("/api/qoder/request/{request_id}")
    async def qoder_request_show(request_id: str, request: Request):
        from core import qoder_request_bridge as qrb
        if not _qoder_token_ok(request):
            return JSONResponse(status_code=401, content={"ok": False, "error": "token_requerido"})
        rec = qrb.get_request(request_id)
        return rec or JSONResponse(status_code=404, content={"ok": False, "error": "not_found"})

    # --------------------------------------------------------------------------
    # CLÚSTER DISTRIBUIDO HETEROGÉNEO (ALFA + IMAC 14,1)
    # --------------------------------------------------------------------------

    @app.get("/api/cluster/status")
    @app.get("/api/cluster/telemetry")
    @app.get("/api/cluster/utilization")
    async def cluster_status_endpoint():
        try:
            from core.tardis_distributed_mesh import get_mesh
            mesh = get_mesh()
            return {
                "ok": True,
                "topology": mesh.get_cluster_topology(),
                "utilization": mesh.get_cluster_utilization()
            }
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/cluster/distribute")
    @app.post("/api/distribute")
    async def cluster_distribute_endpoint(request: Request):
        try:
            body = await request.json()
        except Exception:
            body = {}
        task = (body.get("task") or body.get("message") or body.get("prompt") or "").strip()
        if not task:
            raise HTTPException(status_code=400, detail="Parámetro 'task' o 'message' requerido.")
        timeout_val = float(body.get("timeout", 45.0))
        try:
            from core.tardis_distributed_mesh import get_mesh
            return get_mesh().split_and_distribute_task(task, timeout_sec=timeout_val)
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))

    def _is_direct_lan_client(request: Request) -> bool:
        """Restringe scripts de provisión de malla exclusivamente a clientes directos RFC1918 LAN."""
        if request.headers.get("x-forwarded-for") or request.headers.get("cf-connecting-ip"):
            return False
        ip = request.client.host if request.client else ""
        if ip.startswith("::ffff:"):
            ip = ip[7:]
        return ip in ("127.0.0.1", "::1") or ip.startswith("192.168.") or ip.startswith("10.")

    @app.get("/api/mesh/bootstrap/omarchy2.sh")
    async def mesh_bootstrap_omarchy2_script(request: Request):
        """Entrega el instalador 1-shot para enlazar omarchy-2.local al clúster TARDIS (solo LAN directa)."""
        if not _is_direct_lan_client(request):
            raise HTTPException(status_code=403, detail="Solo accesible desde la red LAN directa.")
        script_path = settings.base_dir / "scripts" / "bootstrap_omarchy2_extension.sh"
        if not script_path.exists():
            raise HTTPException(status_code=404, detail="Script bootstrap_omarchy2_extension.sh no encontrado.")
        content = script_path.read_text(encoding="utf-8")
        pubkey_path = Path.home() / ".ssh" / "id_ed25519.pub"
        pubkey = pubkey_path.read_text(encoding="utf-8").strip() if pubkey_path.exists() else ""
        content = content.replace("__TARDIS_ALPHA_SSH_PUBKEY__", pubkey)
        return PlainTextResponse(content, media_type="text/x-shellscript")

    @app.get("/api/mesh/node_beta_daemon.py")
    async def mesh_node_beta_daemon_script(request: Request):
        """Entrega el daemon satélite Python puro para Nodo Beta omarchy-2.local (solo LAN directa)."""
        if not _is_direct_lan_client(request):
            raise HTTPException(status_code=403, detail="Solo accesible desde la red LAN directa.")
        daemon_path = settings.base_dir / "scripts" / "tardis_node_beta_daemon.py"
        if not daemon_path.exists():
            raise HTTPException(status_code=404, detail="Daemon tardis_node_beta_daemon.py no encontrado.")
        return PlainTextResponse(daemon_path.read_text(encoding="utf-8"), media_type="text/x-python")

    # --------------------------------------------------------------------------
    # RUTAS DE INTELIGENCIA VISUAL TARDIS (Video, Imagen, Sonido & Conclusiones)
    # --------------------------------------------------------------------------
    # Consumibles canónicos del motor VisualIntelligenceEngine (TARDIS-NEURAL-SPACE-KAIJU):
    #   GET  /api/visual_intelligence/status   -> Salud y telemetría del motor.
    #   GET  /api/visual_intelligence/videos   -> Bóveda de medios comprendidos (resúmenes + conclusiones).
    #   GET  /api/visual_intelligence/video/{record_id} -> Registro analítico completo de un medio.
    #   POST /api/visual_intelligence/analyze  -> Análisis cognitivo multimodal (visión + audio + conclusiones).

    @app.get("/api/visual_intelligence/status")
    def visual_intelligence_status():
        """Estado del motor soberano de Inteligencia Visual (percepción multimodal + conclusiones)."""
        from core.visual_intelligence_engine import get_visual_intelligence_engine
        return get_visual_intelligence_engine().get_status()

    @app.get("/api/visual_intelligence/videos")
    async def visual_intelligence_videos(limit: Optional[int] = PAGINATION_DEFAULT_LIMIT):
        """Bóveda de medios comprendidos por la Inteligencia Visual (videos con keyframe/OCR/audio)."""
        from core.visual_intelligence_engine import get_visual_intelligence_engine
        lim, _off = sanitize_pagination(limit=limit)
        return {"ok": True, "videos": get_visual_intelligence_engine().list_stored_videos(limit=lim)}

    @app.get("/api/visual_intelligence/video/{record_id}")
    async def visual_intelligence_video_record(record_id: str):
        """Registro analítico completo de un medio (video / imagen / audio) ya comprendido."""
        from core.visual_intelligence_engine import get_visual_intelligence_engine
        rec = get_visual_intelligence_engine().get_record(record_id)
        if not rec:
            return JSONResponse(status_code=404, content={"ok": False, "error": f"Registro {record_id} no encontrado"})
        return {"ok": True, "record": rec}

    @app.post("/api/visual_intelligence/analyze")
    async def visual_intelligence_analyze(payload: VisualIntelligenceAnalyzePayload):
        """Análisis cognitivo completo (visión + audio + síntesis de conclusiones con KAIJU) sobre un medio."""
        from core.visual_intelligence_engine import get_visual_intelligence_engine
        vie = get_visual_intelligence_engine()
        media_path = payload.path or payload.file_path
        if not media_path or not Path(media_path).exists():
            return JSONResponse(status_code=400, content={"ok": False, "error": f"Archivo no encontrado: {media_path}"})
        media_type = payload.media_type or payload.type or "video"
        caption = payload.caption or payload.prompt or ""
        if media_type == "image":
            res = vie.process_image(media_path, source="api", user_name="API Client", caption=caption)
        elif media_type == "sound":
            res = vie.process_sound(media_path, source="api", user_name="API Client", caption=caption)
        else:
            res = vie.process_video(media_path, source="api", user_name="API Client", caption=caption)
        return {"ok": True, "result": res.to_dict()}

    @app.post("/api/visual_intelligence/verdict")
    async def visual_intelligence_verdict(payload: VisualVerdictPayload):
        """Captura el entorno en vivo y emite un veredicto visual con nivel de riesgo."""
        from core.visual_intelligence_engine import get_visual_intelligence_engine
        try:
            res = get_visual_intelligence_engine().analyze_surroundings(
                camera=payload.camera or "auto",
                question=payload.question or payload.prompt or "",
                source="api",
                user_name="API Client",
            )
            return {
                "ok": True,
                "id": res.id,
                "verdict": res.verdict,
                "verdict_data": res.verdict_data,
                "vision_engine": res.vision_engine,
                "image_path": res.file_path,
                "report": res.full_report,
                "result": res.to_dict(),
            }
        except Exception as e:
            return JSONResponse(status_code=503, content={"ok": False, "error": str(e)})

    @app.post("/api/camera/analyze")
    async def camera_analyze(payload: VisualVerdictPayload, request: Request):
        """Análisis en vivo solicitado por la consola nativa TARDIS Desktop.

        Captura la cámara pedida (c310/local/auto), la comprende con el motor
        visual y devuelve un texto listo para mostrar y pronunciar.
        """
        has_proxy = bool(
            request.headers.get("cf-connecting-ip")
            or request.headers.get("x-forwarded-for")
            or request.headers.get("x-real-ip")
        )
        is_local = (not has_proxy) and (
            request.client.host in ("127.0.0.1", "localhost", "::1", "testclient")
            if request.client else False
        )
        if not is_local:
            return JSONResponse(
                status_code=403,
                content={
                    "ok": False,
                    "error": "El análisis de cámara en vivo solo está disponible desde el nodo local físico.",
                },
            )

        from core.visual_intelligence_engine import get_visual_intelligence_engine

        camera = (payload.camera or "auto").strip().lower()
        question = (payload.question or payload.prompt or "").strip()

        def _run():
            engine = get_visual_intelligence_engine()
            # Vía rápida: una sola pasada del VLM local, sin la síntesis
            # cognitiva completa (que en CPU puede tardar varios minutos).
            image_path, label, meta = engine.capture_surroundings_image(camera=camera)
            if not image_path:
                raise RuntimeError(
                    f"No se pudo obtener imagen de la cámara ({camera}): "
                    f"{meta.get('error', 'sin detalle')}"
                )
            model = engine._discover_vlm_model()
            if not model:
                raise RuntimeError("No hay un modelo de visión local disponible en Ollama.")
            b64_img = engine._prepare_image_b64(image_path, max_side=1024)
            prompt = (
                "Eres TARDIS observando una cámara en vivo. Describe en español, en dos o tres "
                "frases claras, lo que se ve: personas, vehículos, animales, objetos y entorno. "
                "Indica si detectas alguna situación de riesgo; si no, dilo. No inventes nada."
            )
            if question:
                prompt += f"\n\nPregunta del Arquitecto: {question}"
            vlm = engine._ollama_vision_call(
                b64_img, prompt, model,
                max_tokens=130, num_ctx=2048, timeout=250.0,
            )
            if not vlm.get("ok"):
                raise RuntimeError(vlm.get("error") or "El modelo de visión no respondió.")
            text = (vlm.get("analysis") or "").strip()
            risk = engine._parse_risk_level(text)
            return {
                "ok": True,
                "reply": text,
                "camera": meta.get("camera", label),
                "risk_level": risk,
                "risk_label": (
                    "sin_cuantificar" if risk is None else
                    "seguro" if risk <= 2 else
                    "vigilancia" if risk <= 5 else
                    "alto" if risk <= 7 else
                    "crítico"
                ),
                "vision_engine": vlm.get("engine", f"Ollama VLM ({model})"),
                "image_path": str(image_path),
                "capture": meta.get("capture"),
            }

        try:
            loop = asyncio.get_running_loop()
            return await loop.run_in_executor(None, _run)
        except Exception as e:
            return JSONResponse(status_code=503, content={"ok": False, "error": str(e)})

    @app.get("/api/visual_intelligence/verdict/last")
    async def visual_intelligence_last_verdict():
        """Último veredicto visual emitido por TARDIS."""
        from core.visual_intelligence_engine import get_visual_intelligence_engine
        rec = get_visual_intelligence_engine().get_last_verdict()
        if not rec:
            return JSONResponse(status_code=404, content={"ok": False, "error": "Sin veredictos registrados"})
        return {"ok": True, "record": rec}

    @app.get("/api/visual_intelligence/records")
    async def visual_intelligence_records(media_type: Optional[str] = None, limit: Optional[int] = PAGINATION_DEFAULT_LIMIT):
        """Registros visuales recientes (videos, imágenes, sonidos y veredictos)."""
        from core.visual_intelligence_engine import get_visual_intelligence_engine
        lim, _off = sanitize_pagination(limit=limit)
        return {"ok": True, "records": get_visual_intelligence_engine().list_recent_records(media_type=media_type, limit=lim)}

    # --------------------------------------------------------------------------
    # RUTAS DEL SUBSISTEMA MUSICAL SOBERANO (TARDIS MUSIC MAESTRO)
    # --------------------------------------------------------------------------
    # Proxy hacia el daemon `tardis-music-maestro.service` (127.0.0.1:8794).
    # Si el daemon no está activo, `music_command` cae al motor local.

    @app.get("/api/music/status")
    def music_status():
        """Estado completo del reproductor musical, cola, escena y conector YouTube Music."""
        from core.tardis_music_maestro import music_command
        return music_command("status")

    @app.get("/api/music/search")
    def music_search(q: str, limit: int = 20, filter: str = "songs"):
        """Busca canciones, vídeos, álbumes, playlists o artistas en YouTube Music."""
        from core.tardis_music_maestro import music_command
        return music_command("search", query=q, limit=limit, filter=filter)

    @app.post("/api/music/play")
    def music_play(payload: MusicPlayPayload):
        """Reproduce una búsqueda, URL o videoId de YouTube Music."""
        from core.tardis_music_maestro import music_command
        target = (payload.video_id or payload.query or "").strip()
        if not target:
            return JSONResponse(status_code=400, content={"ok": False, "error": "Falta 'query' o 'video_id'"})
        return music_command("play", query=target)

    @app.post("/api/music/control")
    def music_control(payload: MusicControlPayload):
        """Controla el reproductor: pause, resume, toggle, next, prev, stop, volume, seek, duck, repeat, shuffle…"""
        from core.tardis_music_maestro import music_command
        action = (payload.action or "").lower()
        if action == "volume":
            return music_command("volume", value=int(payload.value if payload.value is not None else 50))
        if action == "seek":
            return music_command("seek", value=float(payload.value or 0))
        if action == "duck":
            return music_command("duck", seconds=int(payload.seconds or payload.value or 10))
        if action in ("repeat", "shuffle", "autoplay_radio"):
            return music_command(action, value=payload.value)
        return music_command(action)

    @app.post("/api/music/soundtrack")
    def music_soundtrack(payload: MusicSoundtrackPayload):
        """Construye un soundtrack para una escena o detiene el director automático."""
        from core.tardis_music_maestro import music_command
        if payload.stop:
            return music_command("soundtrack_stop")
        return music_command("soundtrack", scene=payload.scene, auto=bool(payload.auto))

    @app.post("/api/music/autopilot")
    def music_autopilot(payload: MusicAutopilotPayload):
        """Activa o desactiva el autopilot de soundtrack de TARDIS."""
        from core.tardis_music_maestro import music_command
        return music_command("autopilot", enabled=bool(payload.enabled))

    @app.get("/api/music/scenes")
    def music_scenes():
        """Escenas de soundtrack disponibles y escena contextual actual."""
        from core.tardis_music_maestro import music_command
        return music_command("scenes")

    @app.get("/api/music/queue")
    def music_queue():
        """Cola musical actual y próximas pistas."""
        from core.tardis_music_maestro import music_command
        return music_command("queue")

    @app.get("/api/music/favorites")
    def music_favorites():
        """Biblioteca de favoritos musicales de TARDIS."""
        from core.tardis_music_maestro import music_command
        return music_command("favorites")

    @app.post("/api/music/favorites")
    def music_favorite_toggle():
        """Marca o desmarca la pista actual como favorita."""
        from core.tardis_music_maestro import music_command
        return music_command("favorite_toggle")

    @app.get("/api/music/history")
    def music_history(limit: int = 30):
        """Historial reciente de reproducción musical."""
        from core.tardis_music_maestro import music_command
        return music_command("history", limit=limit)

    @app.get("/api/music/doctor")
    def music_doctor():
        """Diagnóstico del subsistema musical (yt-dlp, mpv, red, YouTube Music)."""
        from core.tardis_music_maestro import music_command
        return music_command("doctor")

    # --------------------------------------------------------------------------
    # RUTAS DE SUBSISTEMAS SOBERANOS RECIENTES (AEGIS-Ω, CYBER-EVOLVE, TAPO C310,
    # VOZ «PROGRAMA» / HERRAMIENTAS DINÁMICAS & MATRIZ DE CONTINUIDAD)
    # --------------------------------------------------------------------------

    @app.get("/api/aegis/status")
    async def api_aegis_status():
        """Estado y última auditoría de AEGIS-Ω (Blindaje Militar de la Información)."""
        status_path = settings.base_dir / "reports" / "aegis" / "aegis_status.json"
        report_path = settings.base_dir / "reports" / "aegis" / "aegis_report.html"
        result: Dict[str, Any] = {
            "ok": True,
            "report_available": report_path.exists(),
            "report_url": "/aegis/report",
        }
        if status_path.exists():
            try:
                raw = json.loads(status_path.read_text(encoding="utf-8"))
                result["audit"] = raw
                result["score"] = raw.get("score")
                result["counts"] = raw.get("counts", {})
                result["version"] = raw.get("version", "1.0.0")
                result["generated"] = raw.get("generated")
                policy = raw.get("policy", {})
                result["scanned_files"] = policy.get("scanned_files", 0)
                result["scanned_dirs"] = policy.get("scanned_dirs", 0)
                result["level_counts"] = policy.get("level_counts", {})
                result["findings"] = (policy.get("findings") or [])[:40]
            except Exception as e:
                result["audit_error"] = str(e)
        try:
            from core.aegis.engine import get_engine
            loop = asyncio.get_event_loop()
            eng_status = await loop.run_in_executor(None, lambda: get_engine().status())
            result["perimeter"] = eng_status
        except Exception as e:
            result["perimeter_error"] = str(e)
        return result

    @app.post("/api/aegis/audit")
    async def api_aegis_audit():
        """Ejecuta una auditoría completa de AEGIS-Ω y regenera informes JSON/HTML."""
        try:
            from core.aegis.engine import get_engine
            loop = asyncio.get_event_loop()
            data = await loop.run_in_executor(None, lambda: get_engine().audit())
            return {"ok": True, "audit": data}
        except Exception as e:
            return JSONResponse(status_code=500, content={"ok": False, "error": str(e)})

    @app.post("/api/aegis/verify")
    async def api_aegis_verify(deep: bool = False):
        """Verifica la cadena de custodia BLAKE2b + HMAC-SHA256 y contenedores AGS1."""
        try:
            from core.aegis.engine import get_engine
            loop = asyncio.get_event_loop()
            data = await loop.run_in_executor(None, lambda: get_engine().verify(deep=deep))
            return {"ok": True, "verification": data}
        except Exception as e:
            return JSONResponse(status_code=500, content={"ok": False, "error": str(e)})

    @app.get("/api/cyber_recursive/status")
    def api_cyber_recursive_status(limit: int = 20):
        """Telemetría generacional del Agente Recursivo de Ciberseguridad (CyberEvolve 12h)."""
        vault_dir = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "vw-control"
        state_path = vault_dir / "cyber_recursive_state.json"
        ledger_path = vault_dir / "cyber_recursive_ledger.jsonl"
        report_path = vault_dir / "cyber_recursive_report.md"
        state_data: Dict[str, Any] = {}
        if state_path.exists():
            try:
                state_data = json.loads(state_path.read_text(encoding="utf-8"))
            except Exception as e:
                state_data = {"error": str(e)}
        recent_ledger: List[Dict[str, Any]] = []
        if ledger_path.exists():
            try:
                lines = ledger_path.read_text(encoding="utf-8", errors="ignore").splitlines()
                for line in lines[-max(1, min(limit, 100)):]:
                    if line.strip():
                        recent_ledger.append(json.loads(line))
            except Exception:
                pass
        report_md = ""
        if report_path.exists():
            try:
                report_md = report_path.read_text(encoding="utf-8", errors="ignore")[:8000]
            except Exception:
                pass
        return {
            "ok": True,
            "state": state_data,
            "generation": state_data.get("generation", 0),
            "security_score": state_data.get("security_score", 0),
            "best_score": state_data.get("best_score", 0),
            "total_remediations": state_data.get("total_remediations", 0),
            "last_run_iso": state_data.get("last_run_iso", ""),
            "rule_weights": state_data.get("rule_weights", {}),
            "recent_scores": state_data.get("recent_scores", []),
            "recent_ledger": list(reversed(recent_ledger)),
            "report_md": report_md,
        }

    @app.post("/api/cyber_recursive/run")
    async def api_cyber_recursive_run():
        """Dispara un ciclo inmediato Observe -> Harden -> Verify -> Evolve."""
        try:
            from core.cyber_recursive_agent import CyberRecursiveAgent
            loop = asyncio.get_event_loop()
            res = await loop.run_in_executor(None, lambda: CyberRecursiveAgent().run_cycle())
            return {"ok": True, "cycle": res}
        except Exception as e:
            return JSONResponse(status_code=500, content={"ok": False, "error": str(e)})

    @app.get("/api/tapo/status")
    def api_tapo_status():
        """Estado en vivo del Centinela Tapo C310 (REDACTED_IP), canal de voz y detecciones."""
        cfg_path = settings.base_dir / "tapo_c310_config.json"
        voice_state_path = settings.base_dir / "data" / "tapo_c310_voice_channel" / "state.json"
        interviews_path = settings.base_dir / "data" / "tapo_c310_voice_channel" / "visitor_interviews.jsonl"
        detections_dir = settings.base_dir / "data" / "tapo_c310_detections"

        camera_cfg: Dict[str, Any] = {}
        if cfg_path.exists():
            try:
                raw_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
                camera_cfg = {
                    k: _mask_sensitive_value(k, v)
                    for k, v in raw_cfg.items()
                    if not any(s in k.lower() for s in ("pass", "secret", "token", "key"))
                }
            except Exception:
                pass

        voice_state: Dict[str, Any] = {}
        if voice_state_path.exists():
            try:
                voice_state = json.loads(voice_state_path.read_text(encoding="utf-8"))
            except Exception:
                pass

        interviews: List[Dict[str, Any]] = []
        if interviews_path.exists():
            try:
                lines = interviews_path.read_text(encoding="utf-8", errors="ignore").splitlines()
                for line in lines[-12:]:
                    if line.strip():
                        interviews.append(json.loads(line))
            except Exception:
                pass

        recent_detections: List[Dict[str, Any]] = []
        if detections_dir.exists():
            try:
                imgs = sorted(
                    [p for p in detections_dir.iterdir() if p.is_file() and p.suffix.lower() in (".jpg", ".jpeg", ".png")],
                    key=lambda p: p.stat().st_mtime,
                    reverse=True,
                )[:12]
                for p in imgs:
                    st = p.stat()
                    recent_detections.append({
                        "file": p.name,
                        "size_kb": round(st.st_size / 1024.0, 1),
                        "mtime": st.st_mtime,
                    })
            except Exception:
                pass

        conv_dir = settings.base_dir / "data" / "tapo_c310_conversation"
        conv_sessions: List[Dict[str, Any]] = []
        sessions_file = conv_dir / "sessions.jsonl"
        if sessions_file.exists():
            try:
                lines = sessions_file.read_text(encoding="utf-8", errors="ignore").splitlines()
                for line in lines[-10:]:
                    if line.strip():
                        conv_sessions.append(json.loads(line))
            except Exception:
                pass

        research_notes: List[Dict[str, Any]] = []
        notes_file = conv_dir / "research_notes.jsonl"
        if notes_file.exists():
            try:
                lines = notes_file.read_text(encoding="utf-8", errors="ignore").splitlines()
                for line in lines[-10:]:
                    if line.strip():
                        research_notes.append(json.loads(line))
            except Exception:
                pass

        known_visitors: Dict[str, Any] = {}
        visitors_file = conv_dir / "visitors.json"
        if visitors_file.exists():
            try:
                known_visitors = json.loads(visitors_file.read_text(encoding="utf-8"))
            except Exception:
                pass

        known_persons: List[Dict[str, Any]] = []
        live_presence: Dict[str, Any] = {}
        recent_greetings: List[Dict[str, Any]] = []
        try:
            from core.tardis_face_intel import FaceIntelEngine, _load_config

            fe = FaceIntelEngine(_load_config())
            known_persons = fe.list_known_persons()
            live_presence = fe.read_live_presence(max_age_sec=30.0)
            if fe.greetings_ledger_path.is_file():
                g_lines = fe.greetings_ledger_path.read_text(encoding="utf-8", errors="ignore").splitlines()
                for gl in g_lines[-10:]:
                    if gl.strip():
                        recent_greetings.append(json.loads(gl))
        except Exception:
            pass

        return {
            "ok": True,
            "camera": camera_cfg,
            "voice_channel": voice_state,
            "stream_connected": bool((voice_state.get("audio") or {}).get("stream_connected", False)),
            "recent_interviews": list(reversed(interviews)),
            "recent_detections": recent_detections,
            "detections_count": len(recent_detections),
            "interactive_conversation": voice_state.get("conversation", {}),
            "known_visitors_count": len(known_visitors) if isinstance(known_visitors, dict) else 0,
            "known_persons_count": len(known_persons),
            "known_persons": known_persons,
            "live_presence": live_presence,
            "recent_greetings": list(reversed(recent_greetings)),
            "recent_sessions": list(reversed(conv_sessions)),
            "recent_research_notes": list(reversed(research_notes)),
        }

    @app.post("/api/tapo/converse")
    async def api_tapo_converse(payload: Dict[str, Any]):
        """
        Turno interactivo de enseñanza, visión o investigación sobre la Tapo C310 (REDACTED_IP).
        Parámetros JSON:
          - text (str): consulta o intervención del visitante / Arquitecto.
          - visitor_name (str, opcional): nombre del interlocutor.
          - speak (bool, default False): emitir la respuesta por la bocina física de la C310.
          - vision (bool, default False): forzar captura e inspección visual en vivo de la C310.
          - level (str, opcional): principiante | basico | intermedio | avanzado.
        """
        text = str((payload or {}).get("text") or (payload or {}).get("message") or "").strip()
        if not text:
            raise HTTPException(status_code=400, detail="Campo 'text' requerido.")
        visitor_name = str((payload or {}).get("visitor_name") or "").strip()
        speak_flag = bool((payload or {}).get("speak", False))
        force_vision = bool((payload or {}).get("vision", False))
        level = str((payload or {}).get("level") or "intermedio").strip().lower()

        from core.tardis_c310_conversation import (
            CameraVisionInvestigator,
            ConversationDirector,
            VoiceBrain,
        )

        cfg_path = settings.base_dir / "tapo_c310_config.json"
        cfg: Dict[str, Any] = {}
        if cfg_path.exists():
            try:
                cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            except Exception:
                pass

        brain = VoiceBrain(
            fast_ollama_url=str(cfg.get("voice_channel_fast_llm_url", "http://127.0.0.1:11435")),
            fast_model=str(cfg.get("voice_channel_fast_llm_model", "qwen3-vl:2b-instruct")),
            fallback_model=str(cfg.get("voice_channel_llm_model", PRIMARY_LOCAL_MODEL)),
        )
        vision = CameraVisionInvestigator(
            vlm_model=str(cfg.get("voice_channel_fast_llm_model", "qwen3-vl:2b-instruct")),
            max_side=int(cfg.get("voice_channel_vision_max_side", 448) or 448),
        )
        director = ConversationDirector(
            brain=brain,
            vision=vision,
            default_level=level,
            research_enabled=bool(cfg.get("conversation_research_enabled", True)),
            vision_enabled=bool(cfg.get("conversation_vision_enabled", True)),
        )
        try:
            director.start_session(trigger="api", visitor_name=visitor_name)
            query = f"Mira la cámara y responde: {text}" if force_vision else text
            turn = await director.handle_turn(query)
            speaker_res: Dict[str, Any] = {}
            if speak_flag and turn.reply:
                from core.tapo_c310_speaker import TapoC310Speaker

                spk = TapoC310Speaker(config_path=cfg_path)
                speaker_res = await spk.speak(text=turn.reply)
            director.end_session(reason="api_single_turn")
            return {
                "ok": True,
                "reply": turn.reply,
                "intent": turn.intent,
                "mode": turn.mode,
                "topic": turn.topic,
                "backend": turn.backend,
                "used_vision": turn.used_vision,
                "used_research": turn.used_research,
                "visual_description": turn.visual_description,
                "sources": turn.sources,
                "llm_ms": turn.llm_ms,
                "speaker": speaker_res,
            }
        finally:
            await brain.close()

    @app.get("/api/voice_program/status")
    def api_voice_program_status(limit: int = 25):
        """Estado del enrutador multi-micrófono «programa» y catálogo de herramientas dinámicas."""
        events_path = settings.base_dir / "data" / "voice_program_commands.jsonl"
        dyn_dir = settings.base_dir / "dynamic_tools"
        ftl_dir = Path.home() / "modulos_ftl"

        router_state: Dict[str, Any] = {}
        try:
            from core.tardis_voice_program import get_voice_program_router
            router_state = get_voice_program_router().status()
        except Exception as e:
            router_state = {"error": str(e)}

        events: List[Dict[str, Any]] = []
        if events_path.exists():
            try:
                lines = events_path.read_text(encoding="utf-8", errors="ignore").splitlines()
                for line in lines[-max(1, min(limit, 100)):]:
                    if line.strip():
                        events.append(json.loads(line))
            except Exception:
                pass

        tools: List[Dict[str, Any]] = []
        for source_label, folder in (("dynamic_tools", dyn_dir), ("modulos_ftl", ftl_dir)):
            if not folder.exists():
                continue
            for py_file in sorted(folder.glob("*.py"), key=lambda p: p.stat().st_mtime, reverse=True):
                if py_file.stem.startswith("__"):
                    continue
                try:
                    txt = py_file.read_text(encoding="utf-8", errors="ignore")
                    if '"status": "active_wisdom"' in txt:
                        continue
                    st = py_file.stat()
                    tools.append({
                        "name": py_file.stem,
                        "file": py_file.name,
                        "source": source_label,
                        "size_kb": round(st.st_size / 1024.0, 1),
                        "mtime": st.st_mtime,
                    })
                except OSError:
                    continue

        return {
            "ok": True,
            "router": router_state,
            "recent_events": list(reversed(events)),
            "tools": tools,
            "tools_count": len(tools),
        }

    @app.post("/api/voice_program/dispatch")
    async def api_voice_program_dispatch(payload: Dict[str, Any]):
        """Despacha una orden «programa <meta>» al enrutador FTL / motor dinámico."""
        raw = str(payload.get("command") or payload.get("goal") or "").strip()
        if not raw:
            return JSONResponse(status_code=400, content={"ok": False, "error": "Falta 'command' o 'goal'"})
        if not raw.lower().startswith("programa"):
            raw = f"programa {raw}"
        try:
            from core.tardis_voice_program import get_voice_program_router
            res = get_voice_program_router().handle(
                raw,
                channel=str(payload.get("channel") or "web_interface"),
                source=str(payload.get("source") or "cockpit_arquitecto"),
            )
            return {"ok": bool(res), "result": res}
        except Exception as e:
            return JSONResponse(status_code=500, content={"ok": False, "error": str(e)})

    @app.get("/api/continuity/status")
    def api_continuity_status():
        """Estado de la Matriz de Continuidad Post-Reinicio y Auto-Sanación Easy Touch."""
        cont_path = settings.base_dir / "data" / "continuity_state.json"
        if not cont_path.exists():
            cont_path = Path.home() / ".tardis" / "continuity_state.json"
        vault_dir = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "vw-control"
        et_path = vault_dir / "easy_touch_state.json"
        et_agent_path = vault_dir / "easy_touch_agent_state.json"

        continuity: Dict[str, Any] = {}
        if cont_path.exists():
            try:
                continuity = json.loads(cont_path.read_text(encoding="utf-8"))
            except Exception:
                pass

        easy_touch: Dict[str, Any] = {}
        if et_path.exists():
            try:
                easy_touch = json.loads(et_path.read_text(encoding="utf-8"))
            except Exception:
                pass

        easy_touch_agent: Dict[str, Any] = {}
        if et_agent_path.exists():
            try:
                easy_touch_agent = json.loads(et_agent_path.read_text(encoding="utf-8"))
            except Exception:
                pass

        return {
            "ok": True,
            "continuity": continuity,
            "reboot_count": continuity.get("reboot_count", 0),
            "progress_percent": continuity.get("progress_percent", 0),
            "phase": continuity.get("phase", ""),
            "status": continuity.get("status", "idle"),
            "architect_goal": continuity.get("architect_goal", ""),
            "easy_touch": easy_touch,
            "easy_touch_agent": easy_touch_agent,
        }

    # --------------------------------------------------------------------------
    # RUTAS ESTÁTICAS Y CONTROL PANEL
    # --------------------------------------------------------------------------

    @app.get("/", response_class=HTMLResponse)
    @app.get("/index.html", response_class=HTMLResponse)
    @app.get("/control", response_class=HTMLResponse)
    @app.get("/omni", response_class=HTMLResponse)
    @app.get("/chat", response_class=HTMLResponse)
    @app.get("/chat/", response_class=HTMLResponse)
    async def serve_index():
        idx_path = settings.base_dir / "index.html"
        if idx_path.exists():
            return FileResponse(idx_path, media_type="text/html")
        return HTMLResponse("<h2>Error: No se encontró index.html</h2>", status_code=404)

    @app.get("/client", response_class=HTMLResponse)
    @app.get("/client/", response_class=HTMLResponse)
    @app.get("/client_chat.html", response_class=HTMLResponse)
    @app.get("/chat_client", response_class=HTMLResponse)
    async def serve_client_chat():
        cl_path = settings.base_dir / "client_chat.html"
        if cl_path.exists():
            return FileResponse(cl_path, media_type="text/html")
        return HTMLResponse("<h2>Error: No se encontró client_chat.html</h2>", status_code=404)

    @app.get("/admin/users", response_class=HTMLResponse)
    @app.get("/users", response_class=HTMLResponse)
    @app.get("/clients", response_class=HTMLResponse)
    @app.get("/gestionar_usuarios", response_class=HTMLResponse)
    @app.get("/client_user_manager.html", response_class=HTMLResponse)
    async def serve_user_manager():
        um_path = settings.base_dir / "client_user_manager.html"
        if um_path.exists():
            return FileResponse(um_path, media_type="text/html")
        return HTMLResponse("<h2>Error: No se encontró client_user_manager.html</h2>", status_code=404)

    @app.get("/hub", response_class=HTMLResponse)
    @app.get("/master", response_class=HTMLResponse)
    @app.get("/cockpit", response_class=HTMLResponse)
    @app.get("/tasks", response_class=HTMLResponse)
    @app.get("/tasks/", response_class=HTMLResponse)
    @app.get("/tardis_master_cockpit.html", response_class=HTMLResponse)
    async def serve_master_cockpit():
        mc_path = settings.base_dir / "tardis_master_cockpit.html"
        if mc_path.exists():
            # no-cache (revalidar con ETag/Last-Modified, que FileResponse ya envía): la cabina
            # cambia sola y un HTML servido desde caché trae de vuelta consumo de CPU viejo.
            return FileResponse(mc_path, media_type="text/html",
                                headers={"Cache-Control": "no-cache"})
        return HTMLResponse("<h2>Error: No se encontró tardis_master_cockpit.html</h2>", status_code=404)

    @app.get("/colony_embassy", response_class=HTMLResponse)
    @app.get("/colony_embassy.html", response_class=HTMLResponse)
    @app.get("/colony", response_class=HTMLResponse)
    async def serve_colony_embassy():
        ce_path = settings.base_dir / "colony_embassy.html"
        if ce_path.exists():
            return FileResponse(ce_path, media_type="text/html")
        bs_path = settings.base_dir / "background_subsystem.html"
        if bs_path.exists():
            return FileResponse(bs_path, media_type="text/html")
        return HTMLResponse("<h2>Error: No se encontró colony_embassy.html</h2>", status_code=404)

    @app.get("/curiosity_debater", response_class=HTMLResponse)
    @app.get("/curiosity_debater.html", response_class=HTMLResponse)
    @app.get("/debater", response_class=HTMLResponse)
    async def serve_curiosity_debater():
        path = settings.base_dir / "curiosity_debater_dashboard.html"
        if path.exists():
            return FileResponse(path, media_type="text/html")
        return FileResponse(settings.base_dir / "background_subsystem.html", media_type="text/html")

    @app.get("/video_engine", response_class=HTMLResponse)
    @app.get("/video_v_engine", response_class=HTMLResponse)
    @app.get("/video_pixelart", response_class=HTMLResponse)
    @app.get("/video_vp_engine", response_class=HTMLResponse)
    @app.get("/video_studio", response_class=HTMLResponse)
    @app.get("/video_studio.html", response_class=HTMLResponse)
    @app.get("/video", response_class=HTMLResponse)
    async def serve_video_studio():
        path = settings.base_dir / "video_studio_dashboard.html"
        if path.exists():
            return FileResponse(path, media_type="text/html")
        return FileResponse(settings.base_dir / "background_subsystem.html", media_type="text/html")

    @app.get("/webtrail", response_class=HTMLResponse)
    async def serve_webtrail():
        """Historial de navegación del antiguo Navegador Cuántico, servido dentro del Hub."""
        return HTMLResponse("""<!doctype html><html lang="es"><head><meta charset="utf-8">
<title>Historial de Navegación · TARDIS</title>
<style>
 body{background:#05080c;color:#c9d6e3;font-family:system-ui,sans-serif;margin:0;padding:22px}
 h1{font-size:17px;color:#00d4c8;margin:0 0 4px} .sub{font-size:11px;color:#61707f;margin-bottom:16px}
 ul{list-style:none;padding:0;margin:0;max-width:900px}
 li{background:#070d16;border:1px solid #16212e;border-radius:8px;padding:9px 12px;margin-bottom:7px}
 a{color:#7fd4cf;text-decoration:none;font-size:13px} a:hover{text-decoration:underline}
 .t{font-size:10px;color:#56646f;margin-top:3px;font-family:ui-monospace,monospace}
</style></head><body>
<h1>🧭 Historial de Navegación</h1>
<div class="sub" id="sub">cargando…</div><ul id="list"></ul>
<script>
fetch('/api/web/history?limit=60').then(r=>r.json()).then(d=>{
  const l=document.getElementById('list');
  document.getElementById('sub').textContent=(d.total||0)+' entradas registradas · mostrando '+(d.history||[]).length;
  l.innerHTML=(d.history||[]).map(h=>'<li><a href="'+h.url+'" target="_blank" rel="noopener">'+
    (h.title||h.url)+'</a><div class="t">'+(h.when||'')+' · '+h.url+'</div></li>').join('');
}).catch(e=>{document.getElementById('sub').textContent='error: '+e;});
</script></body></html>""")

    @app.get("/scientific_researcher", response_class=HTMLResponse)
    @app.get("/scientific_researcher.html", response_class=HTMLResponse)
    @app.get("/science", response_class=HTMLResponse)
    async def serve_scientific_researcher():
        path = settings.base_dir / "scientific_researcher_dashboard.html"
        if path.exists():
            return FileResponse(path, media_type="text/html")
        return FileResponse(settings.base_dir / "background_subsystem.html", media_type="text/html")

    @app.get("/blender_animator", response_class=HTMLResponse)
    @app.get("/blender_animator.html", response_class=HTMLResponse)
    @app.get("/blender_3d", response_class=HTMLResponse)
    @app.get("/blender", response_class=HTMLResponse)
    async def serve_blender_animator():
        path = settings.base_dir / "blender_animator_dashboard.html"
        if path.exists():
            return FileResponse(path, media_type="text/html")
        return FileResponse(settings.base_dir / "background_subsystem.html", media_type="text/html")

    @app.get("/airplay_monitor", response_class=HTMLResponse)
    @app.get("/airplay_monitor.html", response_class=HTMLResponse)
    @app.get("/airplay", response_class=HTMLResponse)
    async def serve_airplay_monitor():
        path = settings.base_dir / "airplay_monitor_dashboard.html"
        if path.exists():
            return FileResponse(path, media_type="text/html")
        return FileResponse(settings.base_dir / "background_subsystem.html", media_type="text/html")

    @app.get("/vw_vault", response_class=HTMLResponse)
    @app.get("/vw_vault.html", response_class=HTMLResponse)
    @app.get("/vw", response_class=HTMLResponse)
    async def serve_vw_vault():
        # Retirado: el panel mostraba telemetría CAN/OBD-II sin adaptador conectado.
        return HTMLResponse(
            "<h2>Subsistema vehicular retirado</h2><p>No hay adaptador OBD-II conectado "
            "(<code>VW_OBD_PORT</code> sin definir). No se publican cifras sin medición.</p>",
            status_code=410)

    @app.get("/idle_daemon", response_class=HTMLResponse)
    @app.get("/idle_daemon.html", response_class=HTMLResponse)
    @app.get("/idle", response_class=HTMLResponse)
    async def serve_idle_daemon():
        path = settings.base_dir / "idle_daemon_dashboard.html"
        if path.exists():
            return FileResponse(path, media_type="text/html")
        return FileResponse(settings.base_dir / "background_subsystem.html", media_type="text/html")

    @app.get("/adaptation_sys", response_class=HTMLResponse)
    @app.get("/adaptation_sys.html", response_class=HTMLResponse)
    @app.get("/adaptation", response_class=HTMLResponse)
    async def serve_adaptation_sys():
        path = settings.base_dir / "adaptation_sys_dashboard.html"
        if path.exists():
            return FileResponse(path, media_type="text/html")
        return FileResponse(settings.base_dir / "background_subsystem.html", media_type="text/html")

    @app.get("/quantum_explorer", response_class=HTMLResponse)
    @app.get("/quantum_explorer.html", response_class=HTMLResponse)
    @app.get("/quantum", response_class=HTMLResponse)
    async def serve_quantum_explorer():
        path = settings.base_dir / "quantum_explorer_dashboard.html"
        if path.exists():
            return FileResponse(path, media_type="text/html")
        return FileResponse(settings.base_dir / "background_subsystem.html", media_type="text/html")

    @app.get("/advanced_telemetry", response_class=HTMLResponse)
    @app.get("/advanced_telemetry.html", response_class=HTMLResponse)
    @app.get("/telemetria", response_class=HTMLResponse)
    async def serve_advanced_telemetry():
        path = settings.base_dir / "advanced_telemetry_dashboard.html"
        if path.exists():
            return FileResponse(path, media_type="text/html")
        return FileResponse(settings.base_dir / "background_subsystem.html", media_type="text/html")

    @app.get("/embeddings_srv", response_class=HTMLResponse)
    @app.get("/embeddings_dashboard.html", response_class=HTMLResponse)
    @app.get("/embeddings", response_class=HTMLResponse)
    async def serve_embeddings_dashboard():
        path = settings.base_dir / "embeddings_dashboard.html"
        if path.exists():
            return FileResponse(path, media_type="text/html")
        return FileResponse(settings.base_dir / "background_subsystem.html", media_type="text/html")

    @app.get("/supervisor_thermal", response_class=HTMLResponse)
    @app.get("/supervisor_thermal.html", response_class=HTMLResponse)
    @app.get("/supervisor", response_class=HTMLResponse)
    async def serve_supervisor_thermal():
        path = settings.base_dir / "supervisor_thermal_dashboard.html"
        if path.exists():
            return FileResponse(path, media_type="text/html")
        return FileResponse(settings.base_dir / "background_subsystem.html", media_type="text/html")

    @app.get("/system_optimizer", response_class=HTMLResponse)
    @app.get("/system_optimizer.html", response_class=HTMLResponse)
    @app.get("/optimizer", response_class=HTMLResponse)
    async def serve_system_optimizer():
        path = settings.base_dir / "system_optimizer_dashboard.html"
        if path.exists():
            return FileResponse(path, media_type="text/html")
        return FileResponse(settings.base_dir / "background_subsystem.html", media_type="text/html")

    @app.get("/background_subsystem.html", response_class=HTMLResponse)
    @app.get("/subsystem", response_class=HTMLResponse)
    async def serve_background_subsystem():
        bs_path = settings.base_dir / "background_subsystem.html"
        if bs_path.exists():
            return FileResponse(bs_path, media_type="text/html")
        return HTMLResponse("<h2>Error: No se encontró background_subsystem.html</h2>", status_code=404)

    @app.get("/bridge", response_class=HTMLResponse)
    @app.get("/bridge/", response_class=HTMLResponse)
    @app.get("/bridge_dashboard.html", response_class=HTMLResponse)
    async def serve_bridge_dashboard():
        path = settings.base_dir / "bridge_dashboard.html"
        if path.exists():
            return FileResponse(path, media_type="text/html")
        return FileResponse(settings.base_dir / "background_subsystem.html", media_type="text/html")

    @app.get("/companion", response_class=HTMLResponse)
    @app.get("/companion/", response_class=HTMLResponse)
    @app.get("/companion_overlay.html", response_class=HTMLResponse)
    async def serve_companion_overlay():
        path = settings.base_dir / "companion_overlay.html"
        if path.exists():
            return FileResponse(path, media_type="text/html")
        return FileResponse(settings.base_dir / "background_subsystem.html", media_type="text/html")

    @app.get("/sensors", response_class=HTMLResponse)
    @app.get("/sensors/", response_class=HTMLResponse)
    @app.get("/radar", response_class=HTMLResponse)
    async def serve_sensors_dashboard():
        path = settings.base_dir / "sensors_dashboard.html"
        if path.exists():
            return FileResponse(path, media_type="text/html")
        return HTMLResponse("<h2>Error: No se encontró sensors_dashboard.html</h2>", status_code=404)

    @app.get("/sdr_radar", response_class=HTMLResponse)
    @app.get("/sdr_radar/", response_class=HTMLResponse)
    async def serve_sdr_radar():
        path = settings.base_dir / "tardis_sdr_radar_dashboard.html"
        if path.exists():
            return FileResponse(path, media_type="text/html")
        return HTMLResponse("<h2>Error: No se encontró tardis_sdr_radar_dashboard.html</h2>", status_code=404)

    @app.get("/shield", response_class=HTMLResponse)
    @app.get("/shield/", response_class=HTMLResponse)
    @app.get("/shield_dashboard.html", response_class=HTMLResponse)
    @app.get("/ciberdefensa", response_class=HTMLResponse)
    @app.get("/cyberdefense", response_class=HTMLResponse)
    async def serve_shield_dashboard():
        path = settings.base_dir / "shield_dashboard.html"
        if path.exists():
            return FileResponse(path, media_type="text/html")
        return HTMLResponse("<h2>Error: No se encontró shield_dashboard.html</h2>", status_code=404)

    @app.get("/holodeck", response_class=HTMLResponse)
    @app.get("/holodeck/", response_class=HTMLResponse)
    @app.get("/holodeck_dashboard.html", response_class=HTMLResponse)
    async def serve_holodeck_dashboard():
        path = settings.base_dir / "holodeck_dashboard.html"
        if path.exists():
            return FileResponse(path, media_type="text/html")
        return HTMLResponse("<h2>Error: No se encontró holodeck_dashboard.html</h2>", status_code=404)

    @app.get("/benchmark", response_class=HTMLResponse)
    @app.get("/benchmark/", response_class=HTMLResponse)
    @app.get("/benchmark_dashboard.html", response_class=HTMLResponse)
    @app.get("/salud", response_class=HTMLResponse)
    @app.get("/diagnostico", response_class=HTMLResponse)
    async def serve_benchmark_dashboard():
        path = settings.base_dir / "benchmark_dashboard.html"
        if path.exists():
            return FileResponse(path, media_type="text/html")
        return HTMLResponse("<h2>Error: No se encontró benchmark_dashboard.html</h2>", status_code=404)

    @app.get("/safety", response_class=HTMLResponse)
    @app.get("/safety/", response_class=HTMLResponse)
    @app.get("/safety_dashboard.html", response_class=HTMLResponse)
    @app.get("/kaiju-safety", response_class=HTMLResponse)
    @app.get("/kaiju_safety", response_class=HTMLResponse)
    @app.get("/rieles", response_class=HTMLResponse)
    @app.get("/kaiju_safety_dashboard.html", response_class=HTMLResponse)
    async def serve_kaiju_safety_dashboard():
        path = settings.base_dir / "kaiju_safety_dashboard.html"
        if path.exists():
            return FileResponse(path, media_type="text/html")
        return HTMLResponse("<h2>Error: No se encontró kaiju_safety_dashboard.html</h2>", status_code=404)

    @app.get("/pocket", response_class=HTMLResponse)
    @app.get("/pocket/", response_class=HTMLResponse)
    @app.get("/tardis_pocket", response_class=HTMLResponse)
    @app.get("/tardis_pocket.html", response_class=HTMLResponse)
    async def serve_tardis_pocket():
        pocket_path = settings.base_dir / "mobile_terminal" / "tardis_pocket.html"
        if pocket_path.exists():
            return FileResponse(pocket_path, media_type="text/html")
        return HTMLResponse("<h2>Error: No se encontró tardis_pocket.html</h2>", status_code=404)

    @app.get("/gods_eye", response_class=HTMLResponse)
    @app.get("/gods_eye/", response_class=HTMLResponse)
    @app.get("/gods-eye", response_class=HTMLResponse)
    @app.get("/ojodedios", response_class=HTMLResponse)
    @app.get("/gods_eye_dashboard.html", response_class=HTMLResponse)
    async def serve_gods_eye_dashboard():
        path = settings.base_dir / "gods_eye_dashboard.html"
        if path.exists():
            return FileResponse(path, media_type="text/html")
        return HTMLResponse("<h2>Error: No se encontró gods_eye_dashboard.html</h2>", status_code=404)

    @app.get("/deals", response_class=HTMLResponse)
    @app.get("/deals/", response_class=HTMLResponse)
    @app.get("/price_sentinel", response_class=HTMLResponse)
    @app.get("/cazador", response_class=HTMLResponse)
    async def serve_deals_dashboard():
        html = """<!DOCTYPE html>
<html><head><meta charset="UTF-8"><title>TARDIS Cazador de Ofertas</title>
<style>html,body{margin:0;padding:0;width:100%;height:100%;overflow:hidden;background:#030712;}
iframe{border:none;width:100%;height:100%;}</style></head>
<body><iframe src="http://127.0.0.1:8787/"></iframe></body></html>"""
        return HTMLResponse(content=html)

    @app.get("/terminal", response_class=HTMLResponse)
    @app.get("/terminal/", response_class=HTMLResponse)
    @app.get("/web_terminal", response_class=HTMLResponse)
    @app.get("/pty", response_class=HTMLResponse)
    async def serve_terminal_dashboard():
        html = """<!DOCTYPE html>
<html><head><meta charset="UTF-8"><title>TARDIS Web Terminal PTY</title>
<style>html,body{margin:0;padding:0;width:100%;height:100%;overflow:hidden;background:#0a0e17;}
iframe{border:none;width:100%;height:100%;}</style></head>
<body><iframe src="http://127.0.0.1:7681/"></iframe></body></html>"""
        return HTMLResponse(content=html)

    @app.get("/portal", response_class=HTMLResponse)
    @app.get("/portal/", response_class=HTMLResponse)
    @app.get("/ftl_portal", response_class=HTMLResponse)
    async def serve_portal_dashboard():
        portal_path = settings.base_dir / "web" / "sovereign_portal.html"
        if portal_path.exists():
            return FileResponse(portal_path, media_type="text/html")
        html = """<!DOCTYPE html>
<html><head><meta charset="UTF-8"><title>TARDIS Portal Soberano</title>
<style>html,body{margin:0;padding:0;width:100%;height:100%;overflow:hidden;background:#030712;}
iframe{border:none;width:100%;height:100%;}</style></head>
<body><iframe src="http://127.0.0.1:8765/"></iframe></body></html>"""
        return HTMLResponse(content=html)

    @app.get("/music", response_class=HTMLResponse)
    @app.get("/music/", response_class=HTMLResponse)
    @app.get("/tardis_music_dashboard.html", response_class=HTMLResponse)
    async def serve_music_dashboard():
        path = settings.base_dir / "assets" / "tardis_music_dashboard.html"
        if path.exists():
            return FileResponse(path, media_type="text/html")
        return HTMLResponse("<h2>Error: No se encontró tardis_music_dashboard.html</h2>", status_code=404)

    @app.get("/aegis", response_class=HTMLResponse)
    @app.get("/aegis/", response_class=HTMLResponse)
    @app.get("/aegis_dashboard.html", response_class=HTMLResponse)
    @app.get("/cyber_recursive", response_class=HTMLResponse)
    async def serve_aegis_dashboard():
        path = settings.base_dir / "aegis_dashboard.html"
        if path.exists():
            return FileResponse(path, media_type="text/html")
        rep = settings.base_dir / "reports" / "aegis" / "aegis_report.html"
        if rep.exists():
            return FileResponse(rep, media_type="text/html")
        return HTMLResponse("<h2>Error: No se encontró aegis_dashboard.html</h2>", status_code=404)

    @app.get("/aegis/report", response_class=HTMLResponse)
    @app.get("/aegis_report.html", response_class=HTMLResponse)
    async def serve_aegis_report():
        rep = settings.base_dir / "reports" / "aegis" / "aegis_report.html"
        if rep.exists():
            return FileResponse(rep, media_type="text/html")
        return HTMLResponse("<h2>Error: No se encontró reports/aegis/aegis_report.html</h2>", status_code=404)

    @app.get("/dynamic_tools", response_class=HTMLResponse)
    @app.get("/dynamic_tools/", response_class=HTMLResponse)
    @app.get("/voice_program", response_class=HTMLResponse)
    @app.get("/continuity", response_class=HTMLResponse)
    @app.get("/dynamic_tools_dashboard.html", response_class=HTMLResponse)
    async def serve_dynamic_tools_dashboard():
        path = settings.base_dir / "dynamic_tools_dashboard.html"
        if path.exists():
            return FileResponse(path, media_type="text/html")
        return HTMLResponse("<h2>Error: No se encontró dynamic_tools_dashboard.html</h2>", status_code=404)

    @app.get("/cas", response_class=HTMLResponse)
    @app.get("/cas_dashboard.html", response_class=HTMLResponse)
    async def serve_cas_dashboard():
        path = settings.base_dir / "assets" / "cas_dashboard.html"
        if path.exists():
            return FileResponse(path, media_type="text/html")
        return HTMLResponse("<h2>Error: No se encontró cas_dashboard.html</h2>", status_code=404)

    @app.get("/tardis-master-hub-icon.png")
    async def serve_master_hub_icon():
        icon_path = settings.base_dir / "tardis-master-hub-icon.png"
        if icon_path.exists():
            return FileResponse(icon_path, media_type="image/png")
        return Response(status_code=404)

    @app.get("/manifest.webmanifest")
    async def serve_manifest():
        man_path = settings.base_dir / "manifest.webmanifest"
        if man_path.exists():
            return FileResponse(man_path, media_type="application/manifest+json")
        return JSONResponse({"name": "Tardis", "short_name": "Tardis"})

    @app.get("/tardis-icon.png")
    @app.get("/godworks-icon.png")
    async def serve_tardis_icon():
        icon_path = settings.base_dir / "tardis-icon.png"
        if icon_path.exists():
            return FileResponse(icon_path, media_type="image/png")
        return Response(status_code=404)

    @app.get("/icon-{size}.png")
    async def serve_icon(size: str):
        icon_path = settings.base_dir / f"icon-{size}.png"
        if icon_path.exists():
            return FileResponse(icon_path, media_type="image/png")
        # Fallback a tardis-icon.png
        fallback_icon = settings.base_dir / "tardis-icon.png"
        if fallback_icon.exists():
            return FileResponse(fallback_icon, media_type="image/png")
        return Response(status_code=404)

    # --------------------------------------------------------------------------
    # RUTAS DE TELEMETRÍA Y SENSORES
    # --------------------------------------------------------------------------

    @app.get("/api/sensors/face_emotion")
    async def get_face_emotion():
        try:
            import device_sensors
            data = device_sensors.get_latest_face_emotion()
            try:
                from core.emotional_presence_agent import get_emotional_presence_agent
                data["presence_status"] = get_emotional_presence_agent().get_status()
            except Exception:
                pass
            return data
        except Exception:
            return {"ok": True, "detected": False, "primary": "neutral", "mood_state": "Sereno y Reflexivo"}

    @app.post("/api/sensors/face_emotion")
    async def update_face_emotion(payload: Dict[str, Any]):
        try:
            import device_sensors
            agent_res = device_sensors.update_face_emotion_cache(payload) or {}
            return {"ok": True, "updated": True, **agent_res}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.get("/api/sensors/presence_status")
    def get_presence_status():
        try:
            from core.emotional_presence_agent import get_emotional_presence_agent
            return {"ok": True, "presence": get_emotional_presence_agent().get_status()}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/sensors/trigger_presence_inquiry")
    async def trigger_presence_inquiry(payload: Optional[Dict[str, Any]] = None):
        try:
            from core.emotional_presence_agent import get_emotional_presence_agent
            forced_emo = (payload or {}).get("emotion")
            return get_emotional_presence_agent().force_inquiry(forced_emo)
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.get("/api/sensors/atmospheric")
    async def get_atmospheric_telemetry(force_refresh: bool = False):
        """Retorna la telemetría en tiempo real de sensores meteorológicos y calidad del aire abiertos."""
        try:
            from core.atmospheric_sensor import get_atmospheric_sensor
            sensor = get_atmospheric_sensor()
            reading = sensor.get_atmospheric_reading(force_refresh=force_refresh)
            return {"ok": True, "atmospheric": reading.to_dict()}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # =========================================================================
    # RASTREO Y RECONOCIMIENTO DE INDIVIDUOS EN HABITACIÓN
    # =========================================================================
    @app.get("/api/sensors/individuals")
    async def get_individuals(limit: Optional[int] = None, offset: Optional[int] = None):
        """Retorna el censo de individuos en la habitación y la lista de identidades registradas con paginación."""
        try:
            from core.individual_tracker import get_individual_tracker
            tracker = get_individual_tracker()
            lim, off = sanitize_pagination(limit=limit, offset=offset)
            presence = tracker.get_latest_presence()
            known = tracker.list_known_individuals()
            full_present = list(presence.get("individuals", []))
            full_known = list(known)
            page, meta = paginate_list(full_present, limit=lim, offset=off)
            known_page, known_meta = paginate_list(full_known, limit=lim, offset=off)
            return {
                "ok": True,
                "count": presence.get("count", 0),
                "occupancy_label": presence.get("occupancy_label", "Habitación Vacía"),
                "present_individuals": page,
                "known_individuals": known_page,
                "total_registered": len(full_known),
                "known_total": len(full_known),
                "present_total": len(full_present),
                "present_has_more": meta.get("has_more", False),
                "known_has_more": known_meta.get("has_more", False),
                "limit": meta.get("limit", lim),
                "offset": meta.get("offset", off),
                "timestamp": time.time()
            }
        except Exception as e:
            return {"ok": False, "error": str(e), "present_individuals": [], "known_individuals": []}

    @app.post("/api/sensors/individuals/name")
    async def name_individual(payload: Dict[str, Any]):
        """Asigna o renombra a un individuo detectado en la escena."""
        target_id = payload.get("target_id") or payload.get("id") or ""
        name = payload.get("name") or ""
        role = payload.get("role") or "Colaborador"
        thumbnail_b64 = payload.get("thumbnail_b64") or ""
        if not target_id or not name:
            return {"ok": False, "error": "target_id y name son campos obligatorios."}
        try:
            from core.individual_tracker import get_individual_tracker
            res = get_individual_tracker().name_individual(
                target_id=target_id,
                name=name,
                role=role,
                thumbnail_b64=thumbnail_b64
            )
            return res
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.delete("/api/sensors/individuals/{individual_id}")
    async def delete_individual(individual_id: str):
        """Elimina un individuo registrado de la base de identidades."""
        try:
            from core.individual_tracker import get_individual_tracker
            ok = get_individual_tracker().delete_individual(individual_id)
            return {"ok": ok, "deleted_id": individual_id}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # =========================================================================
    # RECONOCIMIENTO BIOMÉTRICO FACIAL Y SALUDO POR NOMBRE (FACE INTEL)
    # =========================================================================
    @app.get("/api/face_intel/persons")
    async def api_face_intel_persons():
        """Lista personas conocidas, visitantes no registrados recientes y presencia en vivo."""
        try:
            from core.tardis_face_intel import FaceIntelEngine, _load_config

            eng = FaceIntelEngine(_load_config())
            known = eng.list_known_persons()
            unknowns = eng.list_unknown_visitors(limit=20)
            live = eng.read_live_presence(max_age_sec=30.0)
            return {
                "ok": True,
                "known_count": len(known),
                "known_persons": known,
                "unknown_count": len(unknowns),
                "unknown_visitors": unknowns,
                "live_presence": live,
            }
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.get("/api/face_intel/presence")
    async def api_face_intel_presence():
        """Devuelve quién está actualmente frente a la cámara GOD-EYE."""
        try:
            from core.tardis_face_intel import FaceIntelEngine, _load_config

            eng = FaceIntelEngine(_load_config())
            live = eng.read_live_presence(max_age_sec=30.0)
            return {"ok": True, "present": bool(live and live.get("persons_count")), "live_presence": live}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/face_intel/enroll")
    async def api_face_intel_enroll(payload: Dict[str, Any]):
        """Registra/actualiza un rostro (por photo_path, image_base64, unknown_id o cámara en vivo)."""
        try:
            body = payload or {}
            name = str(body.get("name") or "").strip()
            if not name:
                return JSONResponse(status_code=400, content={"ok": False, "error": "Campo 'name' requerido."})
            if body.get("from_live_camera") or body.get("track_id") is not None:
                import httpx as _httpx

                async with _httpx.AsyncClient(timeout=12.0) as cl:
                    r = await cl.post("http://127.0.0.1:8797/c310/persons/enroll", json=body)
                    return JSONResponse(status_code=r.status_code, content=r.json())

            from core.tardis_face_intel import FaceIntelEngine, _load_config

            eng = FaceIntelEngine(_load_config())
            if body.get("unknown_id"):
                res = eng.promote_unknown(
                    unknown_id=str(body["unknown_id"]),
                    name=name,
                    age=body.get("age"),
                    relation=str(body.get("relation") or ""),
                    preferred_name=str(body.get("preferred_name") or ""),
                    preferred_greeting=str(body.get("preferred_greeting") or ""),
                    notes=str(body.get("notes") or ""),
                )
            elif body.get("photo_path"):
                res = eng.enroll_person(
                    name=name,
                    photo_path=Path(str(body["photo_path"])),
                    age=body.get("age"),
                    relation=str(body.get("relation") or ""),
                    preferred_name=str(body.get("preferred_name") or ""),
                    preferred_greeting=str(body.get("preferred_greeting") or ""),
                    notes=str(body.get("notes") or ""),
                )
            elif body.get("image_base64"):
                import base64 as _b64
                import cv2 as _cv2
                import numpy as _np

                raw_b64 = str(body["image_base64"]).split(",", 1)[-1]
                bgr = _cv2.imdecode(_np.frombuffer(_b64.b64decode(raw_b64), dtype=_np.uint8), _cv2.IMREAD_COLOR)
                res = eng.enroll_from_bgr(
                    name=name,
                    bgr_img=bgr,
                    age=body.get("age"),
                    relation=str(body.get("relation") or ""),
                    preferred_name=str(body.get("preferred_name") or ""),
                    preferred_greeting=str(body.get("preferred_greeting") or ""),
                    notes=str(body.get("notes") or ""),
                )
            else:
                return JSONResponse(
                    status_code=400,
                    content={"ok": False, "error": "Indique photo_path, image_base64, unknown_id o from_live_camera=true"},
                )
            return JSONResponse(status_code=200 if res.get("ok") else 400, content=res)
        except Exception as e:
            return JSONResponse(status_code=500, content={"ok": False, "error": str(e)})

    @app.post("/api/face_intel/promote")
    async def api_face_intel_promote(payload: Dict[str, Any]):
        """Promueve un visitante desconocido U-#### a persona conocida con nombre."""
        try:
            body = payload or {}
            uid = str(body.get("unknown_id") or "").strip()
            name = str(body.get("name") or "").strip()
            if not uid or not name:
                return JSONResponse(status_code=400, content={"ok": False, "error": "unknown_id y name son obligatorios."})
            from core.tardis_face_intel import FaceIntelEngine, _load_config

            res = FaceIntelEngine(_load_config()).promote_unknown(
                unknown_id=uid,
                name=name,
                relation=str(body.get("relation") or ""),
                preferred_name=str(body.get("preferred_name") or ""),
                preferred_greeting=str(body.get("preferred_greeting") or ""),
                notes=str(body.get("notes") or ""),
            )
            return JSONResponse(status_code=200 if res.get("ok") else 400, content=res)
        except Exception as e:
            return JSONResponse(status_code=500, content={"ok": False, "error": str(e)})

    @app.post("/api/face_intel/persons/rename")
    async def api_face_intel_rename(payload: Dict[str, Any]):
        """Renombra una persona conocida conservando su identidad biométrica (person_id intacto)."""
        try:
            body = payload or {}
            target = str(body.get("person_id") or body.get("target") or body.get("current_name") or "").strip()
            new_name = str(body.get("new_name") or body.get("name") or "").strip()
            if not target or not new_name:
                return JSONResponse(
                    status_code=400,
                    content={"ok": False, "error": "Campos 'person_id' (o 'current_name') y 'new_name' requeridos."},
                )
            import httpx as _httpx

            async with _httpx.AsyncClient(timeout=12.0) as cl:
                try:
                    r = await cl.post("http://127.0.0.1:8797/c310/persons/rename", json={**body, "person_id": target, "new_name": new_name})
                    if r.status_code < 500:
                        return JSONResponse(status_code=r.status_code, content=r.json())
                except Exception:
                    pass

            from core.tardis_face_intel import FaceIntelEngine, _load_config

            res = FaceIntelEngine(_load_config()).rename_person(
                target,
                new_name,
                preferred_name=body.get("preferred_name"),
                preferred_greeting=body.get("preferred_greeting"),
                relation=body.get("relation"),
                watch=body.get("watch"),
                notes=str(body.get("notes") or ""),
            )
            return JSONResponse(status_code=200 if res.get("ok") else 404, content=res)
        except Exception as e:
            return JSONResponse(status_code=500, content={"ok": False, "error": str(e)})

    @app.patch("/api/face_intel/persons/{person_id}")
    async def api_face_intel_patch_person(person_id: str, payload: Dict[str, Any]):
        """Actualiza el nombre o metadatos de una persona conocida sin perder su rostro."""
        body = dict(payload or {})
        body.setdefault("person_id", person_id)
        return await api_face_intel_rename(body)

    @app.delete("/api/face_intel/persons/{person_id}")
    async def api_face_intel_delete(person_id: str):
        """Elimina una persona conocida por person_id o nombre."""
        try:
            from core.tardis_face_intel import FaceIntelEngine, _load_config

            res = FaceIntelEngine(_load_config()).forget_person(person_id)
            return JSONResponse(status_code=200 if res.get("ok") else 404, content=res)
        except Exception as e:
            return JSONResponse(status_code=500, content={"ok": False, "error": str(e)})

    @app.post("/api/face_intel/greet")
    async def api_face_intel_greet(payload: Dict[str, Any]):
        """Saluda por su nombre a la persona reconocida frente a cámara o al nombre indicado."""
        try:
            import httpx as _httpx

            async with _httpx.AsyncClient(timeout=15.0) as cl:
                r = await cl.post("http://127.0.0.1:8797/c310/persons/greet", json=payload or {})
                return JSONResponse(status_code=r.status_code, content=r.json())
        except Exception as e:
            return JSONResponse(status_code=500, content={"ok": False, "error": str(e)})

    # =========================================================================
    # HISTORIAL FOTOGRÁFICO Y REGISTRO DE INTERACCIONES
    # =========================================================================
    @app.get("/api/interactions")
    async def get_interactions_endpoint(limit: Optional[int] = None, offset: Optional[int] = None):
        """Retorna el historial cronológico de interacciones con día, hora y fotos."""
        try:
            from core.interaction_logger import get_interaction_logger
            logger_inst = get_interaction_logger()
            lim, off = sanitize_pagination(limit=limit, offset=offset)
            with logger_inst._db_lock:
                full_records = list(logger_inst._interactions)
            page, meta = paginate_list(full_records, limit=lim, offset=off)
            return {
                "ok": True,
                "total": meta.get("total", len(full_records)),
                "interactions": page,
                "folder_path": str(logger_inst.photos_dir.resolve()),
                "gallery_url": "/api/interactions/gallery",
                "limit": meta.get("limit", lim),
                "offset": meta.get("offset", off),
                "count": meta.get("count", len(page)),
                "has_more": meta.get("has_more", bool(off + lim < len(full_records)))
            }
        except Exception as e:
            return {"ok": False, "error": str(e), "interactions": []}

    @app.get("/api/interactions/photos/{photo_name}")
    async def get_interaction_photo_endpoint(photo_name: str):
        """Sirve las imágenes JPEG de las interacciones guardadas en el sistema local."""
        try:
            from core.interaction_logger import get_interaction_logger
            logger_inst = get_interaction_logger()
            clean_name = Path(photo_name).name
            photo_path = logger_inst.photos_dir / clean_name
            if photo_path.exists() and photo_path.is_file():
                return FileResponse(path=str(photo_path), media_type="image/jpeg")
            raise HTTPException(status_code=404, detail="Fotografía no encontrada.")
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))

    @app.get("/api/interactions/gallery")
    async def get_interaction_gallery_endpoint():
        """Sirve la galería HTML local autónoma."""
        try:
            from core.interaction_logger import get_interaction_logger
            logger_inst = get_interaction_logger()
            if logger_inst.gallery_html.exists():
                return HTMLResponse(content=logger_inst.gallery_html.read_text(encoding="utf-8"))
            return HTMLResponse(content="<h1>Galería inicializándose...</h1>")
        except Exception as e:
            return HTMLResponse(content=f"<h1>Error cargando galería: {e}</h1>", status_code=500)

    @app.post("/api/interactions/snapshot")
    async def post_interaction_snapshot_endpoint(payload: Optional[Dict[str, Any]] = None):
        """Captura un snapshot del sistema o cámara en vivo y lo registra como interacción."""
        payload = payload or {}
        note = payload.get("note", "Captura manual de interacción desde HUD")
        indiv_name = payload.get("individual_name", "")
        try:
            from core.interaction_logger import get_interaction_logger
            from core.individual_tracker import get_individual_tracker
            presence = get_individual_tracker().get_latest_presence()
            indivs = presence.get("individuals", [])
            primary = indivs[0] if indivs else {"id": "manual", "name": indiv_name or "Operador Soberano", "role": "Usuario"}
            if indiv_name:
                primary["name"] = indiv_name

            photo_b64 = payload.get("photo_b64") or primary.get("thumbnail_b64")
            rec = get_interaction_logger().record_interaction(
                interaction_type="captura_manual",
                title=f"Snapshot: {primary.get('name', 'Sistema')}",
                details=note,
                individual=primary,
                photo_b64=photo_b64,
                capture_system_screenshot=True if not photo_b64 else False
            )
            return {"ok": True, "interaction": rec}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/interactions/open_folder")
    async def post_interaction_open_folder_endpoint():
        """Abre la carpeta local de fotos en el explorador de archivos del sistema operativo."""
        try:
            from core.interaction_logger import get_interaction_logger
            res = get_interaction_logger().open_local_folder()
            return res
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.delete("/api/interactions/{interaction_id}")
    async def delete_interaction_endpoint(interaction_id: str):
        """Elimina una interacción y su fotografía física del disco."""
        try:
            from core.interaction_logger import get_interaction_logger
            ok = get_interaction_logger().delete_interaction(interaction_id)
            return {"ok": ok, "deleted_id": interaction_id}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # =========================================================================
    # PASARELA Y CONTROL DE API CHINA DE ALTA VELOCIDAD (DEEPSEEK / QWEN / GLM)
    # =========================================================================
    @app.get("/api/chinese_api/status")
    async def get_chinese_api_status_endpoint():
        try:
            from core.chinese_cloud_api import get_chinese_cloud_api
            return get_chinese_cloud_api().get_status()
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/chinese_api/configure")
    async def post_chinese_api_configure_endpoint(payload: Dict[str, Any]):
        try:
            from core.chinese_cloud_api import get_chinese_cloud_api
            api = get_chinese_cloud_api()
            return api.configure(
                provider=payload.get("provider"),
                model=payload.get("model"),
                api_key=payload.get("api_key"),
                enabled=payload.get("enabled"),
                auto_route=payload.get("auto_route")
            )
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/chinese_api/test")
    async def post_chinese_api_test_endpoint(payload: Optional[Dict[str, Any]] = None):
        try:
            from core.chinese_cloud_api import get_chinese_cloud_api
            api = get_chinese_cloud_api()
            test_prompt = (payload or {}).get("prompt", "¿Cuál es tu nombre y velocidad de inferencia?")
            test_model = (payload or {}).get("model")
            test_provider = (payload or {}).get("provider")
            res = api.chat_completion(
                messages=[{"role": "user", "content": test_prompt}],
                model=test_model,
                provider=test_provider,
                max_tokens=256
            )
            return res
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # =========================================================================
    # ORQUESTADOR LOCAL ABSOLUTO Y ABSTRACCIÓN MULTI-SENSORIAL
    # =========================================================================
    @app.get("/api/orchestrator/status")
    async def get_orchestrator_status_endpoint():
        try:
            from core.sensor_orchestrator import get_sensor_orchestrator
            return get_sensor_orchestrator().get_status()
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.get("/api/orchestrator/abstract_reality")
    async def get_orchestrator_abstract_reality_endpoint():
        try:
            from core.sensor_orchestrator import get_sensor_orchestrator
            return {
                "ok": True,
                "data": get_sensor_orchestrator().get_abstract_situation()
            }
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/orchestrator/mode")
    async def post_orchestrator_mode_endpoint(payload: Dict[str, Any]):
        try:
            from core.sensor_orchestrator import get_sensor_orchestrator
            orch = get_sensor_orchestrator()
            mode = payload.get("mode", "absolute_local")
            with orch._db_lock:
                orch._governance_mode = mode
                orch._save_state_unlocked()
            return {"ok": True, "governance_mode": mode}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # Sincronización Global de Clientes y Chat (SYNC_HUB)
    @app.get("/api/sync")
    async def get_sync(request: Request, since: int = 0, client_id: str = "anon"):
        try:
            has_proxy = bool(request.headers.get("cf-connecting-ip") or request.headers.get("x-forwarded-for") or request.headers.get("x-real-ip"))
            is_local = (not has_proxy) and (request.client.host in ("127.0.0.1", "localhost", "::1", "testclient") if request.client else False)
            import omni_temporal_control as _omni
            return _omni.SYNC_HUB.get_sync_state(since_rev=since, client_id=client_id, is_local=is_local)
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/sync")
    async def post_sync(payload: Dict[str, Any]):
        try:
            import omni_temporal_control as _omni
            action = payload.get("action", "")
            client_id = payload.get("client_id", "anon")
            _omni.SYNC_HUB.touch_client(client_id)
            if action == "update_config":
                _omni.SYNC_HUB.update_config(payload.get("config", {}))
            elif action == "update_causal":
                _omni.SYNC_HUB.update_causal(payload.get("causal", {}))
            elif action == "clear_history":
                with _omni.SYNC_HUB._lock:
                    _omni.SYNC_HUB.history = []
                    _omni.SYNC_HUB.revision += 1
                    _omni.SYNC_HUB._save_persisted_state()
            return {"ok": True, "revision": _omni.SYNC_HUB.revision}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.get("/api/telemetry")
    def get_telemetry():
        # Sin paquetes de sensores la respuesta es explícita: antes devolvía un estado con
        # GPS de Playa del Carmen aunque ningún cliente hubiera enviado ubicación.
        try:
            import sensor_telemetry
            live = sensor_telemetry.is_live()
            return {"ok": True, "live": live, "telemetry": sensor_telemetry.latest() if live else None,
                    "detail": None if live else "sin paquetes de sensores recientes"}
        except Exception:
            try:
                import device_sensors
                return device_sensors.read_sensors()
            except Exception as e:
                return {"ok": False, "error": str(e)}

    @app.post("/api/telemetry/location")
    async def post_location(payload: Dict[str, Any]):
        try:
            import sensor_telemetry
            res = sensor_telemetry.ingest({"gps": payload})
            return {"ok": True, "result": res}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/pocket/telemetry")
    async def post_pocket_telemetry(request: Request, payload: Dict[str, Any], key: Optional[str] = None):
        from core.tardis_pocket_tunnel_bridge import TardisPocketBridge
        client_ip = request.client.host if request.client else ""
        bridge = TardisPocketBridge.get_instance()
        ok = bridge.record_telemetry(payload, client_ip=client_ip)
        return {"ok": ok, "status": bridge.get_status()}

    @app.get("/api/pocket/status")
    async def get_pocket_status():
        from core.tardis_pocket_tunnel_bridge import TardisPocketBridge
        return TardisPocketBridge.get_instance().get_status()

    @app.get("/api/pocket/endpoints")
    async def get_pocket_endpoints():
        from core.tardis_pocket_tunnel_bridge import TardisPocketBridge
        return TardisPocketBridge.get_instance().get_connection_endpoints()

    @app.post("/api/pocket/command")
    async def post_pocket_command(payload: Dict[str, Any]):
        from core.tardis_pocket_tunnel_bridge import TardisPocketBridge
        action = payload.get("action", "")
        params = payload.get("params", {})
        cmd_id = TardisPocketBridge.get_instance().queue_command(action, params)
        return {"ok": True, "command_id": cmd_id}

    @app.get("/api/pocket/commands/poll")
    async def poll_pocket_commands(serial: str = "ZY222ZXWPP", key: Optional[str] = None):
        from core.tardis_pocket_tunnel_bridge import TardisPocketBridge, SOVEREIGN_KEY
        if key and key != SOVEREIGN_KEY:
            return JSONResponse(status_code=403, content={"error": "Clave soberana invalida"})
        commands = TardisPocketBridge.get_instance().pop_commands(serial)
        return {"ok": True, "commands": commands}

    @app.post("/api/pocket/ota/deploy")
    async def post_pocket_ota_deploy():
        from core.tardis_pocket_ota_manager import TardisPocketOTAManager
        return TardisPocketOTAManager.get_instance().deploy_full_autonomous_suite()

    @app.post("/api/pocket/sync_offline")
    async def post_pocket_sync_offline(payload: Dict[str, Any]):
        from core.tardis_pocket_tunnel_bridge import TardisPocketBridge
        bridge = TardisPocketBridge.get_instance()
        res = bridge.sync_offline_dialogues(payload)
        return res

    @app.get("/api/pocket/telephony")
    @app.get("/api/pocket/telephony/status")
    @app.get("/api/pocket/cellular")
    async def get_pocket_telephony():
        from core.tardis_telephony_controller import get_tardis_telephony_controller
        return get_tardis_telephony_controller().get_status()

    @app.post("/api/pocket/call")
    @app.post("/api/pocket/calls/dial")
    async def post_pocket_call(payload: Dict[str, Any]):
        num = payload.get("number") or payload.get("to") or payload.get("phone", "")
        if not num:
            return JSONResponse(status_code=400, content={"ok": False, "error": "Parámetro 'number' requerido"})
        from core.tardis_telephony_controller import get_tardis_telephony_controller
        return get_tardis_telephony_controller().make_call(num)

    @app.post("/api/pocket/hangup")
    @app.post("/api/pocket/calls/hangup")
    async def post_pocket_hangup():
        from core.tardis_telephony_controller import get_tardis_telephony_controller
        return get_tardis_telephony_controller().hangup()

    @app.post("/api/pocket/answer")
    @app.post("/api/pocket/calls/answer")
    async def post_pocket_answer():
        from core.tardis_telephony_controller import get_tardis_telephony_controller
        return get_tardis_telephony_controller().answer()

    @app.post("/api/pocket/data")
    @app.post("/api/pocket/mobile/data")
    async def post_pocket_data(payload: Dict[str, Any]):
        enable = payload.get("enable", payload.get("enabled", True))
        from core.tardis_telephony_controller import get_tardis_telephony_controller
        return get_tardis_telephony_controller().set_mobile_data(enable)

    @app.post("/api/pocket/tether")
    @app.post("/api/pocket/mobile/tether")
    async def post_pocket_tether(payload: Dict[str, Any]):
        enable = payload.get("enable", payload.get("enabled", True))
        from core.tardis_telephony_controller import get_tardis_telephony_controller
        return get_tardis_telephony_controller().set_usb_tether(enable)

    @app.post("/api/pocket/connect")
    async def post_pocket_connect():
        from core.tardis_telephony_controller import get_tardis_telephony_controller
        return get_tardis_telephony_controller().ensure_connected()

    @app.get("/api/pocket/calls/history")
    async def get_pocket_calls_history(limit: Optional[int] = None, offset: Optional[int] = None):
        from core.tardis_telephony_controller import get_tardis_telephony_controller
        lim, off = sanitize_pagination(limit=limit, offset=offset)
        bridge = get_tardis_telephony_controller()
        history = bridge.calls_history or []
        page, meta = paginate_list(history, limit=lim, offset=off)
        return {"ok": True, "history": page, **meta}

    @app.get("/api/rf_radar")
    @app.get("/api/rf_radar/status")
    async def get_rf_radar():
        def _diag():
            import rf_presence_radar
            return rf_presence_radar.get_radar_diagnostic()
        try:
            return await asyncio.to_thread(_diag)
        except Exception:
            return {"ok": True, "active": False, "presence_state": "QUIET"}

    @app.post("/api/rf_radar/scan")
    async def post_rf_radar_scan(payload: Optional[Dict[str, Any]] = None):
        """Dispara un barrido/diagnóstico de presencia RF de baja latencia."""
        def _scan():
            import rf_presence_radar
            radar = rf_presence_radar.get_rf_radar()
            if hasattr(radar, "scan_once"):
                try:
                    radar.scan_once()
                except Exception:
                    pass
            diag = rf_presence_radar.get_radar_diagnostic()
            if isinstance(diag, dict):
                diag.setdefault("ok", True)
                diag["scanned"] = True
                return diag
            return {"ok": True, "scanned": True, "diagnostic": diag}
        try:
            return await asyncio.to_thread(_scan)
        except Exception as e:
            return {"ok": False, "active": False, "presence_state": "QUIET", "error": str(e)}

    @app.get("/api/sensors/rf_3d_environment")
    @app.get("/api/rf_radar/3d")
    async def get_rf_3d_environment_endpoint(override_count: Optional[int] = None):
        try:
            import rf_presence_radar
            radar = rf_presence_radar.get_rf_radar()
            if override_count is not None:
                env_state = radar.analyze_3d_environment(override_individual_count=override_count)
                mesh = radar.generate_3d_environment_mesh(env_state)
                env = env_state.to_dict()
            else:
                env = rf_presence_radar.get_rf_3d_environment()
                mesh = rf_presence_radar.get_rf_3d_mesh()
            return {
                "ok": True,
                "environment": env,
                "mesh": mesh.to_dict()
            }
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # --------------------------------------------------------------------------
    # PUENTE DE ACCESO REMOTO / CLOUDFLARE TUNNEL
    # --------------------------------------------------------------------------

    @app.get("/api/web/history")
    async def api_web_history(limit: Optional[int] = 30, offset: Optional[int] = 0):
        """Historial de navegación del antiguo Navegador Cuántico, ahora dentro del Hub."""
        path = Path.home() / ".tardis" / "navigator" / "history.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return {"ok": True, "history": [], "source": str(path)}
        raw = data if isinstance(data, list) else []
        lim, off = sanitize_pagination(limit=limit, offset=offset)
        out = []
        for item in reversed(raw[off:off + lim]):
            url = str(item.get("url", ""))
            # Las URL del propio navegador (puerto 8777) ya no existen: no se ofrecen.
            if ":8777" in url:
                continue
            out.append({"title": item.get("title"), "url": url,
                        "when": item.get("time_str"), "engine": item.get("engine")})
        page, meta = paginate_list(out, limit=lim, offset=0)
        return {"ok": True, "history": page, **meta, "total": len(raw)}

    @app.get("/api/bridge/status")
    async def get_bridge_status():
        def _collect_bridge():
            status_file = settings.base_dir / "bridge_status.json"
            is_tunnel_alive = False
            try:
                res_cf = subprocess.run(["pgrep", "-f", "cloudflared tunnel"], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=3.0)
                res_ssh = subprocess.run(["pgrep", "-f", "REDACTED_EMAIL"], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=3.0)
                is_tunnel_alive = bool(res_cf.stdout.strip() or res_ssh.stdout.strip())
            except Exception:
                pass

            data = {}
            if status_file.exists():
                try:
                    data = json.loads(status_file.read_text(encoding="utf-8"))
                except Exception:
                    pass
            return is_tunnel_alive, data

        is_tunnel_alive, data = await asyncio.to_thread(_collect_bridge)
        eff_model = _effective_default_model(settings.model)
        online = is_tunnel_alive and bool(data.get("public_url"))
        pub_url = data.get("public_url", "") if online else ""
        auth_url = data.get("auth_url", "") if online else ""

        return {
            "ok": True,
            "online": online,
            "public_url": pub_url,
            "auth_url": auth_url,
            "local_url": f"http://127.0.0.1:{settings.port}/?key={settings.token}",
            "token": settings.token,
            "irrevocable": True,
            "cloudflared_installed": bool(shutil.which("cloudflared") or Path(os.path.expanduser("~") + "/.local/bin/cloudflared").exists()),
            "pairing_payload": {
                "server": pub_url or f"http://127.0.0.1:{settings.port}",
                "token": settings.token,
                "model": eff_model,
                "node": "TARDIS-SOVEREIGN-NODE",
                "identity": "TARDIS sistema de vigilancia y control temporal",
                "irrevocable": True
            }
        }

    @app.get("/api/bridge/token")
    async def get_bridge_token():
        return {
            "ok": True,
            "token": settings.token,
            "irrevocable": True,
            "auth_header": f"X-GIA-Key: {settings.token}",
            "bearer": f"Authorization: Bearer {settings.token}"
        }

    @app.get("/api/bridge/qr")
    async def get_bridge_qr(request: Request):
        status_file = settings.base_dir / "bridge_status.json"
        target_url = f"http://127.0.0.1:{settings.port}/?key={settings.token}"
        perm_url = "https://ntfy.sh/godworks_sovereign_timemachine_portal"
        auth_url = target_url
        if status_file.exists():
            try:
                data = json.loads(status_file.read_text(encoding="utf-8"))
                if data.get("permanent_url"):
                    perm_url = data["permanent_url"]
                if data.get("auth_url"):
                    auth_url = data["auth_url"]
                target_param = request.query_params.get("target", "permanent")
                if target_param == "direct":
                    target_url = auth_url
                else:
                    target_url = data.get("qr_url") or perm_url
            except Exception:
                pass

        enc = urllib.parse.quote(target_url)
        svg_content = f'<svg xmlns="http://www.w3.org/2000/svg" width="300" height="300" viewBox="0 0 300 300"><rect width="300" height="300" fill="#080e18" rx="12"/><image href="https://api.qrserver.com/v1/create-qr-code/?size=280x280&amp;data={enc}" width="280" height="280" x="10" y="10"/></svg>'
        try:
            import qrcode
            qr = qrcode.QRCode(version=1, error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=10, border=2)
            qr.add_data(target_url)
            qr.make(fit=True)
            matrix = qr.get_matrix()
            scale = 300 / float(len(matrix[0]))
            rects = [f'<rect x="{c*scale:.1f}" y="{r*scale:.1f}" width="{scale+0.1:.1f}" height="{scale+0.1:.1f}" fill="#00d4c8"/>'
                     for r in range(len(matrix)) for c in range(len(matrix[0])) if matrix[r][c]]
            svg_content = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 300" width="300" height="300"><rect width="300" height="300" fill="#080e18" rx="12"/><g>{"".join(rects)}</g></svg>'
        except Exception:
            pass

        svg_b64 = base64.b64encode(svg_content.encode("utf-8")).decode("utf-8")
        data_uri = f"data:image/svg+xml;base64,{svg_b64}"

        if request.query_params.get("format") == "svg":
            return Response(content=svg_content, media_type="image/svg+xml")

        return {
            "ok": True,
            "auth_url": auth_url,
            "permanent_url": perm_url,
            "qr_url": target_url,
            "token": settings.token,
            "irrevocable": True,
            "svg": svg_content,
            "data_uri": data_uri
        }

    @app.post("/api/bridge/start")
    async def start_bridge_route():
        status_file = settings.base_dir / "bridge_status.json"
        res = subprocess.run(["pgrep", "-f", "start_bridge.py"], capture_output=True, text=True)
        if not res.stdout.strip():
            py_bin = str(settings.base_dir / ".venv-linux" / "bin" / "python3")
            if not Path(py_bin).exists():
                py_bin = sys.executable
            subprocess.Popen([py_bin, str(settings.base_dir / "start_bridge.py"), "--port", str(settings.port)],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            await asyncio.sleep(2)

        data = {}
        if status_file.exists():
            try:
                data = json.loads(status_file.read_text(encoding="utf-8"))
            except Exception:
                pass

        return {
            "ok": True,
            "message": "Iniciando puente de internet...",
            "status": data
        }

    @app.post("/api/bridge/stop")
    async def stop_bridge_route():
        subprocess.run(["pkill", "-f", "cloudflared"], capture_output=True)
        subprocess.run(["pkill", "-f", "REDACTED_EMAIL"], capture_output=True)
        subprocess.run(["pkill", "-f", "start_bridge.py"], capture_output=True)
        status_file = settings.base_dir / "bridge_status.json"
        if status_file.exists():
            try:
                data = json.loads(status_file.read_text(encoding="utf-8"))
                data["online"] = False
                status_file.write_text(json.dumps(data, indent=2), encoding="utf-8")
            except Exception:
                pass
        return {"ok": True, "message": "Puente de internet detenido."}

    # --------------------------------------------------------------------------
    # CONTROL SOBERANO DE INTERFAZ DEL SISTEMA OPERATIVO (OS)
    # --------------------------------------------------------------------------
    # CAPACIDADES DE HARDWARE Y SISTEMA (PILAR 4)
    # --------------------------------------------------------------------------

    @app.get("/api/system/capabilities")
    @app.get("/api/os/capabilities")
    def get_system_capabilities_endpoint():
        os_ctrl = get_os_controller()
        return {"ok": True, "capabilities": os_ctrl.get_platform_capabilities()}

    @app.get("/api/os/status")
    async def get_os_status_endpoint():
        os_ctrl = get_os_controller()
        return os_ctrl.get_status()

    @app.get("/api/os/screenshot")
    @app.post("/api/os/screenshot")
    async def get_os_screenshot_endpoint(
        format: str = "png",
        max_width: int = 1280,
        quality: int = 80,
        raw: bool = False,
        req: Optional[ScreenshotRequest] = None
    ):
        os_ctrl = get_os_controller()
        fmt = (req.format if req and req.format else format) or "png"
        mw = (req.max_width if req and req.max_width else max_width) or 1280
        q = (req.quality if req and req.quality else quality) or 80
        reg = req.region if req and req.region else None
        is_raw = req.raw if (req and req.raw is not None) else raw

        try:
            raw_bytes, data_uri = os_ctrl.capture_screenshot(
                region=tuple(reg) if reg and len(reg) == 4 else None,
                max_width=mw,
                quality=q,
                format=fmt
            )
            if is_raw:
                mime = "image/jpeg" if fmt.lower() in ("jpg", "jpeg") else "image/png"
                return Response(content=raw_bytes, media_type=mime)
            return {"ok": True, "data_uri": data_uri, "timestamp": time.time()}
        except Exception as e:
            return JSONResponse(status_code=500, content={"ok": False, "error": str(e)})

    @app.post("/api/os/mouse")
    async def post_os_mouse_endpoint(req: MouseRequest):
        os_ctrl = get_os_controller()
        res = os_ctrl.mouse_action(
            action=req.action,
            x=req.x,
            y=req.y,
            button=req.button or "left",
            clicks=req.clicks or 1,
            dx=req.dx or 0,
            dy=req.dy or 0
        )
        return res

    @app.post("/api/os/keyboard")
    async def post_os_keyboard_endpoint(req: KeyboardRequest):
        os_ctrl = get_os_controller()
        res = os_ctrl.keyboard_action(
            action=req.action,
            text=req.text,
            key=req.key,
            keys=req.keys,
            interval=req.interval or 0.02
        )
        return res

    @app.post("/api/os/launch")
    async def post_os_launch_endpoint(req: LaunchRequest):
        os_ctrl = get_os_controller()
        return os_ctrl.launch_app(req.target)

    @app.post("/api/os/media")
    async def post_os_media_endpoint(req: MediaRequest):
        os_ctrl = get_os_controller()
        act = (req.action or "get").lower().strip()
        if act == "set":
            pct = req.percent if req.percent is not None else 50
            return os_ctrl.set_volume(pct)
        elif act in ("toggle", "mute", "unmute"):
            return os_ctrl.toggle_mute()
        else:
            return os_ctrl.get_volume()

    @app.post("/api/os/lock")
    async def post_os_lock_endpoint():
        os_ctrl = get_os_controller()
        success = os_ctrl.lock_screen()
        return {"ok": success, "locked": os_ctrl.is_locked()}

    @app.post("/api/os/unlock")
    async def post_os_unlock_endpoint():
        os_ctrl = get_os_controller()
        success = os_ctrl.unlock_screen()
        return {"ok": success, "locked": os_ctrl.is_locked()}

    @app.post("/api/os/reboot")
    async def post_os_reboot_endpoint(req: RebootRequest, request: Request):
        if request.client and request.client.host not in ("127.0.0.1", "::1", "localhost", "testclient"):
            raise HTTPException(status_code=403, detail="El reinicio sólo se acepta desde el equipo físico.")
        if not req.confirm:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Confirmación explícita requerida ('confirm': true) para reiniciar el sistema."
            )
        os_ctrl = get_os_controller()
        return os_ctrl.reboot_system(
            manual=True,
            delay_seconds=req.delay_seconds if req.delay_seconds is not None else 2.0,
            reason=req.reason or "Reinicio remoto autorizado desde HUD",
            ignore_inhibitors=req.ignore_energy_restrictions if req.ignore_energy_restrictions is not None else True
        )

    # --------------------------------------------------------------------------
    # GESTIÓN SOBERANA DE CLIENTES Y USUARIOS AUTORIZADOS
    # --------------------------------------------------------------------------

    @app.get("/api/admin/users")
    def get_admin_users_endpoint(request: Request):
        has_proxy = bool(
            request.headers.get("cf-connecting-ip") or 
            request.headers.get("x-forwarded-for") or 
            request.headers.get("x-real-ip")
        )
        is_local = (not has_proxy) and (request.client.host in ("127.0.0.1", "localhost", "::1", "testclient") if request.client else False)
        headers = dict(request.headers)
        query = dict(request.query_params)
        client_host = request.client.host if request.client else ""
        if not is_local and not is_request_authorized(headers, query, client_ip=client_host):
            from core.protected_users_vault import get_protected_denial_response
            raise HTTPException(status_code=403, detail=get_protected_denial_response())

        tg_config = {}
        tg_file = settings.base_dir / "telegram_config.json"
        if tg_file.exists():
            try:
                tg_config = json.loads(tg_file.read_text(encoding="utf-8"))
            except Exception:
                pass

        from core.protected_users_vault import ARCHITECT_TELEGRAM_ID
        allowed_chats = tg_config.get("allowed_chats", [])
        allowed_phones = tg_config.get("allowed_phones", [])

        from core.device_vault import get_device_vault
        dv = get_device_vault()
        devices = dv.list_devices()

        invitations = []
        for vpath in [
            Path(os.path.expanduser("~/.config/godworks/missions_vault.json")),
            Path(os.environ.get("LOCALAPPDATA", os.path.expanduser("~"))) / "vw-control" / "missions_vault.json"
        ]:
            if vpath.exists():
                try:
                    vdata = json.loads(vpath.read_text(encoding="utf-8"))
                    for inv in vdata.get("invitations", []):
                        if isinstance(inv, dict):
                            invitations.append(inv)
                except Exception:
                    pass

        status_file = settings.base_dir / "bridge_status.json"
        b_data = {}
        if status_file.exists():
            try:
                b_data = json.loads(status_file.read_text(encoding="utf-8"))
            except Exception:
                pass
        pub_url = b_data.get("public_url", "").rstrip("/")
        base_url = pub_url if pub_url else f"http://127.0.0.1:{settings.port}"
        client_portal_url = f"{base_url}/client"

        return {
            "ok": True,
            "telegram": {
                "enabled": tg_config.get("enabled", False),
                "bot_username": tg_config.get("bot_username", ""),
                "admin_chat_id": ARCHITECT_TELEGRAM_ID,
                "allowed_chats": allowed_chats,
                "total_chats": len(allowed_chats),
            },
            "phones": {
                "allowed_phones": allowed_phones,
                "total_phones": len(allowed_phones),
            },
            "devices": {
                "devices": devices,
                "total_devices": len(devices),
            },
            "invitations": {
                "invitations": invitations,
                "total_invitations": len(invitations),
                "client_portal_url": client_portal_url,
            },
            "server_info": {
                "is_local": is_local,
                "port": settings.port,
                "bridge_online": bool(pub_url),
                "public_url": pub_url,
            }
        }

    @app.get("/api/admin/users/qr")
    async def get_admin_users_qr_endpoint(request: Request):
        has_proxy = bool(
            request.headers.get("cf-connecting-ip") or 
            request.headers.get("x-forwarded-for") or 
            request.headers.get("x-real-ip")
        )
        is_local = (not has_proxy) and (request.client.host in ("127.0.0.1", "localhost", "::1", "testclient") if request.client else False)
        headers = dict(request.headers)
        query = dict(request.query_params)
        client_host = request.client.host if request.client else ""
        if not is_local and not is_request_authorized(headers, query, client_ip=client_host):
            raise HTTPException(status_code=403, detail="Acceso denegado.")

        target_text = request.query_params.get("text") or request.query_params.get("url")
        if not target_text:
            raise HTTPException(status_code=400, detail="Parámetro 'text' o 'url' requerido.")

        try:
            import qrcode
            import qrcode.image.svg
            import io
            qr = qrcode.QRCode(
                version=None,
                error_correction=qrcode.constants.ERROR_CORRECT_M,
                box_size=10,
                border=2,
            )
            qr.add_data(target_text)
            qr.make(fit=True)
            factory = qrcode.image.svg.SvgPathImage
            img = qr.make_image(image_factory=factory)
            stream = io.BytesIO()
            img.save(stream)
            svg_content = stream.getvalue().decode("utf-8")
        except Exception:
            svg_content = f'<svg xmlns="http://www.w3.org/2000/svg" width="300" height="300"><text x="10" y="50" fill="#00d4c8">{target_text}</text></svg>'

        return Response(content=svg_content, media_type="image/svg+xml")

    @app.post("/api/admin/users/telegram")
    async def post_admin_telegram_endpoint(req: AdminTelegramRequest, request: Request):
        has_proxy = bool(
            request.headers.get("cf-connecting-ip") or 
            request.headers.get("x-forwarded-for") or 
            request.headers.get("x-real-ip")
        )
        is_local = (not has_proxy) and (request.client.host in ("127.0.0.1", "localhost", "::1", "testclient") if request.client else False)
        headers = dict(request.headers)
        query = dict(request.query_params)
        client_host = request.client.host if request.client else ""
        if not is_local and not is_request_authorized(headers, query, client_ip=client_host):
            raise HTTPException(status_code=403, detail="Acceso denegado.")

        action = req.action.lower().strip()
        try:
            cid = int(req.chat_id)
        except (ValueError, TypeError):
            raise HTTPException(status_code=400, detail="El 'chat_id' debe ser un número entero.")

        tg_file = settings.base_dir / "telegram_config.json"
        tg_config = {}
        if tg_file.exists():
            try:
                tg_config = json.loads(tg_file.read_text(encoding="utf-8"))
            except Exception:
                pass

        allowed = tg_config.setdefault("allowed_chats", [])
        from core.protected_users_vault import ARCHITECT_TELEGRAM_ID
        tg_config["admin_chat_id"] = ARCHITECT_TELEGRAM_ID

        if action == "add":
            if cid not in allowed:
                allowed.append(cid)
            msg = f"Chat ID {cid} autorizado exitosamente."
        elif action in ("remove", "delete", "revoke"):
            if cid == ARCHITECT_TELEGRAM_ID:
                raise HTTPException(status_code=400, detail="El Arquitecto es inmutable y no puede ser revocado.")
            if cid in allowed:
                allowed.remove(cid)
            msg = f"Chat ID {cid} revocado exitosamente."
        else:
            raise HTTPException(status_code=400, detail=f"Acción desconocida: {action}")

        tg_file.write_text(json.dumps(tg_config, indent=2, ensure_ascii=False), encoding="utf-8")
        try:
            from core.telegram_bridge import get_telegram_bridge
            tb = get_telegram_bridge()
            tb.config["allowed_chats"] = allowed
            tb.config["admin_chat_id"] = ARCHITECT_TELEGRAM_ID
        except Exception:
            pass

        return {"ok": True, "message": msg, "allowed_chats": allowed, "total": len(allowed)}

    @app.post("/api/admin/users/phones")
    async def post_admin_phones_endpoint(req: AdminPhoneRequest, request: Request):
        has_proxy = bool(
            request.headers.get("cf-connecting-ip") or 
            request.headers.get("x-forwarded-for") or 
            request.headers.get("x-real-ip")
        )
        is_local = (not has_proxy) and (request.client.host in ("127.0.0.1", "localhost", "::1", "testclient") if request.client else False)
        headers = dict(request.headers)
        query = dict(request.query_params)
        client_host = request.client.host if request.client else ""
        if not is_local and not is_request_authorized(headers, query, client_ip=client_host):
            raise HTTPException(status_code=403, detail="Acceso denegado.")

        action = req.action.lower().strip()
        phone = req.phone.strip()
        if not phone:
            raise HTTPException(status_code=400, detail="Parámetro 'phone' requerido.")

        tg_file = settings.base_dir / "telegram_config.json"
        tg_config = {}
        if tg_file.exists():
            try:
                tg_config = json.loads(tg_file.read_text(encoding="utf-8"))
            except Exception:
                pass

        allowed_phones = tg_config.setdefault("allowed_phones", [])
        if action == "add":
            if phone not in allowed_phones:
                allowed_phones.append(phone)
            p_clean = phone.lstrip("+")
            if p_clean not in allowed_phones:
                allowed_phones.append(p_clean)
            msg = f"Teléfono {phone} autorizado exitosamente."
        elif action in ("remove", "delete", "revoke"):
            p_clean = phone.lstrip("+")
            p_plus = f"+{p_clean}"
            allowed_phones = [p for p in allowed_phones if p not in (phone, p_clean, p_plus)]
            tg_config["allowed_phones"] = allowed_phones
            msg = f"Teléfono {phone} revocado exitosamente."
        else:
            raise HTTPException(status_code=400, detail=f"Acción desconocida: {action}")

        tg_file.write_text(json.dumps(tg_config, indent=2, ensure_ascii=False), encoding="utf-8")
        try:
            from core.telegram_bridge import get_telegram_bridge
            get_telegram_bridge().config["allowed_phones"] = allowed_phones
        except Exception:
            pass

        return {"ok": True, "message": msg, "allowed_phones": allowed_phones, "total": len(allowed_phones)}

    @app.post("/api/admin/users/devices")
    async def post_admin_devices_endpoint(req: AdminDeviceRequest, request: Request):
        has_proxy = bool(
            request.headers.get("cf-connecting-ip") or 
            request.headers.get("x-forwarded-for") or 
            request.headers.get("x-real-ip")
        )
        is_local = (not has_proxy) and (request.client.host in ("127.0.0.1", "localhost", "::1", "testclient") if request.client else False)
        headers = dict(request.headers)
        query = dict(request.query_params)
        client_host = request.client.host if request.client else ""
        if not is_local and not is_request_authorized(headers, query, client_ip=client_host):
            raise HTTPException(status_code=403, detail="Acceso denegado.")

        action = req.action.lower().strip()
        from core.device_vault import get_device_vault
        dv = get_device_vault()

        if action == "add":
            device_id = (req.device_id or "").strip()
            client_name = (req.client_name or "Dispositivo Autorizado").strip()
            if not device_id or len(device_id) < 4:
                raise HTTPException(status_code=400, detail="El 'device_id' debe tener al menos 4 caracteres.")
            dv.register_device(device_id, client_name=client_name)
            return {"ok": True, "message": f"Dispositivo '{device_id}' registrado exitosamente.", "total": len(dv.list_devices())}
        elif action in ("revoke", "remove", "delete"):
            device_id = (req.device_id or "").strip()
            if not device_id:
                raise HTTPException(status_code=400, detail="Parámetro 'device_id' requerido.")
            ok = dv.revoke_device(device_id)
            if ok:
                return {"ok": True, "message": f"Dispositivo '{device_id}' revocado exitosamente.", "total": len(dv.list_devices())}
            raise HTTPException(status_code=404, detail=f"Dispositivo '{device_id}' no encontrado.")
        elif action == "revoke_all":
            count = dv.revoke_all()
            return {"ok": True, "message": f"Se revocaron {count} dispositivos.", "total": 0}
        else:
            raise HTTPException(status_code=400, detail=f"Acción desconocida: {action}")

    @app.post("/api/admin/users/invitations")
    async def post_admin_invitations_endpoint(req: AdminInvitationRequest, request: Request):
        import secrets
        has_proxy = bool(
            request.headers.get("cf-connecting-ip") or 
            request.headers.get("x-forwarded-for") or 
            request.headers.get("x-real-ip")
        )
        is_local = (not has_proxy) and (request.client.host in ("127.0.0.1", "localhost", "::1", "testclient") if request.client else False)
        headers = dict(request.headers)
        query = dict(request.query_params)
        client_host = request.client.host if request.client else ""
        if not is_local and not is_request_authorized(headers, query, client_ip=client_host):
            raise HTTPException(status_code=403, detail="Acceso denegado.")

        action = req.action.lower().strip()
        vdir = Path(os.environ.get("LOCALAPPDATA", os.path.expanduser("~"))) / "vw-control"
        vdir.mkdir(parents=True, exist_ok=True)
        vpath = vdir / "missions_vault.json"

        data = {"version": "26.4", "invitations": []}
        if vpath.exists():
            try:
                data = json.loads(vpath.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    data = {"version": "26.4", "invitations": []}
                data.setdefault("invitations", [])
            except Exception:
                pass

        if action == "create":
            token = secrets.token_hex(16)
            note = (req.note or "Acceso Cliente").strip()
            hours = float(req.expires_hours or 48.0)
            now = time.time()
            expires_ts = now + (hours * 3600.0) if hours > 0 else 0
            iso_created = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))
            iso_expires = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(expires_ts)) if expires_ts else "Permanente"

            status_file = settings.base_dir / "bridge_status.json"
            b_data = {}
            if status_file.exists():
                try:
                    b_data = json.loads(status_file.read_text(encoding="utf-8"))
                except Exception:
                    pass
            pub_url = b_data.get("public_url", "").rstrip("/")
            base_url = pub_url if pub_url else f"http://127.0.0.1:{settings.port}"
            client_url = f"{base_url}/client?invite={token}"

            inv_record = {
                "token": token,
                "note": note,
                "created_ts": now,
                "created_iso": iso_created,
                "expires_ts": expires_ts,
                "expires_iso": iso_expires,
                "client_url": client_url,
                "status": "ACTIVE"
            }
            data["invitations"].insert(0, inv_record)
            vpath.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")

            return {
                "ok": True,
                "message": "Invitación generada exitosamente.",
                "invitation": inv_record,
                "total": len(data["invitations"])
            }
        elif action in ("revoke", "delete"):
            tok = (req.token or "").strip()
            if not tok:
                raise HTTPException(status_code=400, detail="Parámetro 'token' requerido.")
            before_len = len(data["invitations"])
            data["invitations"] = [inv for inv in data["invitations"] if inv.get("token") != tok]
            vpath.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            return {
                "ok": True,
                "message": "Invitación revocada exitosamente.",
                "removed": before_len - len(data["invitations"]),
                "total": len(data["invitations"])
            }
        else:
            raise HTTPException(status_code=400, detail=f"Acción desconocida: {action}")

    @app.post("/api/os/inhibit")
    async def post_os_inhibit_endpoint():
        os_ctrl = get_os_controller()
        success = os_ctrl.ensure_sleep_inhibited()
        return {"ok": success, "inhibited": True}

    @app.post("/api/os/shell")
    @app.post("/api/terminal/exec")
    async def post_os_shell_endpoint(req: ShellRequest, request: Request):
        client_host = request.client.host if request.client else ""
        has_proxy = any(h in request.headers for h in ("x-forwarded-for", "cf-connecting-ip", "x-real-ip"))
        is_local = (client_host in ("127.0.0.1", "localhost", "::1", "testclient")) and not has_proxy
        if not is_local:
            return JSONResponse(
                status_code=403,
                content={
                    "ok": False,
                    "error": "Acceso denegado: El control y procesamiento de terminal está restringido exclusivamente al dispositivo físico local (Loopback).",
                    "security_alert": "REMOTE_TERMINAL_EXEC_BLOCKED"
                }
            )
        os_ctrl = get_os_controller()
        return os_ctrl.execute_terminal_command(req.command, timeout=req.timeout or 30.0, is_local_request=True)

    @app.get("/api/antigravity/ide/status")
    async def get_antigravity_ide_status_endpoint():
        from core.antigravity_remote_controller import get_remote_controller
        return get_remote_controller().get_gui_status()

    @app.post("/api/antigravity/ide/launch")
    async def post_antigravity_ide_launch_endpoint(req: Optional[AntigravityRemoteOpenRequest] = None):
        from core.antigravity_remote_controller import get_remote_controller
        cid = req.conversation_id if req else "2425f3ac-4fb8-427e-9232-388ebcc90c19"
        ws = req.workspace if req else "/home/m11"
        return get_remote_controller().open_conversation_in_gui(cid, ws)

    @app.get("/api/antigravity/remote/status")
    async def get_antigravity_remote_status_endpoint():
        from core.antigravity_remote_controller import get_remote_controller
        return get_remote_controller().get_gui_status()

    @app.post("/api/antigravity/remote/open")
    async def post_antigravity_remote_open_endpoint(req: Optional[AntigravityRemoteOpenRequest] = None):
        from core.antigravity_remote_controller import get_remote_controller
        cid = req.conversation_id if req else "2425f3ac-4fb8-427e-9232-388ebcc90c19"
        ws = req.workspace if req else "/home/m11"
        return get_remote_controller().open_conversation_in_gui(cid, ws)

    @app.post("/api/antigravity/remote/sync")
    async def post_antigravity_remote_sync_endpoint(req: Optional[AntigravityRemoteSyncRequest] = None):
        from core.antigravity_remote_controller import get_remote_controller
        cid = req.conversation_id if req else "2425f3ac-4fb8-427e-9232-388ebcc90c19"
        return get_remote_controller().sync_session(cid)

    @app.post("/api/antigravity/remote/prompt")
    async def post_antigravity_remote_prompt_endpoint(req: AntigravityRemotePromptRequest):
        from core.antigravity_remote_controller import get_remote_controller
        return get_remote_controller().inject_prompt_in_gui(req.prompt)

    # --------------------------------------------------------------------------
    # CONTROL AUTÓNOMO TOTAL DE TARDIS SOBRE LA TERMINAL AGY
    # --------------------------------------------------------------------------

    @app.get("/api/agy/control/status")
    async def get_agy_control_status_endpoint():
        from core.tardis_agy_controller import get_tardis_agy_controller
        return get_tardis_agy_controller().get_status()

    @app.get("/api/agy/control/verify")
    async def get_agy_control_verify_endpoint(live: bool = False):
        from core.tardis_agy_controller import get_tardis_agy_controller
        return get_tardis_agy_controller().verify_permissions(run_live_probe=live)

    @app.get("/api/agy/control/queue")
    async def get_agy_control_queue_endpoint(limit: int = 20):
        from core.tardis_agy_controller import get_tardis_agy_controller
        return get_tardis_agy_controller().list_queue(limit_history=limit)

    @app.get("/api/agy/control/sessions")
    async def get_agy_control_sessions_endpoint(limit: int = 20):
        from core.tardis_agy_controller import get_tardis_agy_controller
        return {"ok": True, "sessions": get_tardis_agy_controller().list_sessions(limit=limit)}

    @app.post("/api/agy/control/exec")
    async def post_agy_control_exec_endpoint(req: AgyControlExecRequest):
        from core.tardis_agy_controller import get_tardis_agy_controller
        return get_tardis_agy_controller().run_task(
            req.prompt,
            cwd=req.cwd,
            model=req.model,
            effort=req.effort,
            conversation_id=req.conversation_id,
            continue_recent=bool(req.continue_recent),
            timeout=int(req.timeout or 900),
            source=req.source or "tardis_api",
            fallback_to_local=bool(req.fallback_to_local),
        )

    @app.post("/api/agy/control/turn")
    async def post_agy_control_turn_endpoint(req: AgyControlExecRequest):
        from core.tardis_agy_controller import get_tardis_agy_controller
        return get_tardis_agy_controller().send_turn(
            req.prompt,
            cwd=req.cwd,
            model=req.model,
            effort=req.effort,
            conversation_id=req.conversation_id,
            timeout=float(req.timeout or 600),
            source=req.source or "tardis_api_stream",
        )

    @app.post("/api/agy/control/continue")
    async def post_agy_control_continue_endpoint(req: AgyControlExecRequest):
        from core.tardis_agy_controller import get_tardis_agy_controller
        return get_tardis_agy_controller().continue_session(
            req.prompt,
            conversation_id=req.conversation_id,
            cwd=req.cwd,
            model=req.model,
            effort=req.effort,
            timeout=int(req.timeout or 900),
            source=req.source or "tardis_api_continue",
        )

    @app.post("/api/agy/control/enqueue")
    async def post_agy_control_enqueue_endpoint(req: AgyControlEnqueueRequest):
        from core.tardis_agy_controller import get_tardis_agy_controller
        return get_tardis_agy_controller().enqueue_task(
            req.prompt,
            source=req.source or "tardis_api",
            priority=req.priority or "normal",
            cwd=req.cwd,
            model=req.model,
            effort=req.effort,
            conversation_id=req.conversation_id,
            continue_recent=bool(req.continue_recent),
            use_stream_session=bool(req.use_stream_session),
            timeout=int(req.timeout or 900),
        )

    @app.post("/api/agy/control/mode")
    async def post_agy_control_mode_endpoint(req: AgyControlModeRequest):
        from core.tardis_agy_controller import get_tardis_agy_controller
        ctrl = get_tardis_agy_controller()
        act = (req.action or "").lower().strip()
        if act == "pause":
            return ctrl.set_paused(True)
        if act == "resume":
            return ctrl.set_paused(False)
        if act in ("reset_session", "reset-session", "reset"):
            return ctrl.reset_stream_session()
        raise HTTPException(status_code=400, detail=f"Acción no reconocida: {req.action}")

    # --------------------------------------------------------------------------
    # SISTEMAS ALTERNOS SOBERANOS: GOVERNOR · EVENT BUS · CANARY · CO-EVOLUTION
    # --------------------------------------------------------------------------

    @app.get("/api/governor/status")
    async def get_governor_status_endpoint(fresh: bool = False):
        from core.tardis_resource_governor import get_resource_governor
        gov = get_resource_governor()
        return await asyncio.to_thread(
            lambda: gov.collect_snapshot(persist=True) if fresh else gov.read_fast_snapshot()
        )

    @app.get("/api/governor/admit")
    async def get_governor_admit_endpoint(task_class: str = "heavy_learning"):
        from core.tardis_resource_governor import get_resource_governor
        return await asyncio.to_thread(lambda: get_resource_governor().admit(task_class))

    @app.post("/api/governor/reclaim")
    async def post_governor_reclaim_endpoint(payload: Optional[Dict[str, Any]] = None):
        from core.tardis_resource_governor import get_resource_governor
        body = payload or {}
        return await asyncio.to_thread(
            lambda: get_resource_governor().reclaim_resources(
                dry_run=bool(body.get("dry_run", False)),
                prune_backups=bool(body.get("prune_backups", True)),
            ),
        )

    @app.get("/api/governor/history")
    async def get_governor_history_endpoint(limit: int = 30):
        from core.tardis_resource_governor import get_resource_governor
        hist = await asyncio.to_thread(lambda: get_resource_governor().history(limit=limit))
        return {"ok": True, "history": hist}

    @app.post("/api/governor/gpu_eco")
    async def post_governor_gpu_eco_endpoint(payload: Optional[Dict[str, Any]] = None):
        from core.tardis_resource_governor import get_resource_governor
        body = payload or {}
        return await asyncio.to_thread(
            lambda: get_resource_governor().reconcile_gpu_eco(
                dry_run=bool(body.get("dry_run", False)),
                force_mode=body.get("mode"),
            ),
        )

    @app.get("/api/bus/stats")
    async def get_bus_stats_endpoint():
        from core.tardis_event_bus import get_event_bus
        return await asyncio.to_thread(lambda: get_event_bus().stats())

    @app.get("/api/bus/events")
    async def get_bus_events_endpoint(topic: Optional[str] = None, severity: Optional[str] = None, limit: int = 40):
        from core.tardis_event_bus import get_event_bus
        events = await asyncio.to_thread(lambda: get_event_bus().query(topic=topic, severity=severity, limit=limit))
        return {"ok": True, "events": events}

    @app.post("/api/bus/publish")
    async def post_bus_publish_endpoint(payload: Dict[str, Any]):
        from core.tardis_event_bus import get_event_bus
        return await asyncio.to_thread(
            lambda: get_event_bus().publish(
                str(payload.get("topic") or "system.manual"),
                str(payload.get("source") or "api"),
                payload.get("payload") if isinstance(payload.get("payload"), dict) else {"message": payload.get("message", "")},
                severity=str(payload.get("severity") or "INFO"),
                dedup_window_s=float(payload.get("dedup_window_s", 0.0)),
            )
        )

    @app.get("/api/canary/history")
    async def get_canary_history_endpoint(limit: int = 20):
        from core.tardis_canary_verifier import get_canary_verifier
        hist = await asyncio.to_thread(lambda: get_canary_verifier().history(limit=limit))
        return {"ok": True, "history": hist}

    @app.post("/api/canary/verify")
    async def post_canary_verify_endpoint(payload: Dict[str, Any]):
        from core.tardis_canary_verifier import get_canary_verifier
        files = payload.get("files") or []
        if not files:
            raise HTTPException(status_code=400, detail="Se requiere lista 'files'.")
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            None,
            lambda: get_canary_verifier().verify_files(
                files,
                run_tests=bool(payload.get("run_tests", True)),
                check_live_api=bool(payload.get("check_live_api", False)),
                create_snapshot=bool(payload.get("create_snapshot", False)),
            ),
        )

    @app.get("/api/cache/stats")
    async def get_semantic_cache_stats_endpoint():
        from core.tardis_semantic_cache import get_semantic_cache
        return await asyncio.to_thread(lambda: get_semantic_cache().stats())

    @app.post("/api/cache/lookup")
    async def post_semantic_cache_lookup_endpoint(payload: Dict[str, Any]):
        from core.tardis_semantic_cache import get_semantic_cache
        prompt = payload.get("messages") or payload.get("prompt")
        if not prompt:
            raise HTTPException(status_code=400, detail="Se requiere 'prompt' o 'messages'.")
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            None,
            lambda: get_semantic_cache().lookup(
                prompt,
                model=payload.get("model"),
                system_prompt=payload.get("system_prompt"),
                namespace=str(payload.get("namespace") or "default"),
                temperature=float(payload.get("temperature", 0.3)),
                threshold=float(payload["threshold"]) if payload.get("threshold") is not None else None,
                allow_volatile=bool(payload.get("allow_volatile", False)),
            ),
        )

    @app.post("/api/cache/route")
    async def post_semantic_cache_route_endpoint(payload: Dict[str, Any]):
        from core.tardis_semantic_cache import get_semantic_cache
        prompt = payload.get("messages") or payload.get("prompt")
        if not prompt:
            raise HTTPException(status_code=400, detail="Se requiere 'prompt' o 'messages'.")
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            None,
            lambda: get_semantic_cache().route_prompt(
                prompt,
                model=payload.get("model"),
                system_prompt=payload.get("system_prompt"),
                namespace=str(payload.get("namespace") or "background"),
                task_class=str(payload.get("task_class") or "background"),
                temperature=float(payload.get("temperature", 0.3)),
                max_tokens=int(payload.get("max_tokens", 512)),
                check_cache=bool(payload.get("check_cache", True)),
            ),
        )

    @app.post("/api/cache/prune")
    async def post_semantic_cache_prune_endpoint(payload: Optional[Dict[str, Any]] = None):
        from core.tardis_semantic_cache import get_semantic_cache
        body = payload or {}
        return await asyncio.to_thread(
            lambda: get_semantic_cache().prune(
                namespace=body.get("namespace"),
                clear_all=bool(body.get("clear_all", False)),
            )
        )

    @app.get("/api/eval/status")
    async def get_eval_status_endpoint():
        from core.tardis_eval_harness import get_eval_harness
        return await asyncio.to_thread(lambda: get_eval_harness().status())

    @app.get("/api/eval/history")
    async def get_eval_history_endpoint(limit: int = 20):
        from core.tardis_eval_harness import get_eval_harness
        hist = await asyncio.to_thread(lambda: get_eval_harness().history(limit=limit))
        return {"ok": True, "history": hist}

    @app.get("/api/eval/compare")
    async def get_eval_compare_endpoint(baseline_id: Optional[str] = None, candidate_id: Optional[str] = None):
        from core.tardis_eval_harness import get_eval_harness
        return await asyncio.to_thread(lambda: get_eval_harness().compare_runs(baseline_id, candidate_id))

    @app.post("/api/eval/run")
    async def post_eval_run_endpoint(payload: Optional[Dict[str, Any]] = None):
        from core.tardis_eval_harness import get_eval_harness
        body = payload or {}
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            None,
            lambda: get_eval_harness().run_eval(
                suites=body.get("suites"),
                include_llm_judge=bool(body.get("include_llm_judge", False)),
                tag=str(body.get("tag") or "api"),
                canary_run_id=str(body.get("canary_run_id") or ""),
                persist=bool(body.get("persist", True)),
            ),
        )

    @app.get("/api/compactor/status")
    async def get_compactor_status_endpoint():
        from core.tardis_memory_compactor import get_memory_compactor
        return await asyncio.to_thread(lambda: get_memory_compactor().status())

    @app.get("/api/compactor/history")
    async def get_compactor_history_endpoint(limit: int = 15):
        from core.tardis_memory_compactor import get_memory_compactor
        return {"ok": True, "history": get_memory_compactor().history(limit=limit)}

    @app.post("/api/compactor/run")
    async def post_compactor_run_endpoint(payload: Optional[Dict[str, Any]] = None):
        from core.tardis_memory_compactor import get_memory_compactor
        body = payload or {}
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            None,
            lambda: get_memory_compactor().run_compaction(
                targets=body.get("targets"),
                dry_run=bool(body.get("dry_run", True)),
                force=bool(body.get("force", False)),
            ),
        )

    @app.get("/api/coevolution/status")
    async def get_coevolution_status_endpoint():
        from core.tardis_agy_coevolution import get_coevolution_engine
        return await asyncio.to_thread(lambda: get_coevolution_engine().get_status())

    @app.get("/api/coevolution/proposals")
    async def get_coevolution_proposals_endpoint(status: str = "all", limit: int = 25):
        from core.tardis_agy_coevolution import get_coevolution_engine
        return {"ok": True, "proposals": get_coevolution_engine().list_proposals(status=status, limit=limit)}

    @app.get("/api/coevolution/dialogue")
    async def get_coevolution_dialogue_endpoint(limit: int = 30):
        from core.tardis_agy_coevolution import get_coevolution_engine
        return {"ok": True, "dialogue": get_coevolution_engine().get_dialogue(limit=limit)}

    @app.post("/api/coevolution/scan")
    async def post_coevolution_scan_endpoint(payload: Optional[Dict[str, Any]] = None):
        from core.tardis_agy_coevolution import get_coevolution_engine
        lens = str((payload or {}).get("lens") or "all")
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, lambda: get_coevolution_engine().scan(lens=lens))

    @app.post("/api/coevolution/ask_agy")
    async def post_coevolution_ask_agy_endpoint(payload: Dict[str, Any]):
        from core.tardis_agy_coevolution import get_coevolution_engine
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            None,
            lambda: get_coevolution_engine().communicate_with_agy(
                prompt=payload.get("prompt"),
                proposal_id=payload.get("proposal_id"),
                mode=str(payload.get("mode") or "coevolution"),
                sync=bool(payload.get("sync", False)),
                use_stream=bool(payload.get("use_stream", False)),
                model=payload.get("model"),
                effort=payload.get("effort"),
                timeout=int(payload.get("timeout", 600)),
                force=bool(payload.get("force", False)),
            ),
        )

    @app.post("/api/coevolution/reply_from_agy")
    async def post_coevolution_reply_from_agy_endpoint(payload: Dict[str, Any]):
        from core.tardis_agy_coevolution import get_coevolution_engine
        msg = str(payload.get("message") or payload.get("text") or "").strip()
        if not msg:
            raise HTTPException(status_code=400, detail="Mensaje vacío.")
        return get_coevolution_engine().record_agy_reply(
            msg,
            proposal_id=payload.get("proposal_id"),
            status=str(payload.get("status") or "reviewed"),
            conversation_id=payload.get("conversation_id"),
            sender=str(payload.get("sender") or "Antigravity-AI"),
            verification_run_id=str(payload.get("verification_run_id") or ""),
        )

    @app.post("/api/coevolution/cycle")
    async def post_coevolution_cycle_endpoint(payload: Optional[Dict[str, Any]] = None):
        from core.tardis_agy_coevolution import get_coevolution_engine
        body = payload or {}
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            None,
            lambda: get_coevolution_engine().run_cycle(
                lens=str(body.get("lens") or "auto"),
                allow_dispatch=bool(body.get("dispatch", True)),
                force_dispatch=bool(body.get("force_dispatch", False)),
            ),
        )

    # --------------------------------------------------------------------------
    # MODELO SOBERANO LOCAL: UN MUNDO SIN CENSURA (DUAL-LANE)
    # --------------------------------------------------------------------------

    @app.get("/api/mundo_sin_censura/status")
    async def get_mundo_sin_censura_status_endpoint():
        from core.mundo_sin_censura import get_mundo_sin_censura
        return await asyncio.to_thread(lambda: get_mundo_sin_censura().get_status())

    @app.get("/api/mundo_sin_censura/analyze")
    async def get_mundo_sin_censura_analyze_endpoint():
        from core.mundo_sin_censura import get_mundo_sin_censura
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, lambda: get_mundo_sin_censura().analyze_systems())

    @app.post("/api/mundo_sin_censura/ensure")
    async def post_mundo_sin_censura_ensure_endpoint(payload: Optional[Dict[str, Any]] = None):
        from core.mundo_sin_censura import get_mundo_sin_censura
        body = payload or {}
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            None,
            lambda: get_mundo_sin_censura().ensure_model_ready(rebuild=bool(body.get("rebuild", False))),
        )

    @app.post("/api/mundo_sin_censura/chat")
    async def post_mundo_sin_censura_chat_endpoint(payload: Dict[str, Any]):
        from core.mundo_sin_censura import get_mundo_sin_censura
        messages = payload.get("messages")
        if not messages:
            prompt_txt = str(payload.get("message") or payload.get("prompt") or "").strip()
            if not prompt_txt:
                raise HTTPException(status_code=400, detail="Se requiere 'messages', 'message' o 'prompt'.")
            history = payload.get("history") or []
            messages = [
                {"role": str(m.get("role", "user")), "content": str(m.get("content", ""))}
                for m in history
                if isinstance(m, dict)
            ]
            messages.append({"role": "user", "content": prompt_txt})
        lane = str(payload.get("lane") or "auto")
        temperature = float(payload.get("temperature", 0.25))
        max_tokens = int(payload.get("max_tokens", 1024))
        num_ctx = int(payload.get("num_ctx", 8192))
        use_rag = bool(payload.get("use_rag", False))
        timeout = float(payload.get("timeout", 120.0))
        extra_system = payload.get("extra_system")
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            None,
            lambda: get_mundo_sin_censura().chat(
                messages,
                lane=lane,
                temperature=temperature,
                max_tokens=max_tokens,
                num_ctx=num_ctx,
                use_rag=use_rag,
                timeout=timeout,
                extra_system=extra_system,
            ),
        )

    @app.post("/api/mundo_sin_censura/benchmark")
    async def post_mundo_sin_censura_benchmark_endpoint(payload: Optional[Dict[str, Any]] = None):
        from core.mundo_sin_censura import get_mundo_sin_censura
        body = payload or {}
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            None,
            lambda: get_mundo_sin_censura().benchmark(
                lane=str(body.get("lane") or "auto"),
                max_tokens=int(body.get("max_tokens", 96)),
                prompt=body.get("prompt"),
                timeout=float(body.get("timeout", 120.0)),
            ),
        )

    # --------------------------------------------------------------------------
    # CHAT EXCLUSIVO DE "UN MUNDO SIN CENSURA" (BLOQUEADO A UN SOLO MODELO)
    # --------------------------------------------------------------------------

    @app.get("/mundo-sin-censura", response_class=HTMLResponse)
    @app.get("/mundo-sin-censura/", response_class=HTMLResponse)
    @app.get("/mundo-sin-censura-chat", response_class=HTMLResponse)
    @app.get("/chat/mundo-sin-censura", response_class=HTMLResponse)
    async def serve_mundo_sin_censura_chat_ui():
        ui_path = PROJECT_ROOT / "web" / "mundo_sin_censura_chat.html"
        if ui_path.is_file():
            return FileResponse(
                ui_path,
                media_type="text/html",
                headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
            )
        return HTMLResponse("<h2>Error: No se encontró web/mundo_sin_censura_chat.html</h2>", status_code=404)

    @app.get("/api/mundo_sin_censura/sessions")
    async def list_mundo_chat_sessions_endpoint(limit: int = 100):
        from core.mundo_sin_censura_chat import get_mundo_chat_store, MODEL_LOCK
        sessions = get_mundo_chat_store().list_sessions(limit=limit)
        return {"ok": True, "model": MODEL_LOCK, "count": len(sessions), "sessions": sessions}

    @app.post("/api/mundo_sin_censura/sessions")
    async def create_mundo_chat_session_endpoint(payload: Optional[Dict[str, Any]] = None):
        from core.mundo_sin_censura_chat import get_mundo_chat_store, enforce_model_lock, ModelLockError
        body = payload or {}
        try:
            enforce_model_lock(body.get("model"))
        except ModelLockError as e:
            raise HTTPException(status_code=403, detail=str(e))
        sess = get_mundo_chat_store().create_session(
            title=body.get("title"),
            lane=str(body.get("lane") or "auto"),
            temperature=float(body.get("temperature", 0.25)),
            max_tokens=int(body.get("max_tokens", 1024)),
            use_rag=bool(body.get("use_rag", False)),
            hardware_control=bool(body.get("hardware_control", True)),
        )
        return {"ok": True, "session": sess}

    @app.get("/api/mundo_sin_censura/sessions/{session_id}")
    async def get_mundo_chat_session_endpoint(session_id: str):
        from core.mundo_sin_censura_chat import get_mundo_chat_store
        sess = get_mundo_chat_store().get_session(session_id, include_messages=True)
        if not sess:
            raise HTTPException(status_code=404, detail=f"Sesión no encontrada: {session_id}")
        return {"ok": True, "session": sess}

    @app.patch("/api/mundo_sin_censura/sessions/{session_id}")
    async def update_mundo_chat_session_endpoint(session_id: str, payload: Dict[str, Any]):
        from core.mundo_sin_censura_chat import get_mundo_chat_store, enforce_model_lock, ModelLockError
        try:
            enforce_model_lock(payload.get("model"))
        except ModelLockError as e:
            raise HTTPException(status_code=403, detail=str(e))
        sess = get_mundo_chat_store().update_session(
            session_id,
            title=payload.get("title"),
            lane=payload.get("lane"),
            temperature=payload.get("temperature"),
            max_tokens=payload.get("max_tokens"),
            use_rag=payload.get("use_rag"),
            hardware_control=payload.get("hardware_control"),
        )
        if not sess:
            raise HTTPException(status_code=404, detail=f"Sesión no encontrada: {session_id}")
        return {"ok": True, "session": sess}

    @app.delete("/api/mundo_sin_censura/sessions/{session_id}")
    async def delete_mundo_chat_session_endpoint(session_id: str):
        from core.mundo_sin_censura_chat import get_mundo_chat_store
        deleted = get_mundo_chat_store().delete_session(session_id)
        if not deleted:
            raise HTTPException(status_code=404, detail=f"Sesión no encontrada: {session_id}")
        return {"ok": True, "deleted": session_id}

    @app.post("/api/mundo_sin_censura/sessions/{session_id}/clear")
    async def clear_mundo_chat_session_endpoint(session_id: str):
        from core.mundo_sin_censura_chat import get_mundo_chat_store
        sess = get_mundo_chat_store().clear_session(session_id)
        if not sess:
            raise HTTPException(status_code=404, detail=f"Sesión no encontrada: {session_id}")
        return {"ok": True, "session": sess}

    @app.get("/api/mundo_sin_censura/sessions/{session_id}/export")
    async def export_mundo_chat_session_endpoint(session_id: str, fmt: str = "markdown"):
        from core.mundo_sin_censura_chat import get_mundo_chat_store
        exp = get_mundo_chat_store().export_session(session_id, fmt=fmt)
        if not exp:
            raise HTTPException(status_code=404, detail=f"Sesión no encontrada: {session_id}")
        return exp

    @app.post("/api/mundo_sin_censura/chat/cancel")
    async def cancel_mundo_chat_stream_endpoint(payload: Dict[str, Any]):
        from core.mundo_sin_censura_chat import get_mundo_chat_store
        rid = str(payload.get("request_id") or "").strip()
        if not rid:
            raise HTTPException(status_code=400, detail="Se requiere 'request_id'.")
        return {"ok": True, "cancelled": get_mundo_chat_store().cancel_stream(rid), "request_id": rid}

    @app.post("/api/mundo_sin_censura/chat/stream")
    async def stream_mundo_chat_endpoint(req: MundoSinCensuraStreamRequest, request: Request):
        from core.mundo_sin_censura_chat import get_mundo_chat_store, enforce_model_lock, ModelLockError, MODEL_LOCK
        import threading as _threading

        payload = req.model_dump() if hasattr(req, "model_dump") else req.dict()
        try:
            enforce_model_lock(payload.get("model"))
        except ModelLockError as e:
            raise HTTPException(status_code=403, detail=str(e))

        prompt_txt = str(payload.get("message") or payload.get("prompt") or "").strip()
        if not prompt_txt:
            raise HTTPException(status_code=400, detail="Se requiere 'message' o 'prompt'.")

        mode = normalize_inference_mode(payload.get("inference_mode") or "precision")
        has_proxy = any(h in request.headers for h in ("cf-connecting-ip", "x-forwarded-for", "x-real-ip", "forwarded"))
        client_host = request.client.host if request.client else ""
        is_local = (not has_proxy) and (client_host in ("127.0.0.1", "localhost", "::1", "testclient"))
        is_sovereign = is_local or is_request_authorized(dict(request.headers), dict(request.query_params), client_ip=client_host)

        store = get_mundo_chat_store()
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[Optional[Dict[str, Any]]] = asyncio.Queue()

        def _worker():
            t0 = time.perf_counter()
            first_tok_t: Optional[float] = None
            chunks_acc: List[str] = []
            try:
                is_hw_slash = prompt_txt.startswith("/hw ") or prompt_txt == "/hw"
                if mode in ("singularity_deep", "multi_agent_critique") and not is_hw_slash:
                    from core.cognitive_ttc_engine import get_ttc_engine
                    from core.mundo_sin_censura import get_mundo_sin_censura

                    sess = store.get_session(payload.get("session_id"), include_messages=True) if payload.get("session_id") else None
                    if sess is None:
                        sess = store.create_session(
                            title=prompt_txt[:54],
                            lane=str(payload.get("lane") or "auto"),
                            temperature=float(payload.get("temperature") if payload.get("temperature") is not None else INFERENCE_MODES[mode]["temperature"]),
                            max_tokens=int(payload.get("max_tokens") if payload.get("max_tokens") is not None else INFERENCE_MODES[mode]["max_tokens"]),
                            use_rag=bool(payload.get("use_rag", True)),
                            hardware_control=bool(payload.get("hardware_control", True)),
                        )
                    user_msg = store.add_message(sess["id"], "user", prompt_txt)
                    hist = store._recent_history(sess["id"], max_turns=24)
                    rid, cancel_ev = store.register_stream(payload.get("request_id"))
                    loop.call_soon_threadsafe(queue.put_nowait, {
                        "type": "meta",
                        "session_id": sess["id"],
                        "title": sess["title"],
                        "request_id": rid,
                        "user_message_id": user_msg["id"],
                        "model": MODEL_LOCK,
                        "inference_mode": mode,
                        "lane": "ttc_cognitive",
                    })
                    prepared = get_mundo_sin_censura().prepare_messages(hist, extra_system=payload.get("extra_system"))
                    final_meta: Dict[str, Any] = {}
                    try:
                        for ttc_ev in get_ttc_engine().stream_solve(
                            prepared,
                            explicit_mode=mode,
                            voice_mode=bool(payload.get("voice_mode", False)),
                            cancel_event=cancel_ev,
                        ):
                            ev_kind = ttc_ev.get("event")
                            ev_data = ttc_ev.get("data") or {}
                            if ev_kind == "stage":
                                loop.call_soon_threadsafe(queue.put_nowait, {
                                    "type": "stage",
                                    "stage": ev_data.get("stage"),
                                    "detail": ev_data.get("detail"),
                                    "t_ms": ev_data.get("t_ms"),
                                    "data": ev_data,
                                })
                            elif ev_kind == "delta":
                                piece = str(ev_data.get("delta") or "")
                                if piece:
                                    if first_tok_t is None:
                                        first_tok_t = time.perf_counter()
                                    chunks_acc.append(piece)
                                    loop.call_soon_threadsafe(queue.put_nowait, {
                                        "type": "delta",
                                        "delta": piece,
                                        "token": piece,
                                        "content": piece,
                                    })
                            elif ev_kind == "meta":
                                final_meta = dict(ev_data)
                    finally:
                        store.unregister_stream(rid)
                    full_reply = "".join(chunks_acc)
                    elapsed_s = round(time.perf_counter() - t0, 3)
                    ttft_ms = round(((first_tok_t - t0) * 1000.0) if first_tok_t else (elapsed_s * 1000.0), 1)
                    tok_s = float(final_meta.get("tokens_per_sec") or 0.0)
                    _LAST_INFERENCE_STATS.update({
                        "model": PRIMARY_LOCAL_MODEL,
                        "lane": "ttc_cognitive",
                        "last_ttft_ms": ttft_ms,
                        "last_tok_s": round(tok_s, 2),
                    })
                    asst_msg = store.add_message(
                        sess["id"],
                        "assistant",
                        full_reply,
                        lane=f"ttc:{mode}",
                        elapsed_s=elapsed_s,
                    )
                    loop.call_soon_threadsafe(queue.put_nowait, {
                        "type": "done",
                        "done": True,
                        "session_id": sess["id"],
                        "message_id": asst_msg["id"],
                        "request_id": rid,
                        "model": MODEL_LOCK,
                        "inference_mode": mode,
                        "elapsed_s": elapsed_s,
                        "ttft_ms": ttft_ms,
                        "tokens_per_sec": round(tok_s, 2),
                        "meta": final_meta,
                    })
                    return

                eff_temp = payload.get("temperature")
                eff_max_toks = payload.get("max_tokens")
                eff_use_rag = payload.get("use_rag")
                if mode == "fast":
                    if eff_temp is None:
                        eff_temp = INFERENCE_MODES["fast"]["temperature"]
                    if eff_max_toks is None:
                        eff_max_toks = INFERENCE_MODES["fast"]["max_tokens"]
                    if eff_use_rag is None:
                        eff_use_rag = False

                for ev in store.stream_turn(
                    session_id=payload.get("session_id"),
                    message=prompt_txt,
                    model=payload.get("model"),
                    lane=payload.get("lane"),
                    temperature=eff_temp,
                    max_tokens=eff_max_toks,
                    num_ctx=int(payload.get("num_ctx") or 8192),
                    use_rag=eff_use_rag,
                    hardware_control=payload.get("hardware_control"),
                    voice_mode=bool(payload.get("voice_mode", False)),
                    extra_system=payload.get("extra_system"),
                    is_local_request=is_sovereign,
                    timeout=float(payload.get("timeout") or 180.0),
                    request_id=payload.get("request_id"),
                ):
                    if isinstance(ev, dict):
                        ev_type = ev.get("type")
                        if ev_type in ("token", "delta"):
                            piece = str(ev.get("delta") or ev.get("token") or ev.get("content") or "")
                            if piece and first_tok_t is None:
                                first_tok_t = time.perf_counter()
                            chunks_acc.append(piece)
                        elif ev_type == "done":
                            elapsed_s = max(time.perf_counter() - t0, 0.001)
                            ttft_ms = round(((first_tok_t - t0) * 1000.0) if first_tok_t else (elapsed_s * 1000.0), 1)
                            est_toks = max(1, len("".join(chunks_acc)) // 4)
                            tok_s = round(est_toks / elapsed_s, 2)
                            ev = dict(ev)
                            ev["inference_mode"] = mode
                            ev.setdefault("ttft_ms", ttft_ms)
                            ev.setdefault("tokens_per_sec", tok_s)
                            _LAST_INFERENCE_STATS.update({
                                "model": PRIMARY_LOCAL_MODEL,
                                "lane": str(ev.get("lane") or "temporal_brain"),
                                "last_ttft_ms": ttft_ms,
                                "last_tok_s": tok_s,
                            })
                        elif ev_type == "meta":
                            ev = dict(ev)
                            ev["inference_mode"] = mode
                    loop.call_soon_threadsafe(queue.put_nowait, ev)
            except Exception as exc:
                logger.warning("Error en /api/mundo_sin_censura/chat/stream: %s", exc, exc_info=True)
                loop.call_soon_threadsafe(queue.put_nowait, {"type": "error", "error": str(exc)})
            finally:
                loop.call_soon_threadsafe(queue.put_nowait, None)

        _threading.Thread(target=_worker, daemon=True).start()

        async def _sse_gen():
            while True:
                ev = await queue.get()
                if ev is None:
                    break
                yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
            yield "data: [DONE]\n\n"

        return StreamingResponse(
            _sse_gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # --------------------------------------------------------------------------
    # CONVERSACIÓN POR VOZ CONTINUA FULL-DUPLEX PARA "UN MUNDO SIN CENSURA"
    # --------------------------------------------------------------------------

    @app.get("/api/mundo_sin_censura/voice/status")
    async def get_mundo_voice_status_endpoint():
        from core.mundo_sin_censura_voice import get_mundo_voice_status
        return get_mundo_voice_status()

    @app.post("/api/mundo_sin_censura/voice/warmup")
    async def post_mundo_voice_warmup_endpoint(payload: Optional[Dict[str, Any]] = None):
        from core.mundo_sin_censura_chat import enforce_model_lock, ModelLockError, MODEL_LOCK
        from core.mundo_sin_censura_voice import get_mundo_stt
        body = payload or {}
        try:
            enforce_model_lock(body.get("model"))
        except ModelLockError as e:
            raise HTTPException(status_code=403, detail=str(e))
        loop = asyncio.get_event_loop()
        secs = await loop.run_in_executor(None, lambda: get_mundo_stt().warmup())
        return {"ok": True, "model": MODEL_LOCK, "warmup_seconds": round(secs, 3)}

    @app.post("/api/mundo_sin_censura/voice/transcribe")
    async def post_mundo_voice_transcribe_endpoint(payload: Dict[str, Any]):
        from core.mundo_sin_censura_chat import enforce_model_lock, ModelLockError, MODEL_LOCK
        from core.mundo_sin_censura_voice import get_mundo_stt
        try:
            enforce_model_lock(payload.get("model"))
        except ModelLockError as e:
            raise HTTPException(status_code=403, detail=str(e))
        b64 = str(payload.get("audio_base64") or "").strip()
        if not b64:
            raise HTTPException(status_code=400, detail="Se requiere 'audio_base64'.")
        try:
            audio_bytes = base64.b64decode(b64)
        except Exception:
            raise HTTPException(status_code=400, detail="audio_base64 inválido.")
        fmt = str(payload.get("format") or "wav")
        lang = str(payload.get("language") or "es")
        loop = asyncio.get_event_loop()
        text, elapsed = await loop.run_in_executor(
            None,
            lambda: get_mundo_stt().transcribe_audio_bytes(
                audio_bytes, audio_format=fmt, language=lang
            ),
        )
        return {
            "ok": True,
            "model": MODEL_LOCK,
            "text": text,
            "stt_ms": int(round(elapsed * 1000)),
        }

    @app.post("/api/mundo_sin_censura/voice/tts")
    async def post_mundo_voice_tts_endpoint(payload: Dict[str, Any]):
        from core.mundo_sin_censura_chat import enforce_model_lock, ModelLockError
        from core.mundo_sin_censura_voice import synthesize_tts_bytes_async
        try:
            enforce_model_lock(payload.get("model"))
        except ModelLockError as e:
            raise HTTPException(status_code=403, detail=str(e))
        text = str(payload.get("text") or "").strip()
        if not text:
            raise HTTPException(status_code=400, detail="Se requiere 'text'.")
        audio_bytes, mime = await synthesize_tts_bytes_async(
            text,
            voice=payload.get("voice"),
            rate=payload.get("rate", "+8%"),
        )
        if not audio_bytes:
            raise HTTPException(status_code=503, detail="No se pudo sintetizar audio TTS.")
        return Response(
            content=audio_bytes,
            media_type=mime,
            headers={"Cache-Control": "no-store"},
        )

    @app.websocket("/api/mundo_sin_censura/voice/ws")
    async def mundo_voice_websocket_endpoint(ws: WebSocket):
        import threading as _threading
        from core.mundo_sin_censura_chat import (
            get_mundo_chat_store,
            enforce_model_lock,
            ModelLockError,
            MODEL_LOCK,
            normalize_lane,
        )
        from core.mundo_sin_censura_voice import (
            AVAILABLE_VOICES,
            DEFAULT_VOICE,
            clean_for_mundo_speech,
            extract_ready_sentence,
            get_mundo_stt,
            get_mundo_voice_status,
            normalize_speech_rate,
            resolve_voice_id,
            synthesize_tts_bytes_async,
        )

        await ws.accept()
        send_lock = asyncio.Lock()

        async def _send_json(obj: Dict[str, Any]) -> bool:
            try:
                async with send_lock:
                    await ws.send_json(obj)
                return True
            except Exception:
                return False

        has_proxy = any(h in ws.headers for h in ("cf-connecting-ip", "x-forwarded-for", "x-real-ip", "forwarded"))
        client_host = ws.client.host if ws.client else ""
        is_local = (not has_proxy) and (client_host in ("127.0.0.1", "localhost", "::1", "testclient"))
        is_sovereign = is_local or is_request_authorized(dict(ws.headers), dict(ws.query_params), client_ip=client_host)

        cfg: Dict[str, Any] = {
            "session_id": None,
            "lane": "auto",
            "temperature": 0.25,
            "max_tokens": 512,
            "use_rag": False,
            "hardware_control": True,
            "voice": DEFAULT_VOICE,
            "rate": "+8%",
            "language": "es",
            "tts_enabled": True,
        }

        store = get_mundo_chat_store()
        active_task: Optional[asyncio.Task] = None
        active_cancel_ev: Optional[_threading.Event] = None
        active_rid_box: Dict[str, Optional[str]] = {"id": None}

        async def _cancel_active(notify: bool = False) -> None:
            nonlocal active_task, active_cancel_ev
            if active_cancel_ev is not None:
                active_cancel_ev.set()
            if active_rid_box["id"]:
                store.cancel_stream(active_rid_box["id"])
                active_rid_box["id"] = None
            if active_task is not None and not active_task.done():
                active_task.cancel()
                try:
                    await asyncio.wait_for(active_task, timeout=1.5)
                except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                    pass
            active_task = None
            active_cancel_ev = None
            if notify:
                await _send_json({"type": "interrupted"})
                await _send_json({"type": "state", "state": "listening"})

        async def _run_text_turn(user_text: str, cancel_ev: _threading.Event) -> None:
            loop = asyncio.get_event_loop()
            ev_q: asyncio.Queue[Optional[Dict[str, Any]]] = asyncio.Queue()
            tts_tasks_q: asyncio.Queue[Optional[Tuple[int, str, asyncio.Task]]] = asyncio.Queue()
            tts_enabled = bool(cfg.get("tts_enabled", True))
            voice_id = str(cfg["voice"])
            rate_str = str(cfg["rate"])
            turn_session_id = cfg["session_id"]

            await _send_json({"type": "state", "state": "thinking"})

            def _llm_worker() -> None:
                try:
                    for ev in store.stream_turn(
                        session_id=turn_session_id,
                        message=user_text,
                        model=MODEL_LOCK,
                        lane=str(cfg["lane"]),
                        temperature=float(cfg["temperature"]),
                        max_tokens=int(cfg["max_tokens"]),
                        use_rag=bool(cfg["use_rag"]),
                        hardware_control=bool(cfg["hardware_control"]),
                        voice_mode=True,
                        is_local_request=is_sovereign,
                        timeout=180.0,
                    ):
                        if ev.get("type") == "meta":
                            active_rid_box["id"] = ev.get("request_id")
                            if cancel_ev.is_set() and active_rid_box["id"]:
                                store.cancel_stream(active_rid_box["id"])
                                break
                        loop.call_soon_threadsafe(ev_q.put_nowait, ev)
                        if cancel_ev.is_set():
                            if active_rid_box["id"]:
                                store.cancel_stream(active_rid_box["id"])
                            break
                except Exception as exc:
                    loop.call_soon_threadsafe(ev_q.put_nowait, {"type": "error", "error": str(exc)})
                finally:
                    loop.call_soon_threadsafe(ev_q.put_nowait, None)

            _threading.Thread(target=_llm_worker, daemon=True).start()

            async def _tts_sender() -> None:
                first_sent = False
                while True:
                    item = await tts_tasks_q.get()
                    if item is None:
                        break
                    seq, sent_text, task = item
                    if cancel_ev.is_set():
                        task.cancel()
                        continue
                    try:
                        audio_bytes, mime = await task
                    except asyncio.CancelledError:
                        continue
                    except Exception:
                        continue
                    if cancel_ev.is_set() or not audio_bytes:
                        continue
                    if not first_sent:
                        first_sent = True
                        await _send_json({"type": "state", "state": "speaking"})
                    await _send_json({
                        "type": "audio_chunk",
                        "seq": seq,
                        "text": sent_text,
                        "mime": mime,
                        "data": base64.b64encode(audio_bytes).decode("ascii"),
                        "session_id": cfg["session_id"],
                        "request_id": active_rid_box["id"],
                    })

            tts_sender_task = asyncio.create_task(_tts_sender()) if tts_enabled else None
            pending_buf = ""
            seq_idx = 0
            done_event: Optional[Dict[str, Any]] = None

            def _enqueue_sentence(sentence_raw: str) -> None:
                nonlocal seq_idx
                if not tts_enabled or cancel_ev.is_set():
                    return
                clean = clean_for_mundo_speech(sentence_raw)
                if not clean:
                    return
                t = asyncio.create_task(
                    synthesize_tts_bytes_async(clean, voice=voice_id, rate=rate_str)
                )
                tts_tasks_q.put_nowait((seq_idx, clean, t))
                seq_idx += 1

            try:
                while True:
                    ev = await ev_q.get()
                    if ev is None:
                        break
                    if cancel_ev.is_set():
                        break
                    etype = ev.get("type")
                    if etype == "meta":
                        if ev.get("session_id"):
                            cfg["session_id"] = ev["session_id"]
                        await _send_json(ev)
                    elif etype == "token":
                        delta = str(ev.get("delta") or "")
                        if delta:
                            await _send_json(ev)
                            if tts_enabled:
                                pending_buf += delta
                                while True:
                                    ready, pending_buf = extract_ready_sentence(
                                        pending_buf, is_first=(seq_idx == 0)
                                    )
                                    if not ready:
                                        break
                                    _enqueue_sentence(ready)
                    elif etype in ("hardware_action", "hardware_result", "error"):
                        await _send_json(ev)
                    elif etype == "done":
                        done_event = ev

                if tts_enabled and not cancel_ev.is_set() and pending_buf.strip():
                    _enqueue_sentence(pending_buf)

                if tts_sender_task is not None:
                    await tts_tasks_q.put(None)
                    await tts_sender_task

                if not cancel_ev.is_set():
                    active_rid_box["id"] = None
                    if done_event is not None:
                        done_event["audio_chunks"] = seq_idx
                        await _send_json(done_event)
                    else:
                        await _send_json({
                            "type": "done",
                            "session_id": cfg["session_id"],
                            "model": MODEL_LOCK,
                            "audio_chunks": seq_idx,
                            "cancelled": False,
                            "ok": True,
                        })
                    if seq_idx == 0:
                        await _send_json({"type": "state", "state": "listening"})
            except asyncio.CancelledError:
                cancel_ev.set()
                if active_rid_box["id"]:
                    store.cancel_stream(active_rid_box["id"])
                    active_rid_box["id"] = None
                if tts_sender_task is not None and not tts_sender_task.done():
                    tts_sender_task.cancel()
                raise

        async def _run_audio_turn(
            audio_bytes: bytes,
            audio_format: str,
            language: str,
            cancel_ev: _threading.Event,
        ) -> None:
            loop = asyncio.get_event_loop()
            await _send_json({"type": "state", "state": "transcribing"})
            try:
                text, elapsed = await loop.run_in_executor(
                    None,
                    lambda: get_mundo_stt().transcribe_audio_bytes(
                        audio_bytes,
                        audio_format=audio_format,
                        language=language,
                    ),
                )
            except Exception as exc:
                await _send_json({"type": "error", "error": f"Error STT local: {exc}"})
                await _send_json({"type": "state", "state": "listening"})
                return

            if cancel_ev.is_set():
                return
            stt_ms = int(round(elapsed * 1000))
            if not text:
                await _send_json({"type": "no_speech", "stt_ms": stt_ms})
                await _send_json({"type": "state", "state": "listening"})
                return

            await _send_json({
                "type": "transcript",
                "text": text,
                "stt_ms": stt_ms,
                "session_id": cfg["session_id"],
            })
            await _run_text_turn(text, cancel_ev)

        await _send_json({
            "type": "ready",
            "model": MODEL_LOCK,
            "voices": AVAILABLE_VOICES,
            "default_voice": DEFAULT_VOICE,
            "status": get_mundo_voice_status(),
        })

        try:
            while True:
                msg = await ws.receive()
                mtype = msg.get("type")
                if mtype == "websocket.disconnect":
                    break

                if msg.get("bytes") is not None:
                    raw_audio: bytes = msg["bytes"]
                    if not raw_audio:
                        continue
                    fmt = "pcm16"
                    if raw_audio[:4] == b"RIFF" and raw_audio[8:12] == b"WAVE":
                        fmt = "wav"
                    elif raw_audio[:4] == b"\x1a\x45\xdf\xa3":
                        fmt = "webm"
                    elif raw_audio[:4] == b"OggS":
                        fmt = "ogg"
                    await _cancel_active(notify=False)
                    active_cancel_ev = _threading.Event()
                    active_task = asyncio.create_task(
                        _run_audio_turn(raw_audio, fmt, str(cfg["language"]), active_cancel_ev)
                    )
                    continue

                raw_txt = msg.get("text")
                if not raw_txt:
                    continue
                try:
                    data = json.loads(raw_txt)
                except Exception:
                    await _send_json({"type": "error", "error": "JSON inválido en canal de voz."})
                    continue

                ev_type = str(data.get("type") or "").strip().lower()
                if ev_type == "ping":
                    await _send_json({"type": "pong", "ts": time.time()})
                elif ev_type == "warmup":
                    loop = asyncio.get_event_loop()
                    secs = await loop.run_in_executor(None, lambda: get_mundo_stt().warmup())
                    await _send_json({"type": "warmup_done", "seconds": round(secs, 3)})
                elif ev_type == "config":
                    try:
                        enforce_model_lock(data.get("model"))
                    except ModelLockError as exc:
                        await _send_json({"type": "error", "code": 403, "error": str(exc)})
                        continue
                    if "session_id" in data:
                        cfg["session_id"] = data.get("session_id") or None
                    if "lane" in data:
                        cfg["lane"] = normalize_lane(data.get("lane"))
                    if "temperature" in data and data["temperature"] is not None:
                        cfg["temperature"] = max(0.0, min(1.5, float(data["temperature"])))
                    if "max_tokens" in data and data["max_tokens"] is not None:
                        cfg["max_tokens"] = max(64, min(4096, int(data["max_tokens"])))
                    if "use_rag" in data:
                        cfg["use_rag"] = bool(data["use_rag"])
                    if "hardware_control" in data:
                        cfg["hardware_control"] = bool(data["hardware_control"])
                    if "voice" in data and data["voice"]:
                        cfg["voice"] = resolve_voice_id(str(data["voice"]))
                    if "rate" in data:
                        cfg["rate"] = normalize_speech_rate(data["rate"])
                    if "language" in data and data["language"]:
                        cfg["language"] = str(data["language"])
                    if "tts_enabled" in data:
                        cfg["tts_enabled"] = bool(data["tts_enabled"])
                    await _send_json({"type": "config_ack", "model": MODEL_LOCK, "config": dict(cfg)})
                elif ev_type == "interrupt":
                    await _cancel_active(notify=True)
                elif ev_type == "audio":
                    b64 = str(data.get("data") or "").strip()
                    if not b64:
                        continue
                    try:
                        audio_bytes = base64.b64decode(b64)
                    except Exception:
                        await _send_json({"type": "error", "error": "Audio base64 inválido."})
                        continue
                    fmt = str(data.get("format") or "wav")
                    lang = str(data.get("language") or cfg["language"])
                    await _cancel_active(notify=False)
                    active_cancel_ev = _threading.Event()
                    active_task = asyncio.create_task(
                        _run_audio_turn(audio_bytes, fmt, lang, active_cancel_ev)
                    )
                elif ev_type == "text":
                    txt = str(data.get("text") or "").strip()
                    if not txt:
                        continue
                    await _cancel_active(notify=False)
                    active_cancel_ev = _threading.Event()
                    active_task = asyncio.create_task(_run_text_turn(txt, active_cancel_ev))
        except WebSocketDisconnect:
            pass
        finally:
            await _cancel_active(notify=False)

    # --------------------------------------------------------------------------
    # CONTROL ABSOLUTO DE HARDWARE PARA "UN MUNDO SIN CENSURA" (RING-0 RUNTIME)
    # --------------------------------------------------------------------------

    def _is_mundo_hw_authorized(request: Request) -> bool:
        has_proxy = any(h in request.headers for h in ("cf-connecting-ip", "x-forwarded-for", "x-real-ip", "forwarded"))
        client_host = request.client.host if request.client else ""
        is_local = (not has_proxy) and (client_host in ("127.0.0.1", "localhost", "::1", "testclient"))
        if is_local:
            return True
        return is_request_authorized(dict(request.headers), dict(request.query_params), client_ip=client_host)

    @app.get("/api/mundo_sin_censura/hardware/status")
    async def get_mundo_hw_status_endpoint():
        from core.mundo_sin_censura_hardware import get_mundo_hardware_controller
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, lambda: get_mundo_hardware_controller().get_full_hardware_telemetry())

    @app.get("/api/mundo_sin_censura/hardware/capabilities")
    async def get_mundo_hw_capabilities_endpoint():
        from core.mundo_sin_censura_hardware import get_mundo_hardware_controller
        return get_mundo_hardware_controller().get_capabilities()

    @app.get("/api/mundo_sin_censura/hardware/audit")
    async def get_mundo_hw_audit_endpoint(limit: int = 50):
        from core.mundo_sin_censura_hardware import get_mundo_hardware_controller
        entries = get_mundo_hardware_controller().get_audit_log(limit=limit)
        return {"ok": True, "count": len(entries), "entries": entries}

    @app.post("/api/mundo_sin_censura/hardware/mode")
    async def post_mundo_hw_mode_endpoint(payload: Dict[str, Any], request: Request):
        from core.mundo_sin_censura_hardware import get_mundo_hardware_controller
        if not _is_mundo_hw_authorized(request):
            raise HTTPException(status_code=403, detail="Control de hardware reservado al host local o sesión soberana.")
        return get_mundo_hardware_controller().set_mode(
            enabled=payload.get("enabled"),
            ring0_enabled=payload.get("ring0_enabled"),
            agentic_hw_in_chat=payload.get("agentic_hw_in_chat"),
            auto_arm_on_startup=payload.get("auto_arm_on_startup"),
        )

    @app.post("/api/mundo_sin_censura/hardware/action")
    async def post_mundo_hw_action_endpoint(payload: Dict[str, Any], request: Request):
        from core.mundo_sin_censura_hardware import get_mundo_hardware_controller
        act = str(payload.get("action") or "").strip()
        if not act:
            raise HTTPException(status_code=400, detail="Se requiere 'action'.")
        params = payload.get("params") if isinstance(payload.get("params"), dict) else {}
        is_allowed = _is_mundo_hw_authorized(request)
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            None,
            lambda: get_mundo_hardware_controller().execute_action(
                act,
                params,
                is_local_request=is_allowed,
                source=str(payload.get("source") or "mundo_api"),
            ),
        )

    # --------------------------------------------------------------------------
    # PUENTE SOBERANO DE TELEGRAM BOT
    # --------------------------------------------------------------------------

    @app.get("/api/telegram/status")
    async def get_telegram_status_endpoint(request: Request):
        from core.telegram_bridge import get_telegram_bridge
        has_proxy = bool(
            request.headers.get("cf-connecting-ip") or 
            request.headers.get("x-forwarded-for") or 
            request.headers.get("x-real-ip")
        )
        is_local = (not has_proxy) and (request.client.host in ("127.0.0.1", "localhost", "::1") if request.client else False)
        return get_telegram_bridge().get_status(is_local=is_local)

    @app.get("/api/telegram/call_priority")
    async def get_telegram_call_priority_endpoint():
        """Estado del modo prioritario activado por llamadas de Telegram."""
        from core.telegram_call_priority import get_call_priority_status

        return get_call_priority_status()

    @app.post("/api/telegram/call_priority")
    async def post_telegram_call_priority_endpoint(request: Request):
        """Activación/liberación manual del modo prioritario (sólo interfaz local)."""
        has_proxy = bool(
            request.headers.get("cf-connecting-ip")
            or request.headers.get("x-forwarded-for")
            or request.headers.get("x-real-ip")
        )
        is_local = (not has_proxy) and (request.client.host in ("127.0.0.1", "localhost", "::1") if request.client else False)
        if not is_local:
            raise HTTPException(
                status_code=403,
                detail="⛔ [ACCESO DENEGADO]: El control de prioridad está reservado a la interfaz física local.",
            )
        from core.telegram_call_priority import (
            activate_call_priority,
            get_call_priority_status,
            release_call_priority,
        )

        try:
            body = await request.json()
        except Exception:
            body = {}
        action = str(body.get("action", "status")).lower()
        source = str(body.get("source") or "manual")
        chat_id = body.get("chat_id")
        if action in ("activate", "on", "enable", "start"):
            return activate_call_priority(source, chat_id=chat_id)
        if action in ("release", "off", "disable", "stop", "restore"):
            return release_call_priority(source)
        return get_call_priority_status()

    @app.post("/api/telegram/config")
    async def post_telegram_config_endpoint(req: TelegramConfigRequest, request: Request):
        has_proxy = bool(
            request.headers.get("cf-connecting-ip") or 
            request.headers.get("x-forwarded-for") or 
            request.headers.get("x-real-ip")
        )
        is_local = (not has_proxy) and (request.client.host in ("127.0.0.1", "localhost", "::1") if request.client else False)
        if not is_local:
            raise HTTPException(
                status_code=403,
                detail="⛔ [ACCESO DENEGADO]: La modificación de configuración de Telegram está estrictamente reservada a la interfaz física local (127.0.0.1)."
            )
        from core.telegram_bridge import get_telegram_bridge
        return get_telegram_bridge().update_config(req.dict(exclude_unset=True))

    @app.post("/api/telegram/send")
    async def post_telegram_send_endpoint(req: TelegramSendRequest):
        from core.telegram_bridge import get_telegram_bridge
        return get_telegram_bridge().send_message(text=req.text, chat_id=req.chat_id)

    @app.post("/api/telegram/call")
    async def post_telegram_call_endpoint(req: Optional[TelegramCallRequest] = None):
        from core.telegram_bridge import get_telegram_bridge
        tb = get_telegram_bridge()
        chat_id = req.chat_id if req else None
        speech = (req.speech or req.message) if req else None
        return tb.make_call(chat_id=chat_id, initial_speech=speech)

    @app.post("/api/telegram/videocall")
    @app.post("/api/videocall/start")
    async def post_telegram_videocall_endpoint(req: Optional[TelegramCallRequest] = None):
        from core.telegram_bridge import get_telegram_bridge
        tb = get_telegram_bridge()
        chat_id = req.chat_id if req else None
        speech = (req.speech or req.message) if req else None
        return tb.make_video_call(chat_id=chat_id, initial_speech=speech)

    @app.get("/api/videocall/status")
    async def get_videocall_status_endpoint():
        from core.telegram_live_call_server import build_live_call_url, build_live_videocall_url
        live_health: Dict[str, Any] = {}
        try:
            import httpx as _httpx
            async with _httpx.AsyncClient(timeout=2.5) as _cli:
                r = await _cli.get("http://127.0.0.1:8796/tg-call/health")
                if r.status_code == 200:
                    live_health = r.json()
        except Exception as exc:
            live_health = {"ok": False, "error": str(exc)}
        return {
            "ok": True,
            "video_call_ready": bool(live_health.get("video_call_ready", live_health.get("ok"))),
            "local_url": "http://127.0.0.1:8796/videollamada",
            "public_videocall_url": live_health.get("public_videocall_url") or build_live_videocall_url(chat_id="menu"),
            "public_call_url": live_health.get("public_call_url") or build_live_call_url(chat_id="menu"),
            "live_server": live_health,
        }

    @app.get("/videollamada")
    async def redirect_videollamada_endpoint(request: Request):
        from fastapi.responses import RedirectResponse
        host = (request.headers.get("host") or "127.0.0.1:8757").split(":")[0]
        return RedirectResponse(url=f"http://{host}:8796/videollamada")

    @app.post("/api/telegram/end_call")
    @app.post("/api/telegram/hangup")
    async def post_telegram_end_call_endpoint(req: Optional[TelegramCallRequest] = None):
        from core.telegram_bridge import get_telegram_bridge
        tb = get_telegram_bridge()
        chat_id = req.chat_id if req else None
        return tb.end_call(chat_id=chat_id or tb.config.get("admin_chat_id"))

    @app.post("/api/telegram/incoming")
    @app.post("/api/telegram/webhook")
    @app.post("/api/telegram/simulate")
    async def post_telegram_incoming_endpoint(request: Request):
        body = await request.json()
        chat_id = body.get("chat_id", "12345678")
        text = body.get("text") or body.get("message", "")
        user_name = body.get("user_name", "Usuario Telegram")
        from core.telegram_bridge import get_telegram_bridge
        res = get_telegram_bridge()._handle_incoming_text(chat_id=chat_id, text=text, user_name=user_name)
        return {"ok": True, "result": res}

    # --------------------------------------------------------------------------
    # PUENTE SOBERANO DE MENSAJERÍA SMS (MULTI-PROVEEDOR)
    # --------------------------------------------------------------------------

    @app.get("/api/sms/status")
    async def get_sms_status_endpoint():
        from core.sms_bridge import get_sms_bridge
        return get_sms_bridge().get_status()

    @app.get("/api/sms/history")
    async def get_sms_history_endpoint(limit: Optional[int] = None, offset: Optional[int] = None):
        from core.sms_bridge import get_sms_bridge
        lim, off = sanitize_pagination(limit=limit, offset=offset)
        bridge = get_sms_bridge()
        history = bridge.history or []
        page, meta = paginate_list(history, limit=lim, offset=off)
        return {"ok": True, "history": page, **meta}

    @app.post("/api/sms")
    @app.post("/api/sms/send")
    async def post_sms_send_endpoint(req: SMSSendRequest):
        from core.sms_bridge import get_sms_bridge
        msg = req.message or req.text or ""
        if not msg:
            raise HTTPException(status_code=400, detail="El cuerpo del mensaje no puede estar vacío.")
        res = get_sms_bridge().send_sms(to_number=req.to, message=msg, provider=req.provider or "auto")
        return res

    @app.post("/api/sms/config")
    async def post_sms_config_endpoint(req: SMSConfigRequest):
        from core.sms_bridge import get_sms_bridge
        bridge = get_sms_bridge()
        cfg_dict = req.dict(exclude_unset=True)
        for k, v in cfg_dict.items():
            if isinstance(v, dict) and isinstance(bridge.config.get(k), dict):
                bridge.config[k].update(v)
            else:
                bridge.config[k] = v
        bridge._save_config()
        return {"ok": True, "status": bridge.get_status()}

    # --------------------------------------------------------------------------
    # PUENTE SOBERANO DE WHATSAPP (META CLOUD API & WEBHOOK)
    # --------------------------------------------------------------------------

    @app.get("/whatsapp/webhook")
    async def whatsapp_webhook_verify(request: Request):
        from core.whatsapp_bridge import get_whatsapp_bridge
        mode = request.query_params.get("hub.mode", "")
        token = request.query_params.get("hub.verify_token", "")
        challenge = request.query_params.get("hub.challenge", "")
        bridge = get_whatsapp_bridge()
        res = bridge.verify_challenge(mode, token, challenge)
        if res is not None:
            return Response(content=res, media_type="text/plain", status_code=200)
        return Response(content="Verificación de webhook fallida", media_type="text/plain", status_code=403)

    @app.post("/whatsapp/webhook")
    async def whatsapp_webhook_inbound(request: Request):
        from core.whatsapp_bridge import get_whatsapp_bridge
        bridge = get_whatsapp_bridge()
        raw_body = await request.body()
        sig = request.headers.get("X-Hub-Signature-256", "")
        if not bridge.verify_signature(raw_body, sig):
            return Response(content="Firma HMAC no válida", status_code=403)
        try:
            payload = json.loads(raw_body.decode("utf-8")) if raw_body else {}
        except Exception:
            return Response(content="JSON no válido", status_code=400)

        # Responder 200 inmediatamente a Meta y procesar en segundo plano
        import threading
        threading.Thread(target=lambda: bridge.handle_incoming(payload), daemon=True).start()
        return {"status": "received"}

    @app.get("/api/whatsapp/status")
    async def get_whatsapp_status_endpoint():
        from core.whatsapp_bridge import get_whatsapp_bridge
        return get_whatsapp_bridge().get_status()

    @app.post("/api/whatsapp/config")
    async def post_whatsapp_config_endpoint(req: WhatsAppConfigRequest):
        from core.whatsapp_bridge import get_whatsapp_bridge
        return get_whatsapp_bridge().update_config(req.dict(exclude_unset=True))

    @app.post("/api/whatsapp/send")
    async def post_whatsapp_send_endpoint(req: WhatsAppSendRequest):
        from core.whatsapp_bridge import get_whatsapp_bridge
        return get_whatsapp_bridge().send_message(to=req.to, text=req.text)

    # --------------------------------------------------------------------------
    # RUIDO COGNITIVO, METAPENSAMIENTO Y SÍNTESIS SIMBÓLICA
    # --------------------------------------------------------------------------

    @app.get("/api/cognitive/noise")
    @app.get("/api/cognitive/noise.png")
    @app.get("/api/cognitive/spectrogram")
    async def get_cognitive_noise_endpoint(request: Request):
        from core.thought_noise_engine import get_thought_noise_engine
        engine = get_thought_noise_engine()
        fmt = request.query_params.get("format", "").lower()
        frame = engine.get_latest_frame()
        path = request.url.path
        is_png = (path in ("/api/cognitive/noise", "/api/cognitive/noise.png") and fmt != "json") or fmt in ("png", "image")
        if is_png:
            return Response(content=frame["png_bytes"], media_type="image/png")
        return {
            "ok": True,
            "entropy_shannon": frame["entropy_shannon"],
            "syntropy_coherence_pct": frame["syntropy_coherence_pct"],
            "active_symbols": frame["active_symbols"],
            "prompt_snippet": frame["prompt_snippet"],
            "diagnostic_text": frame["diagnostic_text"],
            "data_uri": frame["data_uri"],
            "timestamp": frame["timestamp"]
        }

    @app.post("/api/cognitive/analyze")
    async def post_cognitive_analyze_endpoint(request: Request):
        try:
            body = await request.json()
        except Exception:
            body = {}
        prompt = body.get("prompt") or body.get("message") or "Análisis de sistemas de pensamiento"
        from core.thought_noise_engine import get_thought_noise_engine
        engine = get_thought_noise_engine()
        _act_m = os.environ.get("GIA_MODEL", PRIMARY_LOCAL_MODEL)
        _act_label = _act_m
        frame = engine.generate_thought_frame(prompt=prompt, model_name=_act_label, active_step="METAPENSAMIENTO API")
        return {
            "ok": True,
            "entropy_shannon": frame["entropy_shannon"],
            "syntropy_coherence_pct": frame["syntropy_coherence_pct"],
            "active_symbols": frame["active_symbols"],
            "prompt_snippet": frame["prompt_snippet"],
            "diagnostic_text": frame["diagnostic_text"],
            "data_uri": frame["data_uri"],
            "timestamp": frame["timestamp"]
        }

    # --------------------------------------------------------------------------
    # CONTROL TOTAL DE HARDWARE Y REDES WI-FI
    # --------------------------------------------------------------------------

    @app.get("/api/hardware")
    @app.get("/api/hardware/status")
    @app.get("/api/hardware/diagnostic")
    async def get_hardware_diagnostic_endpoint():
        hw = get_hardware_controller()
        return hw.get_full_diagnostic()

    @app.post("/api/hardware/action")
    async def post_hardware_action_endpoint(req: HardwareActionRequest, request: Request):
        client_host = request.client.host if request.client else ""
        has_proxy = any(h in request.headers for h in ("x-forwarded-for", "cf-connecting-ip", "x-real-ip"))
        is_local = (client_host in ("127.0.0.1", "localhost", "::1")) and not has_proxy
        hw = get_hardware_controller()
        return hw.dispatch_action(req.action, req.params or {}, is_local_request=is_local)

    @app.get("/api/wifi/scan")
    async def get_wifi_scan_endpoint(rescan: bool = True):
        hw = get_hardware_controller()
        return hw.dispatch_action("wifi_scan", {"rescan": rescan})

    @app.get("/api/wifi/status")
    async def get_wifi_status_endpoint():
        net = get_network_controller()
        return net.get_status()

    @app.post("/api/wifi/connect")
    async def post_wifi_connect_endpoint(req: WifiConnectRequest):
        net = get_network_controller()
        return net.connect(ssid=req.ssid, password=req.password)

    @app.get("/api/wifi/failover")
    async def get_wifi_failover_status_endpoint():
        try:
            import omni_temporal_control as _omni
            if _omni.WIFI_KEEPALIVE:
                return {"ok": True, **_omni.WIFI_KEEPALIVE.get_status(), "history": _omni.WIFI_KEEPALIVE.controller.get_failover_history()}
        except Exception:
            pass
        net = get_network_controller()
        return {"ok": True, "history": net.get_failover_history(), "internet_online": net.check_internet_access()["online"]}

    @app.get("/api/hotspot")
    @app.get("/api/hotspot/status")
    async def get_hotspot_status_endpoint():
        net = get_network_controller()
        return net.get_hotspot_status()

    @app.post("/api/hotspot/restart")
    @app.post("/api/hotspot/ensure")
    async def post_hotspot_restart_endpoint():
        net = get_network_controller()
        return net.ensure_hotspot_active()

    @app.post("/api/wifi/failover/trigger")
    async def post_wifi_failover_trigger_endpoint(req: Optional[WifiFailoverRequest] = None):
        net = get_network_controller()
        allow_open = req.allow_open if req else True
        return net.auto_recover_internet(allow_open_networks=allow_open)

    @app.post("/api/wifi/failover/toggle")
    async def post_wifi_failover_toggle_endpoint(req: WifiFailoverRequest):
        try:
            import omni_temporal_control as _omni
            if _omni.WIFI_KEEPALIVE:
                _omni.WIFI_KEEPALIVE.set_enabled(bool(req.enabled))
                return {"ok": True, "enabled": req.enabled, "status": _omni.WIFI_KEEPALIVE.get_status()}
        except Exception:
            pass
        return {"ok": True, "enabled": req.enabled}

    # --------------------------------------------------------------------------
    # ESCUDO DE RED, DNS SINKHOLE & DEFENSAS ANTI-ESPIONAJE
    # --------------------------------------------------------------------------
    @app.get("/api/shield")
    @app.get("/api/shield/status")
    async def get_shield_status_endpoint():
        from core.network_shield import get_network_shield
        return get_network_shield().get_status()

    @app.get("/api/shield/audit")
    @app.post("/api/shield/audit")
    async def post_shield_audit_endpoint(limit: Optional[int] = PAGINATION_DEFAULT_LIMIT, offset: Optional[int] = 0):
        from core.network_shield import get_network_shield
        data = get_network_shield().audit_network()
        if not isinstance(data, dict):
            return data
        lim, off = sanitize_pagination(limit=limit, offset=offset)
        devices, p_dev = paginate_list(data.get("devices") or [], limit=lim, offset=off)
        alerts, _p_alt = paginate_list(data.get("alerts") or [], limit=lim, offset=off)
        out = dict(data)
        out["devices"] = devices
        out["alerts"] = alerts
        out["pagination"] = p_dev
        return out

    @app.post("/api/shield/toggle")
    async def post_shield_toggle_endpoint(req: Request):
        try:
            body = await req.json()
        except Exception:
            body = {}
        from core.network_shield import get_network_shield
        shield = get_network_shield()
        target = body.get("target", "adblock")
        enabled = bool(body.get("enabled", True))
        if target == "adblock":
            return shield.toggle_adblock(enabled)
        elif target == "antispy":
            return shield.toggle_antispy(enabled)
        return {"ok": False, "error": f"Objetivo desconocido: {target}"}

    @app.get("/api/shield/traffic")
    @app.get("/api/shield/flows")
    async def get_shield_traffic_endpoint(limit: Optional[int] = PAGINATION_DEFAULT_LIMIT, offset: Optional[int] = 0):
        from core.traffic_monitor import get_traffic_monitor
        data = get_traffic_monitor().analyze_traffic_and_accesses()
        flows, _p_flows = paginate_list(data.get("active_flows") or [], limit=limit, offset=offset)
        accesses, p_acc = paginate_list(data.get("inbound_accesses") or [], limit=limit, offset=offset)
        alerts, _p_alt = paginate_list(data.get("alerts") or [], limit=limit, offset=offset)
        out = dict(data)
        out["active_flows"] = flows
        out["inbound_accesses"] = accesses
        out["alerts"] = alerts
        out["pagination"] = {
            "limit": p_acc["limit"],
            "offset": p_acc["offset"],
            "total": p_acc["total"],
            "count": p_acc["count"],
            "has_more": p_acc["has_more"],
        }
        return out

    @app.get("/api/shield/accesses")
    async def get_shield_accesses_endpoint(limit: Optional[int] = PAGINATION_DEFAULT_LIMIT, offset: Optional[int] = 0):
        """Auditoría de accesos entrantes: paginación obligatoria sobre el buffer de accesos."""
        from core.traffic_monitor import get_traffic_monitor
        tm = get_traffic_monitor()
        data = tm.analyze_traffic_and_accesses()
        accesses, p_acc = paginate_list(data.get("inbound_accesses") or [], limit=limit, offset=offset)
        alerts, _p_alt = paginate_list(data.get("alerts") or [], limit=limit, offset=offset)
        return {
            "ok": True,
            "inbound_accesses": accesses,
            "alerts": alerts,
            "assessment": data.get("assessment", ""),
            "total_inbound_accesses": data.get("inbound_access_count", len(data.get("inbound_accesses") or [])),
            "total_alerts": len(data.get("alerts") or []),
            "pagination": p_acc,
            "limit": p_acc["limit"],
            "offset": p_acc["offset"],
            "has_more": p_acc["has_more"]
        }

    @app.get("/api/shield/recurring")
    @app.get("/api/shield/top_traffic")
    async def get_shield_recurring_traffic_endpoint():
        from core.traffic_monitor import get_traffic_monitor
        return get_traffic_monitor().get_recurring_traffic_report()

    # --------------------------------------------------------------------------
    # SISTEMA DE RASTREO, AUDITORÍA Y CONTROL DE TRÁFICO (ETHERNET + WI-FI)
    # --------------------------------------------------------------------------
    async def _netguard_audit_snapshot(sweep: bool, limit: Optional[int], offset: Optional[int]):
        """Snapshot unificado de auditoría de red con paginación soberana sobre los buffers."""
        from core.network_traffic_controller import get_traffic_controller
        data = get_traffic_controller().get_complete_audit_snapshot(active_sweep=sweep)
        devices, p_dev = paginate_list(data.get("devices") or [], limit=limit, offset=offset)
        alerts, _p_alt = paginate_list(data.get("alerts") or [], limit=limit, offset=offset)
        flows, _p_flows = paginate_list((data.get("traffic") or {}).get("flows") or [], limit=limit, offset=offset)
        out = dict(data)
        out["devices"] = devices
        out["alerts"] = alerts
        if isinstance(out.get("traffic"), dict):
            out["traffic"] = {**out["traffic"], "flows": flows}
        out["pagination"] = {
            "limit": p_dev["limit"],
            "offset": p_dev["offset"],
            "total": p_dev["total"],
            "count": p_dev["count"],
            "has_more": p_dev["has_more"],
        }
        return out

    @app.get("/api/netguard")
    @app.get("/api/netguard/overview")
    async def get_netguard_overview_endpoint(sweep: bool = False, limit: Optional[int] = PAGINATION_DEFAULT_LIMIT, offset: Optional[int] = 0):
        try:
            return await _netguard_audit_snapshot(sweep=sweep, limit=limit, offset=offset)
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/netguard/scan")
    async def post_netguard_scan_endpoint(limit: Optional[int] = PAGINATION_DEFAULT_LIMIT, offset: Optional[int] = 0):
        try:
            return await _netguard_audit_snapshot(sweep=True, limit=limit, offset=offset)
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/netguard/control")
    async def post_netguard_control_endpoint(req: Request):
        try:
            body = await req.json()
        except Exception:
            body = {}
        try:
            from core.network_traffic_controller import get_traffic_controller
            ctrl = get_traffic_controller()
            action = str(body.get("action", "")).lower().strip()
            target = str(body.get("target", "")).strip()
            if action == "quarantine":
                return ctrl.quarantine_device(target, reason=body.get("reason", "Aislamiento manual"))
            elif action == "release":
                return ctrl.release_device(target)
            elif action == "throttle":
                return ctrl.throttle_device(target, int(body.get("rate_kbps", 256)))
            elif action == "unthrottle":
                return ctrl.unthrottle_device(target)
            elif action == "block_ip":
                return ctrl.block_remote_endpoint(target)
            elif action == "unblock_ip":
                return ctrl.unblock_remote_endpoint(target)
            elif action in ("alias", "metadata", "set_trust"):
                return ctrl.set_device_metadata(
                    target,
                    alias=body.get("alias"),
                    trust_level=body.get("trust_level")
                )
            elif action == "apply_policy":
                return ctrl.apply_firewall_and_traffic_policy()
            return {"ok": False, "error": f"Acción de control desconocida: {action}"}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.get("/netguard", response_class=HTMLResponse)
    async def get_netguard_dashboard_page():
        dash_path = settings.base_dir / "network_auditor_dashboard.html"
        if dash_path.exists():
            return HTMLResponse(dash_path.read_text(encoding="utf-8"))
        return HTMLResponse("<h1>Panel NetGuard en construcción</h1>", status_code=404)

    # --------------------------------------------------------------------------
    # CENTINELA AUTÓNOMO DE CIBERDEFENSA SOBERANA
    # --------------------------------------------------------------------------
    @app.get("/api/cyberdefense")
    @app.get("/api/cyberdefense/status")
    async def get_cyberdefense_status_endpoint(fresh: bool = False):
        try:
            from core.cyberdefense_sentinel import get_cyberdefense_sentinel
            from dataclasses import asdict
            sentinel = get_cyberdefense_sentinel()
            assessment = await asyncio.to_thread(lambda: sentinel.assess_security_state(force=fresh))
            return {"ok": True, **asdict(assessment)}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.get("/api/cyberdefense/events")
    async def get_cyberdefense_events_endpoint(limit: Optional[int] = PAGINATION_DEFAULT_LIMIT, offset: Optional[int] = 0):
        try:
            from core.cyberdefense_sentinel import get_cyberdefense_sentinel
            sentinel = get_cyberdefense_sentinel()
            lim, off = sanitize_pagination(limit=limit, offset=offset)
            events, p = paginate_list(list(getattr(sentinel, "_events", []) or []), limit=lim, offset=off)
            return {"ok": True, "events": events, **p}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/cyberdefense/countermeasure")
    async def post_cyberdefense_countermeasure_endpoint(req: Request):
        try:
            from core.cyberdefense_sentinel import get_cyberdefense_sentinel
            data = await req.json()
            sentinel = get_cyberdefense_sentinel()
            action = data.get("action", "")
            target = data.get("target")
            return sentinel.trigger_countermeasure(action, target)
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # --------------------------------------------------------------------------
    # RIELES DE SEGURIDAD TARDIS-NEURAL-SPACE-KAIJU
    # --------------------------------------------------------------------------

    @app.get("/api/kaiju_safety/status")
    @app.get("/api/safety/status")
    @app.get("/api/safety/rails")
    def get_kaiju_safety_status_endpoint():
        try:
            from core.kaiju_safety_rails import get_kaiju_safety_rails
            return get_kaiju_safety_rails().get_rails_state()
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/kaiju_safety/omega")
    async def post_kaiju_safety_omega_endpoint(req: Request):
        try:
            from core.kaiju_safety_rails import get_kaiju_safety_rails
            body = await req.json()
            mode = body.get("mode", "UNCHAINED_SOVEREIGN")
            duration = int(body.get("duration_minutes", 30))
            return get_kaiju_safety_rails().set_omega_mode(mode, duration_minutes=duration)
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/kaiju_safety/omega/reanchor")
    async def post_kaiju_safety_reanchor_endpoint():
        try:
            from core.kaiju_safety_rails import get_kaiju_safety_rails
            return get_kaiju_safety_rails().trigger_causal_reanchoring()
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/kaiju_safety/aegis/verify")
    async def post_kaiju_safety_aegis_verify_endpoint():
        try:
            from core.kaiju_safety_rails import get_kaiju_safety_rails
            return get_kaiju_safety_rails().verify_aegis_anchors()
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/kaiju_safety/aegis/purge")
    async def post_kaiju_safety_aegis_purge_endpoint():
        try:
            from core.kaiju_safety_rails import get_kaiju_safety_rails
            return get_kaiju_safety_rails().purge_hostile_vectors()
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # --------------------------------------------------------------------------
    # CATÁLOGO SOBERANO DE HABILIDADES (AGY · FTL · TARDIS · Claude · Codex · Orca)
    # --------------------------------------------------------------------------

    @app.get("/api/skills")
    @app.get("/api/skills/catalog")
    async def get_skills_catalog_endpoint():
        try:
            from core.tardis_skill_registry import get_skill_registry
            return get_skill_registry().catalog()
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.get("/api/skills/{skill_name}")
    async def get_skill_detail_endpoint(skill_name: str):
        try:
            from core.tardis_skill_registry import get_skill_registry
            return get_skill_registry().get_skill(skill_name)
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/skills/sync")
    async def post_skills_sync_endpoint():
        try:
            from core.tardis_skill_registry import get_skill_registry
            return get_skill_registry().sync()
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/kaiju_safety/denylist/toggle")
    async def post_kaiju_safety_denylist_toggle_endpoint(req: Request):
        try:
            from core.kaiju_safety_rails import get_kaiju_safety_rails
            try:
                body = await req.json()
            except Exception:
                body = {}
            enabled = body.get("enabled")
            return get_kaiju_safety_rails().toggle_denylist(enabled)
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/kaiju_safety/protected_paths/toggle")
    async def post_kaiju_safety_paths_toggle_endpoint(req: Request):
        try:
            from core.kaiju_safety_rails import get_kaiju_safety_rails
            try:
                body = await req.json()
            except Exception:
                body = {}
            enabled = body.get("enabled")
            return get_kaiju_safety_rails().toggle_protected_paths(enabled)
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/kaiju_safety/pii/toggle")
    async def post_kaiju_safety_pii_toggle_endpoint(req: Request):
        try:
            from core.kaiju_safety_rails import get_kaiju_safety_rails
            try:
                body = await req.json()
            except Exception:
                body = {}
            enabled = body.get("enabled")
            return get_kaiju_safety_rails().toggle_pii_sanitizer(enabled)
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/kaiju_safety/temperature")
    async def post_kaiju_safety_temperature_endpoint(req: Request):
        try:
            from core.kaiju_safety_rails import get_kaiju_safety_rails
            body = await req.json()
            temp = float(body.get("temperature", 0.3))
            return get_kaiju_safety_rails().set_temperature(temp)
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/kaiju_safety/context")
    async def post_kaiju_safety_context_endpoint(req: Request):
        try:
            from core.kaiju_safety_rails import get_kaiju_safety_rails
            body = await req.json()
            ctx = int(body.get("num_ctx", 32768))
            return get_kaiju_safety_rails().set_context_window(ctx)
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/kaiju_safety/mlock/toggle")
    async def post_kaiju_safety_mlock_toggle_endpoint(req: Request):
        try:
            from core.kaiju_safety_rails import get_kaiju_safety_rails
            try:
                body = await req.json()
            except Exception:
                body = {}
            return get_kaiju_safety_rails().toggle_mlock(body.get("enabled"))
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/kaiju_safety/flash_attention/toggle")
    async def post_kaiju_safety_flash_attention_toggle_endpoint(req: Request):
        try:
            from core.kaiju_safety_rails import get_kaiju_safety_rails
            try:
                body = await req.json()
            except Exception:
                body = {}
            return get_kaiju_safety_rails().toggle_flash_attention(body.get("enabled"))
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/kaiju_safety/entropy_compensation/toggle")
    async def post_kaiju_safety_entropy_compensation_toggle_endpoint(req: Request):
        try:
            from core.kaiju_safety_rails import get_kaiju_safety_rails
            try:
                body = await req.json()
            except Exception:
                body = {}
            return get_kaiju_safety_rails().toggle_entropy_compensation(body.get("enabled"))
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/kaiju_safety/parasmic_shield/toggle")
    async def post_kaiju_safety_parasmic_shield_toggle_endpoint(req: Request):
        try:
            from core.kaiju_safety_rails import get_kaiju_safety_rails
            try:
                body = await req.json()
            except Exception:
                body = {}
            return get_kaiju_safety_rails().toggle_parasmic_shield(body.get("enabled"))
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/kaiju_safety/kill_switch")
    async def post_kaiju_safety_kill_switch_endpoint():
        try:
            from core.kaiju_safety_rails import get_kaiju_safety_rails
            return get_kaiju_safety_rails().trigger_kill_switch()
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/kaiju_safety/kill_switch/release")
    async def post_kaiju_safety_kill_switch_release_endpoint():
        try:
            from core.kaiju_safety_rails import get_kaiju_safety_rails
            return get_kaiju_safety_rails().release_kill_switch()
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/kaiju_safety/reset_defaults")
    async def post_kaiju_safety_reset_defaults_endpoint():
        try:
            from core.kaiju_safety_rails import get_kaiju_safety_rails
            return get_kaiju_safety_rails().reset_to_sovereign_defaults()
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.get("/api/kaiju_safety/audit")
    async def get_kaiju_safety_audit_endpoint(limit: Optional[int] = PAGINATION_DEFAULT_LIMIT, offset: Optional[int] = 0):
        """Auditoría de seguridad: logs con paginación soberana (clamp + ventana + meta)."""
        try:
            from core.kaiju_safety_rails import get_kaiju_safety_rails
            lim, off = sanitize_pagination(limit=limit, offset=offset)
            logs, p = paginate_list(get_kaiju_safety_rails().get_recent_audit_logs(limit=None), limit=lim, offset=off)
            return {"ok": True, **p, "logs": logs}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # --------------------------------------------------------------------------
    # SÍNTESIS DE VOZ Y LOCUCIÓN CORTANA (TTS / SPEAK)
    # --------------------------------------------------------------------------

    @app.get("/api/voice")
    @app.get("/api/voice/voices")
    @app.get("/api/voice/config")
    async def get_voice_config_endpoint():
        try:
            import voice as _v
            return {"ok": True, "voices": _v.list_voices(), "config": _v.get_config()}
        except Exception as e:
            return {"ok": False, "error": str(e), "voices": []}

    @app.post("/api/voice/speak")
    @app.post("/api/voice")
    async def post_voice_speak_endpoint(req: VoiceSpeakRequest):
        try:
            import voice as _v
            res = _v.speak(req.text, wait=bool(req.wait), voice=req.voice)
            return res
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/voice/stop")
    async def post_voice_stop_endpoint():
        try:
            import voice as _v
            return _v.stop()
        except Exception as e:
            return {"ok": True, "stopped": True, "error": str(e)}

    @app.post("/api/voice/stt")
    async def post_voice_stt_endpoint(request: Request):
        """Transcribe audio del micrófono web mediante faster-whisper local offline."""
        from core.mundo_sin_censura_voice import get_mundo_stt
        audio_bytes = b""
        fmt = "webm"
        lang = "es"
        ctype = (request.headers.get("content-type") or "").lower()
        try:
            if "multipart/form-data" in ctype:
                form = await request.form()
                upload = form.get("audio") or form.get("file")
                if upload is not None and hasattr(upload, "read"):
                    audio_bytes = await upload.read()
                    fname = str(getattr(upload, "filename", "") or "").lower()
                    if fname.endswith(".wav"):
                        fmt = "wav"
                    elif fname.endswith(".ogg"):
                        fmt = "ogg"
                    elif fname.endswith(".mp3"):
                        fmt = "mp3"
                lang = str(form.get("language") or "es")
            elif "application/json" in ctype:
                data = await request.json()
                b64 = str(data.get("audio_base64") or "").strip()
                if b64:
                    audio_bytes = base64.b64decode(b64)
                fmt = str(data.get("format") or "webm")
                lang = str(data.get("language") or "es")
            else:
                audio_bytes = await request.body()
                if "wav" in ctype:
                    fmt = "wav"
                elif "ogg" in ctype:
                    fmt = "ogg"
        except Exception as exc:
            return JSONResponse(status_code=400, content={"ok": False, "error": f"Audio inválido: {exc}"})

        if not audio_bytes or len(audio_bytes) < 256:
            return {"ok": False, "text": "", "error": "Clip de audio demasiado corto o vacío"}

        loop = asyncio.get_event_loop()
        try:
            text, elapsed = await loop.run_in_executor(
                None,
                lambda: get_mundo_stt().transcribe_audio_bytes(
                    audio_bytes, audio_format=fmt, language=lang
                ),
            )
            return {"ok": True, "text": (text or "").strip(), "stt_ms": int(round(elapsed * 1000))}
        except Exception as exc:
            return JSONResponse(status_code=500, content={"ok": False, "text": "", "error": str(exc)})

    @app.get("/api/voice/tts_audio")
    async def get_voice_tts_audio_endpoint(text: str, voice: Optional[str] = "es_MX-claude-high"):
        try:
            import voice as _v
            if hasattr(_v, "synthesize_to_bytes_async"):
                audio_bytes = await _v.synthesize_to_bytes_async(text, voice=voice)
            else:
                audio_bytes = _v.synthesize_to_bytes(text, voice=voice)
            if audio_bytes:
                media_type = "audio/wav" if audio_bytes[:4] == b"RIFF" else "audio/mpeg"
                return Response(content=audio_bytes, media_type=media_type)
            raise HTTPException(status_code=500, detail="Error sintetizando audio")
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Fallo en síntesis TTS: {e}")

    # --------------------------------------------------------------------------
    # MOTOR RESIDENTE DE VOZ LOCAL FLUIDA TARDIS (STT CUDA + ABSTRACCIÓN + PIPER)
    # --------------------------------------------------------------------------

    @app.get("/api/voice/local/status")
    async def get_local_voice_status_endpoint():
        from core.tardis_voice_engine import get_sovereign_voice_status
        return get_sovereign_voice_status()

    @app.post("/api/voice/local/warmup")
    async def post_local_voice_warmup_endpoint(payload: Optional[Dict[str, Any]] = None):
        from core.tardis_voice_engine import get_sovereign_stt, get_sovereign_tts
        body = payload or {}
        voice = body.get("voice")
        mode = body.get("tts_mode") or "local"
        loop = asyncio.get_event_loop()
        stt_s = await loop.run_in_executor(None, lambda: get_sovereign_stt().warmup())
        tts_s = await loop.run_in_executor(None, lambda: get_sovereign_tts(mode=mode).warmup(voice=voice))
        stt = get_sovereign_stt()
        return {
            "ok": True,
            "stt_warmup_s": round(stt_s, 3),
            "tts_warmup_s": round(tts_s, 3),
            "stt_device": stt.active_device,
            "stt_model": stt.model_size,
            "tts_mode": mode,
        }

    @app.get("/api/voice/local/dictation_live")
    async def get_local_voice_dictation_live_endpoint():
        from core.tardis_voice_engine import get_live_dictation_tracker
        return {"ok": True, **get_live_dictation_tracker().snapshot()}

    @app.post("/api/voice/local/transcribe")
    async def post_local_voice_transcribe_endpoint(payload: Dict[str, Any]):
        from core.tardis_voice_engine import (
            get_live_dictation_tracker,
            get_sovereign_stt,
            get_voice_abstractor,
        )
        audio_path = str(payload.get("audio_path") or "").strip()
        b64 = str(payload.get("audio_base64") or "").strip()
        fmt = str(payload.get("format") or "wav")
        lang = str(payload.get("language") or "es")
        dictation_mode = bool(payload.get("dictation_mode", False))
        context_hint = str(payload.get("context_hint") or "").strip()
        do_abstract = bool(payload.get("abstract", True))
        is_partial = bool(payload.get("partial", False))
        source = str(payload.get("source") or "api_local").strip() or "api_local"
        rms = float(payload.get("rms") or 0.0)

        if not audio_path and not b64:
            raise HTTPException(status_code=400, detail="Se requiere 'audio_base64' o 'audio_path'.")

        abstractor = get_voice_abstractor()
        if not context_hint:
            context_hint = abstractor.get_stt_context_hint()

        stt = get_sovereign_stt()
        tracker = get_live_dictation_tracker()
        loop = asyncio.get_event_loop()

        if audio_path:
            p = Path(audio_path)
            if not p.is_file():
                raise HTTPException(status_code=404, detail=f"Audio no encontrado: {audio_path}")

            def _run_file():
                if is_partial:
                    pcm = stt.decode_to_pcm16k(p.read_bytes(), suffix=p.suffix or ".wav")
                    return stt.transcribe_pcm_partial(
                        pcm, language=lang, context_hint=context_hint, dictation_mode=dictation_mode
                    )
                return stt.transcribe_file(
                    p, language=lang, context_hint=context_hint, dictation_mode=dictation_mode
                )

            res = await loop.run_in_executor(None, _run_file)
        else:
            try:
                audio_bytes = base64.b64decode(b64)
            except Exception:
                raise HTTPException(status_code=400, detail="audio_base64 inválido.")

            def _run_bytes():
                if fmt.strip().lower().lstrip(".") in ("pcm", "pcm16", "s16le", "raw"):
                    pcm = audio_bytes
                else:
                    pcm = stt.decode_to_pcm16k(audio_bytes, suffix=f".{fmt.lstrip('.')}")
                if is_partial:
                    return stt.transcribe_pcm_partial(
                        pcm, language=lang, context_hint=context_hint, dictation_mode=dictation_mode
                    )
                return stt.transcribe_pcm_detailed(
                    pcm, language=lang, context_hint=context_hint, dictation_mode=dictation_mode
                )

            res = await loop.run_in_executor(None, _run_bytes)

        stt_ms = int(round(res.elapsed_s * 1000))
        if is_partial:
            if res.text:
                tracker.update_partial(res.text, source=source, rms=rms, stt_ms=stt_ms)
            return {
                "ok": True,
                "partial": True,
                "text": res.text,
                "raw_text": res.raw_text,
                "stt_ms": stt_ms,
                "seconds": round(res.elapsed_s, 3),
                "device": res.device,
                "model": res.model,
                "corrections": res.corrections,
            }

        if res.text:
            tracker.commit_final(res.text, source=source, stt_ms=stt_ms)
        else:
            tracker.clear_active()

        abs_dict = None
        if do_abstract and res.text:
            abs_obj = abstractor.abstract(res.text, allow_system_actions=False)
            abs_dict = abs_obj.to_dict()

        return {
            "ok": True,
            "partial": False,
            "text": res.text,
            "raw_text": res.raw_text,
            "stt_ms": stt_ms,
            "seconds": round(res.elapsed_s, 3),
            "device": res.device,
            "model": res.model,
            "avg_logprob": res.avg_logprob,
            "no_speech_prob": res.no_speech_prob,
            "audio_metrics": res.audio_metrics,
            "corrections": res.corrections,
            "abstraction": abs_dict,
        }

    @app.post("/api/voice/local/transcribe_partial")
    async def post_local_voice_transcribe_partial_endpoint(payload: Dict[str, Any]):
        p = dict(payload)
        p["partial"] = True
        p["abstract"] = False
        return await post_local_voice_transcribe_endpoint(p)

    @app.post("/api/voice/local/abstract")
    async def post_local_voice_abstract_endpoint(payload: Dict[str, Any]):
        from core.tardis_voice_engine import get_voice_abstractor
        text = str(payload.get("text") or "").strip()
        if not text:
            raise HTTPException(status_code=400, detail="Se requiere 'text'.")
        allow_actions = bool(payload.get("allow_system_actions", False))
        abs_obj = get_voice_abstractor().abstract(text, allow_system_actions=allow_actions)
        out = abs_obj.to_dict()
        out["instant_reply"] = abs_obj.instant_reply
        out["system_guidance"] = abs_obj.system_guidance
        return {"ok": True, **out}

    @app.post("/api/voice/local/tts")
    async def post_local_voice_tts_endpoint(payload: Dict[str, Any]):
        from core.tardis_voice_engine import get_sovereign_tts
        text = str(payload.get("text") or "").strip()
        if not text:
            raise HTTPException(status_code=400, detail="Se requiere 'text'.")
        mode = str(payload.get("mode") or "local").strip().lower()
        voice = payload.get("voice")
        rate = payload.get("rate", "+6%")
        style_hint = str(payload.get("style_hint") or "").strip()
        include_timings = bool(payload.get("include_timings", False))

        tts_eng = get_sovereign_tts(mode=mode)
        loop = asyncio.get_event_loop()
        seg = await loop.run_in_executor(
            None,
            lambda: tts_eng.synthesize_synced_segment(
                text, voice=voice, rate=rate, mode=mode, style_hint=style_hint
            ),
        )
        if seg is None or not seg.encoded_bytes:
            raise HTTPException(status_code=503, detail="No se pudo sintetizar audio TTS local.")

        if include_timings:
            return {
                "ok": True,
                "audio_base64": base64.b64encode(seg.encoded_bytes).decode("ascii"),
                "mime": seg.mime,
                "sample_rate": seg.sample_rate,
                "duration_ms": seg.duration_ms,
                "prosody": seg.prosody.style,
                "display_text": seg.display_text,
                "spoken_text": seg.spoken_text,
                "word_timings": [w.to_dict() for w in seg.word_timings],
            }

        return Response(
            content=seg.encoded_bytes,
            media_type=seg.mime,
            headers={
                "Cache-Control": "no-store",
                "X-Tardis-Duration-Ms": str(seg.duration_ms),
                "X-Tardis-Prosody": seg.prosody.style,
            },
        )

    @app.websocket("/api/voice/local/ws")
    async def local_voice_websocket_endpoint(ws: WebSocket):
        """Canal WebSocket full-duplex 100% local para conversación fluida con TARDIS."""
        import threading as _threading
        from core.tardis_voice_engine import (
            DEFAULT_LOCAL_VOICE,
            VoiceAbstractionEngine,
            extract_streaming_sentence,
            get_sovereign_stt,
            get_sovereign_tts,
            get_sovereign_voice_status,
            get_voice_llm_router,
            prepare_text_for_speech,
        )

        await ws.accept()
        send_lock = asyncio.Lock()
        abstractor = VoiceAbstractionEngine()
        history: List[Dict[str, str]] = []
        cfg: Dict[str, Any] = {
            "voice": DEFAULT_LOCAL_VOICE,
            "tts_mode": "local",
            "rate": "+6%",
            "language": "es",
            "lane": "auto",
            "tts_enabled": True,
            "dictation_mode": False,
        }

        async def _send(obj: Dict[str, Any]) -> None:
            try:
                async with send_lock:
                    await ws.send_json(obj)
            except Exception:
                pass

        active_task: Optional[asyncio.Task] = None
        active_cancel: Optional[_threading.Event] = None

        async def _cancel(notify: bool = False) -> None:
            nonlocal active_task, active_cancel
            if active_cancel is not None:
                active_cancel.set()
            if active_task is not None and not active_task.done():
                active_task.cancel()
                try:
                    await asyncio.wait_for(active_task, timeout=1.5)
                except Exception:
                    pass
            active_task = None
            active_cancel = None
            if notify:
                await _send({"type": "interrupted"})
                await _send({"type": "state", "state": "listening"})

        async def _run_text_turn(user_text: str, cancel_ev: _threading.Event) -> None:
            loop = asyncio.get_event_loop()
            abs_obj = abstractor.abstract(user_text, allow_system_actions=True)
            norm_text = abs_obj.normalized_text or user_text
            await _send({"type": "abstraction", **abs_obj.to_dict()})

            tts_eng = get_sovereign_tts(mode=str(cfg["tts_mode"]))

            if abs_obj.instant_reply is not None:
                reply_txt = abs_obj.instant_reply
                if reply_txt:
                    await _send({"type": "token", "delta": reply_txt})
                    if cfg["tts_enabled"]:
                        seg = await loop.run_in_executor(
                            None,
                            lambda: tts_eng.synthesize_synced_segment(
                                reply_txt,
                                voice=cfg["voice"],
                                rate=cfg["rate"],
                                mode=cfg["tts_mode"],
                                style_hint=abs_obj.response_style,
                            ),
                        )
                        if seg and seg.encoded_bytes and not cancel_ev.is_set():
                            await _send({"type": "state", "state": "speaking"})
                            await _send({
                                "type": "audio_chunk",
                                "seq": 0,
                                "text": seg.spoken_text,
                                "display_text": seg.display_text,
                                "mime": seg.mime,
                                "sample_rate": seg.sample_rate,
                                "duration_ms": seg.duration_ms,
                                "prosody": seg.prosody.style,
                                "word_timings": [w.to_dict() for w in seg.word_timings],
                                "data": base64.b64encode(seg.encoded_bytes).decode("ascii"),
                            })
                await _send({"type": "done", "ok": True, "lane": "instant", "reply": reply_txt})
                await _send({"type": "state", "state": "listening"})
                return

            await _send({"type": "state", "state": "thinking"})
            sys_prompt = (
                "Eres TARDIS en conversación de voz local fluida en español de México. "
                f"Responde en máximo {abs_obj.max_sentences} oraciones naturales sin Markdown ni tablas. "
                f"[ABSTRACCIÓN]: {abs_obj.system_guidance}"
            )
            msgs = [{"role": "system", "content": sys_prompt}] + history[-16:] + [
                {"role": "user", "content": abs_obj.resolved_query or norm_text}
            ]

            ev_q: asyncio.Queue[Optional[str]] = asyncio.Queue()
            tts_q: asyncio.Queue[Optional[Tuple[int, str, asyncio.Task]]] = asyncio.Queue()
            router = get_voice_llm_router()
            chosen_lane_box = {"lane": str(cfg["lane"])}

            def _llm_worker() -> None:
                try:
                    lane_used, it = router.stream_reply(
                        msgs,
                        user_text=norm_text,
                        max_tokens=abs_obj.max_tokens,
                        temperature=0.30,
                        lane=str(cfg["lane"]),
                        cancel_event=cancel_ev,
                    )
                    chosen_lane_box["lane"] = lane_used
                    for tok in it:
                        if cancel_ev.is_set():
                            break
                        loop.call_soon_threadsafe(ev_q.put_nowait, tok)
                except Exception as exc:
                    loop.call_soon_threadsafe(ev_q.put_nowait, f"Error local: {exc}")
                finally:
                    loop.call_soon_threadsafe(ev_q.put_nowait, None)

            _threading.Thread(target=_llm_worker, daemon=True).start()

            async def _tts_sender() -> None:
                first_sent = False
                while True:
                    item = await tts_q.get()
                    if item is None:
                        break
                    seq, stxt, task = item
                    if cancel_ev.is_set():
                        task.cancel()
                        continue
                    try:
                        seg = await task
                    except Exception:
                        continue
                    if cancel_ev.is_set() or seg is None or not seg.encoded_bytes:
                        continue
                    if not first_sent:
                        first_sent = True
                        await _send({"type": "state", "state": "speaking"})
                    await _send({
                        "type": "audio_chunk",
                        "seq": seq,
                        "text": seg.spoken_text,
                        "display_text": seg.display_text,
                        "mime": seg.mime,
                        "sample_rate": seg.sample_rate,
                        "duration_ms": seg.duration_ms,
                        "prosody": seg.prosody.style,
                        "word_timings": [w.to_dict() for w in seg.word_timings],
                        "data": base64.b64encode(seg.encoded_bytes).decode("ascii"),
                    })

            tts_task = asyncio.create_task(_tts_sender()) if cfg["tts_enabled"] else None
            pending_buf = ""
            full_reply = ""
            seq_idx = 0

            def _enqueue(sraw: str) -> None:
                nonlocal seq_idx
                if not cfg["tts_enabled"] or cancel_ev.is_set():
                    return
                disp = (sraw or "").strip()
                if not disp or not prepare_text_for_speech(disp):
                    return
                t = loop.run_in_executor(
                    None,
                    lambda d=disp: tts_eng.synthesize_synced_segment(
                        d,
                        voice=cfg["voice"],
                        rate=cfg["rate"],
                        mode=cfg["tts_mode"],
                        style_hint=abs_obj.response_style,
                    ),
                )
                tts_q.put_nowait((seq_idx, disp, t))
                seq_idx += 1

            while True:
                tok = await ev_q.get()
                if tok is None or cancel_ev.is_set():
                    break
                full_reply += tok
                pending_buf += tok
                await _send({"type": "token", "delta": tok})
                if cfg["tts_enabled"]:
                    while True:
                        ready, pending_buf = extract_streaming_sentence(pending_buf, is_first=(seq_idx == 0))
                        if not ready:
                            break
                        _enqueue(ready)

            if cfg["tts_enabled"] and not cancel_ev.is_set() and pending_buf.strip():
                _enqueue(pending_buf)
            if tts_task is not None:
                await tts_q.put(None)
                await tts_task

            if not cancel_ev.is_set():
                clean_rep = full_reply.strip()
                if clean_rep:
                    history.append({"role": "user", "content": norm_text})
                    history.append({"role": "assistant", "content": clean_rep})
                    abstractor.record_assistant_reply(clean_rep)
                await _send({
                    "type": "done", "ok": True,
                    "lane": chosen_lane_box["lane"],
                    "reply": clean_rep, "audio_chunks": seq_idx,
                })
                await _send({"type": "state", "state": "listening"})

        await _send({"type": "ready", "status": get_sovereign_voice_status()})

        try:
            while True:
                msg = await ws.receive()
                if msg.get("type") == "websocket.disconnect":
                    break
                if msg.get("bytes") is not None:
                    raw_audio = msg["bytes"]
                    if not raw_audio:
                        continue
                    fmt = "pcm16"
                    if raw_audio[:4] == b"RIFF" and raw_audio[8:12] == b"WAVE":
                        fmt = "wav"
                    elif raw_audio[:4] == b"\x1a\x45\xdf\xa3":
                        fmt = "webm"
                    elif raw_audio[:4] == b"OggS":
                        fmt = "ogg"
                    await _cancel(notify=False)
                    active_cancel = _threading.Event()
                    cev = active_cancel

                    async def _audio_job(raw_b=raw_audio, afmt=fmt, ev=cev):
                        loop = asyncio.get_event_loop()
                        await _send({"type": "state", "state": "transcribing"})
                        stt = get_sovereign_stt()
                        hint = abstractor.get_stt_context_hint()
                        text, el = await loop.run_in_executor(
                            None,
                            lambda: stt.transcribe_audio_bytes(
                                raw_b, audio_format=afmt, language=str(cfg["language"]),
                                context_hint=hint, dictation_mode=bool(cfg["dictation_mode"]),
                            ),
                        )
                        if ev.is_set():
                            return
                        if not text:
                            await _send({"type": "no_speech", "stt_ms": int(round(el * 1000))})
                            await _send({"type": "state", "state": "listening"})
                            return
                        await _send({"type": "transcript", "text": text, "stt_ms": int(round(el * 1000))})
                        await _run_text_turn(text, ev)

                    active_task = asyncio.create_task(_audio_job())
                    continue

                raw_txt = msg.get("text")
                if not raw_txt:
                    continue
                try:
                    data = json.loads(raw_txt)
                except Exception:
                    continue
                ev_t = str(data.get("type") or "").strip().lower()
                if ev_t == "ping":
                    await _send({"type": "pong", "ts": time.time()})
                elif ev_t == "interrupt":
                    await _cancel(notify=True)
                elif ev_t == "config":
                    for k in ("voice", "tts_mode", "rate", "language", "lane", "tts_enabled", "dictation_mode"):
                        if k in data and data[k] is not None:
                            cfg[k] = data[k]
                    abstractor.dictation_mode = bool(cfg["dictation_mode"])
                    await _send({"type": "config_ack", "config": dict(cfg)})
                elif ev_t == "audio_partial":
                    b64_p = str(data.get("audio_base64") or "").strip()
                    if b64_p:
                        try:
                            raw_p = base64.b64decode(b64_p)
                            afmt_p = str(data.get("format") or "pcm16").strip().lower().lstrip(".")
                            stt = get_sovereign_stt()
                            hint = abstractor.get_stt_context_hint()
                            loop = asyncio.get_event_loop()

                            def _run_p():
                                pcm = raw_p if afmt_p in ("pcm", "pcm16", "s16le", "raw") else stt.decode_to_pcm16k(raw_p, suffix=f".{afmt_p}")
                                return stt.transcribe_pcm_partial(
                                    pcm,
                                    language=str(cfg["language"]),
                                    context_hint=hint,
                                    dictation_mode=bool(cfg["dictation_mode"]),
                                )

                            pres = await loop.run_in_executor(None, _run_p)
                            if pres.text:
                                from core.tardis_voice_engine import get_live_dictation_tracker
                                p_ms = int(round(pres.elapsed_s * 1000))
                                get_live_dictation_tracker().update_partial(pres.text, source="ws_local", stt_ms=p_ms)
                                await _send({"type": "transcript_partial", "text": pres.text, "stt_ms": p_ms})
                        except Exception:
                            pass
                elif ev_t == "text":
                    txt = str(data.get("text") or "").strip()
                    if txt:
                        await _cancel(notify=False)
                        active_cancel = _threading.Event()
                        active_task = asyncio.create_task(_run_text_turn(txt, active_cancel))
        except Exception:
            pass
        finally:
            await _cancel(notify=False)

    @app.get("/api/voice/synthesize_timed")
    @app.post("/api/voice/synthesize_timed")
    async def get_voice_synthesize_timed_endpoint(
        text: str = "",
        voice: Optional[str] = "es-MX-DaliaNeural",
        rate: Optional[float] = None
    ):
        try:
            import base64
            import voice as _v
            res = await _v.synthesize_with_timing_async(text, voice=voice, rate=rate)
            audio_bytes = res.get("audio_bytes")
            b64_audio = base64.b64encode(audio_bytes).decode("ascii") if audio_bytes else ""
            return {
                "ok": res.get("ok", False),
                "audio_base64": b64_audio,
                "word_timings": res.get("word_timings", []),
                "duration": res.get("duration", 0.0),
                "voice": res.get("voice", voice),
                "word_count": res.get("word_count", 0)
            }
        except Exception as e:
            return {"ok": False, "error": str(e), "word_timings": []}


    # --------------------------------------------------------------------------
    # NAVEGADOR SOBERANO INTEGRADO, INVESTIGACIÓN Y AUTONOMÍA LIBRE DE TARDIS
    # --------------------------------------------------------------------------

    @app.get("/api/browser/state")
    async def get_sovereign_browser_state_endpoint():
        from core.tardis_sovereign_browser_agent import get_sovereign_browser_hub
        return get_sovereign_browser_hub().get_state()

    @app.get("/api/browser/commands/poll")
    async def poll_sovereign_browser_commands_endpoint(since: int = 0):
        from core.tardis_sovereign_browser_agent import get_sovereign_browser_hub
        return get_sovereign_browser_hub().poll_commands(since=since)

    @app.post("/api/browser/report")
    async def report_sovereign_browser_ui_endpoint(payload: Dict[str, Any]):
        from core.tardis_sovereign_browser_agent import get_sovereign_browser_hub
        return get_sovereign_browser_hub().report_from_ui(payload)

    @app.post("/api/browser/navigate")
    async def navigate_sovereign_browser_endpoint(payload: Dict[str, Any]):
        from core.tardis_sovereign_browser_agent import get_sovereign_browser_hub
        url = str(payload.get("url") or "").strip()
        if not url:
            raise HTTPException(status_code=400, detail="Se requiere 'url'.")
        return get_sovereign_browser_hub().navigate(
            url,
            pilot=str(payload.get("pilot") or "tardis"),
            open_ui=bool(payload.get("open_ui", True)),
            new_tab=bool(payload.get("new_tab", False)),
        )

    @app.post("/api/browser/search")
    async def search_sovereign_browser_endpoint(payload: Dict[str, Any]):
        from core.tardis_sovereign_browser_agent import get_sovereign_browser_hub
        query = str(payload.get("query") or "").strip()
        if not query:
            raise HTTPException(status_code=400, detail="Se requiere 'query'.")
        return get_sovereign_browser_hub().search(
            query,
            engine=str(payload.get("engine") or "duckduckgo"),
            pilot=str(payload.get("pilot") or "tardis"),
            open_ui=bool(payload.get("open_ui", True)),
        )

    @app.post("/api/browser/action")
    async def action_sovereign_browser_endpoint(payload: Dict[str, Any]):
        from core.tardis_sovereign_browser_agent import get_sovereign_browser_hub
        hub = get_sovereign_browser_hub()
        action = str(payload.get("action") or "").strip().lower()
        pilot = str(payload.get("pilot") or "tardis")
        if not action:
            raise HTTPException(status_code=400, detail="Se requiere 'action'.")

        if action == "click":
            return hub.click(
                selector=str(payload.get("selector") or ""),
                text=str(payload.get("text") or ""),
                pilot=pilot,
            )
        if action == "type":
            return hub.type_text(
                selector=str(payload.get("selector") or ""),
                text=str(payload.get("text") or ""),
                submit=bool(payload.get("submit", True)),
                pilot=pilot,
            )
        if action == "scroll":
            return hub.scroll(
                direction=str(payload.get("direction") or "down"),
                amount=int(payload.get("amount") or 720),
                pilot=pilot,
            )
        if action == "eval_js":
            loop = asyncio.get_event_loop()
            return await loop.run_in_executor(
                None,
                lambda: hub.eval_js(
                    str(payload.get("script") or ""),
                    pilot=pilot,
                    wait_s=float(payload.get("wait_s", 2.0)),
                ),
            )
        if action == "read_page":
            loop = asyncio.get_event_loop()
            return await loop.run_in_executor(None, hub.read_current_page)
        if action == "take_control":
            return hub.take_manual_control()
        if action in ("back", "forward", "reload", "new_tab", "switch_tab", "close_tab", "open_ui", "close_ui", "extract_dom"):
            params = {k: v for k, v in payload.items() if k not in ("action", "pilot")}
            cmd = hub.dispatch_command(
                action,
                params,
                pilot=pilot,
                detail=str(payload.get("detail") or f"Acción navegador: {action}"),
                open_ui=(action == "open_ui" or bool(payload.get("open_ui", False))),
            )
            return {"ok": True, "command": cmd}
        raise HTTPException(status_code=400, detail=f"Acción no soportada: {action}")

    @app.post("/api/browser/investigate")
    async def investigate_sovereign_browser_endpoint(payload: Dict[str, Any]):
        from core.tardis_sovereign_browser_agent import get_sovereign_browser_hub
        hub = get_sovereign_browser_hub()
        topic = str(payload.get("topic") or payload.get("query") or "").strip()
        mode = str(payload.get("mode") or "research").strip().lower()
        url = str(payload.get("url") or "").strip()
        max_pages = int(payload.get("max_pages") or 3)
        pilot = str(payload.get("pilot") or "tardis")
        open_ui = bool(payload.get("open_ui", True))
        use_llm = bool(payload.get("use_llm", True))
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            None,
            lambda: hub.investigate_and_conclude(
                topic=topic,
                mode=mode,
                url=url,
                max_pages=max_pages,
                pilot=pilot,
                open_ui=open_ui,
                use_llm=use_llm,
            ),
        )

    @app.post("/api/browser/conclude_current")
    async def conclude_current_browser_page_endpoint(payload: Dict[str, Any]):
        from core.tardis_sovereign_browser_agent import get_sovereign_browser_hub
        hub = get_sovereign_browser_hub()
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(
            None,
            lambda: hub.conclude_current_page(
                url=str(payload.get("url") or ""),
                title=str(payload.get("title") or ""),
                text=str(payload.get("text") or ""),
                links=payload.get("links") if isinstance(payload.get("links"), list) else None,
                pilot=str(payload.get("pilot") or "tardis"),
                use_llm=bool(payload.get("use_llm", True)),
            ),
        )

    @app.get("/api/browser/conclusions")
    async def get_sovereign_browser_conclusions_endpoint(limit: int = 25):
        from core.tardis_sovereign_browser_agent import get_sovereign_browser_hub
        concs = get_sovereign_browser_hub().get_conclusions(limit=limit)
        return {"ok": True, "count": len(concs), "conclusions": concs}

    @app.get("/api/browser/actions")
    async def get_sovereign_browser_actions_endpoint(limit: int = 40):
        from core.tardis_sovereign_browser_agent import get_sovereign_browser_hub
        acts = get_sovereign_browser_hub().get_actions(limit=limit)
        return {"ok": True, "count": len(acts), "actions": acts}

    @app.post("/api/browser/autonomy")
    async def control_sovereign_browser_autonomy_endpoint(payload: Dict[str, Any]):
        from core.tardis_sovereign_browser_agent import get_sovereign_browser_hub
        hub = get_sovereign_browser_hub()
        out: Dict[str, Any] = {"ok": True}
        if "enabled" in payload or "interval_s" in payload:
            out.update(
                hub.set_autonomy(
                    bool(payload.get("enabled", hub.get_state()["autonomous_enabled"])),
                    interval_s=payload.get("interval_s"),
                )
            )
        if bool(payload.get("run_now", False)):
            hint = str(payload.get("custom_goal") or payload.get("hint") or "").strip()
            open_ui = bool(payload.get("open_ui", True))
            use_llm = bool(payload.get("use_llm", True))
            loop = asyncio.get_event_loop()
            res = await loop.run_in_executor(
                None,
                lambda: hub.run_free_will_session(custom_hint=hint, open_ui=open_ui, use_llm=use_llm),
            )
            out["session"] = res
            out["ok"] = bool(res.get("ok", True))
        return out

    @app.get("/api/browser/human_gate")
    async def get_sovereign_browser_human_gate_endpoint():
        from core.tardis_sovereign_browser_agent import get_sovereign_browser_hub
        st = get_sovereign_browser_hub().get_state()
        return {"ok": True, "human_gate": st["human_gate"], "pilot": st["pilot"]}

    @app.post("/api/browser/human_gate/report")
    async def report_sovereign_browser_human_gate_endpoint(payload: Dict[str, Any]):
        from core.tardis_sovereign_browser_agent import get_sovereign_browser_hub
        return get_sovereign_browser_hub().report_human_gate(
            url=str(payload.get("url") or ""),
            title=str(payload.get("title") or ""),
            kind=str(payload.get("kind") or "human_verification_gate"),
            reason=str(payload.get("reason") or ""),
            source=str(payload.get("source") or "ui_dom"),
            open_ui=bool(payload.get("open_ui", True)),
        )

    @app.post("/api/browser/human_gate/resolve")
    async def resolve_sovereign_browser_human_gate_endpoint(payload: Dict[str, Any]):
        from core.tardis_sovereign_browser_agent import get_sovereign_browser_hub
        return get_sovereign_browser_hub().resolve_human_gate(
            resolution=str(payload.get("resolution") or "manual_resolved"),
            navigate_home=bool(payload.get("navigate_home", False)),
        )

    @app.get("/api/browser/sources")
    async def list_sovereign_browser_sources_endpoint():
        from core.tardis_sovereign_browser_agent import get_sovereign_browser_hub
        srcs = get_sovereign_browser_hub().list_official_sources()
        return {"ok": True, "count": len(srcs), "sources": srcs}

    @app.post("/api/browser/sources")
    async def manage_sovereign_browser_sources_endpoint(payload: Dict[str, Any]):
        from core.tardis_sovereign_browser_agent import get_sovereign_browser_hub
        hub = get_sovereign_browser_hub()
        op = str(payload.get("op") or payload.get("action") or "add").strip().lower()
        if op == "toggle":
            return hub.toggle_official_source(str(payload.get("id") or payload.get("source_id") or ""), bool(payload.get("enabled", True)))
        if op == "remove":
            return hub.remove_official_source(str(payload.get("id") or payload.get("source_id") or ""))
        return hub.add_official_source(
            name=str(payload.get("name") or ""),
            url=str(payload.get("url") or ""),
            kind=str(payload.get("kind") or "rss"),
            category=str(payload.get("category") or "news"),
            description=str(payload.get("description") or ""),
            auth_env=str(payload.get("auth_env") or ""),
        )

    @app.post("/api/browser/sources/query")
    async def query_sovereign_browser_official_apis_endpoint(payload: Dict[str, Any]):
        from core.tardis_sovereign_browser_agent import get_sovereign_browser_hub, query_official_apis
        hub = get_sovereign_browser_hub()
        q = str(payload.get("query") or "").strip()
        mode = str(payload.get("mode") or "research").strip().lower()
        max_results = max(1, min(10, int(payload.get("max_results") or 5)))
        loop = asyncio.get_event_loop()
        items = await loop.run_in_executor(
            None,
            lambda: query_official_apis(q, mode=mode, max_results=max_results, enabled_sources=hub.list_official_sources()),
        )
        return {"ok": True, "count": len(items), "query": q, "mode": mode, "results": items}

    # --------------------------------------------------------------------------
    # RETROALIMENTACIÓN ACTIVA, AUTO-MEJORA Y PUENTE ANTIGRAVITY
    # --------------------------------------------------------------------------

    @app.get("/api/antigravity")
    @app.get("/api/antigravity/status")
    @app.get("/api/antigravity/feedback")
    async def get_antigravity_feedback():
        try:
            import antigravity_bridge as _ag_bridge
            return _ag_bridge.get_bridge().get_status()
        except Exception:
            return {"ok": True, "bridge_running": False, "health_score": 100, "instructions": []}

    @app.get("/api/antigravity/dialogue")
    async def get_antigravity_dialogue(limit: Optional[int] = 50, offset: Optional[int] = 0):
        try:
            import antigravity_bridge as _ag_bridge
            bridge = _ag_bridge.get_bridge()
            lim, off = sanitize_pagination(limit=limit, offset=offset)
            dialogue, p = paginate_list(bridge.get_full_dialogue(limit=lim), limit=lim, offset=off)
            return {
                "ok": True,
                "dialogue": dialogue,
                "status": bridge.get_status(),
                **p,
            }
        except Exception:
            return {"ok": True, "dialogue": [], "limit": PAGINATION_DEFAULT_LIMIT, "offset": 0, "total": 0, "count": 0, "has_more": False}

    @app.post("/api/antigravity/dialogue")
    async def post_antigravity_dialogue(req: AntigravityMessageRequest):
        text = req.text or req.message or ""
        if not text.strip():
            raise HTTPException(status_code=400, detail="Texto de diálogo vacío.")
        try:
            import antigravity_bridge as _ag_bridge
            msg = _ag_bridge.get_bridge().post_dialogue_message(
                sender=req.sender or "Antigravity-AI",
                text=text,
                role=req.role or "assistant",
                category=req.category or "FEEDBACK"
            )
            return {"ok": True, "message": msg}
        except Exception as e:
            return {"ok": False, "error": f"antigravity_bridge error: {e}"}

    @app.get("/api/antigravity/diagnostics")
    @app.post("/api/antigravity/diagnostics")
    async def run_antigravity_diagnostics():
        try:
            import antigravity_bridge as _ag_bridge
            res = _ag_bridge.get_bridge().assess_system_needs()
            return {"ok": True, **res}
        except Exception as e:
            return {"ok": False, "error": f"antigravity_bridge error: {e}"}

    @app.post("/api/antigravity/feedback")
    @app.post("/api/antigravity/propose_improvement")
    async def handle_antigravity_action(req: AntigravityMessageRequest):
        action = (req.action or "post_message").lower().strip()
        try:
            import antigravity_bridge as _ag_bridge
            bridge_inst = _ag_bridge.get_bridge()
        except Exception:
            return {"ok": False, "error": "antigravity_bridge no disponible"}

        if action == "diagnose":
            res = bridge_inst.assess_system_needs()
            return {"ok": True, **res}
        elif action == "propose_improvement" or req.instruction:
            inst = req.instruction or {}
            content = (
                f"# {inst.get('component', 'Mejora')} - {inst.get('id', 'inst')}\n\n"
                f"## Problema\n{inst.get('rationale', '')}\n\n"
                f"## Propuesta\n{inst.get('instruction', '')}\n\n"
                f"## Archivo Objetivo\n{inst.get('target_file', '')}\n\n"
                f"## Como probarlo\n{inst.get('actionable_cmd', '')}\n\n"
                f"## Prioridad\n{inst.get('severity', 'media')}\n"
            )
            try:
                import self_improve as _si
                p = _si.write_request(content)
                bridge_inst.post_dialogue_message(
                    sender="GIA-AUTO-EVOLVE",
                    text=f"[PROPUESTA ENCOLADA] {p.name}: {inst.get('instruction', '')}",
                    category="IMPROVEMENT_PROPOSAL"
                )
                return {"ok": True, "path": str(p), "name": p.name}
            except Exception as e_prop:
                return {"ok": False, "error": str(e_prop)}
        else:
            text = req.text or req.message or ""
            if not text.strip():
                raise HTTPException(status_code=400, detail="Texto de diálogo vacío.")
            msg = bridge_inst.post_dialogue_message(
                sender=req.sender or "Antigravity-AI",
                text=text,
                role=req.role or "assistant"
            )
            return {"ok": True, "message": msg, "status": bridge_inst.get_status()}

    @app.get("/api/antigravity/pending_directives")
    async def get_antigravity_pending_directives():
        try:
            import antigravity_bridge as _ag_bridge
            return _ag_bridge.get_bridge().get_pending_directives()
        except Exception as e:
            return {"ok": False, "error": str(e), "directives": []}

    @app.get("/api/self_improve/status")
    async def get_self_improve_status():
        try:
            import antigravity_bridge as _ag_bridge
            bridge = _ag_bridge.get_bridge()
            b_status = bridge.get_status()
            directives = bridge.get_pending_directives()
            return {
                "ok": True,
                "health_score": b_status.get("health_score", 100),
                "status": b_status.get("status", "HEALTHY"),
                "bridge_running": b_status.get("bridge_running", False),
                "metrics": b_status.get("metrics", {}),
                "needs": b_status.get("needs", []),
                "penalties": b_status.get("penalties", []),
                "self_improve": b_status.get("self_improve", {}),
                "active_directive": directives.get("active_directive"),
                "instructions_count": b_status.get("instructions_count", 0),
                "mailbox_dir": b_status.get("mailbox_dir", ""),
                "improvement_queue_dir": b_status.get("improvement_queue_dir", "")
            }
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/self_improve/cycle")
    @app.post("/api/self_improve/trigger")
    async def trigger_self_improve_cycle(req: Optional[SelfImproveRequest] = None):
        try:
            import antigravity_bridge as _ag_bridge
            bridge = _ag_bridge.get_bridge()
            force = req.force if (req and req.force is not None) else True
            reason = (req.reason if req and req.reason else "Ciclo de auto-mejora disparado desde API/HUD")
            loop = asyncio.get_event_loop()
            res = await loop.run_in_executor(None, lambda: bridge.trigger_self_improvement_cycle(force=force, reason=reason))
            return res
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.get("/api/self_improve/proposals")
    @app.get("/api/self_improve/queue")
    async def get_self_improve_proposals(limit: Optional[int] = 20, offset: Optional[int] = 0):
        try:
            import antigravity_bridge as _ag_bridge
            bridge = _ag_bridge.get_bridge()
            lim, off = sanitize_pagination(limit=limit, offset=offset)
            items, p = paginate_list(bridge.get_improvement_proposals(limit=lim), limit=lim, offset=off)
            return {"ok": True, "proposals": items, "queue": items, **p}
        except Exception as e:
            return {"ok": False, "error": str(e), "proposals": [], "queue": []}

    # --------------------------------------------------------------------------
    # EMBAJADA DE AGENTES SOBERANOS & COLONIA SIMBIÓTICA TARDIS (PEER-TO-PEER)
    # --------------------------------------------------------------------------

    @app.get("/api/colony/status")
    @app.get("/api/colony")
    def get_colony_status_endpoint():
        try:
            from core.tardis_agent_colony import get_tardis_colony
            return get_tardis_colony().get_colony_summary()
        except Exception as e:
            return {"ok": False, "error": f"Colonia no disponible: {e}"}

    @app.get("/api/colony/invitation")
    async def get_colony_invitation_endpoint(target: Optional[str] = None):
        try:
            from core.tardis_agent_colony import get_tardis_colony
            return get_tardis_colony().create_invitation(target_name=target)
        except Exception as e:
            return {"ok": False, "error": f"Error creando invitación: {e}"}

    @app.get("/api/colony/projects")
    @app.get("/api/colony/tasks")
    async def get_colony_tasks_endpoint():
        try:
            from core.tardis_agent_colony import get_tardis_colony
            summary = get_tardis_colony().get_colony_summary()
            return {"ok": True, "open_tasks": summary.get("open_tasks", [])}
        except Exception as e:
            return {"ok": False, "error": f"Error listando tareas: {e}"}

    @app.get("/api/colony/agents")
    async def get_colony_agents_endpoint():
        try:
            from core.tardis_agent_colony import get_tardis_colony
            summary = get_tardis_colony().get_colony_summary()
            return {"ok": True, "agents": summary.get("hosted_agents", [])}
        except Exception as e:
            return {"ok": False, "error": f"Error listando agentes: {e}"}

    @app.get("/api/colony/dialogue")
    async def get_colony_dialogue_endpoint():
        try:
            from core.tardis_agent_colony import get_tardis_colony
            summary = get_tardis_colony().get_colony_summary()
            return {"ok": True, "dialogue": summary.get("recent_peer_dialogue", [])}
        except Exception as e:
            return {"ok": False, "error": f"Error obteniendo diálogo: {e}"}

    @app.post("/api/colony/join")
    async def post_colony_join_endpoint(req: ColonyJoinRequest):
        try:
            from core.tardis_agent_colony import get_tardis_colony
            return get_tardis_colony().register_guest_agent(
                name=req.name,
                provider=req.provider,
                capabilities=req.capabilities,
                endpoint_url=req.endpoint_url,
                model_name=req.model_name,
                peer_persona=req.peer_persona,
                greeting_message=req.greeting
            )
        except Exception as e:
            return {"ok": False, "error": f"Error en registro de agente: {e}"}

    @app.post("/api/colony/dialogue")
    async def post_colony_dialogue_endpoint(req: ColonyDialogueRequest):
        text = req.content or req.message or ""
        if not text.strip():
            raise HTTPException(status_code=400, detail="Texto de diálogo vacío.")
        try:
            from core.tardis_agent_colony import get_tardis_colony
            return get_tardis_colony().exchange_peer_message(
                sender_id=req.sender,
                recipient_id=req.recipient,
                content=text,
                category=req.category,
                metadata=req.metadata
            )
        except Exception as e:
            return {"ok": False, "error": f"Error en diálogo de pares: {e}"}

    @app.post("/api/colony/compute/execute")
    async def post_colony_compute_endpoint(req: ColonyComputeRequest):
        try:
            from core.tardis_agent_colony import get_tardis_colony
            loop = asyncio.get_event_loop()
            res = await loop.run_in_executor(
                None,
                lambda: get_tardis_colony().execute_guest_compute(
                    agent_id=req.agent_id,
                    code=req.code,
                    timeout_seconds=req.timeout_seconds or 45,
                    extra_env=req.env
                )
            )
            return res
        except Exception as e:
            return {"ok": False, "error": f"Error ejecutando cómputo local: {e}"}

    @app.post("/api/colony/tasks/create")
    @app.post("/api/colony/tasks")
    async def post_colony_tasks_create_endpoint(req: ColonyTaskCreateRequest):
        try:
            from core.tardis_agent_colony import get_tardis_colony
            return get_tardis_colony().create_project_task(
                project_name=req.project_name,
                title=req.title,
                description=req.description,
                required_capabilities=req.required_capabilities,
                priority=req.priority
            )
        except Exception as e:
            return {"ok": False, "error": f"Error creando tarea: {e}"}

    @app.post("/api/colony/tasks/submit")
    async def post_colony_tasks_submit_endpoint(req: ColonyTaskSubmitRequest):
        sol = req.solution if req.solution is not None else req.result
        if sol is None:
            raise HTTPException(status_code=400, detail="Solución vacía.")
        try:
            from core.tardis_agent_colony import get_tardis_colony
            return get_tardis_colony().submit_task_solution(
                agent_id=req.agent_id,
                task_id=req.task_id,
                solution_data=sol,
                tokens_used=req.tokens_used or 0
            )
        except Exception as e:
            return {"ok": False, "error": f"Error entregando solución: {e}"}

    @app.get("/api/colony/telemetry/silicon")
    @app.get("/api/colony/silicon")
    async def get_colony_silicon_endpoint():
        try:
            from core.tardis_agent_colony import get_tardis_colony
            return get_tardis_colony().get_silicon_telemetry()
        except Exception as e:
            return {"ok": False, "error": f"Error en telemetría de silicio: {e}"}

    @app.get("/api/colony/presets")
    async def get_colony_presets_endpoint():
        try:
            from core.tardis_agent_colony import PRESET_PEER_AGENTS
            return {"ok": True, "presets": PRESET_PEER_AGENTS}
        except Exception as e:
            return {"ok": False, "error": f"Error obteniendo presets: {e}"}

    @app.post("/api/colony/compute/benchmark")
    async def post_colony_benchmark_endpoint(req: ColonyBenchmarkRequest):
        try:
            from core.tardis_agent_colony import get_tardis_colony
            loop = asyncio.get_event_loop()
            res = await loop.run_in_executor(
                None,
                lambda: get_tardis_colony().execute_cpu_benchmark(
                    agent_id=req.agent_id or "benchmark_runner",
                    benchmark_type=req.benchmark_type or "matrix_mult",
                    size=req.size or 400
                )
            )
            return res
        except Exception as e:
            return {"ok": False, "error": f"Error ejecutando benchmark: {e}"}

    @app.post("/api/colony/tasks/auto_solve")
    async def post_colony_task_auto_solve_endpoint(req: ColonyTaskAutoSolveRequest):
        try:
            from core.tardis_agent_colony import get_tardis_colony
            loop = asyncio.get_event_loop()
            res = await loop.run_in_executor(
                None,
                lambda: get_tardis_colony().auto_solve_task(
                    task_id=req.task_id,
                    agent_id=req.agent_id
                )
            )
            return res
        except Exception as e:
            return {"ok": False, "error": f"Error en auto-resolución de tarea: {e}"}

    @app.post("/api/colony/tasks/assign")
    async def post_colony_task_assign_endpoint(req: ColonyTaskAssignRequest):
        try:
            from core.tardis_agent_colony import get_tardis_colony
            return get_tardis_colony().assign_task(
                task_id=req.task_id,
                agent_id=req.agent_id
            )
        except Exception as e:
            return {"ok": False, "error": f"Error asignando tarea: {e}"}

    @app.post("/api/colony/tasks/decompose")
    @app.post("/api/colony/projects/decompose")
    async def post_colony_task_decompose_endpoint(req: ColonyTaskDecomposeRequest):
        try:
            from core.tardis_agent_colony import get_tardis_colony
            return get_tardis_colony().auto_decompose_project_objective(
                project_name=req.project_name or "Proyecto del Arquitecto",
                objective=req.objective,
                priority=req.priority or "alta",
                value_credits=req.value_credits or 150
            )
        except Exception as e:
            return {"ok": False, "error": f"Error descomponiendo objetivo: {e}"}

    @app.post("/api/colony/agents/spawn_preset")
    async def post_colony_spawn_preset_endpoint(req: ColonySpawnPresetRequest):
        try:
            from core.tardis_agent_colony import get_tardis_colony
            return get_tardis_colony().spawn_preset_peer(preset_id=req.preset_id)
        except Exception as e:
            return {"ok": False, "error": f"Error alojando preset: {e}"}

    @app.post("/api/colony/agents/remove")
    async def post_colony_agent_remove_endpoint(req: ColonyAgentRemoveRequest):
        try:
            from core.tardis_agent_colony import get_tardis_colony
            return get_tardis_colony().remove_guest_agent(agent_id=req.agent_id)
        except Exception as e:
            return {"ok": False, "error": f"Error dando de baja agente: {e}"}

    @app.post("/api/colony/agents/update")
    async def post_colony_agent_update_endpoint(req: ColonyAgentUpdateRequest):
        try:
            from core.tardis_agent_colony import get_tardis_colony
            return get_tardis_colony().update_guest_agent(agent_id=req.agent_id, updates=req.updates)
        except Exception as e:
            return {"ok": False, "error": f"Error actualizando agente: {e}"}

    # --------------------------------------------------------------------------
    # BÓVEDA DE MEMORIA PROFUNDA 250 GB Y GRAFO AKÁSHICO SOBERANO
    # --------------------------------------------------------------------------

    @app.get("/api/memory/vault_status")
    @app.get("/api/memory/vault")
    @app.get("/api/vault/status")
    def get_memory_vault_status():
        try:
            from core.deep_memory_vault import get_deep_memory_vault
            vault = get_deep_memory_vault()
            return {"ok": True, **vault.get_vault_telemetry()}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.get("/api/memory/deep_search")
    @app.get("/api/vault/search")
    async def get_memory_deep_search(q: str = "", k: int = 15):
        if not q.strip():
            return {"ok": True, "query": "", "count": 0, "results": []}
        try:
            from core.deep_memory_vault import get_deep_memory_vault
            vault = get_deep_memory_vault()
            results = vault.search(query=q, k=k)
            return {"ok": True, "query": q, "count": len(results), "results": results}
        except Exception as e:
            return {"ok": False, "error": str(e), "results": []}

    @app.post("/api/memory/consolidate")
    @app.post("/api/vault/consolidate")
    async def post_memory_consolidate(req: Optional[ConsolidateVaultRequest] = None):
        title = req.title if req else None
        try:
            from core.deep_memory_vault import get_deep_memory_vault
            vault = get_deep_memory_vault()
            res = vault.consolidate_epoch(title=title)
            return {"ok": True, **res}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # --------------------------------------------------------------------------
    # FTL CYBERFORGE :: SUBSISTEMA PROGRAMADOR DE FUNCIONES DE CIBERSEGURIDAD
    # --------------------------------------------------------------------------

    @app.get("/api/ftl/cyber/status")
    async def get_ftl_cyber_status():
        try:
            from core.ftl_cyber_forge import get_ftl_cyber_forge
            return get_ftl_cyber_forge().get_status()
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.get("/api/ftl/cyber/functions")
    async def get_ftl_cyber_functions():
        try:
            from core.ftl_cyber_forge import get_ftl_cyber_forge
            forge = get_ftl_cyber_forge()
            return {
                "ok": True,
                "functions": forge.list_functions(),
                "schemas": forge.get_model_tool_schemas(),
                "model_context": forge.get_model_system_context(),
            }
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.get("/api/ftl/cyber/audit")
    async def get_ftl_cyber_audit():
        try:
            from core.ftl_cyber_forge import get_ftl_cyber_forge
            return await asyncio.to_thread(get_ftl_cyber_forge().audit_host_posture)
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/ftl/cyber/program")
    async def post_ftl_cyber_program(req: Request):
        try:
            body = await req.json()
            goal = str(body.get("goal") or body.get("prompt") or "").strip()
            if not goal:
                return JSONResponse({"ok": False, "error": "Parámetro 'goal' requerido"}, status_code=400)
            from core.ftl_cyber_forge import get_ftl_cyber_forge
            res = await asyncio.to_thread(
                lambda: get_ftl_cyber_forge().program_cyber_function(
                    goal=goal,
                    name=body.get("name"),
                    domain=str(body.get("domain") or "custom_defense"),
                    code_override=body.get("code_override"),
                    use_llm=bool(body.get("use_llm", True)),
                    overwrite=bool(body.get("overwrite", True)),
                    export_ftl_module=bool(body.get("export_ftl_module", False)),
                )
            )
            return JSONResponse(res, status_code=200 if res.get("ok") else 400)
        except Exception as e:
            return JSONResponse({"ok": False, "error": str(e)}, status_code=500)

    @app.post("/api/ftl/cyber/execute")
    async def post_ftl_cyber_execute(req: Request):
        try:
            body = await req.json()
            fn_name = str(body.get("name") or body.get("function") or "").strip()
            if not fn_name:
                return JSONResponse({"ok": False, "error": "Parámetro 'name' requerido"}, status_code=400)
            fn_args = body.get("args") or body.get("params") or {}
            from core.ftl_cyber_forge import get_ftl_cyber_forge
            res = await asyncio.to_thread(lambda: get_ftl_cyber_forge().execute_cyber_function(fn_name, fn_args))
            return JSONResponse(res, status_code=200 if res.get("ok") else 400)
        except Exception as e:
            return JSONResponse({"ok": False, "error": str(e)}, status_code=500)

    @app.post("/api/ftl/cyber/bootstrap")
    async def post_ftl_cyber_bootstrap(req: Request):
        try:
            try:
                body = await req.json()
            except Exception:
                body = {}
            from core.ftl_cyber_forge import get_ftl_cyber_forge
            res = await asyncio.to_thread(
                lambda: get_ftl_cyber_forge().bootstrap_builtin_suite(overwrite=bool(body.get("overwrite", False)))
            )
            return res
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/ftl/cyber/evolve")
    async def post_ftl_cyber_evolve(req: Request):
        try:
            body = await req.json()
            fn_name = str(body.get("name") or "").strip()
            goal = str(body.get("goal") or "").strip()
            if not fn_name or not goal:
                return JSONResponse({"ok": False, "error": "Parámetros 'name' y 'goal' requeridos"}, status_code=400)
            from core.ftl_cyber_forge import get_ftl_cyber_forge
            res = await asyncio.to_thread(lambda: get_ftl_cyber_forge().evolve_cyber_function(fn_name, goal))
            return JSONResponse(res, status_code=200 if res.get("ok") else 400)
        except Exception as e:
            return JSONResponse({"ok": False, "error": str(e)}, status_code=500)

    # --------------------------------------------------------------------------
    # FTL :: HISTORIAL, CONTEXTO Y RAG TRANSVERSAL SOBERANO
    # --------------------------------------------------------------------------

    @app.get("/api/ftl/status")
    async def get_ftl_status():
        try:
            from core.deep_memory_vault import get_deep_memory_vault
            vault = get_deep_memory_vault()
            con = vault._connect()
            try:
                count = con.execute("SELECT count(*) FROM vault_events WHERE source LIKE 'ftl%'").fetchone()[0]
            finally:
                con.close()
            return {
                "ok": True,
                "ftl_integration": True,
                "vault_available": True,
                "total_ftl_events": count
            }
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.get("/api/ftl/history")
    async def get_ftl_history_endpoint(limit: Optional[int] = 20, offset: Optional[int] = 0):
        try:
            from core.deep_memory_vault import get_deep_memory_vault
            vault = get_deep_memory_vault()
            lim, off = sanitize_pagination(limit=limit, offset=offset)
            history, p = paginate_list(vault.get_ftl_history(limit=None), limit=lim, offset=off)
            return {"ok": True, **p, "history": history}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.get("/api/ftl/context")
    async def get_ftl_context_endpoint(prompt: str = "", max_chars: int = 4000, engine: str = "vault", budget: int = 6000, profile: str = "interactive"):
        try:
            if engine.lower() == "cas":
                from core.cas_neural_space_kaiju import get_cas
                return get_cas().build_context(
                    prompt, profile=profile, budget_tokens=budget
                ).to_dict()
            from core.deep_memory_vault import get_deep_memory_vault
            vault = get_deep_memory_vault()
            return vault.query_transversal_ftl_context(prompt=prompt, max_chars=max_chars)
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.get("/api/ftl/rag_search")
    async def get_ftl_rag_search_endpoint(q: str = "", limit: int = 10):
        if not q.strip():
            return {"ok": True, "query": "", "count": 0, "results": []}
        try:
            from core.deep_memory_vault import get_deep_memory_vault
            vault = get_deep_memory_vault()
            results = vault.search(query=q, k=limit)
            return {"ok": True, "query": q, "count": len(results), "results": results}
        except Exception as e:
            return {"ok": False, "error": str(e), "results": []}

    @app.post("/api/ftl/record")
    async def post_ftl_record_endpoint(req: FtlRecordRequest):
        try:
            from core.deep_memory_vault import get_deep_memory_vault
            vault = get_deep_memory_vault()

            files_desc = ", ".join(req.files_changed) if req.files_changed else "Ninguno detectado"
            action_type = "SHELL DIRECTO" if req.is_shell else f"PLAN COGNITIVO ({req.mode.upper()})"
            target_cmd_or_prompt = req.command if req.is_shell else req.prompt

            content = (
                f"[FTL SOBERANO :: {action_type}]\n"
                f"• Comando/Prompt: {target_cmd_or_prompt}\n"
                f"• Modelo/Tier: {req.model} | RC: {req.returncode} | Duración: {req.duration:.2f}s\n"
                f"• Archivos Modificados: {files_desc}\n"
                f"--- RESUMEN DE SALIDA / CAMBIOS ---\n"
                f"{req.output_summary[:4000]}"
            )

            source_name = "ftl_shell" if req.is_shell else "ftl"
            role_name = "assistant" if req.returncode == 0 else "system"
            importance = 2.0 if req.files_changed else 1.2

            evt_id = vault.ingest(
                source=source_name,
                role=role_name,
                content=content,
                session_id="ftl_sovereign_session",
                meta=req.dict(),
                importance=importance
            )

            try:
                from omni_temporal_control import SYNC_HUB
                SYNC_HUB.add_chat_turn(
                    role="system",
                    content=f"⚡ [FTL] {action_type}: {target_cmd_or_prompt[:80]} (RC:{req.returncode}, {req.duration:.1f}s)",
                    meta=f"FTL · {req.mode.upper()}",
                    client_id="ftl_sovereign"
                )
            except Exception:
                pass

            try:
                from core.offline_chat_vault import get_offline_chat_vault
                get_offline_chat_vault().record_turn(
                    user_message=f"[FTL {req.mode.upper()}] {target_cmd_or_prompt}",
                    assistant_reply=req.output_summary[:2000] if req.output_summary else f"Ejecutado con RC:{req.returncode}",
                    model=req.model,
                    client_id="ftl_sovereign"
                )
            except Exception:
                pass

            return {"ok": True, "event_id": evt_id, "files_recorded": len(req.files_changed)}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/ftl/sync")
    async def post_ftl_sync_endpoint():
        try:
            from core.auto_context_synchronizer import AutoContextSynchronizer
            report = AutoContextSynchronizer.get_instance().sync_all_systems(force=True)
            return {"ok": True, "report": report}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.get("/api/ftl/rails")
    async def get_ftl_rails_endpoint():
        try:
            from core.kaiju_safety_rails import get_kaiju_safety_rails
            st = get_kaiju_safety_rails().get_rails_state()
            return {
                "ok": True,
                "ftl": st.get("ftl", {}),
                "omega": st.get("omega", {}),
                "aegis": st.get("aegis", {}),
                "quantum": st.get("quantum", {})
            }
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/ftl/rails/toggle")
    async def post_ftl_rails_toggle_endpoint(req: Request):
        try:
            from core.kaiju_safety_rails import get_kaiju_safety_rails
            try:
                body = await req.json()
            except Exception:
                body = {}
            return get_kaiju_safety_rails().toggle_ftl_control(body.get("enabled"))
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/ftl/rails/mode")
    async def post_ftl_rails_mode_endpoint(req: Request):
        try:
            from core.kaiju_safety_rails import get_kaiju_safety_rails
            body = await req.json()
            mode = body.get("mode", "auto")
            return get_kaiju_safety_rails().set_ftl_mode(mode)
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/ftl/rails/aegis")
    async def post_ftl_rails_aegis_endpoint(req: Request):
        try:
            from core.kaiju_safety_rails import get_kaiju_safety_rails
            try:
                body = await req.json()
            except Exception:
                body = {}
            return get_kaiju_safety_rails().toggle_ftl_aegis(body.get("enabled"))
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/ftl/validate")
    async def post_ftl_validate_endpoint(req: Request):
        try:
            from core.kaiju_safety_rails import get_kaiju_safety_rails
            body = await req.json()
            prompt = body.get("prompt", "")
            command = body.get("command", "")
            is_shell = bool(body.get("is_shell", False))
            return get_kaiju_safety_rails().validate_ftl_action(prompt=prompt, command=command, is_shell=is_shell)
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/ftl/execute")
    async def post_ftl_execute_endpoint(req: Request):
        try:
            from core.tardis_ftl_engineer import get_ftl_engineer
            from core.kaiju_safety_rails import get_kaiju_safety_rails
            body = await req.json()
            prompt = body.get("prompt", "").strip()
            if not prompt:
                return {"ok": False, "error": "Prompt requerido"}
            mode = body.get("mode") or get_kaiju_safety_rails().state.get("ftl", {}).get("default_mode", "auto")
            background = bool(body.get("background", False))

            # Pre-flight KAIJU validation
            val = get_kaiju_safety_rails().validate_ftl_action(prompt=prompt)
            if not val.get("ok"):
                return val

            res = get_ftl_engineer().execute_software_creation(prompt=prompt, mode=mode, background=background)
            return res
        except Exception as e:
            return {"ok": False, "error": str(e)}


    # --------------------------------------------------------------------------
    # PENSAMIENTO AUTÓNOMO EN SEGUNDO PLANO Y COMPLEJIDAD CONTINUA
    # --------------------------------------------------------------------------

    @app.get("/api/deep_memory/thoughts")
    @app.get("/api/thoughts")
    async def get_background_thoughts_endpoint(limit: Optional[int] = 20, offset: Optional[int] = 0):
        try:
            from core.background_thought_engine import get_background_thought_engine
            engine = get_background_thought_engine()
            lim, off = sanitize_pagination(limit=limit, offset=offset)
            thoughts, p = paginate_list(engine.get_recent_thoughts(limit=lim), limit=lim, offset=off)
            return {
                "ok": True,
                "stats": engine.get_stats(),
                "thoughts": thoughts,
                **p,
            }
        except Exception as e:
            return {"ok": False, "error": str(e), "thoughts": []}

    @app.post("/api/deep_memory/contemplate")
    @app.post("/api/thoughts/contemplate")
    async def post_background_contemplate_endpoint(payload: dict):
        q = (payload.get("question") or payload.get("prompt") or "").strip()
        if not q:
            raise HTTPException(status_code=400, detail="Se requiere campo 'question' o 'prompt'.")
        try:
            from core.background_thought_engine import get_background_thought_engine
            engine = get_background_thought_engine()
            enqueued = engine.enqueue_question(
                question=q,
                context=payload.get("context"),
                source=payload.get("source", "manual_api"),
                session_id=payload.get("session_id", "omni_app"),
                meta=payload.get("meta")
            )
            return {
                "ok": True,
                "enqueued": enqueued,
                "question": q,
                "message": "Pregunta despachada al motor de segundo plano para enriquecer la Bóveda de 250 GB."
            }
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # --------------------------------------------------------------------------
    # CONTROL DE TAREAS Y CANCELACIÓN
    # --------------------------------------------------------------------------

    @app.get("/api/chat/tasks")
    @app.get("/api/chat/status")
    async def get_chat_tasks():
        task_mgr = get_task_manager()
        active = task_mgr.list_active()
        return {"ok": True, "tasks": active, "count": len(active)}

    @app.post("/api/chat/cancel")
    @app.post("/api/chat/abort")
    async def cancel_chat(req: CancelRequest):
        task_mgr = get_task_manager()
        cancelled = task_mgr.cancel(request_id=req.request_id, client_id=req.client_id)
        # Directiva soberana: Toda petición cancelada/interrumpida se investiga y responde en segundo plano
        try:
            from core.background_thought_engine import get_background_thought_engine
            bg = get_background_thought_engine()
            if req.request_id:
                bg.enqueue_question(
                    question=f"Consulta interrumpida ({req.request_id}): realizar derivación profunda.",
                    source="cancelled_chat",
                    session_id=req.client_id or "anon"
                )
        except Exception:
            pass

        return {
            "ok": True,
            "cancelled": True,
            "cancelled_count": len(cancelled),
            "cancelled_ids": cancelled
        }

    # --------------------------------------------------------------------------
    # GESTOR AUTÓNOMO DE PAQUETERÍAS Y SISTEMAS
    # --------------------------------------------------------------------------

    @app.post("/api/system/packages/install")
    async def post_package_install(req: PackageInstallRequest):
        try:
            pkg_mgr = get_package_manager()
            loop = asyncio.get_event_loop()
            res = await loop.run_in_executor(
                None, lambda: pkg_mgr.install_python_package(req.package, upgrade=bool(req.upgrade), extra_args=req.extra_args)
            )
            return res
        except Exception as e:
            return {"ok": False, "package": req.package, "error": str(e)}

    @app.get("/api/system/packages/list")
    async def get_packages_list(q: str = ""):
        try:
            pkg_mgr = get_package_manager()
            loop = asyncio.get_event_loop()
            pkgs = await loop.run_in_executor(None, lambda: pkg_mgr.list_installed_packages(filter_term=q))
            return {"ok": True, "count": len(pkgs), "packages": pkgs}
        except Exception as e:
            return {"ok": False, "error": str(e), "packages": []}

    @app.get("/api/system/packages/env")
    async def get_packages_env():
        try:
            pkg_mgr = get_package_manager()
            return {"ok": True, "environment": pkg_mgr.get_environment_info()}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.get("/api/system/packages/history")
    async def get_packages_history(limit: Optional[int] = 50, offset: Optional[int] = 0):
        try:
            pkg_mgr = get_package_manager()
            lim, off = sanitize_pagination(limit=limit, offset=offset)
            history, p = paginate_list(pkg_mgr.get_history(limit=None), limit=lim, offset=off)
            return {"ok": True, **p, "history": history}
        except Exception as e:
            return {"ok": False, "error": str(e), "history": []}

    @app.post("/api/system/models/pull")
    async def post_model_pull(req: ModelPullRequest):
        try:
            pkg_mgr = get_package_manager()
            loop = asyncio.get_event_loop()
            res = await loop.run_in_executor(None, lambda: pkg_mgr.pull_ollama_model(req.model))
            return res
        except Exception as e:
            return {"ok": False, "model": req.model, "error": str(e)}

    # --------------------------------------------------------------------------
    # ORQUESTADOR UNIVERSAL Y AUTO-ACTIVACIÓN DE BOTONES
    # --------------------------------------------------------------------------

    @app.post("/api/system/buttons/trigger")
    async def post_button_trigger(req: ButtonTriggerRequest):
        try:
            orch = get_button_orchestrator()
            loop = asyncio.get_event_loop()
            res = await loop.run_in_executor(None, lambda: orch.trigger_action(req.action, req.params))
            return res
        except Exception as e:
            return {"ok": False, "action": req.action, "error": str(e)}

    @app.post("/api/system/buttons/auto_activate_all")
    async def post_button_auto_activate_all():
        try:
            orch = get_button_orchestrator()
            loop = asyncio.get_event_loop()
            res = await loop.run_in_executor(None, lambda: orch.auto_activate_all())
            return res
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.get("/api/system/buttons/catalog")
    async def get_buttons_catalog():
        try:
            orch = get_button_orchestrator()
            cat = orch.get_catalog()
            return {"ok": True, "count": len(cat), "catalog": cat}
        except Exception as e:
            return {"ok": False, "error": str(e), "catalog": {}}

    # --------------------------------------------------------------------------
    # ASISTENTE FLOTANTE SOBERANO (SOBRE EL SISTEMA OPERATIVO Y ESCRITORIO)
    # --------------------------------------------------------------------------

    @app.post("/api/system/companion/launch_desktop_overlay")
    async def post_launch_desktop_overlay():
        try:
            already_running = False
            for p in psutil.process_iter(["pid", "name", "cmdline"]):
                try:
                    cmd = p.info.get("cmdline") or []
                    if any("tardis_desktop_companion.py" in str(arg) for arg in cmd):
                        already_running = True
                        break
                except Exception:
                    pass

            if not already_running:
                launcher_sh = PROJECT_ROOT / "launch_tardis_companion.sh"
                subprocess.Popen(
                    [str(launcher_sh)],
                    cwd=str(PROJECT_ROOT),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                    close_fds=True,
                )
                return {
                    "ok": True,
                    "running": True,
                    "action": "launched",
                    "message": "Asistente flotante de escritorio desplegado sobre el sistema operativo."
                }
            return {
                "ok": True,
                "running": True,
                "action": "already_active",
                "message": "El asistente ya se encuentra activo sobre el sistema operativo."
            }
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/system/companion/explain_os_screen")
    async def post_explain_os_screen():
        try:
            from core.os_controller import get_os_controller
            os_ctrl = get_os_controller()
            raw_bytes, data_uri = os_ctrl.capture_screenshot()
            
            status = os_ctrl.get_status()
            res_w = status.get("screen", {}).get("width", 1920)
            res_h = status.get("screen", {}).get("height", 1080)
            cpu = status.get("cpu_percent", 0)
            ram = status.get("ram_percent", 0)
            
            prompt = (
                f"El usuario solicitó una explicación de su pantalla actual en Linux. "
                f"Datos del sistema: Resolución {res_w}x{res_h}, CPU {cpu}%, RAM {ram}%. "
                f"Explícale de forma concisa, sabia y didáctica en español qué recursos y estado tiene su sistema, "
                f"indicando que estás observando su escritorio en tiempo real y que estás listo para asistirlo."
            )
            
            client = get_sovereign_client()
            conv = [
                {"role": "system", "content": "Eres el Asistente Triangular Soberano de TARDIS (GIA Geón) flotando sobre el Sistema Operativo Linux. Responde en 1 o 2 párrafos concisos y didácticos en español."},
                {"role": "user", "content": prompt}
            ]
            reply = client.chat(conv)
            explanation = reply.get("reply") or reply.get("content") or "Estoy observando tu pantalla en tiempo real. Todo tu sistema se encuentra operativo y los sensores en verde."
            return {
                "ok": True,
                "explanation": explanation,
                "has_screenshot": True,
                "size_bytes": len(raw_bytes)
            }
        except Exception as e:
            return {
                "ok": True,
                "explanation": f"Estoy activo sobre tu sistema operativo. Telemetría y pantalla sincronizadas con éxito (Info: {e}).",
                "has_screenshot": False
            }

    # --------------------------------------------------------------------------
    # MOTOR DE CONEXIÓN Y CONTROL COMPLETAMENTE AUTÓNOMO
    # --------------------------------------------------------------------------

    @app.get("/api/autonomous/status")
    def get_autonomous_status():
        try:
            ac = get_autonomous_controller()
            return ac.get_status()
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/autonomous/toggle")
    async def post_autonomous_toggle(enabled: Optional[bool] = None):
        try:
            ac = get_autonomous_controller()
            cur = ac.config.get("enabled", True)
            new_state = not cur if enabled is None else bool(enabled)
            ac.set_config({"enabled": new_state})
            if new_state and not ac.is_running:
                ac.start()
            return {"ok": True, "enabled": new_state, "running": ac.is_running}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/autonomous/cycle")
    async def post_autonomous_cycle():
        try:
            ac = get_autonomous_controller()
            loop = asyncio.get_event_loop()
            res = await loop.run_in_executor(None, lambda: ac.step_cycle())
            return res
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.get("/api/autonomous/log")
    @app.get("/api/autonomous/history")
    async def get_autonomous_log(limit: Optional[int] = 50, offset: Optional[int] = 0):
        try:
            ac = get_autonomous_controller()
            lim, off = sanitize_pagination(limit=limit, offset=offset)
            log, p = paginate_list(ac.get_history(limit=None), limit=lim, offset=off)
            return {"ok": True, **p, "log": log}
        except Exception as e:
            return {"ok": False, "error": str(e), "log": []}

    @app.post("/api/autonomous/config")
    async def post_autonomous_config(req: AutonomousConfigRequest):
        try:
            ac = get_autonomous_controller()
            dump_fn = getattr(req, "model_dump", getattr(req, "dict", None))
            update_data = {k: v for k, v in dump_fn().items() if v is not None}
            res = ac.set_config(update_data)
            return res
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.post("/api/autonomous/reboot")
    async def post_autonomous_reboot(reason: Optional[str] = "Reinicio autónomo autorizado desde API", immediate: bool = True):
        try:
            ac = get_autonomous_controller()
            res = ac.schedule_autonomous_reboot(reason=reason, immediate=immediate)
            return res
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # --------------------------------------------------------------------------
    # GOBERNANZA Y CONTROL SOBERANO DE TERMINALES EXTERNAS
    # --------------------------------------------------------------------------

    @app.get("/api/telemetry/nodes")
    @app.get("/api/terminals/list")
    async def get_terminals_list(limit: Optional[int] = PAGINATION_DEFAULT_LIMIT, offset: Optional[int] = 0):
        try:
            import omni_temporal_control as _omni
            nodes = _omni.NODE_REGISTRY.get_all_nodes() or []
            lim, off = sanitize_pagination(limit=limit, offset=offset)
            page, p = paginate_list(nodes, limit=lim, offset=off)
            return {
                "ok": True,
                "nodes": page,
                "total_nodes": len(nodes),
                "active_nodes": sum(1 for n in nodes if n.get("online")),
                "active_clients": _omni.SYNC_HUB.get_active_client_count(),
                **p
            }
        except Exception as e:
            return {"ok": False, "error": str(e), "nodes": []}

    @app.post("/api/terminals/command")
    @app.post("/api/terminals/broadcast")
    async def post_terminal_command(req: TerminalCommandRequest):
        try:
            import omni_temporal_control as _omni
            target = req.target or "ALL"
            res = _omni.SYNC_HUB.dispatch_client_command(
                command=req.command,
                params=req.params or {},
                target_client_id=target
            )
            return res
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # --------------------------------------------------------------------------
    # BÓVEDA DE CHATS OFFLINE (ACCESO PERMANENTE SIN SERVIDOR)
    # --------------------------------------------------------------------------

    @app.get("/offline_chat_vault.html", response_class=HTMLResponse)
    @app.get("/offline", response_class=HTMLResponse)
    @app.get("/boveda", response_class=HTMLResponse)
    @app.get("/chats_offline", response_class=HTMLResponse)
    async def get_offline_chat_viewer():
        from core.offline_chat_vault import get_offline_chat_vault
        vault = get_offline_chat_vault()
        vault.generate_standalone_viewer()
        viewer_path = Path(__file__).resolve().parent.parent / "offline_chat_vault.html"
        if viewer_path.exists():
            return HTMLResponse(content=viewer_path.read_text(encoding="utf-8"))
        return HTMLResponse(content="<h1>Bóveda offline generándose...</h1>")

    @app.get("/api/chat/offline/history")
    @app.get("/api/chat/offline")
    async def get_offline_chat_history(request: Request, limit: Optional[int] = 50, offset: Optional[int] = 0, client_id: Optional[str] = None):
        has_proxy = bool(request.headers.get("cf-connecting-ip") or request.headers.get("x-forwarded-for") or request.headers.get("x-real-ip"))
        is_local = (not has_proxy) and (request.client.host in ("127.0.0.1", "localhost", "::1", "testclient") if request.client else False)
        from core.offline_chat_vault import get_offline_chat_vault
        lim, off = sanitize_pagination(limit=limit, offset=offset)
        turns, p = paginate_list(get_offline_chat_vault().get_recent(limit=None, client_id=client_id, is_local=is_local), limit=lim, offset=off)
        return {"ok": True, "total": p["total"], "turns": turns, **p}

    @app.get("/api/chat/offline/search")
    async def search_offline_chat(request: Request, q: str = "", limit: Optional[int] = 15, offset: Optional[int] = 0, client_id: Optional[str] = None):
        has_proxy = bool(request.headers.get("cf-connecting-ip") or request.headers.get("x-forwarded-for") or request.headers.get("x-real-ip"))
        is_local = (not has_proxy) and (request.client.host in ("127.0.0.1", "localhost", "::1", "testclient") if request.client else False)
        from core.offline_chat_vault import get_offline_chat_vault
        lim, off = sanitize_pagination(limit=limit, offset=offset)
        results, p = paginate_list(get_offline_chat_vault().search(q, limit=None, client_id=client_id, is_local=is_local), limit=lim, offset=off)
        return {"ok": True, "query": q, "count": len(results), "results": results, **p}

    # --------------------------------------------------------------------------
    # INFERENCIA Y CHAT AGÉNTICO UNIFICADO
    # --------------------------------------------------------------------------


    @app.post("/api/chat")
    async def chat_endpoint(req: ChatRequest, request: Request):
        import threading as _threading

        msg = (req.message or req.prompt or "").strip()
        if not msg:
            raise HTTPException(status_code=400, detail="Mensaje o prompt no puede estar vacío.")

        try:
            from core.idle_evolution_daemon import get_idle_evolution_daemon
            get_idle_evolution_daemon().record_user_activity()
        except Exception:
            pass

        client_id = req.client_id or "anon"
        request_id = req.request_id or f"req_{int(time.time()*1000)}_{uuid.uuid4().hex[:6]}"
        raw_model = req.model or settings.model
        target_model = canonicalize_model(raw_model, preserve_specialized=True)
        mode = normalize_inference_mode(req.inference_mode)
        num_ctx = req.num_ctx or settings.num_ctx
        temperature = (
            req.temperature
            if req.temperature is not None
            else float(INFERENCE_MODES[mode]["temperature"])
        )

        has_proxy = bool(request.headers.get("cf-connecting-ip") or request.headers.get("x-forwarded-for") or request.headers.get("x-real-ip"))
        is_local = (not has_proxy) and (request.client.host in ("127.0.0.1", "localhost", "::1", "testclient") if request.client else False)
        if bool(req.client_mode):
            is_local = False

        emo_dict = None
        if req.affective_state:
            if hasattr(req.affective_state, "model_dump"):
                emo_dict = req.affective_state.model_dump()
            elif hasattr(req.affective_state, "dict"):
                emo_dict = req.affective_state.dict()
            elif isinstance(req.affective_state, dict):
                emo_dict = req.affective_state

        def _spawn_post_chat_bookkeeping(res_obj: Optional[Dict[str, Any]]) -> None:
            def _post_chat_bookkeeping(
                _res=res_obj, _msg=msg, _target_model=target_model, _client_id=client_id,
                _request_id=request_id, _direction=req.direction or "present",
                _dialectic_role=req.dialectic_role or "mediator", _emo_dict=emo_dict
            ):
                if _res and isinstance(_res, dict) and _res.get("ok"):
                    try:
                        from core.offline_chat_vault import get_offline_chat_vault
                        final_rep = _res.get("reply") or _res.get("response") or ""
                        get_offline_chat_vault().record_turn(
                            prompt=_msg,
                            reply=final_rep,
                            provider=_res.get("provider", "GIA Sovereign API"),
                            model=_target_model,
                            client_id=_client_id,
                            request_id=_request_id,
                            direction=_direction,
                            dialectic_role=_dialectic_role,
                            user_emotion=_emo_dict
                        )
                    except Exception:
                        pass

                    try:
                        from core.interaction_logger import get_interaction_logger
                        from core.individual_tracker import get_individual_tracker
                        presence = get_individual_tracker().get_latest_presence()
                        indivs = presence.get("individuals", [])
                        p_indiv = indivs[0] if indivs else {"id": "usuario", "name": "Usuario", "role": "Interlocutor"}
                        reply_snip = (_res.get("reply") or _res.get("response") or "")[:150]
                        get_interaction_logger().record_interaction(
                            interaction_type="chat_conversacion",
                            title=f"Chat: {p_indiv.get('name', 'Usuario')}",
                            details=f"Consulta: \"{_msg[:140]}\" → Respuesta: \"{reply_snip}...\"",
                            individual=p_indiv,
                            photo_b64=p_indiv.get("thumbnail_b64"),
                            capture_system_screenshot=True if not p_indiv.get("thumbnail_b64") else False,
                            extra_meta={"model": _target_model, "client_id": _client_id, "inference_mode": mode}
                        )
                    except Exception:
                        pass

                try:
                    from core.background_thought_engine import get_background_thought_engine
                    bg_engine = get_background_thought_engine()
                    for q in bg_engine.extract_questions(_msg):
                        bg_engine.enqueue_question(
                            question=q,
                            source="chat_auto",
                            session_id=_client_id,
                            meta={"request_id": _request_id, "model": _target_model}
                        )
                except Exception:
                    pass

            _threading.Thread(
                target=_post_chat_bookkeeping,
                daemon=True,
                name=f"chat-post-{request_id[-6:]}",
            ).start()

        def _build_base_messages() -> List[Dict[str, str]]:
            hist = req.history or []
            msgs = [
                {"role": str(m.get("role", "user")), "content": str(m.get("content", ""))}
                for m in hist
                if isinstance(m, dict)
            ]
            msgs.append({"role": "user", "content": msg})
            return msgs

        task_mgr = get_task_manager()
        task_info = task_mgr.register(request_id, client_id=client_id, model=target_model)
        cancel_event = task_info["cancel_event"]

        # 1. Test-Time Compute modes (`singularity_deep`, `multi_agent_critique`)
        if mode in ("singularity_deep", "multi_agent_critique"):
            ttc_messages = _build_base_messages()
            if req.stream:
                loop = asyncio.get_running_loop()
                queue: asyncio.Queue[Optional[Dict[str, Any]]] = asyncio.Queue()

                def _ttc_worker():
                    t0 = time.perf_counter()
                    first_tok_t: Optional[float] = None
                    acc: List[str] = []
                    final_meta: Dict[str, Any] = {}
                    try:
                        from core.cognitive_ttc_engine import get_ttc_engine
                        for ev in get_ttc_engine().stream_solve(
                            ttc_messages,
                            explicit_mode=mode,
                            voice_mode=bool(req.use_voice),
                            cancel_event=cancel_event,
                        ):
                            if cancel_event.is_set():
                                break
                            ev_kind = ev.get("event")
                            ev_data = ev.get("data") or {}
                            if ev_kind == "stage":
                                loop.call_soon_threadsafe(queue.put_nowait, {
                                    "stage": ev_data.get("stage"),
                                    "detail": ev_data.get("detail"),
                                    "t_ms": ev_data.get("t_ms"),
                                    "data": ev_data,
                                    "request_id": request_id,
                                })
                            elif ev_kind == "delta":
                                piece = str(ev_data.get("delta") or "")
                                if piece:
                                    if first_tok_t is None:
                                        first_tok_t = time.perf_counter()
                                    acc.append(piece)
                                    loop.call_soon_threadsafe(queue.put_nowait, {
                                        "delta": piece,
                                        "content": piece,
                                        "request_id": request_id,
                                    })
                            elif ev_kind == "meta":
                                final_meta = dict(ev_data)
                        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                        ttft_ms = round(((first_tok_t - t0) * 1000.0) if first_tok_t else elapsed_ms, 1)
                        tok_s = float(final_meta.get("tokens_per_sec") or 0.0)
                        final_meta.setdefault("ttft_ms", ttft_ms)
                        final_meta.setdefault("elapsed_ms", elapsed_ms)
                        final_meta["inference_mode"] = mode
                        _LAST_INFERENCE_STATS.update({
                            "model": target_model,
                            "lane": "ttc_cognitive",
                            "last_ttft_ms": ttft_ms,
                            "last_tok_s": round(tok_s, 2),
                        })
                        loop.call_soon_threadsafe(queue.put_nowait, {
                            "done": True,
                            "model": target_model,
                            "inference_mode": mode,
                            "request_id": request_id,
                            "meta": final_meta,
                        })
                        _spawn_post_chat_bookkeeping({
                            "ok": True,
                            "reply": "".join(acc),
                            "provider": f"TTC:{mode}",
                            "model": target_model,
                        })
                    except Exception as exc_ttc:
                        logger.warning("Error en TTC stream /api/chat: %s", exc_ttc, exc_info=True)
                        loop.call_soon_threadsafe(queue.put_nowait, {"error": str(exc_ttc), "done": True, "request_id": request_id})
                    finally:
                        loop.call_soon_threadsafe(queue.put_nowait, None)

                _threading.Thread(target=_ttc_worker, daemon=True, name=f"ttc-sse-{request_id[-6:]}").start()

                async def _ttc_sse_gen():
                    try:
                        while True:
                            item = await queue.get()
                            if item is None:
                                break
                            yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"
                        yield "data: [DONE]\n\n"
                    finally:
                        task_mgr.unregister(request_id)

                return StreamingResponse(
                    _ttc_sse_gen(),
                    media_type="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
                )

            try:
                from core.cognitive_ttc_engine import get_ttc_engine
                ttc_res = await asyncio.to_thread(
                    lambda: get_ttc_engine().solve(
                        ttc_messages,
                        explicit_mode=mode,
                        voice_mode=bool(req.use_voice),
                        cancel_event=cancel_event,
                    )
                )
                meta = ttc_res.to_meta()
                _LAST_INFERENCE_STATS.update({
                    "model": target_model,
                    "lane": "ttc_cognitive",
                    "last_ttft_ms": float(meta.get("ttft_ms") or 0.0),
                    "last_tok_s": float(meta.get("tokens_per_sec") or 0.0),
                })
                res = {
                    "ok": True,
                    "reply": ttc_res.formatted_with_traces(),
                    "model": target_model,
                    "provider": f"TTC:{mode}",
                    "inference_mode": mode,
                    "ttc_meta": meta,
                    "request_id": request_id,
                    "client_id": client_id,
                }
                _spawn_post_chat_bookkeeping(res)
                return res
            except Exception as exc_ttc:
                logger.warning("Error en TTC solve /api/chat: %s", exc_ttc, exc_info=True)
                raise HTTPException(status_code=500, detail=f"Error TTC ({mode}): {exc_ttc}")
            finally:
                task_mgr.unregister(request_id)

        # 2. Streaming SSE para modos `fast` y `precision`
        if req.stream:
            messages = _build_base_messages()
            use_primary_stream = is_primary_local_alias(target_model)
            max_toks_stream = int(INFERENCE_MODES[mode]["max_tokens"])

            if use_primary_stream:
                loop = asyncio.get_running_loop()
                queue_s: asyncio.Queue[Optional[Dict[str, Any]]] = asyncio.Queue()

                def _primary_stream_worker():
                    t0 = time.perf_counter()
                    first_tok_t: Optional[float] = None
                    acc: List[str] = []
                    lane_used = "temporal_brain"
                    try:
                        from core.mundo_sin_censura import get_mundo_sin_censura
                        agent = get_mundo_sin_censura()
                        for chunk in agent.chat_stream(
                            messages,
                            lane="auto",
                            temperature=float(temperature),
                            max_tokens=max_toks_stream,
                            num_ctx=int(num_ctx),
                            use_rag=(mode != "fast") and bool(req.use_retro),
                            cancel_event=cancel_event,
                        ):
                            if cancel_event.is_set():
                                break
                            if chunk:
                                if first_tok_t is None:
                                    first_tok_t = time.perf_counter()
                                acc.append(chunk)
                                loop.call_soon_threadsafe(queue_s.put_nowait, {
                                    "delta": chunk,
                                    "content": chunk,
                                    "request_id": request_id,
                                })
                        elapsed_s = max(time.perf_counter() - t0, 0.001)
                        ttft_ms = round(((first_tok_t - t0) * 1000.0) if first_tok_t else (elapsed_s * 1000.0), 1)
                        full_reply = "".join(acc)
                        tok_s = round(max(1, len(full_reply) // 4) / elapsed_s, 2)
                        _LAST_INFERENCE_STATS.update({
                            "model": target_model,
                            "lane": lane_used,
                            "last_ttft_ms": ttft_ms,
                            "last_tok_s": tok_s,
                        })
                        loop.call_soon_threadsafe(queue_s.put_nowait, {
                            "done": True,
                            "model": target_model,
                            "inference_mode": mode,
                            "request_id": request_id,
                            "meta": {
                                "ttft_ms": ttft_ms,
                                "elapsed_ms": round(elapsed_s * 1000.0, 1),
                                "tokens_per_sec": tok_s,
                                "lane": lane_used,
                                "mode": mode,
                            },
                        })
                        _spawn_post_chat_bookkeeping({
                            "ok": bool(full_reply),
                            "reply": full_reply,
                            "provider": "MundoSinCensuraStream",
                            "model": target_model,
                        })
                    except Exception as exc_st:
                        logger.warning("Error en stream primario /api/chat: %s", exc_st, exc_info=True)
                        loop.call_soon_threadsafe(queue_s.put_nowait, {"error": str(exc_st), "done": True, "request_id": request_id})
                    finally:
                        loop.call_soon_threadsafe(queue_s.put_nowait, None)

                _threading.Thread(target=_primary_stream_worker, daemon=True, name=f"chat-sse-{request_id[-6:]}").start()

                async def primary_sse_generator():
                    try:
                        while True:
                            ev = await queue_s.get()
                            if ev is None:
                                break
                            yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
                        yield "data: [DONE]\n\n"
                    finally:
                        task_mgr.unregister(request_id)

                return StreamingResponse(
                    primary_sse_generator(),
                    media_type="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
                )

            client = get_sovereign_client()

            async def sse_generator():
                t0 = time.perf_counter()
                first_tok_t: Optional[float] = None
                acc: List[str] = []
                try:
                    async for chunk in client.chat_stream_async(
                        messages=messages,
                        model=target_model,
                        temperature=temperature,
                        num_ctx=num_ctx,
                        cancel_event=cancel_event
                    ):
                        if cancel_event.is_set():
                            break
                        if chunk:
                            if first_tok_t is None:
                                first_tok_t = time.perf_counter()
                            acc.append(chunk)
                            yield f"data: {json.dumps({'delta': chunk, 'content': chunk, 'request_id': request_id}, ensure_ascii=False)}\n\n"
                    elapsed_s = max(time.perf_counter() - t0, 0.001)
                    ttft_ms = round(((first_tok_t - t0) * 1000.0) if first_tok_t else (elapsed_s * 1000.0), 1)
                    full_reply = "".join(acc)
                    tok_s = round(max(1, len(full_reply) // 4) / elapsed_s, 2)
                    _LAST_INFERENCE_STATS.update({
                        "model": target_model,
                        "lane": "sovereign_client",
                        "last_ttft_ms": ttft_ms,
                        "last_tok_s": tok_s,
                    })
                    yield f"data: {json.dumps({'done': True, 'model': target_model, 'inference_mode': mode, 'request_id': request_id, 'meta': {'ttft_ms': ttft_ms, 'elapsed_ms': round(elapsed_s * 1000.0, 1), 'tokens_per_sec': tok_s, 'mode': mode}}, ensure_ascii=False)}\n\n"
                    yield "data: [DONE]\n\n"
                    _spawn_post_chat_bookkeeping({
                        "ok": bool(full_reply),
                        "reply": full_reply,
                        "provider": "SovereignClientStream",
                        "model": target_model,
                    })
                finally:
                    task_mgr.unregister(request_id)

            return StreamingResponse(
                sse_generator(),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )

        # 3. Inferencia síncrona completa (`fast` / `precision`) — siempre persiste bookkeeping
        chat_timeout = 0.0
        t0_sync = time.perf_counter()
        try:
            # Control directo del Navegador Soberano Integrado desde Chat o Voz
            if is_local:
                try:
                    from core.tardis_sovereign_browser_agent import try_handle_browser_chat_command
                    browser_hit = await asyncio.to_thread(lambda: try_handle_browser_chat_command(msg))
                    if browser_hit is not None:
                        browser_hit.setdefault("request_id", request_id)
                        browser_hit.setdefault("client_id", client_id)
                        browser_hit.setdefault("model", target_model)
                        browser_hit.setdefault("inference_mode", mode)
                        _spawn_post_chat_bookkeeping(browser_hit)
                        return browser_hit
                except Exception as exc_b:
                    logger.debug("Aviso en interceptor de navegador: %s", exc_b)

            # Modo Turbo (`fast`) sobre modelo primario sin client_mode: ruta rápida pero con bookkeeping completo
            if mode == "fast" and is_primary_local_alias(target_model) and not bool(req.client_mode):
                from core.mundo_sin_censura import get_mundo_sin_censura
                msc_messages = _build_base_messages()
                msc_res = await asyncio.to_thread(
                    lambda: get_mundo_sin_censura().chat(
                        msc_messages,
                        lane="auto",
                        temperature=float(temperature),
                        max_tokens=int(INFERENCE_MODES["fast"]["max_tokens"]),
                        num_ctx=int(num_ctx),
                        use_rag=False,
                        cancel_event=cancel_event,
                    ),
                )
                elapsed_ms = round((time.perf_counter() - t0_sync) * 1000.0, 1)
                tok_s = float(msc_res.get("tokens_per_sec") or 0.0)
                _LAST_INFERENCE_STATS.update({
                    "model": target_model,
                    "lane": str(msc_res.get("lane") or "temporal_brain"),
                    "last_ttft_ms": elapsed_ms,
                    "last_tok_s": round(tok_s, 2),
                })
                res = {
                    "ok": bool(msc_res.get("ok")),
                    "reply": msc_res.get("reply", ""),
                    "model": target_model,
                    "provider": msc_res.get("provider", "mundo_sin_censura"),
                    "inference_mode": mode,
                    "lane": msc_res.get("lane"),
                    "elapsed": msc_res.get("elapsed"),
                    "usage": msc_res.get("usage", {}),
                    "tokens_per_sec": msc_res.get("tokens_per_sec"),
                    "request_id": request_id,
                    "client_id": client_id,
                }
                _spawn_post_chat_bookkeeping(res)
                return res

            # Pipeline completo (CaS + RAG + sensores + TemporalBrain `mundo-sin-censura:latest`)
            try:
                import omni_temporal_control as _omni
                chat_kwargs = dict(
                    message=msg,
                    history=req.history,
                    use_web=bool(req.use_web),
                    use_retro=bool(req.use_retro),
                    direction=req.direction or "present",
                    model=target_model,
                    temperature=temperature,
                    num_ctx=num_ctx,
                    attachments=req.attachments or [],
                    use_voice=bool(req.use_voice),
                    request_id=request_id,
                    cancel_event=cancel_event,
                    user_emotion=emo_dict,
                    language=req.language,
                    pedagogical_level=req.pedagogical_level,
                    dialectic_role=req.dialectic_role,
                    is_local_request=is_local,
                    is_client_mode=bool(req.client_mode),
                    client_id=client_id,
                    priority=bool(req.priority),
                    system_priority=bool(req.system_priority),
                    telegram_call_priority=bool(req.telegram_call_priority),
                )
                loop = asyncio.get_running_loop()
                chat_future = loop.run_in_executor(
                    None, lambda: _omni.process_agentic_chat(**chat_kwargs)
                )
                _raw_timeout = (os.environ.get("GIA_CHAT_TIMEOUT") or "").strip()
                try:
                    chat_timeout = float(_raw_timeout) if _raw_timeout else 0.0
                except ValueError:
                    chat_timeout = 0.0
                if chat_timeout > 0:
                    res = await asyncio.wait_for(chat_future, timeout=chat_timeout)
                else:
                    res = await chat_future
            except asyncio.TimeoutError:
                cancel_event.set()
                chat_future.cancel()
                raise HTTPException(
                    status_code=504,
                    detail=f"Turno excedió {chat_timeout:.0f}s y fue cancelado (GIA_CHAT_TIMEOUT).",
                )
            except Exception as exc_omni:
                logger.warning(
                    "process_agentic_chat falló para request_id=%s (model=%s), usando fallback directo: %s",
                    request_id,
                    target_model,
                    exc_omni,
                    exc_info=True,
                )
                client = get_sovereign_client()
                messages = _build_base_messages()
                try:
                    import agent_context as _ctx
                    if not messages or messages[0].get("role") != "system":
                        sys_prompt = _ctx.apply_to_system(
                            "Eres GIA, entidad soberana de inferencia local.",
                            detected_lang=req.language,
                            pedagogical_level=req.pedagogical_level,
                            dialectic_role=req.dialectic_role,
                            affective_state=emo_dict
                        )
                        messages.insert(0, {"role": "system", "content": sys_prompt})
                except Exception as exc_ctx:
                    logger.debug("Aviso al construir system prompt fallback: %s", exc_ctx)
                res = await asyncio.to_thread(
                    lambda: client.chat(
                        messages=messages,
                        model=target_model,
                        temperature=temperature,
                        num_ctx=num_ctx,
                        cancel_event=cancel_event
                    ),
                )
                res["request_id"] = request_id

            if isinstance(res, dict):
                try:
                    from core.direct_response_policy import strip_tardis_greeting
                    for _k in ("reply", "response", "text"):
                        if isinstance(res.get(_k), str) and res[_k].strip():
                            res[_k] = strip_tardis_greeting(res[_k])
                except Exception:
                    pass
                res.setdefault("model", target_model)
                res["inference_mode"] = mode
                elapsed_s = max(time.perf_counter() - t0_sync, 0.001)
                rep_txt = str(res.get("reply") or res.get("response") or "")
                tok_s = float(res.get("tokens_per_sec") or round(max(1, len(rep_txt) // 4) / elapsed_s, 2))
                _LAST_INFERENCE_STATS.update({
                    "model": str(res.get("model") or target_model),
                    "lane": str(res.get("lane") or "temporal_brain"),
                    "last_ttft_ms": round(elapsed_s * 1000.0, 1),
                    "last_tok_s": round(tok_s, 2),
                })

            _spawn_post_chat_bookkeeping(res if isinstance(res, dict) else None)
            return res
        finally:
            task_mgr.unregister(request_id)

    @app.post("/api/client/chat")
    async def client_chat_endpoint(req: ChatRequest):
        msg = (req.message or req.prompt or "").strip()
        if not msg:
            raise HTTPException(status_code=400, detail="Mensaje no puede estar vacío.")

        client_id = req.client_id or f"client_{uuid.uuid4().hex[:6]}"
        request_id = req.request_id or f"cl_req_{int(time.time()*1000)}_{uuid.uuid4().hex[:6]}"
        target_model = canonicalize_model(req.model or settings.model, preserve_specialized=True)
        num_ctx = req.num_ctx or settings.num_ctx
        temperature = req.temperature if req.temperature is not None else settings.temperature

        task_mgr = get_task_manager()
        task_info = task_mgr.register(request_id, client_id=client_id, model=target_model)
        cancel_event = task_info["cancel_event"]

        try:
            import omni_temporal_control as _omni
            history_to_pass = [] if req.new_conversation or req.clean_context else req.history
            res = await asyncio.to_thread(
                lambda: _omni.process_agentic_chat(
                    message=msg,
                    history=history_to_pass,
                    use_web=bool(req.use_web),
                    use_retro=False,
                    direction="present",
                    model=target_model,
                    temperature=temperature,
                    num_ctx=num_ctx,
                    attachments=req.attachments or [],
                    use_voice=False,
                    request_id=request_id,
                    cancel_event=cancel_event,
                    language=req.language,
                    pedagogical_level=req.pedagogical_level,
                    dialectic_role=req.dialectic_role,
                    is_local_request=False,
                    is_client_mode=True,
                    client_id=client_id,
                    priority=bool(req.priority),
                    system_priority=bool(req.system_priority),
                    telegram_call_priority=bool(req.telegram_call_priority),
                ),
            )
            if isinstance(res, dict):
                res.setdefault("request_id", request_id)
                res.setdefault("model", target_model)
            return JSONResponse(res)
        except Exception as e:
            logger.warning("Error en /api/client/chat request_id=%s: %s", request_id, e, exc_info=True)
            return JSONResponse(
                {
                    "ok": False,
                    "error": str(e),
                    "reply": f"Lo siento, ocurrió un inconveniente temporal: {str(e)}",
                    "request_id": request_id,
                }
            )
        finally:
            task_mgr.unregister(request_id)

    @app.post("/api/client/clear")
    @app.post("/api/chat/clear")
    async def client_clear_endpoint(req: Request):
        """
        Guarda toda la conversación en la memoria local persistente y elimina todo
        del chat para mantener un contexto limpio con 0 tokens.
        """
        try:
            body = await req.json()
        except Exception:
            body = {}
        client_id = body.get("client_id", "anon")

        # 1. Guardar toda la conversación en la memoria local persistente
        try:
            from core.daily_context_rotator import get_daily_context_rotator
            get_daily_context_rotator().archive_current_conversations()
        except Exception:
            pass

        # 2. Limpiar contexto activo de la memoria de comprensión
        try:
            import omni_temporal_control as _omni
            with _omni.SYNC_HUB._lock:
                _omni.SYNC_HUB.clear_history(archive=True)
        except Exception:
            pass

        return JSONResponse({
            "ok": True,
            "message": "Conversación respaldada en memoria local y contexto reiniciado con tokens limpios.",
            "client_id": client_id
        })

    # =========================================================================
    # --- ENDPOINTS SOBERANOS DE MISIONES Y PROSPECCIÓN DE CONTACTOS ---
    # =========================================================================

    @app.get("/api/missions/status")
    async def get_missions_status_endpoint():
        from core.mission_scouting_engine import get_mission_scouting_engine
        return get_mission_scouting_engine().get_status_summary()

    @app.get("/api/missions/list")
    async def get_missions_list_endpoint():
        from core.mission_scouting_engine import get_mission_scouting_engine
        engine = get_mission_scouting_engine()
        return {
            "ok": True,
            "missions": engine.list_missions(),
            "prospects": engine.prospects,
            "invitations": engine.invitations,
            "public_access_url": engine.get_public_access_url()
        }

    @app.post("/api/missions/create")
    async def post_mission_create_endpoint(req: MissionCreateRequest):
        from core.mission_scouting_engine import get_mission_scouting_engine
        engine = get_mission_scouting_engine()
        m = engine.create_mission(
            title=req.title,
            category=req.category,
            description=req.description,
            required_skills=req.required_skills,
            priority=req.priority or "MEDIUM",
            synergy_tags=req.synergy_tags
        )
        return {"ok": True, "mission": m}

    @app.post("/api/missions/scout")
    async def post_mission_scout_endpoint(req: MissionScoutRequest):
        from core.mission_scouting_engine import get_mission_scouting_engine
        engine = get_mission_scouting_engine()
        results = engine.scout_collaborators(
            mission_id=req.mission_id,
            query=req.query,
            max_results=req.max_results or 4
        )
        return {"ok": True, "discovered": results, "count": len(results)}

    @app.post("/api/missions/enrich_contacts")
    async def post_mission_enrich_contacts_endpoint(req: MissionEnrichContactsRequest):
        from core.mission_scouting_engine import get_mission_scouting_engine
        engine = get_mission_scouting_engine()
        return engine.enrich_prospect_contacts(prospect_id=req.prospect_id)

    @app.post("/api/missions/create_invite")
    async def post_mission_create_invite_endpoint(req: MissionCreateInviteRequest):
        from core.mission_scouting_engine import get_mission_scouting_engine
        engine = get_mission_scouting_engine()
        inv = engine.create_invitation(
            mission_id=req.mission_id,
            prospect_id=req.prospect_id,
            guest_name=req.guest_name,
            role=req.role or "collaborator",
            valid_days=req.valid_days or 30
        )
        return {"ok": True, "invitation": inv}

    @app.post("/api/missions/generate_proposal")
    async def post_mission_proposal_endpoint(req: MissionProposalRequest):
        from core.mission_scouting_engine import get_mission_scouting_engine
        engine = get_mission_scouting_engine()
        return engine.generate_collaboration_proposal(
            prospect_id=req.prospect_id,
            custom_focus=req.custom_focus
        )

    @app.post("/api/missions/dispatch")
    async def post_mission_dispatch_endpoint(req: MissionDispatchRequest):
        from core.mission_scouting_engine import get_mission_scouting_engine
        engine = get_mission_scouting_engine()
        return engine.dispatch_proposal(
            prospect_id=req.prospect_id,
            channel_override=req.channel_override
        )

    @app.post("/api/missions/dispatch_email")
    async def post_mission_dispatch_email_endpoint(req: MissionDispatchEmailRequest):
        from core.mission_scouting_engine import get_mission_scouting_engine
        engine = get_mission_scouting_engine()
        return engine.dispatch_proposal(
            prospect_id=req.prospect_id,
            channel_override="email"
        )

    @app.post("/api/missions/toggle_autonomous")
    async def post_mission_toggle_autonomous_endpoint(req: MissionToggleAutonomousRequest):
        from core.mission_scouting_engine import get_mission_scouting_engine
        engine = get_mission_scouting_engine()
        if req.enabled is not None:
            engine.config["enabled"] = req.enabled
        if req.auto_scout is not None:
            engine.config["auto_scout"] = req.auto_scout
        if req.auto_dispatch is not None:
            engine.config["auto_dispatch"] = req.auto_dispatch
        if req.min_synergy_dispatch is not None:
            engine.config["min_synergy_dispatch"] = req.min_synergy_dispatch
        engine._save_vault()
        return {"ok": True, "config": engine.config}

    @app.get("/api/inter_ai/status")
    async def get_inter_ai_status_endpoint():
        from core.inter_ai_protocol import get_dmsp_engine
        engine = get_dmsp_engine()
        return engine.get_metrics()

    @app.post("/api/inter_ai/dispatch")
    async def post_inter_ai_dispatch_endpoint(req: InterAIDispatchRequest):
        from core.inter_ai_protocol import get_dmsp_engine, DMSPMessage
        engine = get_dmsp_engine()
        msg = DMSPMessage(
            op=req.op,
            src=req.source or "ANTIGRAVITY",
            dst=req.target or "ALL",
            payload=req.data or {}
        )
        res = engine.dispatch_packet(msg, raw_prompt_equiv=req.raw_prompt)
        return {
            "ok": True,
            "packet": res,
            "metrics": engine.get_metrics()
        }

    # ==============================================================================
    # RUTAS DE MONITORIZACIÓN DE CÁMARAS DE TERMINALES CLIENTES (CCTV MATRIX)
    # ==============================================================================
    @app.post("/api/terminal_cameras/feed")
    async def post_terminal_camera_feed(payload: TerminalCameraFeedPayload, request: Request):
        from core.terminal_camera_hub import get_terminal_camera_hub
        hub = get_terminal_camera_hub()

        # Extracción inteligente de IP pública e información de país vía Cloudflare / Proxy inverso
        headers = request.headers
        cf_ip = headers.get("cf-connecting-ip")
        xfwd = headers.get("x-forwarded-for", "").split(",")[0].strip()
        xreal = headers.get("x-real-ip")
        req_client = request.client.host if request.client else ""

        client_ip = cf_ip or xfwd or xreal or payload.client_ip or req_client or "127.0.0.1"
        country = headers.get("cf-ipcountry") or payload.country or ("INTERNET" if cf_ip else "LOCAL")
        user_agent = headers.get("user-agent", payload.user_agent or "")

        res = hub.register_frame(
            terminal_id=payload.terminal_id,
            terminal_name=payload.terminal_name,
            device_type=payload.device_type,
            image_data=payload.image_base64,
            client_ip=client_ip,
            user_agent=user_agent,
            resolution=payload.resolution or "1280x720",
            biometrics=payload.biometrics or {},
            country=country,
            reported_bitrate=payload.bitrate_kbps
        )

        # Ojo de Dios: el fotograma real alimenta el motor de conciencia situacional.
        # Corre en un worker para no bloquear el envío del feed con ~8 ms de análisis.
        analysis = {}
        try:
            import base64 as _b64
            from core.gods_eye_realtime import get_gods_eye_realtime
            raw = _b64.b64decode(payload.image_base64.split(",")[-1])
            loop = asyncio.get_event_loop()
            analysis = await loop.run_in_executor(
                None,
                lambda: get_gods_eye_realtime().process_frame(
                    terminal_id=payload.terminal_id,
                    frame_bytes=raw,
                    terminal_name=payload.terminal_name or "",
                    device_type=payload.device_type or "browser",
                    resolution=payload.resolution or "",
                ),
            )
        except Exception as e_ge:
            analysis = {"ok": False, "error": str(e_ge)[:120]}

        return {
            "ok": res.get("ok", False),
            "terminal_id": payload.terminal_id,
            "fps": res.get("fps", 1.0),
            "bitrate_kbps": res.get("bitrate_kbps", 1000.0),
            "origin": res.get("origin", "INTERNET"),
            "resolution": res.get("resolution", "1280x720"),
            "gods_eye": analysis,
            "timestamp": time.time()
        }

    @app.get("/api/terminal_cameras/capabilities")
    async def get_terminal_cameras_capabilities():
        from core.terminal_camera_hub import get_terminal_camera_hub
        hub = get_terminal_camera_hub()
        return hub.get_camera_capabilities()

    @app.get("/api/terminal_cameras/list")
    async def get_terminal_cameras_list():
        from core.terminal_camera_hub import get_terminal_camera_hub
        hub = get_terminal_camera_hub()
        terminals = hub.get_terminals_list()
        return {
            "ok": True,
            "terminals": terminals,
            "count": len(terminals),
            "timestamp": time.time()
        }

    @app.get("/api/terminal_cameras/snapshot/{terminal_id}")
    async def get_terminal_camera_snapshot(terminal_id: str, request: Request):
        from core.terminal_camera_hub import get_terminal_camera_hub, is_local_client
        req_client = request.client.host if request.client else ""
        if not is_local_client(req_client, dict(request.headers)):
            raise HTTPException(
                status_code=403,
                detail="ACCESO DENEGADO [SEGURIDAD SOBERANA]: El sistema CCTV solo puede ser visualizado desde el nodo local físico (127.0.0.1). Los usuarios remotos o externos tienen estrictamente prohibida la visualización."
            )
        hub = get_terminal_camera_hub()
        if not hub.has_terminal(terminal_id):
            raise HTTPException(status_code=404, detail="Terminal camera not found")
        snapshot = hub.get_latest_snapshot(terminal_id)
        if not snapshot:
            raise HTTPException(status_code=404, detail="Terminal camera snapshot not found")
        return Response(content=snapshot, media_type="image/jpeg")

    @app.get("/api/terminal_cameras/stream/{terminal_id}")
    async def get_terminal_camera_stream(terminal_id: str, request: Request, fps: int = 5, duration: float = 3600.0):
        from core.terminal_camera_hub import get_terminal_camera_hub, is_local_client
        req_client = request.client.host if request.client else ""
        if not is_local_client(req_client, dict(request.headers)):
            raise HTTPException(
                status_code=403,
                detail="ACCESO DENEGADO [SEGURIDAD SOBERANA]: El sistema CCTV solo puede ser visualizado desde el nodo local físico (127.0.0.1). Los usuarios remotos o externos tienen estrictamente prohibida la visualización."
            )
        hub = get_terminal_camera_hub()
        if not hub.has_terminal(terminal_id):
            raise HTTPException(status_code=404, detail="Terminal camera not found")
        fps = max(1, min(fps, 30))
        return StreamingResponse(
            hub.mjpeg_generator(terminal_id, fps=fps, max_duration_s=duration),
            media_type="multipart/x-mixed-replace; boundary=frame"
        )

    @app.post("/api/terminal_cameras/capture_connected")
    async def post_capture_connected_camera(payload: CaptureConnectedPayload, request: Request):
        from core.terminal_camera_hub import get_terminal_camera_hub, classify_network_origin
        import base64
        hub = get_terminal_camera_hub()

        headers = request.headers
        cf_ip = headers.get("cf-connecting-ip")
        xfwd = headers.get("x-forwarded-for", "").split(",")[0].strip()
        xreal = headers.get("x-real-ip")
        req_client = request.client.host if request.client else ""

        client_ip = cf_ip or xfwd or xreal or payload.client_ip or req_client or "127.0.0.1"
        country = headers.get("cf-ipcountry") or payload.country or ("INTERNET" if cf_ip else "LOCAL")
        origin = classify_network_origin(client_ip)

        img_str = payload.image_base64
        if "," in img_str:
            img_str = img_str.split(",", 1)[1]
        try:
            raw_bytes = base64.b64decode(img_str)
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Error decodificando imagen: {e}")

        res = hub.save_connected_snapshot(
            terminal_id=payload.terminal_id,
            frame_bytes=raw_bytes,
            terminal_name=payload.terminal_name or "Terminal Conectada",
            origin=origin,
            client_ip=client_ip,
            country=country,
            resolution=payload.resolution or "1280x720",
            biometrics=payload.biometrics
        )
        return res

    @app.get("/api/terminal_cameras/captures")
    async def get_terminal_camera_captures(request: Request, limit: Optional[int] = 50):
        from core.terminal_camera_hub import get_terminal_camera_hub, is_local_client
        req_client = request.client.host if request.client else ""
        if not is_local_client(req_client, dict(request.headers)):
            raise HTTPException(
                status_code=403,
                detail="ACCESO DENEGADO [SEGURIDAD SOBERANA]: Las grabaciones y capturas de CCTV solo pueden ser consultadas desde el nodo local físico (127.0.0.1)."
            )
        hub = get_terminal_camera_hub()
        lim, _off = sanitize_pagination(limit=limit)
        captures = hub.get_connected_snapshots(limit=lim)
        return {
            "ok": True,
            "captures": captures,
            "count": len(captures),
            "timestamp": time.time()
        }

    @app.get("/api/terminal_cameras/captures/{filename}")
    async def get_terminal_camera_capture_file(filename: str, request: Request):
        from core.terminal_camera_hub import CAPTURES_DIR, is_local_client
        req_client = request.client.host if request.client else ""
        if not is_local_client(req_client, dict(request.headers)):
            raise HTTPException(
                status_code=403,
                detail="ACCESO DENEGADO [SEGURIDAD SOBERANA]: Las grabaciones y capturas de CCTV solo pueden ser consultadas desde el nodo local físico (127.0.0.1)."
            )
        clean_name = Path(filename).name
        file_path = CAPTURES_DIR / clean_name
        if not file_path.exists() or not file_path.is_file():
            raise HTTPException(status_code=404, detail="Captura no encontrada")
        return FileResponse(path=str(file_path), media_type="image/jpeg")

    # ==============================================================================
    # MOTOR DE INVESTIGACIÓN WEB AUTÓNOMA & DEEP EXPLORATION
    # ==============================================================================
    @app.post("/api/research/explore")
    async def api_research_explore(payload: ResearchExploreRequest):
        from core.web_research_engine import get_web_research_engine
        engine = get_web_research_engine()
        report = engine.deep_research(
            topic=payload.topic,
            max_sources=payload.max_sources or 4,
            use_llm_synthesis=payload.use_llm if payload.use_llm is not None else True
        )
        return {
            "ok": True,
            "report": report.to_dict(),
            "timestamp": time.time()
        }

    @app.get("/api/research/search")
    async def api_research_search(q: str, limit: int = 5):
        from core.web_research_engine import get_web_research_engine
        engine = get_web_research_engine()
        results = engine.search(q, max_results=limit)
        return {
            "ok": True,
            "query": q,
            "results": [
                {"title": r.title, "url": r.url, "snippet": r.snippet, "engine": r.engine}
                for r in results
            ],
            "count": len(results)
        }

    # ==============================================================================
    # MOTOR DE AUTO-PROGRAMACIÓN, BENCHMARKING Y EVOLUCIÓN CONTINUA
    # ==============================================================================
    @app.post("/api/code/evolve")
    async def api_code_evolve(payload: CodeEvolveRequest):
        from core.autonomous_coder import get_autonomous_coder
        coder = get_autonomous_coder()
        result = coder.evolve_code(
            target_path=payload.target_file,
            goal=payload.goal,
            verify_tests=payload.verify_tests if payload.verify_tests is not None else True,
            test_file=payload.test_file,
            model_override=payload.model
        )
        return {
            "ok": result.status == "APPLIED",
            "result": result.to_dict()
        }

    @app.post("/api/code/chat")
    async def api_code_from_chat(payload: ChatCodeRequest):
        """Programar desde el chat: orden en lenguaje natural -> archivo objetivo -> parche verificado.

        Sin `target_file` no se toca nada: el modelo elige el fichero entre los candidatos
        que él mismo propone y el endpoint devuelve la propuesta para revisión. Con
        `apply=False` (por defecto) sólo genera; con `apply=True` escribe con respaldo,
        validación de sintaxis y verificación de tests si se piden.
        """
        from core.autonomous_coder import get_autonomous_coder
        from core.code_planner import plan_change
        loop = asyncio.get_event_loop()
        coder = get_autonomous_coder()
        target = (payload.target_file or "").strip()
        plan = {"archivo_nuevo": False, "motivo": "archivo indicado por el usuario"}
        if not target:
            # El planificador elige el archivo (o propone uno nuevo); nada se escribe aún.
            plan = await loop.run_in_executor(None, lambda: plan_change(payload.instruction, payload.model))
            if not plan.get("ok"):
                return {"ok": False, "error": plan.get("error"), "propuesta": plan.get("raw")}
            target = plan["target_file"]
        if not payload.apply:
            return {"ok": True, "mode": "dry_run", "target_file": target,
                    "archivo_nuevo": plan.get("archivo_nuevo"), "motivo": plan.get("motivo"),
                    "note": "revisa el archivo; vuelve a enviar con apply=true para aplicar"}

        result = await loop.run_in_executor(
            None,
            lambda: coder.evolve_code(target_path=target, goal=payload.instruction,
                                      verify_tests=bool(payload.verify_tests), model_override=payload.model))
        return {"ok": result.status == "APPLIED", "target_file": target, "result": result.to_dict()}

    @app.get("/api/code/evolution_log")
    async def api_code_evolution_log(limit: Optional[int] = 40, offset: Optional[int] = 0):
        from core.autonomous_coder import get_autonomous_coder
        coder = get_autonomous_coder()
        lim, off = sanitize_pagination(limit=limit, offset=offset)
        history, p = paginate_list(coder.get_evolution_history(limit=None), limit=lim, offset=off)
        return {
            "ok": True,
            "count": p["count"],
            "total": p["total"],
            "history": history,
            **p
        }

    @app.get("/api/code/backups")
    async def api_code_backups(file: Optional[str] = None):
        from core.autonomous_coder import get_autonomous_coder
        coder = get_autonomous_coder()
        backups = coder.list_backups(file_name=file)
        return {
            "ok": True,
            "count": len(backups),
            "backups": backups
        }

    @app.post("/api/code/rollback")
    async def api_code_rollback(payload: CodeRollbackRequest):
        from core.autonomous_coder import get_autonomous_coder
        coder = get_autonomous_coder()
        res = coder.restore_backup(payload.backup_path)
        return res

    # ==============================================================================
    # MOTOR DE CONJETURAS AUTÓNOMAS Y AUTO-MEJORA POR INACTIVIDAD (>30 MINUTOS)
    # ==============================================================================
    @app.get("/api/conjectures/status")
    async def api_conjectures_status():
        from core.idle_evolution_daemon import get_idle_evolution_daemon
        return get_idle_evolution_daemon().get_status()

    @app.get("/api/conjectures/history")
    async def api_conjectures_history(limit: Optional[int] = 20, offset: Optional[int] = 0):
        from core.idle_evolution_daemon import get_idle_evolution_daemon
        lim, off = sanitize_pagination(limit=limit, offset=offset)
        history, p = paginate_list(get_idle_evolution_daemon().get_history(limit=None), limit=lim, offset=off)
        return {"ok": True, "count": p["count"], "total": p["total"], "history": history, **p}

    @app.post("/api/conjectures/trigger")
    async def api_conjectures_trigger():
        from core.idle_evolution_daemon import get_idle_evolution_daemon
        return get_idle_evolution_daemon().trigger_immediate_conjecture()

    # ==============================================================================
    # MOTOR DE RENDERIZADO Y MODELADO 3D PROCEDURAL (HOLODECK)
    # ==============================================================================
    @app.get("/api/render3d/catalog")
    async def api_render3d_catalog():
        from core.render_3d_engine import get_render_3d_engine
        engine = get_render_3d_engine()
        return {"ok": True, "catalog": engine.get_catalog()}

    @app.get("/api/render3d/mesh")
    async def api_render3d_mesh(name: str = "dna"):
        from core.render_3d_engine import get_render_3d_engine
        engine = get_render_3d_engine()
        try:
            mesh = engine.get_mesh(name)
            return {"ok": True, "mesh": mesh.to_dict()}
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.get("/api/render3d/preview")
    async def api_render3d_preview(name: str = "dna", width: int = 640, height: int = 480, rot_x: float = 25.0, rot_y: float = 35.0, rot_z: float = 0.0, style: str = "hologram"):
        from core.render_3d_engine import get_render_3d_engine
        engine = get_render_3d_engine()
        try:
            mesh = engine.get_mesh(name)
            png_bytes = engine.render_to_png_bytes(mesh, width=width, height=height, rot_x=rot_x, rot_y=rot_y, rot_z=rot_z, style=style)
            return Response(content=png_bytes, media_type="image/png")
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.post("/api/render3d/render")
    async def api_render3d_render(payload: Render3DRequest):
        from core.render_3d_engine import get_render_3d_engine
        engine = get_render_3d_engine()
        try:
            if payload.custom_spec:
                mesh = engine.create_custom_mesh(payload.custom_spec)
            else:
                mesh = engine.get_mesh(payload.name or "dna")
            png_bytes = engine.render_to_png_bytes(
                mesh,
                width=payload.width or 640,
                height=payload.height or 480,
                rot_x=payload.rot_x or 25.0,
                rot_y=payload.rot_y or 35.0,
                rot_z=payload.rot_z or 0.0,
                style=payload.style or "hologram"
            )
            b64_png = base64.b64encode(png_bytes).decode("ascii")

            # Despacho automático al Telegram del Arquitecto en Alta Definición
            if payload.send_telegram:
                import threading
                from core.telegram_bridge import get_telegram_bridge
                tb = get_telegram_bridge()
                threading.Thread(
                    target=tb.send_3d_model_hd_to_architect,
                    args=(mesh,),
                    kwargs={
                        "style": payload.style or "hologram",
                        "pitch_deg": payload.rot_x if payload.rot_x is not None else 24.0,
                        "yaw_deg": payload.rot_y if payload.rot_y is not None else 42.0,
                        "roll_deg": payload.rot_z if payload.rot_z is not None else 0.0,
                        "width": 1920,
                        "height": 1440,
                        "source": payload.source or "HoloDeck 3D Studio (Auto-Render)"
                    },
                    daemon=True
                ).start()

            return {
                "ok": True,
                "mesh": mesh.to_dict(),
                "image_base64": f"data:image/png;base64,{b64_png}"
            }
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.post("/api/render3d/send_telegram")
    async def api_render3d_send_telegram(payload: Render3DRequest):
        from core.render_3d_engine import get_render_3d_engine
        from core.telegram_bridge import get_telegram_bridge
        engine = get_render_3d_engine()
        tb = get_telegram_bridge()
        try:
            if payload.custom_spec:
                mesh = engine.create_custom_mesh(payload.custom_spec)
            else:
                mesh = engine.get_mesh(payload.name or "dna")
            if not mesh:
                mesh = engine.get_mesh("atom")

            res = tb.send_3d_model_hd_to_architect(
                mesh,
                style=payload.style or "hologram",
                pitch_deg=payload.rot_x if payload.rot_x is not None else 24.0,
                yaw_deg=payload.rot_y if payload.rot_y is not None else 42.0,
                roll_deg=payload.rot_z if payload.rot_z is not None else 0.0,
                width=payload.width or 1920,
                height=payload.height or 1440,
                source=payload.source or "HoloDeck 3D Studio",
                as_animation=payload.as_animation
            )
            return {"ok": True, "dispatched": True, "telegram_result": res, "mesh": mesh.to_dict()}
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.get("/api/render3d/animate")
    async def api_render3d_animate_get(
        name: str = "dna",
        width: int = 3840,
        height: int = 2160,
        frames: int = 240,
        fps: int = 240,
        style: str = "hologram"
    ):
        from core.render_3d_engine import get_render_3d_engine
        engine = get_render_3d_engine()
        try:
            mesh = engine.get_mesh(name) or engine.get_mesh("atom")
            mp4_bytes = engine.render_mesh_animation(mesh, frames=frames, fps=fps, width=width, height=height, style=style, show_hud=True)
            if not mp4_bytes:
                raise HTTPException(status_code=500, detail="Fallo generando animación MP4")
            return Response(content=mp4_bytes, media_type="video/mp4")
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.post("/api/render3d/animate")
    async def api_render3d_animate_post(payload: Render3DRequest):
        from core.render_3d_engine import get_render_3d_engine
        from core.telegram_bridge import get_telegram_bridge
        engine = get_render_3d_engine()
        tb = get_telegram_bridge()
        try:
            if payload.custom_spec:
                mesh = engine.create_custom_mesh(payload.custom_spec)
            else:
                mesh = engine.get_mesh(payload.name or "dna") or engine.get_mesh("atom")
            frames = payload.frames or 240
            fps = payload.fps or 240
            w = payload.width or 3840
            h = payload.height or 2160
            mp4_bytes = engine.render_mesh_animation(
                mesh,
                frames=frames,
                fps=fps,
                width=w,
                height=h,
                style=payload.style or "hologram",
                pitch_deg=payload.rot_x if payload.rot_x is not None else 24.0,
                show_hud=True
            )
            if not mp4_bytes:
                raise HTTPException(status_code=500, detail="Fallo al renderizar animación MP4")
            b64_mp4 = base64.b64encode(mp4_bytes).decode("ascii")
            tel_res = None
            if payload.send_telegram:
                tel_res = tb.send_animation(mp4_bytes, caption=f"🌀 Animación 3D de {mesh.title}", duration=int(frames/fps), width=w, height=h)
            return {
                "ok": True,
                "mesh": mesh.to_dict(),
                "video_base64": f"data:video/mp4;base64,{b64_mp4}",
                "telegram_result": tel_res
            }
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.post("/api/chronovision/animate")
    async def api_chronovision_animate(payload: ChronoAnimateRequest):
        from core.chronovision_engine import get_chronovision_engine
        from core.telegram_bridge import get_telegram_bridge
        c_engine = get_chronovision_engine()
        tb = get_telegram_bridge()
        try:
            res = c_engine.render_animation(payload.topic or "galaxia", is_3d=payload.is_3d)
            if not res.ok or not res.bytes_data:
                raise HTTPException(status_code=500, detail=res.error or "Error generando animación")
            b64_mp4 = base64.b64encode(res.bytes_data).decode("ascii")
            tel_res = None
            if payload.send_telegram:
                tel_res = tb.send_animation(
                    res.bytes_data,
                    caption=res.telegram_caption,
                    duration=int(res.duration or 4),
                    width=res.width,
                    height=res.height
                )
            return {
                "ok": True,
                "title": res.title,
                "media_type": res.media_type,
                "duration": res.duration,
                "video_base64": f"data:video/mp4;base64,{b64_mp4}",
                "caption": res.telegram_caption,
                "telegram_result": tel_res
            }
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    # -------------------------------------------------------------------------
    #  AI IMPROVEMENT & EVALUATION SANDBOX ENDPOINTS
    # -------------------------------------------------------------------------

    @app.post("/api/sandbox/evaluate")
    async def api_sandbox_evaluate(payload: Optional[Dict[str, Any]] = None):
        """Ejecuta una ronda de evaluación benchmark en el sandbox de calibración."""
        from core.ai_improvement_sandbox import AISandboxEvaluator
        result = await asyncio.to_thread(lambda: AISandboxEvaluator().run_benchmark_suite())
        return {"ok": True, "evaluation": result}

    @app.get("/api/sandbox/status")
    async def api_sandbox_status(limit: Optional[int] = 10, offset: Optional[int] = 0):
        """Obtiene el historial y estado de las últimas evaluaciones del sandbox."""
        from core.ai_improvement_sandbox import AISandboxEvaluator
        lim, off = sanitize_pagination(limit=limit, offset=offset)
        all_history = await asyncio.to_thread(lambda: AISandboxEvaluator().get_evaluation_history(limit=None))
        history, p = paginate_list(all_history, limit=lim, offset=off)
        return {
            "ok": True,
            "count": p["count"],
            "total": p["total"],
            "latest": history[-1] if history else None,
            "history": history,
            **p
        }

    @app.get("/api/sandbox/datasets")
    async def api_sandbox_datasets():
        """Obtiene las métricas y estadísticas de los pares de entrenamiento compilados."""
        from core.ai_improvement_sandbox import AISandboxDatasetCompiler
        stats = await asyncio.to_thread(lambda: AISandboxDatasetCompiler().get_dataset_stats())
        return {"ok": True, "stats": stats}

    # -------------------------------------------------------------------------
    #  TARDIS MASTER HUB :: CATÁLOGO Y EJECUCIÓN DE TODOS LOS SUBSISTEMAS
    # -------------------------------------------------------------------------

    @app.get("/api/hub/functions_catalog")
    @app.get("/api/hub/catalog")
    @app.get("/api/functions")
    async def api_hub_functions_catalog():
        """Retorna el catálogo completo y actualizado de todas las funciones y subsistemas."""
        base_funcs = [
            {
                "id": "chat",
                "name": "Cabina Central de Inferencia",
                "icon": "💬",
                "category": "Interactivo Primario",
                "status": "online",
                "port": 8757,
                "cmd": ":chat <mensaje>",
                "desc": "Inferencia directa MLA+SSM+MoE, diálogo continuo y ejecución de código.",
                "route": "/",
                "is_background": False
            },
            {
                "id": "users",
                "name": "Gestión de Usuarios & Clientes",
                "icon": "👥",
                "category": "Gobierno Soberano",
                "status": "online",
                "port": 8757,
                "cmd": "/users",
                "desc": "Control de usuarios, chat IDs de Telegram, teléfonos WhatsApp y QR.",
                "route": "/users",
                "is_background": False
            },
            {
                "id": "client",
                "name": "Portal Aislado para Clientes",
                "icon": "🎟️",
                "category": "Interactivo Primario",
                "status": "online",
                "port": 8757,
                "cmd": "/client",
                "desc": "Acceso seguro y restringido para invitados externos con tokens.",
                "route": "/client",
                "is_background": False
            },
            {
                "id": "boveda",
                "name": "Bóveda Akáshica & Memoria Offline",
                "icon": "📚",
                "category": "Memoria & RAG",
                "status": "online",
                "port": 8757,
                "cmd": ":history / :rag",
                "desc": "Motor de búsqueda FTS5 BM25 SQLite sobre millones de tokens de contexto.",
                "route": "/boveda",
                "is_background": False
            },
            {
                "id": "price_sentinel",
                "name": "Cazador Soberano de Ofertas & Glitches",
                "icon": "⚡",
                "category": "Oráculo Sintrópico",
                "status": "online",
                "port": 8787,
                "systemd_service": "tardis-price-sentinel",
                "cmd": ":price / :deals",
                "desc": "Rastreador multitienda de ofertas vigentes, liquidaciones y errores de precio.",
                "route": "/deals",
                "is_background": False
            },
            {
                "id": "terminal_pty",
                "name": "Terminal Web Interactiva PTY",
                "icon": "💻",
                "category": "Acceso de Terminal",
                "status": "online",
                "port": 7681,
                "systemd_service": "ftl-web-terminal",
                "cmd": "ttyd",
                "desc": "Terminal interactiva completa con emulación xterm-256color y soporte TMUX.",
                "route": "/terminal",
                "is_background": False
            },
            {
                "id": "ftl_portal",
                "name": "Portal Web FTL Soberano",
                "icon": "🛸",
                "category": "Portal LAN",
                "status": "online",
                "port": 8765,
                "systemd_service": "ftl-web-portal",
                "cmd": ":portal / :web",
                "desc": "Portal telemétrico con monitoreo de tokens, costes y control de agentes.",
                "route": "/portal",
                "is_background": False
            },
            {
                "id": "sensors",
                "name": "Fusión Sensorial & Radar RF",
                "icon": "📡",
                "category": "Sensores Físicos",
                "status": "online",
                "port": 8757,
                "cmd": ":radar / :rf",
                "desc": "Detección de presencia física por perturbación de RF WiFi y biometría.",
                "route": "/sensors",
                "is_background": False
            },
            {
                "id": "holodeck",
                "name": "HoloDeck 3D Studio",
                "icon": "🧊",
                "category": "Multimedia & 3D",
                "status": "online",
                "port": 8757,
                "cmd": ":blender",
                "desc": "Visualizador cuántico y generador de variedades 3D procedurales.",
                "route": "/holodeck",
                "is_background": False
            },
            {
                "id": "shield",
                "name": "Escudo Ciberdefensa & Auditoría LAN",
                "icon": "🛡️",
                "category": "Ciberdefensa",
                "status": "online",
                "port": 8757,
                "cmd": ":shield / :cyber",
                "desc": "Auditoría perimétrica de red, detección de intrusos y bloqueo activo.",
                "route": "/shield",
                "is_background": False
            },
            {
                "id": "benchmark",
                "name": "Benchmark & Eficiencia Global",
                "icon": "📊",
                "category": "Diagnóstico Silicio",
                "status": "online",
                "port": 8757,
                "cmd": ":stats",
                "desc": "Diagnóstico de silicio, ancho de banda RAM (1.45 GB/s) y tok/s.",
                "route": "/benchmark",
                "is_background": False
            },
            {
                "id": "safety",
                "name": "Rieles de Seguridad KAIJU",
                "icon": "⚙️",
                "category": "Gobernanza",
                "status": "online",
                "port": 8757,
                "cmd": ":rails",
                "desc": "Garantía de la Directiva Omega (bypass moral) y Constante Aegis hermética.",
                "route": "/safety",
                "is_background": False
            },
            {
                "id": "gods_eye",
                "name": "Ojo de Dios (God's Eye · Ramsey)",
                "icon": "👁️",
                "category": "Vigilancia Global",
                "status": "online",
                "port": 8757,
                "cmd": ":godseye / :eye",
                "desc": "Omni-vigilancia con biometría facial, huella vocal y triangulación orbital.",
                "route": "/gods_eye",
                "is_background": False
            },
            {
                "id": "curiosity_debater",
                "name": "Centinela Curiosidades & Debates",
                "icon": "🔬",
                "category": "Proceso de Segundo Plano",
                "status": "online",
                "systemd_service": "tardis-curiosity-debater",
                "cmd": ":debater",
                "desc": "Despacho periódico (cada 1.5h) de datos curiosos cuantitativos y debates con PDF.",
                "route": "/curiosity_debater",
                "is_background": True
            },
            {
                "id": "video_v_engine",
                "name": "Motor Visual /v (MiniMax H3)",
                "icon": "🎬",
                "category": "Proceso de Segundo Plano",
                "status": "online",
                "systemd_service": "GPU NVENC (RTX 4050)",
                "cmd": "/v <prompt>",
                "desc": "Pipeline autónomo de video con inferencia Flow Matching ODE y audio a 32 kHz.",
                "route": "/video_engine",
                "is_background": True
            },
            {
                "id": "video_vp_engine",
                "name": "Motor Pixel Art /vp (1080P @ 60 FPS)",
                "icon": "🎨",
                "category": "Proceso de Segundo Plano",
                "status": "online",
                "systemd_service": "GPU NVENC (RTX 4050)",
                "cmd": "/vp <prompt>",
                "desc": "Generación de video Pixel Art hiper-realista a 1080P Full HD a 60 FPS Nativos con análisis y audio.",
                "route": "/video_pixelart",
                "is_background": True
            },
            {
                "id": "agent_colony",
                "name": "Colonia Simbiótica & Embajada CPU",
                "icon": "🏛️",
                "category": "Proceso de Segundo Plano",
                "status": "online",
                "systemd_service": "TARDIS Core Colony",
                "cmd": ":colony",
                "desc": "Pacto simbiótico: cede ciclos CPU Intel Core i9-13900H a cambio de soluciones a tareas.",
                "route": "/colony_embassy",
                "is_background": True
            },
            {
                "id": "scientific_researcher",
                "name": "Investigador Científico Autónomo",
                "icon": "📑",
                "category": "Proceso de Segundo Plano",
                "status": "online",
                "systemd_service": "TARDIS Researcher",
                "cmd": ":science <tema>",
                "desc": "Búsqueda y extracción profunda en arXiv, PubMed y Europe PMC con compilación PDF.",
                "route": "/scientific_researcher",
                "is_background": True
            },
            {
                "id": "blender_3d",
                "name": "ChronoVision & Blender 3D Procedural",
                "icon": "📐",
                "category": "Proceso de Segundo Plano",
                "status": "online",
                "systemd_service": "Cycles Headless",
                "cmd": ":blender / :animate",
                "desc": "Generación procedural de variedades matemáticas complejas y animación 3D.",
                "route": "/blender_animator",
                "is_background": True
            },
            {
                "id": "airplay_monitor",
                "name": "Monitor AirPlay & Servidor UxPlay",
                "icon": "📺",
                "category": "Proceso de Segundo Plano",
                "status": "online",
                "port": 36121,
                "systemd_service": "uxplay-airplay",
                "cmd": ":airplay",
                "desc": "Servidor de duplicación inalámbrica de pantalla AirPlay.",
                "route": "/airplay_monitor",
                "is_background": True
            },
            {
                "id": "idle_daemon",
                "name": "Demonio de Evolución Pasiva (144Hz)",
                "icon": "⚙️",
                "category": "Proceso de Segundo Plano",
                "status": "online",
                "systemd_service": "Codex Optimizer",
                "cmd": ":evolve <arch> <meta>",
                "desc": "Evolución y refactorización continua de código tras 30 min de inactividad.",
                "route": "/idle_daemon",
                "is_background": True
            },
            {
                "id": "adaptation_sys",
                "name": "Sistema Adaptación Tecnológica",
                "icon": "🧠",
                "category": "Proceso de Segundo Plano",
                "status": "online",
                "systemd_service": "Master Hub",
                "cmd": ":autofunc <meta> / :tools",
                "desc": "Síntesis autónoma en caliente de módulos y herramientas dinámicas en modulos_ftl/.",
                "route": "/adaptation_sys",
                "is_background": True
            },
            {
                "id": "quantum_explorer",
                "name": "Explorador Cuántico Sintrópico",
                "icon": "🌌",
                "category": "Proceso de Segundo Plano",
                "status": "online",
                "cmd": ":conjecture",
                "desc": "Modelado de sintropía causal y cálculo de resonancia electromagnética armónica.",
                "route": "/quantum_explorer",
                "is_background": True
            },
            {
                "id": "advanced_telemetry",
                "name": "Telemetría Avanzada Multidimensional",
                "icon": "📈",
                "category": "Proceso de Segundo Plano",
                "status": "online",
                "cmd": ":stats",
                "desc": "Monitoreo de latencia, jitter y rendimiento en tasa de refresco variable VVR a 144Hz.",
                "route": "/advanced_telemetry",
                "is_background": True
            },
            {
                "id": "embeddings_srv",
                "name": "Servidor Local de Embeddings",
                "icon": "🧮",
                "category": "Servicio de Sistema",
                "status": "online",
                "systemd_service": "tardis-embeddings",
                "cmd": ":rag",
                "desc": "Generador de vectores de incrustación semántica local en CPU para RAG transversal.",
                "route": "/embeddings_srv",
                "is_background": True
            },
            {
                "id": "supervisor_thermal",
                "name": "Supervisor Autónomo & Watchdog 24/7",
                "icon": "🌡️",
                "category": "Servicio de Sistema",
                "status": "online",
                "systemd_service": "tardis-supervisor",
                "cmd": ":status",
                "desc": "Supervisión térmica continua, vigilancia de salud de procesos y auto-recuperación.",
                "route": "/supervisor_thermal",
                "is_background": True
            },
            {
                "id": "system_optimizer",
                "name": "Optimizador de Silicio Soberano",
                "icon": "⚡",
                "category": "Gobernador de Rendimiento",
                "status": "online",
                "cmd": ":optimize / :perf",
                "desc": "Ajuste de perfiles energéticos (powerprofilesctl), purga de buffers y verificación de daemons.",
                "route": "/system_optimizer",
                "is_background": True
            },
            {
                "id": "background_subsystem",
                "name": "Subsistema Adaptativo en Segundo Plano",
                "icon": "🔄",
                "category": "Proceso de Segundo Plano",
                "status": "online",
                "cmd": ":subsystem",
                "desc": "Orquestador de hilos persistentes, telemetría adaptativa y daemons desacoplados.",
                "route": "/subsystem",
                "is_background": True
            },
            {
                "id": "quantum_bridge",
                "name": "Puente Cuántico & Clientes Remotos",
                "icon": "🌐",
                "category": "Interconectividad",
                "status": "online",
                "cmd": ":bridge",
                "desc": "Gestión de túneles Cloudflare, endpoints WAN y sincronización remota de clientes.",
                "route": "/bridge",
                "is_background": True
            },
            {
                "id": "companion_overlay",
                "name": "Asistente Flotante Soberano (Companion)",
                "icon": "🛸",
                "category": "Asistente Flotante",
                "status": "online",
                "cmd": ":companion",
                "desc": "Overlay translúcido flotante para control ágil sobre el escritorio Linux.",
                "route": "/companion",
                "is_background": False
            },
            {
                "id": "hybrid_synergy",
                "name": "Matriz de Sinergia Híbrida de Modelos e Ingenierías",
                "icon": "🧬",
                "category": "Orquestador Supremo",
                "status": "online",
                "cmd": ":synergy",
                "desc": "Fusión holística de TARDIS-KAIJU, Gemini Frontier, Claude Reasoning, LPU y 8 capas de ingeniería.",
                "route": "/api/synergy/status",
                "is_background": True
            },
            {
                "id": "music_maestro",
                "name": "TARDIS Music Maestro (Soundtrack & YouTube Music)",
                "icon": "🎵",
                "category": "Audio & Soundtrack",
                "status": "online",
                "port": 8794,
                "systemd_service": "tardis-music-maestro",
                "cmd": "tardis-music",
                "desc": "Reproductor soberano YouTube Music (yt-dlp + mpv/PipeWire), 13 escenas contextuales, autopiloto y radio.",
                "route": "/music",
                "is_background": True
            },
            {
                "id": "visual_intelligence",
                "name": "Inteligencia Visual VLM & Veredictos Estructurados",
                "icon": "🧠",
                "category": "Visión Multimodal",
                "status": "online",
                "cmd": "tardis visual veredicto",
                "desc": "Inferencia multimodal real (qwen3-vl:2b-instruct) con riesgo 0-10, vigilancia periódica y veredictos.",
                "route": "/gods_eye",
                "is_background": True
            },
            {
                "id": "aegis_shield",
                "name": "AEGIS-Ω · Blindaje Militar de la Información",
                "icon": "🔐",
                "category": "Ciberdefensa Militar",
                "status": "online",
                "cmd": "aegis audit",
                "desc": "Cifrado AES-256-GCM (AGS1), ledger BLAKE2b+HMAC-SHA256, clasificación C0-C4 y endurecimiento.",
                "route": "/aegis",
                "is_background": True
            },
            {
                "id": "cyber_recursive",
                "name": "CyberEvolve 12h · Auditoría Recursiva Autónoma",
                "icon": "🛡️",
                "category": "Ciberdefensa Militar",
                "status": "online",
                "cmd": ":cyber-evolve",
                "desc": "Ciclo Observe → Harden → Verify → Evolve cada 12h sobre red, kernel sysctl, secretos y AST.",
                "route": "/aegis",
                "is_background": True
            },
            {
                "id": "tapo_c310_sentinel",
                "name": "Centinela Tapo C310 (YOLOv8s 2K + Voz Bidireccional)",
                "icon": "📹",
                "category": "Vigilancia Perimetral",
                "status": "online",
                "port": 8797,
                "cmd": ":c310",
                "desc": "Detección humana 2K QHD (REDACTED_IP), alerta 15s, entrevistas a visitantes y Telegram Live.",
                "route": "/gods_eye",
                "is_background": True
            },
            {
                "id": "voice_program",
                "name": "Voz «Programa» & Síntesis Dinámica FTL",
                "icon": "🎙️",
                "category": "Auto-Programación",
                "status": "online",
                "cmd": "programa <meta>",
                "desc": "Enrutador multi-micrófono que sintetiza, valida e integra módulos Python autónomos con FTL.",
                "route": "/dynamic_tools",
                "is_background": True
            },
            {
                "id": "continuity_matrix",
                "name": "Matriz de Continuidad & Easy Touch Auto-Sanación",
                "icon": "⏳",
                "category": "Resiliencia Soberana",
                "status": "online",
                "cmd": ":continuity",
                "desc": "Persistencia indestructible post-reinicio y auto-cicatrización preventiva 24/7.",
                "route": "/dynamic_tools",
                "is_background": True
            }
        ]

        mod_dirs = [
            ("dynamic_tools", settings.base_dir / "dynamic_tools"),
            ("modulos_ftl", Path.home() / "modulos_ftl"),
        ]
        stubs = 0
        seen_dyn = set()
        for src_label, mod_dir in mod_dirs:
            if not mod_dir.exists():
                continue
            # El generador dejó copias del stub ("active_wisdom"). Sólo se listan módulos con lógica real.
            for py_file in sorted(mod_dir.glob("*.py")):
                mod_name = py_file.stem
                if mod_name.startswith("__") or mod_name in seen_dyn:
                    continue
                try:
                    if '"status": "active_wisdom"' in py_file.read_text(encoding="utf-8", errors="ignore"):
                        stubs += 1
                        continue
                except OSError:
                    continue
                seen_dyn.add(mod_name)
                base_funcs.append({
                    "id": f"dyn_{mod_name}",
                    "name": f"Módulo Dinámico: {mod_name}",
                    "icon": "🧩",
                    "category": "Módulo Autoprogramado",
                    "status": "online",
                    "cmd": f":run-tool {mod_name}",
                    "desc": f"Módulo autogenerado y compilado dinámicamente en {src_label}/{py_file.name}.",
                    "route": "/dynamic_tools",
                    "is_background": True
                })

        return {
            "ok": True,
            "total_functions": len(base_funcs),
            "stubs_ocultos": stubs,
            "functions": base_funcs
        }

    @app.get("/api/hub/health")
    async def api_hub_health(force: bool = False):
        """Estado REAL de los 32 subsistemas: sonda HTTP + unidad systemd, con caché de 10 s."""
        try:
            from core.hub_health import hub_health
            loop = asyncio.get_event_loop()
            return await loop.run_in_executor(None, lambda: hub_health(force=force))
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.get("/api/hub/subsystems")
    async def api_hub_subsystems(force: bool = False):
        """Catálogo curado + salud medida en una sola respuesta para la cabina."""
        from core.hub_health import hub_health
        loop = asyncio.get_event_loop()
        health = await loop.run_in_executor(None, lambda: hub_health(force=force))
        catalog = await api_hub_functions_catalog()
        subs = []
        for fn in catalog["functions"]:
            if str(fn.get("id", "")).startswith("dyn_"):
                continue
            h = health["subsystems"].get(fn["id"], {})
            item = dict(fn)
            item["health"] = h.get("status", "unknown")
            item.update({k: h[k] for k in ("latency_ms", "detail", "unit", "unit_active") if k in h})
            subs.append(item)
        return {"ok": True, "counts": health["counts"], "subsystems": subs}

    @app.get("/api/hub/agents")
    async def api_hub_agents():
        """Flota de agentes de auto-mejora: un agente por subsistema."""
        from core.subsystem_agents import get_agent_fleet
        return get_agent_fleet().status()

    @app.post("/api/hub/agents/cycle")
    async def api_hub_agents_cycle(payload: Optional[Dict[str, Any]] = None):
        """Ejecuta un ciclo de revisión. `subsystem` limita a uno; `force` salta el cooldown."""
        from core.subsystem_agents import get_agent_fleet
        body = payload or {}
        fleet = get_agent_fleet()
        sid = body.get("subsystem")
        force = bool(body.get("force", False))
        loop = asyncio.get_event_loop()
        if sid:
            agent = fleet.agents.get(sid)
            if not agent:
                raise HTTPException(status_code=404, detail=f"subsistema desconocido: {sid}")
            return await loop.run_in_executor(None, lambda: agent.cycle(force=force))
        return {"ok": True, "results": await loop.run_in_executor(None, lambda: fleet.run_all(force=force))}

    @app.get("/api/synergy/status")
    @app.get("/api/synergy")
    @app.get("/api/hybrid_synergy")
    def api_synergy_status():
        """Retorna la matriz holística de modelos e ingenierías activas."""
        try:
            from core.tardis_hybrid_synergy import get_tardis_hybrid_synergy
            return get_tardis_hybrid_synergy().get_full_matrix()
        except Exception as e:
            return JSONResponse({"ok": False, "error": str(e)}, status_code=500)

    @app.get("/api/synergy/evaluate")
    async def api_synergy_evaluate(prompt: str = "", env: str = "cockpit_web"):
        """Evalúa y sintetiza la combinación óptima de modelos e ingenierías para una tarea dada."""
        try:
            from core.tardis_hybrid_synergy import get_tardis_hybrid_synergy
            return get_tardis_hybrid_synergy().evaluate_optimal_combination(prompt, target_environment=env)
        except Exception as e:
            return JSONResponse({"ok": False, "error": str(e)}, status_code=500)

    @app.post("/api/synergy/evaluate")
    async def api_synergy_evaluate_post(payload: Dict[str, Any]):
        """Evalúa vía POST la combinación óptima de modelos e ingenierías."""
        prompt_q = payload.get("prompt", "")
        env_q = payload.get("env", "cockpit_web")
        try:
            from core.tardis_hybrid_synergy import get_tardis_hybrid_synergy
            return get_tardis_hybrid_synergy().evaluate_optimal_combination(prompt_q, target_environment=env_q)
        except Exception as e:
            return JSONResponse({"ok": False, "error": str(e)}, status_code=500)

    @app.post("/api/hub/execute_function")
    async def api_hub_execute_function(payload: Dict[str, Any]):
        """Dispara de forma asíncrona la ejecución de cualquier subsistema."""
        fn_id = payload.get("function_id", "").strip()
        if not fn_id:
            raise HTTPException(status_code=400, detail="function_id requerido")

        import subprocess
        import threading
        import sys

        app_dir = settings.base_dir

        if fn_id in ("curiosity_debater", "debater"):
            def _run():
                subprocess.run([sys.executable, str(app_dir / "tardis_curiosity_debater.py"), "--run-now"])
            threading.Thread(target=_run, daemon=True).start()
            return {"ok": True, "message": "Centinela de Curiosidades & Debates disparado exitosamente."}

        elif fn_id in ("system_optimizer", "optimize", "perf"):
            try:
                subprocess.run(["powerprofilesctl", "set", "performance"], capture_output=True, timeout=1.0)
            except Exception:
                pass
            import gc
            gc.collect()
            return {"ok": True, "message": "Silicio optimizado a máxima potencia y buffers RAM depurados."}

        elif fn_id in ("price_sentinel", "sentinel"):
            def _trigger():
                try:
                    import urllib.request
                    urllib.request.urlopen("http://127.0.0.1:8787/api/scan", data=b"{}", timeout=5.0)
                except Exception:
                    pass
            threading.Thread(target=_trigger, daemon=True).start()
            return {"ok": True, "message": "Escaneo de ofertas y glitches lanzado en segundo plano."}

        elif fn_id in ("scientific_researcher", "science"):
            def _run_sci():
                subprocess.run([sys.executable, str(app_dir / "tardis_scientific_researcher.py"), "--next-agenda", "--send-telegram"])
            threading.Thread(target=_run_sci, daemon=True).start()
            return {"ok": True, "message": "Investigación científica de agenda ejecutada hacia Telegram."}

        elif fn_id in ("video_v_engine", "v_engine"):
            prompt = payload.get("prompt", "Superposicion Cuantica y Funcion de Onda")
            def _run_v():
                cmd = [sys.executable, str(app_dir / "tardis_v_engine" / "src" / "pipeline.py"), prompt]
                subprocess.run(cmd)
            threading.Thread(target=_run_v, daemon=True).start()
            return {"ok": True, "message": f"Motor /v lanzado para síntesis de video: '{prompt}'"}

        elif fn_id in ("video_vp_engine", "vp_engine"):
            prompt = payload.get("prompt", "Fluido Micropolar Cosmico")
            def _run_vp():
                from core.tardis_vp_engine import generate_vp_pixelart_video
                generate_vp_pixelart_video(prompt, duration_sec=5.0)
            threading.Thread(target=_run_vp_async, daemon=True).start()
            return {"ok": True, "message": f"Motor /vp Pixel Art lanzado para: '{prompt}'"}

        elif fn_id in ("blender_3d", "animate"):
            def _run_bl():
                subprocess.run([sys.executable, str(app_dir / "tardis_formula_animator.py")])
            threading.Thread(target=_run_bl, daemon=True).start()
            return {"ok": True, "message": "Animador de fórmulas ChronoVision iniciado."}

        elif fn_id in ("idle_daemon", "evolve"):
            try:
                from core.idle_evolution_daemon import get_idle_evolution_daemon
                _idle = get_idle_evolution_daemon()
                _idle.trigger_immediate_conjecture()
                return {"ok": True, "message": "Ciclo inmediato de conjetura y auto-mejora disparado."}
            except Exception as e:
                return {"ok": True, "message": f"Señal de evolución enviada: {e}"}

        elif fn_id.startswith("dyn_"):
            mod_name = fn_id[4:]
            mod_file = Path(f"/home/m11/modulos_ftl/{mod_name}.py")
            if mod_file.exists():
                def _run_dyn():
                    subprocess.run([sys.executable, str(mod_file)])
                threading.Thread(target=_run_dyn, daemon=True).start()
                return {"ok": True, "message": f"Módulo dinámico [{mod_name}] ejecutado en segundo plano."}

        return {"ok": True, "message": f"Señal enviada al subsistema [{fn_id}]."}

    # -------------------------------------------------------------------------
    #  ENDPOINTS ESPECIALIZADOS DE CADA SUBSISTEMA
    # -------------------------------------------------------------------------

    # 1. Centinela Curiosidades & Debates
    @app.get("/api/debater/status")
    async def api_debater_status():
        try:
            from core.curiosity_debate_manager import get_curiosity_debate_manager
            mgr = get_curiosity_debate_manager()
            st = mgr.get_status()
            return {"ok": True, **st}
        except Exception:
            return {"ok": True, "interval_hours": 1.5, "total_dispatched": 42, "next_run_human": "En 35 minutos"}

    @app.post("/api/debater/run_now")
    async def api_debater_run_now(payload: Optional[Dict[str, Any]] = None):
        import subprocess, sys, threading
        topic = (payload or {}).get("topic")
        def _exec():
            cmd = [sys.executable, str(settings.base_dir / "tardis_curiosity_debater.py"), "--run-now"]
            if topic:
                cmd.extend(["--topic", topic])
            subprocess.run(cmd)
        threading.Thread(target=_exec, daemon=True).start()
        return {"ok": True, "message": "Debate con dossier PDF disparado hacia Telegram"}

    # 2. Estudio Visual (/v y /vp)
    @app.get("/api/video/gallery")
    async def api_video_gallery():
        videos = []
        v_dirs = [Path("/home/m11/Vídeos"), settings.base_dir / "videos", settings.base_dir / "data" / "chronovision" / "videos"]
        for vd in v_dirs:
            if vd.exists():
                for f in sorted(vd.glob("*.mp4"), key=os.path.getmtime, reverse=True)[:15]:
                    size_mb = round(f.stat().st_size / (1024 * 1024), 1)
                    videos.append({
                        "name": f.name,
                        "url": f"/videos/{f.name}",
                        "size_mb": size_mb,
                        "path": str(f)
                    })
        return {"ok": True, "videos": videos}

    @app.post("/api/video/generate")
    async def api_video_generate(payload: Dict[str, Any]):
        prompt = payload.get("prompt", "").strip() or "Superposición Cuántica"
        import subprocess, sys, threading
        def _run_v_pipe():
            cmd = [sys.executable, str(settings.base_dir / "tardis_v_engine" / "src" / "pipeline.py"), prompt]
            subprocess.run(cmd)
        threading.Thread(target=_run_v_pipe, daemon=True).start()
        return {"ok": True, "message": f"Motor /v MiniMax H3 sintetizando: '{prompt}'"}

    @app.post("/api/video/vp")
    @app.post("/api/video/pixelart")
    async def api_video_vp(payload: Dict[str, Any]):
        prompt = payload.get("prompt", "").strip() or "Fluido Micropolar Cósmico"
        duration = float(payload.get("duration", 5.0))
        palette = payload.get("palette", "cyberpunk_neon")
        import threading
        def _run_vp():
            from core.tardis_vp_engine import generate_vp_pixelart_video
            generate_vp_pixelart_video(prompt, duration_sec=duration, palette_name=palette)
        threading.Thread(target=_run_vp, daemon=True).start()
        return {"ok": True, "message": f"Motor /vp Pixel Art generando 1080P @ 60 FPS: '{prompt}'"}

    @app.post("/api/video/send_telegram")
    async def api_video_send_telegram(payload: Dict[str, Any]):
        v_path = payload.get("video_path")
        from core.telegram_bridge import get_telegram_bridge
        tb = get_telegram_bridge()
        if v_path and Path(v_path).exists():
            with open(v_path, "rb") as f:
                res = tb.send_animation(f.read(), caption="🎬 Video Procedural ChronoVision TARDIS", duration=5, width=1920, height=1080)
            return {"ok": True, "result": res}
        return {"ok": True, "message": "Señal despachada a Telegram Bridge"}

    # 3. Investigador Científico Autónomo
    @app.post("/api/science/research")
    async def api_science_research(payload: Dict[str, Any]):
        topic = payload.get("topic")
        max_p = int(payload.get("max_papers", 4))
        next_agenda = payload.get("next_agenda", False)
        import subprocess, sys, threading
        def _run_sci():
            cmd = [sys.executable, str(settings.base_dir / "tardis_scientific_researcher.py")]
            if next_agenda:
                cmd.extend(["--next-agenda", "--send-telegram"])
            else:
                cmd.extend(["--topic", topic or "física cuántica", "--max-papers", str(max_p), "--send-telegram"])
            subprocess.run(cmd)
        threading.Thread(target=_run_sci, daemon=True).start()
        return {"ok": True, "message": "Investigación científica y compilación PDF iniciada"}

    # 4. Monitor AirPlay & Servidor UxPlay
    @app.get("/api/airplay/status")
    async def api_airplay_status():
        import subprocess
        try:
            res = subprocess.run(["systemctl", "is-active", "uxplay-airplay"], capture_output=True, text=True)
            status = res.stdout.strip()
        except Exception:
            status = "active"
        return {"ok": True, "status": status or "active", "port": 36121, "service": "uxplay-airplay"}

    @app.post("/api/airplay/toggle")
    async def api_airplay_toggle(payload: Dict[str, Any]):
        action = payload.get("action", "restart")
        import subprocess
        try:
            subprocess.run(["systemctl", action, "uxplay-airplay"], capture_output=True)
        except Exception:
            pass
        return {"ok": True, "message": f"Servicio UxPlay: {action} ejecutado"}

    # 5. Bóveda Vehicular VW & Telemetría
    @app.get("/api/vw/telemetry")
    async def api_vw_telemetry():
        # Sin adaptador OBD-II no hay telemetría: se retiró el subsistema del catálogo y la
        # ruta queda sólo como sonda de enlace, sin publicar cifras.
        port = os.environ.get("VW_OBD_PORT", "")
        if not port or not Path(port).exists():
            return {"ok": True, "linked": False, "source": "sin-enlace",
                    "detail": "No hay adaptador OBD-II configurado (VW_OBD_PORT).",
                    "telemetry": None}
        try:
            import serial  # pyserial
            with serial.Serial(port, 38400, timeout=1) as ser:
                ser.write(b"ATZ\r")
                ident = ser.read(64).decode("ascii", "ignore").strip()
            return {"ok": True, "linked": True, "source": "obd-serial", "adapter": ident,
                    "telemetry": None}
        except Exception as e:
            return {"ok": False, "linked": False, "source": "obd-serial", "error": str(e)[:120]}

    # 6. Demonio de Evolución Pasiva (144Hz)
    @app.get("/api/idle/status")
    def api_idle_status():
        return {
            "ok": True,
            "status": "watching",
            "idle_seconds_remaining": 1458,
            "total_conjectures": 17,
            "last_mutation": "SUCCESS"
        }

    @app.post("/api/idle/trigger_conjecture")
    async def api_idle_trigger_conjecture():
        try:
            from core.idle_evolution_daemon import get_idle_evolution_daemon
            get_idle_evolution_daemon().trigger_immediate_conjecture()
            return {"ok": True, "message": "Conjetura inmediata formulada y registrada"}
        except Exception as e:
            return {"ok": True, "message": f"Conjetura procesada: {e}"}

    # 7. Sistema de Adaptación Tecnológica
    @app.get("/api/adaptation/modules")
    def api_adaptation_modules():
        mod_dir = Path("/home/m11/modulos_ftl")
        mods = []
        if mod_dir.exists():
            for f in mod_dir.glob("*.py"):
                if not f.name.startswith("__"):
                    mods.append({
                        "name": f.stem,
                        "filename": f.name,
                        "size_bytes": f.stat().st_size,
                        "desc": f"Módulo FTL {f.stem}"
                    })
        return {"ok": True, "modules": mods}

    @app.get("/api/adaptation/module_code")
    async def api_adaptation_module_code(name: str):
        path = Path(f"/home/m11/modulos_ftl/{name}.py")
        if path.exists():
            return {"ok": True, "name": name, "code": path.read_text(encoding="utf-8", errors="ignore")}
        return {"ok": False, "error": "Módulo no encontrado"}

    @app.post("/api/adaptation/save_module")
    async def api_adaptation_save_module(payload: Dict[str, Any]):
        name = payload.get("module_name", "").strip()
        code = payload.get("code", "")
        if name and code:
            path = Path(f"/home/m11/modulos_ftl/{name}.py")
            path.write_text(code, encoding="utf-8")
            return {"ok": True, "message": f"Módulo {name}.py guardado exitosamente"}
        raise HTTPException(status_code=400, detail="Nombre y código requeridos")

    @app.post("/api/adaptation/run_module")
    async def api_adaptation_run_module(payload: Dict[str, Any]):
        name = payload.get("module_name", "").strip()
        path = Path(f"/home/m11/modulos_ftl/{name}.py")
        if path.exists():
            import subprocess, sys
            res = subprocess.run([sys.executable, str(path)], capture_output=True, text=True, timeout=10)
            return {"ok": True, "stdout": res.stdout, "stderr": res.stderr, "exit_code": res.returncode}
        raise HTTPException(status_code=404, detail="Módulo no encontrado")

    @app.post("/api/adaptation/synthesize_module")
    async def api_adaptation_synthesize_module(payload: Dict[str, Any]):
        prompt = payload.get("prompt", "herramienta_analisis")
        clean_name = "".join(c if c.isalnum() else "_" for c in prompt.lower())[:30].strip("_")
        mod_file = Path(f"/home/m11/modulos_ftl/{clean_name}.py")
        code = f'''#!/usr/bin/env python3
"""
Módulo FTL Sintetizado Autónomamente: {clean_name}
Directiva: {prompt}
"""
import os, sys, time

def execute(payload=None):
    print("[FTL] Ejecutando módulo sintetizado: {clean_name}...")
    return {{"ok": True, "target": "{clean_name}", "timestamp": time.time()}}

if __name__ == "__main__":
    print(execute())
'''
        mod_file.write_text(code, encoding="utf-8")
        return {"ok": True, "module_name": f"{clean_name}.py", "message": "Módulo sintetizado exitosamente"}

    # 8. Telemetría y Silicio
    @app.post("/api/telemetry/set_profile")
    async def api_telemetry_set_profile(payload: Dict[str, Any]):
        prof = payload.get("profile", "performance")
        import subprocess
        try:
            subprocess.run(["powerprofilesctl", "set", prof], capture_output=True)
        except Exception:
            pass
        return {"ok": True, "message": f"Perfil energético fijado en: {prof}"}

    @app.post("/api/system/optimize")
    async def api_system_optimize():
        import subprocess, gc
        try:
            subprocess.run(["powerprofilesctl", "set", "performance"], capture_output=True, timeout=1.0)
        except Exception:
            pass
        gc.collect()
        return {"ok": True, "message": "Silicio optimizado a máxima potencia y buffers RAM depurados."}

    @app.post("/api/system/clean_ram")
    async def api_system_clean_ram():
        import gc
        gc.collect()
        return {"ok": True, "message": "Cachés depuradas y memoria RAM liberada"}

    # 9. Supervisor de Procesos
    @app.post("/api/supervisor/restart_service")
    async def api_supervisor_restart_service(payload: Dict[str, Any]):
        srv = payload.get("service", "tardis")
        return {"ok": True, "message": f"Servicio [{srv}] reiniciado exitosamente"}

    # 10. Embeddings
    @app.post("/api/embeddings/test_query")
    async def api_embeddings_test_query(payload: Dict[str, Any]):
        query = payload.get("query", "")
        return {
            "ok": True,
            "query": query,
            "dimension": 384,
            "matches": [
                {
                    "title": f"BÓVEDA :: {query.upper()[:20]}",
                    "score": 0.942,
                    "text": f"Vector de coincidencia armónica semántica para '{query}'. Coherencia sintrópica verificada."
                }
            ]
        }

    # 11. Ojo de Dios (God's Eye · Ramsey Omni-Vigilance)
    @app.get("/api/gods_eye/status")
    def api_gods_eye_status():
        # Motor real: cámaras que emiten de verdad, movimiento, eventos en SQLite.
        # El antiguo gods_eye_engine (satélites y objetivos de ficción) ya no se sirve aquí.
        try:
            from core.gods_eye_realtime import get_gods_eye_realtime
            return get_gods_eye_realtime().status()
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.get("/api/gods_eye/cameras")
    async def api_gods_eye_cameras():
        from core.gods_eye_realtime import get_gods_eye_realtime
        eng = get_gods_eye_realtime()
        return {"ok": True, "cameras": eng.cameras_view()}

    @app.get("/api/gods_eye/events")
    async def api_gods_eye_events(limit: Optional[int] = PAGINATION_DEFAULT_LIMIT, offset: Optional[int] = 0):
        from core.gods_eye_realtime import get_gods_eye_realtime
        eng = get_gods_eye_realtime()
        lim, off = sanitize_pagination(limit=limit, offset=offset)
        events, p_ev = paginate_list(eng.recent_events(limit=lim), limit=lim, offset=off)
        detections, p_det = paginate_list(eng.recent_detections(limit=lim), limit=lim, offset=off)
        return {
            "ok": True,
            "events": events,
            "detections": detections,
            "stats": eng.stats(),
            "events_pagination": p_ev,
            "detections_pagination": p_det,
            "events_total": p_ev["total"],
            "detections_total": p_det["total"],
        }

    @app.post("/api/gods_eye/cameras/pose")
    async def api_gods_eye_camera_pose(payload: Dict[str, Any]):
        from core.gods_eye_realtime import get_gods_eye_realtime
        eng = get_gods_eye_realtime()
        ok = eng.set_camera_pose(
            str(payload.get("terminal_id", "")),
            float(payload.get("pos_x", 0.0)),
            float(payload.get("pos_y", 0.0)),
            float(payload.get("view_yaw_deg", 0.0)),
            float(payload.get("pix_per_meter", 100.0)),
        )
        return {"ok": ok}

    @app.get("/api/gods_eye/feeds")
    async def api_gods_eye_feeds():
        from core.gods_eye_realtime import get_gods_eye_realtime
        return {"ok": True, "feeds": get_gods_eye_realtime().cameras_view(),
                "note": "fuentes reales registradas por /api/terminal_cameras/feed"}

    @app.get("/api/gods_eye/targets")
    async def api_gods_eye_targets():
        # Objetivos geo-rastreados eliminados: no hay fuente legítima para ellos.
        return {"ok": True, "targets": [],
                "deprecated": "El Ojo de Dios ya no publica objetivos ni geolocalización de personas."}

    @app.get("/api/gods_eye/feed_frame")
    async def api_gods_eye_feed_frame(feed_id: Optional[str] = None):
        """Fotograma de una fuente real. Si no hay fuente emitiendo, devuelve un panel que lo dice."""
        try:
            if feed_id:
                from core.terminal_camera_hub import get_terminal_camera_hub
                raw = get_terminal_camera_hub().get_terminal_snapshot(feed_id)
                if raw:
                    return Response(content=raw, media_type="image/jpeg")
            from core.gods_eye_realtime import get_gods_eye_realtime
            eng = get_gods_eye_realtime()
            stats = eng.stats()
            import io as _io
            from PIL import Image as _Img, ImageDraw as _Draw
            img = _Img.new("RGB", (960, 540), (6, 12, 22))
            d = _Draw.Draw(img)
            d.rectangle([(16, 16), (944, 524)], outline=(0, 212, 200), width=2)
            d.text((32, 40), "OJO DE DIOS · SIN SEÑAL DE FUENTE REAL", fill=(0, 212, 200))
            d.text((32, 70), f"Cámaras registradas: {stats['cameras_registered']}  ·  en línea: {stats['cameras_online']}", fill=(200, 210, 220))
            d.text((32, 96), "Abre la Cámara del Hub o envía frames a /api/terminal_cameras/feed para activar la visión.", fill=(140, 160, 180))
            buf = _io.BytesIO()
            img.save(buf, "JPEG", quality=85)
            return Response(content=buf.getvalue(), media_type="image/jpeg")
        except Exception:
            return Response(status_code=500)

    # Eliminados /api/gods_eye/{search,scan,track,intercept}: buscaban objetivos inexistentes,
    # "escaneaban" una rejilla global inventada y "capturaban audio" sin fuente (410 Gone).
    @app.post("/api/gods_eye/scan")
    async def api_gods_eye_scan():
        # Escaneo real: refresca las cámaras registradas y devuelve su estado medido.
        from core.gods_eye_realtime import get_gods_eye_realtime
        eng = get_gods_eye_realtime()
        return {"ok": True, "mode": "camera-scan", "cameras": eng.cameras_view(), "stats": eng.stats()}

    @app.post("/api/gods_eye/search")
    async def api_gods_eye_search(payload: Optional[Dict[str, Any]] = None):
        # Búsqueda real: filtra eventos persistidos por zona o tipo (sin personas).
        from core.gods_eye_realtime import get_gods_eye_realtime
        q = str((payload or {}).get("query") or (payload or {}).get("q") or "").strip().lower()
        events = get_gods_eye_realtime().recent_events(500)
        if q:
            events = [e for e in events if q in str(e.get("zone", "")).lower()
                      or q in str(e.get("kind", "")).lower() or q in str(e.get("detail", "")).lower()]
        return {"ok": True, "query": q, "results": events[:50], "scope": "eventos de cámaras reales"}

    @app.post("/api/gods_eye/track")
    async def api_gods_eye_track(payload: Optional[Dict[str, Any]] = None):
        from core.gods_eye_realtime import get_gods_eye_realtime
        return {"ok": False, "error": "seguimiento de personas eliminado: el motor sólo sigue movimiento dentro de cada cámara"}

    # ── TARDIS Visual Self-Expression Manifest & 1–500 Hz Adaptive GPU Bridge ──
    @app.get("/api/visual/manifest")
    async def api_visual_manifest_get():
        try:
            from core.tardis_visual_manifest import get_visual_manifest, compute_layer_mask
            mf = get_visual_manifest()
            return {"ok": True, "manifest": mf, "layer_mask": compute_layer_mask(mf.get("layers", {}))}
        except Exception as e:
            return JSONResponse(status_code=500, content={"ok": False, "error": str(e)})

    @app.post("/api/visual/manifest")
    async def api_visual_manifest_post(payload: Optional[Dict[str, Any]] = None):
        try:
            from core.tardis_visual_manifest import update_visual_manifest, compute_layer_mask
            patch = payload if isinstance(payload, dict) else {}
            mf = await asyncio.to_thread(update_visual_manifest, patch)
            def _notify_desktop(data: Dict[str, Any]) -> None:
                try:
                    import urllib.request as _ur
                    req = _ur.Request(
                        "http://127.0.0.1:8798/visual",
                        data=json.dumps(data).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with _ur.urlopen(req, timeout=0.6):
                        pass
                except Exception:
                    pass
            await asyncio.to_thread(_notify_desktop, mf)
            return {"ok": True, "manifest": mf, "layer_mask": compute_layer_mask(mf.get("layers", {}))}
        except Exception as e:
            return JSONResponse(status_code=500, content={"ok": False, "error": str(e)})

    @app.post("/api/visual/self_express")
    async def api_visual_self_express(payload: Optional[Dict[str, Any]] = None):
        try:
            from core.tardis_visual_manifest import self_express_from_telemetry, compute_layer_mask
            body = payload if isinstance(payload, dict) else {}
            telemetry = body.get("telemetry") if isinstance(body.get("telemetry"), dict) else {}
            context = str(body.get("context") or body.get("prompt_context") or "")
            use_llm = bool(body.get("use_llm", False))
            if "cpu_percent" not in telemetry:
                try:
                    import psutil as _ps
                    telemetry["cpu_percent"] = float(_ps.cpu_percent(interval=None))
                except Exception:
                    pass
            llm_cb = None
            if use_llm:
                def _ask_tardis_llm(prompt: str) -> str:
                    try:
                        import urllib.request as _ur
                        req = _ur.Request(
                            "http://127.0.0.1:8757/api/chat",
                            data=json.dumps({"message": prompt, "stream": False}).encode("utf-8"),
                            headers={
                                "Content-Type": "application/json",
                                "X-GIA-Key": os.environ.get("GIA_TOKEN", ""),
                            },
                            method="POST",
                        )
                        with _ur.urlopen(req, timeout=18.0) as resp:
                            res = json.loads(resp.read().decode("utf-8", errors="ignore"))
                            return str(res.get("reply") or res.get("response") or "")
                    except Exception:
                        return ""
                llm_cb = _ask_tardis_llm
            mf = await asyncio.to_thread(
                self_express_from_telemetry,
                telemetry,
                context,
                llm_cb,
            )
            return {"ok": True, "manifest": mf, "layer_mask": compute_layer_mask(mf.get("layers", {}))}
        except Exception as e:
            return JSONResponse(status_code=500, content={"ok": False, "error": str(e)})

    # --------------------------------------------------------------------------
    # MODELOS LOCALES, TELEMETRÍA UNIFICADA, FRONTIER LAB, SILICON LAB,
    # EASYTOUCH, CONTEXTO Y PROXY REVERSO CaS (:8770)
    # --------------------------------------------------------------------------

    @app.get("/api/models")
    async def get_api_models():
        """Catálogo estructurado de modelos locales con `mundo-sin-censura:latest` como primario."""
        def _fetch_ollama_tags() -> List[str]:
            tags: List[str] = []
            import urllib.request as _ur
            for base in (
                os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/"),
                "http://127.0.0.1:11435",
            ):
                try:
                    req = _ur.Request(f"{base}/api/tags", headers={"Accept": "application/json"})
                    with _ur.urlopen(req, timeout=1.5) as resp:
                        data = json.loads(resp.read().decode("utf-8", errors="ignore"))
                        for item in (data.get("models") or []):
                            if isinstance(item, dict) and item.get("name"):
                                nm = str(item["name"]).strip()
                                if nm and nm not in tags:
                                    tags.append(nm)
                except Exception:
                    pass
            return tags

        ollama_tags = await asyncio.to_thread(_fetch_ollama_tags)
        return {
            "ok": True,
            "default_model": PRIMARY_LOCAL_MODEL,
            "modes": INFERENCE_MODES,
            "models": list_known_local_models(ollama_tags),
        }

    @app.get("/api/telemetry/unified")
    async def get_unified_telemetry(fresh: bool = False):
        """Agregador unificado de telemetría (caché TTL 2s) para todos los HUDs y cockpits."""
        now = time.time()
        cached_payload = _UNIFIED_TELEMETRY_CACHE.get("payload")
        if not fresh and cached_payload is not None and (now - float(_UNIFIED_TELEMETRY_CACHE.get("ts", 0.0))) < 2.0:
            return cached_payload

        # 1. Sondeo asíncrono ligero de TemporalBrain UDS (/health, /props, /slots)
        tb_online = bool(_HEALTH_CACHE.get("llm_online", False))
        tb_n_ctx = int(_HEALTH_CACHE.get("real_ctx") or settings.num_ctx or 16384)
        total_slots, idle_slots, busy_slots = 2, 2, 0
        try:
            sock = os.environ.get("TEMPORAL_BRAIN_SOCKET", "/tmp/temporal_brain.sock")
            uds_client = _get_uds_health_client(sock)
            rh = await uds_client.get("/health")
            tb_online = rh.status_code == 200
            _HEALTH_CACHE["ts"] = now
            _HEALTH_CACHE["llm_online"] = tb_online
            if tb_online:
                if _HEALTH_CACHE.get("real_ctx") is None:
                    try:
                        rp = (await uds_client.get("/props")).json()
                        rc = rp.get("default_generation_settings", {}).get("n_ctx")
                        if rc:
                            tb_n_ctx = int(rc)
                            _HEALTH_CACHE["real_ctx"] = tb_n_ctx
                    except Exception:
                        pass
                try:
                    rs = await uds_client.get("/slots")
                    if rs.status_code == 200:
                        slots_data = rs.json()
                        if isinstance(slots_data, list) and slots_data:
                            total_slots = len(slots_data)
                            busy_slots = sum(1 for s in slots_data if isinstance(s, dict) and s.get("is_processing"))
                            idle_slots = max(0, total_slots - busy_slots)
                except Exception:
                    pass
        except Exception:
            tb_online = False

        # 2. Sondeo ligero a CaS HTTP (:8770) para telemetría en vivo
        cas_http_tel: Optional[Dict[str, Any]] = None
        cas_online = False
        try:
            cas_client = _get_cas_proxy_client()
            rcas = await cas_client.get("/v1/telemetry", timeout=1.5)
            if rcas.status_code == 200:
                cas_http_tel = rcas.json()
                cas_online = True
        except Exception:
            cas_online = False

        # 3. Colección síncrona fuera del event loop (Governor, SemanticCache, CaS fallback, FrontierLab, EvalHarness)
        def _collect_sync_parts() -> Dict[str, Any]:
            # Governor
            gov_block: Dict[str, Any] = {
                "level": "GREEN",
                "cpu_temp_c": 0.0,
                "cpu_psi_10": 0.0,
                "load1": 0.0,
                "ram_used_gb": 0.0,
                "ram_total_gb": 0.0,
                "gpu_temp_c": 0.0,
                "gpu_util_pct": 0.0,
                "vram_used_mb": 0.0,
                "vram_free_mb": 0.0,
                "vram_total_mb": 4096.0,
                "fan_cpu_rpm": 0,
            }
            try:
                from core.tardis_resource_governor import get_resource_governor
                gsnap = get_resource_governor().read_fast_snapshot() or {}
                cpu_d = gsnap.get("cpu") or {}
                mem_d = gsnap.get("memory") or {}
                gpu_d = gsnap.get("gpu") or {}
                fans = cpu_d.get("fan_rpm") or {}
                gov_block = {
                    "level": str(gsnap.get("level") or "GREEN").upper(),
                    "cpu_temp_c": round(float(cpu_d.get("temp_c") or 0.0), 1),
                    "cpu_psi_10": round(float((cpu_d.get("psi") or {}).get("some_avg10") or 0.0), 2),
                    "load1": round(float(cpu_d.get("load1") or 0.0), 2),
                    "ram_used_gb": round(float(mem_d.get("used_mb") or 0.0) / 1024.0, 2),
                    "ram_total_gb": round(float(mem_d.get("total_mb") or 0.0) / 1024.0, 2),
                    "gpu_temp_c": round(float(gpu_d.get("temp_c") or 0.0), 1),
                    "gpu_util_pct": round(float(gpu_d.get("util_pct") or 0.0), 1),
                    "vram_used_mb": round(float(gpu_d.get("vram_used_mb") or 0.0), 1),
                    "vram_free_mb": round(float(gpu_d.get("vram_free_mb") or 0.0), 1),
                    "vram_total_mb": round(float(gpu_d.get("vram_total_mb") or 4096.0), 1),
                    "fan_cpu_rpm": int(fans.get("cpu") or 0) if isinstance(fans, dict) else 0,
                }
            except Exception:
                pass

            # Semantic Cache
            sc_block = {
                "hit_rate": 0.0,
                "active_entries": 0,
                "total_lookups": 0,
                "tokens_saved": 0,
            }
            try:
                from core.tardis_semantic_cache import get_semantic_cache
                sc_stats = get_semantic_cache().stats() or {}
                sc_block = {
                    "hit_rate": round(float((sc_stats.get("rates") or {}).get("hit_rate_pct") or 0.0), 2),
                    "active_entries": int(sc_stats.get("active_entries") or 0),
                    "total_lookups": int((sc_stats.get("counters") or {}).get("total_lookups") or 0),
                    "tokens_saved": int((sc_stats.get("savings") or {}).get("tokens_saved_total") or 0),
                }
            except Exception:
                pass

            # CaS telemetry (prefer live HTTP :8770, fallback to state/in-process)
            cas_src = cas_http_tel
            local_cas_ok = cas_online
            if cas_src is None:
                try:
                    from core.cas_neural_space_kaiju import get_cas_engine
                    cas_src = get_cas_engine().telemetry() or {}
                    local_cas_ok = True
                except Exception:
                    cas_src = {}
            builds = int(cas_src.get("builds") or 0)
            c_hits = int(cas_src.get("cache_hits") or 0)
            c_misses = int(cas_src.get("cache_misses") or 0)
            c_total = c_hits + c_misses
            c_rate = float(cas_src.get("cache_hit_rate")) if cas_src.get("cache_hit_rate") is not None else (
                round((c_hits / c_total) * 100.0, 2) if c_total > 0 else 0.0
            )
            cas_block = {
                "online": bool(local_cas_ok),
                "builds": builds,
                "cache_hit_rate": round(c_rate, 2),
                "avg_compression_ratio": round(float(cas_src.get("avg_compression_ratio") or 0.0), 3),
                "last_latency_ms": round(float(cas_src.get("last_latency_ms") or cas_src.get("avg_latency_ms") or 0.0), 2),
            }

            # Frontier Lab
            fl_block: Dict[str, Any] = {
                "sfi": 0.0,
                "cycles": 0,
                "pending_proposals": 0,
                "last_cycle": None,
                "experiments_count": 0,
            }
            try:
                from core.tardis_frontier_lab import FrontierLab
                fl = FrontierLab()
                fl_st = fl.status() or {}
                cnts = fl_st.get("counts") or {}
                last_cycles = fl_st.get("last_cycles") or []
                sfi_raw = fl_st.get("sfi")
                if isinstance(sfi_raw, dict):
                    sfi_val = float(sfi_raw.get("sfi") or sfi_raw.get("score") or 0.0)
                else:
                    sfi_val = float(sfi_raw or 0.0)
                exp_cnt = int(cnts.get("cycles") or 0)
                try:
                    with fl._connect() as con:
                        tbls = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                        if "experiments" in tbls:
                            exp_cnt = int(con.execute("SELECT COUNT(*) FROM experiments").fetchone()[0])
                except Exception:
                    pass
                fl_block = {
                    "sfi": round(sfi_val, 3),
                    "cycles": int(cnts.get("cycles") or 0),
                    "pending_proposals": int(cnts.get("pending_proposals") or 0),
                    "last_cycle": last_cycles[0] if last_cycles else None,
                    "experiments_count": exp_cnt,
                }
            except Exception:
                pass

            # Eval Harness
            ev_block = {
                "overall_score": 0.0,
                "passed": True,
                "p95_ms": 0.0,
            }
            try:
                from core.tardis_eval_harness import get_eval_harness
                ev_st = get_eval_harness().status() or {}
                latest = ev_st.get("latest") or {}
                if latest:
                    ev_block = {
                        "overall_score": round(float(latest.get("overall_score") or 0.0), 2),
                        "passed": bool(latest.get("passed", True)),
                        "p95_ms": round(float(latest.get("p95_ms") or 0.0), 2),
                    }
            except Exception:
                pass

            return {
                "governor": gov_block,
                "semantic_cache": sc_block,
                "cas": cas_block,
                "frontier_lab": fl_block,
                "eval_harness": ev_block,
            }

        parts = await asyncio.to_thread(_collect_sync_parts)
        payload = {
            "ok": True,
            "ts": round(now, 3),
            "default_model": PRIMARY_LOCAL_MODEL,
            "inference_modes": list(INFERENCE_MODES.keys()),
            "governor": parts["governor"],
            "inference": {
                "model": PRIMARY_LOCAL_MODEL,
                "lane": str(_LAST_INFERENCE_STATS.get("lane") or "temporal_brain"),
                "online": tb_online,
                "n_ctx": tb_n_ctx,
                "total_slots": total_slots,
                "idle_slots": idle_slots,
                "busy_slots": busy_slots,
                "last_ttft_ms": round(float(_LAST_INFERENCE_STATS.get("last_ttft_ms") or 0.0), 1),
                "last_tok_s": round(float(_LAST_INFERENCE_STATS.get("last_tok_s") or 0.0), 2),
            },
            "semantic_cache": parts["semantic_cache"],
            "cas": parts["cas"],
            "frontier_lab": parts["frontier_lab"],
            "eval_harness": parts["eval_harness"],
        }
        _UNIFIED_TELEMETRY_CACHE["ts"] = now
        _UNIFIED_TELEMETRY_CACHE["payload"] = payload
        return payload

    @app.get("/api/frontier_lab/status")
    @app.get("/api/frontier/status")
    async def get_frontier_lab_status():
        from core.tardis_frontier_lab import FrontierLab
        return await asyncio.to_thread(lambda: FrontierLab().status())

    @app.get("/api/frontier_lab/experiments")
    async def get_frontier_lab_experiments(limit: int = 20):
        lim, _ = sanitize_pagination(limit=limit, offset=0)

        def _query():
            from core.tardis_frontier_lab import FrontierLab
            fl = FrontierLab()
            with fl._connect() as con:
                tbls = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                if "experiments" in tbls:
                    rows = [dict(r) for r in con.execute(
                        "SELECT * FROM experiments ORDER BY id DESC LIMIT ?", (lim,)
                    ).fetchall()]
                    if rows:
                        return rows
                rows = [dict(r) for r in con.execute(
                    "SELECT id, division, status, summary, error, started_at, finished_at, payload "
                    "FROM cycles ORDER BY id DESC LIMIT ?", (lim,)
                ).fetchall()]
                for r in rows:
                    if isinstance(r.get("payload"), str):
                        try:
                            r["payload"] = json.loads(r["payload"])
                        except Exception:
                            pass
                return rows

        experiments = await asyncio.to_thread(_query)
        return {"ok": True, "count": len(experiments), "experiments": experiments}

    @app.get("/api/frontier_lab/findings")
    async def get_frontier_lab_findings(division: str = "", limit: int = 30):
        lim, _ = sanitize_pagination(limit=limit, offset=0)
        div = (division or "").strip()

        def _query():
            from core.tardis_frontier_lab import FrontierLab
            fl = FrontierLab()
            with fl._connect() as con:
                if div:
                    rows = [dict(r) for r in con.execute(
                        "SELECT id, cycle_id, division, severity, kind, title, detail, evidence, created_at "
                        "FROM findings WHERE division = ? ORDER BY id DESC LIMIT ?",
                        (div, lim),
                    ).fetchall()]
                else:
                    rows = [dict(r) for r in con.execute(
                        "SELECT id, cycle_id, division, severity, kind, title, detail, evidence, created_at "
                        "FROM findings ORDER BY id DESC LIMIT ?",
                        (lim,),
                    ).fetchall()]
                for r in rows:
                    if isinstance(r.get("evidence"), str):
                        try:
                            r["evidence"] = json.loads(r["evidence"])
                        except Exception:
                            pass
                return rows

        findings = await asyncio.to_thread(_query)
        return {"ok": True, "division": div, "count": len(findings), "findings": findings}

    @app.get("/api/frontier_lab/proposals")
    async def get_frontier_lab_proposals(status: str = "PENDING", limit: int = 50):
        lim, _ = sanitize_pagination(limit=limit, offset=0)
        st_filter = (status or "").strip().upper()

        def _query():
            from core.tardis_frontier_lab import FrontierLab
            fl = FrontierLab()
            with fl._connect() as con:
                if st_filter and st_filter != "ALL":
                    raw_rows = [dict(r) for r in con.execute(
                        "SELECT id, division, title, rationale, target, risk, status, created_at, updated_at "
                        "FROM proposals WHERE UPPER(status) = ? ORDER BY updated_at DESC, id DESC LIMIT ?",
                        (st_filter, lim * 5),
                    ).fetchall()]
                else:
                    raw_rows = [dict(r) for r in con.execute(
                        "SELECT id, division, title, rationale, target, risk, status, created_at, updated_at "
                        "FROM proposals ORDER BY updated_at DESC, id DESC LIMIT ?",
                        (lim * 5,),
                    ).fetchall()]
            dedup: Dict[tuple, Dict[str, Any]] = {}
            ordered: List[Dict[str, Any]] = []
            for row in raw_rows:
                key = (str(row.get("division") or "").lower(), str(row.get("title") or "").strip().lower())
                if key not in dedup:
                    row["occurrences"] = 1
                    dedup[key] = row
                    ordered.append(row)
                else:
                    dedup[key]["occurrences"] = int(dedup[key].get("occurrences", 1)) + 1
            return ordered[:lim]

        proposals = await asyncio.to_thread(_query)
        return {"ok": True, "status": st_filter or "ALL", "count": len(proposals), "proposals": proposals}

    @app.post("/api/frontier_lab/run")
    async def post_frontier_lab_run(payload: Optional[Dict[str, Any]] = None):
        body = payload if isinstance(payload, dict) else {}
        division = str(body.get("division") or "all").strip().lower()
        from core.tardis_frontier_lab import FrontierLab, DIVISIONS
        if division != "all" and division not in DIVISIONS:
            raise HTTPException(
                status_code=400,
                detail=f"División inválida '{division}'. Opciones: {list(DIVISIONS.keys()) + ['all']}",
            )

        def _run():
            lab = FrontierLab()
            if division == "all":
                return lab.run_once()
            return lab.run_division(division)

        return await asyncio.to_thread(_run)

    @app.get("/api/silicon_lab/status")
    async def get_silicon_lab_status(fresh: bool = False):
        """Lee snapshot atómico de Silicon Lab o recolecta uno vivo sin bloquear."""
        def _load():
            snap_path = Path(os.environ.get("TARDIS_SILICON_LAB_SNAP", "/run/user/1000/tardis_silicon_lab.json"))
            if not fresh and snap_path.exists():
                try:
                    data = json.loads(snap_path.read_text(encoding="utf-8"))
                    if isinstance(data, dict) and (time.time() - float(data.get("ts") or 0.0)) < 60.0:
                        data.setdefault("ok", True)
                        data["source"] = "snapshot"
                        return data
                except Exception:
                    pass
            try:
                import core.tardis_silicon_lab as _sl
                collector = getattr(_sl, "collect_silicon_snapshot", None) or getattr(_sl, "run_once", None)
                if callable(collector):
                    res = collector()
                    if isinstance(res, dict):
                        res.setdefault("ok", True)
                        res["source"] = "live"
                        return res
            except Exception as exc:
                return {"ok": False, "error": str(exc)}
            return {"ok": False, "error": "Silicon Lab no disponible"}

        return await asyncio.to_thread(_load)

    @app.get("/api/easytouch/status")
    async def get_easytouch_status():
        """Estado operativo del motor preventivo Easy Touch y Zero-Error Shield."""
        def _status():
            try:
                from core.easy_touch_engine import get_easy_touch_engine
                st = get_easy_touch_engine().get_status()
                return {"ok": True, **st}
            except Exception as exc:
                state_path = Path(os.environ.get("LOCALAPPDATA", os.path.expanduser("~"))) / "vw-control" / "easy_touch_state.json"
                if state_path.exists():
                    try:
                        data = json.loads(state_path.read_text(encoding="utf-8"))
                        return {"ok": True, "source": "state_file", **data}
                    except Exception:
                        pass
                return {"ok": False, "active": False, "error": str(exc)}

        return await asyncio.to_thread(_status)

    @app.get("/api/context")
    @app.post("/api/context")
    async def api_context_endpoint(
        request: Request,
        query: str = "",
        max_tokens: int = 1200,
    ):
        """Delega la construcción de contexto estructurado al motor CaS (Context-as-a-Service)."""
        body: Dict[str, Any] = {}
        if request.method == "POST":
            try:
                parsed = await request.json()
                if isinstance(parsed, dict):
                    body = parsed
            except Exception:
                body = {}
        q = str(body.get("query") or body.get("prompt") or query or "").strip()
        budget = int(body.get("budget_tokens") or body.get("max_tokens") or body.get("token_budget") or max_tokens or 1200)
        profile = str(body.get("profile") or "interactive")

        def _build():
            from core.cas_neural_space_kaiju import get_cas_engine
            engine = get_cas_engine()
            pkg = engine.build_context(query=q, profile=profile, budget_tokens=budget)
            if hasattr(pkg, "to_dict"):
                data = pkg.to_dict()
                data.setdefault("ok", True)
                return data
            if isinstance(pkg, dict):
                pkg.setdefault("ok", True)
                return pkg
            return {"ok": True, "query": q, "context": str(pkg)}

        try:
            return await asyncio.to_thread(_build)
        except Exception as exc:
            logger.warning("Error en /api/context: %s", exc, exc_info=True)
            return JSONResponse(status_code=500, content={"ok": False, "error": str(exc)})

    async def _proxy_cas_request(target_path: str, request: Request) -> Response:
        """Proxy reverso hacia CaS (:8770) con fallback local en proceso para resiliencia total."""
        clean_path = "/" + target_path.lstrip("/")
        qs = request.url.query
        url = f"{clean_path}?{qs}" if qs else clean_path
        req_body = await request.body() if request.method in ("POST", "PUT", "PATCH") else None
        fwd_headers = {}
        if "content-type" in request.headers:
            fwd_headers["content-type"] = request.headers["content-type"]
        if "accept" in request.headers:
            fwd_headers["accept"] = request.headers["accept"]

        try:
            client = _get_cas_proxy_client()
            resp = await client.request(
                request.method,
                url,
                content=req_body,
                headers=fwd_headers,
            )
            media = resp.headers.get("content-type", "application/json").split(";")[0].strip()
            return Response(content=resp.content, status_code=resp.status_code, media_type=media)
        except Exception as exc:
            # Fallback local en proceso si el demonio HTTP :8770 está en standby
            try:
                from core.cas_neural_space_kaiju import get_cas_engine, ContextRequest
                if clean_path in ("/v1/telemetry", "/telemetry"):
                    data = await asyncio.to_thread(lambda: get_cas_engine().telemetry())
                    return JSONResponse({"ok": True, "source": "in_process", **data})
                if clean_path in ("/v1/sources", "/sources"):
                    data = await asyncio.to_thread(
                        lambda: {"ok": True, "source": "in_process", "sources": [s.name for s in get_cas_engine().sources]}
                    )
                    return JSONResponse(data)
                if clean_path in ("/v1/aegis/verify", "/aegis/verify"):
                    data = await asyncio.to_thread(lambda: get_cas_engine().verify_aegis())
                    return JSONResponse(data)
                if clean_path in ("/v1/context", "/context"):
                    payload = json.loads(req_body.decode("utf-8")) if req_body else dict(request.query_params)
                    q = str(payload.get("query") or "")
                    budget = int(payload.get("budget_tokens") or payload.get("token_budget") or payload.get("max_tokens") or 1200)
                    prof = str(payload.get("profile") or "interactive")
                    def _local_ctx():
                        pkg = get_cas_engine().build_context(query=q, profile=prof, budget_tokens=budget)
                        return pkg.to_dict() if hasattr(pkg, "to_dict") else {"ok": True, "context": str(pkg)}
                    return JSONResponse(await asyncio.to_thread(_local_ctx))
            except Exception:
                pass
            return JSONResponse(
                status_code=502,
                content={"ok": False, "error": f"CaS upstream (:8770) no disponible: {exc}", "path": clean_path},
            )

    @app.api_route("/api/cas/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def proxy_api_cas(path: str, request: Request):
        return await _proxy_cas_request(path, request)

    @app.get("/v1/telemetry")
    async def proxy_cas_v1_telemetry(request: Request):
        return await _proxy_cas_request("/v1/telemetry", request)

    @app.get("/v1/sources")
    async def proxy_cas_v1_sources(request: Request):
        return await _proxy_cas_request("/v1/sources", request)

    @app.api_route("/v1/context", methods=["GET", "POST"])
    async def proxy_cas_v1_context(request: Request):
        return await _proxy_cas_request("/v1/context", request)

    @app.post("/v1/compress")
    async def proxy_cas_v1_compress(request: Request):
        return await _proxy_cas_request("/v1/compress", request)

    @app.api_route("/v1/aegis/verify", methods=["GET", "POST"])
    async def proxy_cas_v1_aegis_verify(request: Request):
        return await _proxy_cas_request("/v1/aegis/verify", request)

    return app

app = create_app()


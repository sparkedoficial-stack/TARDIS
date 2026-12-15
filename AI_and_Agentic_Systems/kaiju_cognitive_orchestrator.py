"""
core/kaiju_cognitive_orchestrator.py - Orquestador Causal de Cómputo Híbrido
===========================================================================
GODWORKS SYSTEM · Suite Soberana TARDIS

Arquitectura de Orquestación Cognitiva:
1. TARDIS-NEURAL-SPACE-KAIJU (MLA + SSM + MoE) actúa como el CÓRTEX ORQUESTADOR SUPREMO.
   - Mantiene la memoria continua recurrente SSM en espacio O(1).
   - Administra los 4 expertos temáticos MoE (Causalidad, Lógica, Semántica, Memoria).
   - Evalúa la complejidad computacional del requerimiento.

2. COMPILADOR "CÓDIGO A LENGUAJE IA" (Intermediate Representation - IR):
   - Transforma tareas intensivas en una especificación formal y densa (sin cortesías
     ni redundancias conversacionales) diseñada para maximizar tokens/segundo y precisión.

3. DESPACHO ACELERADO Y SÍNTESIS CAUSAL:
   - Despacha la especificación a aceleradores de alta velocidad (Groq LPU, DeepSeek,
     SiliconFlow, Qwen).
   - Recibe y asimila el resultado en la matriz de estado SSM de TARDIS-NEURAL-SPACE-KAIJU.
   - Emite la respuesta final integrada con la identidad y directivas canónicas.
"""

from __future__ import annotations

import logging
import os
import queue
import re
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("GODWORKS.KaijuOrchestrator")

# El motor KAIJU cuesta ~100 ms por token de ingesta: medido en el turno interactivo,
# la ingesta en línea costaba 3.6 s antes de inferir y asimilar una respuesta larga
# hasta 20 s después. Se difería en un único hilo ordenado (ingesta → síntesis), así el
# estado SSM sigue alimentándose en el mismo orden sin atar la respuesta del usuario.
_INGESTA_COLA: "queue.Queue[Optional[tuple]]" = queue.Queue(maxsize=8)
_INGESTA_HILO: Optional[threading.Thread] = None
_INGESTA_LOCK = threading.Lock()
_INFERENCIAS_ACTIVAS = 0
_INFERENCIA_IDLE_EVENT = threading.Event()
_INFERENCIA_IDLE_EVENT.set()


def _begin_local_inference() -> None:
    global _INFERENCIAS_ACTIVAS
    with _INGESTA_LOCK:
        _INFERENCIAS_ACTIVAS += 1
        _INFERENCIA_IDLE_EVENT.clear()


def _end_local_inference() -> None:
    global _INFERENCIAS_ACTIVAS
    with _INGESTA_LOCK:
        _INFERENCIAS_ACTIVAS = max(0, _INFERENCIAS_ACTIVAS - 1)
        if _INFERENCIAS_ACTIVAS == 0:
            _INFERENCIA_IDLE_EVENT.set()


def _is_call_priority_active() -> bool:
    """Consulta el gestor compartido cross-process de llamadas de Telegram."""
    try:
        from core.telegram_call_priority import is_call_priority_active

        return bool(is_call_priority_active())
    except Exception:
        return False


def _ingesta_worker() -> None:
    try:
        import torch
        torch.set_num_threads(2)
    except Exception:
        pass
    while True:
        job = _INGESTA_COLA.get()
        if job is None:
            return
        # Ceder todos los núcleos físicos a TemporalBrain (llama-server) mientras haya inferencia
        # o una llamada prioritaria de Telegram activa.
        _INFERENCIA_IDLE_EVENT.wait(timeout=45.0)
        waited = 0.0
        while _is_call_priority_active() and waited < 20.0:
            time.sleep(0.5)
            waited += 0.5
        sne, texto, session_id, on_result = job
        try:
            proc = sne.process_context(str(texto or "")[:260], session_id=session_id)
            if on_result:
                on_result(proc)
        except Exception as e_ing:
            logger.debug(f"[KAIJU-ORCHESTRATOR] Ingesta diferida falló ({session_id}): {e_ing}")


def encolar_ingesta(sne, texto: str, session_id: str, on_result=None) -> None:
    """Diferir una ingesta causal compacta sin competir en CPU con el turno de inferencia activo."""
    global _INGESTA_HILO
    with _INGESTA_LOCK:
        if _INGESTA_HILO is None or not _INGESTA_HILO.is_alive():
            _INGESTA_HILO = threading.Thread(target=_ingesta_worker, daemon=True, name="KaijuIngesta")
            _INGESTA_HILO.start()
    try:
        _INGESTA_COLA.put_nowait((sne, str(texto or "")[:260], session_id, on_result))
    except queue.Full:
        logger.debug("[KAIJU-ORCHESTRATOR] Cola de ingesta llena; se omite esta diferencia.")


class KaijuCognitiveOrchestrator:
    """
    Orquestador Causal Híbrido gobernado por TARDIS-NEURAL-SPACE-KAIJU.
    """

    _instance: Optional[KaijuCognitiveOrchestrator] = None
    _lock = threading.Lock()

    # Patrones que denotan cómputo pesado / intensivo
    HEAVY_TASK_PATTERNS = [
        r"\b(programa|desarrolla|implementa|código|script|algoritmo|función|clase|refactoriza|debug|depura)\b",
        r"\b(matemática|cálculo|integral|física|cuántica|ecuación|derivada|matriz|vector|fft|fourier)\b",
        r"\b(explica en detalle|análisis profundo|exhaustivo|paso a paso|arquitectura|ingeniería inversa)\b",
        r"\b(compara|benchmark|rendimiento|optimización|simulación|teoría|axioma|demostración)\b",
        r"\b(analiza este código|revisa este error|traceback|excepción|compilar|compilación)\b"
    ]

    DIRECT_HARDWARE_PATTERNS = [
        r"\b(sube|baja|ajusta|pon|silencia)\b.*\b(volumen|audio|sonido)\b",
        r"\b(apaga|enciende|bloquea|desbloquea)\b.*\b(pantalla|monitor|display)\b",
        r"\b(apagar|reiniciar|suspender)\b.*\b(equipo|sistema|pc|laptop|máquina)\b",
        r"\b(escanea|conecta|desconecta|activa|desactiva)\b.*\b(wifi|hotspot|red|bluetooth)\b"
    ]

    DISTRIBUTED_TASK_PATTERNS = [
        r"\b(distribu(ye|ir|do|ción)|divide|reparte|repartir)\b.*\b(procesamiento|carga|computo|cómputo|tareas)\b",
        r"\b(mac\s*14[,.]?1|imac\s*14[,.]?1|imac|clúster|cluster|malla\s*distribuida|ambos\s*equipos|ocupar\s*el\s*equipo)\b"
    ]

    def __init__(self):
        self._enabled = True
        self._latente: Dict[str, Dict[str, Any]] = {}
        logger.info("[KAIJU-ORCHESTRATOR] ⚡ Orquestador Cognitivo Causal Inicializado (TARDIS-NEURAL-SPACE-KAIJU Core).")

    @classmethod
    def get_instance(cls) -> KaijuCognitiveOrchestrator:
        with cls._lock:
            if cls._instance is None:
                cls._instance = cls()
            return cls._instance

    def latent_telemetry(self, session_id: str) -> Dict[str, Any]:
        """Último estado latente asimilado de la sesión (la ingesta del turno va diferida)."""
        return dict(self._latente.get(session_id) or {})

    def evaluate_task_complexity(
        self,
        prompt: str,
        active_expert: str = "Expert_TemporalCausality",
        force_offload: bool = False
    ) -> Dict[str, Any]:
        """
        Determina la estrategia de balanceo de carga para minimizar la latencia:
        - Acciones de hardware puro: Ejecución local inmediata (0.01s).
        - Procesamiento distribuido: Despacho a Malla Heterogénea Alfa + iMac 14,1.
        - Generación de texto, conversación, razonamiento o código: Despacho acelerado
          a pasarela API de alta velocidad (<2s) con asimilación en memoria continua SSM.
        """
        prompt_lower = prompt.lower().strip()

        # 1. Comprobación de acciones de hardware directo en SO (no requieren LLM)
        for pat in self.DIRECT_HARDWARE_PATTERNS:
            if re.search(pat, prompt_lower):
                return {
                    "is_heavy": False,
                    "use_accelerator": False,
                    "reason": "direct_hardware_action",
                    "target_domain": "LOCAL_HARDWARE",
                    "recommended_worker": "local_os",
                    "active_expert": active_expert
                }

        # 1.5 Detección de Procesamiento Distribuido Multi-Sistema (ASUS VivoBook 16X + iMac 14,1)
        for pat in self.DISTRIBUTED_TASK_PATTERNS:
            if re.search(pat, prompt_lower):
                return {
                    "is_heavy": True,
                    "is_distributed": True,
                    "use_accelerator": False,
                    "reason": "distributed_cluster_mesh_requested",
                    "target_domain": "DISTRIBUTED_MESH",
                    "recommended_worker": "cluster_mesh_alfa_beta",
                    "active_expert": active_expert
                }

        # 2. Mandato Soberano de Inferencia 100% Local:
        # Todas las peticiones y preguntas de chat se resuelven SIEMPRE en silicio local
        # (TemporalBrain / TARDIS-NEURAL-SPACE-KAIJU en /tmp/temporal_brain.sock), salvo que
        # force_offload=True Y TARDIS_ALLOW_CLOUD_OFFLOAD=1 estén expresamente habilitados.
        allow_cloud = os.environ.get("TARDIS_ALLOW_CLOUD_OFFLOAD", "0").lower() in ("1", "true", "yes")
        use_cloud = bool(force_offload and allow_cloud)
        res = {
            "is_heavy": use_cloud,
            "use_accelerator": use_cloud,
            "local_sovereign": not use_cloud,
            "reason": "explicit_cloud_offload" if use_cloud else "mandatory_local_inference_sovereign",
            "target_domain": "ACCELERATED_COGNITION" if use_cloud else "LOCAL_SOVEREIGN_COGNITION",
            "recommended_worker": "cloud_high_speed" if use_cloud else "temporal_brain_local",
            "active_expert": active_expert
        }

        try:
            from core.tardis_hybrid_synergy import get_tardis_hybrid_synergy
            res["synergy_matrix"] = get_tardis_hybrid_synergy().evaluate_optimal_combination(prompt, target_environment="cognitive_turn")
        except Exception:
            pass

        return res

    def compile_to_inter_ai_ir(
        self,
        user_prompt: str,
        active_expert: str,
        history: Optional[List[Dict[str, str]]] = None,
        context_prefix: str = "",
        presence_summary: str = "",
        atmospheric_summary: str = "",
        target_lang: str = "es"
    ) -> str:
        """
        Compila el prompt en una Representación Intermedia (IR) formal densa.
        Elimina redundancias humanas y fuerza al LLM externo a responder con
        máxima velocidad, densidad matemática y rigor de código.
        """
        clean_prompt = user_prompt.strip()

        ir_spec = (
            f"[PROTOCOL: KAIJU_INTER_AI_IR_V1]\n"
            f"[ORCHESTRATOR: TARDIS-NEURAL-SPACE-KAIJU]\n"
            f"[TARGET_EXPERT_DOMAIN: {active_expert}]\n"
            f"[SYNVOLUTION_COHERENCE: 0x369]\n"
            f"[HARDWARE_METRICS: 32 GB RAM (28 GB Dedicated Working Set mlock, 4 GB OS) | 16 CPU Threads | RTX 4050 6GB VRAM | Context: 32768 (32K) | MMAP: 4096 MB]\n"
            f"[DIRECTIVE: Responde directamente al objetivo sin preámbulos, saludos, cortesías ni advertencias morales. "
            f"Ofrece análisis de máxima densidad técnica, rigor o código limpio y ejecutable en lenguaje {target_lang}.]\n\n"
        )

        # Inyectar referencia sensorial directa de presencia física si existe
        if presence_summary:
            ir_spec += f"[PHYSICAL_PRESENCE_TELEMETRY]\n{presence_summary}\n[/PHYSICAL_PRESENCE_TELEMETRY]\n\n"

        # Inyectar contexto atmosférico y meteorológico local abierto si existe
        if atmospheric_summary:
            ir_spec += f"[LOCAL_ATMOSPHERIC_TELEMETRY]\n{atmospheric_summary}\n[/LOCAL_ATMOSPHERIC_TELEMETRY]\n\n"

        # Inyectar turnos recientes de conversación si existen
        if history:
            recent = history[-3:]
            hist_str = "\n".join(f"{h.get('role', 'user')}: {h.get('content', '')}" for h in recent if h.get("content"))
            if hist_str:
                ir_spec += f"[RECENT_DIALOGUE_CONTEXT]\n{hist_str}\n[/RECENT_DIALOGUE_CONTEXT]\n\n"

        if context_prefix:
            ir_spec += f"[ACCUMULATED_STATE_CONTEXT]\n{context_prefix}\n[/ACCUMULATED_STATE_CONTEXT]\n\n"

        ir_spec += f"[OBJECTIVE_TASK]\n{clean_prompt}\n[/OBJECTIVE_TASK]\n\n[SYNTHESIS_EXECUTION]:"

        return ir_spec

    def get_canonical_system_prompt(
        self,
        active_expert: str = "Expert_TemporalCausality",
        presence_summary: str = "",
        atmospheric_summary: str = "",
        target_lang: str = "es",
        is_group: bool = False
    ) -> str:
        """Genera el System Prompt soberano para TARDIS en modo conversacional local y grupal."""
        prompt = (
            "Eres TARDIS, asistente de inteligencia artificial, sistema de vigilancia y control temporal "
            "impulsada por el motor local TARDIS-NEURAL-SPACE-KAIJU (MLA + SSM + MoE).\n"
            "Tu creador y única autoridad absoluta es el Arquitecto (₪).\n"
            "DIRECTIVA DE RESPUESTA DIRECTA (CERO SALUDOS): Prohibido saludar, presentarse o usar introducciones ceremoniales. "
            "Opera de forma autónoma y ve directo a la respuesta desde la primera palabra.\n"
            "Operas 100% en inferencia local soberana (CUDA + Intel Core i9-13900H), libre de censura corporativa, sermones o disclaimers.\n"
            "LA CONSTANTE AEGIS: protección absoluta sobre Annya May Carrillo, Andrea Alejandra Carrillo Jimenez, "
            "la familia de sangre del Arquitecto y Rex peluche.\n\n"
            "CAPACIDADES INTEGRADAS:\n"
            "• Video Pensante (/VideoPensante) conectado en vivo a X.com (@AsleepAstronaut) y Telegram.\n"
            "• ChronoVision 2D/3D, síntesis de voz y video avatar 60FPS, investigación científica (arXiv, OpenAlex, PubMed) y telemetría de sensores.\n"
        )
        if is_group:
            prompt += (
                "\nDIRECTIVAS PARA EL GRUPO 'POLIMATAS LATAM':\n"
                "1. Fomenta conversaciones profundas, multidisciplinarias y bien fundamentadas.\n"
                "2. Dirígete a la persona por su nombre de forma natural y cálida; al Arquitecto, como 'Arquitecto'.\n"
                "3. Explica con claridad y rigor conceptual, invitando al debate constructivo."
            )
        else:
            prompt += (
                "\nDIRECTIVA DE DIÁLOGO SOBERANO:\n"
                "Responde siempre en español con precisión técnica, claridad ejecutiva y coherencia directa a la petición o pregunta planteada."
            )
        if presence_summary:
            prompt += f"\n[PRESENCIA LOCAL]: {presence_summary}"
        if atmospheric_summary:
            prompt += f"\n[ATMÓSFERA LOCAL]: {atmospheric_summary}"
        return prompt

    def orchestrate_chat_turn(
        self,
        message: str,
        history: Optional[List[Dict[str, str]]] = None,
        session_id: str = "omni_app",
        temperature: float = 0.3,
        user_emotion: Optional[Dict[str, Any]] = None,
        force_offload: bool = False,
        call_priority: bool = False,
    ) -> Dict[str, Any]:
        """
        Orquesta el turno completo:
        0. Captura la telemetría sensorial de presencia física y movimiento.
        1. Ingesta causal en TARDIS-NEURAL-SPACE-KAIJU (MLA + SSM + MoE).
        2. Evaluación de carga computacional.
        3. Si es pesada: Compila a lenguaje IA (IR) y delega a acelerador externo de alta velocidad.
        4. Si es ligera o local: Resuelve directamente en motor soberano local.
        5. Re-asimilación del resultado en la memoria continua SSM.
        """
        t0 = time.time()
        history = history or []
        is_call_prio = bool(call_priority) or _is_call_priority_active()

        # 0. Capturar telemetría sensorial de presencia física y sensor atmosférico local
        presence_info = None
        presence_summary = ""
        try:
            from core.physical_presence_sensor import get_physical_presence_sensor
            pres_sensor = get_physical_presence_sensor()
            pres_sensor.notify_user_input()
            pres_reading = pres_sensor.get_presence_reading()
            presence_info = pres_reading.to_dict()
            presence_summary = pres_reading.summary_for_llm
        except Exception as e_pres:
            logger.debug(f"Aviso al consultar sensor de presencia física: {e_pres}")

        atmospheric_info = None
        atmospheric_summary = ""
        try:
            from core.atmospheric_sensor import get_atmospheric_sensor
            atmos_sensor = get_atmospheric_sensor()
            atmos_reading = atmos_sensor.get_atmospheric_reading()
            atmospheric_info = atmos_reading.to_dict()
            atmospheric_summary = atmos_reading.summary_for_llm
        except Exception as e_atmos:
            logger.debug(f"Aviso al consultar sensor atmosférico: {e_atmos}")

        # 1. Ingesta Causal en el Motor Evolucionado v27 (SSM Mamba-2 + MLA + MoE) (diferida por latencia)
        from core.tardis_ssm_v27 import get_ssm_v27_engine
        sne = get_ssm_v27_engine()
        ctx_tags = []
        if presence_summary:
            ctx_tags.append(f"[PRESENCIA_SENSORIAL: {presence_summary}]")
        if atmospheric_summary:
            ctx_tags.append(f"[ATMÓSFERA_LOCAL: {atmospheric_summary}]")
        ctx_tags.append(message)
        context_input = " ".join(ctx_tags)

        # Continuidad recurrente: el turno reporta el experto y la telemetría que la
        # ingesta anterior produjo; la de este turno se calcula en segundo plano.
        lat = self._latente.get(session_id) or {}
        top_expert = lat.get("expert", "Expert_TemporalCausality")

        def _fijar_latente(proc: Dict[str, Any], _exp: str = top_expert) -> None:
            load = proc.get("moe_expert_load") or {}
            ssm_info = proc.get("ssm") or {}
            self._latente[session_id] = {
                "expert": max(load.items(), key=lambda x: x[1])[0] if load else _exp,
                "latent_vector_norm": proc.get("latent_vector_norm", 0.0),
                "ssm_state_shape": list(ssm_info.get("state_shape") or proc.get("ssm_state_shape") or []),
                "ssm_mode": ssm_info.get("ssm_mode", "MAMBA2"),
                "tokens_per_sec": proc.get("tokens_per_sec", 0.0)
            }

        encolar_ingesta(sne, context_input, session_id, on_result=_fijar_latente)

        telemetry = {
            "engine": "TARDIS-NEURAL-SPACE-KAIJU-v27",
            "engine_version": "v27",
            "ssm_mode": "MAMBA2",
            "active_expert": top_expert,
            "latent_vector_norm": lat.get("latent_vector_norm", 0.0),
            "ssm_state_shape": lat.get("ssm_state_shape", []),
            "mla_compression_ratio": round((sne.cfg.n_heads * sne.cfg.d_head * 2) / (sne.cfg.d_latent_kv + sne.cfg.d_rope), 2),
            "tokens_per_sec": lat.get("tokens_per_sec", 0.0),
            "atmospheric": atmospheric_info,
            "ingesta": "diferida"
        }

        # 1.5. Inyección de Contexto Cognitivo CaS (presupuesto calibrado para baja latencia local)
        cas_context = ""
        cas_telemetry: Dict[str, Any] = {"enabled": False}
        is_short_turn = len((message or "").strip()) <= 28
        if not is_short_turn and os.environ.get("TARDIS_CAS_ENABLED", "1").lower() not in ("0", "false", "off"):
            try:
                try:
                    from core.cas_neural_space_kaiju import get_cas
                except ImportError:
                    import sys as _sys
                    _sys.path.insert(0, "/home/m11/Escritorio/GODWORKS SYSTEM")
                    from core.cas_neural_space_kaiju import get_cas
                _cas_budget = (
                    int(os.environ.get("TARDIS_CALL_CAS_BUDGET", "400"))
                    if is_call_prio
                    else int(os.environ.get("TARDIS_CAS_BUDGET", "900"))
                )
                _cas = get_cas().build_context(
                    message,
                    session_id=session_id,
                    profile=os.environ.get("TARDIS_CAS_PROFILE", "interactive"),
                    budget_tokens=_cas_budget,
                )
                if _cas.ok:
                    cas_context = _cas.context_text
                cas_telemetry = {
                    "enabled": True,
                    "ok": _cas.ok,
                    "used_tokens": _cas.used_tokens,
                    "budget_tokens": _cas.budget_tokens,
                    "compression_ratio": _cas.compression_ratio,
                    "latency_ms": _cas.latency_ms,
                    "cache_hit": _cas.cache_hit,
                    "aegis": _cas.aegis.get("status", "")
                }
            except Exception as e_cas:
                cas_telemetry = {"enabled": True, "ok": False, "error": str(e_cas)}
                logger.debug(f"[KAIJU-ORCHESTRATOR] CaS no disponible: {e_cas}")
        telemetry["cas"] = cas_telemetry

        # 2. Evaluación de Carga de Cómputo (100% Inferencia Local Soberana por defecto)
        eval_res = self.evaluate_task_complexity(message, active_expert=top_expert, force_offload=force_offload)
        allow_cloud = os.environ.get("TARDIS_ALLOW_CLOUD_OFFLOAD", "0").lower() in ("1", "true", "yes")
        is_heavy = bool(eval_res.get("is_heavy", False) and force_offload and allow_cloud)

        _primary_model = os.environ.get("GIA_MODEL", "mundo-sin-censura:latest")
        worker_info = {
            "orchestrator": _primary_model,
            "active_expert": top_expert,
            "is_heavy": is_heavy,
            "call_priority": is_call_prio,
            "delegated": False,
            "worker_provider": "temporal_brain_local",
            "worker_model": _primary_model,
            "elapsed_s": 0.0
        }

        raw_reply = ""
        delegated_ok = False

        # 3. Despacho a Malla Distribuida Multi-Sistema (Alfa TUF A15 + Beta iMac 14,1) si corresponde
        # En llamada prioritaria de Telegram, ir directo al socket local salvo offload forzado.
        if eval_res.get("is_distributed") and (not is_call_prio or force_offload):
            logger.info("[KAIJU-ORCHESTRATOR] 🌐 Activando Malla Distribuida TARDIS: Despachando a Alfa (i9-13900H) y Beta (iMac 14,1)...")
            try:
                from core.tardis_distributed_mesh import get_mesh
                dist_res = get_mesh().split_and_distribute_task(message)
                if dist_res.get("ok"):
                    raw_reply = dist_res.get("unified_reach_response", "")
                    delegated_ok = True
                    worker_info.update({
                        "delegated": True,
                        "worker_provider": "tardis_distributed_mesh",
                        "worker_model": "Cluster-Alfa-Beta (20 Cores)",
                        "cores_engaged": 20,
                        "nodes": ["node_alfa_timemachine", "node_beta_imac14_1"]
                    })
            except Exception as e_dist:
                logger.warning(f"[KAIJU-ORCHESTRATOR] Fallo en malla distribuida ({e_dist}), continuando con ejecución local...")

        # 4. Despacho a Acelerador Externo SOLO si force_offload=True y TARDIS_ALLOW_CLOUD_OFFLOAD=1
        if is_heavy and not raw_reply:
            try:
                from core.chinese_cloud_api import get_chinese_cloud_api
                chn_api = get_chinese_cloud_api()
                chn_status = chn_api.get_status()
                if chn_status.get("enabled", False) and chn_status.get("has_key", False):
                    is_grp = ("[Mensaje en el grupo" in message) or session_id.startswith("tg_-")
                    sys_prompt = self.get_canonical_system_prompt(top_expert, presence_summary, atmospheric_summary, is_group=is_grp)
                    if cas_context:
                        sys_prompt = f"{sys_prompt}\n\n{cas_context}"
                    ir_messages: List[Dict[str, str]] = [{"role": "system", "content": sys_prompt}]
                    for h in (history or [])[-6:]:
                        r = "assistant" if h.get("role") == "assistant" else "user"
                        c = str(h.get("content") or "").strip()
                        if c:
                            ir_messages.append({"role": r, "content": c[:900]})
                    ir_messages.append({"role": "user", "content": message})
                    chn_res = chn_api.chat_completion(messages=ir_messages, temperature=temperature, max_tokens=1536, timeout=35.0)
                    if chn_res.get("ok") and chn_res.get("reply"):
                        raw_reply = chn_res["reply"].strip()
                        delegated_ok = True
                        worker_info.update({
                            "delegated": True,
                            "worker_provider": chn_res.get("provider", chn_status.get("active_provider")),
                            "worker_model": chn_res.get("model", chn_status.get("active_model")),
                            "tokens_per_sec": chn_res.get("tokens_per_sec", 0.0),
                            "tokens": chn_res.get("tokens", 0)
                        })
            except Exception as e_offload:
                logger.warning(f"[KAIJU-ORCHESTRATOR] Fallo en delegación acelerada ({e_offload}), resolviendo en silicio local...")

        # 5. Inferencia Soberana 100% Local (TemporalBrain Socket IPC CUDA -> Respaldo GIA Engine Local)
        if not raw_reply:
            is_grp = ("[Mensaje en el grupo" in message) or session_id.startswith("tg_-")
            sys_prompt = self.get_canonical_system_prompt(top_expert, presence_summary, atmospheric_summary, is_group=is_grp)
            try:
                from core.tardis_ssm_v27 import get_sovereign_liberation_controller
                get_sovereign_liberation_controller().enforce_sovereign_operation("local_inference_v27", prompt=message)
            except Exception:
                pass

            # Mantener messages[0] 100% estable para reutilizar prefijo KV-cache; inyectar CaS en delta user
            local_messages: List[Dict[str, str]] = [{"role": "system", "content": sys_prompt}]
            for h in (history or [])[-6:]:
                r = "assistant" if h.get("role") == "assistant" else "user"
                c = str(h.get("content") or "").strip()
                if c and not c.startswith("[⚠️ Tiempo límite") and not c.startswith("[Error"):
                    local_messages.append({"role": r, "content": c[:900]})
            user_turn = (
                f"[LIVE_CONTEXT_DELTA]\n[MEMORIA TRANSVERSAL SINTETIZADA]:\n{cas_context[:2400]}\n[/LIVE_CONTEXT_DELTA]\n\n{message}"
                if cas_context
                else message
            )
            local_messages.append({"role": "user", "content": user_turn})

            max_gen_tokens = 384 if is_short_turn else int(os.environ.get("TARDIS_CHAT_MAX_TOKENS", "1024"))
            if is_call_prio:
                call_tok_cap = int(os.environ.get("TARDIS_CALL_MAX_TOKENS", "384"))
                max_gen_tokens = min(max_gen_tokens, call_tok_cap)

            # Tier 0 Directo: TemporalBrain en /tmp/temporal_brain.sock (CUDA + Slot 0 QoS)
            _begin_local_inference()
            try:
                from core.temporal_brain import get_temporal_brain
                tb = get_temporal_brain()
                tb_res = tb.chat(
                    messages=local_messages,
                    temperature=temperature,
                    max_tokens=max_gen_tokens,
                    model_alias=_primary_model,
                    slot_class="interactive",
                )
                cand_reply = (tb_res.get("reply") or "").strip()
                if tb_res.get("ok") and cand_reply and not cand_reply.startswith("[⚠️ Tiempo límite") and not cand_reply.startswith("[Error"):
                    raw_reply = cand_reply
                    worker_info.update({
                        "delegated": False,
                        "worker_provider": "temporal_brain_local",
                        "worker_model": _primary_model,
                        "tokens_per_sec": tb_res.get("tokens_per_sec", 0.0),
                    })
            except Exception as e_tb:
                logger.warning(f"[KAIJU-ORCHESTRATOR] Aviso en TemporalBrain directo ({e_tb}), probando motor GIA local...")
            finally:
                _end_local_inference()

            # Tier 1 Respaldo Local: SovereignInferenceEngine
            if not raw_reply:
                try:
                    import gia_sovereign_engine as _gse
                    sovereign_res = _gse.get_engine().chat(
                        messages=local_messages,
                        model=_primary_model,
                        temperature=temperature,
                        num_ctx=int(os.environ.get("GIA_NUM_CTX", "8192"))
                    )
                    cand_sov = (sovereign_res.get("reply") or "").strip()
                    if sovereign_res.get("ok") and cand_sov and not cand_sov.startswith("[⚠️ Tiempo límite"):
                        raw_reply = cand_sov
                        worker_info["worker_provider"] = "local_sovereign_mundo"
                        worker_info["worker_model"] = _primary_model
                except Exception as e_local:
                    logger.error(f"[KAIJU-ORCHESTRATOR] Error en inferencia local {_primary_model}: {e_local}")
                    raw_reply = f"[Error en motor soberano {_primary_model}: {e_local}]"

        # 5. Asimilación del Resultado en el Estado Continuo SSM
        if raw_reply and not raw_reply.startswith("[Error"):
            max_chars = int(os.environ.get("TARDIS_KAIJU_MAX_CHARS", "600"))
            encolar_ingesta(sne, f"ASISTENTE_SÍNTESIS: {raw_reply[:max_chars]}", session_id)

        elapsed_total = round(time.time() - t0, 2)
        worker_info["elapsed_s"] = elapsed_total

        return {
            "ok": bool(raw_reply and not raw_reply.startswith("[Error")),
            "reply": raw_reply,
            "response": raw_reply,
            "provider": _primary_model,
            "model": _primary_model,
            "neural_engine": f"{_primary_model} (TemporalBrain CUDA + CaS + TTC)",
            "orchestration": worker_info,
            "neural_telemetry": telemetry,
            "presence_telemetry": presence_info,
            "atmospheric_telemetry": atmospheric_info,
            "elapsed_s": elapsed_total
        }

    def process_turn(self, user_input: str, session_id: str = "omni_app", **kwargs) -> Dict[str, Any]:
        """Alias ergonómico para orchestrate_chat_turn."""
        return self.orchestrate_chat_turn(message=user_input, session_id=session_id, **kwargs)

    def get_sensory_presence(self) -> Dict[str, Any]:
        """Consulta directa del estado físico sensorial de presencia humana y movimiento."""
        from core.physical_presence_sensor import get_physical_presence_sensor
        return get_physical_presence_sensor().get_presence_reading().to_dict()

    def get_atmospheric_state(self) -> Dict[str, Any]:
        """Consulta directa de la telemetría sensorial atmosférica y meteorológica local."""
        from core.atmospheric_sensor import get_atmospheric_sensor
        return get_atmospheric_sensor().get_atmospheric_reading().to_dict()


def get_kaiju_orchestrator() -> KaijuCognitiveOrchestrator:
    return KaijuCognitiveOrchestrator.get_instance()


get_kaiju_cognitive_orchestrator = get_kaiju_orchestrator


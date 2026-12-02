"""
core/model_registry.py — Single Source of Truth for TARDIS Local Model Routing & Aliases.

Canonical primary local model: ``mundo-sin-censura:latest``
(shares bit-identical Q4_K_M GGUF weights with ``TARDIS-NEURAL-SPACE-KAIJU.gguf``,
eliminating duplicate VRAM/RAM footprints when both tags route through TemporalBrain).

Specialized local models preserved with explicit role separation:
- Vision / fast C310 voice lane: ``qwen3-vl:2b-instruct``
- Fast local reasoning verifier (CPU :11434): ``deepseek-r1:1.5b``
- Deep local reasoning verifier (CPU :11434): ``deepseek-r1:7b``
- Semantic embeddings (UDS /tmp/embed_brain.sock): ``embed-e5-small.gguf``
"""
from __future__ import annotations

import os
from typing import Dict, Iterable, List, Optional

PRIMARY_LOCAL_MODEL: str = "mundo-sin-censura:latest"
PRIMARY_LOCAL_SHORT: str = "mundo-sin-censura"
LEGACY_KAIJU_ALIAS: str = "TARDIS-NEURAL-SPACE-KAIJU"
PRIMARY_GGUF_FILENAME: str = "TARDIS-NEURAL-SPACE-KAIJU.gguf"

VISION_LOCAL_MODEL: str = "qwen3-vl:2b-instruct"
VERIFIER_FAST_MODEL: str = "deepseek-r1:1.5b"
VERIFIER_DEEP_MODEL: str = "deepseek-r1:7b"
EMBED_MODEL_FILENAME: str = "embed-e5-small.gguf"

# All aliases that map onto the exact same resident 8B Q4_K_M GGUF weights on TemporalBrain
PRIMARY_LOCAL_ALIASES: frozenset[str] = frozenset({
    "mundo-sin-censura",
    "mundo-sin-censura:latest",
    "un-mundo-sin-censura",
    "un-mundo-sin-censura:latest",
    "un mundo sin censura",
    "mundo sin censura",
    "tardis-neural-space-kaiju",
    "tardis-neural-space-kaiju:latest",
    "tardis-neural-space-kaiju-v27",
    "tardis-kaiju",
    "kaiju",
    "temporal_brain",
    "temporal-brain",
    "local/mundo-sin-censura",
    "local/mundo-sin-censura:latest",
    "local/tardis-neural-space-kaiju",
    "local/tardis-neural-space-kaiju:latest",
})

CANONICAL_CACHE_FAMILY: str = "mundo-sin-censura"

DEFAULT_MODELS_PREFERENCE: List[str] = [
    PRIMARY_LOCAL_MODEL,
    PRIMARY_LOCAL_SHORT,
    "TARDIS-NEURAL-SPACE-KAIJU:latest",
    LEGACY_KAIJU_ALIAS,
    VERIFIER_DEEP_MODEL,
    VERIFIER_FAST_MODEL,
    VISION_LOCAL_MODEL,
]

INFERENCE_MODES: Dict[str, Dict[str, object]] = {
    "fast": {
        "id": "fast",
        "label": "Turbo",
        "description": "Respuesta inmediata por slot 0 prioritario, cache semantica primero y latencia minima.",
        "temperature": 0.20,
        "max_tokens": 512,
        "use_rag": False,
        "use_cas": False,
        "use_ttc": False,
        "use_r1_verifier": False,
    },
    "precision": {
        "id": "precision",
        "label": "Precision",
        "description": "Modo predeterminado equilibrado con CaS, RAG hibrido y verificacion ligera.",
        "temperature": 0.25,
        "max_tokens": 1200,
        "use_rag": True,
        "use_cas": True,
        "use_ttc": False,
        "use_r1_verifier": False,
    },
    "singularity_deep": {
        "id": "singularity_deep",
        "label": "Singularity Deep",
        "description": "Razonamiento profundo con traza <think> visible y verificacion ejecutable de codigo/matematicas.",
        "temperature": 0.22,
        "max_tokens": 2048,
        "use_rag": True,
        "use_cas": True,
        "use_ttc": True,
        "use_r1_verifier": False,
    },
    "multi_agent_critique": {
        "id": "multi_agent_critique",
        "label": "Multi-Agent Critique",
        "description": "Borrador -> Critica adversaria local (deepseek-r1 / auto-critica) -> Verificacion ejecutable -> Sintesis final.",
        "temperature": 0.25,
        "max_tokens": 2048,
        "use_rag": True,
        "use_cas": True,
        "use_ttc": True,
        "use_r1_verifier": True,
    },
}


def get_default_model() -> str:
    """Return configured primary local model, defaulting to ``mundo-sin-censura:latest``."""
    raw = (os.environ.get("GIA_MODEL") or "").strip()
    if not raw:
        return PRIMARY_LOCAL_MODEL
    if raw.lower() in {"dolphin3:latest", "huihui_ai/llama3.1-8b-instruct-abliterated"}:
        return PRIMARY_LOCAL_MODEL
    return raw


def is_primary_local_alias(model_name: Optional[str]) -> bool:
    """Return True if ``model_name`` maps to the resident primary GGUF (mundo-sin-censura / KAIJU)."""
    if not model_name:
        return True
    norm = str(model_name).strip().lower()
    if not norm:
        return True
    if norm in PRIMARY_LOCAL_ALIASES:
        return True
    if "mundo-sin-censura" in norm or "mundo_sin_censura" in norm:
        return True
    if "tardis-neural" in norm or "kaiju" in norm:
        return True
    if norm.endswith(PRIMARY_GGUF_FILENAME.lower()):
        return True
    return False


def canonicalize_model(model_name: Optional[str], *, preserve_specialized: bool = True) -> str:
    """Normalize aliases to ``mundo-sin-censura:latest`` while preserving specialized models."""
    if not model_name or not str(model_name).strip():
        return PRIMARY_LOCAL_MODEL
    raw = str(model_name).strip()
    if is_primary_local_alias(raw):
        return PRIMARY_LOCAL_MODEL
    if preserve_specialized:
        return raw
    return PRIMARY_LOCAL_MODEL


def canonical_cache_family(model_name: Optional[str]) -> str:
    """Map model name into a unified SemanticCache family so aliases share cached entries."""
    if is_primary_local_alias(model_name):
        return CANONICAL_CACHE_FAMILY
    norm = (model_name or "").strip().lower()
    if "deepseek-r1" in norm:
        return norm.split("/")[-1]
    if "qwen3-vl" in norm:
        return "qwen3-vl"
    return norm or CANONICAL_CACHE_FAMILY


def infer_model_role(model_name: Optional[str]) -> str:
    """Classify a model name into its operational role."""
    if is_primary_local_alias(model_name):
        return "primary_local"
    norm = (model_name or "").strip().lower()
    if "qwen3-vl" in norm or "llava" in norm or "vision" in norm:
        return "vision_voice"
    if "deepseek-r1:1.5b" in norm:
        return "verifier_fast"
    if "deepseek-r1" in norm:
        return "verifier_deep"
    if "embed" in norm or "e5-" in norm:
        return "embedding"
    if "/" in norm or norm.startswith(("groq", "gemini", "claude", "opencode", "openrouter")):
        return "external_cloud"
    return "specialized_local"


def normalize_inference_mode(mode: Optional[str]) -> str:
    """Normalize UI/API mode strings into one of the 4 canonical inference modes."""
    raw = (mode or "precision").strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "turbo": "fast",
        "quick": "fast",
        "low_latency": "fast",
        "balanced": "precision",
        "default": "precision",
        "standard": "precision",
        "deep": "singularity_deep",
        "deep_think": "singularity_deep",
        "singularity": "singularity_deep",
        "think": "singularity_deep",
        "critique": "multi_agent_critique",
        "multi_agent": "multi_agent_critique",
        "ultra": "multi_agent_critique",
        "frontier": "multi_agent_critique",
    }
    resolved = aliases.get(raw, raw)
    return resolved if resolved in INFERENCE_MODES else "precision"


def list_known_local_models(installed: Optional[Iterable[str]] = None) -> List[Dict[str, object]]:
    """Build structured model metadata list with ``mundo-sin-censura:latest`` first."""
    installed_set = {str(m).strip() for m in (installed or []) if str(m).strip()}
    ordered: List[str] = [PRIMARY_LOCAL_MODEL]
    for m in sorted(installed_set):
        if m != PRIMARY_LOCAL_MODEL and m not in ordered:
            ordered.append(m)
    for fallback in (VISION_LOCAL_MODEL, VERIFIER_FAST_MODEL, VERIFIER_DEEP_MODEL):
        if fallback not in ordered:
            ordered.append(fallback)
    out: List[Dict[str, object]] = []
    for name in ordered:
        role = infer_model_role(name)
        out.append({
            "name": name,
            "role": role,
            "is_default": name == PRIMARY_LOCAL_MODEL,
            "installed": (name in installed_set) or (name == PRIMARY_LOCAL_MODEL),
            "lane": "temporal_brain" if role == "primary_local" else (
                "ollama_gpu_voice" if role == "vision_voice" else "ollama_cpu"
            ),
        })
    return out

"""
core/memory - Subsistema modular de incrustación temporal, indexación causal,
sincronización ChronoVision, recompilación auto-organizadora y priorización
dinámica de recursos (LinUCB + MCKP) para la Bóveda Akáshica.
"""

from core.memory.akashic_recompiler import AkashicRecompiler
from core.memory.causal_index import (
    CAUSAL_DOMAIN_SIGNATURES,
    CHRONOVISION_CAUSAL_ONTOLOGY,
    CausalIndexer,
    infer_causal_tags,
    infer_chronovision_causal_tags,
    mine_causal_triples_from_text,
)
from core.memory.resource_prioritizer import (
    MODULE_TIER_CATALOG,
    AkashicResourcePrioritizer,
    sample_kernel_pressure,
)
from core.memory.temporal_embedding import (
    CHRONOVISION_ARTIFACT_RE,
    CHRONOVISION_TOPIC_DESCRIPTIONS,
    ChronoVisionTimestampPreprocessor,
    TemporalEmbedding,
    normalize_causal_key,
    preprocess_chronovision_embedding_input,
)

__all__ = [
    "AkashicRecompiler",
    "AkashicResourcePrioritizer",
    "CAUSAL_DOMAIN_SIGNATURES",
    "CHRONOVISION_ARTIFACT_RE",
    "CHRONOVISION_CAUSAL_ONTOLOGY",
    "CHRONOVISION_TOPIC_DESCRIPTIONS",
    "CausalIndexer",
    "ChronoVisionTimestampPreprocessor",
    "MODULE_TIER_CATALOG",
    "TemporalEmbedding",
    "infer_causal_tags",
    "infer_chronovision_causal_tags",
    "mine_causal_triples_from_text",
    "normalize_causal_key",
    "preprocess_chronovision_embedding_input",
    "sample_kernel_pressure",
]

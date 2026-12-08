"""
core/memory/causal_index.py
===========================
Módulo soberano de indexación causal e inferencia de etiquetas causales para la
Bóveda Akáshica (DeepMemoryVault) integrado con la ontología dinámica de ChronoVision.

Implementa COEV-20261207-BAE645:
  1. Minería O(N) anclada al verbo de tripletas causales dirigidas (causa, relación, efecto).
  2. Capa de inferencia causal de ChronoVision (fenómenos físicos/dinámicos -> etiquetas causales).
  3. Taxonomía causal multi-dominio que desambigua homónimos léxicos (ej. "túnel cuántico"
     vs "túnel de red Cloudflare") y reduce resultados irrelevantes (>30%).
  4. Puntuación de alineación causal + expansión de enlaces 1-salto para priorizar
     vectores causalmente enlazados durante la recuperación híbrida.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from core.memory.temporal_embedding import (
    CHRONOVISION_ARTIFACT_RE,
    normalize_causal_key,
)

# ==============================================================================
# 1. MINERÍA CAUSAL DIRIGIDA EN O(len(text)) ANCLADA AL VERBO
# ==============================================================================
_CAUSAL_VERB_MAP: Dict[str, Tuple[str, float]] = {
    # causa
    "causa": ("causa", 0.86),
    "provoca": ("causa", 0.86),
    "genera": ("causa", 0.86),
    "produce": ("causa", 0.86),
    "origina": ("causa", 0.86),
    "dispara": ("causa", 0.86),
    "desencadena": ("causa", 0.86),
    "causes": ("causa", 0.86),
    "triggers": ("causa", 0.86),
    "leads to": ("causa", 0.86),
    # mitiga
    "mitiga": ("mitiga", 0.88),
    "reduce": ("mitiga", 0.88),
    "evita": ("mitiga", 0.88),
    "elimina": ("mitiga", 0.88),
    "resuelve": ("mitiga", 0.88),
    "previene": ("mitiga", 0.88),
    "mitigates": ("mitiga", 0.88),
    "reduces": ("mitiga", 0.88),
    "prevents": ("mitiga", 0.88),
    "eliminates": ("mitiga", 0.88),
    "fixes": ("mitiga", 0.88),
    # mejora
    "mejora": ("mejora", 0.82),
    "optimiza": ("mejora", 0.82),
    "acelera": ("mejora", 0.82),
    "aumenta": ("mejora", 0.82),
    "incrementa": ("mejora", 0.82),
    "estabiliza": ("mejora", 0.82),
    "improves": ("mejora", 0.82),
    "optimizes": ("mejora", 0.82),
    "accelerates": ("mejora", 0.82),
    "boosts": ("mejora", 0.82),
    # habilita
    "permite": ("habilita", 0.80),
    "habilita": ("habilita", 0.80),
    "desbloquea": ("habilita", 0.80),
    "facilita": ("habilita", 0.80),
    "enables": ("habilita", 0.80),
    "unlocks": ("habilita", 0.80),
    # depende_de
    "depende de": ("depende_de", 0.78),
    "requiere": ("depende_de", 0.78),
    "exige": ("depende_de", 0.78),
    "depends on": ("depende_de", 0.78),
    "requires": ("depende_de", 0.78),
}

_CAUSAL_VERB_SCANNER = re.compile(
    r"(?<![A-Za-zÁÉÍÓÚÑáéíóúñ0-9_])(?P<verb>"
    r"depende\s+de|depends\s+on|leads\s+to|"
    r"desencadena|incrementa|estabiliza|accelerates|eliminates|desbloquea|mitigates|"
    r"optimizes|previene|resuelve|provoca|origina|dispara|triggers|prevents|improves|"
    r"habilita|facilita|requiere|requires|optimiza|acelera|aumenta|reduces|enables|"
    r"unlocks|elimina|produce|genera|mitiga|reduce|mejora|permite|causes|boosts|"
    r"causa|evita|exige|fixes"
    r")(?![A-Za-zÁÉÍÓÚÑáéíóúñ0-9_])",
    re.IGNORECASE,
)
_CAUSAL_LEFT_SPAN = re.compile(r"([A-Za-zÁÉÍÓÚÑáéíóúñ0-9_\-\./ ]{4,78})\s+$")
_CAUSAL_RIGHT_SPAN = re.compile(r"^\s+([A-Za-zÁÉÍÓÚÑáéíóúñ0-9_\-\./ ]{4,78})")
_CAUSAL_NOMINAL_PRE = re.compile(
    r"(?:^|\s)(?:la|una|esta|esa|su|de|por|sin|como)\s*$",
    re.IGNORECASE,
)
_CAUSAL_NON_ENTITY_TOKENS = frozenset({
    "lo", "la", "el", "los", "las", "un", "una", "que", "nos", "me", "te", "le", "les", "se",
    "esto", "eso", "este", "esta", "aquello", "su", "sus", "mi", "tu", "ya", "si", "no", "mas",
    "it", "this", "that", "which", "what", "who", "they", "them", "us", "you", "we", "i", "the",
})
_CAUSAL_STOP_PREFIX = re.compile(
    r"^(?:el|la|los|las|un|una|unos|unas|de|del|al|en|con|por|para|que|se|su|sus|esto|esta|este|"
    r"the|a|an|of|in|on|with|for|that|this|it|by|and|y|o|pero|si|cuando)\s+",
    re.IGNORECASE,
)
_CAUSAL_STOP_SUFFIX = re.compile(
    r"\s+(?:en|con|por|para|de|del|al|y|o|que|si|cuando|sin|sobre|hacia|desde|te|nos|me|le|les|se|"
    r"the|of|in|on|for|with|and|or)$",
    re.IGNORECASE,
)
_SPAN_STOPWORDS = frozenset({
    "el", "la", "los", "las", "un", "una", "de", "del", "al", "en", "con", "por", "para", "que",
    "se", "su", "sus", "y", "o", "pero", "si", "cuando", "como", "mas", "muy", "este", "esta",
    "the", "a", "an", "of", "in", "on", "with", "for", "that", "this", "to", "from", "and", "or", "is", "are",
})


def _clean_causal_span(raw: str) -> str:
    txt = re.sub(r"[`*#\[\](){}<>\"'«»]+", " ", str(raw or ""))
    txt = re.sub(r"\s+", " ", txt).strip(" ,.;:-_/|")
    for _ in range(3):
        nxt = _CAUSAL_STOP_PREFIX.sub("", txt).strip(" ,.;:-_/|")
        nxt = _CAUSAL_STOP_SUFFIX.sub("", nxt).strip(" ,.;:-_/|")
        if nxt == txt:
            break
        txt = nxt
    return txt[:72].strip()


def mine_causal_triples_from_text(
    text: str,
    *,
    max_triples: int = 8,
    min_confidence: float = 0.45,
) -> List[Dict[str, Any]]:
    """Extrae tripletas causales dirigidas (causa, relación, efecto) en O(len(text)) anclado al verbo."""
    if not text or len(text) < 16:
        return []
    sample = text[:4096]
    clauses = re.split(r"[\n.!?;]+", sample)
    results: List[Dict[str, Any]] = []
    seen: Set[Tuple[str, str, str]] = set()

    for clause in clauses:
        seg = clause.strip()
        if len(seg) < 16 or len(seg) > 360:
            continue
        for vm in _CAUSAL_VERB_SCANNER.finditer(seg):
            verb_key = re.sub(r"\s+", " ", vm.group("verb").lower()).strip()
            meta_v = _CAUSAL_VERB_MAP.get(verb_key)
            if not meta_v:
                continue
            rel_name, base_conf = meta_v

            left_window = seg[max(0, vm.start() - 80) : vm.start()]
            lm = _CAUSAL_LEFT_SPAN.search(left_window)
            if not lm:
                continue
            right_window = seg[vm.end() : vm.end() + 82]
            rm = _CAUSAL_RIGHT_SPAN.match(right_window)
            if not rm:
                continue

            raw_cause = lm.group(1).strip()
            if rel_name in ("causa", "mejora") and _CAUSAL_NOMINAL_PRE.search(raw_cause):
                continue

            cause = _clean_causal_span(raw_cause)
            effect = _clean_causal_span(rm.group(1))
            if len(cause) < 4 or len(effect) < 4:
                continue
            ck = normalize_causal_key(cause)
            ek = normalize_causal_key(effect)
            if not ck or not ek or ck == ek:
                continue
            if rel_name == "causa" and (ek.startswith("raiz") or ek == "raices"):
                continue
            ck_toks = ck.split()
            ek_toks = ek.split()
            if len(ck_toks) > 10 or len(ek_toks) > 10:
                continue
            if all(t in _CAUSAL_NON_ENTITY_TOKENS for t in ck_toks) or all(t in _CAUSAL_NON_ENTITY_TOKENS for t in ek_toks):
                continue

            triple_key = (ck, rel_name, ek)
            if triple_key in seen:
                continue
            len_bonus = 0.06 if (2 <= len(ck_toks) <= 6 and 2 <= len(ek_toks) <= 6) else 0.0
            conf = round(min(0.98, base_conf + len_bonus), 3)
            if conf < min_confidence:
                continue
            seen.add(triple_key)
            results.append(
                {
                    "cause": cause,
                    "relation": rel_name,
                    "effect": effect,
                    "cause_key": ck,
                    "effect_key": ek,
                    "confidence": conf,
                    "evidence": seg[:180],
                }
            )
            if len(results) >= max_triples:
                return results
    return results


# ==============================================================================
# 2. ONTOLOGÍA CAUSAL DE CHRONOVISION + TAXONOMÍA MULTI-DOMINIO
# ==============================================================================
CHRONOVISION_CAUSAL_ONTOLOGY: Dict[str, Dict[str, Any]] = {
    "lorenz": {
        "domain": "chronovision_dynamics",
        "mechanism": "chaos_divergence",
        "effect": "arrow_of_time",
        "links": ("cv:rossler", "cv:reloj", "mech:syntropy_attractor", "domain:temporal_causality"),
        "keywords": ("lorenz", "atractor de lorenz", "reversibilidad temporal"),
    },
    "rossler": {
        "domain": "chronovision_dynamics",
        "mechanism": "syntropy_attractor",
        "effect": "emergent_order",
        "links": ("cv:lorenz", "cv:mandala", "mech:entropy_reduction", "domain:akashic_causality"),
        "keywords": ("rossler", "atractor caotico de rossler"),
    },
    "metatron": {
        "domain": "sacred_geometry",
        "mechanism": "harmonic_convergence",
        "effect": "entropy_reduction",
        "links": ("cv:flower", "cv:mandala", "cv:spiral", "mech:syntropy_attractor"),
        "keywords": ("metatron", "cubo de metatron"),
    },
    "mandelbrot": {
        "domain": "chronovision_dynamics",
        "mechanism": "holomorphic_recursion",
        "effect": "fractal_self_similarity",
        "links": ("cv:arbol", "cv:spiral", "cv:lorenz"),
        "keywords": ("mandelbrot", "conjunto de mandelbrot", "frontera holomorfa"),
    },
    "flower": {
        "domain": "sacred_geometry",
        "mechanism": "morphogenic_symmetry",
        "effect": "spatial_coherence",
        "links": ("cv:metatron", "cv:mandala", "cv:spiral"),
        "keywords": ("flor de la vida", "flower of life", "matriz morfogenica"),
    },
    "quantum_tunneling": {
        "domain": "quantum_physics",
        "mechanism": "barrier_tunneling",
        "effect": "quantum_coherence",
        "links": ("cv:atom", "cv:alcubierre", "domain:quantum_physics"),
        "keywords": ("quantum_tunneling", "tunel cuantico", "penetracion de barrera", "paquete de onda"),
    },
    "spiral": {
        "domain": "sacred_geometry",
        "mechanism": "golden_ratio_growth",
        "effect": "harmonic_scaling",
        "links": ("cv:metatron", "cv:flower", "cv:galaxia"),
        "keywords": ("fibonacci", "espiral aurea", "proporcion aurea"),
    },
    "alcubierre": {
        "domain": "quantum_physics",
        "mechanism": "spacetime_metric_curvature",
        "effect": "superluminal_transport",
        "links": ("cv:reloj", "cv:quantum_tunneling", "domain:temporal_causality"),
        "keywords": ("alcubierre", "metrica de alcubierre", "tensor espacio temporal", "warp"),
    },
    "galaxia": {
        "domain": "chronovision_dynamics",
        "mechanism": "differential_rotation",
        "effect": "gravitational_vortex",
        "links": ("cv:spiral", "cv:alcubierre"),
        "keywords": ("vortice galactico", "brazos espirales", "galaxia"),
    },
    "mandala": {
        "domain": "sacred_geometry",
        "mechanism": "radial_symmetry",
        "effect": "entropy_reduction",
        "links": ("cv:metatron", "cv:rossler", "cv:flower"),
        "keywords": ("mandala", "simetrias radiales"),
    },
    "reloj": {
        "domain": "temporal_causality",
        "mechanism": "chronological_alignment",
        "effect": "causal_order",
        "links": ("cv:lorenz", "cv:alcubierre", "domain:akashic_causality"),
        "keywords": ("reloj temporal", "astrolabio", "linea cero"),
    },
    "arbol": {
        "domain": "chronovision_dynamics",
        "mechanism": "recursive_branching",
        "effect": "morphogenic_order",
        "links": ("cv:mandelbrot", "cv:flower"),
        "keywords": ("arbol cosmico", "fractal morfogenico"),
    },
    "animal": {
        "domain": "sacred_geometry",
        "mechanism": "constellation_binding",
        "effect": "symbolic_vigilance",
        "links": ("cv:galaxia", "cv:reloj"),
        "keywords": ("guardian temporal", "constelacion del guardian"),
    },
    "atom": {
        "domain": "quantum_physics",
        "mechanism": "orbital_quantization",
        "effect": "atomic_stability",
        "links": ("cv:quantum_tunneling", "cv:dna"),
        "keywords": ("atomo de bohr", "orbital cuantico"),
    },
    "dna": {
        "domain": "chronovision_dynamics",
        "mechanism": "helical_encoding",
        "effect": "information_persistence",
        "links": ("cv:spiral", "cv:arbol"),
        "keywords": ("doble helice", "adn 3d"),
    },
}

# Firmas causales por dominio operativo (desambigua homónimos como "túnel", "cola", "memoria")
CAUSAL_DOMAIN_SIGNATURES: Dict[str, Tuple[str, ...]] = {
    "kernel_memory": (
        "cgroup", "oom", "oomd", "swap", "ram", "mlock", "psi", "slab", "reclaim",
        "zram", "memoryhigh", "memorymax", "memoryswapmax", "kernel", "ring0", "dmesg",
        "swappiness", "paginacion", "memoria fisica", "thrashing", "sigkill",
    ),
    "llm_inference": (
        "ollama", "vram", "gpu", "cuda", "nvenc", "tokens", "gguf", "temporalbrain",
        "inferencia", "llm", "embedding", "embeddings", "vector", "vectores", "bm25",
        "rag", "ragvault", "anisotropia", "coseno", "contexto 32k", "latencia",
    ),
    "network_perimeter": (
        "wifi", "cloudflare", "socket", "sockets", "puerto", "puertos", "vpn", "nftables",
        "iptables", "tls", "mtls", "ssh", "dns", "http", "https", "tcp", "udp",
        "conexion", "red", "firewall", "tailscale", "tunel cloudflare", "0 0 0 0", "ip",
    ),
    "voice_audio": (
        "whisper", "tts", "stt", "audio", "voz", "cortana", "pipewire", "ffmpeg",
        "tapo", "c310", "ollama_voice", "sintesis vocal", "microfono", "altavoces",
    ),
    "security_hardening": (
        "vulnerabilidad", "cve", "jwt", "auth", "autenticacion", "permisos", "aegis",
        "shield", "zero trust", "cifrado", "secreto", "atacante", "privilegios",
    ),
    "akashic_causality": (
        "akashic", "akasico", "akashico", "boveda", "deep_memory_vault", "grafo causal",
        "causal", "causalidad", "invarianza", "sintropia", "entropia", "chronovision",
        "transferencia cognitiva", "patrones causales", "flecha del tiempo",
    ),
    "quantum_physics": (
        "cuantico", "cuantica", "barrera", "paquete de onda", "tunel cuantico",
        "alcubierre", "relatividad", "espacio temporal", "espacio tiempo", "tensor",
        "fisica de barrera", "schrodinger", "bohr", "superluminico",
    ),
    "chronovision_dynamics": (
        "chronovision", "chronovideo", "chronogenesis", "lorenz", "rossler",
        "mandelbrot", "fractal", "atractor", "animacion 3d", "animacion 2d", "galaxia",
    ),
    "sacred_geometry": (
        "metatron", "mandala", "flor de la vida", "fibonacci", "espiral aurea",
        "geometria sagrada", "morfogenico", "morfogenica",
    ),
    "storage_sqlite": (
        "sqlite", "wal", "vacuum", "incremental_vacuum", "fts5", "compactacion",
        "freelist", "indice", "indices", "btrfs", "nvme", "auto_vacuum", "checkpoint",
    ),
}

# Señales de intención causal en consultas y eventos
_INTENT_PATTERNS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("intent:diagnosis", ("error", "fallo", "crash", "timeout", "oom", "sigkill", "latencia", "degradacion", "causa", "provoca", "dispara", "bucle")),
    ("intent:mitigation", ("mitiga", "reduce", "resuelve", "corrige", "optimiza", "compacta", "endurece", "previene", "estabiliza", "fix")),
    ("intent:synthesis", ("chronovision", "chronovideo", "render", "animacion", "dibuja", "grafica", "sintetiza", "simulacion")),
)


def _compact_entity_slug(phrase: str, max_tokens: int = 3) -> str:
    """Reduce un sintagma causal a un slug canónico corto (1-3 tokens informativos) para indexación."""
    norm = normalize_causal_key(phrase)
    if not norm:
        return ""
    toks = [t for t in norm.split() if len(t) >= 3 and t not in _SPAN_STOPWORDS]
    if not toks:
        toks = [t for t in norm.split() if len(t) >= 2]
    if not toks:
        return ""
    return "_".join(toks[:max_tokens])[:48]


def infer_chronovision_causal_tags(
    content: str = "",
    *,
    meta: Optional[Dict[str, Any]] = None,
    source: str = "",
    chronovision_topic: str = "",
) -> List[Dict[str, Any]]:
    """
    Capa de inferencia causal de ChronoVision: traduce temas/artefactos/fenómenos de
    ChronoVisionEngine a etiquetas causales tipadas (fenómeno, mecanismo, efecto, dominio).
    """
    meta_d = dict(meta or {})
    norm_txt = normalize_causal_key(content[:4096])
    topics_found: List[str] = []

    explicit_topic = normalize_causal_key(
        str(chronovision_topic or meta_d.get("chronovision_topic") or meta_d.get("video_type") or "")
    ).replace(" ", "_")
    if explicit_topic and explicit_topic in CHRONOVISION_CAUSAL_ONTOLOGY:
        topics_found.append(explicit_topic)

    # Detectar artefactos chronovideo_<topic>_<epoch>.mp4 en meta o texto
    for cand in (
        str(meta_d.get("chronovision_artifact") or ""),
        str(meta_d.get("file_path") or ""),
        str(content or "")[:1024],
    ):
        m = CHRONOVISION_ARTIFACT_RE.search(cand)
        if m:
            t = str(m.group("topic") or "").strip().lower()
            if t in CHRONOVISION_CAUSAL_ONTOLOGY and t not in topics_found:
                topics_found.append(t)

    # Detectar menciones explícitas de fenómenos de la ontología en texto normalizado
    padded = f" {norm_txt} "
    for topic, spec in CHRONOVISION_CAUSAL_ONTOLOGY.items():
        if topic in topics_found:
            continue
        for kw in spec["keywords"]:
            if f" {kw} " in padded:
                topics_found.append(topic)
                break

    tags: List[Dict[str, Any]] = []
    seen_t: Set[str] = set()

    def _add(tag: str, role: str, rel: str, conf: float, dom: str) -> None:
        if tag and tag not in seen_t:
            seen_t.add(tag)
            tags.append({
                "tag": tag,
                "role": role,
                "relation": rel,
                "confidence": round(float(conf), 3),
                "domain": dom,
            })

    is_cv_source = "chrono" in str(source or "").lower() or bool(meta_d.get("chronovision_ts"))
    if is_cv_source:
        _add("domain:chronovision_dynamics", "domain", "chronovision", 0.90, "chronovision_dynamics")

    for topic in topics_found[:3]:
        spec = CHRONOVISION_CAUSAL_ONTOLOGY[topic]
        dom = str(spec["domain"])
        _add(f"cv:{topic}", "phenomenon", "chronovision", 0.94, dom)
        _add(f"mech:{spec['mechanism']}", "mechanism", "chronovision", 0.88, dom)
        _add(f"effect:{spec['effect']}", "effect", "causa", 0.84, dom)
        _add(f"domain:{dom}", "domain", "chronovision", 0.88, dom)

    return tags


class CausalIndexer:
    """
    Motor de indexación y reranking causal para DeepMemoryVault (COEV-20261207-BAE645).

    Etiqueta vectores con tags causales inferidos (`cause:`, `effect:`, `rel:`, `cv:`, `mech:`,
    `domain:`, `intent:`), expande enlaces causales desde `knowledge_relations` y la ontología
    ChronoVision, y penaliza colisiones léxicas irrelevantes de dominios incompatibles.
    """

    def infer_tags(
        self,
        content: str,
        *,
        meta: Optional[Dict[str, Any]] = None,
        source: str = "",
        chronovision_topic: str = "",
        max_tags: int = 16,
    ) -> List[Dict[str, Any]]:
        """Infiere etiquetas causales estructuradas para un evento o consulta."""
        if not content and not meta and not chronovision_topic:
            return []
        meta_d = dict(meta or {})
        norm_txt = normalize_causal_key(content[:4096])
        padded = f" {norm_txt} "

        tag_map: Dict[str, Dict[str, Any]] = {}

        def _upsert(tag: str, role: str, relation: str, confidence: float, domain: str) -> None:
            if not tag:
                return
            prev = tag_map.get(tag)
            if prev is None or confidence > prev["confidence"]:
                tag_map[tag] = {
                    "tag": tag,
                    "role": role,
                    "relation": relation,
                    "confidence": round(min(0.99, max(0.1, float(confidence))), 3),
                    "domain": domain,
                }

        # 1. Inferencia de dominios causales con poda de ruido por dominio dominante
        domain_hits: List[Tuple[int, str]] = []
        for dom, keywords in CAUSAL_DOMAIN_SIGNATURES.items():
            hits = 0
            for kw in keywords:
                if f" {kw} " in padded:
                    # Locuciones técnicas compuestas aportan el doble de especificidad que palabras polisémicas
                    hits += 2 if " " in kw else 1
            if hits > 0:
                domain_hits.append((hits, dom))
        domain_hits.sort(reverse=True)
        primary_domain = domain_hits[0][1] if domain_hits else ""
        top_hits = domain_hits[0][0] if domain_hits else 0
        for idx_d, (hits, dom) in enumerate(domain_hits[:3]):
            # Descartar colisiones accidentales de 1 palabra (ej. "red"/"conexión") frente a un dominio claramente dominante
            if idx_d > 0 and top_hits >= 3 and hits < max(2, int(top_hits * 0.45)):
                continue
            conf = min(0.95, 0.58 + 0.10 * hits)
            _upsert(f"domain:{dom}", "domain", "", conf, dom)

        # 2. Capa de inferencia causal de ChronoVision
        cv_tags = infer_chronovision_causal_tags(
            content,
            meta=meta_d,
            source=source,
            chronovision_topic=chronovision_topic,
        )
        for ct in cv_tags:
            if not primary_domain and ct.get("domain"):
                primary_domain = str(ct["domain"])
            _upsert(ct["tag"], ct["role"], ct["relation"], ct["confidence"], ct["domain"])

        # 3. Minería O(N) de tripletas causales dirigidas en el texto
        triples = mine_causal_triples_from_text(content, max_triples=4, min_confidence=0.65)
        for tr in triples:
            c_slug = _compact_entity_slug(tr["cause"])
            e_slug = _compact_entity_slug(tr["effect"])
            rel = str(tr["relation"])
            conf = float(tr["confidence"])
            dom = primary_domain or "akashic_causality"
            if c_slug:
                _upsert(f"cause:{c_slug}", "cause", rel, conf, dom)
            if e_slug:
                _upsert(f"effect:{e_slug}", "effect", rel, conf, dom)
            _upsert(f"rel:{rel}", "mechanism", rel, round(conf * 0.85, 3), dom)

        # 4. Etiquetas de intención causal (diagnóstico / mitigación / síntesis)
        for intent_tag, cues in _INTENT_PATTERNS:
            c_hits = sum(1 for c in cues if f" {c} " in padded)
            if c_hits > 0:
                _upsert(
                    intent_tag,
                    "intent",
                    "",
                    min(0.85, 0.55 + 0.10 * c_hits),
                    primary_domain,
                )

        # 5. Si meta declara categoría o etiquetas explícitas, incorporarlas como señales de dominio
        cat = normalize_causal_key(str(meta_d.get("category") or "")).replace(" ", "_")
        if cat and len(cat) >= 3:
            _upsert(f"cat:{cat}", "category", "", 0.72, primary_domain)

        ranked = sorted(tag_map.values(), key=lambda r: (r["confidence"], r["role"] != "intent"), reverse=True)
        return ranked[: max(1, int(max_tags))]

    @staticmethod
    def expand_ontology_links(tags: Sequence[Dict[str, Any]]) -> Dict[str, float]:
        """Expande enlaces causales 1-salto usando la ontología dinámica de ChronoVision."""
        linked: Dict[str, float] = {}
        for rec in tags:
            t = str(rec.get("tag") or "")
            if t.startswith("cv:"):
                topic = t[3:]
                spec = CHRONOVISION_CAUSAL_ONTOLOGY.get(topic)
                if spec:
                    for lk in spec.get("links", ()):
                        linked[lk] = max(linked.get(lk, 0.0), 0.75)
                    linked[f"mech:{spec['mechanism']}"] = max(linked.get(f"mech:{spec['mechanism']}", 0.0), 0.85)
                    linked[f"effect:{spec['effect']}"] = max(linked.get(f"effect:{spec['effect']}", 0.0), 0.80)
        return linked

    @staticmethod
    def serialize_tags(tags: Sequence[Dict[str, Any]]) -> str:
        """Serializa etiquetas causales en JSON compacto para almacenar junto al vector."""
        compact = [
            {
                "t": str(r.get("tag") or ""),
                "r": str(r.get("role") or "domain"),
                "c": round(float(r.get("confidence") or 0.7), 3),
                "d": str(r.get("domain") or ""),
            }
            for r in tags
            if r.get("tag")
        ]
        return json.dumps(compact, ensure_ascii=False, separators=(",", ":"))

    @staticmethod
    def deserialize_tags(raw: Any) -> List[Dict[str, Any]]:
        """Deserializa la columna compacta `causal_tags` a diccionarios normalizados."""
        if not raw:
            return []
        if isinstance(raw, list):
            items = raw
        else:
            try:
                items = json.loads(str(raw))
            except Exception:
                return []
        out: List[Dict[str, Any]] = []
        for it in items:
            if not isinstance(it, dict):
                continue
            tag = str(it.get("t") or it.get("tag") or "")
            if not tag:
                continue
            out.append({
                "tag": tag,
                "role": str(it.get("r") or it.get("role") or "domain"),
                "confidence": float(it.get("c") or it.get("confidence") or 0.7),
                "domain": str(it.get("d") or it.get("domain") or ""),
            })
        return out

    @staticmethod
    def _tag_role_weight(tag: str) -> float:
        if tag.startswith(("cause:", "effect:", "cv:")):
            return 1.45
        if tag.startswith(("mech:", "rel:")):
            return 1.20
        if tag.startswith("domain:"):
            return 1.15
        if tag.startswith("intent:"):
            return 0.70
        return 0.85

    def score_causal_alignment(
        self,
        query_tags: Sequence[Dict[str, Any]],
        candidate_tags: Sequence[Dict[str, Any]],
        *,
        linked_tags: Optional[Dict[str, float]] = None,
    ) -> Dict[str, Any]:
        """
        Calcula la alineación causal en [0, 1] y detecta incoherencia de dominio para suprimir
        colisiones léxicas irrelevantes (p. ej. "túnel cuántico" en consulta de "túnel de red").
        """
        if not query_tags:
            return {
                "causal_score": 0.5,
                "domain_coherent": True,
                "domain_conflict": False,
                "matched_tags": [],
                "linked_hits": [],
                "relevance_multiplier": 1.0,
            }

        q_map = {str(r["tag"]): float(r.get("confidence", 0.7)) for r in query_tags if r.get("tag")}
        c_map = {str(r["tag"]): float(r.get("confidence", 0.7)) for r in candidate_tags if r.get("tag")}
        link_map = dict(linked_tags or {})

        q_domains = {t[7:] for t in q_map if t.startswith("domain:")}
        c_domains = {t[7:] for t in c_map if t.startswith("domain:")}
        # Dominios también inferidos desde el campo domain de tags causales fuertes
        for r in query_tags:
            if r.get("domain"):
                q_domains.add(str(r["domain"]))
        for r in candidate_tags:
            if r.get("domain"):
                c_domains.add(str(r["domain"]))

        # Afinidad entre dominios físicamente hermanos (ChronoVision <-> Geometría Sagrada <-> Akashic)
        _SISTER_DOMAINS: Dict[str, Set[str]] = {
            "chronovision_dynamics": {"sacred_geometry", "quantum_physics", "temporal_causality", "akashic_causality"},
            "sacred_geometry": {"chronovision_dynamics", "akashic_causality"},
            "temporal_causality": {"chronovision_dynamics", "akashic_causality", "quantum_physics"},
            "akashic_causality": {"chronovision_dynamics", "temporal_causality", "llm_inference", "storage_sqlite"},
            "kernel_memory": {"llm_inference", "voice_audio", "storage_sqlite"},
            "llm_inference": {"kernel_memory", "akashic_causality", "voice_audio"},
            "network_perimeter": {"security_hardening"},
            "security_hardening": {"network_perimeter"},
        }

        domain_overlap = bool(q_domains & c_domains)
        sister_overlap = False
        if not domain_overlap and q_domains and c_domains:
            for qd in q_domains:
                if _SISTER_DOMAINS.get(qd, set()) & c_domains:
                    sister_overlap = True
                    break

        domain_conflict = bool(q_domains and c_domains and not domain_overlap and not sister_overlap)
        domain_coherent = not domain_conflict

        # 1. Solapamiento directo ponderado por rol causal
        matched_tags: List[str] = []
        matched_w = 0.0
        total_q_w = 0.0
        for qt, q_conf in q_map.items():
            rw = self._tag_role_weight(qt) * q_conf
            total_q_w += rw
            if qt in c_map:
                matched_tags.append(qt)
                matched_w += rw * min(1.0, c_map[qt] + 0.15)
            elif qt.startswith(("cause:", "effect:")):
                # Coincidencia cruzada causa <-> efecto (una cadena causal conecta efecto A con causa A)
                stem = qt.split(":", 1)[1]
                alt = f"effect:{stem}" if qt.startswith("cause:") else f"cause:{stem}"
                if alt in c_map:
                    matched_tags.append(f"{qt}~{alt}")
                    matched_w += rw * 0.90

        direct_score = (matched_w / total_q_w) if total_q_w > 1e-9 else 0.0

        # 2. Enlaces causales indirectos (1-salto vía knowledge_relations / ontología ChronoVision)
        linked_hits: List[str] = []
        link_acc = 0.0
        for lt, lw in link_map.items():
            if lt in c_map and lt not in matched_tags:
                linked_hits.append(lt)
                link_acc += lw * c_map[lt]
        link_score = min(1.0, link_acc / 1.5) if link_acc > 0 else 0.0

        # 3. Combinación final + multiplicador de supresión de ruido
        dom_bonus = 1.0 if domain_overlap else (0.72 if sister_overlap else (0.40 if not c_domains else 0.05))
        causal_score = min(1.0, 0.55 * direct_score + 0.25 * link_score + 0.20 * dom_bonus)

        if domain_conflict:
            relevance_multiplier = 0.30
            causal_score *= 0.25
        elif q_domains and not c_map:
            # Documento sin ninguna etiqueta causal/dominio (ej. saludo genérico o ruido) frente a consulta técnica
            relevance_multiplier = 0.55
            causal_score *= 0.45
        elif matched_tags or linked_hits:
            relevance_multiplier = min(1.25, 1.0 + 0.12 * len(matched_tags) + 0.08 * len(linked_hits))
        else:
            relevance_multiplier = 0.85

        return {
            "causal_score": round(min(1.0, max(0.0, causal_score)), 4),
            "domain_coherent": domain_coherent,
            "domain_conflict": domain_conflict,
            "matched_tags": matched_tags[:8],
            "linked_hits": linked_hits[:6],
            "relevance_multiplier": round(relevance_multiplier, 4),
        }


def infer_causal_tags(
    content: str,
    *,
    meta: Optional[Dict[str, Any]] = None,
    source: str = "",
    chronovision_topic: str = "",
    max_tags: int = 16,
) -> List[Dict[str, Any]]:
    """Fachada funcional para inferir etiquetas causales sobre texto/eventos/consultas."""
    return CausalIndexer().infer_tags(
        content,
        meta=meta,
        source=source,
        chronovision_topic=chronovision_topic,
        max_tags=max_tags,
    )

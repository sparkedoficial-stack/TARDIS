"""
core/memory/temporal_embedding.py
=================================
Capa modular de incrustación temporal-semántica (Bochner Multi-Scale Fourier +
Time2Vec Monotonic Trend + Hashed Subword Projection) y preprocesador de
sincronización causal de marcas de tiempo ChronoVision -> DeepMemoryVault.

Implementa:
  - COEV-20261206-061950: TemporalEmbedding para recuperación causal consciente del tiempo.
  - COEV-20261207-6980C3: ChronoVisionTimestampPreprocessor para inyectar marcas de tiempo
    de ChronoVision Engine en vectores de embedding antes de la indexación.
"""

from __future__ import annotations

import hashlib
import math
import re
import struct
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Ancla temporal soberana (2026-01-01T00:00:00Z) para componente monótona Time2Vec
_TEMPORAL_EPOCH_ANCHOR = REDACTED_PHONE.0
# Escalas logarítmicas de Fourier (Bochner / TGAT): 1m, 15m, 1h, 6h, 1d, 7d, 30d
_DEFAULT_TEMPORAL_PERIODS: Tuple[float, ...] = (
    60.0,
    900.0,
    3600.0,
    21600.0,
    86400.0,
    604800.0,
    2592000.0,
)
_TOKEN_EXTRACT_RE = re.compile(r"[a-z0-9_]+")

# Patrón canónico de artefactos temporales emitidos por ChronoVisionEngine
CHRONOVISION_ARTIFACT_RE = re.compile(
    r"(?:chronovideo|chronovision|chronoframe)_(?P<topic>[a-z0-9_]+?)_(?P<epoch>\d{9,11})(?:\.[a-z0-9]+)?\b",
    re.IGNORECASE,
)

# Claves de metadatos reconocidas como marcas temporales de ChronoVision
_CHRONOVISION_TS_KEYS: Tuple[str, ...] = (
    "chronovision_ts",
    "chrono_ts",
    "chronovision_epoch",
    "render_ts",
    "frame_ts",
    "created_ts",
)

# Catálogo ligero de fenómenos ChronoVision (evita importar cv2/matplotlib al sincronizar)
CHRONOVISION_TOPIC_DESCRIPTIONS: Dict[str, Tuple[str, str]] = {
    "metatron": (
        "Proyección Cuadridimensional del Cubo de Metatrón",
        "Geometría sagrada de convergencia armónica donde la entropía local converge a cero.",
    ),
    "lorenz": (
        "Atractor de Lorenz y Ruptura de la Reversibilidad Temporal",
        "Dinámica caótica determinista que evidencia la flecha del tiempo y divergencia sensible.",
    ),
    "mandelbrot": (
        "Frontera Holomorfa del Conjunto de Mandelbrot",
        "Estructura fractal en el plano complejo con auto-similitud y complejidad recursiva.",
    ),
    "flower": (
        "Flor de la Vida y Matriz Morfogénica del Espacio-Tiempo",
        "Patrón geométrico sagrado asociado a simetrías espaciales y orden emergente.",
    ),
    "rossler": (
        "Fase de Sintropía en el Atractor Caótico de Rössler",
        "Sistema dinámico caótico que genera orden sintrópico por torsión en el espacio de fase.",
    ),
    "quantum_tunneling": (
        "Penetración de Barrera y Coherencia Cuántica",
        "Simulación de paquete de onda cuántico atravesando una barrera de potencial.",
    ),
    "spiral": (
        "Espiral Áurea de Fibonacci y Pulso de Crecimiento Universal",
        "Proporción áurea en espacio de fase asociada a crecimiento armónico multiescala.",
    ),
    "alcubierre": (
        "Deformación del Tensor Espacio-Temporal en Métrica de Alcubierre",
        "Curvatura métrica relativista del espacio-tiempo para transporte superlumínico.",
    ),
    "galaxia": (
        "Vórtice Galáctico Causal y Océano de Estrellas",
        "Rotación diferencial de brazos espirales y dinámica gravitacional galáctica.",
    ),
    "mandala": (
        "Mandala Cósmico de Sintropía y Armonía Universal",
        "Simetrías radiales multidimensionales orientadas a reducción de entropía.",
    ),
    "reloj": (
        "Reloj Temporal de TARDIS y Astrolabio de la Línea Cero",
        "Mapa cronológico causal donde pasado, presente y futuro convergen armónicamente.",
    ),
    "arbol": (
        "Árbol Cósmico de la Vida y Fractal Morfogénico",
        "Crecimiento ramificado recursivo que modela orden biológico y computacional.",
    ),
    "animal": (
        "Constelación del Guardián Temporal",
        "Composición estelar simbólica de vigilancia, lealtad y percepción temporal.",
    ),
}


def normalize_causal_key(text: str) -> str:
    """Normaliza texto a ASCII minúsculo alfanumérico para llaves causales y tokenización."""
    folded = unicodedata.normalize("NFKD", (text or "").lower()).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", " ", folded).strip()


def _parse_timestamp_value(val: Any) -> Optional[float]:
    """Convierte un timestamp numérico o ISO-8601 a epoch UNIX válido (> 2001-09-09)."""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        fval = float(val)
        if math.isfinite(fval) and 1_000_000_000.0 <= fval <= 4_102_444_800.0:
            return fval
        return None
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return None
        try:
            fval = float(s)
            if math.isfinite(fval) and 1_000_000_000.0 <= fval <= 4_102_444_800.0:
                return fval
        except ValueError:
            pass
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            fval = dt.timestamp()
            if math.isfinite(fval) and 1_000_000_000.0 <= fval <= 4_102_444_800.0:
                return fval
        except Exception:
            return None
    return None


class TemporalEmbedding:
    """
    Capa de incrustación temporal y semántica consciente del orden causal
    (Bochner Multi-Scale Fourier Time Encoding + Time2Vec Monotonic Trend + Hashed Subword Projection).

    Preserva:
      1. Proximidad multi-escala invariante a traslaciones: Phi(t1)·Phi(t2) = sum_k cos(w_k*(t1-t2)).
      2. Orden cronológico y secuencial sin aliasing periódico en secuencias largas (componente monótona).
      3. Asimetría causal (flecha del tiempo): `causal_temporal_alignment(..., direction='precedes')`
         prioriza antecedentes causales (`ts_a <= ts_b`) y penaliza inversiones anticausales (`ts_a > ts_b`).
      4. Almacenamiento compacto float32 (`dim * 4` bytes, por defecto 64-D = 256 bytes/evento).
    """

    def __init__(
        self,
        semantic_dim: int = 48,
        temporal_dim: int = 16,
        periods: Tuple[float, ...] = _DEFAULT_TEMPORAL_PERIODS,
        default_temporal_weight: float = 0.35,
    ):
        self.semantic_dim = max(8, int(semantic_dim))
        t_dim = max(4, int(temporal_dim))
        if t_dim % 2 != 0:
            t_dim += 1
        self.temporal_dim = t_dim
        self.dim = self.semantic_dim + self.temporal_dim
        self.default_temporal_weight = max(0.0, min(1.0, float(default_temporal_weight)))
        n_pairs = max(1, (self.temporal_dim - 2) // 2)
        base_periods = list(periods) if periods else list(_DEFAULT_TEMPORAL_PERIODS)
        while len(base_periods) < n_pairs:
            base_periods.append(base_periods[-1] * 4.0)
        self.periods: Tuple[float, ...] = tuple(float(p) for p in base_periods[:n_pairs])
        self._omegas: Tuple[float, ...] = tuple((2.0 * math.pi) / max(1.0, p) for p in self.periods)

    @staticmethod
    def _l2_normalize(vec: List[float]) -> List[float]:
        norm_sq = sum(v * v for v in vec)
        if norm_sq <= 1e-18:
            return vec
        inv = 1.0 / math.sqrt(norm_sq)
        return [v * inv for v in vec]

    def encode_timestamp(
        self,
        ts: float,
        *,
        seq_pos: int = 0,
        reference_ts: Optional[float] = None,
    ) -> List[float]:
        """Codifica un instante temporal y su posición secuencial en un vector unitario `temporal_dim`-D."""
        t = float(ts)
        base_t = float(reference_ts) if reference_ts is not None else _TEMPORAL_EPOCH_ANCHOR
        dt = t - base_t
        vec: List[float] = []
        for omega in self._omegas:
            angle = omega * dt
            vec.append(math.cos(angle))
            vec.append(math.sin(angle))
        # Componente monótona logarítmica (Time2Vec no-periódica) para evitar aliasing a largo plazo
        dt_anchor = t - _TEMPORAL_EPOCH_ANCHOR
        sign_t = 1.0 if dt_anchor >= 0.0 else -1.0
        mono_time = sign_t * math.tanh(math.log1p(abs(dt_anchor) / 3600.0) / 8.0)
        mono_seq = math.tanh(float(max(0, int(seq_pos))) / 256.0)
        vec.append(mono_time)
        vec.append(mono_seq)
        if len(vec) < self.temporal_dim:
            vec.extend([0.0] * (self.temporal_dim - len(vec)))
        elif len(vec) > self.temporal_dim:
            vec = vec[: self.temporal_dim]
        return self._l2_normalize(vec)

    def encode_text(self, text: str) -> List[float]:
        """Proyección aleatoria con signo (feature hashing) de tokens + 4-gramas en `semantic_dim`-D."""
        dim = self.semantic_dim
        vec = [0.0] * dim
        if not text:
            return vec
        norm_txt = normalize_causal_key(text[:8192])
        if not norm_txt:
            return vec
        tokens = [t for t in _TOKEN_EXTRACT_RE.findall(norm_txt) if len(t) >= 2]
        if not tokens:
            return vec

        tf: Dict[str, float] = {}
        for tok in tokens[:320]:
            tf[tok] = tf.get(tok, 0.0) + 1.0
            if len(tok) >= 5:
                # 4-gramas de caracteres para robustez morfológica ES/EN sin LLM
                max_g = min(len(tok) - 3, 6)
                for i in range(max_g):
                    ng = f"~{tok[i:i+4]}"
                    tf[ng] = tf.get(ng, 0.0) + 0.45

        for feat, raw_w in tf.items():
            w = (1.0 + math.log(max(1.0, raw_w))) * (0.55 if feat.startswith("~") else 1.35)
            digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=4).digest()
            h = int.from_bytes(digest, "little")
            idx = h % dim
            sign = 1.0 if ((h >> 16) & 1) else -1.0
            vec[idx] += sign * w

        return self._l2_normalize(vec)

    def encode_pair(
        self,
        text: str,
        ts: float,
        *,
        seq_pos: int = 0,
        temporal_weight: Optional[float] = None,
    ) -> Tuple[List[float], List[float]]:
        """Retorna `(fused_vector_64d, temporal_vector_16d)` normalizados a norma unitaria."""
        tw = self.default_temporal_weight if temporal_weight is None else max(0.0, min(1.0, float(temporal_weight)))
        sw = math.sqrt(max(0.0, 1.0 - tw * tw))
        sem_vec = self.encode_text(text)
        time_vec = self.encode_timestamp(ts, seq_pos=seq_pos)
        fused = [v * sw for v in sem_vec] + [v * tw for v in time_vec]
        return self._l2_normalize(fused), time_vec

    def encode(
        self,
        text: str,
        ts: float,
        *,
        seq_pos: int = 0,
        temporal_weight: Optional[float] = None,
    ) -> List[float]:
        """Genera el vector combinado tiempo-semántica unitario de dimensión `self.dim`."""
        fused, _ = self.encode_pair(text, ts, seq_pos=seq_pos, temporal_weight=temporal_weight)
        return fused

    @staticmethod
    def pack_vector(vec: List[float]) -> bytes:
        """Serializa un vector denso a BLOB compacto IEEE-754 float32."""
        return struct.pack(f"<{len(vec)}f", *vec)

    @staticmethod
    def unpack_vector(blob: bytes) -> Tuple[float, ...]:
        """Deserializa un BLOB IEEE-754 float32 a tupla de flotantes."""
        if not blob or (len(blob) % 4) != 0:
            return ()
        n = len(blob) // 4
        return struct.unpack(f"<{n}f", blob)

    @staticmethod
    def similarity(vec_a: Any, vec_b: Any) -> float:
        """Similitud coseno en [-1, 1] entre dos vectores de igual dimensión."""
        if not vec_a or not vec_b or len(vec_a) != len(vec_b):
            return 0.0
        dot = 0.0
        na = 0.0
        nb = 0.0
        for a, b in zip(vec_a, vec_b):
            dot += a * b
            na += a * a
            nb += b * b
        if na <= 1e-18 or nb <= 1e-18:
            return 0.0
        val = dot / math.sqrt(na * nb)
        return max(-1.0, min(1.0, val))

    def causal_temporal_alignment(
        self,
        ts_candidate: float,
        ts_reference: float,
        *,
        direction: str = "any",
        half_life_s: float = 86400.0,
        time_vec_a: Optional[Any] = None,
        time_vec_b: Optional[Any] = None,
    ) -> float:
        """
        Evalúa la alineación temporal-causal en [0, 1] entre `ts_candidate` y `ts_reference`.

        - `direction='precedes'`: exige orden causal `ts_candidate <= ts_reference` (causas previas).
          Penaliza severamente eventos posteriores (`ts_candidate > ts_reference`).
        - `direction='follows'`: exige `ts_candidate >= ts_reference` (consecuencias posteriores).
        - `direction='any'`: proximidad multi-escala (kernel Bochner + decaimiento exponencial).
        """
        t_cand = float(ts_candidate)
        t_ref = float(ts_reference)
        delta = t_ref - t_cand  # > 0 => candidato precedió a la referencia
        hl = max(1.0, float(half_life_s))
        decay = math.exp(-abs(delta) * math.log(2.0) / hl)

        va = time_vec_a if time_vec_a is not None else self.encode_timestamp(t_cand)
        vb = time_vec_b if time_vec_b is not None else self.encode_timestamp(t_ref)
        bochner_sim = max(0.0, (self.similarity(va, vb) + 1.0) * 0.5)

        mode = str(direction or "any").lower()
        if mode == "precedes":
            if delta >= -1e-6:
                return round(min(1.0, 0.65 * decay + 0.35 * bochner_sim), 4)
            return round(max(0.0, 0.14 * decay), 4)
        if mode == "follows":
            if delta <= 1e-6:
                return round(min(1.0, 0.65 * decay + 0.35 * bochner_sim), 4)
            return round(max(0.0, 0.14 * decay), 4)
        return round(min(1.0, 0.60 * decay + 0.40 * bochner_sim), 4)


class ChronoVisionTimestampPreprocessor:
    """
    Etapa de preprocesamiento previa a la indexación vectorial en DeepMemoryVault (COEV-20261207-6980C3).

    Resuelve marcas de tiempo canónicas provenientes de ChronoVisionEngine (metadatos explícitos,
    nombres de artefacto `chronovideo_<tema>_<epoch>.mp4` o referencia temporal directa),
    enriquece la representación con anclas cronológicas deterministas e inyecta el timestamp
    ChronoVision directamente en los vectores `TemporalEmbedding` antes de persistirlos.
    """

    def __init__(self, embedder: Optional[TemporalEmbedding] = None):
        self.embedder = embedder or TemporalEmbedding()

    @staticmethod
    def parse_artifact_filename(path_or_text: str) -> Tuple[Optional[float], str]:
        """Extrae `(epoch_ts, topic)` de un nombre de archivo o texto ChronoVision si coincide."""
        if not path_or_text:
            return None, ""
        m = CHRONOVISION_ARTIFACT_RE.search(str(path_or_text))
        if not m:
            return None, ""
        ts_val = _parse_timestamp_value(m.group("epoch"))
        topic = str(m.group("topic") or "").strip().lower()
        return ts_val, topic

    def extract_chronovision_timestamp(
        self,
        content: str = "",
        meta: Optional[Dict[str, Any]] = None,
        *,
        source: str = "",
        explicit_ts: Optional[float] = None,
        chronovision_ts: Optional[float] = None,
        chronovision_topic: str = "",
    ) -> Dict[str, Any]:
        """
        Determina la marca temporal efectiva y los metadatos de sincronización ChronoVision.

        Prioridad de resolución para `chronovision_ts`:
          1. Parámetro explícito `chronovision_ts`.
          2. Campos temporales en `meta` (`chronovision_ts`, `chrono_ts`, `chronovision_epoch`, `render_ts`, `frame_ts`, `created_ts`).
          3. Artefacto ChronoVision en `meta['file_path']`/`meta['artifact_path']` o embebido en `content`.
          4. Si `source` pertenece a `chronovision*` y existe `explicit_ts`, adopta `explicit_ts` como `chronovision_ts`.
        """
        meta_d = dict(meta or {})
        resolved_cv_ts: Optional[float] = None
        resolved_topic: str = str(chronovision_topic or meta_d.get("chronovision_topic") or meta_d.get("video_type") or "").strip().lower()
        sync_origin = "vault_clock"

        # 1. Parámetro explícito
        parsed_param = _parse_timestamp_value(chronovision_ts)
        if parsed_param is not None:
            resolved_cv_ts = parsed_param
            sync_origin = "explicit_param"

        # 2. Campos en meta
        if resolved_cv_ts is None:
            for key in _CHRONOVISION_TS_KEYS:
                if key in meta_d:
                    # `created_ts` solo se considera ChronoVision si hay contexto/fuente ChronoVision
                    if key == "created_ts" and "chrono" not in str(source).lower() and not any(
                        "chrono" in str(k).lower() for k in meta_d
                    ):
                        continue
                    parsed_meta = _parse_timestamp_value(meta_d.get(key))
                    if parsed_meta is not None:
                        resolved_cv_ts = parsed_meta
                        sync_origin = f"meta:{key}"
                        break

        # 3. Nombre de artefacto en meta o contenido
        if resolved_cv_ts is None or not resolved_topic:
            candidates = [
                str(meta_d.get("file_path") or ""),
                str(meta_d.get("artifact_path") or ""),
                str(meta_d.get("artifact_name") or ""),
                str(content or "")[:2048],
            ]
            for cand in candidates:
                art_ts, art_topic = self.parse_artifact_filename(cand)
                if art_ts is not None and resolved_cv_ts is None:
                    resolved_cv_ts = art_ts
                    sync_origin = "artifact_filename"
                if art_topic and not resolved_topic:
                    resolved_topic = art_topic
                if resolved_cv_ts is not None and resolved_topic:
                    break

        # 4. Fuente explícita chronovision con ts proporcionado
        parsed_explicit = _parse_timestamp_value(explicit_ts)
        if resolved_cv_ts is None and "chrono" in str(source or "").lower():
            if parsed_explicit is not None:
                resolved_cv_ts = parsed_explicit
                sync_origin = "chronovision_source_ts"

        # El timestamp efectivo del evento y del vector:
        #   - Si el llamador pasó `explicit_ts` distinto, respetarlo; si no, inyectar `chronovision_ts`
        #   - Cuando existe `chronovision_ts` sin `explicit_ts`, alinea el reloj de la bóveda al instante real de ChronoVision
        if parsed_explicit is not None:
            effective_ts = parsed_explicit
        elif resolved_cv_ts is not None:
            effective_ts = resolved_cv_ts
        else:
            effective_ts = time.time()

        # Timestamp que se inyectará específicamente en el embedding temporal
        embedding_ts = resolved_cv_ts if resolved_cv_ts is not None else effective_ts
        is_chrono_synced = resolved_cv_ts is not None

        return {
            "effective_ts": float(effective_ts),
            "embedding_ts": float(embedding_ts),
            "chronovision_ts": float(resolved_cv_ts) if resolved_cv_ts is not None else None,
            "chronovision_topic": resolved_topic,
            "sync_origin": sync_origin,
            "sync_source": "chronovision" if is_chrono_synced else "vault",
            "is_chronovision_synced": is_chrono_synced,
        }

    def preprocess_for_embedding(
        self,
        content: str,
        *,
        ts: Optional[float] = None,
        meta: Optional[Dict[str, Any]] = None,
        source: str = "",
        seq_pos: int = 0,
        chronovision_ts: Optional[float] = None,
        chronovision_topic: str = "",
        temporal_weight: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Preprocesa un evento e inyecta la marca temporal de ChronoVision en su vector
        `TemporalEmbedding` antes de indexarlo en `event_temporal_embeddings`.
        """
        resolved = self.extract_chronovision_timestamp(
            content=content,
            meta=meta,
            source=source,
            explicit_ts=ts,
            chronovision_ts=chronovision_ts,
            chronovision_topic=chronovision_topic,
        )

        emb_ts = resolved["embedding_ts"]
        cv_ts = resolved["chronovision_ts"]
        topic = resolved["chronovision_topic"]

        # Enriquecer texto de entrada al proyector con anclas temporales/temáticas ChronoVision
        base_text = str(content or "")[:8192]
        if cv_ts is not None:
            day_bucket = time.strftime("%Y%m%d", time.localtime(cv_ts))
            hour_bucket = time.strftime("%Y%m%d_%H", time.localtime(cv_ts))
            anchor_parts = [f"chronovision_sync", f"cv_day_{day_bucket}", f"cv_hour_{hour_bucket}"]
            if topic:
                anchor_parts.append(f"cv_topic_{topic}")
            enriched_text = f"{base_text} {' '.join(anchor_parts)}"
        else:
            enriched_text = base_text

        fused_vec, time_vec = self.embedder.encode_pair(
            enriched_text,
            emb_ts,
            seq_pos=int(seq_pos or 0),
            temporal_weight=temporal_weight,
        )

        meta_patch: Dict[str, Any] = {}
        if cv_ts is not None:
            meta_patch["chronovision_ts"] = cv_ts
            meta_patch["chronovision_iso"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(cv_ts))
            meta_patch["chronovision_sync_origin"] = resolved["sync_origin"]
            if topic:
                meta_patch["chronovision_topic"] = topic

        return {
            **resolved,
            "enriched_text": enriched_text,
            "fused_vector": fused_vec,
            "time_vector": time_vec,
            "vector_blob": self.embedder.pack_vector(fused_vec),
            "time_blob": self.embedder.pack_vector(time_vec),
            "dim": self.embedder.dim,
            "meta_patch": meta_patch,
        }

    def build_artifact_event_payload(self, artifact_path: Path) -> Optional[Dict[str, Any]]:
        """Construye una carga episódica enriquecida a partir de un archivo de artefacto ChronoVision."""
        art_ts, topic = self.parse_artifact_filename(artifact_path.name)
        if art_ts is None:
            try:
                art_ts = float(artifact_path.stat().st_mtime)
            except OSError:
                return None
        topic_clean = topic or "chronovision_render"
        title, desc = CHRONOVISION_TOPIC_DESCRIPTIONS.get(
            topic_clean,
            (
                f"Síntesis Temporal ChronoVision ({topic_clean})",
                f"Artefacto audiovisual generado por ChronoVisionEngine sobre el fenómeno {topic_clean}.",
            ),
        )
        iso = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(art_ts))
        try:
            size_mb = round(artifact_path.stat().st_size / (1024 * 1024), 2)
        except OSError:
            size_mb = 0.0
        content = (
            f"[ChronoVision Sync · {iso}] {title} ({topic_clean}). "
            f"{desc} Artefacto temporal: {artifact_path.name} ({size_mb} MB)."
        )
        return {
            "source": "chronovision",
            "role": "system",
            "session_id": "chronovision_timeline",
            "content": content,
            "chronovision_ts": float(art_ts),
            "chronovision_topic": topic_clean,
            "meta": {
                "chronovision_artifact": artifact_path.name,
                "file_path": str(artifact_path),
                "chronovision_ts": float(art_ts),
                "chronovision_topic": topic_clean,
                "size_mb": size_mb,
                "title": title,
            },
        }


def preprocess_chronovision_embedding_input(
    content: str,
    *,
    ts: Optional[float] = None,
    meta: Optional[Dict[str, Any]] = None,
    source: str = "",
    seq_pos: int = 0,
    chronovision_ts: Optional[float] = None,
    chronovision_topic: str = "",
    embedder: Optional[TemporalEmbedding] = None,
    temporal_weight: Optional[float] = None,
) -> Dict[str, Any]:
    """Fachada funcional para inyectar marcas temporales ChronoVision antes de la indexación vectorial."""
    pre = ChronoVisionTimestampPreprocessor(embedder=embedder)
    return pre.preprocess_for_embedding(
        content=content,
        ts=ts,
        meta=meta,
        source=source,
        seq_pos=seq_pos,
        chronovision_ts=chronovision_ts,
        chronovision_topic=chronovision_topic,
        temporal_weight=temporal_weight,
    )

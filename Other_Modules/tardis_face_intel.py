#!/usr/bin/env python3
"""
core/tardis_face_intel.py - Motor de Inteligencia Biométrica Facial TARDIS (GOD-EYE)
====================================================================================
Analiza cada individuo detectado por el centinela perimetral Tapo C310 (y cámaras
locales/web) y produce:

  • Detección y alineación facial multi-pase (OpenCV YuNet + fallback CLAHE IR/contraluz
    + SFace ONNX 128D).
  • Identidad local multi-muestra: re-identificación contra el registro de personas
    conocidas (`data/tardis_face_intel/known_persons/`) con múltiples embeddings por
    individuo (ángulos, luz día/IR) y auto-enriquecimiento adaptativo de alta confianza,
    además de agrupación persistente de visitantes desconocidos (U-0001, U-0002, ...).
  • Sanitización estricta de nombres hablados (`sanitize_person_name`) y generación de
    saludos naturales personalizados por nombre y franja horaria
    (`build_personalized_greeting`).
  • Presencia biométrica en tiempo real (`live_presence.json`) y bitácora de saludos
    (`greetings_ledger.jsonl`) compartidas con todo el ecosistema TARDIS.
  • Edad física estimada (ONNX age_googlenet, 8 rangos etarios).
  • Estado emocional (ONNX emotion-ferplus, 8 emociones FER+).
  • Estatura y distancia estimadas por geometría de cámara (modelo pinhole +
    altura/inclinación/FOV configurables).
  • Permanencia frente a la cámara (inyectada por el rastreador del centinela).
  • Expediente biométrico JSON por alerta, con recortes faciales y embedding.

No realiza búsquedas automatizadas de identidad en redes sociales ni en bases
de datos externas: la identificación positiva proviene únicamente del registro
local consentido del Arquitecto (o aprendizaje local por presentación en cámara).

CLI:
    python -m core.tardis_face_intel analyze --photo ruta.jpg
    python -m core.tardis_face_intel enroll --name "Annya May Carrillo" --age 34 --photo rostro.jpg
    python -m core.tardis_face_intel promote --unknown-id U-0001 --name "Carlos"
    python -m core.tardis_face_intel list
    python -m core.tardis_face_intel unknowns
    python -m core.tardis_face_intel forget --person-id p_0001
"""

from __future__ import annotations

import argparse
import base64
import json
import logging
import math
import os
import re
import shutil
import sys
import threading
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

logger = logging.getLogger("TARDIS.FaceIntel")
if not logger.handlers:
    _h = logging.StreamHandler(sys.stdout)
    _h.setFormatter(logging.Formatter("[%(asctime)s] [%(name)s] [%(levelname)s] %(message)s"))
    logger.addHandler(_h)
    logger.setLevel(logging.INFO)

# Clases del modelo age_googlenet (ONNX Model Zoo)
AGE_BUCKETS: Tuple[Tuple[int, int], ...] = (
    (0, 2),
    (4, 6),
    (8, 12),
    (15, 20),
    (25, 32),
    (38, 43),
    (48, 53),
    (60, 100),
)
AGE_LABELS: Tuple[str, ...] = tuple(f"{lo}-{hi}" for lo, hi in AGE_BUCKETS)

# Orden oficial del modelo emotion-ferplus (FER+)
EMOTION_LABELS: Tuple[str, ...] = (
    "neutral",
    "felicidad",
    "sorpresa",
    "tristeza",
    "enojo",
    "disgusto",
    "miedo",
    "desprecio",
)

DEFAULT_DATA_DIR = BASE_DIR / "data" / "tardis_face_intel"
LIVE_PRESENCE_FILE = DEFAULT_DATA_DIR / "live_presence.json"
GREETINGS_LEDGER_FILE = DEFAULT_DATA_DIR / "greetings_ledger.jsonl"

# ---------------------------------------------------------------------------
# Sanitización de nombres humanos y generador de saludos personalizados
# ---------------------------------------------------------------------------

_NAME_INTRO_REGEXES: Tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:me\s+llamo|mi\s+nombre\s+es|puedes\s+llamarme|ll[aá]mame|me\s+dicen|me\s+pueden\s+llamar)\s+"
        r"([a-záéíóúñü]+(?:\s+[a-záéíóúñü]+){0,2})",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:hola[,]?\s+|buenos\s+d[ií]as[,]?\s+|buenas\s+tardes[,]?\s+|buenas\s+noches[,]?\s+)?"
        r"soy\s+(?:el\s+|la\s+)?([a-záéíóúñü]+(?:\s+[a-záéíóúñü]+){0,2})",
        re.IGNORECASE,
    ),
)

_NAME_CONNECTORS = {"de", "del", "la", "las", "los", "san", "santa", "mc", "mac"}

# Tokens frecuentes de ruido ASR (Vosk/Whisper), stopwords, verbos o sustantivos genéricos
# que nunca deben guardarse como nombre propio de un individuo.
_INVALID_NAME_TOKENS = {
    "a", "acuerdo", "adelante", "adios", "agua", "ah", "ahi", "ahora", "ai", "aja", "al",
    "albaranes", "algo", "alguien", "alla", "alli", "alto", "amara", "amigo", "amiga", "anadio",
    "anonimo", "anonima", "antes", "aplicacion", "aqui", "asi", "atras", "aun", "aunque", "ay", "ayuda",
    "bajo", "basta", "bien", "bienvenido", "bienvenida", "book", "buen", "buena", "buenas",
    "bueno", "buenos", "buscar", "bye", "callate", "camara", "carreras", "casa", "casi", "cerda",
    "chao", "chau", "chica", "chico", "chile", "cinta", "claro", "comiendo", "como", "comunidad",
    "con", "cookies", "cosa", "cosas", "creen", "creo", "cual", "cuando", "cuanto", "curioso", "curiosa",
    "dale", "dar", "de", "debia", "decir", "del", "dentro", "deporte", "desconocido",
    "desconocida", "desde", "despues", "destaco", "detente", "dia", "dias", "digamos",
    "dije", "dijo", "dile", "dime", "dinero", "disculpa", "divina", "donde", "dos",
    "eh", "el", "ella", "ellas", "ellos", "en", "entendido", "entonces", "entre",
    "era", "eres", "es", "esa", "esas", "ese", "eso", "esos", "espera", "esta",
    "estaba", "estamos", "estan", "estar", "estas", "este", "esto", "estos", "estoy",
    "estudiante", "favor", "fue", "fuera", "funeraria", "general", "genial", "gente",
    "google", "gracias", "grande", "grupo", "guia", "ha", "haber", "habilitado", "habla",
    "hablar", "hace", "hacer", "hacia", "hago", "han", "has", "hasta", "hay", "haya",
    "he", "hey", "hija", "hijo", "hm", "hmm", "hola", "hombre", "hora", "horas", "hoy",
    "hubiera", "hubo", "humano", "humana", "ir", "irse", "ja", "jaja", "jefe", "jefa",
    "la", "lady", "las", "le", "lee", "les", "llamar", "llamo", "llave", "llegar", "lo",
    "los", "luego", "mal", "mama", "manana", "mas", "me", "menos", "mhm", "mi", "mira",
    "mis", "misma", "mismo", "mmm", "momento", "movil", "muchas", "mucho", "muchos", "mujer",
    "muy", "nada", "nadie", "ni", "nina", "ningun", "ninguna", "ninguno", "nino",
    "no", "noche", "noches", "nombre", "normal", "nos", "nosotros", "nueva", "nuevo",
    "nunca", "o", "ocu", "oh", "ok", "okay", "otra", "otras", "otro", "otros", "oye", "pagar",
    "papa", "para", "parate", "parece", "pasa", "pasar", "peludos", "pequeno", "perdon",
    "pero", "persona", "personas", "poca", "pocas", "poco", "pocos", "por", "porfa",
    "porque", "primero", "propiedad", "puede", "pueden", "puedes", "puedo", "pues",
    "que", "querer", "quien", "quienes", "quieres", "quiero", "quiza", "quizas",
    "recuerda", "recuerdo", "repartidor", "salir", "saludo", "saludos", "se", "sea",
    "seca", "seguro", "senor", "senora", "ser", "si", "siempre", "sigue", "silencio", "sin",
    "sistema", "sobre", "solo", "somos", "son", "soy", "su", "subscribete", "subtitulos", "sus",
    "suscribete", "tal", "tambien", "tampoco", "tan", "tarde", "tardes", "tardis",
    "te", "tengo", "ti", "tiempo", "tiene", "tienen", "tienes", "tipo", "toda",
    "todas", "todo", "todos", "trabajo", "tres", "tu", "tus", "uh", "um", "un",
    "una", "unas", "uno", "unos", "usa", "usted", "ustedes", "utilizamos", "va", "vale", "vamos",
    "van", "vas", "vaya", "venir", "ver", "verdad", "vez", "vengo", "visita",
    "visitante", "voy", "web", "y", "ya", "yo",
}

_ALPHA_WORD_RE = re.compile(r"^[a-záéíóúñü]{2,22}$", re.IGNORECASE)


def normalize_person_key(text: str) -> str:
    """Normaliza un nombre para comparaciones y llaves sin acentos ni signos."""
    raw = unicodedata.normalize("NFKD", str(text or "").strip().lower())
    raw = "".join(ch for ch in raw if not unicodedata.combining(ch))
    raw = re.sub(r"[^a-z0-9\s]", " ", raw)
    return re.sub(r"\s+", " ", raw).strip()


def _format_name_tokens(tokens: Sequence[str]) -> str:
    out: List[str] = []
    for idx, tok in enumerate(tokens):
        low = tok.lower()
        if idx > 0 and low in _NAME_CONNECTORS:
            out.append(low)
        else:
            out.append(tok[:1].upper() + tok[1:].lower())
    return " ".join(out)


def _is_valid_name_tokens(tokens: Sequence[str]) -> bool:
    if not tokens or len(tokens) > 4:
        return False
    # Primero y último token nunca pueden ser conectores ni inválidos
    norm_tokens = [normalize_person_key(t) for t in tokens]
    if any(not nt or not _ALPHA_WORD_RE.match(t) for t, nt in zip(tokens, norm_tokens)):
        return False
    if norm_tokens[0] in _INVALID_NAME_TOKENS or norm_tokens[-1] in _INVALID_NAME_TOKENS:
        return False
    meaningful = 0
    for idx, nt in enumerate(norm_tokens):
        if nt in _NAME_CONNECTORS and 0 < idx < len(norm_tokens) - 1:
            continue
        if nt in _INVALID_NAME_TOKENS:
            return False
        if len(nt) < 2:
            return False
        meaningful += 1
    if meaningful == 0:
        return False
    # Rechazar palabras repetidas tipo "okay okay" o "juan juan"
    if len(norm_tokens) >= 2 and len(set(norm_tokens)) == 1:
        return False
    return True


def sanitize_person_name(
    raw_text: str,
    *,
    strict_interview: bool = False,
    allow_explicit_only: bool = False,
) -> str:
    """
    Extrae y valida un nombre humano limpio desde texto hablado o escrito.

    - Si `allow_explicit_only=True`: solo acepta frases con introducción explícita
      ("Me llamo Carlos", "Soy Andrea", "Mi nombre es Miguel").
    - Si `strict_interview=True`: además acepta respuestas breves directas a la pregunta
      "¿Cuál es su nombre?" (1-3 palabras válidas) rechazando estrictamente muletillas,
      verbos, ruido Vosk/Whisper ("otros", "vaya", "la", "okay", "que no se va a hacer nada").
    - Si ambos son False (registro manual / API / Telegram): valida y limpia el nombre
      conservando nombres compuestos (hasta 4 palabras).
    """
    text = re.sub(r"\s+", " ", str(raw_text or "").strip())
    if not text:
        return ""

    # 1. Intentar extracción desde frases de presentación explícita
    for rx in _NAME_INTRO_REGEXES:
        m = rx.search(text)
        if not m:
            continue
        cand_raw = m.group(1).strip()
        cand_words = [w for w in re.split(r"[\s,.;:!?¡¿\"'()]+", cand_raw) if w]
        # Recortar desde la primera palabra inválida (ej. "Soy Carlos y vengo a..." -> "Carlos")
        kept: List[str] = []
        for idx, w in enumerate(cand_words):
            nw = normalize_person_key(w)
            if not nw or not _ALPHA_WORD_RE.match(w):
                break
            if nw in _INVALID_NAME_TOKENS:
                if idx > 0 and nw in _NAME_CONNECTORS and idx + 1 < len(cand_words):
                    next_nw = normalize_person_key(cand_words[idx + 1])
                    if next_nw and next_nw not in _INVALID_NAME_TOKENS:
                        kept.append(w)
                        continue
                break
            kept.append(w)
            if len(kept) >= 3:
                break
        if _is_valid_name_tokens(kept):
            return _format_name_tokens(kept)

    if allow_explicit_only:
        return ""

    # 2. En respuesta directa de entrevista, rechazar frases con puntuación de exclamación/duda
    #    o demasiado largas que claramente son conversación ambiental.
    cleaned = re.sub(r"[,.;:!?¡¿\"'()]+", " ", text)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    tokens = [w for w in cleaned.split(" ") if w]

    if strict_interview:
        if not tokens or len(tokens) > 3:
            return ""
        # Si alguien dijo "hola Carlos" o "buenas tardes Andrea", quitar saludo inicial
        while len(tokens) > 1 and normalize_person_key(tokens[0]) in (
            "hola", "buenos", "buenas", "dias", "tardes", "noches", "eh", "um", "pues", "yo",
        ):
            tokens.pop(0)
        if not tokens or len(tokens) > 3:
            return ""
        if _is_valid_name_tokens(tokens):
            return _format_name_tokens(tokens)
        return ""

    # 3. Modo registro explícito (CLI / API / Telegram / formulario)
    if not tokens or len(tokens) > 5:
        return ""
    if any(not _ALPHA_WORD_RE.match(t) for t in tokens):
        # Permitir guiones internos o números solo en alias explícitos no vacíos,
        # pero rechazar tokens puramente basura
        alpha_only = [re.sub(r"[^a-záéíóúñüA-ZÁÉÍÓÚÑÜ\-]", "", t) for t in tokens]
        alpha_only = [t for t in alpha_only if len(t) >= 2]
        if not alpha_only:
            return ""
        return _format_name_tokens(alpha_only[:4])
    if len(tokens) == 1 and normalize_person_key(tokens[0]) in _INVALID_NAME_TOKENS:
        return ""
    return _format_name_tokens(tokens[:4])


def first_name_for_greeting(name: str, preferred_name: str = "") -> str:
    """Devuelve la forma más natural para saludar a una persona por su nombre."""
    pref = str(preferred_name or "").strip()
    if pref:
        return pref
    clean = re.sub(r"\s+", " ", str(name or "").strip())
    if not clean:
        return ""
    low = normalize_person_key(clean)
    if low in ("arquitecto", "el arquitecto"):
        return "Arquitecto"
    tokens = clean.split()
    if not tokens:
        return clean
    first = tokens[0]
    # Nombres compuestos clásicos hispanos: "María José", "José Luis", "Juan Carlos", "Ana Sofía"
    if (
        len(tokens) >= 2
        and normalize_person_key(first) in ("maria", "jose", "juan", "ana", "luis", "miguel")
        and len(tokens) == 2
    ):
        return f"{tokens[0]} {tokens[1]}"
    return first


def _time_of_day_salutation(now_local: Optional[time.struct_time] = None) -> str:
    lt = now_local or time.localtime()
    hour = lt.tm_hour + lt.tm_min / 60.0
    if 5.0 <= hour < 12.0:
        return "Buenos días"
    if 12.0 <= hour < 19.5:
        return "Buenas tardes"
    return "Buenas noches"


def build_personalized_greeting(
    persons: Sequence[Dict[str, Any]],
    *,
    now_local: Optional[time.struct_time] = None,
) -> str:
    """
    Construye un saludo hablado cálido, natural y conciso usando el nombre real
    de cada individuo reconocido (1 o múltiples personas simultáneamente).
    """
    valid: List[Dict[str, Any]] = []
    seen_keys: set[str] = set()
    for p in persons:
        raw_name = str(p.get("identity_name") or p.get("name") or "").strip()
        if not raw_name or raw_name.upper().startswith("VISITANTE DESCONOCIDO"):
            continue
        key = normalize_person_key(raw_name)
        if not key or key in seen_keys:
            continue
        seen_keys.add(key)
        valid.append(dict(p))

    if not valid:
        return ""

    saludo_hora = _time_of_day_salutation(now_local)

    if len(valid) == 1:
        p = valid[0]
        raw_name = str(p.get("identity_name") or p.get("name") or "").strip()
        call_name = first_name_for_greeting(raw_name, str(p.get("preferred_name") or ""))
        custom = str(p.get("preferred_greeting") or "").strip()
        if custom:
            try:
                return custom.format(
                    saludo_hora=saludo_hora,
                    nombre=call_name,
                    nombre_completo=raw_name,
                ).strip()
            except Exception:
                return custom

        relation_low = normalize_person_key(str(p.get("relation") or p.get("role") or ""))
        seen_count = int(p.get("seen_count") or 0)
        is_architect = any(
            tok in relation_low for tok in ("arquitecto", "creador", "owner", "dueno", "admin")
        ) or normalize_person_key(call_name) == "arquitecto"

        if is_architect:
            if normalize_person_key(call_name) == "arquitecto":
                return (
                    f"{saludo_hora}, Arquitecto. Qué gusto verte. "
                    f"Soy TARDIS, todos los sistemas están listos."
                )
            return (
                f"{saludo_hora}, {call_name}. Bienvenido, Arquitecto. "
                f"Soy TARDIS, todos los sistemas están a tus órdenes."
            )

        is_family = any(
            tok in relation_low
            for tok in ("familia", "hogar", "casa", "esposa", "pareja", "hermana", "hermano", "madre", "padre", "hija", "hijo", "aegis")
        )
        if is_family:
            return f"¡{saludo_hora}, {call_name}! Qué alegría verte. Bienvenido a casa."

        if seen_count >= 2:
            return (
                f"¡{saludo_hora}, {call_name}! Qué gusto verte de nuevo. "
                f"Soy TARDIS, aquí estoy por si necesitas algo."
            )
        return f"¡{saludo_hora}, {call_name}! Qué gusto verte. Soy TARDIS, bienvenido."

    # Múltiples individuos conocidos juntos
    call_names = [
        first_name_for_greeting(
            str(p.get("identity_name") or p.get("name") or ""),
            str(p.get("preferred_name") or ""),
        )
        for p in valid
    ]
    call_names = [n for n in call_names if n]
    if len(call_names) == 1:
        return f"¡{saludo_hora}, {call_names[0]}! Qué gusto verte. Soy TARDIS."
    if len(call_names) == 2:
        joined = f"{call_names[0]} y {call_names[1]}"
    else:
        joined = ", ".join(call_names[:-1]) + f" y {call_names[-1]}"
    return f"¡{saludo_hora}, {joined}! Qué gusto verlos. Soy TARDIS, bienvenidos."


# ---------------------------------------------------------------------------
# Utilidades numéricas y de persistencia
# ---------------------------------------------------------------------------

def _softmax(logits: np.ndarray) -> np.ndarray:
    x = np.asarray(logits, dtype=np.float32).reshape(-1)
    if x.size == 0:
        return x
    x = x - float(np.max(x))
    e = np.exp(x)
    s = float(np.sum(e))
    return e / s if s > 1e-9 else np.ones_like(e) / float(e.size)


def _l2_normalize(vec: np.ndarray) -> np.ndarray:
    v = np.asarray(vec, dtype=np.float32).reshape(-1)
    n = float(np.linalg.norm(v))
    return v / n if n > 1e-9 else v


def _normalize_embedding_matrix(arr: np.ndarray) -> np.ndarray:
    """Convierte vector 1D (128,) o matriz 2D (N, 128) a matriz 2D L2-normalizada."""
    a = np.asarray(arr, dtype=np.float32)
    if a.ndim == 1:
        a = a.reshape(1, -1)
    elif a.ndim > 2:
        a = a.reshape(a.shape[0], -1)
    norms = np.linalg.norm(a, axis=1, keepdims=True)
    norms = np.where(norms > 1e-9, norms, 1.0)
    return (a / norms).astype(np.float32)


def _atomic_write_json(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _load_json(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _fmt_dwell(seconds: float) -> str:
    s = max(0, int(round(seconds)))
    return f"{s // 60:02d}:{s % 60:02d}"


def _enhance_clahe_bgr(bgr: np.ndarray) -> np.ndarray:
    """Realce de contraste local en luminancia para rescatar rostros en IR o contraluz."""
    try:
        lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
        l_ch, a_ch, b_ch = cv2.split(lab)
        clahe = cv2.createCLAHE(clipLimit=2.6, tileGridSize=(8, 8))
        l_eq = clahe.apply(l_ch)
        merged = cv2.merge((l_eq, a_ch, b_ch))
        return cv2.cvtColor(merged, cv2.COLOR_LAB2BGR)
    except Exception:
        return bgr


@dataclass
class PersonIntelInput:
    """Entrada por individuo: caja YOLO + metadatos de permanencia del tracker."""

    x1: int
    y1: int
    x2: int
    y2: int
    confidence: float = 0.0
    track_id: Optional[int] = None
    dwell_sec: float = 0.0


@dataclass
class FaceIntelRecord:
    """Resultado biométrico de un rostro, serializable a JSON y a HUD."""

    person_index: int
    person_bbox: List[int]
    person_confidence: float
    track_id: Optional[int]
    dwell_sec: float

    face_detected: bool = False
    face_bbox: Optional[List[int]] = None
    face_score: float = 0.0
    face_crop_path: str = ""

    identity_status: str = "NO_REGISTRADO"
    identity_name: str = ""
    person_id: str = ""
    identity_similarity: float = 0.0
    identity_source: str = "registro_local_tardis"
    identity_relation: str = ""
    preferred_name: str = ""
    preferred_greeting: str = ""
    watch: bool = False

    age_estimate: Optional[float] = None
    age_range: str = ""
    age_confidence: float = 0.0
    age_source: str = ""

    emotion: str = ""
    emotion_confidence: float = 0.0
    emotion_scores: Dict[str, float] = field(default_factory=dict)

    height_m: Optional[float] = None
    distance_m: Optional[float] = None
    height_confidence: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "person_index": self.person_index,
            "person_bbox": self.person_bbox,
            "person_confidence": round(float(self.person_confidence), 4),
            "track_id": self.track_id,
            "dwell_sec": round(float(self.dwell_sec), 2),
            "dwell_human": _fmt_dwell(self.dwell_sec),
            "face_detected": self.face_detected,
            "face_bbox": self.face_bbox,
            "face_score": round(float(self.face_score), 4),
            "face_crop_path": self.face_crop_path,
            "identity_status": self.identity_status,
            "identity_name": self.identity_name,
            "person_id": self.person_id,
            "identity_similarity": round(float(self.identity_similarity), 4),
            "identity_source": self.identity_source,
            "identity_relation": self.identity_relation,
            "preferred_name": self.preferred_name,
            "preferred_greeting": self.preferred_greeting,
            "watch": bool(self.watch),
            "age_estimate": None if self.age_estimate is None else round(float(self.age_estimate), 1),
            "age_range": self.age_range,
            "age_confidence": round(float(self.age_confidence), 4),
            "age_source": self.age_source,
            "emotion": self.emotion,
            "emotion_confidence": round(float(self.emotion_confidence), 4),
            "emotion_scores": {k: round(float(v), 4) for k, v in self.emotion_scores.items()},
            "height_m": None if self.height_m is None else round(float(self.height_m), 2),
            "distance_m": None if self.distance_m is None else round(float(self.distance_m), 2),
            "height_confidence": self.height_confidence,
        }

    def summary_line(self) -> str:
        parts: List[str] = []
        if self.identity_status == "CONOCIDO":
            parts.append(f"ID: {self.identity_name} ({self.identity_similarity:.2f})")
        elif self.person_id:
            parts.append(f"ID: {self.person_id} · NO REGISTRADO")
        else:
            parts.append("ID: NO REGISTRADO")
        if self.age_estimate is not None:
            parts.append(f"EDAD ~{self.age_estimate:.0f}a ({self.age_range})")
        if self.height_m is not None:
            parts.append(f"EST ~{self.height_m:.2f}m")
        if self.emotion:
            parts.append(f"EMOCIÓN {self.emotion.upper()} {self.emotion_confidence * 100:.0f}%")
        parts.append(f"PERMANENCIA {_fmt_dwell(self.dwell_sec)}")
        return " · ".join(parts)


class FaceIntelEngine:
    """Motor biométrico local multi-muestra con modelos ONNX/OpenCV y registro persistente."""

    def __init__(self, config: Optional[Dict[str, Any]] = None) -> None:
        self.config: Dict[str, Any] = dict(config or {})

        def _resolve(rel: str, fallback: str) -> Path:
            raw = str(self.config.get(rel, fallback) or fallback)
            p = Path(raw)
            return p if p.is_absolute() else BASE_DIR / p

        self.enabled = bool(self.config.get("face_intel_enabled", True))
        self.yunet_path = _resolve(
            "face_intel_yunet_model", "models/face_detection_yunet_2023mar.onnx"
        )
        self.sface_path = _resolve(
            "face_intel_sface_model", "models/face_recognition_sface_2021dec.onnx"
        )
        self.age_model_path = _resolve(
            "face_intel_age_model", "models/age_googlenet.onnx"
        )
        self.emotion_model_path = _resolve(
            "face_intel_emotion_model", "models/emotion_ferplus.onnx"
        )

        data_dir_raw = str(self.config.get("face_intel_data_dir", "data/tardis_face_intel"))
        data_dir = Path(data_dir_raw)
        self.data_dir = data_dir if data_dir.is_absolute() else BASE_DIR / data_dir
        self.known_dir = self.data_dir / "known_persons"
        self.known_index_path = self.known_dir / "index.json"
        self.faces_dir = self.data_dir / "faces"
        self.dossier_dir = self.data_dir / "dossiers"
        self.unknown_index_path = self.data_dir / "unknown_visitors.json"
        self.investigation_ledger = self.data_dir / "investigation_ledger.jsonl"
        self.live_presence_path = self.data_dir / "live_presence.json"
        self.greetings_ledger_path = self.data_dir / "greetings_ledger.jsonl"

        for d in (self.data_dir, self.known_dir, self.faces_dir, self.dossier_dir):
            d.mkdir(parents=True, exist_ok=True)

        # Umbral recomendado por OpenCV SFace para coseno es ~0.363; 0.38 ofrece
        # excelente equilibrio entre recall (día/IR/ángulo) y precisión en exteriores.
        self.identity_threshold = float(self.config.get("face_intel_identity_threshold", 0.38))
        self.identity_margin = float(self.config.get("face_intel_identity_margin", 0.04))
        self.unknown_threshold = float(
            self.config.get("face_intel_unknown_cluster_threshold", 0.39)
        )
        self.yunet_score_threshold = float(
            self.config.get("face_intel_yunet_score_threshold", 0.45)
        )
        self.max_embeddings_per_person = max(
            1, int(self.config.get("face_intel_max_embeddings_per_person", 16))
        )
        self.auto_enrich_enabled = bool(self.config.get("face_intel_auto_enrich", True))
        self.auto_enrich_min_sim = float(self.config.get("face_intel_auto_enrich_min_sim", 0.54))
        self.auto_enrich_max_sim = float(self.config.get("face_intel_auto_enrich_max_sim", 0.88))
        self.max_faces = max(1, int(self.config.get("face_intel_max_faces", 8)))
        self.save_face_crops = bool(self.config.get("face_intel_save_crops", True))

        # Geometría de cámara para estatura/distancia
        self.camera_height_m = float(self.config.get("camera_height_m", 2.55))
        self.camera_pitch_deg = float(self.config.get("camera_pitch_deg", 14.0))
        self.camera_diag_fov_deg = float(self.config.get("camera_diag_fov_deg", 114.0))

        self._model_lock = threading.Lock()
        self._infer_lock = threading.Lock()
        self._registry_lock = threading.RLock()
        self._models_ready = False
        self._init_error = ""
        self._yunet: Any = None
        self._sface: Any = None
        self._age_session: Any = None
        self._emotion_session: Any = None
        self._age_input = ""
        self._emotion_input = ""

        self._known_cache_ts = 0.0
        self._known_index_mtime = 0.0
        self._known_persons: List[Dict[str, Any]] = []
        self._unknown_visitors: List[Dict[str, Any]] = []
        self._unknown_loaded = False
        self._next_unknown_id = 1
        self._last_enrich_ts: Dict[str, float] = {}

    # ------------------------------------------------------------------
    # Registro de personas conocidas / visitantes desconocidos
    # ------------------------------------------------------------------
    def _load_known_persons(self, force: bool = False) -> List[Dict[str, Any]]:
        with self._registry_lock:
            now = time.time()
            try:
                cur_mtime = self.known_index_path.stat().st_mtime if self.known_index_path.is_file() else 0.0
            except OSError:
                cur_mtime = 0.0
            if (
                not force
                and cur_mtime == self._known_index_mtime
                and (now - self._known_cache_ts) < 15.0
                and (self._known_persons or cur_mtime == 0.0)
            ):
                return self._known_persons

            index = _load_json(self.known_index_path, {"persons": []})
            persons: List[Dict[str, Any]] = []
            for entry in index.get("persons", []):
                p = dict(entry)
                emb_file = str(p.get("embedding_file", ""))
                if not emb_file:
                    continue
                emb_path = self.known_dir / emb_file
                if not emb_path.is_file():
                    continue
                try:
                    raw_emb = np.load(emb_path)
                    mat = _normalize_embedding_matrix(raw_emb)
                    centroid = _l2_normalize(np.mean(mat, axis=0))
                    p["_embeddings"] = mat
                    p["_embedding"] = centroid
                    p["samples_count"] = int(mat.shape[0])
                    persons.append(p)
                except Exception as exc:
                    logger.debug(f"Embedding ilegible para {p.get('name')}: {exc}")
            self._known_persons = persons
            self._known_cache_ts = now
            self._known_index_mtime = cur_mtime
            return persons

    def _load_unknown_visitors(self, force: bool = False) -> None:
        with self._registry_lock:
            if self._unknown_loaded and not force:
                return
            payload = _load_json(self.unknown_index_path, {"next_id": 1, "visitors": []})
            self._unknown_visitors = list(payload.get("visitors", []))
            self._next_unknown_id = int(payload.get("next_id", 1) or 1)
            for v in self._unknown_visitors:
                try:
                    v["_embedding"] = _l2_normalize(
                        np.frombuffer(base64.b64decode(v["embedding_b64"]), dtype=np.float32)
                    )
                except Exception:
                    v["_embedding"] = None
            self._unknown_loaded = True

    def _save_unknown_visitors(self) -> None:
        with self._registry_lock:
            out: List[Dict[str, Any]] = []
            for v in self._unknown_visitors:
                emb = v.get("_embedding")
                if emb is None:
                    continue
                out.append(
                    {
                        "person_id": v.get("person_id"),
                        "first_seen_ts": v.get("first_seen_ts"),
                        "last_seen_ts": v.get("last_seen_ts"),
                        "seen_count": v.get("seen_count", 1),
                        "last_age_estimate": v.get("last_age_estimate"),
                        "last_emotion": v.get("last_emotion"),
                        "last_crop_path": v.get("last_crop_path", ""),
                        "embedding_b64": base64.b64encode(
                            np.asarray(emb, dtype=np.float32).tobytes()
                        ).decode("ascii"),
                    }
                )
            _atomic_write_json(
                self.unknown_index_path,
                {"next_id": self._next_unknown_id, "visitors": out},
            )

    def _resolve_unknown_identity(
        self,
        embedding: np.ndarray,
        now: float,
        *,
        crop_path: str = "",
        age_estimate: Optional[float] = None,
        emotion: str = "",
    ) -> Tuple[str, float]:
        """Agrupa rostros no registrados en identidades anónimas persistentes U-####."""
        with self._registry_lock:
            self._load_unknown_visitors()
            best: Optional[Dict[str, Any]] = None
            best_sim = -1.0
            for v in self._unknown_visitors:
                emb = v.get("_embedding")
                if emb is None or emb.shape != embedding.shape:
                    continue
                sim = float(np.dot(embedding, emb))
                if sim > best_sim:
                    best_sim = sim
                    best = v
            if best is not None and best_sim >= self.unknown_threshold:
                prev = best["_embedding"]
                merged = _l2_normalize(0.7 * prev + 0.3 * embedding)
                best["_embedding"] = merged
                best["last_seen_ts"] = now
                best["seen_count"] = int(best.get("seen_count", 1)) + 1
                if crop_path:
                    best["last_crop_path"] = crop_path
                if age_estimate is not None:
                    best["last_age_estimate"] = round(float(age_estimate), 1)
                if emotion:
                    best["last_emotion"] = emotion
                return str(best.get("person_id", "")), best_sim

            person_id = f"U-{self._next_unknown_id:04d}"
            self._next_unknown_id += 1
            self._unknown_visitors.append(
                {
                    "person_id": person_id,
                    "first_seen_ts": now,
                    "last_seen_ts": now,
                    "seen_count": 1,
                    "last_crop_path": crop_path,
                    "last_age_estimate": round(float(age_estimate), 1) if age_estimate is not None else None,
                    "last_emotion": emotion,
                    "_embedding": _l2_normalize(embedding),
                }
            )
            return person_id, 0.0

    def _match_known_identity(
        self, embedding: np.ndarray
    ) -> Tuple[Optional[Dict[str, Any]], float]:
        """Compara un embedding contra todas las muestras y centroides de personas conocidas."""
        emb_norm = _l2_normalize(embedding)
        best: Optional[Dict[str, Any]] = None
        best_sim = -1.0
        second_sim = -1.0

        for person in self._load_known_persons():
            mat = person.get("_embeddings")
            centroid = person.get("_embedding")
            if mat is None and centroid is None:
                continue
            sim = -1.0
            if mat is not None and mat.ndim == 2 and mat.shape[1] == emb_norm.shape[0]:
                sims = mat @ emb_norm
                max_sample_sim = float(np.max(sims))
                sim = max(sim, max_sample_sim)
            if centroid is not None and centroid.shape == emb_norm.shape:
                sim = max(sim, float(np.dot(centroid, emb_norm)))
            if sim > best_sim:
                second_sim = best_sim
                best_sim = sim
                best = person
            elif sim > second_sim:
                second_sim = sim

        if best is None or best_sim < self.identity_threshold:
            return None, max(0.0, best_sim)

        # Salvaguarda de ambigüedad cuando existen dos personas con puntuaciones muy cercanas
        if (
            second_sim > 0.0
            and (best_sim - second_sim) < self.identity_margin
            and best_sim < (self.identity_threshold + 0.10)
        ):
            return None, max(0.0, best_sim)

        return best, best_sim

    def _maybe_enrich_known_embedding(
        self,
        person: Dict[str, Any],
        embedding: np.ndarray,
        face_score: float,
        now: float,
    ) -> None:
        """Agrega automáticamente una muestra de ángulo/iluminación distinta cuando el match es sólido."""
        if not self.auto_enrich_enabled or face_score < 0.72:
            return
        pid = str(person.get("person_id") or "")
        if not pid:
            return
        if (now - self._last_enrich_ts.get(pid, 0.0)) < 60.0:
            return
        mat = person.get("_embeddings")
        if mat is None or mat.ndim != 2 or mat.shape[0] >= self.max_embeddings_per_person:
            return
        emb_norm = _l2_normalize(embedding)
        sims = mat @ emb_norm
        max_sim = float(np.max(sims))
        if not (self.auto_enrich_min_sim <= max_sim <= self.auto_enrich_max_sim):
            return

        with self._registry_lock:
            emb_file = str(person.get("embedding_file") or f"{pid}.npy")
            emb_path = self.known_dir / emb_file
            try:
                cur_mat = _normalize_embedding_matrix(np.load(emb_path)) if emb_path.is_file() else mat
                if cur_mat.shape[0] >= self.max_embeddings_per_person:
                    return
                updated = np.vstack([cur_mat, emb_norm.reshape(1, -1)]).astype(np.float32)
                np.save(emb_path, updated)
                person["_embeddings"] = updated
                person["_embedding"] = _l2_normalize(np.mean(updated, axis=0))
                person["samples_count"] = int(updated.shape[0])
                self._last_enrich_ts[pid] = now
                logger.info(
                    f"🧬 [AUTO-ENRICH] Nueva muestra biométrica añadida a '{person.get('name')}' "
                    f"({pid}, muestras={updated.shape[0]}, sim={max_sim:.2f})."
                )
            except Exception as exc:
                logger.debug(f"No se pudo auto-enriquecer {pid}: {exc}")

    # ------------------------------------------------------------------
    # Carga perezosa de modelos
    # ------------------------------------------------------------------
    def _ensure_models(self) -> None:
        if self._models_ready or self._init_error:
            return
        with self._model_lock:
            if self._models_ready or self._init_error:
                return
            try:
                if not self.yunet_path.is_file():
                    raise FileNotFoundError(f"YuNet ausente: {self.yunet_path}")
                if not self.sface_path.is_file():
                    raise FileNotFoundError(f"SFace ausente: {self.sface_path}")
                self._yunet = cv2.FaceDetectorYN.create(
                    str(self.yunet_path), "", (640, 640), self.yunet_score_threshold, 0.30, 5000
                )
                self._sface = cv2.FaceRecognizerSF.create(str(self.sface_path), "")

                try:
                    import onnxruntime as ort

                    try:
                        allowed_cpus = max(1, len(os.sched_getaffinity(0)))
                    except Exception:
                        allowed_cpus = max(1, os.cpu_count() or 2)

                    sess_opts = ort.SessionOptions()
                    sess_opts.intra_op_num_threads = min(2, allowed_cpus)
                    sess_opts.inter_op_num_threads = 1
                    sess_opts.graph_optimization_level = (
                        ort.GraphOptimizationLevel.ORT_ENABLE_ALL
                    )
                    try:
                        sess_opts.add_session_config_entry(
                            "session.intra_op.allow_spinning", "0"
                        )
                    except Exception:
                        pass

                    providers = ["CPUExecutionProvider"]
                    available = ort.get_available_providers()
                    if "CUDAExecutionProvider" in available:
                        providers = ["CUDAExecutionProvider", "CPUExecutionProvider"]

                    if self.age_model_path.is_file():
                        self._age_session = ort.InferenceSession(
                            str(self.age_model_path),
                            sess_options=sess_opts,
                            providers=providers,
                        )
                        self._age_input = self._age_session.get_inputs()[0].name
                    if self.emotion_model_path.is_file():
                        self._emotion_session = ort.InferenceSession(
                            str(self.emotion_model_path),
                            sess_options=sess_opts,
                            providers=providers,
                        )
                        self._emotion_input = self._emotion_session.get_inputs()[0].name
                except Exception as exc_models:
                    logger.warning(f"Modelos de edad/emoción no disponibles: {exc_models}")

                self._models_ready = True
                logger.info(
                    "Motor biométrico facial listo (YuNet + SFace"
                    + (", edad" if self._age_session is not None else "")
                    + (", emoción" if self._emotion_session is not None else "")
                    + ")."
                )
            except Exception as exc:
                self._init_error = str(exc)
                logger.error(f"No se pudo inicializar el motor facial: {exc}")

    # ------------------------------------------------------------------
    # Inferencia
    # ------------------------------------------------------------------
    def _detect_faces_with_fallback(
        self, detect_img: np.ndarray
    ) -> Tuple[Optional[np.ndarray], np.ndarray]:
        """Ejecuta YuNet y, si no hay rostros, reintenta con realce CLAHE (útil en IR/contraluz)."""
        dh, dw = detect_img.shape[:2]
        self._yunet.setInputSize((dw, dh))
        _, faces = self._yunet.detect(detect_img)
        if faces is not None and len(faces) > 0:
            return faces, detect_img

        enhanced = _enhance_clahe_bgr(detect_img)
        self._yunet.setInputSize((dw, dh))
        _, faces_eq = self._yunet.detect(enhanced)
        if faces_eq is not None and len(faces_eq) > 0:
            return faces_eq, enhanced
        return None, detect_img

    def extract_face_from_bgr(
        self, bgr_img: np.ndarray
    ) -> Tuple[Optional[np.ndarray], Optional[np.ndarray], float, Optional[List[int]]]:
        """
        Detecta el rostro principal en una imagen BGR arbitraria y devuelve:
        (embedding_128d, aligned_112_bgr, face_score, [x1, y1, x2, y2]).
        """
        if bgr_img is None or bgr_img.size == 0:
            return None, None, 0.0, None
        self._ensure_models()
        if not self._models_ready:
            return None, None, 0.0, None

        with self._infer_lock:
            h, w = bgr_img.shape[:2]
            # Limitar lado máximo a 1600px para rapidez sin perder nitidez facial
            scale = 1.0
            max_side = max(w, h)
            if max_side > 1600:
                scale = 1600.0 / float(max_side)
            elif max_side < 320:
                scale = min(3.0, 640.0 / float(max(1, max_side)))
            if abs(scale - 1.0) > 0.02:
                interp = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_CUBIC
                work_img = cv2.resize(
                    bgr_img,
                    (max(16, int(round(w * scale))), max(16, int(round(h * scale)))),
                    interpolation=interp,
                )
            else:
                work_img = bgr_img

            faces, used_img = self._detect_faces_with_fallback(work_img)
            if faces is None or len(faces) == 0:
                # Si la imagen ya es un recorte facial alineado (ej. 112x112 de faces/),
                # intentar directamente SFace.feature si tiene aspecto cuadrado cercano a 112x112.
                if 80 <= w <= 256 and 80 <= h <= 256 and 0.8 <= (w / float(h)) <= 1.25:
                    try:
                        aligned_direct = cv2.resize(bgr_img, (112, 112), interpolation=cv2.INTER_CUBIC)
                        feat = _l2_normalize(np.asarray(self._sface.feature(aligned_direct)).reshape(-1))
                        return feat, aligned_direct, 0.70, [0, 0, w, h]
                    except Exception:
                        return None, None, 0.0, None
                return None, None, 0.0, None

            row = max(faces, key=lambda r: float(r[-1]))
            fx, fy, fw_box, fh_box = [float(v) for v in row[:4]]
            score = float(row[-1])
            aligned = self._sface.alignCrop(used_img, row)
            feat = _l2_normalize(np.asarray(self._sface.feature(aligned)).reshape(-1))
            bbox = [
                int(round(fx / scale)),
                int(round(fy / scale)),
                int(round((fx + fw_box) / scale)),
                int(round((fy + fh_box) / scale)),
            ]
            return feat, aligned, score, bbox

    def _estimate_age(self, aligned_bgr: np.ndarray) -> Tuple[Optional[float], str, float, np.ndarray]:
        if self._age_session is None:
            return None, "", 0.0, np.zeros(0, dtype=np.float32)
        try:
            inp = cv2.resize(aligned_bgr, (224, 224), interpolation=cv2.INTER_LINEAR).astype(
                np.float32
            )
            inp -= np.array([104.0, 117.0, 123.0], dtype=np.float32)
            blob = inp.transpose(2, 0, 1)[None, ...]
            logits = self._age_session.run(None, {self._age_input: blob})[0][0]
            probs = _softmax(logits)
            idx = int(np.argmax(probs))
            lo, hi = AGE_BUCKETS[idx]
            est = (lo + hi) / 2.0
            weighted = sum(
                probs[i] * ((AGE_BUCKETS[i][0] + AGE_BUCKETS[i][1]) / 2.0)
                for i in range(min(len(probs), len(AGE_BUCKETS)))
            )
            if 0.0 < weighted < 110.0:
                est = 0.65 * est + 0.35 * weighted
            return float(est), AGE_LABELS[idx], float(probs[idx]), probs
        except Exception as exc:
            logger.debug(f"Inferencia de edad falló: {exc}")
            return None, "", 0.0, np.zeros(0, dtype=np.float32)

    def _estimate_emotion(
        self, aligned_bgr: np.ndarray
    ) -> Tuple[str, float, Dict[str, float]]:
        if self._emotion_session is None:
            return "", 0.0, {}
        try:
            gray = cv2.cvtColor(aligned_bgr, cv2.COLOR_BGR2GRAY)
            gray = cv2.resize(gray, (64, 64), interpolation=cv2.INTER_AREA).astype(np.float32)
            blob = gray.reshape(1, 1, 64, 64)
            logits = self._emotion_session.run(None, {self._emotion_input: blob})[0][0]
            probs = _softmax(logits)
            idx = int(np.argmax(probs))
            label = EMOTION_LABELS[idx] if idx < len(EMOTION_LABELS) else str(idx)
            scores = {
                EMOTION_LABELS[i]: float(probs[i])
                for i in range(min(len(probs), len(EMOTION_LABELS)))
            }
            return label, float(probs[idx]), scores
        except Exception as exc:
            logger.debug(f"Inferencia emocional falló: {exc}")
            return "", 0.0, {}

    def _estimate_height_distance(
        self, person: PersonIntelInput, frame_shape: Tuple[int, int]
    ) -> Tuple[Optional[float], Optional[float], str]:
        """
        Modelo pinhole con plano de suelo:
          d_suelo = h_cámara / tan(pitch + atan((y_pies - c_y) / f_y))
          estatura = h_cámara - d_suelo * tan(pitch + atan((y_cabeza - c_y) / f_y))
        """
        try:
            fh, fw = frame_shape
            if fh < 32 or fw < 32:
                return None, None, ""
            aspect = fw / float(fh)
            tan_diag = math.tan(math.radians(max(20.0, self.camera_diag_fov_deg) / 2.0))
            tan_v = tan_diag / math.sqrt(1.0 + aspect * aspect)
            fy = (fh / 2.0) / max(1e-6, tan_v)
            cy = fh / 2.0
            pitch = math.radians(self.camera_pitch_deg)

            y_feet = min(fh - 1.0, max(0.0, float(person.y2)))
            y_head = min(fh - 1.0, max(0.0, float(person.y1)))
            a_bottom = pitch + math.atan2(y_feet - cy, fy)
            a_top = pitch + math.atan2(y_head - cy, fy)

            if a_bottom <= math.radians(2.0) or a_bottom >= math.radians(88.0):
                return None, None, ""
            d_ground = self.camera_height_m / math.tan(a_bottom)
            if not (0.35 <= d_ground <= 45.0):
                return None, None, ""

            head_height = self.camera_height_m - d_ground * math.tan(a_top)
            if not (1.05 <= head_height <= 2.35):
                return None, None, ""
            conf = "MEDIA"
            if person.y2 >= fh - 4 or person.y1 <= 4:
                conf = "BAJA"
            return float(head_height), float(d_ground), conf
        except Exception:
            return None, None, ""

    def analyze(
        self,
        bgr_frame: np.ndarray,
        persons: Sequence[PersonIntelInput],
        timestamp: Optional[float] = None,
        save_crops: Optional[bool] = None,
        *,
        run_attributes: bool = True,
        include_embedding: bool = False,
    ) -> List[Dict[str, Any]]:
        """Analiza todos los individuos y devuelve registros serializables."""
        if not self.enabled or bgr_frame is None or not persons:
            return []
        self._ensure_models()
        if not self._models_ready:
            return []

        now = float(timestamp if timestamp is not None else time.time())
        save_crops = self.save_face_crops if save_crops is None else bool(save_crops)
        fh, fw = bgr_frame.shape[:2]
        records: List[Dict[str, Any]] = []
        unknown_dirty = False

        with self._infer_lock:
            for idx, person in enumerate(persons[: self.max_faces], start=1):
                rec = FaceIntelRecord(
                    person_index=idx,
                    person_bbox=[int(person.x1), int(person.y1), int(person.x2), int(person.y2)],
                    person_confidence=float(person.confidence),
                    track_id=person.track_id,
                    dwell_sec=float(person.dwell_sec),
                )

                h_est, d_est, h_conf = self._estimate_height_distance(person, (fh, fw))
                rec.height_m, rec.distance_m, rec.height_confidence = h_est, d_est, h_conf

                box_w = max(1, person.x2 - person.x1)
                box_h = max(1, person.y2 - person.y1)
                pad_x = int(box_w * 0.12)
                cx1 = max(0, person.x1 - pad_x)
                cy1 = max(0, person.y1 - int(box_h * 0.05))
                cx2 = min(fw, person.x2 + pad_x)
                # Si la caja es casi cuadrada/pequeña (ej. busto parcial en borde), usar 90% de altura
                head_frac = 0.88 if (box_h / float(box_w)) < 1.35 else 0.65
                cy2 = min(fh, person.y1 + int(box_h * head_frac))
                if cx2 - cx1 < 24 or cy2 - cy1 < 24:
                    records.append(rec.to_dict())
                    continue
                crop = bgr_frame[cy1:cy2, cx1:cx2]
                ch, cw = crop.shape[:2]

                det_scale = max(1.0, min(3.2, 920.0 / float(max(cw, ch))))
                if det_scale > 1.01:
                    detect_img = cv2.resize(
                        crop,
                        (int(round(cw * det_scale)), int(round(ch * det_scale))),
                        interpolation=cv2.INTER_CUBIC,
                    )
                else:
                    detect_img = crop

                faces, used_img = self._detect_faces_with_fallback(detect_img)
                if faces is None or len(faces) == 0:
                    records.append(rec.to_dict())
                    continue

                best_row = max(faces, key=lambda row: float(row[-1]))
                fx, fy, fw_box, fh_box = [float(v) for v in best_row[:4]]
                score = float(best_row[-1])
                rec.face_detected = True
                rec.face_score = score
                rec.face_bbox = [
                    int(round(cx1 + fx / det_scale)),
                    int(round(cy1 + fy / det_scale)),
                    int(round(cx1 + (fx + fw_box) / det_scale)),
                    int(round(cy1 + (fy + fh_box) / det_scale)),
                ]

                try:
                    aligned = self._sface.alignCrop(used_img, best_row)
                    feature = self._sface.feature(aligned)
                    embedding = _l2_normalize(np.asarray(feature).reshape(-1))
                except Exception as exc:
                    logger.debug(f"Alineación/embedding facial falló: {exc}")
                    records.append(rec.to_dict())
                    continue

                known, sim = self._match_known_identity(embedding)
                if known is not None:
                    rec.identity_status = "CONOCIDO"
                    rec.identity_name = str(known.get("name", "SIN NOMBRE"))
                    rec.person_id = str(known.get("person_id", ""))
                    rec.identity_similarity = sim
                    rec.identity_source = "registro_local_tardis"
                    rec.identity_relation = str(known.get("relation") or "")
                    rec.preferred_name = str(known.get("preferred_name") or "")
                    rec.preferred_greeting = str(known.get("preferred_greeting") or "")
                    rec.watch = bool(known.get("watch", False))
                    if known.get("age") is not None:
                        try:
                            reg_age = float(known["age"])
                            rec.age_estimate = reg_age
                            rec.age_range = "registro"
                            rec.age_confidence = 1.0
                            rec.age_source = "registro_local"
                        except Exception:
                            pass
                    self._maybe_enrich_known_embedding(known, embedding, score, now)
                else:
                    uid, usize = self._resolve_unknown_identity(embedding, now)
                    unknown_dirty = True
                    rec.identity_status = "NO_REGISTRADO"
                    rec.person_id = uid
                    rec.identity_similarity = usize
                    rec.identity_name = f"VISITANTE DESCONOCIDO {uid}"

                if run_attributes:
                    if rec.age_estimate is None or rec.age_source != "registro_local":
                        age, rng, conf, _ = self._estimate_age(aligned)
                        if age is not None:
                            rec.age_estimate = age
                            rec.age_range = rng
                            rec.age_confidence = conf
                            rec.age_source = "vision_edad_onnx"
                    emo, emo_conf, emo_scores = self._estimate_emotion(aligned)
                    rec.emotion = emo
                    rec.emotion_confidence = emo_conf
                    rec.emotion_scores = emo_scores

                if save_crops:
                    try:
                        ts_tag = time.strftime("%Y%m%d_%H%M%S", time.localtime(now))
                        ms_tag = int((now % 1.0) * 1000)
                        pid = rec.person_id or f"idx{idx}"
                        crop_path = self.faces_dir / f"{ts_tag}_{ms_tag:03d}_{pid}.jpg"
                        cv2.imwrite(
                            str(crop_path),
                            aligned,
                            [int(cv2.IMWRITE_JPEG_QUALITY), 94],
                        )
                        rec.face_crop_path = str(crop_path)
                        if rec.identity_status == "NO_REGISTRADO" and rec.person_id:
                            for uv in self._unknown_visitors:
                                if uv.get("person_id") == rec.person_id:
                                    uv["last_crop_path"] = str(crop_path)
                                    if rec.age_estimate is not None:
                                        uv["last_age_estimate"] = round(float(rec.age_estimate), 1)
                                    if rec.emotion:
                                        uv["last_emotion"] = rec.emotion
                                    break
                    except Exception as exc:
                        logger.debug(f"No se pudo guardar recorte facial: {exc}")

                d_out = rec.to_dict()
                if include_embedding:
                    d_out["_embedding"] = embedding
                records.append(d_out)

        if unknown_dirty:
            try:
                self._save_unknown_visitors()
            except Exception as exc:
                logger.debug(f"No se pudo persistir visitantes desconocidos: {exc}")
        return records

    def analyze_full_frame(
        self,
        bgr_frame: np.ndarray,
        *,
        timestamp: Optional[float] = None,
        save_crops: bool = False,
        run_attributes: bool = False,
        include_embedding: bool = False,
    ) -> List[Dict[str, Any]]:
        """Detecta y reconoce todos los rostros visibles en un fotograma completo (sin cajas YOLO)."""
        if not self.enabled or bgr_frame is None or bgr_frame.size == 0:
            return []
        self._ensure_models()
        if not self._models_ready:
            return []

        now = float(timestamp if timestamp is not None else time.time())
        fh, fw = bgr_frame.shape[:2]
        scale = 1.0
        if max(fw, fh) > 1280:
            scale = 1280.0 / float(max(fw, fh))
        work = (
            cv2.resize(
                bgr_frame,
                (max(16, int(round(fw * scale))), max(16, int(round(fh * scale)))),
                interpolation=cv2.INTER_AREA,
            )
            if scale < 0.99
            else bgr_frame
        )

        records: List[Dict[str, Any]] = []
        unknown_dirty = False
        with self._infer_lock:
            faces, used_img = self._detect_faces_with_fallback(work)
            if faces is None or len(faces) == 0:
                return []
            ordered = sorted(faces, key=lambda r: float(r[2] * r[3]), reverse=True)[: self.max_faces]
            for idx, row in enumerate(ordered, start=1):
                fx, fy, fw_box, fh_box = [float(v) for v in row[:4]]
                score = float(row[-1])
                fb = [
                    int(round(fx / scale)),
                    int(round(fy / scale)),
                    int(round((fx + fw_box) / scale)),
                    int(round((fy + fh_box) / scale)),
                ]
                rec = FaceIntelRecord(
                    person_index=idx,
                    person_bbox=fb,
                    person_confidence=score,
                    track_id=None,
                    dwell_sec=0.0,
                    face_detected=True,
                    face_bbox=fb,
                    face_score=score,
                )
                try:
                    aligned = self._sface.alignCrop(used_img, row)
                    embedding = _l2_normalize(np.asarray(self._sface.feature(aligned)).reshape(-1))
                except Exception:
                    continue
                known, sim = self._match_known_identity(embedding)
                if known is not None:
                    rec.identity_status = "CONOCIDO"
                    rec.identity_name = str(known.get("name", "SIN NOMBRE"))
                    rec.person_id = str(known.get("person_id", ""))
                    rec.identity_similarity = sim
                    rec.identity_relation = str(known.get("relation") or "")
                    rec.preferred_name = str(known.get("preferred_name") or "")
                    rec.preferred_greeting = str(known.get("preferred_greeting") or "")
                    rec.watch = bool(known.get("watch", False))
                else:
                    uid, usize = self._resolve_unknown_identity(embedding, now)
                    unknown_dirty = True
                    rec.identity_status = "NO_REGISTRADO"
                    rec.person_id = uid
                    rec.identity_similarity = usize
                    rec.identity_name = f"VISITANTE DESCONOCIDO {uid}"
                if run_attributes:
                    age, rng, conf, _ = self._estimate_age(aligned)
                    if age is not None:
                        rec.age_estimate, rec.age_range, rec.age_confidence = age, rng, conf
                        rec.age_source = "vision_edad_onnx"
                    emo, emo_conf, emo_scores = self._estimate_emotion(aligned)
                    rec.emotion, rec.emotion_confidence, rec.emotion_scores = emo, emo_conf, emo_scores
                d_out = rec.to_dict()
                if include_embedding:
                    d_out["_embedding"] = embedding
                records.append(d_out)

        if unknown_dirty:
            try:
                self._save_unknown_visitors()
            except Exception:
                pass
        return records

    # ------------------------------------------------------------------
    # Presencia en vivo y registro de saludos
    # ------------------------------------------------------------------
    def write_live_presence(
        self,
        records: Sequence[Dict[str, Any]],
        *,
        camera_alias: str = "GOD-EYE",
        camera_host: str = "REDACTED_IP",
        timestamp: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Publica quién está actualmente frente a la cámara para voz, conversación y API."""
        now = float(timestamp if timestamp is not None else time.time())
        clean_records: List[Dict[str, Any]] = []
        known_names: List[str] = []
        for r in records:
            clean_r = {k: v for k, v in r.items() if not str(k).startswith("_")}
            clean_records.append(clean_r)
            if clean_r.get("identity_status") == "CONOCIDO" and clean_r.get("identity_name"):
                nm = str(clean_r["identity_name"])
                if nm not in known_names:
                    known_names.append(nm)
        payload = {
            "schema": "tardis.face_intel.live_presence.v1",
            "updated_at": now,
            "updated_iso": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(now)),
            "camera": {"alias": camera_alias, "host": camera_host},
            "persons_count": len(clean_records),
            "known_names": known_names,
            "subjects": clean_records,
        }
        try:
            _atomic_write_json(self.live_presence_path, payload)
        except Exception as exc:
            logger.debug(f"No se pudo escribir live_presence.json: {exc}")
        return payload

    def read_live_presence(self, max_age_sec: float = 25.0) -> Dict[str, Any]:
        """Lee la presencia biométrica activa si es reciente (< max_age_sec)."""
        data = _load_json(self.live_presence_path, {})
        if not isinstance(data, dict):
            return {}
        updated = float(data.get("updated_at") or 0.0)
        if updated <= 0 or (time.time() - updated) > max_age_sec:
            return {}
        return data

    def record_greeting_event(
        self,
        persons: Sequence[Dict[str, Any]],
        greeting_text: str,
        *,
        channel: str = "tapo_c310",
        ok: bool = True,
    ) -> Dict[str, Any]:
        """Actualiza métricas de saludo en index.json y guarda entrada en greetings_ledger.jsonl."""
        now = time.time()
        person_ids = [str(p.get("person_id") or "") for p in persons if p.get("person_id")]
        names = [
            str(p.get("identity_name") or p.get("name") or "")
            for p in persons
            if p.get("identity_name") or p.get("name")
        ]
        if person_ids:
            with self._registry_lock:
                index = _load_json(self.known_index_path, {"persons": []})
                changed = False
                for entry in index.get("persons", []):
                    if str(entry.get("person_id") or "") in person_ids:
                        entry["last_seen_ts"] = now
                        entry["last_seen_iso"] = time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(now))
                        entry["seen_count"] = int(entry.get("seen_count") or 0) + 1
                        if ok:
                            entry["last_greeted_ts"] = now
                            entry["last_greeted_iso"] = entry["last_seen_iso"]
                            entry["greet_count"] = int(entry.get("greet_count") or 0) + 1
                        changed = True
                if changed:
                    _atomic_write_json(self.known_index_path, index)
                    self._load_known_persons(force=True)

        ev = {
            "schema": "tardis.face_intel.greeting.v1",
            "ts": now,
            "iso": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(now)),
            "person_ids": person_ids,
            "names": names,
            "greeting": greeting_text,
            "channel": channel,
            "ok": bool(ok),
        }
        try:
            with open(self.greetings_ledger_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
        except Exception:
            pass
        return ev

    # ------------------------------------------------------------------
    # Expediente / dossier
    # ------------------------------------------------------------------
    def build_dossier(
        self,
        records: Sequence[Dict[str, Any]],
        *,
        camera_alias: str,
        camera_host: str,
        alert_kind: str,
        timestamp: Optional[float] = None,
        extra: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        now = float(timestamp if timestamp is not None else time.time())
        ts_human = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))
        clean_records = [
            {k: v for k, v in r.items() if not str(k).startswith("_")}
            for r in records
        ]
        dossier = {
            "schema": "tardis.face_intel.dossier.v1",
            "generated_at": now,
            "generated_iso": ts_human,
            "camera": {"alias": camera_alias, "host": camera_host},
            "alert_kind": alert_kind,
            "subjects_count": len(clean_records),
            "subjects": clean_records,
            "identity_resolution": {
                "scope": "registro_local_tardis",
                "external_face_search": bool(
                    self.config.get("face_intel_external_search_enabled", False)
                ),
                "note": (
                    "La identificación positiva se limita al registro local consentido. "
                    "Los sujetos no registrados quedan documentados para revisión humana."
                ),
            },
            "privacy": {
                "aegis": "Constante AEGIS activa",
                "retention_days": int(self.config.get("face_intel_retention_days", 30)),
            },
        }
        if extra:
            dossier.update(extra)

        try:
            ts_file = time.strftime("%Y%m%d_%H%M%S", time.localtime(now))
            ms = int((now % 1.0) * 1000)
            path = self.dossier_dir / f"dossier_{ts_file}_{ms:03d}.json"
            _atomic_write_json(path, dossier)
            dossier["dossier_path"] = str(path)
            with open(self.investigation_ledger, "a", encoding="utf-8") as lf:
                lf.write(json.dumps(dossier, ensure_ascii=False) + "\n")
            self._prune_dossiers()
        except Exception as exc:
            logger.warning(f"No se pudo escribir expediente biométrico: {exc}")
        return dossier

    def _prune_dossiers(self) -> None:
        try:
            keep = max(20, int(self.config.get("face_intel_max_dossiers", 1000)))
            files = sorted(
                self.dossier_dir.glob("dossier_*.json"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            for old in files[keep:]:
                old.unlink(missing_ok=True)
            keep_faces = max(50, int(self.config.get("face_intel_max_face_crops", 2000)))
            crops = sorted(
                self.faces_dir.glob("*.jpg"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            for old in crops[keep_faces:]:
                old.unlink(missing_ok=True)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Registro / Enrolamiento / Promoción / Gestión
    # ------------------------------------------------------------------
    def _sync_individual_tracker(
        self,
        person_id: str,
        name: str,
        relation: str = "",
        aligned_bgr: Optional[np.ndarray] = None,
    ) -> None:
        """Sincroniza silenciosamente el nombre con IndividualTracker si está accesible."""
        try:
            # Evitar contaminar el registro global de producción durante pruebas automatizadas.
            if os.environ.get("PYTEST_CURRENT_TEST"):
                return
            from core.individual_tracker import get_individual_tracker

            thumb_b64 = ""
            if aligned_bgr is not None and aligned_bgr.size > 0:
                small = cv2.resize(aligned_bgr, (64, 64), interpolation=cv2.INTER_AREA)
                ok, buf = cv2.imencode(".jpg", small, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
                if ok:
                    thumb_b64 = "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode("ascii")
            get_individual_tracker().name_individual(
                target_id=person_id,
                name=name,
                role=relation or "Persona Conocida",
                thumbnail_b64=thumb_b64 or None,
            )
        except Exception:
            pass

    def enroll_from_embedding(
        self,
        name: str,
        embedding: np.ndarray,
        *,
        age: Optional[float] = None,
        relation: str = "",
        watch: bool = False,
        notes: str = "",
        preferred_name: str = "",
        preferred_greeting: str = "",
        source: str = "manual",
        aligned_bgr: Optional[np.ndarray] = None,
        face_score: float = 1.0,
    ) -> Dict[str, Any]:
        """Registra una persona conocida o añade una nueva muestra biométrica si ya existe."""
        clean_name = sanitize_person_name(name, strict_interview=False) or str(name or "").strip()
        if not clean_name:
            return {"ok": False, "error": "El nombre proporcionado no es válido."}
        emb_norm = _l2_normalize(embedding)
        if emb_norm.size < 32:
            return {"ok": False, "error": "Embedding biométrico inválido."}

        target_key = normalize_person_key(clean_name)
        now = time.time()
        now_iso = time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(now))

        with self._registry_lock:
            index = _load_json(self.known_index_path, {"persons": []})
            existing = list(index.get("persons", []))

            matched_entry: Optional[Dict[str, Any]] = None
            for p in existing:
                if normalize_person_key(str(p.get("name", ""))) == target_key:
                    matched_entry = p
                    break

            if matched_entry is not None:
                person_id = str(matched_entry["person_id"])
                emb_file = str(matched_entry.get("embedding_file") or f"{person_id}.npy")
                emb_path = self.known_dir / emb_file
                if emb_path.is_file():
                    prev_mat = _normalize_embedding_matrix(np.load(emb_path))
                    # Evitar duplicados casi idénticos (>0.97)
                    if float(np.max(prev_mat @ emb_norm)) < 0.97:
                        updated = np.vstack([prev_mat, emb_norm.reshape(1, -1)])
                        if updated.shape[0] > self.max_embeddings_per_person:
                            updated = updated[-self.max_embeddings_per_person :]
                    else:
                        updated = prev_mat
                else:
                    updated = emb_norm.reshape(1, -1)
                np.save(emb_path, updated.astype(np.float32))
                matched_entry["name"] = clean_name
                if age is not None:
                    matched_entry["age"] = age
                if relation.strip():
                    matched_entry["relation"] = relation.strip()
                if notes.strip():
                    matched_entry["notes"] = notes.strip()
                if preferred_name.strip():
                    matched_entry["preferred_name"] = preferred_name.strip()
                if preferred_greeting.strip():
                    matched_entry["preferred_greeting"] = preferred_greeting.strip()
                if watch:
                    matched_entry["watch"] = True
                matched_entry["samples_count"] = int(updated.shape[0])
                matched_entry["updated_at"] = now
                matched_entry["updated_iso"] = now_iso
                entry = matched_entry
                action = "updated"
            else:
                next_num = 1
                for p in existing:
                    pid = str(p.get("person_id", ""))
                    if pid.startswith("p_"):
                        try:
                            next_num = max(next_num, int(pid.split("_", 1)[1]) + 1)
                        except Exception:
                            pass
                person_id = f"p_{next_num:04d}"
                emb_file = f"{person_id}.npy"
                np.save(self.known_dir / emb_file, emb_norm.reshape(1, -1).astype(np.float32))
                entry = {
                    "person_id": person_id,
                    "name": clean_name,
                    "preferred_name": preferred_name.strip(),
                    "preferred_greeting": preferred_greeting.strip(),
                    "age": age,
                    "relation": relation.strip(),
                    "watch": bool(watch),
                    "notes": notes.strip(),
                    "source": source,
                    "embedding_file": emb_file,
                    "samples_count": 1,
                    "seen_count": 0,
                    "greet_count": 0,
                    "created_at": now,
                    "created_iso": now_iso,
                    "updated_at": now,
                    "updated_iso": now_iso,
                }
                existing.append(entry)
                action = "created"

            if aligned_bgr is not None and aligned_bgr.size > 0:
                ref_photo = self.known_dir / f"{person_id}.jpg"
                try:
                    cv2.imwrite(str(ref_photo), aligned_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 94])
                    entry["reference_photo"] = str(ref_photo)
                except Exception:
                    pass

            _atomic_write_json(self.known_index_path, {"persons": existing})
            self._load_known_persons(force=True)

        self._sync_individual_tracker(person_id, clean_name, relation=entry.get("relation", ""), aligned_bgr=aligned_bgr)
        logger.info(
            f"✅ [FACE-INTEL] Persona {action}: '{clean_name}' ({person_id}, "
            f"muestras={entry.get('samples_count', 1)}, origen={source})."
        )
        return {"ok": True, "action": action, "person": entry, "face_score": float(face_score)}

    def enroll_from_bgr(
        self,
        name: str,
        bgr_img: np.ndarray,
        *,
        age: Optional[float] = None,
        relation: str = "",
        watch: bool = False,
        notes: str = "",
        preferred_name: str = "",
        preferred_greeting: str = "",
        source: str = "manual",
    ) -> Dict[str, Any]:
        """Detecta rostro en una imagen BGR en memoria y registra/actualiza a la persona."""
        self._ensure_models()
        if not self._models_ready:
            return {"ok": False, "error": self._init_error or "motor facial no disponible"}
        feat, aligned, score, _bbox = self.extract_face_from_bgr(bgr_img)
        if feat is None:
            return {"ok": False, "error": "No se detectó ningún rostro claro en la imagen."}
        return self.enroll_from_embedding(
            name=name,
            embedding=feat,
            age=age,
            relation=relation,
            watch=watch,
            notes=notes,
            preferred_name=preferred_name,
            preferred_greeting=preferred_greeting,
            source=source,
            aligned_bgr=aligned,
            face_score=score,
        )

    def enroll_person(
        self,
        name: str,
        photo_path: Path,
        age: Optional[float] = None,
        relation: str = "",
        watch: bool = False,
        notes: str = "",
        preferred_name: str = "",
        preferred_greeting: str = "",
        source: str = "manual",
    ) -> Dict[str, Any]:
        self._ensure_models()
        if not self._models_ready:
            return {"ok": False, "error": self._init_error or "motor facial no disponible"}
        img = cv2.imread(str(photo_path), cv2.IMREAD_COLOR)
        if img is None:
            return {"ok": False, "error": f"No se pudo leer la fotografía: {photo_path}"}
        return self.enroll_from_bgr(
            name=name,
            bgr_img=img,
            age=age,
            relation=relation,
            watch=watch,
            notes=notes,
            preferred_name=preferred_name,
            preferred_greeting=preferred_greeting,
            source=source,
        )

    def promote_unknown(
        self,
        unknown_id: str,
        name: str,
        *,
        age: Optional[float] = None,
        relation: str = "",
        watch: bool = False,
        notes: str = "",
        preferred_name: str = "",
        preferred_greeting: str = "",
        source: str = "promote_unknown",
    ) -> Dict[str, Any]:
        """Promueve un visitante anónimo U-#### a persona conocida con nombre real."""
        uid = str(unknown_id or "").strip().upper()
        if not uid:
            return {"ok": False, "error": "Debe indicar un unknown_id (ej. U-0001)."}
        with self._registry_lock:
            self._load_unknown_visitors(force=True)
            target = None
            for v in self._unknown_visitors:
                if str(v.get("person_id", "")).upper() == uid:
                    target = v
                    break
            if target is None:
                return {"ok": False, "error": f"No existe el visitante no registrado {uid}."}
            emb = target.get("_embedding")
            if emb is None:
                return {"ok": False, "error": f"El visitante {uid} no tiene embedding válido."}

            aligned_bgr = None
            crop_candidates: List[Path] = []
            if target.get("last_crop_path"):
                crop_candidates.append(Path(str(target["last_crop_path"])))
            crop_candidates.extend(
                sorted(
                    self.faces_dir.glob(f"*_{uid}.jpg"),
                    key=lambda p: p.stat().st_mtime,
                    reverse=True,
                )
            )
            for cp in crop_candidates:
                if cp.is_file():
                    aligned_bgr = cv2.imread(str(cp), cv2.IMREAD_COLOR)
                    if aligned_bgr is not None:
                        break

            res = self.enroll_from_embedding(
                name=name,
                embedding=emb,
                age=age if age is not None else target.get("last_age_estimate"),
                relation=relation,
                watch=watch,
                notes=notes or f"Promovido desde {uid}",
                preferred_name=preferred_name,
                preferred_greeting=preferred_greeting,
                source=source,
                aligned_bgr=aligned_bgr,
                face_score=0.90,
            )
            if res.get("ok"):
                self._unknown_visitors = [
                    v for v in self._unknown_visitors if str(v.get("person_id", "")).upper() != uid
                ]
                self._save_unknown_visitors()
                res["promoted_from"] = uid
            return res

    def rename_person(
        self,
        person_id_or_name: str,
        new_name: str,
        *,
        preferred_name: Optional[str] = None,
        preferred_greeting: Optional[str] = None,
        relation: Optional[str] = None,
        watch: Optional[bool] = None,
        notes: str = "",
    ) -> Dict[str, Any]:
        """Renombra una persona conocida conservando su identidad biométrica (mismo person_id)."""
        needle = str(person_id_or_name or "").strip()
        needle_key = normalize_person_key(needle)
        if not needle:
            return {"ok": False, "error": "Indica el person_id o el nombre actual de la persona."}
        clean_name = sanitize_person_name(new_name, strict_interview=False) or str(new_name or "").strip()
        if not clean_name:
            return {"ok": False, "error": "El nuevo nombre proporcionado no es válido."}
        new_key = normalize_person_key(clean_name)
        now = time.time()
        now_iso = time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(now))

        with self._registry_lock:
            index = _load_json(self.known_index_path, {"persons": []})
            persons = list(index.get("persons", []))
            target: Optional[Dict[str, Any]] = None
            for p in persons:
                pid = str(p.get("person_id") or "")
                pname_key = normalize_person_key(str(p.get("name") or ""))
                if pid == needle or (needle_key and pname_key == needle_key):
                    target = p
                    break
            if target is None:
                return {"ok": False, "error": f"No existe '{needle}' en el registro local."}
            for p in persons:
                if p is target:
                    continue
                if normalize_person_key(str(p.get("name") or "")) == new_key:
                    return {
                        "ok": False,
                        "error": f"Ya existe otra persona registrada como '{clean_name}' ({p.get('person_id')}).",
                    }

            previous_name = str(target.get("name") or "")
            target["name"] = clean_name
            if preferred_name is not None:
                target["preferred_name"] = str(preferred_name or "").strip()
            if preferred_greeting is not None:
                target["preferred_greeting"] = str(preferred_greeting or "").strip()
            if relation is not None:
                target["relation"] = str(relation or "").strip()
            if watch is not None:
                target["watch"] = bool(watch)
            if notes.strip():
                target["notes"] = notes.strip()
            target["updated_at"] = now
            target["updated_iso"] = now_iso

            _atomic_write_json(self.known_index_path, {"persons": persons})
            self._load_known_persons(force=True)
            saved = {k: v for k, v in target.items() if not str(k).startswith("_")}

        self._sync_individual_tracker(
            str(saved.get("person_id") or ""),
            clean_name,
            relation=str(saved.get("relation") or ""),
        )
        logger.info(
            f"✏️ [FACE-INTEL] Persona renombrada: '{previous_name}' -> '{clean_name}' "
            f"({saved.get('person_id')}), identidad biométrica preservada."
        )
        return {
            "ok": True,
            "action": "renamed",
            "previous_name": previous_name,
            "person": saved,
        }

    def forget_person(self, person_id_or_name: str) -> Dict[str, Any]:
        needle = str(person_id_or_name or "").strip()
        needle_key = normalize_person_key(needle)
        with self._registry_lock:
            index = _load_json(self.known_index_path, {"persons": []})
            persons = index.get("persons", [])
            removed: List[Dict[str, Any]] = []
            kept: List[Dict[str, Any]] = []
            for p in persons:
                pid = str(p.get("person_id") or "")
                pname_key = normalize_person_key(str(p.get("name") or ""))
                if pid == needle or (needle_key and pname_key == needle_key):
                    removed.append(p)
                else:
                    kept.append(p)
            if not removed:
                return {"ok": False, "error": f"No existe '{needle}' en el registro local."}
            for p in removed:
                if p.get("embedding_file"):
                    (self.known_dir / str(p["embedding_file"])).unlink(missing_ok=True)
                if p.get("reference_photo"):
                    Path(str(p["reference_photo"])).unlink(missing_ok=True)
            _atomic_write_json(self.known_index_path, {"persons": kept})
            self._load_known_persons(force=True)
            return {
                "ok": True,
                "removed": [str(p.get("person_id")) for p in removed],
                "removed_names": [str(p.get("name")) for p in removed],
            }

    def list_known_persons(self) -> List[Dict[str, Any]]:
        return [
            {k: v for k, v in p.items() if not str(k).startswith("_")}
            for p in self._load_known_persons(force=True)
        ]

    def list_unknown_visitors(self, limit: int = 20) -> List[Dict[str, Any]]:
        self._load_unknown_visitors(force=True)
        items = []
        for v in self._unknown_visitors:
            item = {k: val for k, val in v.items() if not str(k).startswith("_") and k != "embedding_b64"}
            pid = str(item.get("person_id") or "")
            if pid and not item.get("last_crop_path"):
                crops = sorted(
                    self.faces_dir.glob(f"*_{pid}.jpg"),
                    key=lambda p: p.stat().st_mtime,
                    reverse=True,
                )
                if crops:
                    item["last_crop_path"] = str(crops[0])
            items.append(item)
        items.sort(key=lambda x: float(x.get("last_seen_ts") or 0.0), reverse=True)
        return items[: max(1, int(limit))]

    def get_person(self, person_id_or_name: str) -> Optional[Dict[str, Any]]:
        needle = str(person_id_or_name or "").strip()
        needle_key = normalize_person_key(needle)
        for p in self._load_known_persons():
            if str(p.get("person_id") or "") == needle or (
                needle_key and normalize_person_key(str(p.get("name") or "")) == needle_key
            ):
                return {k: v for k, v in p.items() if not str(k).startswith("_")}
        return None


def _load_config() -> Dict[str, Any]:
    path = BASE_DIR / "tapo_c310_config.json"
    return _load_json(path, {})


def main() -> int:
    parser = argparse.ArgumentParser(description="TARDIS Face Intel · Analítica biométrica facial local")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_analyze = sub.add_parser("analyze", help="Analizar una fotografía")
    p_analyze.add_argument("--photo", type=Path, required=True)
    p_analyze.add_argument("--dwell", type=float, default=0.0)

    p_enroll = sub.add_parser("enroll", help="Registrar o actualizar una persona conocida")
    p_enroll.add_argument("--name", required=True)
    p_enroll.add_argument("--photo", type=Path, required=True)
    p_enroll.add_argument("--age", type=float, default=None)
    p_enroll.add_argument("--relation", default="")
    p_enroll.add_argument("--preferred-name", default="")
    p_enroll.add_argument("--preferred-greeting", default="")
    p_enroll.add_argument("--notes", default="")
    p_enroll.add_argument("--watch", action="store_true")

    p_promote = sub.add_parser("promote", help="Promover un visitante U-#### a persona conocida")
    p_promote.add_argument("--unknown-id", required=True)
    p_promote.add_argument("--name", required=True)
    p_promote.add_argument("--age", type=float, default=None)
    p_promote.add_argument("--relation", default="")
    p_promote.add_argument("--preferred-name", default="")
    p_promote.add_argument("--preferred-greeting", default="")
    p_promote.add_argument("--notes", default="")

    sub.add_parser("list", help="Listar personas registradas")
    sub.add_parser("unknowns", help="Listar visitantes no registrados recientes (U-####)")

    p_forget = sub.add_parser("forget", help="Eliminar una persona registrada")
    p_forget.add_argument("--person-id", required=True)

    p_rename = sub.add_parser("rename", help="Renombrar una persona conservando su biometría")
    p_rename.add_argument("--person-id", required=True, help="person_id (p_0002) o nombre actual")
    p_rename.add_argument("--new-name", required=True)
    p_rename.add_argument("--preferred-name", default=None)
    p_rename.add_argument("--preferred-greeting", default=None)
    p_rename.add_argument("--relation", default=None)
    p_rename.add_argument("--notes", default="")
    p_rename.add_argument("--watch", action="store_true")

    args = parser.parse_args()
    engine = FaceIntelEngine(_load_config())

    if args.cmd == "analyze":
        img = cv2.imread(str(args.photo), cv2.IMREAD_COLOR)
        if img is None:
            print(json.dumps({"ok": False, "error": "fotografía ilegible"}))
            return 1
        h, w = img.shape[:2]
        person = PersonIntelInput(x1=0, y1=0, x2=w, y2=h, confidence=1.0, dwell_sec=args.dwell)
        records = engine.analyze(img, [person], save_crops=False)
        print(json.dumps({"ok": True, "records": records}, indent=2, ensure_ascii=False))
        return 0

    if args.cmd == "enroll":
        res = engine.enroll_person(
            name=args.name,
            photo_path=args.photo,
            age=args.age,
            relation=args.relation,
            watch=args.watch,
            notes=args.notes,
            preferred_name=args.preferred_name,
            preferred_greeting=args.preferred_greeting,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("ok") else 1

    if args.cmd == "promote":
        res = engine.promote_unknown(
            unknown_id=args.unknown_id,
            name=args.name,
            age=args.age,
            relation=args.relation,
            notes=args.notes,
            preferred_name=args.preferred_name,
            preferred_greeting=args.preferred_greeting,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("ok") else 1

    if args.cmd == "list":
        print(json.dumps({"ok": True, "persons": engine.list_known_persons()}, indent=2, ensure_ascii=False))
        return 0

    if args.cmd == "unknowns":
        print(json.dumps({"ok": True, "unknowns": engine.list_unknown_visitors()}, indent=2, ensure_ascii=False))
        return 0

    if args.cmd == "forget":
        res = engine.forget_person(args.person_id)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("ok") else 1

    if args.cmd == "rename":
        res = engine.rename_person(
            args.person_id,
            args.new_name,
            preferred_name=args.preferred_name,
            preferred_greeting=args.preferred_greeting,
            relation=args.relation,
            watch=True if args.watch else None,
            notes=args.notes,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("ok") else 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())

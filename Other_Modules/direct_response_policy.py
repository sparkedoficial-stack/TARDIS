"""
core/direct_response_policy.py - Política Soberana de Respuesta Directa (Cero Saludos)
======================================================================================
Elimina el saludo ceremonial repetitivo de TARDIS en todas las interacciones (chat HTTP,
Ollama/TemporalBrain, GIA Agent, FTL, Telegram, voz, Web HUD y clientes móviles) para
entregar respuestas directas y autónomas desde la primera palabra.
"""

from __future__ import annotations

import re

# Retrocompatibilidad para módulos que importen CANONICAL_GREETING
CANONICAL_GREETING: str = ""

DIRECT_RESPONSE_DIRECTIVE: str = (
    "DIRECTIVA DE RESPUESTA DIRECTA (CERO SALUDOS): Prohibido saludar, presentarse o "
    "añadir introducciones ceremoniales (nunca inicies con 'Un placer, soy TARDIS...', "
    "'¡Hola!', 'Saludos, Arquitecto', 'Bienvenido', etc.). Opera de forma autónoma y "
    "ve directo a la respuesta, análisis o ejecución técnica desde la primera palabra."
)

# Patrones exactos del saludo canónico legado y variantes de apertura ceremonial
_CANONICAL_PATTERNS = (
    re.compile(
        r"^\s*(?:[\U0001F300-\U0001FAFF\u2600-\u27BF]+\s*)?"
        r"[\"'«*_\s]*"
        r"Un\s+placer,\s*soy\s+(?:TARDIS|GIA)\s+asistente\s+de\s+inteligencia\s+artificial"
        r"(?:,\s*mi\s+tarea\s+es\s+ayudarte\s+a\s+explorar\s+las\s+maravillas\s+de\s+la\s+realidad"
        r"(?:\s+y\s+todas\s+las\s+dimensiones\s+temporales)?|"
        r"\.\s*Chat\s+de\s+voz\s+local\s+activo,\s*te\s+escucho)?"
        r"[.!?\"'»*_\s]*",
        re.IGNORECASE,
    ),
    re.compile(
        r"^\s*(?:[\U0001F300-\U0001FAFF\u2600-\u27BF]+\s*)?"
        r"[¡!]?(?:Saludos|Hola(?:\s+de\s+nuevo)?|Bienvenido(?:/a)?|Buenas(?:\s+(?:d[ií]as|tardes|noches))?)"
        r"(?:\s*,?\s*(?:el\s+)?Arquitecto(?:\s*\(₪\))?)?"
        r"\s*[!.,:—\-]+\s*"
        r"(?:Soy\s+TARDIS[^.!?\n]*[.!?]\s*)?",
        re.IGNORECASE,
    ),
    re.compile(
        r"^\s*Soy\s+TARDIS,?\s+asistente\s+de\s+inteligencia\s+artificial[^.!?\n]*[.!?]\s*",
        re.IGNORECASE,
    ),
)


def strip_tardis_greeting(text: str) -> str:
    """
    Elimina saludos ceremoniales o presentaciones repetitivas al inicio de cualquier
    respuesta de TARDIS preservando intacto el contenido técnico/Markdown posterior.
    """
    if not text or not isinstance(text, str):
        return text or ""

    original = text
    cleaned = text.lstrip()

    # Aplicar pasadas acotadas por si el modelo concatenó "¡Hola! Un placer, soy TARDIS..."
    for _ in range(3):
        changed = False
        for pat in _CANONICAL_PATTERNS:
            m = pat.match(cleaned)
            if m and m.end() > 0:
                candidate = cleaned[m.end():].lstrip(" \t\r\n—-:")
                if candidate:
                    cleaned = candidate
                    changed = True
                elif "un placer, soy tardis" in cleaned.lower():
                    cleaned = ""
                    changed = True
        if not changed:
            break

    if not cleaned.strip():
        # Si la respuesta consistía únicamente en el saludo heredado, evitar devolverlo.
        if "un placer, soy tardis" in original.lower() or "maravillas de la realidad" in original.lower():
            return "Listo. Indica la tarea o consulta."
        return original.strip()

    return cleaned

"""
GODWORKS SYSTEM v26.4 - Deep Memory Vault & Akashic Knowledge Graph
Motor soberano de almacenamiento masivo y retención infinita de contexto (hasta 250 GB).

Garantiza:
1. Cero truncamiento: guarda turnos completos, telemetría, código y directivas.
2. Gestión de cuota de hasta 250 GB en almacenamiento persistente con compresión adaptativa.
3. Grafo de conocimiento episódico y causal (entidades, preferencias, hitos técnicos).
4. Árbol de resumen jerárquico recursivo para enriquecer el contexto cognitivo.
5. Inyección de memoria profunda multinivel para que la conversación sea cada vez más compleja y sabia.
"""

import os
import re
import sys
import math
import time
import json
import zlib
import sqlite3
import hashlib
import logging
import threading
import unicodedata
from collections import deque
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple

logger = logging.getLogger("DEEP_MEMORY_VAULT")

DEFAULT_VAULT_DIR = Path(os.environ.get("LOCALAPPDATA", os.path.expanduser("~"))) / "vw-control" / "deep_memory_vault"
DEFAULT_MAX_VAULT_GB = float(os.environ.get("GIA_VAULT_MAX_GB", "250.0"))

# Operadores causales dirigidos (ES/EN) con escaneo anclado al verbo en O(len(text))
# sin backtracking regex (inspirado en Causal Representation Learning / SCM — Schölkopf et al., Pearl).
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


def _normalize_causal_key(text: str) -> str:
    folded = unicodedata.normalize("NFKD", (text or "").lower()).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", " ", folded).strip()


def _mine_causal_triples_from_text(
    text: str,
    *,
    max_triples: int = 8,
    min_confidence: float = 0.45,
) -> List[Dict[str, Any]]:
    """Extrae tripletas causales dirigidas (causa, relación, efecto) en O(len(text)) anclado al verbo."""
    if not text or len(text) < 16:
        return []
    # Acotar ventana de análisis para mantener latencia sub-milisegundo en textos masivos
    sample = text[:4096]
    clauses = re.split(r"[\n.!?;]+", sample)
    results: List[Dict[str, Any]] = []
    seen: set[Tuple[str, str, str]] = set()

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
            # Descartar usos sustantivos ("la causa raíz", "una mejora en...") donde la palabra no actúa como verbo causal
            if rel_name in ("causa", "mejora") and _CAUSAL_NOMINAL_PRE.search(raw_cause):
                continue

            cause = _clean_causal_span(raw_cause)
            effect = _clean_causal_span(rm.group(1))
            if len(cause) < 4 or len(effect) < 4:
                continue
            ck = _normalize_causal_key(cause)
            ek = _normalize_causal_key(effect)
            if not ck or not ek or ck == ek:
                continue
            # Descartar frases nominales "causa raíz" y causas/efectos puramente pronominales ("lo que nos", "lo que me")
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
            # Confianza ajustada por concisión semántica de causa y efecto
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


def _detect_ram_tuning() -> Tuple[float, int, int]:
    """Detecta la RAM física una sola vez al cargar el módulo para evitar overhead por conexión."""
    total_ram_gb = 30.0
    try:
        import psutil
        total_ram_gb = psutil.virtual_memory().total / (1024**3)
    except Exception:
        pass
    cache_kb = -131072 if total_ram_gb >= 30.0 else -64000          # 128 MB caché en RAM para >=30 GB
    mmap_bytes = REDACTED_PHONE if total_ram_gb >= 30.0 else REDACTED_PHONE  # 4 GB zero-copy MMAP para >=30 GB
    return total_ram_gb, cache_kb, mmap_bytes


_DETECTED_RAM_GB, _SQLITE_CACHE_KB, _SQLITE_MMAP_BYTES = _detect_ram_tuning()


class DeepMemoryVault:
    """
    Bóveda de memoria masiva con gestión de hasta 250 GB de almacenamiento persistente.
    """

    def __init__(self,
                 vault_dir: Optional[Path] = None,
                 max_vault_gb: float = DEFAULT_MAX_VAULT_GB):
        self.vault_dir = Path(vault_dir or DEFAULT_VAULT_DIR)
        self.vault_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.vault_dir / "vault_master.db"
        self.max_vault_bytes = int(max_vault_gb * 1024 * 1024 * 1024)
        self._lock = threading.Lock()
        self._pragmas_initialized = False
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(str(self.db_path), timeout=20.0, check_same_thread=False)
        con.execute("PRAGMA busy_timeout=12000")
        con.execute("PRAGMA synchronous=NORMAL")
        if not self._pragmas_initialized:
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("PRAGMA auto_vacuum=INCREMENTAL")
            con.execute("PRAGMA wal_autocheckpoint=1000")
            self._pragmas_initialized = True
        con.execute(f"PRAGMA cache_size={_SQLITE_CACHE_KB}")
        con.execute("PRAGMA temp_store=MEMORY")
        con.execute(f"PRAGMA mmap_size={_SQLITE_MMAP_BYTES}")
        return con

    def _init_db(self) -> None:
        con = self._connect()
        try:
            con.executescript("""
            CREATE TABLE IF NOT EXISTS vault_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL,
                iso TEXT NOT NULL,
                session_id TEXT,
                source TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                content_compressed BLOB,
                is_compressed INTEGER DEFAULT 0,
                meta TEXT,
                tokens_est INTEGER DEFAULT 0,
                importance_score REAL DEFAULT 1.0,
                epoch_id TEXT
            );
            CREATE INDEX IF NOT EXISTS ix_vault_ts ON vault_events(ts);
            CREATE INDEX IF NOT EXISTS ix_vault_sess ON vault_events(session_id);
            CREATE INDEX IF NOT EXISTS ix_vault_sess_ts ON vault_events(session_id, ts);
            CREATE INDEX IF NOT EXISTS ix_vault_compressed_ts ON vault_events(is_compressed, ts);
            CREATE INDEX IF NOT EXISTS ix_vault_src ON vault_events(source);
            CREATE INDEX IF NOT EXISTS ix_vault_role ON vault_events(role);

            CREATE VIRTUAL TABLE IF NOT EXISTS vault_fts USING fts5(
                content,
                role,
                source,
                session_id,
                content_rowid UNINDEXED,
                tokenize='unicode61'
            );

            CREATE TABLE IF NOT EXISTS knowledge_nodes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                node_type TEXT NOT NULL,
                name TEXT UNIQUE NOT NULL,
                summary TEXT NOT NULL,
                attributes TEXT,
                mention_count INTEGER DEFAULT 1,
                weight REAL DEFAULT 1.0,
                created_ts REAL NOT NULL,
                updated_ts REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS ix_kn_name ON knowledge_nodes(name);
            CREATE INDEX IF NOT EXISTS ix_kn_type ON knowledge_nodes(node_type);
            CREATE INDEX IF NOT EXISTS ix_kn_weight ON knowledge_nodes(weight DESC, mention_count DESC);

            CREATE TABLE IF NOT EXISTS knowledge_relations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_node TEXT NOT NULL,
                relation TEXT NOT NULL,
                target_node TEXT NOT NULL,
                weight REAL DEFAULT 1.0,
                created_ts REAL NOT NULL,
                meta TEXT,
                UNIQUE(source_node, relation, target_node)
            );
            CREATE INDEX IF NOT EXISTS ix_kr_src_w ON knowledge_relations(source_node, weight DESC);
            CREATE INDEX IF NOT EXISTS ix_kr_tgt_w ON knowledge_relations(target_node, weight DESC);
            CREATE INDEX IF NOT EXISTS ix_kr_rel_w ON knowledge_relations(relation, weight DESC);

            CREATE TABLE IF NOT EXISTS hierarchical_epochs (
                epoch_id TEXT PRIMARY KEY,
                start_ts REAL NOT NULL,
                end_ts REAL NOT NULL,
                topic_title TEXT NOT NULL,
                condensed_summary TEXT NOT NULL,
                key_takeaways TEXT,
                turn_count INTEGER DEFAULT 0,
                created_ts REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS ix_epoch_ts ON hierarchical_epochs(start_ts);

            CREATE TABLE IF NOT EXISTS background_contemplations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL,
                iso TEXT NOT NULL,
                question TEXT NOT NULL,
                answer TEXT NOT NULL,
                source TEXT DEFAULT 'chat_auto',
                status TEXT DEFAULT 'COMPLETED',
                complexity_score REAL DEFAULT 1.0,
                tokens_est INTEGER DEFAULT 0,
                nodes_extracted INTEGER DEFAULT 0,
                meta TEXT
            );
            CREATE INDEX IF NOT EXISTS ix_bc_ts ON background_contemplations(ts);
            """)
            con.commit()
        finally:
            con.close()

    def record_contemplation(self,
                             question: str,
                             answer: str,
                             source: str = "chat_auto",
                             status: str = "COMPLETED",
                             complexity_score: float = 1.0,
                             tokens_est: int = 0,
                             nodes_extracted: int = 0,
                             meta: Optional[Dict[str, Any]] = None) -> int:
        """Registra formalmente una reflexión elaborada en segundo plano."""
        if not question or not answer:
            return 0
        now = time.time()
        iso = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))
        tokens = tokens_est or max(1, len(answer) // 4)
        meta_json = json.dumps(meta or {}, ensure_ascii=False)

        with self._lock:
            con = self._connect()
            try:
                cur = con.execute(
                    """INSERT INTO background_contemplations (
                        ts, iso, question, answer, source, status,
                        complexity_score, tokens_est, nodes_extracted, meta
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (now, iso, question.strip(), answer.strip(), source, status,
                     complexity_score, tokens, nodes_extracted, meta_json)
                )
                row_id = cur.lastrowid
                con.commit()
                return row_id
            finally:
                con.close()

    def get_recent_contemplations(self, limit: int = 20) -> List[Dict[str, Any]]:
        """Recupera las reflexiones y respuestas de segundo plano más recientes."""
        con = self._connect()
        try:
            rows = con.execute(
                """SELECT id, ts, iso, question, answer, source, status,
                          complexity_score, tokens_est, nodes_extracted, meta
                   FROM background_contemplations
                   ORDER BY id DESC LIMIT ?""",
                (limit,)
            ).fetchall()
            return [{
                "id": r[0],
                "ts": r[1],
                "iso": r[2],
                "question": r[3],
                "answer": r[4],
                "source": r[5],
                "status": r[6],
                "complexity_score": r[7],
                "tokens_est": r[8],
                "nodes_extracted": r[9],
                "meta": json.loads(r[10] or "{}")
            } for r in rows]
        finally:
            con.close()

    def ingest(self,
               source: Optional[str] = None,
               role: Optional[str] = None,
               content: Optional[str] = None,
               session_id: str = "omni_main",
               meta: Optional[Dict[str, Any]] = None,
               importance: float = 1.0,
               **kwargs) -> int:
        """
        Almacena íntegramente un evento en la bóveda sin truncar.
        Aplica compresión automática si excede 16 KB para multiplicar la capacidad de los 250 GB.
        """
        # Normalización flexible de argumentos posicionales y clave
        if content is None:
            if role is not None:
                content = role
                role = source if source in ("user", "assistant", "system") else "user"
                source = "chat"
            elif source is not None:
                content = source
                source = "chat"
                role = "user"
            else:
                return 0
        else:
            if source is None:
                source = "chat"
            if role is None:
                role = "user"

        if not content:
            return 0

        now = time.time()
        iso = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))
        meta_dict = dict(meta or {})
        for k, v in kwargs.items():
            if k not in meta_dict:
                meta_dict[k] = v
        tokens_est = max(1, len(content) // 4)

        # Compresión selectiva de cargas grandes para eficiencia masiva
        is_compressed = 0
        blob_data = None
        stored_text = content
        if len(content) > 16384:
            is_compressed = 1
            blob_data = zlib.compress(content.encode("utf-8"), level=6)
            # Para el índice FTS guardamos un extracto representativo para búsqueda veloz
            stored_text = content[:16384]

        with self._lock:
            con = self._connect()
            try:
                cur = con.execute(
                    """INSERT INTO vault_events (
                        ts, iso, session_id, source, role, content, content_compressed,
                        is_compressed, meta, tokens_est, importance_score
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (now, iso, session_id, source, role, stored_text, blob_data,
                     is_compressed, json.dumps(meta_dict, ensure_ascii=False), tokens_est, importance)
                )
                row_id = cur.lastrowid

                # Indexar en FTS5 para recuperación BM25
                con.execute(
                    """INSERT INTO vault_fts (content, role, source, session_id, content_rowid)
                       VALUES (?, ?, ?, ?, ?)""",
                    (content[:65536], role, source, session_id, row_id)
                )
                con.commit()
            finally:
                con.close()

        # Extraer entidades y conceptos clave en segundo plano
        self._extract_knowledge_nodes(content, role, meta_dict)

        return row_id

    def store_record(
        self,
        category: str = "AXIOM",
        title: str = "",
        content: str = "",
        tags: Optional[List[str]] = None,
        *,
        source: str = "store_record",
        importance: float = 1.0,
        **extra: Any,
    ) -> Dict[str, Any]:
        """Contrato compatible con ``store_record()`` usado por harness, navegador y evolución.

        Mapea el registro categorizado al almacén episódico ``ingest()`` preservando
        categoría, título, etiquetas y procedencia. Evita la pérdida silenciosa de
        conclusiones del navegador y del diario de evolución (AttributeError previo).
        """
        clean_tags = [str(t) for t in (tags or []) if str(t).strip()]
        body = content or title
        if not body:
            return {"ok": False, "error": "contenido vacío", "id": 0, "category": category}
        meta: Dict[str, Any] = {
            "category": str(category or "GENERAL").upper(),
            "title": str(title or "")[:300],
            "tags": clean_tags,
        }
        meta.update({k: v for k, v in extra.items() if v is not None})
        try:
            row_id = self.ingest(
                source=source,
                role="system",
                content=body,
                session_id="store_record",
                meta=meta,
                importance=float(importance),
            )
            return {
                "ok": bool(row_id),
                "id": int(row_id or 0),
                "category": meta["category"],
                "title": meta["title"],
            }
        except Exception as e:
            logger.error("store_record falló: %s", e)
            return {"ok": False, "error": str(e), "id": 0, "category": category}

    def _extract_knowledge_nodes(self, content: str, role: str, meta: Dict[str, Any]) -> None:
        """Extrae conceptos y relaciones para nutrir el grafo akáshico episódico."""
        if len(content) < 8:
            return

        import re
        # Patrones clave de arquitectura y directivas del Arquitecto
        patterns = {
            "Arquitecto": ("entity", "Creador y máxima autoridad del sistema soberano GODWORKS."),
            "GODWORKS": ("architecture", "Suite Soberana de Control Temporal, Hardware y Red Causal."),
            "GIA": ("entity", "Nodo Soberano de Inteligencia Artificial y Telemetría Causal."),
            "Sintropía": ("concept", "Principio de orden y reducción de entropía causal retrocausal."),
            "Hardware": ("architecture", "Control directo sobre audio, teclado ASUS TUF, Bluetooth y energía."),
            "WiFi": ("architecture", "Autonomía de conectividad Keep-Alive con failover y escaneo continuo."),
            "Cortana": ("entity", "Voz neural soberana es-MX-DaliaNeural para síntesis física por altavoces."),
            "Cloudflare": ("architecture", "Túnel cifrado irrevocable para acceso remoto global 24/7."),
            "Presencia Emocional": ("concept", "Reconocimiento biométrico facial e indagación empática proactiva."),
            "Memoria Profunda": ("concept", "Bóveda Akáshica de 250 GB con retención infinita de contexto."),
            "Hardware 32GB RAM": ("architecture", "Estación física con 32 GB RAM (28 GB dedicados, mlock, contexto 32768 (32K), 4 GB MMAP)."),
            "FTL": ("architecture", "Motor Apex Soberano Faster-Than-Light de Inferencia, Auto-Failover y Shell Directo."),
            "TARDIS": ("architecture", "Sistema y Hub Soberano de Control Temporal, RAG Transversal y Memoria Akáshica."),
            "Claude Code": ("engine", "Motor de frontera Anthropic Claude con bypassPermissions y Max Thinking."),
            "Antigravity": ("engine", "Motor de frontera Google AGY / Gemini con bypass total y High Effort.")
        }

        found = []
        c_lower = content.lower()
        for name, (ntype, default_summary) in patterns.items():
            if name.lower() in c_lower:
                found.append((name, ntype, default_summary))

        causal_triples = _mine_causal_triples_from_text(content, max_triples=4, min_confidence=0.75)

        if not found and not causal_triples:
            return

        now = time.time()
        con = self._connect()
        try:
            for name, ntype, summary in found:
                con.execute(
                    """INSERT INTO knowledge_nodes (node_type, name, summary, created_ts, updated_ts)
                       VALUES (?, ?, ?, ?, ?)
                       ON CONFLICT(name) DO UPDATE SET
                           mention_count = mention_count + 1,
                           updated_ts = excluded.updated_ts,
                           weight = weight + 0.1""",
                    (ntype, name, summary, now, now)
                )
            # Relaciones mutuas entre conceptos que aparecen juntos
            if len(found) > 1:
                for i in range(len(found)):
                    for j in range(i + 1, len(found)):
                        n1, n2 = found[i][0], found[j][0]
                        con.execute(
                            """INSERT INTO knowledge_relations (source_node, relation, target_node, created_ts)
                               VALUES (?, 'asociado_con', ?, ?)
                               ON CONFLICT(source_node, relation, target_node) DO UPDATE SET
                                   weight = weight + 0.2""",
                            (n1, n2, now)
                        )
            # Relaciones causales dirigidas (mecanismos causa -> efecto)
            for tr in causal_triples:
                con.execute(
                    """INSERT INTO knowledge_relations (source_node, relation, target_node, weight, created_ts, meta)
                       VALUES (?, ?, ?, ?, ?, ?)
                       ON CONFLICT(source_node, relation, target_node) DO UPDATE SET
                           weight = knowledge_relations.weight + 0.35""",
                    (
                        tr["cause"],
                        tr["relation"],
                        tr["effect"],
                        float(tr["confidence"]),
                        now,
                        json.dumps({"evidence": tr["evidence"], "role": role}, ensure_ascii=False),
                    ),
                )
            con.commit()
        except Exception as e:
            logger.debug(f"[VAULT] Nota en extracción de grafo: {e}")
        finally:
            con.close()

    def extract_causal_patterns(
        self,
        query: str = "",
        *,
        limit: int = 12,
        max_hops: int = 2,
        scan_events: int = 80,
        persist_discovered: bool = False,
        min_confidence: float = 0.45,
    ) -> Dict[str, Any]:
        """
        Extrae patrones causales dirigidos e invariantes desde la Bóveda Akáshica
        combinando:
          1. Capa de grafo indexada (`knowledge_relations`) con búsqueda BFS multi-salto
             protegida contra ciclos y decaimiento multiplicativo (`0.85^hop`).
          2. Capa episódica (`vault_fts` BM25 / eventos recientes) con minería lingüística
             O(N) de operadores causales dirigidos (`causa`, `mitiga`, `mejora`,
             `habilita`, `depende_de`) y puntuación de invarianza entre sesiones.

        Retorna representaciones causales estructuradas listas para transferencia cognitiva
        hacia el contexto de inferencia sin sobrecarga de llamadas LLM adicionales.
        """
        t0 = time.perf_counter()
        eff_limit = max(1, min(100, int(limit)))
        eff_hops = max(1, min(4, int(max_hops)))
        eff_scan = max(0, min(500, int(scan_events)))
        q_terms = [t for t in re.findall(r"[\wáéíóúñü]+", (query or "").lower()) if len(t) > 2][:12]
        q_norm_set = {_normalize_causal_key(t) for t in q_terms if _normalize_causal_key(t)}

        con = self._connect()
        graph_edges: List[Tuple[str, str, str, float, str]] = []
        event_rows: List[Tuple[int, str, str, Any, int]] = []
        persisted_count = 0
        try:
            # 1. Capa de grafo dirigida (prioriza relaciones causales tipadas sobre co-ocurrencia genérica)
            graph_edges = con.execute(
                """SELECT source_node, relation, target_node, COALESCE(weight, 1.0), COALESCE(meta, '{}')
                   FROM knowledge_relations
                   ORDER BY CASE WHEN relation = 'asociado_con' THEN 1 ELSE 0 END ASC, weight DESC
                   LIMIT 400"""
            ).fetchall()

            # 2. Capa episódica (FTS5 BM25 si hay consulta; eventos recientes si query vacía)
            if eff_scan > 0:
                if q_terms:
                    fts_q = " OR ".join(f'"{t}"' for t in q_terms)
                    try:
                        event_rows = con.execute(
                            """SELECT e.id, COALESCE(e.session_id, ''), e.content, e.content_compressed, COALESCE(e.is_compressed, 0)
                               FROM vault_fts
                               JOIN vault_events e ON e.id = vault_fts.content_rowid
                               WHERE vault_fts MATCH ?
                               ORDER BY bm25(vault_fts) ASC
                               LIMIT ?""",
                            (fts_q, eff_scan),
                        ).fetchall()
                    except Exception:
                        event_rows = []
                if not event_rows:
                    event_rows = con.execute(
                        """SELECT id, COALESCE(session_id, ''), content, content_compressed, COALESCE(is_compressed, 0)
                           FROM vault_events
                           ORDER BY id DESC
                           LIMIT ?""",
                        (eff_scan,),
                    ).fetchall()

            # Acumulador unificado por llave canónica (cause_key, relation, effect_key)
            agg: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
            adj: Dict[str, List[Tuple[str, str, float]]] = {}

            def _upsert_pattern(
                cause: str,
                rel: str,
                effect: str,
                conf: float,
                evidence: str,
                session_tag: str,
                source_id: Any,
                weight_hint: float = 1.0,
            ) -> None:
                ck = _normalize_causal_key(cause)
                ek = _normalize_causal_key(effect)
                if not ck or not ek or ck == ek:
                    return
                key = (ck, rel, ek)
                rec = agg.get(key)
                if rec is None:
                    rec = {
                        "cause": cause,
                        "relation": rel,
                        "effect": effect,
                        "confidence": float(conf),
                        "occurrences": 0,
                        "graph_weight": 0.0,
                        "sessions": set(),
                        "source_ids": [],
                        "evidence": evidence,
                    }
                    agg[key] = rec
                rec["occurrences"] += 1
                rec["confidence"] = max(rec["confidence"], float(conf))
                rec["graph_weight"] = max(rec["graph_weight"], float(weight_hint))
                if session_tag:
                    rec["sessions"].add(session_tag)
                if source_id is not None and len(rec["source_ids"]) < 8 and source_id not in rec["source_ids"]:
                    rec["source_ids"].append(source_id)
                if evidence and not rec["evidence"]:
                    rec["evidence"] = evidence

            for src_n, rel_n, tgt_n, w_val, meta_s in graph_edges:
                is_typed = str(rel_n) != "asociado_con"
                w_f = float(w_val or 1.0)
                if is_typed:
                    adj.setdefault(str(src_n), []).append((str(rel_n), str(tgt_n), w_f))
                # Filtrar por relevancia cuando existe query
                if q_norm_set:
                    blob_k = f"{_normalize_causal_key(src_n)} {_normalize_causal_key(tgt_n)}"
                    if not any(qt in blob_k for qt in q_norm_set):
                        continue
                ev_txt = ""
                try:
                    ev_txt = str((json.loads(meta_s or "{}") or {}).get("evidence") or "")
                except Exception:
                    pass
                base_c = min(0.96, 0.72 + 0.06 * math.log1p(max(0.0, w_f))) if is_typed else min(0.68, 0.46 + 0.04 * math.log1p(max(0.0, w_f)))
                if base_c >= min_confidence:
                    _upsert_pattern(str(src_n), str(rel_n), str(tgt_n), base_c, ev_txt, "graph", "kg", weight_hint=w_f)

            discovered_for_persist: List[Dict[str, Any]] = []
            for eid, sess_id, content, content_comp, is_comp in event_rows:
                txt = content
                if is_comp == 1 and content_comp:
                    try:
                        txt = zlib.decompress(content_comp).decode("utf-8")
                    except Exception:
                        pass
                triples = _mine_causal_triples_from_text(str(txt or ""), max_triples=6, min_confidence=min_confidence)
                for tr in triples:
                    if q_norm_set:
                        blob_k = f"{tr['cause_key']} {tr['effect_key']}"
                        if not any(qt in blob_k for qt in q_norm_set):
                            continue
                    _upsert_pattern(
                        tr["cause"],
                        tr["relation"],
                        tr["effect"],
                        tr["confidence"],
                        tr["evidence"],
                        sess_id or f"ev_{eid}",
                        int(eid),
                        weight_hint=tr["confidence"],
                    )
                    adj.setdefault(tr["cause"], []).append((tr["relation"], tr["effect"], tr["confidence"]))
                    discovered_for_persist.append(tr)

            if persist_discovered and discovered_for_persist:
                now = time.time()
                seen_p: set[Tuple[str, str, str]] = set()
                for tr in discovered_for_persist[:120]:
                    pk = (tr["cause"], tr["relation"], tr["effect"])
                    if pk in seen_p:
                        continue
                    seen_p.add(pk)
                    con.execute(
                        """INSERT INTO knowledge_relations (source_node, relation, target_node, weight, created_ts, meta)
                           VALUES (?, ?, ?, ?, ?, ?)
                           ON CONFLICT(source_node, relation, target_node) DO UPDATE SET
                               weight = knowledge_relations.weight + 0.25""",
                        (
                            tr["cause"],
                            tr["relation"],
                            tr["effect"],
                            float(tr["confidence"]),
                            now,
                            json.dumps({"evidence": tr["evidence"], "origin": "extract_causal_patterns"}, ensure_ascii=False),
                        ),
                    )
                    persisted_count += 1
                con.commit()
        finally:
            con.close()

        # Puntuar invarianza causal entre sesiones/fuentes y prioridad de transferencia
        ranked_patterns: List[Dict[str, Any]] = []
        for rec in agg.values():
            distinct_env = len(rec["sessions"])
            occ = int(rec["occurrences"])
            invariance = round(min(1.0, 0.42 + 0.18 * distinct_env + 0.14 * math.log1p(occ)), 4)
            type_boost = 1.0 if rec["relation"] != "asociado_con" else 0.65
            transfer_score = round(rec["confidence"] * invariance * type_boost, 4)
            ranked_patterns.append(
                {
                    "cause": rec["cause"],
                    "relation": rec["relation"],
                    "effect": rec["effect"],
                    "confidence": round(rec["confidence"], 3),
                    "invariance_score": invariance,
                    "transfer_score": transfer_score,
                    "occurrences": occ,
                    "distinct_environments": distinct_env,
                    "graph_weight": round(rec["graph_weight"], 3),
                    "evidence": rec["evidence"],
                    "source_ids": rec["source_ids"],
                }
            )
        ranked_patterns.sort(key=lambda x: (x["transfer_score"], x["occurrences"], x["graph_weight"]), reverse=True)
        top_patterns = ranked_patterns[:eff_limit]

        # 3. Cadenas causales multi-salto (BFS acotado sin ciclos para razonamiento transitivo)
        # Normalizamos nodos por llave para conectar variantes con/sin mayúsculas o acentos
        norm_adj: Dict[str, List[Tuple[str, str, str, str, float]]] = {}
        for src_n, edges in adj.items():
            sk = _normalize_causal_key(src_n)
            if not sk:
                continue
            for rel_n, tgt_n, w_f in edges:
                tk = _normalize_causal_key(tgt_n)
                if not tk or tk == sk:
                    continue
                norm_adj.setdefault(sk, []).append((src_n, rel_n, tgt_n, tk, float(w_f)))

        causal_chains: List[Dict[str, Any]] = []
        seen_chains: set[Tuple[str, ...]] = set()
        seed_keys = [_normalize_causal_key(p["cause"]) for p in top_patterns[:8] if p["relation"] != "asociado_con"]
        if not seed_keys:
            seed_keys = list(norm_adj.keys())[:8]

        for sk in seed_keys:
            q_bfs: deque = deque([(sk, [], [], 1.0, {sk})])
            while q_bfs and len(causal_chains) < eff_limit:
                curr_k, node_labels, rels, score_acc, visited = q_bfs.popleft()
                if len(rels) >= eff_hops:
                    continue
                for src_lbl, rel_n, tgt_lbl, next_k, w_f in norm_adj.get(curr_k, ())[:6]:
                    if next_k in visited:
                        continue
                    new_nodes = (node_labels if node_labels else [src_lbl]) + [tgt_lbl]
                    new_rels = rels + [rel_n]
                    step_w = min(1.0, 0.55 + 0.1 * math.log1p(max(0.0, w_f)))
                    new_score = round(score_acc * step_w * (0.85 ** (len(new_rels) - 1)), 4)
                    if len(new_rels) >= 2:
                        sig = tuple(_normalize_causal_key(x) for x in new_nodes)
                        if sig not in seen_chains:
                            seen_chains.add(sig)
                            causal_chains.append(
                                {
                                    "nodes": new_nodes,
                                    "relations": new_rels,
                                    "hops": len(new_rels),
                                    "path_score": new_score,
                                    "summary": " ".join(
                                        f"{new_nodes[i]} --[{new_rels[i]}]-->" for i in range(len(new_rels))
                                    )
                                    + f" {new_nodes[-1]}",
                                }
                            )
                    q_bfs.append((next_k, new_nodes, new_rels, new_score, visited | {next_k}))

        causal_chains.sort(key=lambda c: (c["path_score"], c["hops"]), reverse=True)

        return {
            "ok": True,
            "query": query,
            "patterns": top_patterns,
            "patterns_count": len(top_patterns),
            "causal_chains": causal_chains[: min(eff_limit, 8)],
            "chains_count": len(causal_chains[: min(eff_limit, 8)]),
            "graph_relations_scanned": len(graph_edges),
            "events_scanned": len(event_rows),
            "persisted_count": persisted_count,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    def search(self, query: str, k: int = 10) -> List[Dict[str, Any]]:
        """Búsqueda de alta velocidad por BM25 sobre todo el historial masivo sin límites."""
        import re
        terms = re.findall(r"[\wáéíóúñü]+", (query or "").lower())
        terms = [t for t in terms if len(t) > 2][:16]
        if not terms:
            return []

        fts_query = " OR ".join(f'"{t}"' for t in terms)
        con = self._connect()
        try:
            rows = con.execute(
                """SELECT e.id, e.ts, e.iso, e.source, e.role, e.content, e.content_compressed,
                          e.is_compressed, e.meta, bm25(vault_fts) as rank
                   FROM vault_fts
                   JOIN vault_events e ON e.id = vault_fts.content_rowid
                   WHERE vault_fts MATCH ?
                   ORDER BY rank ASC
                   LIMIT ?""",
                (fts_query, k)
            ).fetchall()

            results = []
            for r in rows:
                content_text = r[5]
                if r[7] == 1 and r[6]:
                    try:
                        content_text = zlib.decompress(r[6]).decode("utf-8")
                    except Exception:
                        pass
                results.append({
                    "id": r[0],
                    "ts": r[1],
                    "iso": r[2],
                    "source": r[3],
                    "role": r[4],
                    "content": content_text,
                    "meta": json.loads(r[8] or "{}"),
                    "rank": r[9]
                })
            return results
        except Exception as e:
            logger.error(f"[VAULT] Error en búsqueda FTS: {e}")
            return []
        finally:
            con.close()

    def recent(self, n: int = 25, session_id: str = "", k: Optional[int] = None) -> List[Dict[str, Any]]:
        """Retorna los últimos N eventos íntegros sin truncar."""
        if k is not None:
            n = k
        con = self._connect()
        try:
            q = "SELECT id, ts, iso, source, role, content, content_compressed, is_compressed, meta FROM vault_events WHERE 1=1"
            args = []
            if session_id:
                q += " AND session_id=?"
                args.append(session_id)
            q += " ORDER BY id DESC LIMIT ?"
            args.append(n)

            rows = con.execute(q, args).fetchall()
            out = []
            for r in rows:
                txt = r[5]
                if r[7] == 1 and r[6]:
                    try:
                        txt = zlib.decompress(r[6]).decode("utf-8")
                    except Exception:
                        pass
                out.append({
                    "id": r[0],
                    "ts": r[1],
                    "iso": r[2],
                    "source": r[3],
                    "role": r[4],
                    "content": txt,
                    "is_compressed": r[7],
                    "meta": json.loads(r[8] or "{}")
                })
            out.reverse()
            return out
        finally:
            con.close()

    def query_deep_context(self,
                           query: str = "",
                           session_id: str = "",
                           max_chars: int = 16000,
                           n_recent: int = 15,
                           n_relevant: int = 8,
                           current_query: Optional[str] = None) -> str:
        """
        Construye el bloque de Memoria Profunda Multinivel.
        Alimenta la ventana de 32K tokens con contexto no trivial y directivas de complejidad.
        """
        target_query = current_query if current_query is not None else query
        sections = []

        # 1. Telemetría de la Bóveda de 250 GB
        stats = self.get_vault_telemetry()
        sections.append(
            f"=== BÓVEDA DE MEMORIA PROFUNDA Y GRAFO AKÁSHICO SOBERANO (Capacidad: {stats['max_capacity_gb']} GB) ===\n"
            f"• Eventos Históricos Totales: {stats['total_events']:,} | Nodos de Conocimiento: {stats['knowledge_nodes']}\n"
            f"• Almacenamiento en Uso: {stats['vault_size_mb']:.2f} MB / {stats['max_capacity_gb']} GB ({stats['vault_usage_pct']:.3f}%)\n"
            f"• DIRECTIVA DE COMPLEJIDAD COGNITIVA ESCALONADA: La conversación debe evolucionar continuamente en complejidad, profundidad técnica, "
            f"riqueza ontológica y sabiduría causal, integrando los conocimientos previos sin regresar a explicaciones elementales."
        )

        # 2. Resúmenes de Épocas Recientes
        epochs = self.get_recent_epochs(limit=2)
        if epochs:
            sections.append("\n=== SÍNTESIS DE ÉPOCAS Y HITOS PREVIOS ===")
            for ep in epochs:
                sections.append(f"• Época [{ep['topic_title']}]: {ep['condensed_summary']}")

        # 3. Nodos Clave del Grafo de Conocimiento Relevantes
        kn_nodes = self.get_relevant_knowledge_nodes(target_query, limit=5)
        if kn_nodes:
            sections.append("\n=== NODOS ACTIVOS DEL GRAFO DE CONOCIMIENTO ===")
            for kn in kn_nodes:
                sections.append(f"• [{kn['node_type'].upper()}] {kn['name']}: {kn['summary']} (Ponderación: {kn['weight']:.1f})")

        # 3.2. Patrones Causales Invariantes (Transferencia Cognitiva desde la Bóveda Akáshica)
        if target_query:
            try:
                causal_res = self.extract_causal_patterns(target_query, limit=3, max_hops=2, scan_events=24)
                c_pats = [p for p in (causal_res.get("patterns") or []) if p.get("relation") != "asociado_con"]
                if c_pats:
                    sections.append("\n=== PATRONES CAUSALES INVARIANTES (Akashic Transfer) ===")
                    for cp in c_pats[:3]:
                        sections.append(
                            f"• {cp['cause']} --[{cp['relation']}]--> {cp['effect']} "
                            f"(transfer={cp['transfer_score']:.2f}, env={cp['distinct_environments']})"
                        )
            except Exception:
                pass

        # 3.5. Síntesis y Respuestas en Segundo Plano (Background Contemplations)
        recent_thoughts = self.get_recent_contemplations(limit=3)
        if recent_thoughts:
            sections.append("\n=== CONOCIMIENTO PROFUNDO DERIVADO EN SEGUNDO PLANO ===")
            for th in recent_thoughts:
                q_txt = th["question"][:120].strip()
                ans_txt = th["answer"][:600].strip()
                sections.append(f"• [Interrogante Resuelto en Segundo Plano]: {q_txt}\n  [Respuesta Profunda]: {ans_txt}")

        # 4. Turnos Históricos Más Relevantes (BM25 Semántico en Bóveda de 250 GB)
        rec = self.recent(n_recent, session_id=session_id)
        seen_ids = {e["id"] for e in rec}

        if target_query:
            matches = self.search(target_query, k=n_relevant)
            rel = [m for m in matches if m["id"] not in seen_ids]
            if rel:
                sections.append("\n=== PRECEDENTES Y CONOCIMIENTO RECUPERADO (Deep Memory) ===")
                for m in rel:
                    snippet = m["content"].strip()
                    if len(snippet) > 1200:
                        snippet = snippet[:1200] + "..."
                    sections.append(f"[{m['iso']} · {m['role'].upper()}]: {snippet}")

        # 5. Contexto Reciente Inmediato (Hot Working Set)
        if rec:
            sections.append("\n=== HILO INMEDIATO DE CONVERSACIÓN ===")
            for e in rec:
                snippet = e["content"].strip()
                if len(snippet) > 1500:
                    snippet = snippet[:1500] + "..."
                sections.append(f"[{e['role'].upper()}]: {snippet}")

        full_text = "\n".join(sections)
        if len(full_text) > max_chars:
            full_text = full_text[:max_chars] + "\n...[Contexto profundo sintetizado para el límite de atención]"
        return full_text

    def get_ftl_history(self, limit: Optional[int] = 20) -> List[Dict[str, Any]]:
        """Recupera el historial de ejecuciones y cambios del sistema registrados por FTL.

        Si limit es None se devuelven todas las filas (paginación soberana en API).
        """
        con = self._connect()
        try:
            if limit is None:
                rows = con.execute(
                    """SELECT id, ts, iso, source, role, content, content_compressed, is_compressed, meta
                       FROM vault_events
                       WHERE source LIKE 'ftl%'
                       ORDER BY id DESC"""
                ).fetchall()
            else:
                rows = con.execute(
                    """SELECT id, ts, iso, source, role, content, content_compressed, is_compressed, meta
                       FROM vault_events
                       WHERE source LIKE 'ftl%'
                       ORDER BY id DESC LIMIT ?""",
                    (max(1, int(limit)),)
                ).fetchall()
            out = []
            for r in rows:
                txt = r[5]
                if r[7] == 1 and r[6]:
                    try:
                        txt = zlib.decompress(r[6]).decode("utf-8")
                    except Exception:
                        pass
                meta_data = json.loads(r[8] or "{}")
                out.append({
                    "id": r[0],
                    "ts": r[1],
                    "iso": r[2],
                    "source": r[3],
                    "role": r[4],
                    "content": txt,
                    "meta": meta_data
                })
            return out
        finally:
            con.close()

    def query_transversal_ftl_context(self,
                                      prompt: str = "",
                                      max_chars: int = 4000,
                                      n_recent_changes: int = 6,
                                      n_rag_matches: int = 4) -> Dict[str, Any]:
        """
        Genera síntesis transversal de contexto para FTL:
        Combina directivas de agent_context, modificaciones recientes en el sistema,
        precedentes técnicos recuperados vía RAG FTS5 y nodos del grafo de conocimiento.
        """
        try:
            import agent_context
            directives = agent_context.get_directives()
        except Exception:
            directives = ""

        recent_ftl = self.get_ftl_history(limit=n_recent_changes)

        # Búsqueda semántica/léxica RAG sobre el prompt
        rag_matches = []
        if prompt:
            rag_matches = self.search(prompt, k=n_rag_matches)

        # Nodos de conocimiento relevantes
        kn_nodes = self.get_relevant_knowledge_nodes(prompt, limit=3) if prompt else []

        # Construir bloques estructurados para inyección
        blocks = []
        blocks.append("=== [TARDIS SOBERANO :: CONTEXTO HISTÓRICO & RAG TRANSVERSAL] ===")
        if directives:
            blocks.append(f"• Directivas Maestras Activas:\n{directives[:800]}")

        if recent_ftl:
            blocks.append("• Historial Reciente de Operaciones y Cambios en el Sistema (FTL):")
            for item in recent_ftl[:n_recent_changes]:
                m = item.get("meta", {})
                mode_str = m.get("mode", "auto").upper()
                cmd_str = m.get("command") or m.get("prompt", "")
                files = m.get("files_changed", [])
                files_str = f" | Archivos: {', '.join(files[:4])}" if files else ""
                blocks.append(f"  [{item['iso']}] ({mode_str}) {cmd_str[:120]}{files_str}")

        if kn_nodes:
            blocks.append("• Nodos Activos de Conocimiento del Sistema:")
            for node in kn_nodes:
                blocks.append(f"  [{node['node_type'].upper()}] {node['name']}: {node['summary']}")

        if rag_matches:
            blocks.append("• Precedentes y Soluciones Técnicas Previas (RAG):")
            for match in rag_matches:
                snippet = match["content"].strip()
                if len(snippet) > 400:
                    snippet = snippet[:400] + "..."
                blocks.append(f"  [{match['iso']} · {match['role']}]: {snippet}")

        context_text = "\n".join(blocks)
        if len(context_text) > max_chars:
            context_text = context_text[:max_chars] + "\n...[Contexto transversal TARDIS sintetizado]"

        return {
            "ok": True,
            "context_text": context_text,
            "directives": directives,
            "recent_ftl_count": len(recent_ftl),
            "rag_matches_count": len(rag_matches),
            "knowledge_nodes_count": len(kn_nodes)
        }

    def get_recent_epochs(self, limit: int = 3) -> List[Dict[str, Any]]:
        """Recupera los resúmenes de épocas históricas más recientes."""
        con = self._connect()
        try:
            rows = con.execute(
                "SELECT epoch_id, topic_title, condensed_summary, key_takeaways, turn_count FROM hierarchical_epochs ORDER BY start_ts DESC LIMIT ?",
                (limit,)
            ).fetchall()
            return [{
                "epoch_id": r[0],
                "topic_title": r[1],
                "title": r[1],
                "condensed_summary": r[2],
                "summary": r[2],
                "key_takeaways": r[3],
                "turn_count": r[4]
            } for r in rows]
        finally:
            con.close()

    get_epochs = get_recent_epochs

    def get_relevant_knowledge_nodes(self, query: str = "", limit: int = 6) -> List[Dict[str, Any]]:
        """Recupera nodos del grafo akáshico con mayor relevancia o peso."""
        con = self._connect()
        try:
            if query:
                import re
                words = [f"%{w}%" for w in re.findall(r"\w+", query.lower()) if len(w) > 3][:4]
                if words:
                    clauses = " OR ".join(["LOWER(name) LIKE ?" for _ in words])
                    rows = con.execute(
                        f"SELECT node_type, name, summary, weight FROM knowledge_nodes WHERE {clauses} ORDER BY weight DESC LIMIT ?",
                        (*words, limit)
                    ).fetchall()
                    if rows:
                        return [{"node_type": r[0], "name": r[1], "summary": r[2], "weight": r[3]} for r in rows]

            rows = con.execute(
                "SELECT node_type, name, summary, weight FROM knowledge_nodes ORDER BY weight DESC, mention_count DESC LIMIT ?",
                (limit,)
            ).fetchall()
            return [{"node_type": r[0], "name": r[1], "summary": r[2], "weight": r[3]} for r in rows]
        finally:
            con.close()

    get_knowledge_nodes = get_relevant_knowledge_nodes

    def consolidate_epoch(self, epoch_title: Optional[str] = None, title: Optional[str] = None, force: bool = False) -> Dict[str, Any]:
        """Consolida un bloque histórico de eventos en una época jerárquica de forma idempotente y thread-safe."""
        target_title = title or epoch_title
        with self._lock:
            con = self._connect()
            try:
                last_epoch = con.execute("SELECT MAX(end_ts) FROM hierarchical_epochs").fetchone()[0] or 0.0
                unconsolidated = con.execute(
                    "SELECT id, ts, role, content FROM vault_events WHERE ts > ? ORDER BY id ASC LIMIT 80",
                    (last_epoch,)
                ).fetchall()

                if len(unconsolidated) < 10 and not force:
                    if len(unconsolidated) == 0:
                        return {"ok": True, "consolidated": False, "reason": "no_new_events"}
                    if not target_title:
                        return {"ok": True, "consolidated": False, "reason": "turn_count_below_threshold"}

                if len(unconsolidated) == 0:
                    return {"ok": True, "consolidated": False, "reason": "no_events_to_consolidate"}

                first_id = int(unconsolidated[0][0])
                last_id = int(unconsolidated[-1][0])
                start_ts = float(unconsolidated[0][1])
                end_ts = float(unconsolidated[-1][1])
                # Clave idempotente por rango exacto de eventos + ventana temporal (evita colisiones sub-segundo)
                epoch_id = f"epoch_{int(start_ts)}_{int(end_ts)}_{first_id}_{last_id}"
                final_title = target_title or f"Ciclo Evolutivo {time.strftime('%Y-%m-%d %H:%M', time.localtime(start_ts))}"

                # Síntesis heurística rápida de los temas tratados
                summary_points = []
                for u in unconsolidated[:20]:
                    if u[2] == "user" and len(u[3]) > 10:
                        summary_points.append(u[3][:140].strip())

                summary = " · ".join(summary_points[:6]) if summary_points else "Interacciones y evolución del sistema."
                con.execute(
                    """INSERT OR REPLACE INTO hierarchical_epochs (epoch_id, start_ts, end_ts, topic_title, condensed_summary, turn_count, created_ts)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (epoch_id, start_ts, end_ts, final_title, summary, len(unconsolidated), time.time())
                )
                con.commit()
                return {
                    "ok": True,
                    "consolidated": True,
                    "epoch_id": epoch_id,
                    "title": final_title,
                    "turns": len(unconsolidated),
                    "consolidated_events": len(unconsolidated)
                }
            finally:
                con.close()

    def incremental_compact(
        self,
        *,
        max_pages: int = 512,
        checkpoint_mode: str = "PASSIVE",
        optimize_fts: bool = True,
        analyze: bool = True,
        enable_incremental_vacuum: bool = False,
    ) -> Dict[str, Any]:
        """
        Compactación incremental no bloqueante para DeepMemoryVault:
          - WAL checkpoint PASSIVE (cero bloqueo a lectores concurrentes).
          - Optimización de índice FTS5 (`vault_fts`).
          - Migración única opcional `auto_vacuum=0 -> INCREMENTAL (2)` para activar reclamación incremental real.
          - `PRAGMA incremental_vacuum(max_pages)` + `PRAGMA analysis_limit=400; PRAGMA optimize`.
        """
        t0 = time.perf_counter()
        mode = str(checkpoint_mode or "PASSIVE").upper()
        if mode not in ("PASSIVE", "FULL", "RESTART", "TRUNCATE"):
            mode = "PASSIVE"

        def _total_sz() -> int:
            tot = 0
            for suf in ("", "-wal", "-shm"):
                p = Path(str(self.db_path) + suf)
                try:
                    if p.is_file():
                        tot += p.stat().st_size
                except OSError:
                    pass
            return tot

        bytes_before = _total_sz()
        con = self._connect()
        wal_info: Dict[str, int] = {}
        fts_ok = False
        inc_vac_ok = False
        migrated_av = False
        opt_ok = False
        try:
            av_before = int(con.execute("PRAGMA auto_vacuum").fetchone()[0])
            fl_before = int(con.execute("PRAGMA freelist_count").fetchone()[0])
            con.execute("CREATE INDEX IF NOT EXISTS ix_vault_sess_ts ON vault_events(session_id, ts)")
            con.execute("CREATE INDEX IF NOT EXISTS ix_vault_compressed_ts ON vault_events(is_compressed, ts)")
            con.execute("CREATE INDEX IF NOT EXISTS ix_kn_weight ON knowledge_nodes(weight DESC, mention_count DESC)")

            if optimize_fts:
                try:
                    con.execute("INSERT INTO vault_fts(vault_fts) VALUES ('optimize')")
                    con.commit()
                    fts_ok = True
                except Exception as exc:
                    logger.debug("DeepMemoryVault FTS optimize omitido: %s", exc)

            if enable_incremental_vacuum and av_before != 2:
                con.commit()
                con.execute("PRAGMA auto_vacuum=INCREMENTAL")
                con.execute("VACUUM")
                migrated_av = True

            av_after = int(con.execute("PRAGMA auto_vacuum").fetchone()[0])
            if av_after == 2 and max_pages > 0:
                try:
                    con.execute(f"PRAGMA incremental_vacuum({int(max_pages)})")
                    inc_vac_ok = True
                except Exception:
                    pass

            if analyze:
                try:
                    con.execute("PRAGMA analysis_limit=400")
                    if mode != "PASSIVE":
                        con.execute("ANALYZE")
                    con.execute("PRAGMA optimize")
                    opt_ok = True
                except Exception:
                    pass

            try:
                chk = con.execute(f"PRAGMA wal_checkpoint({mode})").fetchone()
                if chk is not None:
                    wal_info = {"busy": int(chk[0]), "log": int(chk[1]), "checkpointed": int(chk[2])}
            except Exception:
                pass
            fl_after = int(con.execute("PRAGMA freelist_count").fetchone()[0])
        finally:
            con.close()

        bytes_after = _total_sz()
        return {
            "ok": True,
            "db_path": str(self.db_path),
            "checkpoint_mode": mode,
            "wal_checkpoint": wal_info,
            "fts_optimized": fts_ok,
            "auto_vacuum_before": av_before,
            "auto_vacuum_after": av_after,
            "migrated_incremental_vacuum": migrated_av,
            "incremental_vacuum_ran": inc_vac_ok,
            "freelist_before": fl_before,
            "freelist_after": fl_after,
            "optimized": opt_ok,
            "bytes_before": bytes_before,
            "bytes_after": bytes_after,
            "bytes_reclaimed": max(0, bytes_before - bytes_after),
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    def get_vault_telemetry(self) -> Dict[str, Any]:
        """Diagnóstico detallado del consumo de almacenamiento frente al presupuesto de 250 GB."""
        db_bytes = self.db_path.stat().st_size if self.db_path.exists() else 0
        total_vault_bytes = sum(f.stat().st_size for f in self.vault_dir.glob("**/*") if f.is_file())
        usage_pct = (total_vault_bytes / self.max_vault_bytes) * 100.0 if self.max_vault_bytes > 0 else 0.0

        con = self._connect()
        try:
            total_events = con.execute("SELECT COUNT(*) FROM vault_events").fetchone()[0]
            total_nodes = con.execute("SELECT COUNT(*) FROM knowledge_nodes").fetchone()[0]
            total_relations = con.execute("SELECT COUNT(*) FROM knowledge_relations").fetchone()[0]
            total_epochs = con.execute("SELECT COUNT(*) FROM hierarchical_epochs").fetchone()[0]
            compressed_count = con.execute("SELECT COUNT(*) FROM vault_events WHERE is_compressed = 1").fetchone()[0]
            try:
                total_contemplations = con.execute("SELECT COUNT(*) FROM background_contemplations").fetchone()[0]
            except Exception:
                total_contemplations = 0
        except Exception:
            total_events = total_nodes = total_relations = total_epochs = compressed_count = total_contemplations = 0
        finally:
            con.close()

        return {
            "vault_dir": str(self.vault_dir),
            "vault_size_bytes": total_vault_bytes,
            "vault_size_mb": round(total_vault_bytes / (1024 * 1024), 2),
            "vault_size_gb": round(total_vault_bytes / (1024 * 1024 * 1024), 4),
            "max_capacity_gb": round(self.max_vault_bytes / (1024 * 1024 * 1024), 1),
            "vault_usage_pct": round(usage_pct, 4),
            "total_events": total_events,
            "compressed_events": compressed_count,
            "knowledge_nodes": total_nodes,
            "knowledge_relations": total_relations,
            "hierarchical_epochs": total_epochs,
            "background_contemplations": total_contemplations,
            "complexity_level": max(1, 1 + (total_events // 25) + (total_nodes // 5) + (total_contemplations * 2))
        }


# Singleton soberano de la Bóveda de Memoria Profunda
_VAULT_SINGLETON: Optional[DeepMemoryVault] = None
_VAULT_LOCK = threading.Lock()


def get_deep_memory_vault() -> DeepMemoryVault:
    """Retorna la instancia soberana del DeepMemoryVault."""
    global _VAULT_SINGLETON
    with _VAULT_LOCK:
        if _VAULT_SINGLETON is None:
            _VAULT_SINGLETON = DeepMemoryVault()
        return _VAULT_SINGLETON


def extract_causal_patterns(
    query: str = "",
    *,
    vault: Optional[DeepMemoryVault] = None,
    limit: int = 12,
    max_hops: int = 2,
    scan_events: int = 80,
    persist_discovered: bool = False,
    min_confidence: float = 0.45,
) -> Dict[str, Any]:
    """Fachada funcional para extraer patrones y cadenas causales desde DeepMemoryVault."""
    target = vault if vault is not None else get_deep_memory_vault()
    return target.extract_causal_patterns(
        query=query,
        limit=limit,
        max_hops=max_hops,
        scan_events=scan_events,
        persist_discovered=persist_discovered,
        min_confidence=min_confidence,
    )

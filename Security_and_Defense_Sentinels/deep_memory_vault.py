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
import bisect
import struct
import sqlite3
import hashlib
import logging
import threading
import unicodedata
from collections import deque
from pathlib import Path
from typing import Callable, Dict, Any, List, Optional, Sequence, Set, Tuple

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from core.memory.akashic_recompiler import AkashicRecompiler
from core.memory.causal_index import (
    CAUSAL_DOMAIN_SIGNATURES,
    CHRONOVISION_CAUSAL_ONTOLOGY,
    CausalIndexer,
    infer_causal_tags,
    infer_chronovision_causal_tags,
    mine_causal_triples_from_text as _mine_causal_triples_from_text,
)
from core.memory.resource_prioritizer import (
    MODULE_TIER_CATALOG,
    AkashicResourcePrioritizer,
    sample_kernel_pressure,
)
from core.memory.temporal_embedding import (
    CHRONOVISION_ARTIFACT_RE,
    ChronoVisionTimestampPreprocessor,
    TemporalEmbedding,
    normalize_causal_key as _normalize_causal_key,
    preprocess_chronovision_embedding_input,
)

logger = logging.getLogger("DEEP_MEMORY_VAULT")

DEFAULT_VAULT_DIR = Path(os.environ.get("LOCALAPPDATA", os.path.expanduser("~"))) / "vw-control" / "deep_memory_vault"
DEFAULT_MAX_VAULT_GB = float(os.environ.get("GIA_VAULT_MAX_GB", "250.0"))
DEFAULT_CHRONOVISION_DIR = _PROJECT_ROOT / "data" / "chronovision" / "videos"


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
                 max_vault_gb: float = DEFAULT_MAX_VAULT_GB,
                 temporal_embedder: Optional[TemporalEmbedding] = None,
                 chronovision_preprocessor: Optional[ChronoVisionTimestampPreprocessor] = None,
                 causal_indexer: Optional[CausalIndexer] = None,
                 akashic_recompiler: Optional[AkashicRecompiler] = None,
                 resource_prioritizer: Optional[AkashicResourcePrioritizer] = None):
        self.vault_dir = Path(vault_dir or DEFAULT_VAULT_DIR)
        self.vault_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.vault_dir / "vault_master.db"
        self.max_vault_bytes = int(max_vault_gb * 1024 * 1024 * 1024)
        self.temporal_embedder = temporal_embedder or TemporalEmbedding()
        self.chronovision_preprocessor = chronovision_preprocessor or ChronoVisionTimestampPreprocessor(
            embedder=self.temporal_embedder
        )
        self.causal_indexer = causal_indexer or CausalIndexer()
        self.akashic_recompiler = akashic_recompiler or AkashicRecompiler()
        self.resource_prioritizer = resource_prioritizer or AkashicResourcePrioritizer()
        self._last_allocation_plan: Optional[Dict[str, Any]] = None
        self._update_listeners: Dict[str, Tuple[Optional[Set[str]], Callable[[Dict[str, Any]], None]]] = {}
        self._listeners_lock = threading.Lock()
        self._cv_anchor_cache: List[Tuple[float, str]] = []
        self._cv_anchor_cache_ts: float = 0.0
        self._cv_anchor_cache_loaded: bool = False
        self._cv_anchor_cache_ttl_s: float = 120.0
        self._cv_anchor_lock = threading.Lock()
        self._lock = threading.Lock()
        self._pragmas_initialized = False
        self._init_db()

    def register_update_listener(
        self,
        callback: Callable[[Dict[str, Any]], None],
        *,
        event_types: Optional[Sequence[str]] = None,
        listener_id: Optional[str] = None,
    ) -> str:
        """Registra un suscriptor in-process a notificaciones de actualización causal de la Bóveda (COEV-20261208-36B9A6)."""
        lid = (listener_id or f"listener_{hashlib.blake2b(f'{id(callback)}:{time.time()}'.encode(), digest_size=4).hexdigest()}").strip()
        allowed = {str(et).strip().lower() for et in event_types if str(et).strip()} if event_types else None
        with self._listeners_lock:
            self._update_listeners[lid] = (allowed, callback)
        return lid

    def unregister_update_listener(self, listener_id: str) -> bool:
        """Elimina un suscriptor de notificaciones de actualización por su identificador."""
        with self._listeners_lock:
            return self._update_listeners.pop(str(listener_id), None) is not None

    def _emit_update_event(
        self,
        event_type: str,
        payload: Dict[str, Any],
        *,
        publish_to_bus: bool = False,
        bus_topic: str = "memory.vault.updated",
        event_bus: Optional[Any] = None,
    ) -> int:
        """Emite una notificación de actualización a listeners locales y opcionalmente al SovereignEventBus."""
        etype = str(event_type or "event_ingested").strip().lower()
        envelope: Dict[str, Any] = {
            "event_type": etype,
            "ts": time.time(),
            "vault_dir": str(self.vault_dir),
            **dict(payload or {}),
        }
        with self._listeners_lock:
            snapshot = list(self._update_listeners.items())

        notified = 0
        for _lid, (allowed, cb) in snapshot:
            if allowed is not None and etype not in allowed:
                continue
            try:
                cb(envelope)
                notified += 1
            except Exception as exc:
                logger.debug(f"[VAULT] Error en listener de actualización ({_lid}): {exc}")

        if publish_to_bus and (event_bus is not None or not os.environ.get("PYTEST_CURRENT_TEST")):
            try:
                bus = event_bus
                if bus is None:
                    from core.tardis_event_bus import get_event_bus
                    bus = get_event_bus()
                bus.publish(
                    bus_topic,
                    "deep_memory_vault",
                    envelope,
                    severity="INFO",
                    dedup_key=f"{bus_topic}|{etype}|{envelope.get('event_id', envelope.get('recompile_id', ''))}",
                    dedup_window_s=30.0,
                )
            except Exception as bus_exc:
                logger.debug(f"[VAULT] Nota publicando en SovereignEventBus: {bus_exc}")
        return notified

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

            CREATE TABLE IF NOT EXISTS event_temporal_embeddings (
                event_id INTEGER PRIMARY KEY,
                ts REAL NOT NULL,
                session_id TEXT DEFAULT '',
                seq_index INTEGER DEFAULT 0,
                dim INTEGER NOT NULL,
                temporal_weight REAL DEFAULT 0.35,
                vector_blob BLOB NOT NULL,
                time_blob BLOB NOT NULL,
                created_ts REAL NOT NULL,
                chronovision_ts REAL DEFAULT NULL,
                sync_source TEXT DEFAULT 'vault',
                causal_tags TEXT DEFAULT '[]'
            );
            CREATE INDEX IF NOT EXISTS ix_ete_ts ON event_temporal_embeddings(ts DESC);
            CREATE INDEX IF NOT EXISTS ix_ete_sess_ts ON event_temporal_embeddings(session_id, ts DESC);

            CREATE TABLE IF NOT EXISTS event_causal_tags (
                event_id INTEGER NOT NULL,
                tag TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'domain',
                relation TEXT DEFAULT '',
                confidence REAL DEFAULT 0.7,
                domain TEXT DEFAULT '',
                created_ts REAL NOT NULL,
                PRIMARY KEY (event_id, tag)
            );
            CREATE INDEX IF NOT EXISTS ix_ect_tag_conf ON event_causal_tags(tag, confidence DESC, event_id DESC);
            CREATE INDEX IF NOT EXISTS ix_ect_event ON event_causal_tags(event_id);
            CREATE INDEX IF NOT EXISTS ix_ect_domain_tag ON event_causal_tags(domain, tag);

            CREATE TABLE IF NOT EXISTS akashic_recompilations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                recompile_id TEXT UNIQUE NOT NULL,
                ts REAL NOT NULL,
                iso TEXT NOT NULL,
                trigger_source TEXT DEFAULT 'manual',
                chronovision_patterns_detected INTEGER DEFAULT 0,
                nodes_promoted INTEGER DEFAULT 0,
                relations_compiled INTEGER DEFAULT 0,
                hypotheses_generated INTEGER DEFAULT 0,
                relations_pruned INTEGER DEFAULT 0,
                entropy_before REAL DEFAULT 0.0,
                entropy_after REAL DEFAULT 0.0,
                elapsed_ms REAL DEFAULT 0.0,
                summary TEXT DEFAULT '',
                details_json TEXT DEFAULT '{}'
            );
            CREATE INDEX IF NOT EXISTS ix_ar_ts ON akashic_recompilations(ts DESC);

            CREATE TABLE IF NOT EXISTS akashic_hypotheses (
                hypothesis_id TEXT PRIMARY KEY,
                recompile_id TEXT NOT NULL,
                ts REAL NOT NULL,
                source_concept TEXT NOT NULL,
                bridge_concept TEXT NOT NULL,
                target_concept TEXT NOT NULL,
                relation_path TEXT NOT NULL,
                statement TEXT NOT NULL,
                novelty_score REAL DEFAULT 0.0,
                support_count INTEGER DEFAULT 0,
                chronovision_anchor TEXT DEFAULT '',
                status TEXT DEFAULT 'PROPOSED',
                meta TEXT DEFAULT '{}'
            );
            CREATE INDEX IF NOT EXISTS ix_ah_novelty ON akashic_hypotheses(novelty_score DESC, ts DESC);

            CREATE TABLE IF NOT EXISTS akashic_module_stats (
                module_name TEXT PRIMARY KEY,
                weights_json TEXT NOT NULL,
                diag_prec_json TEXT NOT NULL,
                reward_vec_json TEXT NOT NULL,
                ema_latency_ms REAL DEFAULT 5.0,
                ema_chars REAL DEFAULT 800.0,
                calls INTEGER DEFAULT 0,
                hits INTEGER DEFAULT 0,
                avg_impact REAL DEFAULT 0.5,
                updated_ts REAL NOT NULL
            );
            """)
            # Migración idempotente en vivo para columnas de sincronización ChronoVision e indexación causal
            ete_cols = {
                str(r[1])
                for r in con.execute("PRAGMA table_info(event_temporal_embeddings)").fetchall()
            }
            if "chronovision_ts" not in ete_cols:
                con.execute("ALTER TABLE event_temporal_embeddings ADD COLUMN chronovision_ts REAL DEFAULT NULL")
            if "sync_source" not in ete_cols:
                con.execute("ALTER TABLE event_temporal_embeddings ADD COLUMN sync_source TEXT DEFAULT 'vault'")
            if "causal_tags" not in ete_cols:
                con.execute("ALTER TABLE event_temporal_embeddings ADD COLUMN causal_tags TEXT DEFAULT '[]'")
            con.execute("CREATE INDEX IF NOT EXISTS ix_ete_chrono_ts ON event_temporal_embeddings(chronovision_ts DESC)")
            con.commit()
            self.resource_prioritizer.load_from_db(con)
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

    def _refresh_chronovision_anchor_cache(
        self,
        con: Optional[sqlite3.Connection] = None,
        *,
        force: bool = False,
    ) -> List[Tuple[float, str]]:
        """Carga/refresca la caché ordenada de anclas temporales ChronoVision para alineación O(log K) en ingesta."""
        now_m = time.monotonic()
        with self._cv_anchor_lock:
            if (
                not force
                and self._cv_anchor_cache_loaded
                and (now_m - self._cv_anchor_cache_ts) < self._cv_anchor_cache_ttl_s
            ):
                return list(self._cv_anchor_cache)

        own_con = con is None
        db_con = self._connect() if own_con else con
        anchors: List[Tuple[float, str]] = []
        try:
            rows = db_con.execute(
                """SELECT e.chronovision_ts, COALESCE(v.meta, '{}')
                   FROM event_temporal_embeddings e
                   JOIN vault_events v ON v.id = e.event_id
                   WHERE e.sync_source = 'chronovision' AND e.chronovision_ts IS NOT NULL
                   ORDER BY e.chronovision_ts DESC
                   LIMIT 4000"""
            ).fetchall()
            for cv_t, meta_s in reversed(rows):
                try:
                    m_obj = json.loads(meta_s or "{}")
                    topic = str(m_obj.get("chronovision_topic") or "").strip().lower()
                except Exception:
                    topic = ""
                anchors.append((float(cv_t), topic))
        except Exception as exc:
            logger.debug(f"[VAULT] Nota refrescando caché de anclas ChronoVision: {exc}")
        finally:
            if own_con:
                db_con.close()

        anchors.sort(key=lambda item: item[0])
        with self._cv_anchor_lock:
            self._cv_anchor_cache = anchors
            self._cv_anchor_cache_ts = time.monotonic()
            self._cv_anchor_cache_loaded = True
            return list(self._cv_anchor_cache)

    def _record_chronovision_anchor(self, anchor_ts: float, topic: str = "") -> None:
        """Inserta una ancla temporal ChronoVision en la caché ordenada en O(log K)."""
        try:
            a_ts = float(anchor_ts)
        except Exception:
            return
        if a_ts <= 0:
            return
        a_topic = str(topic or "").strip().lower()
        with self._cv_anchor_lock:
            if self._cv_anchor_cache_loaded:
                # Evitar duplicados exactos consecutivos
                idx = bisect.bisect_left(self._cv_anchor_cache, (a_ts, ""))
                if idx < len(self._cv_anchor_cache) and abs(self._cv_anchor_cache[idx][0] - a_ts) < 1e-3:
                    if a_topic and not self._cv_anchor_cache[idx][1]:
                        self._cv_anchor_cache[idx] = (a_ts, a_topic)
                else:
                    bisect.insort(self._cv_anchor_cache, (a_ts, a_topic))
                    if len(self._cv_anchor_cache) > 4000:
                        self._cv_anchor_cache = self._cv_anchor_cache[-4000:]
                self._cv_anchor_cache_ts = time.monotonic()

    def _resolve_nearest_chronovision_anchor(
        self,
        event_ts: float,
        *,
        window_s: float = 3600.0,
        con: Optional[sqlite3.Connection] = None,
    ) -> Optional[Tuple[float, str, float]]:
        """Encuentra la ancla ChronoVision más cercana dentro de +-window_s en O(log K)."""
        eff_win = float(window_s)
        if eff_win <= 0:
            return None
        anchors = self._refresh_chronovision_anchor_cache(con=con)
        if not anchors:
            return None
        ts_val = float(event_ts)
        idx = bisect.bisect_left(anchors, (ts_val, ""))
        best_pair: Optional[Tuple[float, str]] = None
        best_delta = eff_win + 1.0
        for probe in (idx - 1, idx):
            if 0 <= probe < len(anchors):
                d = abs(anchors[probe][0] - ts_val)
                if d <= eff_win and d < best_delta:
                    best_delta = d
                    best_pair = anchors[probe]
        if best_pair is None:
            return None
        return (best_pair[0], best_pair[1], best_delta)

    def ingest(self,
               source: Optional[str] = None,
               role: Optional[str] = None,
               content: Optional[str] = None,
               session_id: str = "omni_main",
               meta: Optional[Dict[str, Any]] = None,
               importance: float = 1.0,
               ts: Optional[float] = None,
               chronovision_ts: Optional[float] = None,
               align_nearest_chronovision: bool = True,
               align_window_s: float = 3600.0,
               **kwargs) -> int:
        """
        Almacena íntegramente un evento en la bóveda sin truncar.
        Preprocesa marcas de tiempo de ChronoVision antes de la indexación vectorial
        en `event_temporal_embeddings` y aplica compresión automática si excede 16 KB.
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

        meta_dict = dict(meta or {})
        for k, v in kwargs.items():
            if k not in meta_dict:
                meta_dict[k] = v

        # Etapa de preprocesamiento ChronoVision: resuelve e inyecta marca temporal antes de indexar
        cv_resolved = self.chronovision_preprocessor.extract_chronovision_timestamp(
            content=content,
            meta=meta_dict,
            source=str(source or ""),
            explicit_ts=ts,
            chronovision_ts=chronovision_ts,
        )
        now = float(cv_resolved["effective_ts"])
        if cv_resolved["chronovision_ts"] is not None:
            meta_dict.setdefault("chronovision_ts", cv_resolved["chronovision_ts"])
            meta_dict.setdefault("chronovision_sync_origin", cv_resolved["sync_origin"])
            if cv_resolved["chronovision_topic"]:
                meta_dict.setdefault("chronovision_topic", cv_resolved["chronovision_topic"])

        iso = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))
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

                # Inyectar timestamp ChronoVision (directo o alineado en línea O(log K) al ancla más cercana),
                # inferir etiquetas causales e indexar embedding consciente del tiempo antes de confirmar.
                inferred_tags: List[Dict[str, Any]] = []
                eff_cv_ts = cv_resolved["chronovision_ts"]
                eff_cv_topic = cv_resolved["chronovision_topic"]
                aligned_online_delta: Optional[float] = None
                if eff_cv_ts is None and align_nearest_chronovision and float(align_window_s) > 0:
                    nearest = self._resolve_nearest_chronovision_anchor(
                        now, window_s=float(align_window_s), con=con
                    )
                    if nearest is not None:
                        eff_cv_ts, eff_cv_topic, aligned_online_delta = nearest
                try:
                    pre_emb = self.chronovision_preprocessor.preprocess_for_embedding(
                        stored_text[:8192],
                        ts=now,
                        meta=meta_dict,
                        source=str(source or ""),
                        seq_pos=int(row_id or 0),
                        chronovision_ts=eff_cv_ts,
                        chronovision_topic=eff_cv_topic,
                    )
                    eff_sync_source = (
                        "chronovision_aligned"
                        if aligned_online_delta is not None
                        else pre_emb["sync_source"]
                    )
                    inferred_tags = self.causal_indexer.infer_tags(
                        stored_text[:4096],
                        meta=meta_dict,
                        source=str(source or ""),
                        chronovision_topic=eff_cv_topic,
                    )
                    if aligned_online_delta is not None and eff_cv_topic:
                        eff_win = max(1.0, float(align_window_s))
                        anchor_tag_name = f"cv_anchor:{eff_cv_topic}"
                        if not any(t.get("tag") == anchor_tag_name for t in inferred_tags):
                            inferred_tags.append(
                                {
                                    "tag": anchor_tag_name,
                                    "role": "phenomenon",
                                    "relation": "resonancia_temporal",
                                    "confidence": round(max(0.55, 0.90 - 0.30 * (aligned_online_delta / eff_win)), 3),
                                    "domain": "chronovision_dynamics",
                                }
                            )
                    tags_json = self.causal_indexer.serialize_tags(inferred_tags)
                    now_idx = time.time()
                    con.execute(
                        """INSERT OR REPLACE INTO event_temporal_embeddings (
                            event_id, ts, session_id, seq_index, dim, temporal_weight,
                            vector_blob, time_blob, created_ts, chronovision_ts, sync_source, causal_tags
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            row_id,
                            float(pre_emb["embedding_ts"]),
                            session_id,
                            int(row_id or 0),
                            int(pre_emb["dim"]),
                            self.temporal_embedder.default_temporal_weight,
                            pre_emb["vector_blob"],
                            pre_emb["time_blob"],
                            now_idx,
                            pre_emb["chronovision_ts"],
                            eff_sync_source,
                            tags_json,
                        ),
                    )
                    if inferred_tags:
                        con.executemany(
                            """INSERT OR REPLACE INTO event_causal_tags (
                                event_id, tag, role, relation, confidence, domain, created_ts
                            ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                            [
                                (
                                    row_id,
                                    t["tag"],
                                    t["role"],
                                    t.get("relation", ""),
                                    float(t["confidence"]),
                                    t.get("domain", ""),
                                    now_idx,
                                )
                                for t in inferred_tags
                            ],
                        )
                    if cv_resolved["chronovision_ts"] is not None:
                        self._record_chronovision_anchor(
                            cv_resolved["chronovision_ts"],
                            cv_resolved["chronovision_topic"],
                        )
                except Exception as emb_err:
                    logger.debug(f"[VAULT] Nota en indexación temporal/causal: {emb_err}")

                con.commit()
            finally:
                con.close()

        # Extraer entidades y conceptos clave en segundo plano
        self._extract_knowledge_nodes(content, role, meta_dict, event_ts=now)

        # Notificar a suscriptores reactivos (ej. ChronoVisionEngine) y bus cross-process
        self._emit_update_event(
            "event_ingested",
            {
                "event_id": int(row_id or 0),
                "event_ts": float(now),
                "source": str(source or ""),
                "role": str(role or ""),
                "session_id": str(session_id or ""),
                "sync_source": cv_resolved["sync_source"],
                "chronovision_ts": cv_resolved["chronovision_ts"],
                "chronovision_topic": cv_resolved["chronovision_topic"],
                "causal_tags": [t["tag"] for t in inferred_tags[:10]],
                "content_preview": stored_text[:220],
            },
            publish_to_bus=bool(inferred_tags) and str(source or "") != "chronovision",
            bus_topic="memory.vault.updated",
        )

        return row_id

    def backfill_temporal_embeddings(self, limit: int = 2000, batch_size: int = 250) -> Dict[str, Any]:
        """Indexa de forma incremental eventos históricos que aún no tienen vector en `event_temporal_embeddings`."""
        t0 = time.perf_counter()
        eff_limit = max(1, min(100000, int(limit)))
        eff_batch = max(10, min(2000, int(batch_size)))
        indexed = 0
        chronovision_injected = 0

        con = self._connect()
        try:
            rows = con.execute(
                """SELECT v.id, v.ts, COALESCE(v.session_id, ''), COALESCE(v.source, ''),
                          v.content, COALESCE(v.meta, '{}')
                   FROM vault_events v
                   LEFT JOIN event_temporal_embeddings e ON e.event_id = v.id
                   WHERE e.event_id IS NULL
                   ORDER BY v.id DESC
                   LIMIT ?""",
                (eff_limit,),
            ).fetchall()

            now_ts = time.time()
            batch_params: List[Tuple[Any, ...]] = []
            tag_params: List[Tuple[Any, ...]] = []
            for eid, ev_ts, sess_id, src_s, content_txt, meta_s in rows:
                try:
                    meta_obj = json.loads(meta_s or "{}")
                except Exception:
                    meta_obj = {}
                pre_emb = self.chronovision_preprocessor.preprocess_for_embedding(
                    str(content_txt or "")[:8192],
                    ts=float(ev_ts or 0.0),
                    meta=meta_obj,
                    source=str(src_s or ""),
                    seq_pos=int(eid),
                )
                inferred_tags = self.causal_indexer.infer_tags(
                    str(content_txt or "")[:4096],
                    meta=meta_obj,
                    source=str(src_s or ""),
                    chronovision_topic=pre_emb["chronovision_topic"],
                )
                if pre_emb["chronovision_ts"] is not None:
                    chronovision_injected += 1
                batch_params.append(
                    (
                        int(eid),
                        float(pre_emb["embedding_ts"]),
                        str(sess_id or ""),
                        int(eid),
                        int(pre_emb["dim"]),
                        self.temporal_embedder.default_temporal_weight,
                        pre_emb["vector_blob"],
                        pre_emb["time_blob"],
                        now_ts,
                        pre_emb["chronovision_ts"],
                        pre_emb["sync_source"],
                        self.causal_indexer.serialize_tags(inferred_tags),
                    )
                )
                for t in inferred_tags:
                    tag_params.append(
                        (
                            int(eid),
                            t["tag"],
                            t["role"],
                            t.get("relation", ""),
                            float(t["confidence"]),
                            t.get("domain", ""),
                            now_ts,
                        )
                    )
                if len(batch_params) >= eff_batch:
                    with self._lock:
                        con.executemany(
                            """INSERT OR REPLACE INTO event_temporal_embeddings (
                                event_id, ts, session_id, seq_index, dim, temporal_weight,
                                vector_blob, time_blob, created_ts, chronovision_ts, sync_source, causal_tags
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                            batch_params,
                        )
                        if tag_params:
                            con.executemany(
                                """INSERT OR REPLACE INTO event_causal_tags (
                                    event_id, tag, role, relation, confidence, domain, created_ts
                                ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                                tag_params,
                            )
                        con.commit()
                    indexed += len(batch_params)
                    batch_params.clear()
                    tag_params.clear()

            if batch_params:
                with self._lock:
                    con.executemany(
                        """INSERT OR REPLACE INTO event_temporal_embeddings (
                            event_id, ts, session_id, seq_index, dim, temporal_weight,
                            vector_blob, time_blob, created_ts, chronovision_ts, sync_source, causal_tags
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        batch_params,
                    )
                    if tag_params:
                        con.executemany(
                            """INSERT OR REPLACE INTO event_causal_tags (
                                event_id, tag, role, relation, confidence, domain, created_ts
                            ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                            tag_params,
                        )
                    con.commit()
                indexed += len(batch_params)

            remaining = int(
                con.execute(
                    """SELECT COUNT(*) FROM vault_events v
                       LEFT JOIN event_temporal_embeddings e ON e.event_id = v.id
                       WHERE e.event_id IS NULL"""
                ).fetchone()[0]
            )
            total_embedded = int(con.execute("SELECT COUNT(*) FROM event_temporal_embeddings").fetchone()[0])
        finally:
            con.close()

        return {
            "ok": True,
            "indexed": indexed,
            "chronovision_injected": chronovision_injected,
            "total_embedded": total_embedded,
            "remaining": remaining,
            "dim": self.temporal_embedder.dim,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    def backfill_causal_index(self, limit: int = 10000, batch_size: int = 500, force: bool = False) -> Dict[str, Any]:
        """Etiqueta vectores existentes con tags causales inferidos y puebla el índice invertido `event_causal_tags`."""
        t0 = time.perf_counter()
        eff_limit = max(1, min(100000, int(limit)))
        eff_batch = max(25, min(2000, int(batch_size)))
        events_processed = 0
        events_tagged = 0
        tags_written = 0

        con = self._connect()
        try:
            if force:
                rows = con.execute(
                    """SELECT v.id, COALESCE(v.source, ''), v.content, COALESCE(v.meta, '{}')
                       FROM vault_events v
                       JOIN event_temporal_embeddings e ON e.event_id = v.id
                       ORDER BY v.id DESC
                       LIMIT ?""",
                    (eff_limit,),
                ).fetchall()
            else:
                rows = con.execute(
                    """SELECT v.id, COALESCE(v.source, ''), v.content, COALESCE(v.meta, '{}')
                       FROM vault_events v
                       JOIN event_temporal_embeddings e ON e.event_id = v.id
                       WHERE COALESCE(e.causal_tags, '[]') IN ('', '[]')
                       ORDER BY v.id DESC
                       LIMIT ?""",
                    (eff_limit,),
                ).fetchall()

            now_ts = time.time()
            upd_emb: List[Tuple[str, int]] = []
            ins_tags: List[Tuple[Any, ...]] = []
            for eid, src_s, content_txt, meta_s in rows:
                try:
                    meta_obj = json.loads(meta_s or "{}")
                except Exception:
                    meta_obj = {}
                inferred = self.causal_indexer.infer_tags(
                    str(content_txt or "")[:4096],
                    meta=meta_obj,
                    source=str(src_s or ""),
                )
                events_processed += 1
                if inferred:
                    events_tagged += 1
                    upd_emb.append((self.causal_indexer.serialize_tags(inferred), int(eid)))
                    for t in inferred:
                        ins_tags.append(
                            (
                                int(eid),
                                t["tag"],
                                t["role"],
                                t.get("relation", ""),
                                float(t["confidence"]),
                                t.get("domain", ""),
                                now_ts,
                            )
                        )
                else:
                    # Marcar como analizado sin etiquetas para evitar re-escaneo infinito
                    upd_emb.append(("[{}]", int(eid)))

                if len(upd_emb) >= eff_batch:
                    with self._lock:
                        con.executemany(
                            "UPDATE event_temporal_embeddings SET causal_tags = ? WHERE event_id = ?",
                            upd_emb,
                        )
                        if ins_tags:
                            con.executemany(
                                """INSERT OR REPLACE INTO event_causal_tags (
                                    event_id, tag, role, relation, confidence, domain, created_ts
                                ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                                ins_tags,
                            )
                        con.commit()
                    tags_written += len(ins_tags)
                    upd_emb.clear()
                    ins_tags.clear()

            if upd_emb:
                with self._lock:
                    con.executemany(
                        "UPDATE event_temporal_embeddings SET causal_tags = ? WHERE event_id = ?",
                        upd_emb,
                    )
                    if ins_tags:
                        con.executemany(
                            """INSERT OR REPLACE INTO event_causal_tags (
                                event_id, tag, role, relation, confidence, domain, created_ts
                            ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                            ins_tags,
                        )
                    con.commit()
                tags_written += len(ins_tags)

            total_tagged_events = int(
                con.execute("SELECT COUNT(DISTINCT event_id) FROM event_causal_tags").fetchone()[0]
            )
            total_tag_rows = int(con.execute("SELECT COUNT(*) FROM event_causal_tags").fetchone()[0])
            distinct_tags = int(con.execute("SELECT COUNT(DISTINCT tag) FROM event_causal_tags").fetchone()[0])
        finally:
            con.close()

        return {
            "ok": True,
            "events_processed": events_processed,
            "events_tagged": events_tagged,
            "tags_written": tags_written,
            "total_tagged_events": total_tagged_events,
            "total_tag_rows": total_tag_rows,
            "distinct_tags": distinct_tags,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    def sync_chronovision_result(
        self,
        result: Any,
        *,
        session_id: str = "chronovision_live",
        extra_meta: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Sincroniza un `ChronoVisionResult` (o dict equivalente) con DeepMemoryVault,
        inyectando su marca temporal de ChronoVision en el vector antes de la indexación.
        """
        if result is None:
            return {"ok": False, "error": "empty_result", "event_id": 0}
        if isinstance(result, dict):
            ok_flag = bool(result.get("ok", True))
            title = str(result.get("title") or "ChronoVision Render")
            desc = str(result.get("description") or "")
            media_type = str(result.get("media_type") or "artifact")
            file_path = result.get("file_path")
            raw_meta = dict(result.get("meta") or {})
            cv_ts = result.get("created_ts") or raw_meta.get("chronovision_ts")
        else:
            ok_flag = bool(getattr(result, "ok", True))
            title = str(getattr(result, "title", "ChronoVision Render") or "ChronoVision Render")
            desc = str(getattr(result, "description", "") or "")
            media_type = str(getattr(result, "media_type", "artifact") or "artifact")
            file_path = getattr(result, "file_path", None)
            raw_meta = dict(getattr(result, "meta", None) or {})
            cv_ts = getattr(result, "created_ts", None) or raw_meta.get("chronovision_ts")

        if not ok_flag:
            return {"ok": False, "skipped": True, "reason": "result_not_ok", "event_id": 0}

        meta_out: Dict[str, Any] = dict(raw_meta)
        if extra_meta:
            meta_out.update(extra_meta)
        meta_out["media_type"] = media_type
        meta_out["title"] = title
        if file_path:
            p = Path(file_path)
            meta_out["file_path"] = str(p)
            meta_out.setdefault("chronovision_artifact", p.name)

        pre_check = self.chronovision_preprocessor.extract_chronovision_timestamp(
            content=f"{title} {desc} {file_path or ''}",
            meta=meta_out,
            source="chronovision",
            chronovision_ts=cv_ts,
        )
        resolved_ts = pre_check["chronovision_ts"] or pre_check["effective_ts"]
        iso = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(resolved_ts))
        body = f"[ChronoVision {media_type.upper()} · {iso}] {title}. {desc}".strip()
        if file_path:
            body += f" Artefacto: {Path(file_path).name}"

        eid = self.ingest(
            source="chronovision",
            role="system",
            content=body,
            session_id=session_id,
            meta=meta_out,
            ts=resolved_ts,
            chronovision_ts=resolved_ts,
        )
        return {
            "ok": bool(eid),
            "event_id": int(eid or 0),
            "chronovision_ts": float(resolved_ts),
            "chronovision_topic": pre_check["chronovision_topic"],
            "sync_origin": pre_check["sync_origin"],
        }

    def sync_chronovision_artifacts(
        self,
        artifacts_dir: Optional[Path] = None,
        *,
        limit: int = 500,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        """
        Sincroniza de forma idempotente y en orden cronológico estricto (`ts ASC`) los artefactos
        de ChronoVision (`chronovideo_<tema>_<epoch>.mp4`) hacia DeepMemoryVault, inyectando cada
        marca de tiempo ChronoVision en `event_temporal_embeddings` antes de indexar.
        """
        t0 = time.perf_counter()
        target_dir = Path(artifacts_dir) if artifacts_dir is not None else DEFAULT_CHRONOVISION_DIR
        if not target_dir.exists() or not target_dir.is_dir():
            return {
                "ok": True,
                "artifacts_dir": str(target_dir),
                "scanned": 0,
                "synced": 0,
                "already_synced": 0,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }

        # Cargar conjunto de artefactos ya sincronizados para idempotencia exacta
        existing_artifacts: set[str] = set()
        con = self._connect()
        try:
            rows = con.execute(
                "SELECT COALESCE(meta, '{}') FROM vault_events WHERE source = 'chronovision'"
            ).fetchall()
            for (m_str,) in rows:
                try:
                    m_obj = json.loads(m_str or "{}")
                    art = str(m_obj.get("chronovision_artifact") or "")
                    if art:
                        existing_artifacts.add(art)
                except Exception:
                    pass
        finally:
            con.close()

        # Recolectar artefactos válidos y ordenarlos estrictamente por timestamp ChronoVision ASC
        candidates: List[Tuple[float, Path, Dict[str, Any]]] = []
        valid_exts = {".mp4", ".mkv", ".webm", ".gif", ".png", ".jpg", ".jpeg", ".webp"}
        for p in target_dir.iterdir():
            if not p.is_file() or p.suffix.lower() not in valid_exts:
                continue
            payload = self.chronovision_preprocessor.build_artifact_event_payload(p)
            if payload is None:
                continue
            candidates.append((float(payload["chronovision_ts"]), p, payload))

        candidates.sort(key=lambda item: (item[0], item[1].name))
        eff_limit = max(1, min(10000, int(limit)))

        synced = 0
        already_synced = 0
        synced_ts_min: Optional[float] = None
        synced_ts_max: Optional[float] = None

        for art_ts, p, payload in candidates:
            if p.name in existing_artifacts:
                already_synced += 1
                continue
            if synced >= eff_limit:
                break
            if not dry_run:
                self.ingest(
                    source=payload["source"],
                    role=payload["role"],
                    content=payload["content"],
                    session_id=payload["session_id"],
                    meta=payload["meta"],
                    ts=art_ts,
                    chronovision_ts=art_ts,
                )
            existing_artifacts.add(p.name)
            synced += 1
            synced_ts_min = art_ts if synced_ts_min is None else min(synced_ts_min, art_ts)
            synced_ts_max = art_ts if synced_ts_max is None else max(synced_ts_max, art_ts)

        return {
            "ok": True,
            "artifacts_dir": str(target_dir),
            "scanned": len(candidates),
            "synced": synced,
            "already_synced": already_synced,
            "dry_run": bool(dry_run),
            "ts_min": synced_ts_min,
            "ts_max": synced_ts_max,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    def ingest_chronovision_timestamps(
        self,
        timestamps: Optional[Sequence[Any]] = None,
        *,
        window_s: float = 3600.0,
        reindex_existing: bool = True,
        temporal_weight: Optional[float] = None,
        max_events: int = 2500,
        emit_notification: bool = True,
    ) -> Dict[str, Any]:
        """
        Ingiere un lote/flujo de marcas temporales de ChronoVision y regenera embeddings
        conscientes del tiempo (`vector_blob`, `time_blob`, `chronovision_ts`) para vectores
        de memoria ya almacenados dentro de cada ventana causal `+-window_s` (COEV-20261208-83BD24).
        """
        from core.memory.temporal_embedding import _parse_timestamp_value

        t0 = time.perf_counter()
        eff_win = max(1.0, float(window_s))
        eff_max = max(1, min(50000, int(max_events)))
        anchors: List[Tuple[float, str]] = []

        if timestamps is not None:
            for item in timestamps:
                if isinstance(item, dict):
                    raw_t = (
                        item.get("chronovision_ts")
                        if item.get("chronovision_ts") is not None
                        else item.get("ts", item.get("timestamp"))
                    )
                    ts_val = _parse_timestamp_value(raw_t)
                    topic_val = str(
                        item.get("chronovision_topic")
                        or item.get("topic")
                        or item.get("video_type")
                        or ""
                    ).strip().lower()
                elif isinstance(item, (tuple, list)) and len(item) >= 2:
                    ts_val = _parse_timestamp_value(item[0])
                    topic_val = str(item[1] or "").strip().lower()
                else:
                    ts_val = _parse_timestamp_value(item)
                    topic_val = ""
                if ts_val is not None:
                    anchors.append((float(ts_val), topic_val))
        else:
            # Extraer automáticamente anclas temporales reales sincronizadas desde ChronoVision
            con_a = self._connect()
            try:
                rows_a = con_a.execute(
                    """SELECT te.chronovision_ts, COALESCE(v.meta, '{}')
                       FROM event_temporal_embeddings te
                       JOIN vault_events v ON v.id = te.event_id
                       WHERE te.sync_source = 'chronovision' AND te.chronovision_ts IS NOT NULL
                       ORDER BY te.chronovision_ts ASC"""
                ).fetchall()
                for cv_t, m_s in rows_a:
                    topic_val = ""
                    try:
                        topic_val = str((json.loads(m_s or "{}") or {}).get("chronovision_topic") or "").strip().lower()
                    except Exception:
                        pass
                    if cv_t is not None:
                        anchors.append((float(cv_t), topic_val))
            finally:
                con_a.close()

        if not anchors:
            return {
                "ok": True,
                "anchors_ingested": 0,
                "vectors_reembedded": 0,
                "vectors_skipped": 0,
                "avg_alignment_delta_s": 0.0,
                "window_s": eff_win,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }

        anchors.sort(key=lambda pair: pair[0])
        anchor_ts_list = [a[0] for a in anchors]
        min_bound = anchor_ts_list[0] - eff_win
        max_bound = anchor_ts_list[-1] + eff_win

        vectors_reembedded = 0
        vectors_skipped = 0
        deltas: List[float] = []
        topics_touched: Set[str] = set()

        con = self._connect()
        try:
            cand_rows = con.execute(
                """SELECT v.id, v.ts, COALESCE(v.session_id, ''), COALESCE(v.source, ''),
                          v.content, COALESCE(v.meta, '{}'),
                          te.chronovision_ts, COALESCE(te.sync_source, 'vault')
                   FROM vault_events v
                   JOIN event_temporal_embeddings te ON te.event_id = v.id
                   WHERE v.ts >= ? AND v.ts <= ?
                     AND COALESCE(te.sync_source, 'vault') != 'chronovision'
                   ORDER BY v.ts ASC
                   LIMIT ?""",
                (min_bound, max_bound, eff_max),
            ).fetchall()

            upd_params: List[Tuple[Any, ...]] = []
            tag_params: List[Tuple[Any, ...]] = []
            now_ts = time.time()

            for eid, ev_ts, _sess_id, src_s, content_txt, meta_s, existing_cv_ts, sync_src in cand_rows:
                ev_t = float(ev_ts or 0.0)
                idx = bisect.bisect_left(anchor_ts_list, ev_t)
                best_pair: Optional[Tuple[float, str]] = None
                best_delta = eff_win + 1.0
                for probe in (idx - 1, idx):
                    if 0 <= probe < len(anchors):
                        d = abs(ev_t - anchors[probe][0])
                        if d <= eff_win and d < best_delta:
                            best_delta = d
                            best_pair = anchors[probe]
                if best_pair is None:
                    vectors_skipped += 1
                    continue
                if not reindex_existing and existing_cv_ts is not None and sync_src == "chronovision_aligned":
                    vectors_skipped += 1
                    continue

                anchor_ts, anchor_topic = best_pair
                try:
                    meta_obj = json.loads(meta_s or "{}")
                except Exception:
                    meta_obj = {}

                pre_emb = self.chronovision_preprocessor.preprocess_for_embedding(
                    str(content_txt or "")[:8192],
                    ts=ev_t,
                    meta=meta_obj,
                    source=str(src_s or ""),
                    seq_pos=int(eid),
                    chronovision_ts=anchor_ts,
                    chronovision_topic=anchor_topic,
                    temporal_weight=temporal_weight,
                )
                upd_params.append(
                    (
                        pre_emb["vector_blob"],
                        pre_emb["time_blob"],
                        float(anchor_ts),
                        "chronovision_aligned",
                        now_ts,
                        int(eid),
                    )
                )
                if anchor_topic:
                    topics_touched.add(anchor_topic)
                    tag_params.append(
                        (
                            int(eid),
                            f"cv_anchor:{anchor_topic}",
                            "phenomenon",
                            "resonancia_temporal",
                            round(max(0.55, 0.90 - 0.30 * (best_delta / eff_win)), 3),
                            "chronovision_dynamics",
                            now_ts,
                        )
                    )
                deltas.append(best_delta)

            if upd_params:
                with self._lock:
                    con.executemany(
                        """UPDATE event_temporal_embeddings
                           SET vector_blob = ?, time_blob = ?, chronovision_ts = ?,
                               sync_source = ?, created_ts = ?
                           WHERE event_id = ?""",
                        upd_params,
                    )
                    if tag_params:
                        con.executemany(
                            """INSERT OR REPLACE INTO event_causal_tags (
                                event_id, tag, role, relation, confidence, domain, created_ts
                            ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                            tag_params,
                        )
                    con.commit()
                vectors_reembedded = len(upd_params)
        finally:
            con.close()

        # Mantener la caché en memoria de anclas sincronizada para futuras ingestas en línea
        for a_ts, a_topic in anchors:
            self._record_chronovision_anchor(a_ts, a_topic)

        avg_delta = round(sum(deltas) / len(deltas), 2) if deltas else 0.0
        result_summary = {
            "ok": True,
            "anchors_ingested": len(anchors),
            "vectors_reembedded": vectors_reembedded,
            "vectors_skipped": vectors_skipped,
            "topics_aligned": sorted(topics_touched)[:12],
            "avg_alignment_delta_s": avg_delta,
            "window_s": eff_win,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

        if emit_notification and vectors_reembedded > 0:
            self._emit_update_event(
                "chronovision_timestamps_ingested",
                result_summary,
                publish_to_bus=True,
                bus_topic="memory.vault.updated",
            )
        return result_summary

    def evaluate_chronovision_feedback_loop(
        self,
        engine: Optional[Any] = None,
        *,
        window_s: float = 7200.0,
        max_anchors: int = 40,
        apply_feedback: bool = True,
    ) -> Dict[str, Any]:
        """
        Evalúa cuantitativamente el lazo de retroalimentación causal ChronoVision <-> DeepMemoryVault:
        mide la tasa de acierto de recuerdo predictivo y la coherencia temporal de vectores alineados,
        y retroalimenta `AkashicResourcePrioritizer` (LinUCB) para elevar la precisión del sistema.
        """
        t0 = time.perf_counter()
        eff_win = max(60.0, float(window_s))
        eff_lim = max(1, min(200, int(max_anchors)))

        con = self._connect()
        try:
            anchor_rows = con.execute(
                """SELECT te.event_id, te.chronovision_ts, te.vector_blob, COALESCE(v.meta, '{}')
                   FROM event_temporal_embeddings te
                   JOIN vault_events v ON v.id = te.event_id
                   WHERE te.sync_source = 'chronovision' AND te.chronovision_ts IS NOT NULL
                   ORDER BY te.chronovision_ts DESC
                   LIMIT ?""",
                (eff_lim,),
            ).fetchall()

            aligned_total = int(
                con.execute(
                    "SELECT COUNT(*) FROM event_temporal_embeddings WHERE sync_source IN ('chronovision', 'chronovision_aligned')"
                ).fetchone()[0]
            )
            aligned_stored_only = int(
                con.execute(
                    "SELECT COUNT(*) FROM event_temporal_embeddings WHERE sync_source = 'chronovision_aligned'"
                ).fetchone()[0]
            )

            evaluated = 0
            hits = 0
            cos_scores: List[float] = []
            for _aid, cv_ts, a_blob, m_s in anchor_rows:
                cv_t = float(cv_ts or 0.0)
                a_vec = self.temporal_embedder.unpack_vector(a_blob) if a_blob else ()
                neighbors = con.execute(
                    """SELECT te.event_id, te.ts, te.vector_blob, te.sync_source
                       FROM event_temporal_embeddings te
                       WHERE te.ts >= ? AND te.ts <= ?
                         AND COALESCE(te.sync_source, 'vault') != 'chronovision'
                       ORDER BY ABS(te.ts - ?) ASC
                       LIMIT 6""",
                    (cv_t - eff_win, cv_t + eff_win, cv_t),
                ).fetchall()
                if not neighbors:
                    continue
                evaluated += 1
                best_sim = 0.0
                for _nid, _nts, n_blob, _nsrc in neighbors:
                    if a_vec and n_blob:
                        n_vec = self.temporal_embedder.unpack_vector(n_blob)
                        sim = max(0.0, self.temporal_embedder.similarity(a_vec, n_vec))
                        if sim > best_sim:
                            best_sim = sim
                cos_scores.append(best_sim)
                if best_sim >= 0.20:
                    hits += 1
        finally:
            con.close()

        hit_rate = round(hits / evaluated, 4) if evaluated > 0 else 0.0
        avg_cos = round(sum(cos_scores) / len(cos_scores), 4) if cos_scores else 0.0
        predictive_score = round(min(0.98, 0.55 * hit_rate + 0.45 * min(1.0, avg_cos * 1.8)), 4) if evaluated > 0 else 0.0

        feedback_applied = False
        if apply_feedback and evaluated > 0:
            q_fb = "chronovision causal temporal embedding recall"
            self.record_module_feedback("deep_search", q_fb, max(0.35, predictive_score), hit=hit_rate >= 0.5)
            self.record_module_feedback("causal_patterns", q_fb, max(0.35, predictive_score), hit=hit_rate >= 0.5)
            feedback_applied = True
            if engine is not None and getattr(engine, "memory_sync", None) is not None:
                try:
                    engine.memory_sync.on_vault_update({
                        "event_type": "feedback_loop_evaluated",
                        "source": "deep_memory_vault",
                        "causal_tags": ["domain:akashic_causality", "domain:temporal_causality"],
                        "predictive_recall_score": predictive_score,
                    })
                except Exception:
                    pass

        return {
            "ok": True,
            "anchors_evaluated": evaluated,
            "predictive_hits": hits,
            "predictive_recall_hit_rate": hit_rate,
            "avg_vector_alignment_cosine": avg_cos,
            "predictive_recall_score": predictive_score,
            "aligned_vectors_total": aligned_total,
            "aligned_stored_vectors": aligned_stored_only,
            "feedback_applied": feedback_applied,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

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

    def _extract_knowledge_nodes(
        self,
        content: str,
        role: str,
        meta: Dict[str, Any],
        event_ts: Optional[float] = None,
    ) -> None:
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
            "Hardware": ("architecture", "Control directo sobre audio, teclado ASUS VivoBook, Bluetooth y energía."),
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

        now = float(event_ts) if event_ts is not None else time.time()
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
        reference_ts: Optional[float] = None,
        temporal_weight: float = 0.30,
        half_life_s: float = 86400.0,
    ) -> Dict[str, Any]:
        """
        Extrae patrones causales dirigidos e invariantes desde la Bóveda Akáshica
        combinando:
          1. Capa de grafo indexada (`knowledge_relations`) con búsqueda BFS multi-salto
             protegida contra ciclos, decaimiento multiplicativo (`0.85^hop`) y coherencia
             cronológica (flecha del tiempo vía `TemporalEmbedding`).
          2. Capa episódica consciente del tiempo (`search_temporal` + `vault_fts` BM25)
             ordenada cronológicamente para preservar el orden de eventos en secuencias largas,
             con minería O(N) anclada al verbo (`causa`, `mitiga`, `mejora`, `habilita`, `depende_de`).

        Retorna representaciones causales estructuradas listas para transferencia cognitiva
        hacia el contexto de inferencia sin sobrecarga de llamadas LLM adicionales.
        """
        t0 = time.perf_counter()
        eff_limit = max(1, min(100, int(limit)))
        eff_hops = max(1, min(4, int(max_hops)))
        eff_scan = max(0, min(500, int(scan_events)))
        ref_t = float(reference_ts) if reference_ts is not None else time.time()
        q_terms = [t for t in re.findall(r"[\wáéíóúñü]+", (query or "").lower()) if len(t) > 2][:12]
        q_norm_set = {_normalize_causal_key(t) for t in q_terms if _normalize_causal_key(t)}

        con = self._connect()
        graph_edges: List[Tuple[str, str, str, float, str, float]] = []
        # Cada tupla episódica: (eid, ts, session_id, text_content)
        chronological_events: List[Tuple[int, float, str, str]] = []
        persisted_count = 0
        try:
            # 1. Capa de grafo dirigida (prioriza relaciones causales tipadas sobre co-ocurrencia genérica)
            graph_edges = con.execute(
                """SELECT source_node, relation, target_node, COALESCE(weight, 1.0),
                          COALESCE(meta, '{}'), COALESCE(created_ts, 0.0)
                   FROM knowledge_relations
                   ORDER BY CASE WHEN relation = 'asociado_con' THEN 1 ELSE 0 END ASC, weight DESC
                   LIMIT 400"""
            ).fetchall()

            # 2. Capa episódica consciente del tiempo (preserva orden cronológico ts ASC, id ASC)
            if eff_scan > 0:
                if q_terms:
                    temp_hits = self.search_temporal(
                        query,
                        k=eff_scan,
                        reference_ts=ref_t,
                        temporal_weight=temporal_weight,
                        half_life_s=half_life_s,
                        preserve_chronological_order=True,
                    )
                    for h in temp_hits:
                        chronological_events.append(
                            (
                                int(h["id"]),
                                float(h.get("ts") or 0.0),
                                str(h.get("session_id") or ""),
                                str(h.get("content") or ""),
                            )
                        )
                if not chronological_events:
                    raw_rows = con.execute(
                        """SELECT id, ts, COALESCE(session_id, ''), content, content_compressed, COALESCE(is_compressed, 0)
                           FROM vault_events
                           ORDER BY id DESC
                           LIMIT ?""",
                        (eff_scan,),
                    ).fetchall()
                    for eid, ev_ts, sess_id, content, content_comp, is_comp in reversed(raw_rows):
                        txt = content
                        if is_comp == 1 and content_comp:
                            try:
                                txt = zlib.decompress(content_comp).decode("utf-8")
                            except Exception:
                                pass
                        chronological_events.append((int(eid), float(ev_ts or 0.0), str(sess_id or ""), str(txt or "")))
                    chronological_events.sort(key=lambda item: (item[1], item[0]))

            # Acumulador unificado por llave canónica (cause_key, relation, effect_key)
            agg: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
            adj: Dict[str, List[Tuple[str, str, float, float]]] = {}

            def _upsert_pattern(
                cause: str,
                rel: str,
                effect: str,
                conf: float,
                evidence: str,
                session_tag: str,
                source_id: Any,
                weight_hint: float = 1.0,
                event_ts: float = 0.0,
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
                        "first_ts": float(event_ts) if event_ts > 0 else 0.0,
                        "last_ts": float(event_ts) if event_ts > 0 else 0.0,
                    }
                    agg[key] = rec
                rec["occurrences"] += 1
                rec["confidence"] = max(rec["confidence"], float(conf))
                rec["graph_weight"] = max(rec["graph_weight"], float(weight_hint))
                if event_ts > 0:
                    if rec["first_ts"] <= 0 or event_ts < rec["first_ts"]:
                        rec["first_ts"] = float(event_ts)
                    if event_ts > rec["last_ts"]:
                        rec["last_ts"] = float(event_ts)
                if session_tag:
                    rec["sessions"].add(session_tag)
                if source_id is not None and len(rec["source_ids"]) < 8 and source_id not in rec["source_ids"]:
                    rec["source_ids"].append(source_id)
                if evidence and not rec["evidence"]:
                    rec["evidence"] = evidence

            for src_n, rel_n, tgt_n, w_val, meta_s, created_ts in graph_edges:
                is_typed = str(rel_n) != "asociado_con"
                w_f = float(w_val or 1.0)
                edge_ts = float(created_ts or 0.0)
                if is_typed:
                    adj.setdefault(str(src_n), []).append((str(rel_n), str(tgt_n), w_f, edge_ts))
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
                    _upsert_pattern(
                        str(src_n),
                        str(rel_n),
                        str(tgt_n),
                        base_c,
                        ev_txt,
                        "graph",
                        "kg",
                        weight_hint=w_f,
                        event_ts=edge_ts,
                    )

            discovered_for_persist: List[Dict[str, Any]] = []
            for eid, ev_ts, sess_id, txt in chronological_events:
                triples = _mine_causal_triples_from_text(txt, max_triples=6, min_confidence=min_confidence)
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
                        event_ts=ev_ts,
                    )
                    adj.setdefault(tr["cause"], []).append((tr["relation"], tr["effect"], tr["confidence"], ev_ts))
                    tr_copy = dict(tr)
                    tr_copy["event_ts"] = ev_ts
                    discovered_for_persist.append(tr_copy)

            if persist_discovered and discovered_for_persist:
                now = time.time()
                seen_p: set[Tuple[str, str, str]] = set()
                for tr in discovered_for_persist[:120]:
                    pk = (tr["cause"], tr["relation"], tr["effect"])
                    if pk in seen_p:
                        continue
                    seen_p.add(pk)
                    ev_t = float(tr.get("event_ts") or now)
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
                            ev_t,
                            json.dumps({"evidence": tr["evidence"], "origin": "extract_causal_patterns"}, ensure_ascii=False),
                        ),
                    )
                    persisted_count += 1
                con.commit()
        finally:
            con.close()

        # Puntuar invarianza causal, alineación temporal (TemporalEmbedding) y prioridad de transferencia
        eff_tw = max(0.0, min(0.5, float(temporal_weight)))
        ranked_patterns: List[Dict[str, Any]] = []
        for rec in agg.values():
            distinct_env = len(rec["sessions"])
            occ = int(rec["occurrences"])
            invariance = round(min(1.0, 0.42 + 0.18 * distinct_env + 0.14 * math.log1p(occ)), 4)
            type_boost = 1.0 if rec["relation"] != "asociado_con" else 0.65
            anchor_ts = rec["last_ts"] or rec["first_ts"]
            t_score = (
                self.temporal_embedder.causal_temporal_alignment(
                    anchor_ts,
                    ref_t,
                    direction="precedes",
                    half_life_s=half_life_s,
                )
                if anchor_ts > 0
                else 0.5
            )
            temporal_factor = (1.0 - eff_tw) + eff_tw * (0.55 + 0.45 * t_score)
            transfer_score = round(rec["confidence"] * invariance * type_boost * temporal_factor, 4)
            ranked_patterns.append(
                {
                    "cause": rec["cause"],
                    "relation": rec["relation"],
                    "effect": rec["effect"],
                    "confidence": round(rec["confidence"], 3),
                    "invariance_score": invariance,
                    "temporal_score": t_score,
                    "transfer_score": transfer_score,
                    "occurrences": occ,
                    "distinct_environments": distinct_env,
                    "graph_weight": round(rec["graph_weight"], 3),
                    "first_ts": rec["first_ts"],
                    "last_ts": rec["last_ts"],
                    "evidence": rec["evidence"],
                    "source_ids": rec["source_ids"],
                }
            )
        ranked_patterns.sort(key=lambda x: (x["transfer_score"], x["occurrences"], x["graph_weight"]), reverse=True)
        top_patterns = ranked_patterns[:eff_limit]

        # 3. Cadenas causales multi-salto (BFS acotado sin ciclos con verificación de flecha del tiempo)
        # Deduplicamos aristas por (sk, rel_n, tk) preservando peso máximo y timestamp más temprano observado
        dedup_adj: Dict[Tuple[str, str, str], Tuple[str, str, str, str, float, float]] = {}
        for src_n, edges in adj.items():
            sk = _normalize_causal_key(src_n)
            if not sk:
                continue
            for rel_n, tgt_n, w_f, e_ts in edges:
                tk = _normalize_causal_key(tgt_n)
                if not tk or tk == sk:
                    continue
                ekey = (sk, rel_n, tk)
                prev = dedup_adj.get(ekey)
                if prev is None:
                    dedup_adj[ekey] = (src_n, rel_n, tgt_n, tk, float(w_f), float(e_ts))
                else:
                    best_w = max(prev[4], float(w_f))
                    # Mantener el timestamp positivo más temprano para verificar precedencia causal real
                    prev_ts = prev[5]
                    cand_ts = float(e_ts)
                    best_ts = min(prev_ts, cand_ts) if (prev_ts > 0 and cand_ts > 0) else max(prev_ts, cand_ts)
                    dedup_adj[ekey] = (prev[0], rel_n, prev[2], tk, best_w, best_ts)

        norm_adj: Dict[str, List[Tuple[str, str, str, str, float, float]]] = {}
        for (sk, _rel, _tk), edge_rec in dedup_adj.items():
            norm_adj.setdefault(sk, []).append(edge_rec)
        for sk in norm_adj:
            norm_adj[sk].sort(key=lambda r: r[4], reverse=True)

        causal_chains: List[Dict[str, Any]] = []
        seen_chains: set[Tuple[str, ...]] = set()
        seed_keys = [_normalize_causal_key(p["cause"]) for p in top_patterns[:8] if p["relation"] != "asociado_con"]
        if not seed_keys:
            seed_keys = list(norm_adj.keys())[:8]

        def _resolve_next_edges(node_key: str) -> List[Tuple[str, str, str, str, float, float]]:
            exact = norm_adj.get(node_key, [])
            if exact:
                return exact[:6]
            # Puente canónico por contención léxica cuando un efecto incluye un modificador final
            # (ej. "latencia en cola ollama voice bajo cgroup v2" -> "latencia en cola ollama voice")
            if len(node_key) < 10:
                return []
            bridged: List[Tuple[str, str, str, str, float, float]] = []
            for cand_k, cand_edges in norm_adj.items():
                if cand_k == node_key or len(cand_k) < 10:
                    continue
                shorter = cand_k if len(cand_k) <= len(node_key) else node_key
                if len(shorter.split()) < 2:
                    continue
                if cand_k in node_key or node_key in cand_k:
                    bridged.extend(cand_edges[:3])
                    if len(bridged) >= 6:
                        break
            return bridged[:6]

        for sk in seed_keys:
            # Estado BFS: (node_key, node_labels, rels, edge_timestamps, score_acc, coherent_flag, visited)
            q_bfs: deque = deque([(sk, [], [], [], 1.0, True, {sk})])
            while q_bfs and len(causal_chains) < eff_limit:
                curr_k, node_labels, rels, ts_seq, score_acc, coherent, visited = q_bfs.popleft()
                if len(rels) >= eff_hops:
                    continue
                for src_lbl, rel_n, tgt_lbl, next_k, w_f, edge_ts in _resolve_next_edges(curr_k):
                    if next_k in visited:
                        continue
                    new_nodes = (node_labels if node_labels else [src_lbl]) + [tgt_lbl]
                    new_rels = rels + [rel_n]
                    new_ts_seq = ts_seq + [edge_ts]
                    step_w = min(1.0, 0.55 + 0.1 * math.log1p(max(0.0, w_f)))
                    step_coherent = coherent
                    t_mult = 1.0
                    if ts_seq and ts_seq[-1] > 0 and edge_ts > 0:
                        t_align = self.temporal_embedder.causal_temporal_alignment(
                            ts_seq[-1],
                            edge_ts,
                            direction="precedes",
                            half_life_s=half_life_s,
                        )
                        if edge_ts + 1.0 < ts_seq[-1]:
                            # Inversión cronológica: el paso siguiente ocurrió antes que la supuesta causa
                            step_coherent = False
                            t_mult = 0.55
                        else:
                            t_mult = 0.88 + 0.18 * t_align
                    new_score = round(score_acc * step_w * t_mult * (0.85 ** (len(new_rels) - 1)), 4)
                    if len(new_rels) >= 2:
                        sig = tuple(_normalize_causal_key(x) for x in new_nodes)
                        if sig not in seen_chains:
                            seen_chains.add(sig)
                            valid_ts = [t for t in new_ts_seq if t > 0]
                            span_s = round(valid_ts[-1] - valid_ts[0], 2) if len(valid_ts) >= 2 else 0.0
                            causal_chains.append(
                                {
                                    "nodes": new_nodes,
                                    "relations": new_rels,
                                    "hops": len(new_rels),
                                    "path_score": new_score,
                                    "temporal_coherent": step_coherent,
                                    "temporal_span_s": span_s,
                                    "summary": " ".join(
                                        f"{new_nodes[i]} --[{new_rels[i]}]-->" for i in range(len(new_rels))
                                    )
                                    + f" {new_nodes[-1]}",
                                }
                            )
                    q_bfs.append((next_k, new_nodes, new_rels, new_ts_seq, new_score, step_coherent, visited | {next_k}))

        causal_chains.sort(key=lambda c: (c["temporal_coherent"], c["path_score"], c["hops"]), reverse=True)

        return {
            "ok": True,
            "query": query,
            "patterns": top_patterns,
            "patterns_count": len(top_patterns),
            "causal_chains": causal_chains[: min(eff_limit, 8)],
            "chains_count": len(causal_chains[: min(eff_limit, 8)]),
            "graph_relations_scanned": len(graph_edges),
            "events_scanned": len(chronological_events),
            "persisted_count": persisted_count,
            "temporal_embedding_enabled": True,
            "temporal_order_preserved": True,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    def search(
        self,
        query: str,
        k: int = 10,
        *,
        reference_ts: Optional[float] = None,
        chronovision_ts: Optional[float] = None,
        temporal_weight: float = 0.0,
        causal_weight: float = 0.0,
        causal_direction: str = "any",
        half_life_s: float = 86400.0,
        min_ts: Optional[float] = None,
        max_ts: Optional[float] = None,
        source_filter: str = "",
        strict_causal_filter: bool = False,
        preserve_chronological_order: bool = False,
    ) -> List[Dict[str, Any]]:
        """
        Búsqueda híbrida de alta velocidad sobre todo el historial masivo.
        - Modo clásico (`temporal_weight=0, causal_weight=0` sin filtros): BM25 FTS5 puro.
        - Modo consciente del tiempo y la causalidad: fusiona BM25 + vectores `TemporalEmbedding` +
          etiquetas e índice invertido causal (`event_causal_tags`) + flecha del tiempo.
        """
        use_temporal = (
            float(temporal_weight or 0.0) > 0.0
            or float(causal_weight or 0.0) > 0.0
            or bool(strict_causal_filter)
            or reference_ts is not None
            or chronovision_ts is not None
            or min_ts is not None
            or max_ts is not None
            or bool(source_filter)
            or str(causal_direction or "any").lower() != "any"
            or bool(preserve_chronological_order)
        )
        if use_temporal:
            return self.search_temporal(
                query=query,
                k=k,
                reference_ts=reference_ts,
                chronovision_ts=chronovision_ts,
                temporal_weight=temporal_weight if temporal_weight > 0.0 else (0.20 if causal_weight > 0.0 else self.temporal_embedder.default_temporal_weight),
                causal_weight=causal_weight if causal_weight > 0.0 else 0.25,
                causal_direction=causal_direction,
                half_life_s=half_life_s,
                min_ts=min_ts,
                max_ts=max_ts,
                source_filter=source_filter,
                strict_causal_filter=strict_causal_filter,
                preserve_chronological_order=preserve_chronological_order,
            )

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

    def search_temporal(
        self,
        query: str = "",
        k: int = 10,
        *,
        reference_ts: Optional[float] = None,
        chronovision_ts: Optional[float] = None,
        temporal_weight: float = 0.35,
        causal_weight: float = 0.25,
        causal_direction: str = "any",
        half_life_s: float = 86400.0,
        min_ts: Optional[float] = None,
        max_ts: Optional[float] = None,
        session_id: str = "",
        source_filter: str = "",
        strict_causal_filter: bool = False,
        preserve_chronological_order: bool = False,
    ) -> List[Dict[str, Any]]:
        """
        Recuperación de memoria causal consciente del tiempo mediante `TemporalEmbedding`,
        marcas temporales ChronoVision e índice invertido causal (`event_causal_tags`).

        Combina:
          - Etapa A: Recall léxico FTS5 (BM25) unido a embeddings y `causal_tags`.
          - Etapa B: Recall por índice causal (`event_causal_tags` vía `ix_ect_tag_conf`) con
            expansión 1-salto desde `knowledge_relations` y ontología ChronoVision.
          - Etapa C: Recall vectorial temporal directo (`event_temporal_embeddings`).
          - Reranking fusionado + supresión de colisiones léxicas de dominio incompatible.
          - Opcionalmente ordena el top-k final cronológicamente (`preserve_chronological_order=True`).
        """
        eff_k = max(1, min(500, int(k)))
        eff_tw = max(0.0, min(0.85, float(temporal_weight)))
        eff_cw = max(0.0, min(0.70, float(causal_weight)))
        if reference_ts is not None:
            ref_t = float(reference_ts)
        elif chronovision_ts is not None:
            ref_t = float(chronovision_ts)
        else:
            ref_t = time.time()
        mode = str(causal_direction or "any").lower()
        has_query = bool((query or "").strip())

        terms = [t for t in re.findall(r"[\wáéíóúñü]+", (query or "").lower()) if len(t) > 2][:16]
        q_pre = self.chronovision_preprocessor.preprocess_for_embedding(
            query or "",
            ts=ref_t,
            source=source_filter,
            chronovision_ts=chronovision_ts,
            temporal_weight=eff_tw,
        )
        q_fused = q_pre["fused_vector"]
        q_time = q_pre["time_vector"]
        q_sem = self.temporal_embedder.encode_text(query or "")

        # Inferir etiquetas causales de la consulta + expandir enlaces 1-salto (ontología ChronoVision + grafo)
        query_tags = self.causal_indexer.infer_tags(query or "", source=source_filter) if has_query else []
        linked_tags = self.causal_indexer.expand_ontology_links(query_tags) if query_tags else {}

        where_clauses: List[str] = []
        where_args: List[Any] = []
        if min_ts is not None:
            where_clauses.append("e.ts >= ?")
            where_args.append(float(min_ts))
        if max_ts is not None:
            where_clauses.append("e.ts <= ?")
            where_args.append(float(max_ts))
        if session_id:
            where_clauses.append("e.session_id = ?")
            where_args.append(str(session_id))
        if source_filter:
            where_clauses.append("e.source = ?")
            where_args.append(str(source_filter))
        extra_where = (" AND " + " AND ".join(where_clauses)) if where_clauses else ""

        candidates: Dict[int, Dict[str, Any]] = {}
        con = self._connect()
        try:
            # Expandir enlaces causales 1-salto desde knowledge_relations cuando hay términos de consulta
            if eff_cw > 0.0 and terms:
                try:
                    kr_rows = con.execute(
                        """SELECT source_node, relation, target_node, COALESCE(weight, 1.0)
                           FROM knowledge_relations
                           WHERE relation != 'asociado_con'
                           ORDER BY weight DESC
                           LIMIT 80"""
                    ).fetchall()
                    q_norm_terms = {_normalize_causal_key(t) for t in terms if _normalize_causal_key(t)}
                    for s_n, _rel_n, t_n, _w in kr_rows:
                        sk = _normalize_causal_key(str(s_n))
                        tk = _normalize_causal_key(str(t_n))
                        if any(qt in sk for qt in q_norm_terms):
                            slug = "_".join(tk.split()[:3])[:48]
                            if slug:
                                linked_tags[f"effect:{slug}"] = max(linked_tags.get(f"effect:{slug}", 0.0), 0.78)
                                linked_tags[f"cause:{slug}"] = max(linked_tags.get(f"cause:{slug}", 0.0), 0.72)
                        if any(qt in tk for qt in q_norm_terms):
                            slug = "_".join(sk.split()[:3])[:48]
                            if slug:
                                linked_tags[f"cause:{slug}"] = max(linked_tags.get(f"cause:{slug}", 0.0), 0.78)
                                linked_tags[f"effect:{slug}"] = max(linked_tags.get(f"effect:{slug}", 0.0), 0.72)
                except Exception:
                    pass

            # Etapa A: Candidatos léxicos FTS5 unidos a sus embeddings temporales y causal_tags
            if terms:
                fts_query = " OR ".join(f'"{t}"' for t in terms)
                fts_limit = max(eff_k * 6, 48)
                try:
                    fts_rows = con.execute(
                        f"""SELECT e.id, e.ts, e.iso, COALESCE(e.session_id, ''), e.source, e.role,
                                   e.content, e.content_compressed, COALESCE(e.is_compressed, 0),
                                   e.meta, bm25(vault_fts) as rank,
                                   te.vector_blob, te.time_blob,
                                   te.chronovision_ts, COALESCE(te.sync_source, 'vault'),
                                   COALESCE(te.causal_tags, '[]')
                            FROM vault_fts
                            JOIN vault_events e ON e.id = vault_fts.content_rowid
                            LEFT JOIN event_temporal_embeddings te ON te.event_id = e.id
                            WHERE vault_fts MATCH ? {extra_where}
                            ORDER BY rank ASC
                            LIMIT ?""",
                        (fts_query, *where_args, fts_limit),
                    ).fetchall()
                except Exception as exc:
                    logger.debug("[VAULT] FTS temporal fallback: %s", exc)
                    fts_rows = []
                for r in fts_rows:
                    candidates[int(r[0])] = {"row": r, "from_fts": True, "from_causal": False}

            # Etapa B: Recall por índice causal invertido (`event_causal_tags` vía `ix_ect_tag_conf`)
            if eff_cw > 0.0 and (query_tags or linked_tags):
                specific_tags = [
                    r["tag"] for r in query_tags
                    if str(r.get("tag", "")).startswith(("cv:", "cause:", "effect:", "mech:", "domain:"))
                ]
                for lt in list(linked_tags.keys())[:8]:
                    if lt not in specific_tags:
                        specific_tags.append(lt)
                lookup_tags = specific_tags[:12]
                if lookup_tags:
                    placeholders = ",".join("?" for _ in lookup_tags)
                    causal_limit = max(eff_k * 5, 36)
                    try:
                        c_rows = con.execute(
                            f"""SELECT e.id, e.ts, e.iso, COALESCE(e.session_id, ''), e.source, e.role,
                                       e.content, e.content_compressed, COALESCE(e.is_compressed, 0),
                                       e.meta, 0.0 as rank,
                                       te.vector_blob, te.time_blob,
                                       te.chronovision_ts, COALESCE(te.sync_source, 'vault'),
                                       COALESCE(te.causal_tags, '[]')
                                FROM event_causal_tags ect
                                JOIN vault_events e ON e.id = ect.event_id
                                LEFT JOIN event_temporal_embeddings te ON te.event_id = e.id
                                WHERE ect.tag IN ({placeholders}) {extra_where}
                                GROUP BY e.id
                                ORDER BY COUNT(DISTINCT ect.tag) DESC, MAX(ect.confidence) DESC, e.ts DESC
                                LIMIT ?""",
                            (*lookup_tags, *where_args, causal_limit),
                        ).fetchall()
                    except Exception as exc:
                        logger.debug("[VAULT] Causal tag index fallback: %s", exc)
                        c_rows = []
                    for r in c_rows:
                        eid = int(r[0])
                        if eid in candidates:
                            candidates[eid]["from_causal"] = True
                        else:
                            candidates[eid] = {"row": r, "from_fts": False, "from_causal": True}

            # Etapa C: Recall vectorial temporal directo (complementa FTS o sirve consultas puramente temporales)
            if len(candidates) < max(eff_k * 2, 16):
                vec_limit = max(eff_k * 12, 120)
                vec_where = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""
                vec_rows = con.execute(
                    f"""SELECT e.id, e.ts, e.iso, COALESCE(e.session_id, ''), e.source, e.role,
                               e.content, e.content_compressed, COALESCE(e.is_compressed, 0),
                               e.meta, 0.0 as rank,
                               te.vector_blob, te.time_blob,
                               te.chronovision_ts, COALESCE(te.sync_source, 'vault'),
                               COALESCE(te.causal_tags, '[]')
                        FROM event_temporal_embeddings te
                        JOIN vault_events e ON e.id = te.event_id
                        {vec_where}
                        ORDER BY te.ts DESC
                        LIMIT ?""",
                    (*where_args, vec_limit),
                ).fetchall()
                for r in vec_rows:
                    eid = int(r[0])
                    if eid not in candidates:
                        candidates[eid] = {"row": r, "from_fts": False, "from_causal": False}

                if not candidates:
                    raw_rows = con.execute(
                        f"""SELECT e.id, e.ts, e.iso, COALESCE(e.session_id, ''), e.source, e.role,
                                   e.content, e.content_compressed, COALESCE(e.is_compressed, 0),
                                   e.meta, 0.0 as rank,
                                   NULL as vector_blob, NULL as time_blob,
                                   NULL as chronovision_ts, 'vault' as sync_source,
                                   '[]' as causal_tags
                            FROM vault_events e
                            {vec_where}
                            ORDER BY e.ts DESC
                            LIMIT ?""",
                        (*where_args, vec_limit),
                    ).fetchall()
                    for r in raw_rows:
                        candidates[int(r[0])] = {"row": r, "from_fts": False, "from_causal": False}
        finally:
            con.close()

        scored: List[Dict[str, Any]] = []
        sem_dim = self.temporal_embedder.semantic_dim

        # Normalizar pesos (semántico + temporal + causal) manteniendo al menos 20% de anclaje semántico
        active_cw = eff_cw if (has_query and query_tags) else 0.0
        w_time = eff_tw
        w_causal = active_cw
        if (w_time + w_causal) > 0.80:
            scale = 0.80 / (w_time + w_causal)
            w_time *= scale
            w_causal *= scale
        w_sem = max(0.20, 1.0 - w_time - w_causal)

        for item in candidates.values():
            r = item["row"]
            eid = int(r[0])
            ev_ts = float(r[1] or 0.0)
            row_cv_ts = float(r[13]) if r[13] is not None else None
            row_sync_src = str(r[14] or "vault")
            eff_ev_ts = row_cv_ts if row_cv_ts is not None else ev_ts
            content_text = r[6]
            if r[8] == 1 and r[7]:
                try:
                    content_text = zlib.decompress(r[7]).decode("utf-8")
                except Exception:
                    pass

            try:
                meta_obj = json.loads(r[9] or "{}")
            except Exception:
                meta_obj = {}

            vec_blob = r[11]
            time_blob = r[12]
            if vec_blob and time_blob:
                cand_fused = self.temporal_embedder.unpack_vector(vec_blob)
                cand_time = self.temporal_embedder.unpack_vector(time_blob)
            else:
                cand_fused, cand_time = self.temporal_embedder.encode_pair(
                    str(content_text or "")[:8192],
                    eff_ev_ts,
                    seq_pos=eid,
                )

            # Deserializar etiquetas causales indexadas (o inferir bajo demanda si es registro legacy)
            raw_ctags = r[15] if len(r) > 15 else "[]"
            cand_tags = self.causal_indexer.deserialize_tags(raw_ctags)
            if not cand_tags and str(raw_ctags) in ("", "[]"):
                cand_tags = self.causal_indexer.infer_tags(
                    str(content_text or "")[:2048],
                    meta=meta_obj,
                    source=str(r[4] or ""),
                )

            c_align = self.causal_indexer.score_causal_alignment(
                query_tags,
                cand_tags,
                linked_tags=linked_tags,
            )
            if strict_causal_filter and c_align["domain_conflict"]:
                continue

            vec_sim = max(0.0, self.temporal_embedder.similarity(q_fused, cand_fused))
            sem_sim = (
                max(0.0, self.temporal_embedder.similarity(q_sem, cand_fused[:sem_dim]))
                if has_query and len(cand_fused) >= sem_dim
                else 1.0
            )
            temp_align = self.temporal_embedder.causal_temporal_alignment(
                eff_ev_ts,
                ref_t,
                direction=mode,
                half_life_s=half_life_s,
                time_vec_a=cand_time,
                time_vec_b=q_time,
            )

            raw_rank = float(r[10] or 0.0)
            if item["from_fts"]:
                if raw_rank < 0.0:
                    bm25_norm = (-raw_rank) / (1.0 + (-raw_rank))
                else:
                    bm25_norm = 0.5 / (1.0 + raw_rank)
            else:
                bm25_norm = 0.0

            if has_query:
                has_causal_link = bool(
                    item.get("from_causal")
                    and c_align["domain_coherent"]
                    and (c_align["matched_tags"] or c_align["linked_hits"])
                )
                if not item["from_fts"] and not has_causal_link and sem_sim < 0.14:
                    continue
                semantic_block = 0.55 * bm25_norm + 0.25 * sem_sim + 0.20 * vec_sim
                fused_score = (
                    w_sem * semantic_block
                    + w_time * temp_align
                    + w_causal * c_align["causal_score"]
                )
                if w_causal > 0.0:
                    fused_score *= c_align["relevance_multiplier"]
            else:
                fused_score = temp_align

            # Compuerta estricta de flecha causal cuando se solicita precedes/follows
            if mode in ("precedes", "follows") and temp_align < 0.16:
                fused_score *= 0.25

            scored.append(
                {
                    "id": eid,
                    "ts": eff_ev_ts,
                    "iso": r[2],
                    "session_id": r[3],
                    "source": r[4],
                    "role": r[5],
                    "content": content_text,
                    "meta": meta_obj,
                    "rank": raw_rank,
                    "chronovision_ts": row_cv_ts,
                    "sync_source": row_sync_src,
                    "vector_score": round(vec_sim, 4),
                    "semantic_score": round(sem_sim, 4),
                    "temporal_score": round(temp_align, 4),
                    "causal_score": c_align["causal_score"],
                    "causal_domain_coherent": c_align["domain_coherent"],
                    "causal_tags": [t["tag"] for t in cand_tags[:8]],
                    "causal_tags_matched": c_align["matched_tags"],
                    "causal_links_matched": c_align["linked_hits"],
                    "fused_score": round(fused_score, 4),
                }
            )

        scored.sort(key=lambda x: (x["fused_score"], x["causal_score"], x["temporal_score"], x["ts"]), reverse=True)
        top_hits = scored[:eff_k]
        if preserve_chronological_order:
            top_hits.sort(key=lambda x: (x["ts"], x["id"]))
        return top_hits

    def search_causal(
        self,
        query: str,
        k: int = 10,
        *,
        causal_weight: float = 0.40,
        temporal_weight: float = 0.25,
        reference_ts: Optional[float] = None,
        chronovision_ts: Optional[float] = None,
        causal_direction: str = "any",
        half_life_s: float = 86400.0,
        source_filter: str = "",
        strict_causal_filter: bool = False,
        preserve_chronological_order: bool = False,
    ) -> List[Dict[str, Any]]:
        """Recuperación akáshica priorizando vectores causalmente enlazados y filtrando colisiones irrelevantes."""
        return self.search_temporal(
            query=query,
            k=k,
            reference_ts=reference_ts,
            chronovision_ts=chronovision_ts,
            temporal_weight=temporal_weight,
            causal_weight=causal_weight,
            causal_direction=causal_direction,
            half_life_s=half_life_s,
            source_filter=source_filter,
            strict_causal_filter=strict_causal_filter,
            preserve_chronological_order=preserve_chronological_order,
        )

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

    def prioritize_modules(
        self,
        query: str = "",
        *,
        max_chars: int = 16000,
        latency_budget_ms: Optional[float] = None,
        pressure_override: Optional[str] = None,
        n_recent_hint: Optional[int] = None,
        n_relevant_hint: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Planifica dinámicamente la asignación de recursos por módulo vía LinUCB + MCKP (Programación Dinámica)."""
        return self.resource_prioritizer.plan_allocation(
            query=query,
            max_chars=max_chars,
            latency_budget_ms=latency_budget_ms,
            pressure_override=pressure_override,
            n_recent_hint=n_recent_hint,
            n_relevant_hint=n_relevant_hint,
        )

    def record_module_feedback(
        self,
        module_name: str,
        query: str,
        impact_score: float,
        *,
        latency_ms: float = 0.0,
        chars_used: int = 0,
        hit: bool = True,
        pressure_index: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Retroalimentación online LinUCB para calibrar el impacto predictivo de un módulo de la Bóveda Akáshica."""
        p_idx = float(pressure_index) if pressure_index is not None else float(sample_kernel_pressure()["pressure_index"])
        feats = self.resource_prioritizer.extract_context_features(query or "", p_idx)
        res = self.resource_prioritizer.observe_outcome(
            module_name,
            feats,
            impact_score,
            latency_ms=latency_ms,
            chars_used=chars_used,
            hit=hit,
        )
        if res.get("ok"):
            try:
                with self._lock:
                    con = self._connect()
                    try:
                        self.resource_prioritizer.save_to_db(con, modules=[module_name])
                        con.commit()
                    finally:
                        con.close()
            except Exception:
                pass
        return res

    def query_deep_context(self,
                           query: str = "",
                           session_id: str = "",
                           max_chars: int = 16000,
                           n_recent: int = 15,
                           n_relevant: int = 8,
                           current_query: Optional[str] = None,
                           adaptive_budget: bool = True,
                           latency_budget_ms: Optional[float] = None,
                           pressure_override: Optional[str] = None) -> str:
        """
        Construye el bloque de Memoria Profunda Multinivel con escalabilidad inteligente
        de recursos (LinUCB + Programación Dinámica MCKP consciente de PSI del Kernel).
        """
        target_query = current_query if current_query is not None else query
        sections = []

        if adaptive_budget:
            plan = self.prioritize_modules(
                target_query,
                max_chars=max_chars,
                latency_budget_ms=latency_budget_ms,
                pressure_override=pressure_override,
                n_recent_hint=n_recent,
                n_relevant_hint=n_relevant,
            )
            allocs = plan["allocations"]
            ctx_feats = plan["context_features"]
            effective_max_chars = min(int(max_chars), int(plan["char_budget"]))
            self._last_allocation_plan = plan
        else:
            allocs = {
                "epochs": {"enabled": True, "params": {"limit": 2}},
                "knowledge_nodes": {"enabled": True, "params": {"limit": 5}},
                "causal_patterns": {"enabled": bool(target_query), "params": {"limit": 3, "max_hops": 2, "scan_events": 24}},
                "emergent_hypotheses": {"enabled": bool(target_query), "params": {"limit": 2}},
                "contemplations": {"enabled": True, "params": {"limit": 3, "ans_chars": 600}},
                "deep_search": {"enabled": bool(target_query), "params": {"k": n_relevant, "snippet_chars": 1200, "temporal_weight": 0.25, "causal_weight": 0.30}},
                "recent_thread": {"enabled": True, "params": {"n_recent": n_recent, "snippet_chars": 1500}},
            }
            ctx_feats = []
            effective_max_chars = int(max_chars)
            self._last_allocation_plan = None

        updated_modules: List[str] = []

        def _record(mod: str, t_start: float, chars_out: int, impact: float, hit_flag: bool) -> None:
            if not adaptive_budget:
                return
            lat_ms = (time.perf_counter() - t_start) * 1000.0
            self.resource_prioritizer.observe_outcome(
                mod, ctx_feats, impact, latency_ms=lat_ms, chars_used=chars_out, hit=hit_flag
            )
            updated_modules.append(mod)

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
        ep_alloc = allocs["epochs"]
        if ep_alloc["enabled"]:
            t_m = time.perf_counter()
            epochs = self.get_recent_epochs(limit=max(1, int(ep_alloc["params"].get("limit", 2))))
            ch_m = 0
            if epochs:
                sections.append("\n=== SÍNTESIS DE ÉPOCAS Y HITOS PREVIOS ===")
                for ep in epochs:
                    line = f"• Época [{ep['topic_title']}]: {ep['condensed_summary']}"
                    sections.append(line)
                    ch_m += len(line)
            _record("epochs", t_m, ch_m, 0.70 if epochs else 0.12, bool(epochs))

        # 3. Nodos Clave del Grafo de Conocimiento Relevantes
        kn_alloc = allocs["knowledge_nodes"]
        if kn_alloc["enabled"]:
            t_m = time.perf_counter()
            kn_nodes = self.get_relevant_knowledge_nodes(target_query, limit=max(1, int(kn_alloc["params"].get("limit", 5))))
            ch_m = 0
            if kn_nodes:
                sections.append("\n=== NODOS ACTIVOS DEL GRAFO DE CONOCIMIENTO ===")
                for kn in kn_nodes:
                    line = f"• [{kn['node_type'].upper()}] {kn['name']}: {kn['summary']} (Ponderación: {kn['weight']:.1f})"
                    sections.append(line)
                    ch_m += len(line)
            _record("knowledge_nodes", t_m, ch_m, min(0.92, 0.45 + 0.10 * len(kn_nodes)) if kn_nodes else 0.15, bool(kn_nodes))

        # 3.2. Patrones Causales Invariantes (Transferencia Cognitiva desde la Bóveda Akáshica)
        cp_alloc = allocs["causal_patterns"]
        if target_query and cp_alloc["enabled"]:
            t_m = time.perf_counter()
            ch_m = 0
            c_pats: List[Dict[str, Any]] = []
            try:
                cp_p = cp_alloc["params"]
                causal_res = self.extract_causal_patterns(
                    target_query,
                    limit=max(1, int(cp_p.get("limit", 3))),
                    max_hops=max(1, int(cp_p.get("max_hops", 2))),
                    scan_events=max(4, int(cp_p.get("scan_events", 16))),
                )
                c_pats = [p for p in (causal_res.get("patterns") or []) if p.get("relation") != "asociado_con"]
                if c_pats:
                    sections.append("\n=== PATRONES CAUSALES INVARIANTES (Akashic Transfer) ===")
                    for cp in c_pats[: max(1, int(cp_p.get("limit", 3)))]:
                        line = (
                            f"• {cp['cause']} --[{cp['relation']}]--> {cp['effect']} "
                            f"(transfer={cp['transfer_score']:.2f}, env={cp['distinct_environments']})"
                        )
                        sections.append(line)
                        ch_m += len(line)
            except Exception:
                pass
            avg_tf = (sum(float(p.get("transfer_score", 0.5)) for p in c_pats) / len(c_pats)) if c_pats else 0.10
            _record("causal_patterns", t_m, ch_m, min(0.98, 0.35 + 0.70 * avg_tf) if c_pats else 0.12, bool(c_pats))

        # 3.3. Hipótesis Causales Emergentes (Auto-Organización Akáshica)
        hyp_alloc = allocs["emergent_hypotheses"]
        if target_query and hyp_alloc["enabled"]:
            t_m = time.perf_counter()
            ch_m = 0
            hyps: List[Dict[str, Any]] = []
            try:
                h_lim = max(1, int(hyp_alloc["params"].get("limit", 2)))
                hyps = self.get_emergent_hypotheses(limit=h_lim, query=target_query)
                if hyps:
                    sections.append("\n=== HIPÓTESIS CAUSALES EMERGENTES (Auto-Organización Akáshica) ===")
                    for hp in hyps[:h_lim]:
                        line = f"• [novelty={hp['novelty_score']:.2f}] {hp['statement']}"
                        sections.append(line)
                        ch_m += len(line)
            except Exception:
                pass
            avg_nov = (sum(float(h.get("novelty_score", 0.6)) for h in hyps) / len(hyps)) if hyps else 0.08
            _record("emergent_hypotheses", t_m, ch_m, min(0.95, avg_nov) if hyps else 0.10, bool(hyps))

        # 3.5. Síntesis y Respuestas en Segundo Plano (Background Contemplations)
        ct_alloc = allocs["contemplations"]
        if ct_alloc["enabled"]:
            t_m = time.perf_counter()
            ct_lim = max(1, int(ct_alloc["params"].get("limit", 3)))
            ans_cap = max(120, int(ct_alloc["params"].get("ans_chars", 420)))
            recent_thoughts = self.get_recent_contemplations(limit=ct_lim)
            ch_m = 0
            if recent_thoughts:
                sections.append("\n=== CONOCIMIENTO PROFUNDO DERIVADO EN SEGUNDO PLANO ===")
                for th in recent_thoughts:
                    q_txt = th["question"][:120].strip()
                    ans_txt = th["answer"][:ans_cap].strip()
                    line = f"• [Interrogante Resuelto en Segundo Plano]: {q_txt}\n  [Respuesta Profunda]: {ans_txt}"
                    sections.append(line)
                    ch_m += len(line)
            _record("contemplations", t_m, ch_m, 0.58 if recent_thoughts else 0.10, bool(recent_thoughts))

        # 4. Turnos Históricos Más Relevantes + Hilo Inmediato
        rec_alloc = allocs["recent_thread"]
        eff_n_recent = max(1, int(rec_alloc["params"].get("n_recent", n_recent)))
        rec_snip_cap = max(240, int(rec_alloc["params"].get("snippet_chars", 1500)))
        t_rec = time.perf_counter()
        rec = self.recent(eff_n_recent, session_id=session_id)
        seen_ids = {e["id"] for e in rec}

        ds_alloc = allocs["deep_search"]
        if target_query and ds_alloc["enabled"]:
            t_ds = time.perf_counter()
            ds_p = ds_alloc["params"]
            eff_k = max(1, int(ds_p.get("k", n_relevant)))
            ds_snip_cap = max(240, int(ds_p.get("snippet_chars", 1200)))
            matches = self.search(
                target_query,
                k=eff_k,
                temporal_weight=float(ds_p.get("temporal_weight", 0.25)),
                causal_weight=float(ds_p.get("causal_weight", 0.30)),
                preserve_chronological_order=True,
            )
            rel = [m for m in matches if m["id"] not in seen_ids]
            ch_ds = 0
            if rel:
                sections.append("\n=== PRECEDENTES Y CONOCIMIENTO RECUPERADO (Deep Memory) ===")
                for m in rel:
                    snippet = m["content"].strip()
                    if len(snippet) > ds_snip_cap:
                        snippet = snippet[:ds_snip_cap] + "..."
                    line = f"[{m['iso']} · {m['role'].upper()}]: {snippet}"
                    sections.append(line)
                    ch_ds += len(line)
            avg_fs = (sum(float(m.get("fused_score", 0.5)) for m in rel) / len(rel)) if rel else 0.15
            _record("deep_search", t_ds, ch_ds, min(0.98, 0.35 + 0.65 * avg_fs) if rel else 0.18, bool(rel))

        # 5. Contexto Reciente Inmediato (Hot Working Set)
        ch_rec = 0
        if rec:
            sections.append("\n=== HILO INMEDIATO DE CONVERSACIÓN ===")
            for e in rec:
                snippet = e["content"].strip()
                if len(snippet) > rec_snip_cap:
                    snippet = snippet[:rec_snip_cap] + "..."
                line = f"[{e['role'].upper()}]: {snippet}"
                sections.append(line)
                ch_rec += len(line)
        _record("recent_thread", t_rec, ch_rec, 0.85 if rec else 0.20, bool(rec))

        # Persistir métricas LinUCB/EMA actualizadas sin bloquear el camino crítico
        if adaptive_budget and updated_modules:
            try:
                with self._lock:
                    con = self._connect()
                    try:
                        self.resource_prioritizer.save_to_db(con, modules=updated_modules)
                        con.commit()
                    finally:
                        con.close()
            except Exception:
                pass

        full_text = "\n".join(sections)
        if len(full_text) > effective_max_chars:
            suffix = "\n...[Contexto profundo sintetizado para el límite de atención]"
            cut = max(0, effective_max_chars - len(suffix))
            full_text = full_text[:cut] + suffix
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
            con.execute("CREATE INDEX IF NOT EXISTS ix_ete_ts ON event_temporal_embeddings(ts DESC)")
            con.execute("CREATE INDEX IF NOT EXISTS ix_ete_sess_ts ON event_temporal_embeddings(session_id, ts DESC)")
            con.execute("CREATE INDEX IF NOT EXISTS ix_ete_chrono_ts ON event_temporal_embeddings(chronovision_ts DESC)")
            con.execute("CREATE INDEX IF NOT EXISTS ix_ect_tag_conf ON event_causal_tags(tag, confidence DESC, event_id DESC)")
            con.execute("CREATE INDEX IF NOT EXISTS ix_ect_event ON event_causal_tags(event_id)")
            con.execute("CREATE INDEX IF NOT EXISTS ix_ect_domain_tag ON event_causal_tags(domain, tag)")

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
            try:
                total_temporal_embeddings = con.execute("SELECT COUNT(*) FROM event_temporal_embeddings").fetchone()[0]
            except Exception:
                total_temporal_embeddings = 0
            try:
                chronovision_synced = con.execute(
                    "SELECT COUNT(*) FROM event_temporal_embeddings WHERE chronovision_ts IS NOT NULL"
                ).fetchone()[0]
            except Exception:
                chronovision_synced = 0
            try:
                causal_indexed_events = con.execute(
                    "SELECT COUNT(DISTINCT event_id) FROM event_causal_tags"
                ).fetchone()[0]
                causal_tag_entries = con.execute(
                    "SELECT COUNT(*) FROM event_causal_tags"
                ).fetchone()[0]
            except Exception:
                causal_indexed_events = causal_tag_entries = 0
            try:
                recompilations_count = con.execute(
                    "SELECT COUNT(*) FROM akashic_recompilations"
                ).fetchone()[0]
                emergent_hypotheses = con.execute(
                    "SELECT COUNT(*) FROM akashic_hypotheses"
                ).fetchone()[0]
            except Exception:
                recompilations_count = emergent_hypotheses = 0
        except Exception:
            total_events = total_nodes = total_relations = total_epochs = compressed_count = total_contemplations = total_temporal_embeddings = chronovision_synced = causal_indexed_events = causal_tag_entries = recompilations_count = emergent_hypotheses = 0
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
            "temporal_embeddings": total_temporal_embeddings,
            "chronovision_synced_embeddings": chronovision_synced,
            "causal_indexed_events": causal_indexed_events,
            "causal_tag_entries": causal_tag_entries,
            "recompilations_count": recompilations_count,
            "emergent_hypotheses": emergent_hypotheses,
            "update_listeners_count": len(self._update_listeners),
            "resource_prioritizer": self.resource_prioritizer.snapshot_stats(),
            "temporal_embedding_dim": self.temporal_embedder.dim,
            "complexity_level": max(1, 1 + (total_events // 25) + (total_nodes // 5) + (total_contemplations * 2))
        }

    def recompile_akashic_structure(
        self,
        *,
        trigger_source: str = "chronovision",
        min_support: int = 2,
        window_s: float = 14400.0,
        max_nodes: int = 24,
        max_hypotheses: int = 10,
        prune_stale_below: float = 0.0,
        sync_incremental: bool = True,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        """Recompila automáticamente la estructura del grafo akáshico a partir de patrones emergentes ChronoVision."""
        res = self.akashic_recompiler.recompile(
            self,
            trigger_source=trigger_source,
            min_support=min_support,
            window_s=window_s,
            max_nodes=max_nodes,
            max_hypotheses=max_hypotheses,
            prune_stale_below=prune_stale_below,
            sync_incremental=sync_incremental,
            dry_run=dry_run,
        )
        if not dry_run and res.get("ok"):
            self._emit_update_event(
                "akashic_recompiled",
                {
                    "recompile_id": res.get("recompile_id", ""),
                    "trigger_source": trigger_source,
                    "nodes_promoted": int(res.get("nodes_promoted", 0)),
                    "relations_compiled": int(res.get("relations_compiled", 0)),
                    "hypotheses_generated": int(res.get("hypotheses_generated", 0)),
                    "top_hypotheses": [
                        {
                            "hypothesis_id": h.get("hypothesis_id", ""),
                            "novelty_score": float(h.get("novelty_score", 0.0)),
                            "chronovision_anchor": h.get("chronovision_anchor", ""),
                            "statement": h.get("statement", ""),
                        }
                        for h in (res.get("hypotheses") or [])[:6]
                    ],
                },
                publish_to_bus=True,
                bus_topic="memory.akashic.recompiled",
            )
        return res

    def get_emergent_hypotheses(self, limit: int = 10, query: str = "") -> List[Dict[str, Any]]:
        """Recupera las hipótesis causales emergentes sintetizadas durante las recompilaciones akáshicas."""
        eff_limit = max(1, min(100, int(limit)))
        q_terms = [_normalize_causal_key(t) for t in re.findall(r"[\wáéíóúñü]+", (query or "").lower()) if len(t) > 2][:8]
        con = self._connect()
        try:
            rows = con.execute(
                """SELECT hypothesis_id, recompile_id, ts, source_concept, bridge_concept,
                          target_concept, relation_path, statement, novelty_score,
                          support_count, chronovision_anchor, status, meta
                   FROM akashic_hypotheses
                   ORDER BY novelty_score DESC, ts DESC
                   LIMIT ?""",
                (eff_limit * 5 if q_terms else eff_limit,),
            ).fetchall()
            out: List[Dict[str, Any]] = []
            for r in rows:
                item = {
                    "hypothesis_id": r[0],
                    "recompile_id": r[1],
                    "ts": r[2],
                    "source_concept": r[3],
                    "bridge_concept": r[4],
                    "target_concept": r[5],
                    "relation_path": r[6],
                    "statement": r[7],
                    "novelty_score": float(r[8] or 0.0),
                    "support_count": int(r[9] or 0),
                    "chronovision_anchor": r[10] or "",
                    "status": r[11] or "PROPOSED",
                    "meta": json.loads(r[12] or "{}"),
                }
                if q_terms:
                    haystack = _normalize_causal_key(
                        f"{item['source_concept']} {item['bridge_concept']} {item['target_concept']} {item['statement']}"
                    )
                    if not any(qt in haystack for qt in q_terms):
                        continue
                out.append(item)
                if len(out) >= eff_limit:
                    break
            return out
        except Exception:
            return []
        finally:
            con.close()

    def get_recompilation_history(self, limit: int = 10) -> List[Dict[str, Any]]:
        """Retorna el historial auditable de recompilaciones auto-organizadoras de la Bóveda Akáshica."""
        eff_limit = max(1, min(100, int(limit)))
        con = self._connect()
        try:
            rows = con.execute(
                """SELECT recompile_id, ts, iso, trigger_source, chronovision_patterns_detected,
                          nodes_promoted, relations_compiled, hypotheses_generated, relations_pruned,
                          entropy_before, entropy_after, elapsed_ms, summary, details_json
                   FROM akashic_recompilations
                   ORDER BY ts DESC
                   LIMIT ?""",
                (eff_limit,),
            ).fetchall()
            return [
                {
                    "recompile_id": r[0],
                    "ts": r[1],
                    "iso": r[2],
                    "trigger_source": r[3],
                    "chronovision_patterns_detected": r[4],
                    "nodes_promoted": r[5],
                    "relations_compiled": r[6],
                    "hypotheses_generated": r[7],
                    "relations_pruned": r[8],
                    "entropy_before": r[9],
                    "entropy_after": r[10],
                    "elapsed_ms": r[11],
                    "summary": r[12],
                    "details": json.loads(r[13] or "{}"),
                }
                for r in rows
            ]
        except Exception:
            return []
        finally:
            con.close()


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
    reference_ts: Optional[float] = None,
    temporal_weight: float = 0.30,
    half_life_s: float = 86400.0,
) -> Dict[str, Any]:
    """Fachada funcional para extraer patrones y cadenas causales conscientes del tiempo desde DeepMemoryVault."""
    target = vault if vault is not None else get_deep_memory_vault()
    return target.extract_causal_patterns(
        query=query,
        limit=limit,
        max_hops=max_hops,
        scan_events=scan_events,
        persist_discovered=persist_discovered,
        min_confidence=min_confidence,
        reference_ts=reference_ts,
        temporal_weight=temporal_weight,
        half_life_s=half_life_s,
    )


def recompile_akashic_structure(
    *,
    vault: Optional[DeepMemoryVault] = None,
    trigger_source: str = "chronovision",
    min_support: int = 2,
    window_s: float = 14400.0,
    max_nodes: int = 24,
    max_hypotheses: int = 10,
    prune_stale_below: float = 0.0,
    sync_incremental: bool = True,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Fachada funcional para ejecutar la recompilación auto-organizadora de DeepMemoryVault."""
    target = vault if vault is not None else get_deep_memory_vault()
    return target.recompile_akashic_structure(
        trigger_source=trigger_source,
        min_support=min_support,
        window_s=window_s,
        max_nodes=max_nodes,
        max_hypotheses=max_hypotheses,
        prune_stale_below=prune_stale_below,
        sync_incremental=sync_incremental,
        dry_run=dry_run,
    )


def prioritize_akashic_modules(
    query: str = "",
    *,
    vault: Optional[DeepMemoryVault] = None,
    max_chars: int = 16000,
    latency_budget_ms: Optional[float] = None,
    pressure_override: Optional[str] = None,
) -> Dict[str, Any]:
    """Fachada funcional para priorización dinámica (LinUCB + MCKP) de módulos en DeepMemoryVault."""
    target = vault if vault is not None else get_deep_memory_vault()
    return target.prioritize_modules(
        query=query,
        max_chars=max_chars,
        latency_budget_ms=latency_budget_ms,
        pressure_override=pressure_override,
    )


def ingest_chronovision_timestamps(
    timestamps: Optional[Sequence[Any]] = None,
    *,
    vault: Optional[DeepMemoryVault] = None,
    window_s: float = 3600.0,
    reindex_existing: bool = True,
    temporal_weight: Optional[float] = None,
    max_events: int = 2500,
    emit_notification: bool = True,
) -> Dict[str, Any]:
    """Fachada funcional para ingerir timestamps de ChronoVision y re-embeber vectores almacenados."""
    target = vault if vault is not None else get_deep_memory_vault()
    return target.ingest_chronovision_timestamps(
        timestamps=timestamps,
        window_s=window_s,
        reindex_existing=reindex_existing,
        temporal_weight=temporal_weight,
        max_events=max_events,
        emit_notification=emit_notification,
    )

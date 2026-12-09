import os
import shutil
import tempfile
import pytest
from starlette.testclient import TestClient

from core.deep_memory_vault import DeepMemoryVault
import gia_memory
from server.api import app

from core.security import get_authorized_tokens

_tok = next(iter(get_authorized_tokens()), "test_fallback_tok")
AUTH_HEADERS = {"X-API-Key": _tok}


@pytest.fixture
def temp_vault():
    temp_dir = tempfile.mkdtemp(prefix="test_vault_")
    vault = DeepMemoryVault(vault_dir=temp_dir, max_vault_gb=0.05)  # 50 MB
    yield vault
    shutil.rmtree(temp_dir, ignore_errors=True)


def test_vault_ingestion_and_zero_truncation(temp_vault):
    # Ingest a large payload (>35,000 chars) that would previously be truncated
    large_user_msg = "SISTEMA_COGNITIVO_AVANZADO_" + ("A" * 35000)
    evt_id = temp_vault.ingest(
        role="user",
        content=large_user_msg,
        meta={"source": "test_suite", "complexity": "hyper_omega"},
        direction="present"
    )
    assert evt_id > 0

    recent_events = temp_vault.recent(k=5)
    assert len(recent_events) >= 1
    stored = recent_events[0]
    assert stored["role"] == "user"
    assert len(stored["content"]) == len(large_user_msg)
    assert stored["content"] == large_user_msg
    assert stored["is_compressed"] == 1


def test_fts5_bm25_search(temp_vault):
    temp_vault.ingest("user", "Explicación de la arquitectura sintrópica del geón causal v26.4", meta={})
    temp_vault.ingest("assistant", "El geón causal sincroniza la sintropía temporal con el operador cuántico.", meta={})
    temp_vault.ingest("user", "Receta para hacer pan de chocolate.", meta={})

    results = temp_vault.search("sintrópica geón", k=5)
    assert len(results) >= 1
    found_contents = [r["content"] for r in results]
    assert any("arquitectura sintrópica" in c for c in found_contents)
    # Ensure unrelated event is not top match
    assert "Receta para hacer pan de chocolate." not in found_contents[:1]


def test_knowledge_graph_extraction(temp_vault):
    complex_text = "La entidad GIA y el Arquitecto coordinan la arquitectura sintrópica mediante el puente cuántico."
    temp_vault.ingest("user", complex_text, meta={"extract_graph": True})

    nodes = temp_vault.get_knowledge_nodes(limit=20)
    assert len(nodes) > 0
    node_names = [n["name"] for n in nodes]
    assert any(name in node_names for name in ["GIA", "ARQUITECTO", "SISTEMA", "GEÓN"])


def test_epoch_consolidation(temp_vault):
    for i in range(15):
        temp_vault.ingest("user", f"Consulta técnica de ontología recursiva paso {i}", meta={})
        temp_vault.ingest("assistant", f"Formulación matemática del paso {i} para el hipergrafo akáshico.", meta={})

    epoch_res = temp_vault.consolidate_epoch(title="Época de Ontología Recursiva")
    assert epoch_res["ok"] is True
    assert epoch_res["consolidated_events"] == 30

    epochs = temp_vault.get_epochs(limit=5)
    assert len(epochs) >= 1
    assert epochs[0]["title"] == "Época de Ontología Recursiva"
    assert "ontología recursiva" in epochs[0]["summary"].lower()


def test_query_deep_context_and_progressive_complexity(temp_vault):
    temp_vault.ingest("user", "Configuración de redes de tensores neuronales en 18 GB de RAM.", meta={})
    temp_vault.ingest("assistant", "Respuesta exhaustiva sobre optimización de tensores y mlock en memoria física.", meta={})

    ctx_block = temp_vault.query_deep_context(
        current_query="tensores neuronales y memoria RAM",
        max_chars=8000
    )
    assert "BÓVEDA DE MEMORIA PROFUNDA Y GRAFO AKÁSHICO" in ctx_block
    assert "DIRECTIVA DE COMPLEJIDAD COGNITIVA ESCALONADA" in ctx_block
    assert "HILO INMEDIATO DE CONVERSACIÓN" in ctx_block
    assert len(ctx_block) <= 8000

    # Verificar que precedentes profundos se extraen cuando están fuera del hilo inmediato
    for i in range(5):
        temp_vault.ingest("user", f"Conversación intermedia número {i}", meta={})
    ctx_block_deep = temp_vault.query_deep_context(
        current_query="tensores neuronales y memoria RAM",
        n_recent=2,
        n_relevant=5
    )
    assert "PRECEDENTES Y CONOCIMIENTO RECUPERADO" in ctx_block_deep


def test_vault_telemetry(temp_vault):
    telem = temp_vault.get_vault_telemetry()
    assert "vault_dir" in telem
    assert telem["max_capacity_gb"] == pytest.approx(0.1, abs=0.1)
    assert "total_events" in telem
    assert "vault_usage_pct" in telem
    assert "complexity_level" in telem


def test_gia_memory_integration():
    # Test that gia_memory.log correctly interacts with vault without throwing
    res = gia_memory.log("pytest_suite", "user", "Test integration zero-truncation payload " * 50)
    assert res > 0

    ctx = gia_memory.context_block("Test integration query")
    assert isinstance(ctx, str)
    assert len(ctx) > 0

    stats = gia_memory.stats()
    assert "vault_250gb" in stats
    assert stats["vault_250gb"]["max_capacity_gb"] == 250.0


def test_fastapi_endpoints():
    client = TestClient(app)

    # 1. Vault Status
    resp = client.get("/api/memory/vault_status", headers=AUTH_HEADERS)
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert "total_events" in data
    assert data["max_capacity_gb"] == 250.0

    # 2. Deep Search
    resp = client.get("/api/memory/deep_search?q=sistema&k=5", headers=AUTH_HEADERS)
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert "results" in data

    # 3. Consolidate Epoch
    resp = client.post("/api/memory/consolidate", json={"title": "Test Suite Consolidation"}, headers=AUTH_HEADERS)
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True


def test_temporal_embedding_math_and_causal_alignment():
    """Regresión COEV-20261206-061950: propiedades Bochner/Time2Vec y asimetría causal de TemporalEmbedding."""
    import math
    from core.deep_memory_vault import TemporalEmbedding

    emb = TemporalEmbedding(semantic_dim=48, temporal_dim=16)
    t0 = REDACTED_PHONE.0
    v_t0 = emb.encode_timestamp(t0, seq_pos=1)
    v_near = emb.encode_timestamp(t0 + 120.0, seq_pos=2)
    v_far = emb.encode_timestamp(t0 + 86400.0 * 14, seq_pos=3)

    assert len(v_t0) == 16
    assert math.isclose(sum(x * x for x in v_t0), 1.0, rel_tol=1e-5)
    # Proximidad multi-escala: 2 minutos debe ser más cercano que 14 días
    assert emb.similarity(v_t0, v_near) > emb.similarity(v_t0, v_far)

    # Serialización float32 compacta round-trip
    fused = emb.encode("saturación swap cgroup oomd", t0, seq_pos=10)
    assert len(fused) == 64
    packed = emb.pack_vector(fused)
    assert len(packed) == 64 * 4
    unpacked = emb.unpack_vector(packed)
    assert len(unpacked) == 64
    assert emb.similarity(fused, unpacked) > 0.9999

    # Asimetría causal (flecha del tiempo): una causa previa supera a un evento posterior anticausal
    prior_score = emb.causal_temporal_alignment(t0 - 300.0, t0, direction="precedes", half_life_s=3600.0)
    future_score = emb.causal_temporal_alignment(t0 + 300.0, t0, direction="precedes", half_life_s=3600.0)
    assert prior_score > 0.70
    assert future_score < 0.16
    assert prior_score > future_score * 4.0

    # Espejo para efectos posteriores (direction="follows")
    follow_score = emb.causal_temporal_alignment(t0 + 300.0, t0, direction="follows", half_life_s=3600.0)
    anti_follow_score = emb.causal_temporal_alignment(t0 - 300.0, t0, direction="follows", half_life_s=3600.0)
    assert follow_score > 0.70
    assert anti_follow_score < 0.16


def test_temporal_vector_indexing_causal_retrieval_and_order_preservation(temp_vault):
    """Regresión COEV-20261206-061950: indexación automática, backfill, búsqueda causal y coherencia temporal en cadenas."""
    import sqlite3

    base_ts = REDACTED_PHONE.0
    # Secuencia causal larga: t1 (antiguo, 10 días antes) -> t2 (causa reciente) -> t3 (efecto) -> t4 (futuro post-incidente)
    id_old = temp_vault.ingest(
        "system",
        "assistant",
        "Incidente antiguo de latencia en cola ollama_voice resuelto por reinicio manual.",
        session_id="s_old",
        ts=base_ts - 86400.0 * 10,
    )
    id_cause = temp_vault.ingest(
        "system",
        "assistant",
        "Presión swap elevada provoca latencia en cola ollama_voice bajo cgroup v2.",
        session_id="s_curr",
        ts=base_ts + 100.0,
    )
    id_effect = temp_vault.ingest(
        "system",
        "assistant",
        "Latencia en cola ollama_voice dispara timeout de síntesis vocal en tiempo real.",
        session_id="s_curr",
        ts=base_ts + 250.0,
    )
    id_future = temp_vault.ingest(
        "system",
        "assistant",
        "Informe posterior a la mitigación sobre latencia en cola ollama_voice ya estabilizada.",
        session_id="s_post",
        ts=base_ts + 900.0,
    )

    # 1) Todos los eventos quedaron indexados automáticamente en event_temporal_embeddings
    telem = temp_vault.get_vault_telemetry()
    assert telem["temporal_embeddings"] == 4
    assert telem["temporal_embedding_dim"] == 64

    # 2) Probar backfill_temporal_embeddings tras borrar un registro de índice
    with sqlite3.connect(temp_vault.db_path) as con:
        con.execute("DELETE FROM event_temporal_embeddings WHERE event_id = ?", (id_old,))
        con.commit()
    bf = temp_vault.backfill_temporal_embeddings(limit=50)
    assert bf["ok"] is True
    assert bf["indexed"] == 1
    assert bf["remaining"] == 0

    # 3) Búsqueda temporal con direction="precedes" respecto a t=base_ts+300:
    #    debe priorizar causa/efecto recientes anteriores al punto de referencia sobre el evento futuro y el de hace 10 días
    hits_pre = temp_vault.search_temporal(
        "latencia cola ollama_voice",
        k=4,
        reference_ts=base_ts + 300.0,
        temporal_weight=0.45,
        causal_direction="precedes",
        half_life_s=3600.0,
    )
    assert len(hits_pre) >= 3
    top2_ids = {h["id"] for h in hits_pre[:2]}
    assert {id_cause, id_effect} == top2_ids
    # El evento futuro (t+900 > t+300) debe quedar penalizado al final por violar flecha causal
    assert hits_pre[-1]["id"] == id_future
    assert hits_pre[-1]["temporal_score"] < 0.16

    # 4) preserve_chronological_order=True conserva el orden exacto de los eventos recuperados
    hits_chrono = temp_vault.search_temporal(
        "latencia cola ollama_voice",
        k=3,
        reference_ts=base_ts + 300.0,
        temporal_weight=0.45,
        causal_direction="precedes",
        half_life_s=3600.0,
        preserve_chronological_order=True,
    )
    ts_list = [h["ts"] for h in hits_chrono]
    assert ts_list == sorted(ts_list)

    # 5) extract_causal_patterns preserva coherencia cronológica en cadena multi-salto (t_cause < t_effect)
    res = temp_vault.extract_causal_patterns(
        "latencia ollama_voice",
        limit=10,
        max_hops=2,
        reference_ts=base_ts + 350.0,
    )
    assert res["ok"] is True
    assert res["temporal_embedding_enabled"] is True
    assert res["temporal_order_preserved"] is True
    assert res["chains_count"] >= 1
    chain = res["causal_chains"][0]
    assert chain["temporal_coherent"] is True
    assert chain["temporal_span_s"] >= 100.0

    # 6) Cadena con inversión cronológica (efecto anterior a su supuesta causa) debe marcarse temporal_coherent=False
    temp_vault.ingest(
        "system",
        "assistant",
        "Degradación térmica severa provoca throttling gpu sostenido.",
        session_id="s_rev",
        ts=base_ts + 5000.0,
    )
    temp_vault.ingest(
        "system",
        "assistant",
        "Throttling gpu sostenido dispara caída de tokens por segundo.",
        session_id="s_rev",
        ts=base_ts + 4200.0,  # 800s ANTES de la causa => inversión anticausal
    )
    res_rev = temp_vault.extract_causal_patterns(
        "throttling gpu",
        limit=10,
        max_hops=2,
        reference_ts=base_ts + 5100.0,
    )
    assert res_rev["chains_count"] >= 1
    rev_chain = res_rev["causal_chains"][0]
    assert rev_chain["temporal_coherent"] is False
    assert rev_chain["temporal_span_s"] < 0.0


def test_chronovision_timestamp_preprocessing_and_artifact_sync(temp_vault, tmp_path):
    """Regresión COEV-20261207-6980C3: inyección previa de timestamps ChronoVision en embeddings y sincronización causal."""
    import sqlite3
    from core.deep_memory_vault import (
        ChronoVisionTimestampPreprocessor,
        preprocess_chronovision_embedding_input,
    )
    from core.chronovision_engine import ChronoVisionEngine, ChronoVisionResult

    # 1) Preprocesador extrae timestamps ChronoVision desde nombre de artefacto y los inyecta al vector ANTES de indexar
    t_early = REDACTED_PHONE.0
    t_mid = REDACTED_PHONE.0
    t_late = REDACTED_PHONE.0

    pre_a = preprocess_chronovision_embedding_input(
        "Renderizado del atractor caótico chronovideo_lorenz_1796610000.mp4 completado.",
        source="chronovision",
        seq_pos=1,
    )
    assert pre_a["is_chronovision_synced"] is True
    assert pre_a["chronovision_ts"] == pytest.approx(t_early)
    assert pre_a["chronovision_topic"] == "lorenz"
    assert pre_a["sync_origin"] == "artifact_filename"
    assert pre_a["sync_source"] == "chronovision"
    assert len(pre_a["fused_vector"]) == 64
    assert len(pre_a["vector_blob"]) == 64 * 4

    # 2) Ingesta con artefacto embebido en contenido (sin pasar ts explícito) adopta chronovision_ts en evento y embedding
    eid_meta = temp_vault.ingest(
        source="chronovision",
        role="system",
        content="Análisis de métrica relativista chronovideo_alcubierre_1796620000.mp4 listo.",
        session_id="cv_test",
    )
    assert eid_meta > 0
    with sqlite3.connect(temp_vault.db_path) as con:
        row_e = con.execute(
            "SELECT ts, chronovision_ts, sync_source FROM event_temporal_embeddings WHERE event_id = ?",
            (eid_meta,),
        ).fetchone()
    assert row_e is not None
    assert row_e[0] == pytest.approx(t_mid)
    assert row_e[1] == pytest.approx(t_mid)
    assert row_e[2] == "chronovision"

    # 3) Sincronización idempotente en orden cronológico estricto desde un directorio de artefactos ChronoVision
    cv_dir = tmp_path / "cv_videos"
    cv_dir.mkdir()
    # Crear archivos deliberadamente fuera de orden lexicográfico
    (cv_dir / f"chronovideo_metatron_{int(t_late)}.mp4").write_bytes(b"fake_mp4_late")
    (cv_dir / f"chronovideo_lorenz_{int(t_early)}.mp4").write_bytes(b"fake_mp4_early")
    (cv_dir / f"chronovideo_quantum_tunneling_{int(t_mid)}.mp4").write_bytes(b"fake_mp4_mid")

    sync1 = temp_vault.sync_chronovision_artifacts(artifacts_dir=cv_dir)
    assert sync1["ok"] is True
    assert sync1["scanned"] == 3
    assert sync1["synced"] == 3
    assert sync1["already_synced"] == 0
    assert sync1["ts_min"] == pytest.approx(t_early)
    assert sync1["ts_max"] == pytest.approx(t_late)

    # Re-ejecutar sincronización debe ser 100% idempotente (0 duplicados)
    sync2 = temp_vault.sync_chronovision_artifacts(artifacts_dir=cv_dir)
    assert sync2["synced"] == 0
    assert sync2["already_synced"] == 3

    # 4) Hook directo ChronoVisionEngine.sync_to_deep_memory() sobre un ChronoVisionResult con created_ts
    engine = ChronoVisionEngine()
    res_obj = ChronoVisionResult(
        ok=True,
        media_type="animation",
        title="Reloj Temporal de Línea Cero",
        description="Simulación causal del flujo temporal de TARDIS.",
        telegram_caption="Reloj Temporal",
        file_path=cv_dir / f"chronovideo_reloj_{int(t_late + 600)}.mp4",
        created_ts=t_late + 600.0,
        meta={"chronovision_ts": t_late + 600.0, "chronovision_topic": "reloj"},
    )
    sync_live = engine.sync_to_deep_memory(res_obj, vault=temp_vault)
    assert sync_live["ok"] is True
    assert sync_live["chronovision_ts"] == pytest.approx(t_late + 600.0)

    # 5) Búsqueda temporal sincronizada con `chronovision_ts` preserva orden causal y filtra fuente
    hits = temp_vault.search_temporal(
        "chronovision lorenz metatron reloj",
        k=5,
        chronovision_ts=t_late + 1000.0,
        temporal_weight=0.40,
        causal_direction="precedes",
        source_filter="chronovision",
        preserve_chronological_order=True,
    )
    assert len(hits) >= 4
    assert all(h["sync_source"] == "chronovision" for h in hits)
    assert all(h["chronovision_ts"] is not None for h in hits)
    assert [h["ts"] for h in hits] == sorted(h["ts"] for h in hits)

    telem = temp_vault.get_vault_telemetry()
    assert telem["chronovision_synced_embeddings"] >= 5


def test_causal_indexing_tagging_and_irrelevant_hit_reduction(temp_vault):
    """Regresión COEV-20261207-BAE645: etiquetado causal de vectores, índice invertido y reducción >=30% de ruido."""
    import sqlite3
    from core.deep_memory_vault import CausalIndexer, infer_causal_tags
    from core.chronovision_engine import ChronoVisionEngine

    # 1) Capa de inferencia causal de ChronoVision
    cv_ctx = ChronoVisionEngine.infer_causal_context("lorenz", description="Ruptura de la reversibilidad temporal")
    cv_tag_names = {t["tag"] for t in cv_ctx}
    assert "cv:lorenz" in cv_tag_names
    assert "mech:chaos_divergence" in cv_tag_names
    assert "effect:arrow_of_time" in cv_tag_names

    base_ts = REDACTED_PHONE.0
    # 2) Corpus controlado con colisiones léxicas ("túnel" red vs "túnel cuántico" física + ruido genérico)
    #    3 registros relevantes de red/Cloudflare + 4 distractores con alta densidad léxica de "túnel"/"conexión"/"error"
    rel_ids = set()
    rel_ids.add(
        temp_vault.ingest(
            "system", "assistant",
            "Fallo de conexión en túnel Cloudflare provoca timeout de socket TCP y error HTTP 502 en la red.",
            session_id="net_1", ts=base_ts + 10,
        )
    )
    rel_ids.add(
        temp_vault.ingest(
            "system", "assistant",
            "Regla nftables restrictiva bloquea el puerto SSH y causa error de conexión en el túnel VPN de red.",
            session_id="net_2", ts=base_ts + 20,
        )
    )
    rel_ids.add(
        temp_vault.ingest(
            "system", "assistant",
            "Reconexión automática keep-alive WiFi mitiga cortes de red y estabiliza el túnel cifrado Cloudflare.",
            session_id="net_3", ts=base_ts + 30,
        )
    )

    distractor_ids = set()
    for idx, txt in enumerate([
        "Error en simulación de túnel cuántico: física de barrera y paquete de onda con conexión cuántica túnel túnel.",
        "Túnel cuántico y paquete de onda de Bohr: error numérico al aproximar barrera cuántica en red cuántica.",
        "Conexión túnel cuántico superlumínico en métrica de Alcubierre y tensor espacio temporal sin error clásico.",
        "Hola Arquitecto, un placer saludarte hoy con mucha alegría y energía positiva en esta charla casual.",
    ]):
        distractor_ids.add(
            temp_vault.ingest("app", "assistant", txt, session_id=f"noise_{idx}", ts=base_ts + 40 + idx)
        )

    # 3) Verificar que event_causal_tags e índices ix_ect_* fueron poblados automáticamente
    with sqlite3.connect(temp_vault.db_path) as con:
        idxs = {r[1] for r in con.execute("PRAGMA index_list(event_causal_tags)").fetchall()}
        assert {"ix_ect_tag_conf", "ix_ect_event", "ix_ect_domain_tag"}.issubset(idxs)
        tag_count = con.execute("SELECT COUNT(*) FROM event_causal_tags").fetchone()[0]
        assert tag_count >= 10

    # 4) Probar backfill_causal_index() tras limpiar causal_tags de un evento
    one_rel = next(iter(rel_ids))
    with sqlite3.connect(temp_vault.db_path) as con:
        con.execute("UPDATE event_temporal_embeddings SET causal_tags = '[]' WHERE event_id = ?", (one_rel,))
        con.execute("DELETE FROM event_causal_tags WHERE event_id = ?", (one_rel,))
        con.commit()
    bf = temp_vault.backfill_causal_index(limit=50)
    assert bf["ok"] is True
    assert bf["events_tagged"] >= 1

    # 5) Medir reducción de resultados irrelevantes: BM25 puro vs search_causal()
    query = "error conexión red túnel cloudflare"
    bm25_hits = temp_vault.search(query, k=5)
    causal_hits = temp_vault.search_causal(query, k=5, causal_weight=0.45, strict_causal_filter=True)

    bm25_irrelevant = sum(1 for h in bm25_hits if h["id"] in distractor_ids)
    causal_irrelevant = sum(1 for h in causal_hits if h["id"] in distractor_ids)
    assert bm25_irrelevant >= 2
    assert causal_irrelevant == 0
    # Reducción >= 30% (100% en este corpus controlado)
    reduction_pct = ((bm25_irrelevant - causal_irrelevant) / bm25_irrelevant) * 100.0
    assert reduction_pct >= 30.0
    assert all(h["causal_domain_coherent"] is True for h in causal_hits)
    assert {h["id"] for h in causal_hits[:3]} == rel_ids

    # 6) Priorización de vectores causalmente enlazados mediante ontología ChronoVision (lorenz -> rossler/reloj)
    id_rossler = temp_vault.ingest(
        "chronovision", "system",
        "Fase de sintropía en el atractor caótico de Rössler con orden emergente en espacio de fase.",
        session_id="cv_chain", ts=base_ts + 200,
        meta={"chronovision_topic": "rossler", "chronovision_ts": base_ts + 200},
    )
    cv_hits = temp_vault.search_causal(
        "atractor lorenz reversibilidad temporal",
        k=5,
        causal_weight=0.45,
        temporal_weight=0.20,
    )
    assert any(h["id"] == id_rossler for h in cv_hits)
    rossler_hit = next(h for h in cv_hits if h["id"] == id_rossler)
    assert rossler_hit["causal_score"] > 0.30
    assert "cv:rossler" in rossler_hit["causal_tags"]

    telem = temp_vault.get_vault_telemetry()
    assert telem["causal_indexed_events"] >= 7
    assert telem["causal_tag_entries"] >= 12


def test_akashic_structural_recompilation_and_emergent_hypotheses(temp_vault):
    """Regresión COEV-20261208-68199E: recompilación auto-organizadora desde ChronoVision e hipótesis emergentes."""
    from core.deep_memory_vault import recompile_akashic_structure
    from core.chronovision_engine import ChronoVisionEngine

    base_ts = REDACTED_PHONE.0
    # 1) Secuencia temporal recurrente de fenómenos ChronoVision + co-activaciones operacionales de la bóveda
    for cycle in range(3):
        t0 = base_ts + cycle * 10800.0
        temp_vault.ingest(
            "chronovision", "system",
            f"[ChronoVision] Atractor de Lorenz ciclo {cycle}: divergencia caótica y flecha del tiempo.",
            session_id="cv_timeline", ts=t0, chronovision_ts=t0,
            meta={"chronovision_topic": "lorenz", "chronovision_ts": t0},
        )
        temp_vault.ingest(
            "system", "assistant",
            "Presión swap y cgroup memoryhigh elevan la latencia de inferencia Ollama en GPU VRAM.",
            session_id=f"ops_{cycle}", ts=t0 + 180.0,
        )
        temp_vault.ingest(
            "chronovision", "system",
            f"[ChronoVision] Fase de sintropía en atractor de Rössler ciclo {cycle}: orden emergente.",
            session_id="cv_timeline", ts=t0 + 600.0, chronovision_ts=t0 + 600.0,
            meta={"chronovision_topic": "rossler", "chronovision_ts": t0 + 600.0},
        )
        temp_vault.ingest(
            "chronovision", "system",
            f"[ChronoVision] Reloj Temporal de Línea Cero ciclo {cycle}: alineación cronológica causal.",
            session_id="cv_timeline", ts=t0 + 1200.0, chronovision_ts=t0 + 1200.0,
            meta={"chronovision_topic": "reloj", "chronovision_ts": t0 + 1200.0},
        )

    # 2) Dry-run no muta el grafo ni registra historial
    dry = recompile_akashic_structure(vault=temp_vault, min_support=2, dry_run=True)
    assert dry["ok"] is True and dry["dry_run"] is True
    assert dry["chronovision_patterns_detected"] >= 3
    assert len(temp_vault.get_recompilation_history()) == 0

    # 3) Ejecución real disparada desde ChronoVisionEngine
    engine = ChronoVisionEngine()
    res1 = engine.trigger_akashic_recompilation(vault=temp_vault, min_support=2, window_s=7200.0, max_hypotheses=8)
    assert res1["ok"] is True
    assert res1["chronovision_patterns_detected"] >= 3
    assert res1["transitions_detected"] >= 2
    assert res1["temporal_resonances_detected"] >= 1
    assert res1["domain_couplings_detected"] >= 1
    assert res1["nodes_promoted"] >= 4
    assert res1["relations_compiled"] >= 5
    assert res1["hypotheses_generated"] >= 1
    assert res1["metrics_after"]["nodes"] > res1["metrics_before"]["nodes"]
    assert res1["metrics_after"]["typed_relations"] > res1["metrics_before"]["typed_relations"]

    # Verificar hipótesis emergentes con anclaje ChronoVision y novedad > 0.6
    hyps = temp_vault.get_emergent_hypotheses(limit=10)
    assert len(hyps) >= 1
    assert any(h["chronovision_anchor"].startswith("ChronoVision:") for h in hyps)
    assert hyps[0]["novelty_score"] > 0.60

    # 4) Segunda recompilación es idempotente en nodos/aristas/hipótesis (sin inflación)
    nodes_after_1 = temp_vault.get_vault_telemetry()["knowledge_nodes"]
    rels_after_1 = temp_vault.get_vault_telemetry()["knowledge_relations"]
    hyps_after_1 = temp_vault.get_vault_telemetry()["emergent_hypotheses"]

    res2 = recompile_akashic_structure(vault=temp_vault, trigger_source="verify_idempotency", min_support=2, window_s=7200.0)
    assert res2["ok"] is True
    telem2 = temp_vault.get_vault_telemetry()
    assert telem2["knowledge_nodes"] == nodes_after_1
    assert telem2["knowledge_relations"] == rels_after_1
    assert telem2["emergent_hypotheses"] == hyps_after_1
    assert telem2["recompilations_count"] == 2

    # 5) query_deep_context inyecta la sección de hipótesis causales emergentes
    ctx = temp_vault.query_deep_context(query="ChronoVision lorenz rossler", max_chars=12000)
    assert "HIPÓTESIS CAUSALES EMERGENTES" in ctx


def test_akashic_resource_prioritizer_linucb_mckp_and_adaptive_context(temp_vault):
    """Regresión COEV-20261208-425E2E: priorización LinUCB + MCKP DP, adaptación online y presupuesto adaptativo."""
    import sqlite3
    from core.deep_memory_vault import DeepMemoryVault, prioritize_akashic_modules, sample_kernel_pressure

    # 1) Telemetría real de presión del Kernel Linux
    kp = sample_kernel_pressure()
    assert kp["tier"] in ("GREEN", "YELLOW", "ORANGE", "RED")
    assert 0.0 <= kp["pressure_index"] <= 1.0
    assert kp["mem_avail_mb"] > 0.0

    # 2) El solver MCKP de Programación Dinámica respeta estrictamente presupuestos GREEN > YELLOW > ORANGE > RED
    q_causal = "latencia cgroup memoria ollama_voice causa timeout"
    p_green = prioritize_akashic_modules(q_causal, vault=temp_vault, pressure_override="GREEN")
    p_yellow = prioritize_akashic_modules(q_causal, vault=temp_vault, pressure_override="YELLOW")
    p_orange = prioritize_akashic_modules(q_causal, vault=temp_vault, pressure_override="ORANGE")
    p_red = prioritize_akashic_modules(q_causal, vault=temp_vault, pressure_override="RED")

    assert p_green["compute_budget"] > p_yellow["compute_budget"] > p_orange["compute_budget"] > p_red["compute_budget"]
    for p in (p_green, p_yellow, p_orange, p_red):
        assert p["ok"] is True
        assert p["compute_used"] <= p["compute_budget"]
        assert p["allocations"]["recent_thread"]["enabled"] is True
        assert p["dp_elapsed_ms"] < 25.0

    # Bajo presión RED, DP debe podar módulos de menor impacto (skipped_modules no vacío) preservando núcleo
    assert len(p_red["skipped_modules"]) >= 2
    assert p_red["char_budget"] < p_green["char_budget"]

    # 3) Aprendizaje online LinUCB + persistencia en `akashic_module_stats` tras recarga de la bóveda
    for _ in range(8):
        temp_vault.record_module_feedback("emergent_hypotheses", q_causal, 0.98, latency_ms=2.0, chars_used=300, hit=True)
        temp_vault.record_module_feedback("contemplations", q_causal, 0.05, latency_ms=45.0, chars_used=1800, hit=False)

    # Re-instanciar bóveda desde el mismo directorio para verificar hidratación persistente de pesos LinUCB
    reloaded = DeepMemoryVault(vault_dir=temp_vault.vault_dir, max_vault_gb=0.05)
    plan_tight = reloaded.prioritize_modules(q_causal, latency_budget_ms=20.0, pressure_override="RED")
    assert plan_tight["allocations"]["emergent_hypotheses"]["ucb_impact"] > plan_tight["allocations"]["contemplations"]["ucb_impact"]
    assert plan_tight["allocations"]["emergent_hypotheses"]["enabled"] is True
    assert plan_tight["allocations"]["contemplations"]["enabled"] is False

    # 4) Integración en query_deep_context() con actualización automática de estadísticas y cumplimiento de max_chars
    reloaded.ingest("user", "Error de latencia cgroup memoria swap en servicio ollama_voice.", session_id="s_res")
    reloaded.ingest("assistant", "Ajustar MemoryHigh mitiga el direct-reclaim de cgroup v2 en ollama_voice.", session_id="s_res")
    ctx_red = reloaded.query_deep_context(q_causal, max_chars=4000, adaptive_budget=True, pressure_override="RED")
    assert len(ctx_red) <= 4000
    assert "HILO INMEDIATO DE CONVERSACIÓN" in ctx_red
    assert reloaded._last_allocation_plan is not None
    assert reloaded._last_allocation_plan["pressure_tier"] == "RED"

    with sqlite3.connect(reloaded.db_path) as con:
        persisted_mods = con.execute("SELECT COUNT(*) FROM akashic_module_stats").fetchone()[0]
    assert persisted_mods >= 3
    telem = reloaded.get_vault_telemetry()
    assert "resource_prioritizer" in telem
    assert telem["resource_prioritizer"]["tracked_modules"] == 7


def test_ingest_chronovision_timestamps_feedback_loop_and_conjecture_dedup(temp_vault):
    """Regresión COEV-20261208-83BD24: re-embedding de vectores almacenados con timestamps ChronoVision + lazo de feedback + anti-duplicado IdleConjecture."""
    import sqlite3
    from core.deep_memory_vault import ingest_chronovision_timestamps
    from core.chronovision_engine import ChronoVisionEngine
    from core.idle_evolution_daemon import _is_semantically_duplicate_conjecture

    base_ts = REDACTED_PHONE.0
    # 1) Almacenar eventos ordinarios en la bóveda (sin chronovision_ts inicial)
    eid_near_1 = temp_vault.ingest(
        "app", "assistant",
        "Observación de divergencia caótica y flecha temporal en cola de inferencia.",
        session_id="s_fb", ts=base_ts + 120.0,
    )
    eid_near_2 = temp_vault.ingest(
        "app", "assistant",
        "Ajuste de sintropía en parámetros de memoria reduce latencia sostenida.",
        session_id="s_fb", ts=base_ts + 420.0,
    )
    eid_far = temp_vault.ingest(
        "app", "assistant",
        "Evento muy distante fuera de cualquier ventana ChronoVision.",
        session_id="s_fb", ts=base_ts + 86400.0 * 3,
    )
    # También ingerir un evento ancla ChronoVision real
    temp_vault.ingest(
        "chronovision", "system",
        "[ChronoVision] Atractor de Lorenz y ruptura de reversibilidad temporal.",
        session_id="cv_fb", ts=base_ts + 100.0, chronovision_ts=base_ts + 100.0,
        meta={"chronovision_topic": "lorenz", "chronovision_ts": base_ts + 100.0},
    )

    with sqlite3.connect(temp_vault.db_path) as con:
        blob_before = con.execute(
            "SELECT vector_blob FROM event_temporal_embeddings WHERE event_id = ?",
            (eid_near_1,),
        ).fetchone()[0]

    # 2) Ingerir lote de timestamps ChronoVision y regenerar vectores conscientes del tiempo para memorias almacenadas
    res_ing = ingest_chronovision_timestamps(
        [
            {"ts": base_ts + 100.0, "topic": "lorenz"},
            {"ts": base_ts + 400.0, "topic": "rossler"},
        ],
        vault=temp_vault,
        window_s=600.0,
    )
    assert res_ing["ok"] is True
    assert res_ing["anchors_ingested"] == 2
    assert res_ing["vectors_reembedded"] == 2
    assert set(res_ing["topics_aligned"]) == {"lorenz", "rossler"}

    with sqlite3.connect(temp_vault.db_path) as con:
        r1 = con.execute(
            "SELECT vector_blob, chronovision_ts, sync_source FROM event_temporal_embeddings WHERE event_id = ?",
            (eid_near_1,),
        ).fetchone()
        r_far = con.execute(
            "SELECT chronovision_ts, sync_source FROM event_temporal_embeddings WHERE event_id = ?",
            (eid_far,),
        ).fetchone()
        cv_anchor_tags = [
            r[0] for r in con.execute(
                "SELECT tag FROM event_causal_tags WHERE event_id = ? AND tag LIKE 'cv_anchor:%'",
                (eid_near_1,),
            ).fetchall()
        ]
    assert r1[0] != blob_before
    assert r1[1] == pytest.approx(base_ts + 100.0)
    assert r1[2] == "chronovision_aligned"
    assert r_far[0] is None and r_far[1] == "vault"
    assert "cv_anchor:lorenz" in cv_anchor_tags

    # 3) Evaluar el lazo cerrado de retroalimentación predictiva y confirmar feedback a LinUCB + ChronoVision
    engine = ChronoVisionEngine(auto_attach_vault=False)
    fb = temp_vault.evaluate_chronovision_feedback_loop(engine=engine, window_s=1800.0, apply_feedback=True)
    assert fb["ok"] is True
    assert fb["anchors_evaluated"] >= 1
    assert fb["aligned_stored_vectors"] >= 2
    assert fb["feedback_applied"] is True
    assert engine.get_causal_sync_status()["events_received"] >= 1

    # 4) Filtro anti-duplicados semánticos en IdleEvolutionDaemon bloquea paráfrasis repetidas en el mismo archivo
    history = [
        {
            "title": "Causal Embedding Synchronization between Chronovision and Deep Memory Vault",
            "hypothesis": "Integrating temporal causal embeddings from Chronovision into Deep Memory Vault.",
            "target_file": "core/deep_memory_vault.py",
            "code_improvement_goal": "Inject Chronovision timestamps into vector embeddings",
        }
    ]
    assert _is_semantically_duplicate_conjecture(
        "Causal Feedback Loop Between Chronovision and Deep Memory Vault",
        "Ingest Chronovision timestamps and generate time-aware embeddings for Deep Memory Vault",
        "core/deep_memory_vault.py",
        history,
    ) is True
    assert _is_semantically_duplicate_conjecture(
        "Adaptive Circuit Breaker Telemetry Compression",
        "Add streaming ring buffer metrics for provider failover latency",
        "core/tardis_adaptive_router.py",
        history,
    ) is False
    assert _is_semantically_duplicate_conjecture(
        "Incremental WAL Vacuum and FTS5 Trigram Compression in Deep Memory Vault",
        "Add scheduled SQLite WAL checkpoint and page defragmentation",
        "core/deep_memory_vault.py",
        history,
    ) is False


def test_online_pre_index_chronovision_alignment_in_ingest(temp_vault):
    """Regresión COEV-20261208-1E6FD3: inyección en línea O(log K) de timestamps ChronoVision antes de indexar vectores."""
    import sqlite3

    t_anchor = REDACTED_PHONE.0
    # 1) Ingerir ancla nativa ChronoVision (alimenta la caché ordenada de anclas)
    temp_vault.ingest(
        source="chronovision",
        role="system",
        content="[ChronoVision] Simulación de métrica de Alcubierre y flecha causal.",
        session_id="cv_online",
        ts=t_anchor,
        chronovision_ts=t_anchor,
        meta={"chronovision_topic": "alcubierre", "chronovision_ts": t_anchor},
    )

    # 2) Evento ordinario cercano (+180s) debe alinearse automáticamente ANTES de indexar
    eid_aligned = temp_vault.ingest(
        source="app",
        role="assistant",
        content="Telemetría temporal estable en ruta de inferencia local.",
        session_id="s_online",
        ts=t_anchor + 180.0,
    )
    # 3) Control idéntico con alineación en línea desactivada
    eid_control = temp_vault.ingest(
        source="app",
        role="assistant",
        content="Telemetría temporal estable en ruta de inferencia local.",
        session_id="s_online",
        ts=t_anchor + 180.0,
        align_nearest_chronovision=False,
    )
    # 4) Evento lejano (+5 días) queda fuera de ventana y permanece 'vault'
    eid_far = temp_vault.ingest(
        source="app",
        role="assistant",
        content="Registro lejano fuera de la ventana temporal de ChronoVision.",
        session_id="s_online",
        ts=t_anchor + 86400.0 * 5,
    )

    with sqlite3.connect(temp_vault.db_path) as con:
        r_al = con.execute(
            "SELECT vector_blob, chronovision_ts, sync_source FROM event_temporal_embeddings WHERE event_id = ?",
            (eid_aligned,),
        ).fetchone()
        r_ctrl = con.execute(
            "SELECT vector_blob, chronovision_ts, sync_source FROM event_temporal_embeddings WHERE event_id = ?",
            (eid_control,),
        ).fetchone()
        r_far = con.execute(
            "SELECT chronovision_ts, sync_source FROM event_temporal_embeddings WHERE event_id = ?",
            (eid_far,),
        ).fetchone()
        tags_al = {
            r[0] for r in con.execute(
                "SELECT tag FROM event_causal_tags WHERE event_id = ?",
                (eid_aligned,),
            ).fetchall()
        }

    assert r_al[1] == pytest.approx(t_anchor)
    assert r_al[2] == "chronovision_aligned"
    assert r_ctrl[1] is None and r_ctrl[2] == "vault"
    assert r_al[0] != r_ctrl[0]  # vector_blob difiere por inyección pre-índice del timestamp ChronoVision
    assert "cv_anchor:alcubierre" in tags_al
    assert r_far[0] is None and r_far[1] == "vault"








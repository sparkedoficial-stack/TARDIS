"""Pruebas unitarias aisladas para core/chronovision_engine.py (COEV-20261123-ADB934)."""
from __future__ import annotations

from pathlib import Path
from PIL import Image

from core import chronovision_engine as cve


def test_chrono_grapher_plot_2d_and_attractor():
    grapher = cve.ChronoGrapher()
    res_2d = grapher.plot_2d_function("sin(x) * cos(x)", x_min=-6.28, x_max=6.28, title="Test 2D", points=120)
    assert res_2d.ok is True
    assert res_2d.bytes_data and len(res_2d.bytes_data) > 500
    assert res_2d.media_type == "photo"

    res_attr = grapher.plot_attractor("lorenz", steps=300, title="Lorenz Test")
    assert res_attr.ok is True
    assert res_attr.bytes_data and len(res_attr.bytes_data) > 500


def test_chrono_painter_sacred_geometry_and_temporal_clock():
    painter = cve.ChronoPainter(width=320, height=240)
    res_geo = painter.draw_sacred_geometry("metatron", recipient="Arquitecto")
    assert res_geo.ok is True and res_geo.bytes_data
    img = Image.open(__import__("io").BytesIO(res_geo.bytes_data))
    assert img.size == (320, 240)

    res_clk = painter.draw_temporal_clock(topic="Reloj Cuántico", recipient="Arquitecto")
    assert res_clk.ok is True and res_clk.bytes_data


def test_chronovision_engine_process_request_isolated(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(cve, "DATA_DIR", tmp_path)
    engine = cve.ChronoVisionEngine()
    res = engine.process_request("dibuja geometria sagrada metatron", recipient="Arquitecto", prefer_animation=False)
    assert isinstance(res, cve.ChronoVisionResult)
    assert res.ok is True
    assert res.bytes_data and len(res.bytes_data) > 500


def test_chronovision_deep_memory_causal_update_notifications(tmp_path: Path, monkeypatch):
    """Regresión COEV-20261208-36B9A6: notificaciones causales DeepMemoryVault -> ChronoVision, anti-bucle y bus durable."""
    from core.deep_memory_vault import DeepMemoryVault
    from core.tardis_event_bus import SovereignEventBus

    monkeypatch.setattr(cve, "DATA_DIR", tmp_path)
    vault = DeepMemoryVault(vault_dir=tmp_path / "vault_sync", max_vault_gb=0.05)
    engine = cve.ChronoVisionEngine(auto_attach_vault=False)

    # 1) Suscripción idempotente de ChronoVisionEngine a las notificaciones de DeepMemoryVault
    lid1 = engine.attach_deep_memory_vault(vault)
    lid2 = engine.attach_deep_memory_vault(vault)
    assert lid1 == lid2
    assert vault.get_vault_telemetry()["update_listeners_count"] == 1

    # 2) Ingesta de eventos cuánticos dispara notificación en tiempo real hacia ChronoVision
    t0 = REDACTED_PHONE.0
    vault.ingest(
        "system", "assistant",
        "La penetración de barrera y coherencia cuántica en paquete de onda explica el túnel cuántico.",
        session_id="q_sync", ts=t0,
    )
    vault.ingest(
        "system", "assistant",
        "Experimento de túnel cuántico y métrica de Alcubierre en física de barrera superlumínica.",
        session_id="q_sync", ts=t0 + 60.0,
    )
    st = engine.get_causal_sync_status()
    assert st["events_received"] == 2
    assert st["ema_sync_ms"] < 25.0

    pred = engine.predict_next_phenomenon()
    assert pred["ok"] is True
    assert pred["topic"] in ("quantum_tunneling", "alcubierre")
    assert pred["confidence"] >= 0.45
    assert pred["prediction_latency_ms"] < 15.0

    # 3) Guarda anti-bucle: un resultado sincronizado desde ChronoVision (source='chronovision') NO rebota
    cv_res = cve.ChronoVisionResult(
        ok=True,
        media_type="photo",
        title="Túnel Cuántico",
        description="Simulación de barrera cuántica.",
        telegram_caption="Túnel",
        created_ts=t0 + 120.0,
        meta={"chronovision_topic": "quantum_tunneling", "chronovision_ts": t0 + 120.0},
    )
    sync_out = engine.sync_to_deep_memory(cv_res, vault=vault)
    assert sync_out["ok"] is True
    st_after_self = engine.get_causal_sync_status()
    assert st_after_self["events_received"] == 2
    assert st_after_self["skipped_self_events"] >= 1

    # 4) Recompilación akáshica notifica `akashic_recompiled` e inyecta hipótesis emergentes en ChronoVision
    for c in range(2):
        vault.ingest(
            "chronovision", "system",
            f"Atractor de Lorenz ciclo {c}: divergencia caótica.",
            session_id="cv_tl", ts=t0 + 200 + c * 1800, chronovision_ts=t0 + 200 + c * 1800,
            meta={"chronovision_topic": "lorenz"},
        )
        vault.ingest(
            "chronovision", "system",
            f"Atractor de Rössler ciclo {c}: fase de sintropía.",
            session_id="cv_tl", ts=t0 + 500 + c * 1800, chronovision_ts=t0 + 500 + c * 1800,
            meta={"chronovision_topic": "rossler"},
        )
    rec = vault.recompile_akashic_structure(trigger_source="test_notify", min_support=2, window_s=7200.0)
    assert rec["ok"] is True
    st_rec = engine.get_causal_sync_status()
    assert st_rec["recompilations_received"] >= 1
    assert st_rec["cached_hypotheses"] >= 1

    # 5) Inspiración autónoma guiada causalmente por memoria profunda (en lugar de azar ciego)
    item, insp_res = engine.genesis.get_spontaneous_inspiration(recipient="Arquitecto", prefer_animation=False)
    assert insp_res.ok is True
    assert "causal_prediction" in insp_res.meta
    assert insp_res.meta["causal_prediction"]["topic"] == item["param"]

    # 6) Sincronización cross-process mediante SovereignEventBus con cursor durable
    bus = SovereignEventBus(db_path=tmp_path / "test_bus.db")
    bus.publish(
        "memory.vault.updated",
        "deep_memory_vault",
        {
            "event_type": "event_ingested",
            "event_id": 9999,
            "source": "app",
            "causal_tags": ["domain:sacred_geometry", "cv:metatron"],
        },
        dedup_window_s=0.0,
    )
    poll1 = engine.poll_deep_memory_bus(event_bus=bus, consumer_id="cv_test_consumer")
    assert poll1["ok"] is True
    assert poll1["consumed"] == 1
    assert poll1["processed"] == 1
    poll2 = engine.poll_deep_memory_bus(event_bus=bus, consumer_id="cv_test_consumer")
    assert poll2["consumed"] == 0

    # 7) Desuscripción limpia
    assert engine.detach_deep_memory_vault(vault) is True
    assert vault.get_vault_telemetry()["update_listeners_count"] == 0


def test_temporal_causal_embedding_lru_cache_and_invalidation(tmp_path: Path, monkeypatch):
    """Regresión COEV-20261208-3C7B27: caché LRU temporal causal en ChronoVisionEngine, reducción de latencia e invalidación automática."""
    from core.deep_memory_vault import DeepMemoryVault

    monkeypatch.setattr(cve, "DATA_DIR", tmp_path)
    vault = DeepMemoryVault(vault_dir=tmp_path / "vault_cache", max_vault_gb=0.05)
    engine = cve.ChronoVisionEngine(
        auto_attach_vault=False,
        cache_max_entries=8,
        cache_ttl_seconds=120.0,
        cache_ts_bucket_seconds=60.0,
    )
    engine.attach_deep_memory_vault(vault, hydrate_hypotheses=False)

    t0 = REDACTED_PHONE.0
    vault.ingest(
        "chronovision", "system",
        "[ChronoVision] Atractor de Lorenz y divergencia caótica temporal.",
        session_id="cv_c", ts=t0, chronovision_ts=t0,
        meta={"chronovision_topic": "lorenz", "chronovision_ts": t0},
    )
    vault.ingest(
        "app", "assistant",
        "La divergencia caótica de Lorenz acoplada a memoria profunda estabiliza la predicción temporal.",
        session_id="cv_c", ts=t0 + 45.0,
    )

    # 1) Embedding causal temporal: mismo bucket (60s) => HIT exacto; distinto bucket (+120s) => MISS con nuevo vector
    e1 = engine.get_or_compute_causal_embedding("atractor lorenz divergencia temporal", ts=t0 + 10.0, topic="lorenz")
    e2 = engine.get_or_compute_causal_embedding("atractor lorenz divergencia temporal", ts=t0 + 35.0, topic="lorenz")
    e3 = engine.get_or_compute_causal_embedding("atractor lorenz divergencia temporal", ts=t0 + 180.0, topic="lorenz")
    assert e1["cache_hit"] is False
    assert e2["cache_hit"] is True
    assert e1["vector_blob"] == e2["vector_blob"]
    assert e1["dim"] == 64
    assert e3["cache_hit"] is False
    assert e3["vector_blob"] != e1["vector_blob"]

    # 2) Consulta causal recurrente: HIT idéntico sin degradar precisión + invalidación selectiva al ingerir nuevo evento
    q1 = engine.query_causal_memories_cached("divergencia caótica lorenz", vault=vault, reference_ts=t0 + 50.0, topic="lorenz")
    q2 = engine.query_causal_memories_cached("divergencia caótica lorenz", vault=vault, reference_ts=t0 + 55.0, topic="lorenz")
    assert q1["ok"] is True and q1["cache_hit"] is False and q1["hits_count"] >= 1
    assert q2["ok"] is True and q2["cache_hit"] is True
    assert [h["id"] for h in q1["hits"]] == [h["id"] for h in q2["hits"]]

    # Nuevo evento en bóveda adjunta debe invalidar automáticamente las consultas/predicciones cacheadas
    vault.ingest(
        "app", "assistant",
        "Actualización causal nueva en atractor de Lorenz y métrica de sintropía.",
        session_id="cv_c", ts=t0 + 56.0,
    )
    q3 = engine.query_causal_memories_cached("divergencia caótica lorenz", vault=vault, reference_ts=t0 + 55.0, topic="lorenz")
    assert q3["cache_hit"] is False

    # 3) Predicción cacheada e invalidación total O(1) en model_update
    p1 = engine.predict_next_phenomenon("divergencia lorenz", reference_ts=t0 + 55.0)
    p2 = engine.predict_next_phenomenon("divergencia lorenz", reference_ts=t0 + 55.0)
    assert p1["cache_hit"] is False and p2["cache_hit"] is True
    assert p1["topic"] == p2["topic"]

    inv = engine.notify_model_update("temporal_embed_v2", reason="weights_updated")
    assert inv["ok"] is True
    assert inv["model_epoch"] == 1
    assert inv["cleared_entries"] >= 2
    st_after_inv = engine.get_causal_cache_status()
    assert st_after_inv["size"] == 0
    assert st_after_inv["model_epoch"] == 1
    assert st_after_inv["model_version"] == "temporal_embed_v2"

    e4 = engine.get_or_compute_causal_embedding("atractor lorenz divergencia temporal", ts=t0 + 10.0, topic="lorenz")
    assert e4["cache_hit"] is False
    assert e4["model_epoch"] == 1

    # 4) Evicción estricta LRU cuando excede cache_max_entries=8
    for i in range(12):
        engine.get_or_compute_causal_embedding(f"contexto distinto #{i}", ts=t0 + i * 100.0, topic="reloj")
    st_lru = engine.get_causal_cache_status()
    assert st_lru["size"] == 8
    assert st_lru["evictions"] >= 4
    assert "embedding_cache" in engine.get_causal_sync_status()
    engine.detach_deep_memory_vault(vault)



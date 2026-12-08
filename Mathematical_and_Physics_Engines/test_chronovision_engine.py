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


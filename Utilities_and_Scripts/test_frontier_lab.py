"""Tests de la red de 5 divisiones del Frontier Lab v2, Silicon Lab, EvalHarness y RAGVault."""

from __future__ import annotations

import json
import sqlite3
import sys
import time
from pathlib import Path

import numpy as np
import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from core.model_registry import PRIMARY_LOCAL_MODEL
from core.tardis_frontier_lab import DIVISIONS, FrontierLab, _proposal_fingerprint


def test_schema_and_blackboard(tmp_path: Path) -> None:
    lab = FrontierLab(db_path=tmp_path / "lab.db")
    lab._blackboard_set("demo", {"x": 1})
    assert lab.blackboard_get("demo") == {"x": 1}

    with sqlite3.connect(tmp_path / "lab.db") as con:
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {
        "cycles",
        "findings",
        "proposals",
        "metrics",
        "negative_results",
        "blackboard",
        "experiments",
    } <= tables


def test_run_division_persists_cycle(tmp_path: Path) -> None:
    lab = FrontierLab(db_path=tmp_path / "lab.db")
    lab._admit = lambda _tc: (True, "GREEN")  # type: ignore[method-assign]
    out = lab.run_division("silicon")
    assert out["ok"] is True
    assert out["division"] == "silicon"

    with sqlite3.connect(tmp_path / "lab.db") as con:
        row = con.execute("SELECT division, status FROM cycles ORDER BY id DESC LIMIT 1").fetchone()
    assert row == ("silicon", "OK")


def test_status_shape(tmp_path: Path) -> None:
    lab = FrontierLab(db_path=tmp_path / "lab.db")
    lab._admit = lambda _tc: (True, "GREEN")  # type: ignore[method-assign]
    lab.run_division("memory")
    status = lab.status()
    assert status["ok"] is True
    assert status["counts"]["cycles"] >= 1
    assert "experiments" in status["counts"]
    assert status["primary_model"] == PRIMARY_LOCAL_MODEL
    assert isinstance(status["last_cycles"], list)


def test_all_divisions_declared() -> None:
    assert set(DIVISIONS) == {
        "silicon", "abstraction", "skills", "memory", "self_improvement"
    }
    for meta in DIVISIONS.values():
        assert meta["label"] and meta["task_class"]


def test_experiments_table_and_ttc_experiment(tmp_path: Path) -> None:
    lab = FrontierLab(db_path=tmp_path / "lab_exp.db")
    manual = lab.record_experiment(
        division="silicon",
        hypothesis="H-KV-QUANT q8_0 saves VRAM with neutral quality",
        config={"kv_cache": "q8_0"},
        baseline_metrics={"vram_used_mb": 3400.0},
        candidate_metrics={"vram_used_mb": 2950.0},
        delta={"vram_saved_mb": 450.0},
        verdict="improved",
    )
    assert manual["verdict"] == "IMPROVED"
    assert manual["exp_id"].startswith("exp_silicon_")

    ttc_exp = lab.run_ttc_experiment(live_llm=False)
    assert ttc_exp["division"] == "abstraction"
    assert ttc_exp["verdict"] == "IMPROVED"
    assert ttc_exp["candidate_metrics"]["defect_detection_rate"] == 1.0
    assert ttc_exp["baseline_metrics"]["defect_detection_rate"] == 0.0
    assert lab.blackboard_get("abstraction.last_ttc_experiment")["exp_id"] == ttc_exp["exp_id"]

    all_exps = lab.list_experiments(limit=10)
    assert len(all_exps) == 2
    abs_exps = lab.list_experiments(limit=10, division="abstraction")
    assert len(abs_exps) == 1
    assert abs_exps[0]["exp_id"] == ttc_exp["exp_id"]


def test_proposal_deduplication_by_fingerprint(tmp_path: Path) -> None:
    db = tmp_path / "lab_dedup.db"
    lab = FrontierLab(db_path=db)

    pid1 = lab._record_proposal(
        "memory",
        "Consolidar fragmentos stub en RAG",
        "Primera razón",
        target="data/rag_vault.db",
        risk="LOW",
        evidence={"stubs": 5},
    )
    pid2 = lab._record_proposal(
        "memory",
        "Consolidar fragmentos stub en RAG",
        "Razón actualizada",
        target="data/rag_vault.db",
        risk="MEDIUM",
        evidence={"stubs": 12},
    )
    assert pid1 == pid2

    props = lab.list_proposals(status="PENDING", limit=20)
    assert len(props) == 1
    assert props[0]["id"] == pid1
    assert props[0]["rationale"] == "Razón actualizada"
    assert props[0]["risk"] == "MEDIUM"
    assert props[0]["evidence"] == {"stubs": 12}
    assert props[0]["fingerprint"] == _proposal_fingerprint("memory", "Consolidar fragmentos stub en RAG", "data/rag_vault.db")

    # Simular filas legadas duplicadas sin fingerprint y verificar saneamiento en _init_schema()
    now = time.time()
    with sqlite3.connect(db) as con:
        for i in range(3):
            con.execute(
                """
                INSERT INTO proposals(division, title, rationale, target, risk, status, fingerprint, created_at, updated_at)
                VALUES ('skills', 'Propuesta legacy', ?, 'reg.json', 'LOW', 'PENDING', '', ?, ?)
                """,
                (f"legacy_{i}", now + i, now + i),
            )
        con.commit()

    lab2 = FrontierLab(db_path=db)
    props_after = lab2.list_proposals(status="PENDING", limit=20)
    legacy_rows = [p for p in props_after if p["title"] == "Propuesta legacy"]
    assert len(legacy_rows) == 1
    assert legacy_rows[0]["rationale"] == "legacy_2"
    assert len(legacy_rows[0]["fingerprint"]) == 40


def test_orphan_cycle_reaper(tmp_path: Path) -> None:
    db = tmp_path / "lab_orphan.db"
    lab = FrontierLab(db_path=db)
    now = time.time()
    with sqlite3.connect(db) as con:
        con.execute(
            "INSERT INTO cycles(division, started_at, status) VALUES ('silicon', ?, 'RUNNING')",
            (now - 3600.0,),
        )
        stale_id = con.execute("SELECT last_insert_rowid()").fetchone()[0]
        con.execute(
            "INSERT INTO cycles(division, started_at, status) VALUES ('memory', ?, 'RUNNING')",
            (now - 60.0,),
        )
        fresh_id = con.execute("SELECT last_insert_rowid()").fetchone()[0]
        con.commit()

    reaped = lab._reap_orphan_cycles(max_age_s=1800.0)
    assert reaped == 1

    with sqlite3.connect(db) as con:
        stale_row = con.execute("SELECT status, finished_at, error FROM cycles WHERE id=?", (stale_id,)).fetchone()
        fresh_row = con.execute("SELECT status, finished_at FROM cycles WHERE id=?", (fresh_id,)).fetchone()
    assert stale_row[0] == "INTERRUPTED"
    assert stale_row[1] is not None
    assert "orphan" in (stale_row[2] or "").lower()
    assert fresh_row[0] == "RUNNING"
    assert fresh_row[1] is None


def test_sfi_v2_seven_axes_and_list_findings(tmp_path: Path) -> None:
    lab = FrontierLab(db_path=tmp_path / "lab_sfi.db")
    lab._blackboard_set("silicon.brain_ok", True)
    lab._blackboard_set("self_improvement.canary", {"status": "PASSED"})

    sfi_hi, axes_hi = lab._compute_sfi(
        {
            "eval_score": 96.0,
            "eval_passed": 1.0,
            "tb_decode_tok_s": 25.0,
            "vram_headroom": 0.30,
            "rag_stub_ratio": 0.0,
            "dynamic_tools_failed": 0.0,
            "dynamic_tools_ast_errors": 0.0,
            "psi_cpu_avg10": 0.0,
        }
    )
    assert set(axes_hi.keys()) == {
        "eval_passed",
        "decode_tok_s",
        "vram_headroom",
        "memory_hygiene",
        "skill_health",
        "pressure_headroom",
        "canary_ok",
    }
    assert sfi_hi >= 98.0

    lab._blackboard_set("self_improvement.canary", {"status": "FAILED"})
    sfi_lo, axes_lo = lab._compute_sfi(
        {
            "eval_score": 40.0,
            "eval_passed": 0.0,
            "tb_decode_tok_s": 5.0,
            "vram_headroom": 0.05,
            "rag_stub_ratio": 0.10,
            "dynamic_tools_failed": 5.0,
            "psi_cpu_avg10": 50.0,
        }
    )
    assert axes_lo["canary_ok"] == 0.0
    assert sfi_lo < 25.0

    lab._record_finding(1, "silicon", "Hallazgo silicio", "detalle 1", severity="INFO", evidence={"a": 1})
    lab._record_finding(2, "memory", "Hallazgo memoria", "detalle 2", severity="WARNING", evidence={"b": 2})
    all_f = lab.list_findings(limit=10)
    assert len(all_f) == 2
    mem_f = lab.list_findings(division="memory", limit=10)
    assert len(mem_f) == 1
    assert mem_f[0]["title"] == "Hallazgo memoria"
    assert mem_f[0]["evidence"] == {"b": 2}


def test_silicon_lab_snapshot(tmp_path: Path) -> None:
    from core.tardis_silicon_lab import collect_silicon_snapshot

    snap_file = tmp_path / "tardis_silicon_lab.json"
    snap = collect_silicon_snapshot(write_snapshot=True, out_path=snap_file)
    assert snap["ok"] is True
    assert snap["schema"] == "tardis.silicon_lab.v2"
    assert snap["primary_model"] == PRIMARY_LOCAL_MODEL
    assert isinstance(snap["cpu"], dict) and "psi" in snap["cpu"]
    assert isinstance(snap["rtx3050"], dict)
    assert isinstance(snap["igpu"], dict)
    assert isinstance(snap["temporal_brain"], dict)
    assert snap_file.is_file()
    persisted = json.loads(snap_file.read_text(encoding="utf-8"))
    assert persisted["schema"] == "tardis.silicon_lab.v2"
    assert persisted["primary_model"] == PRIMARY_LOCAL_MODEL


def test_eval_harness_rag_top_score_and_latency_regression_logic() -> None:
    from core.tardis_eval_harness import TardisEvalHarness, _eval_rag_suite

    class _FakeVault:
        def search(self, query: str, k: int = 5, hybrid: bool = True):
            return [
                {
                    "title": "Arquitectura TARDIS",
                    "term": "rag psi aegis",
                    "text": "Gobernador de recursos CPU PSI Linux, RAG embeddings busqueda semantica y seguridad AEGIS firewall kernel.",
                    "fused_score": 0.03333,
                    "dense_score": 0.6123,
                }
            ]

        def stats(self):
            return {"chunks": 100, "isotropy_calibration": {"fitted": True, "isotropy_gain": 0.85}}

    class _FakeCache:
        def stats(self):
            return {"ok": True}

    rag_res = _eval_rag_suite(rag_vault=_FakeVault(), semantic_cache=_FakeCache())
    assert rag_res["ok"] is True
    assert len(rag_res["probes"]) == 3
    for pr in rag_res["probes"]:
        assert pr["top_score"] == pytest.approx(0.0333, abs=1e-4)
        assert pr["dense_score"] == pytest.approx(0.6123, abs=1e-4)

    baseline = {
        "eval_id": "base_1",
        "overall_score": 95.0,
        "p95_ms": 25.0,
        "suites": {
            "latency": {"score": 100.0, "p95_ms": 25.0},
            "rag": {"score": 95.0, "p95_ms": 120.0},
        },
    }
    # Sub-1200ms jitter in RAG must NOT cause a false latency regression
    cand_ok = {
        "eval_id": "cand_ok",
        "overall_score": 95.0,
        "p95_ms": 30.0,
        "suites": {
            "latency": {"score": 100.0, "p95_ms": 30.0},
            "rag": {"score": 95.0, "p95_ms": 400.0},
        },
    }
    cmp_ok = TardisEvalHarness.compare_reports(baseline, cand_ok)
    assert cmp_ok["has_regression"] is False

    # Warm RAG > 1200ms AND > 2.5x baseline triggers rag_p95_ms regression
    cand_rag_slow = {
        "eval_id": "cand_rag_slow",
        "overall_score": 95.0,
        "p95_ms": 30.0,
        "suites": {
            "latency": {"score": 100.0, "p95_ms": 30.0},
            "rag": {"score": 95.0, "p95_ms": 1500.0},
        },
    }
    cmp_rag = TardisEvalHarness.compare_reports(baseline, cand_rag_slow)
    assert cmp_rag["has_regression"] is True
    assert any(r["scope"] == "rag" and r["metric"] == "rag_p95_ms" for r in cmp_rag["regressions"])

    # Latency suite regression (>= 2x AND >= +100ms) triggers latency p95_ms regression
    cand_lat_slow = {
        "eval_id": "cand_lat_slow",
        "overall_score": 95.0,
        "p95_ms": 180.0,
        "suites": {
            "latency": {"score": 95.0, "p95_ms": 180.0},
            "rag": {"score": 95.0, "p95_ms": 140.0},
        },
    }
    cmp_lat = TardisEvalHarness.compare_reports(baseline, cand_lat_slow)
    assert cmp_lat["has_regression"] is True
    assert any(r["scope"] == "latency" and r["metric"] == "p95_ms" for r in cmp_lat["regressions"])


def test_rag_vault_fts5_quoting_confidence_and_incremental_vstack(tmp_path: Path, monkeypatch) -> None:
    from core import rag_vault as rv
    from core.knowledge_graph import KnowledgeGraph

    rag_db = tmp_path / "rag_test.db"
    kg_db = tmp_path / "kg_test.db"
    monkeypatch.setattr(rv, "DB_PATH", rag_db)
    vault = rv.RAGVault()
    vault.kg = KnowledgeGraph(db_path=kg_db)

    def _fake_embed(texts, kind="passage", timeout=30.0):
        out = []
        for idx, t in enumerate(texts):
            v = np.zeros(rv.EMBED_DIM, dtype=np.float32)
            v[idx % rv.EMBED_DIM] = 1.0
            v[(len(t) + 7) % rv.EMBED_DIM] = 0.5
            v /= np.linalg.norm(v)
            out.append(v)
        return np.vstack(out)

    monkeypatch.setattr(vault, "embed", _fake_embed)
    monkeypatch.setattr(vault, "embed_available", lambda: True)

    doc1 = (
        "TemporalBrain AND OR NOT NEAR operadores booleanos en consultas FTS5 deben ser entrecomillados "
        "para garantizar recuperación segura y sin OperationalError en la bóveda soberana TARDIS de largo alcance."
    )
    assert len(doc1) >= 160
    r1 = vault.ingest(doc1, source="unit_test", title="FTS5 Safety")
    assert r1["ok"] is True and r1["stored"] == 1

    # FTS5 query with reserved boolean operators must never raise OperationalError
    bm25_hits = vault._bm25_search("NOT AND OR NEAR TemporalBrain", k=5)
    assert len(bm25_hits) >= 1

    # Load matrix once, then ingest a second chunk and ensure incremental vstack avoids full reload
    hits_initial = vault._dense_search("TemporalBrain", k=3)
    assert len(hits_initial) == 1
    assert vault._mat is not None and vault._mat.shape == (1, rv.EMBED_DIM)

    reload_calls = {"n": 0}
    orig_load = vault._load_matrix_locked

    def _counted_load():
        reload_calls["n"] += 1
        return orig_load()

    monkeypatch.setattr(vault, "_load_matrix_locked", _counted_load)

    doc2 = (
        "Arquitectura distribuida de calibración isotrópica ZCA Whitening en EmbedBrain para mejorar "
        "Recall@5 y eliminar el colapso de cono anisotrópico en vectores densos de trescientos ochenta y cuatro dimensiones."
    )
    assert len(doc2) >= 160
    r2 = vault.ingest(doc2, source="unit_test", title="ZCA Calibration")
    assert r2["ok"] is True and r2["stored"] == 1
    assert vault._mat.shape == (2, rv.EMBED_DIM)
    assert len(vault._ids) == 2

    hits_after = vault._dense_search("ZCA Whitening", k=3)
    assert len(hits_after) == 2
    assert reload_calls["n"] == 0  # Zero full matrix reloads after incremental vstack!

    # Cross-process / external connection write must bump PRAGMA data_version and trigger reload
    with sqlite3.connect(rag_db) as ext_con:
        ext_con.execute(
            "INSERT INTO rag_chunks(doc_id, source, url, title, term, text, ts, chunk_hash) VALUES ('ext', 'ext', '', 'Ext', '', ?, ?, 'ext_hash_1')",
            ("Documento externo inyectado por otro proceso concurrente " + ("x" * 160), time.time()),
        )
        ext_cid = ext_con.execute("SELECT last_insert_rowid()").fetchone()[0]
        ext_vec = np.ones(rv.EMBED_DIM, dtype=np.float32)
        ext_vec /= np.linalg.norm(ext_vec)
        ext_con.execute("INSERT INTO rag_vectors(chunk_id, vec) VALUES (?, ?)", (ext_cid, ext_vec.tobytes()))
        ext_con.commit()

    hits_ext = vault._dense_search("Documento externo", k=5)
    assert reload_calls["n"] == 1
    assert len(hits_ext) == 3

    # Calibrated CRAG confidence checks for ZCA-whitened embeddings
    assert vault.evaluate_confidence([])["status"] == "MISSING"
    assert vault.evaluate_confidence([{"fused_score": 0.033, "dense_score": 0.48}])["status"] == "CORRECT"
    pure_dense = vault.evaluate_confidence([{"fused_score": 0.01667, "dense_score": 0.58}])
    assert pure_dense["status"] == "AMBIGUOUS"
    assert pure_dense["action"] != "web_fallback"
    weak_dense = vault.evaluate_confidence([{"fused_score": 0.01667, "dense_score": 0.30}])
    assert weak_dense["status"] == "MISSING"
    assert weak_dense["action"] == "web_fallback"


def test_hardening_regression_guards(tmp_path: Path, monkeypatch) -> None:
    """Verifica regresiones de canary verifier, memory compactor, hub_health y sensor_orchestrator."""
    from core.hub_health import PROBES
    from core.sensor_orchestrator import SensorOrchestrator
    from core.tardis_canary_verifier import TardisCanaryVerifier
    from core.tardis_memory_compactor import TardisMemoryCompactor

    # 1. hub_health: nuevos subsistemas críticos y unidades corregidas
    for sid in (
        "frontier_lab",
        "silicon_lab",
        "cas_kaiju",
        "temporal_brain",
        "ollama",
        "ollama_voice",
        "zero_error_shield",
        "omniscient_autonomy",
        "singularity_kernel",
    ):
        assert sid in PROBES
    assert PROBES["visual_intelligence"]["unit"] == "tardis-visual-intelligence"
    assert PROBES["cyber_recursive"]["unit"] == "tardis-cyber-evolve"
    assert PROBES["tapo_c310_sentinel"]["unit"] == "tardis-tapo-c310-sentinel"

    # 2. sensor_orchestrator: usa PRIMARY_LOCAL_MODEL y RAM real detectada (sin dolphin3 ni 18GB)
    orch = SensorOrchestrator(state_path=tmp_path / "orch.json")
    st = orch.get_status()
    assert st["local_primary_model"] == PRIMARY_LOCAL_MODEL
    assert "dolphin3" not in st["active_backend"].lower()
    assert "18GB RAM" not in st["sovereign_node"]

    # 3. memory_compactor: self_loops_removed sin doble conteo
    kg_db = tmp_path / "kg_loop.db"
    with sqlite3.connect(kg_db) as con:
        con.executescript(
            """
            CREATE TABLE kg_nodes (id INTEGER PRIMARY KEY, name TEXT, entity_type TEXT, description TEXT, metadata TEXT, ts REAL);
            CREATE TABLE kg_edges (id INTEGER PRIMARY KEY, source_id INTEGER, target_id INTEGER, relation TEXT, weight REAL, evidence TEXT, ts REAL);
            CREATE TABLE kg_communities (id INTEGER PRIMARY KEY, name TEXT, summary TEXT, level INTEGER, node_ids TEXT, ts REAL);
            INSERT INTO kg_nodes VALUES (1, 'Alpha', 'concept', 'desc', '{}', 1.0);
            INSERT INTO kg_edges VALUES (10, 1, 1, 'self', 1.0, '', 1.0);
            """
        )
        con.commit()
    comp = TardisMemoryCompactor(db_path=tmp_path / "comp.db")
    kg_res = comp.deduplicate_knowledge_graph(kg_db, dry_run=False)
    assert kg_res["ok"] is True
    assert kg_res["self_loops_removed"] == 1

    # 4. canary_verifier: clean-env PYTHONPATH="" detecta import roto en script standalone con shebang
    bad_cli = tmp_path / "bad_cli.py"
    bad_cli.write_text(
        "#!/usr/bin/env python3\n"
        "from core.model_registry import PRIMARY_LOCAL_MODEL\n"
        "if __name__ == '__main__':\n"
        "    print(PRIMARY_LOCAL_MODEL)\n",
        encoding="utf-8",
    )
    verifier = TardisCanaryVerifier(db_path=tmp_path / "canary.db")
    res_bad = verifier.verify_files([bad_cli], run_tests=False, check_live_api=False)
    assert res_bad["ok"] is False
    assert any(i["rule"] == "standalone_entry_error" for i in res_bad["static"]["issues"])

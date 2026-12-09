"""
tests/test_web_research_and_coder.py - Tests para Investigación Web Autónoma y Auto-Programador
==============================================================================================
"""

import os
import shutil
import tempfile
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from core.autonomous_coder import AutonomousCoder, EvolutionResult, get_autonomous_coder
from core.web_research_engine import (
    PageContent,
    SearchResult,
    WebResearchEngine,
    clean_html_to_text,
    get_web_research_engine,
)


# ==============================================================================
# 1. PRUEBAS PARA WEB RESEARCH ENGINE
# ==============================================================================

def test_clean_html_to_text():
    html_sample = """
    <!DOCTYPE html>
    <html>
    <head><title>Test Page</title><style>.test { color: red; }</style></head>
    <body>
        <nav><a href="/home">Inicio</a></nav>
        <h1>Título Principal de Investigación</h1>
        <p>Este es el primer párrafo con información sustantiva sobre redes neuronales y optimización.</p>
        <pre><code>def compute_loss(y_true, y_pred):\n    return sum((y_true - y_pred)**2)</code></pre>
        <script>console.log("tracking script");</script>
        <footer>Copyright 2026</footer>
    </body>
    </html>
    """
    text, code_blocks = clean_html_to_text(html_sample)

    assert "Título Principal de Investigación" in text
    assert "primer párrafo con información sustantiva" in text
    assert "console.log" not in text
    assert ".test { color: red; }" not in text
    assert len(code_blocks) >= 1
    assert "compute_loss" in code_blocks[0]


def test_decompose_topic():
    engine = get_web_research_engine()
    queries = engine.decompose_topic("investiga sobre la arquitectura de transformers en python")
    assert len(queries) >= 1
    assert any("transformer" in q.lower() for q in queries)


def test_extractive_synthesis():
    engine = get_web_research_engine()
    results = [
        SearchResult(title="PyTorch Optim", url="https://pytorch.org/docs", snippet="Módulo de optimización")
    ]
    pages = [
        PageContent(
            url="https://pytorch.org/docs",
            title="PyTorch Optim",
            text="PyTorch ofrece algoritmos de optimización estocástica como Adam y SGD para entrenar modelos con aceleración por GPU.",
            code_snippets=["import torch.optim as optim\nopt = optim.Adam(model.parameters())"],
            word_count=20,
        )
    ]
    synthesis = engine._generate_extractive_synthesis("optimización de modelos", pages, results)
    assert "PyTorch Optim" in synthesis
    assert "https://pytorch.org/docs" in synthesis
    assert "optim.Adam" in synthesis


# ==============================================================================
# 2. PRUEBAS PARA AUTONOMOUS CODER
# ==============================================================================

def test_autonomous_coder_syntax_validation():
    coder = get_autonomous_coder()
    py_path = Path("sample.py")

    valid_code = "def add(a, b):\n    return a + b\n"
    ok, err = coder._validate_syntax(py_path, valid_code)
    assert ok is True
    assert err == ""

    broken_code = "def broken(:\n    pass\n"
    ok_b, err_b = coder._validate_syntax(py_path, broken_code)
    assert ok_b is False
    assert "SyntaxError" in err_b


def test_autonomous_coder_benchmark():
    coder = get_autonomous_coder()
    def sample_work():
        return sum(i * i for i in range(10000))

    bench = coder.benchmark_code(sample_work, iterations=3)
    assert bench["ok"] is True
    assert bench["iterations"] == 3
    assert bench["avg_ms"] >= 0.0


def test_autonomous_coder_backup_and_restore():
    coder = get_autonomous_coder()
    project_root = Path(__file__).resolve().parent.parent
    test_file = project_root / "_test_dummy_coder.py"

    try:
        test_file.write_text("# version original\nX = 100\n", encoding="utf-8")
        backup = coder._create_backup(test_file)
        assert backup.is_file()

        # Modificar archivo
        test_file.write_text("# version modificada\nX = 999\n", encoding="utf-8")
        assert "999" in test_file.read_text(encoding="utf-8")

        # Restaurar
        res = coder.restore_backup(str(backup))
        assert res["ok"] is True
        assert "100" in test_file.read_text(encoding="utf-8")
    finally:
        if test_file.exists():
            test_file.unlink()


def test_autonomous_coder_rollback_on_syntax_error():
    coder = get_autonomous_coder()
    project_root = Path(__file__).resolve().parent.parent
    test_file = project_root / "_test_dummy_rollback.py"

    try:
        initial_content = "# Codigo Seguro\ndef foo():\n    return 'safe'\n"
        test_file.write_text(initial_content, encoding="utf-8")

        mock_api = MagicMock()
        mock_api.get_status.return_value = {"enabled": True, "has_key": True, "active_provider": "mock"}
        mock_api.chat_completion.return_value = {
            "ok": True,
            "reply": "```python\n# Codigo Roto Con Error Sintactico\ndef foo(:\n    return 'broken'\n```",
            "provider": "mock",
            "model": "mock_model",
        }

        with patch("core.chinese_cloud_api.get_chinese_cloud_api", return_value=mock_api):
            res = coder.evolve_code(
                str(test_file),
                goal="Optimizar función foo",
                verify_tests=False,
            )
            assert res.status == "ROLLED_BACK_SYNTAX"
            # Verificar que el archivo en disco retuvo su código seguro original
            assert test_file.read_text(encoding="utf-8") == initial_content
    finally:
        if test_file.exists():
            test_file.unlink()


def test_autonomous_coder_rollback_on_test_failure():
    coder = get_autonomous_coder()
    project_root = Path(__file__).resolve().parent.parent
    test_file = project_root / "_test_dummy_fail_tests.py"

    try:
        initial_content = "# Codigo Estable\ndef calc():\n    return 42\n"
        test_file.write_text(initial_content, encoding="utf-8")

        mock_api = MagicMock()
        mock_api.get_status.return_value = {"enabled": True, "has_key": True, "active_provider": "mock"}
        mock_api.chat_completion.return_value = {
            "ok": True,
            "reply": "```python\n# Codigo que pasa sintaxis pero rompe logica\ndef calc():\n    return 0\n```",
            "provider": "mock",
            "model": "mock_model",
        }

        with patch("core.chinese_cloud_api.get_chinese_cloud_api", return_value=mock_api):
            with patch.object(coder, "run_tests", return_value=(False, "Regression failure in test_calc")):
                res = coder.evolve_code(
                    str(test_file),
                    goal="Optimizar cálculo",
                    verify_tests=True,
                )
                assert res.status == "ROLLED_BACK_TESTS"
                assert "Regression failure" in res.test_output
                assert test_file.read_text(encoding="utf-8") == initial_content
    finally:
        if test_file.exists():
            test_file.unlink()


def test_evolution_history_logging():
    coder = get_autonomous_coder()
    history = coder.get_evolution_history(limit=10)
    assert isinstance(history, list)


# ==============================================================================
# 3. PRUEBAS PARA ENDPOINTS FASTAPI
# ==============================================================================

def test_api_research_endpoints():
    from starlette.testclient import TestClient
    from server.api import app
    client = TestClient(app)
    from core.security import get_authorized_tokens
    auth = {"X-API-Key": next(iter(get_authorized_tokens()), "test_tok")}

    # 1. Search endpoint
    resp = client.get("/api/research/search?q=python+dataclass&limit=2", headers=auth)
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert "results" in data

    # 2. Evolution log endpoint
    resp_log = client.get("/api/code/evolution_log?limit=5", headers=auth)
    assert resp_log.status_code == 200
    data_log = resp_log.json()
    assert data_log["ok"] is True
    assert "history" in data_log

    # 3. Backups list endpoint
    resp_bak = client.get("/api/code/backups", headers=auth)
    assert resp_bak.status_code == 200
    data_bak = resp_bak.json()
    assert data_bak["ok"] is True
    assert "backups" in data_bak


def test_multi_engine_search():
    engine = get_web_research_engine()

    # 1. Google News search
    gn_res = engine.search_google_news("inteligencia artificial", max_results=2)
    assert isinstance(gn_res, list)

    # 2. Wikipedia search
    wiki_res = engine.search_wikipedia("mecánica cuántica", max_results=2)
    assert isinstance(wiki_res, list)

    # 3. arXiv search
    arxiv_res = engine.search_arxiv("deep learning", max_results=2)
    assert isinstance(arxiv_res, list)

    # 4. Orchestrated search
    all_res = engine.search("Navier Stokes", max_results=3)
    assert isinstance(all_res, list)
    assert len(all_res) > 0


def test_need_web_detection():
    from omni_temporal_control import _need_web

    # Greetings / pleasantries should NOT trigger web search
    assert _need_web("hola") is False
    assert _need_web("buenos días") is False
    assert _need_web("muchas gracias") is False
    assert _need_web("ok entendido") is False

    # Identity / internal questions should NOT trigger web search
    assert _need_web("quién eres") is False
    assert _need_web("cuáles son tus funciones") is False
    assert _need_web("quién te creó") is False

    # Hardware control commands should NOT trigger web search
    assert _need_web("sube el volumen") is False
    assert _need_web("apaga wifi") is False

    # Informational queries, science, news, surf, questions SHOULD trigger web search
    assert _need_web("investiga sobre Navier Stokes") is True
    assert _need_web("cuáles son las mejores playas para surfear en México") is True
    assert _need_web("noticias recientes de astrofísica") is True
    assert _need_web("qué es la computación cuántica") is True
    assert _need_web("explícame la conjetura de Poincaré") is True


def test_autonomous_coder_guards_protected_oversized_and_concurrent_edit():
    """Verifica blindaje contra rollback destructivo en archivos protegidos, grandes o editados concurrentemente."""
    from core.autonomous_coder import MAX_FULL_REWRITE_BYTES, PROTECTED_FILES

    coder = get_autonomous_coder()
    project_root = Path(__file__).resolve().parent.parent

    # 1. Archivo protegido debe ser rechazado de inmediato sin tocar disco ni llamar LLM
    assert "core/chronovision_engine.py" in PROTECTED_FILES
    assert "core/deep_memory_vault.py" in PROTECTED_FILES
    res_prot = coder.evolve_code("core/chronovision_engine.py", goal="test guard", verify_tests=False)
    assert res_prot.status == "REJECTED"
    assert "protegido" in (res_prot.error or "").lower()
    assert res_prot.backup_path is None

    # 2. Archivo demasiado grande (>MAX_FULL_REWRITE_BYTES) rechazado sin llamar LLM
    big_file = project_root / "_test_dummy_oversized_guard.py"
    conc_file = project_root / "_test_dummy_concurrent_guard.py"
    try:
        big_file.write_text("# " + ("x" * (MAX_FULL_REWRITE_BYTES + 128)) + "\n", encoding="utf-8")
        res_big = coder.evolve_code(str(big_file), goal="optimize", verify_tests=False)
        assert res_big.status == "REJECTED"
        assert "demasiado grande" in (res_big.error or "").lower()
        assert res_big.backup_path is None

        # 3. Edición externa durante generación LLM: rechazo por respuesta corta NO debe clobberear
        conc_file.write_text("def v1():\n    return 1\n" * 20, encoding="utf-8")
        external_new_content = "def v2_newer_external_edit():\n    return 999\n"

        def _fake_chat_short(*args, **kwargs):
            # Simula que AGY edita el archivo en disco mientras el LLM responde corto
            conc_file.write_text(external_new_content, encoding="utf-8")
            return {"ok": True, "reply": "```python\n# truncado\n```", "provider": "mock", "model": "m"}

        mock_api = MagicMock()
        mock_api.get_status.return_value = {"enabled": True, "has_key": True, "active_provider": "mock"}
        mock_api.chat_completion.side_effect = _fake_chat_short

        with patch("core.chinese_cloud_api.get_chinese_cloud_api", return_value=mock_api):
            res_short = coder.evolve_code(str(conc_file), goal="optimize", verify_tests=False)
        assert res_short.status == "REJECTED"
        # CRÍTICO: la edición externa más reciente DEBE sobrevivir intacta (no pisada por backup)
        assert conc_file.read_text(encoding="utf-8") == external_new_content

        # 4. Edición externa durante generación LLM válida: aborta por conflicto concurrente
        def _fake_chat_valid(*args, **kwargs):
            conc_file.write_text("def v3_external():\n    return 333\n", encoding="utf-8")
            return {
                "ok": True,
                "reply": "```python\ndef v_llm():\n    return 222\n" * 3 + "```",
                "provider": "mock",
                "model": "m",
            }

        mock_api.chat_completion.side_effect = _fake_chat_valid
        with patch("core.chinese_cloud_api.get_chinese_cloud_api", return_value=mock_api):
            res_conf = coder.evolve_code(str(conc_file), goal="optimize", verify_tests=False)
        assert res_conf.status == "REJECTED"
        assert "concurrente" in (res_conf.error or "").lower()
        assert conc_file.read_text(encoding="utf-8") == "def v3_external():\n    return 333\n"
    finally:
        for f in (big_file, conc_file):
            if f.exists():
                f.unlink()



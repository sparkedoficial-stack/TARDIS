import pytest
from core.config import Settings, get_settings

def test_settings_load(monkeypatch):
    settings = get_settings()
    assert settings.port == 8757
    assert settings.model in ("TARDIS-NEURAL-SPACE-KAIJU", "dolphin3:latest", "hermes3:8b", "huihui_ai/llama3.1-8b-instruct-abliterated", "mundo-sin-censura:latest")
    assert settings.num_ctx >= 4096
    assert 256 <= settings.num_predict <= 8192
    assert settings.host == "127.0.0.1"
    assert len(settings.token) > 0
    assert settings.token not in ("invalid-token", "Imznu9ZNtdbFl2ebIGSzpYqe7A3OS4Y5", "0")
    assert settings.ollama_flash_attention is True
    assert settings.ram_budget_gb in (18.0, 28.0) or settings.ram_budget_gb > 0
    assert 1 <= settings.num_threads <= 16
    monkeypatch.delenv("GIA_NUM_THREADS", raising=False)
    assert 1 <= Settings().num_threads <= 8

def test_settings_to_dict():
    settings = get_settings()
    d = settings.to_dict()
    assert d["model"] in ("TARDIS-NEURAL-SPACE-KAIJU", "dolphin3:latest", "hermes3:8b", "huihui_ai/llama3.1-8b-instruct-abliterated", "mundo-sin-censura:latest")
    assert d["port"] == 8757

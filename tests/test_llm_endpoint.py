"""Test del flavor endpoint (llamacpp locale vs openai remoto)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from everything2epub.config import Settings
from everything2epub.llm import (
    ServerHandle,
    TranslationError,
    Translator,
    _is_local_endpoint,
    ensure_server,
    model_candidates,
)


def _translator(endpoint: str, **kw) -> Translator:
    s = Settings()
    for k, v in kw.items():
        setattr(s, k, v)
    return Translator(endpoint, s)


def test_is_local_endpoint():
    assert _is_local_endpoint("http://127.0.0.1:8091/v1")
    assert _is_local_endpoint("http://localhost:11434/v1")
    assert _is_local_endpoint("http://192.168.1.20:1234/v1")
    assert _is_local_endpoint("http://ollama:11434/v1")
    assert not _is_local_endpoint("https://api.openai.com/v1")
    assert not _is_local_endpoint("https://example.com/v1")


def test_local_flavor_sends_llamacpp_params():
    tr = _translator("http://127.0.0.1:8091/v1")
    assert tr.flavor == "llamacpp"
    body = tr._build_body("prompt", 100, 42)
    assert body["top_k"] == tr.s.top_k
    assert body["repeat_penalty"] == tr.s.repeat_penalty
    assert "model" not in body  # llama.cpp non lo richiede
    assert "Authorization" not in tr._headers()


def test_remote_flavor_openai_params_and_auth():
    tr = _translator(
        "https://api.example.com/v1",
        api_key="sk-test",
        model_name="some-model",
    )
    assert tr.flavor == "openai"
    body = tr._build_body("prompt", 100, 42)
    assert "top_k" not in body
    assert "repeat_penalty" not in body
    assert body["model"] == "some-model"
    assert body["temperature"] == tr.s.temperature
    assert tr._headers()["Authorization"] == "Bearer sk-test"


def test_model_candidates_configured_order(tmp_path):
    a = tmp_path / "best.gguf"; a.touch()
    b = tmp_path / "fallback.gguf"; b.touch()
    s = Settings(model_path=str(a), fallback_model_path=str(b))
    assert model_candidates(s) == [a, b]
    s2 = Settings(model_path=str(a))
    assert model_candidates(s2) == [a]


def test_model_candidates_discovery_best_first(tmp_path, monkeypatch):
    home = tmp_path / "home"
    models = home / "llm" / "models"
    models.mkdir(parents=True)
    (models / "Hy-MT3-1.8B-Q8_0.gguf").touch()
    monkeypatch.setenv("HOME", str(home))
    cands = model_candidates(Settings())
    assert [c.name for c in cands] == ["Hy-MT3-1.8B-Q8_0.gguf"]
    (models / "Hy-MT3-7B-IQ2.gguf").touch()
    cands = model_candidates(Settings())
    assert cands[0].name == "Hy-MT3-7B-IQ2.gguf"  # il migliore prima


def test_ensure_server_falls_back_when_primary_fails(tmp_path, monkeypatch):
    import everything2epub.llm as llm

    primary = tmp_path / "best.gguf"; primary.touch()
    fallback = tmp_path / "fallback.gguf"; fallback.touch()

    def fake_launch(settings, model, log=print):
        if model == primary:
            raise TranslationError("VRAM insufficiente (simulato)")
        return ServerHandle(None, "http://127.0.0.1:8099/v1", model_name=model.name)

    monkeypatch.setattr(llm, "_launch_llama_server", fake_launch)
    s = Settings(model_path=str(primary), fallback_model_path=str(fallback))
    handle = ensure_server(s, log=lambda *a: None)
    assert handle.model_name == "fallback.gguf"


def test_explicit_flavor_overrides_auto():
    tr = _translator("https://api.example.com/v1", endpoint_flavor="llamacpp")
    assert tr.flavor == "llamacpp"
    tr2 = _translator("http://127.0.0.1:8091/v1", endpoint_flavor="openai")
    assert tr2.flavor == "openai"

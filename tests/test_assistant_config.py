"""providers.yaml loading (assistant/config.py)."""
from __future__ import annotations

import pytest

from mcp_scraper.assistant import config

GOOD = """
providers:
  ollama:
    type: openai-compatible
    baseURL: http://127.0.0.1:11434/v1/
    models:
      qwen3:32b: {label: Rapide, context: 32768}
  anthropic:
    type: anthropic
    apiKey: "{env:TEST_ANTHROPIC_KEY}"
    models:
      claude-x: {label: Approfondi, cost_in: 3, cost_out: 15}
default_model: anthropic/claude-x
"""


def test_a_good_file(monkeypatch):
    monkeypatch.setenv("TEST_ANTHROPIC_KEY", "sk-test")
    c = config.parse(GOOD)
    assert c.problems == []
    assert c.model_ids() == ["ollama/qwen3:32b", "anthropic/claude-x"]
    provider, spec, model, ms = c.resolve(None)
    assert (provider, model, ms.cost_out) == ("anthropic", "claude-x", 15)
    assert spec.url == "https://api.anthropic.com" and spec.key() == "sk-test"
    # Model names may contain ':' and '/' is only the provider separator.
    assert c.resolve("ollama/qwen3:32b")[1].url == "http://127.0.0.1:11434/v1"
    with pytest.raises(KeyError):
        c.resolve("ollama/nope")


def test_the_browser_sees_no_secret(monkeypatch):
    monkeypatch.setenv("TEST_ANTHROPIC_KEY", "sk-test")
    public = config.parse(GOOD).public_models()
    assert public[1] == {"id": "anthropic/claude-x", "label": "Approfondi",
                         "provider": "anthropic", "tools": True, "default": True,
                         "price_level": 3}  # the dearest of the file: « $$$ », never its prices
    text = repr(public)
    for secret in ("sk-test", "TEST_ANTHROPIC_KEY", "11434"):
        assert secret not in text


def test_a_missing_key_sets_the_provider_aside(monkeypatch):
    monkeypatch.delenv("TEST_ANTHROPIC_KEY", raising=False)
    c = config.parse(GOOD)
    assert c.model_ids() == ["ollama/qwen3:32b"]
    assert c.default_model is None
    assert any("TEST_ANTHROPIC_KEY" in p for p in c.problems)
    assert c.resolve(None)[2] == "qwen3:32b"  # falls back to the first model


@pytest.mark.parametrize("bad,why", [
    ("providers: {x: {type: anthropic, apiKey: sk-live-123, models: {m: {}}}}", "apiKey"),
    ("providers: {x: {type: openai-compatible, models: {m: {}}}}", "baseURL"),
    ("providers: {x: {type: openai-compatible, baseURL: 'file:///etc', models: {m: {}}}}", "http"),
    ("providers: {x: {type: grok, models: {m: {}}}}", "type"),
    ("providers: {x: {type: openai, models: {}}}", "models"),
    ("providers: {x: {type: openai, models: {m: {colour: red}}}}", "colour"),
    ("- a list", "mapping"),
    ("providers: [", ""),
])
def test_bad_files_disable_the_assistant_with_a_reason(tmp_path, bad, why):
    path = tmp_path / "providers.yaml"
    path.write_text(bad)
    c = config.load(path)
    assert c.providers == {} and len(c.problems) == 1
    assert why in c.problems[0]


def test_no_file(tmp_path, monkeypatch):
    monkeypatch.setenv("LBC_PROVIDERS", str(tmp_path / "absent.yaml"))
    c = config.load()
    assert c.providers == {} and "assistant désactivé" in c.problems[0]
    assert c.public_models() == []


def test_the_example_file_is_valid(monkeypatch):
    from pathlib import Path

    for var in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.setenv(var, "x")
    c = config.load(Path(__file__).parent.parent / "deploy" / "providers.example.yaml")
    assert c.problems == [] and c.default_model in c.model_ids()

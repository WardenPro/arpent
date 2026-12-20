"""A model named in providers.yaml gets its settings from its provider's list."""
from __future__ import annotations

import json

import httpx
import pytest

from arpent.assistant import catalog, config as cfg

# What OpenRouter answers for GET /api/v1/models (one entry, trimmed).
NANO = {
    "id": "mistralai/mistral-5-nano", "name": "Mistral: Mistral 5 Nano",
    "context_length": 1_000_000,
    "architecture": {"input_modalities": ["text", "image"], "output_modalities": ["text"]},
    "pricing": {"prompt": "0.000000042", "completion": "0.00000012",
                "input_cache_read": "0.00000000625", "input_cache_write": "-1"},
    "top_provider": {"context_length": 1_000_000, "max_completion_tokens": 262_144},
    "supported_parameters": ["tools", "tool_choice", "max_tokens"],
}
ROUTER = {"id": "openrouter/auto", "name": "Auto Router", "context_length": 2_000_000,
          "pricing": {"prompt": "-1", "completion": "-1"}, "supported_parameters": ["temperature"]}

FILE = """
providers:
  openrouter:
    type: openai-compatible
    baseURL: https://openrouter.ai/api/v1
    apiKey: "{env:TEST_OR_KEY}"
    models:
      mistralai/mistral-5-nano:
      openrouter/auto: {label: Auto, max_output: 8192}
default_model: openrouter/mistralai/mistral-5-nano
"""


class Lists:
    """A provider whose model list is `data` (or a failure), counting the asks."""

    def __init__(self, data=None, status: int = 200) -> None:
        self.data = [NANO, ROUTER] if data is None else data
        self.status, self.asked = status, []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.asked.append(request)
        return httpx.Response(self.status, json={"data": self.data})

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)


@pytest.fixture
def conf(monkeypatch):
    monkeypatch.setenv("TEST_OR_KEY", "sk-test")
    return lambda: cfg.parse(FILE)


def test_openrouter_entry_is_described():
    assert catalog.describe(NANO) == {
        "label": "Mistral 5 Nano", "context": 1_000_000, "max_output": 262_144,
        "vision": True, "tools": True, "cost_in": 0.042, "cost_out": 0.12,
        "cache_read_in": 0.00625}


def test_a_router_has_no_price_and_no_tools():
    found = catalog.describe(ROUTER)
    assert "cost_in" not in found and "cost_out" not in found
    assert found["tools"] is False and found["context"] == 2_000_000


def test_mistral_and_anthropic_lists_are_read_too():
    assert catalog.describe({"id": "mistral-small", "name": "Mistral Small", "max_context_length": 131072,
                             "capabilities": {"function_calling": True, "vision": False}}) == {
        "label": "Mistral Small", "context": 131072, "tools": True, "vision": False}
    assert catalog.describe({"id": "claude-x", "display_name": "Claude X", "max_input_tokens": 200000,
                             "max_tokens": 64000, "capabilities": {"image_input": {"supported": True}}}) == {
        "label": "Claude X", "context": 200000, "max_output": 64000, "vision": True}


def test_a_value_out_of_bounds_is_dropped_alone():
    found = catalog.describe({"id": "x", "context_length": 100, "top_provider": {"max_completion_tokens": 4000}})
    assert found == {"max_output": 4000}


def test_unset_settings_come_from_the_provider(conf, tmp_path):
    lists = Lists()
    config = catalog.complete(conf(), tmp_path / "info.json", now=1000.0, transport=lists.transport)
    nano = config.providers["openrouter"].models["mistralai/mistral-5-nano"]
    assert (nano.label, nano.context, nano.max_output, nano.vision) == ("Mistral 5 Nano", 1_000_000, 262_144, True)
    assert (nano.cost_in, nano.cost_out, nano.cache_read_price()) == (0.042, 0.12, 0.00625)
    assert lists.asked[0].url == "https://openrouter.ai/api/v1/models"
    assert lists.asked[0].headers["authorization"] == "Bearer sk-test"
    assert config.public_models()[0]["label"] == "Mistral 5 Nano"


def test_the_file_wins_over_the_provider(conf, tmp_path):
    config = catalog.complete(conf(), tmp_path / "info.json", now=1000.0, transport=Lists().transport)
    auto = config.providers["openrouter"].models["openrouter/auto"]
    assert (auto.label, auto.max_output, auto.context) == ("Auto", 8192, 2_000_000)
    assert auto.filled == {"context", "tools"}


def test_the_list_is_kept_a_day(conf, tmp_path):
    lists, path = Lists(), tmp_path / "info.json"
    catalog.complete(conf(), path, now=1000.0, transport=lists.transport)
    catalog.complete(conf(), path, now=1000.0 + catalog.FRESH_S - 1, transport=lists.transport)
    assert len(lists.asked) == 1
    again = catalog.complete(conf(), path, now=1000.0 + catalog.FRESH_S, transport=lists.transport)
    assert len(lists.asked) == 2
    assert again.providers["openrouter"].models["mistralai/mistral-5-nano"].max_output == 262_144
    assert "mistralai/mistral-5-nano" in json.loads(path.read_text())["openai-compatible https://openrouter.ai/api/v1"]["models"]


def test_a_silent_provider_keeps_the_last_list_and_is_asked_an_hour_later(conf, tmp_path):
    path = tmp_path / "info.json"
    catalog.complete(conf(), path, now=0.0, transport=Lists().transport)
    down = Lists(status=503)
    config = catalog.complete(conf(), path, now=catalog.FRESH_S, transport=down.transport)
    assert config.providers["openrouter"].models["mistralai/mistral-5-nano"].context == 1_000_000
    catalog.complete(conf(), path, now=catalog.FRESH_S + catalog.RETRY_S - 1, transport=down.transport)
    assert len(down.asked) == 1
    catalog.complete(conf(), path, now=catalog.FRESH_S + catalog.RETRY_S, transport=down.transport)
    assert len(down.asked) == 2


def test_a_provider_that_never_answered_leaves_the_defaults(conf, tmp_path):
    config = catalog.complete(conf(), tmp_path / "info.json", now=0.0, transport=Lists(status=401).transport)
    nano = config.providers["openrouter"].models["mistralai/mistral-5-nano"]
    assert (nano.context, nano.max_output, nano.filled) == (32_768, 4_096, frozenset())
    assert config.problems == []


def test_a_name_the_provider_does_not_list_is_reported(conf, tmp_path):
    config = catalog.complete(conf(), tmp_path / "info.json", now=0.0, transport=Lists([NANO]).transport)
    assert config.problems == ["openrouter/openrouter/auto : inconnu du fournisseur, réglages du fichier seuls"]


def test_anthropic_is_asked_with_its_headers(monkeypatch, tmp_path):
    monkeypatch.setenv("TEST_ANT_KEY", "ant-test")
    lists = Lists([{"id": "claude-x", "display_name": "Claude X", "max_input_tokens": 200000, "max_tokens": 64000}])
    config = catalog.complete(cfg.parse("""
providers:
  anthropic:
    type: anthropic
    apiKey: "{env:TEST_ANT_KEY}"
    models: {claude-x: {cost_in: 2}}
"""), tmp_path / "info.json", now=0.0, transport=lists.transport)
    asked = lists.asked[0]
    assert str(asked.url) == "https://api.anthropic.com/v1/models?limit=1000"
    assert asked.headers["x-api-key"] == "ant-test" and asked.headers["anthropic-version"]
    claude = config.providers["anthropic"].models["claude-x"]
    assert (claude.label, claude.max_output, claude.cost_in) == ("Claude X", 64000, 2)


def test_load_asks_only_when_turned_on(monkeypatch, tmp_path):
    monkeypatch.setenv("TEST_OR_KEY", "sk-test")
    path = tmp_path / "providers.yaml"
    path.write_text(FILE)
    seen = []
    monkeypatch.setattr(catalog, "complete", lambda config: seen.append(config) or config)
    cfg.load(path)
    assert seen == []
    monkeypatch.setenv("ARPENT_MODEL_INFO", "1")
    assert cfg.load(path) is seen[0]


def test_an_unwritable_cache_is_not_an_error(conf, tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("")
    config = catalog.complete(conf(), blocker / "info.json", now=0.0, transport=Lists().transport)
    assert config.providers["openrouter"].models["mistralai/mistral-5-nano"].context == 1_000_000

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
        # Two entries a list may hold and that name no model: skipped.
        self.data = [NANO, ROUTER, {"name": "sans id"}, "texte"] if data is None else data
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


def test_the_list_is_kept_a_day(conf, tmp_path, monkeypatch):
    lists, path = Lists(), tmp_path / "info.json"
    catalog.complete(conf(), path, now=1000.0, transport=lists.transport)
    writes = []
    real_write = catalog._write
    monkeypatch.setattr(catalog, "_write", lambda *a: writes.append(a) or real_write(*a))
    kept = catalog.complete(conf(), path, now=1000.0 + catalog.FRESH_S - 1, transport=lists.transport)
    assert len(lists.asked) == 1 and writes == []   # read from the file, not written again
    assert kept.providers["openrouter"].models["mistralai/mistral-5-nano"].context == 1_000_000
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
    again = catalog.complete(conf(), path, now=catalog.FRESH_S + catalog.RETRY_S, transport=down.transport)
    assert len(down.asked) == 2
    assert again.providers["openrouter"].models["mistralai/mistral-5-nano"].context == 1_000_000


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


def test_whole_numbers_and_prices_are_read_strictly():
    assert catalog._int(None, "12", True, 0, 1, 7) == 1
    assert catalog._int(-5) is None
    assert catalog._per_million("0") == 0.0
    assert catalog._per_million("-1") is None and catalog._per_million("gratuit") is None
    assert catalog._per_million("0.0000000000004") == 0.0           # six decimals kept
    assert catalog._per_million("0.00000375") == 3.75


def test_a_label_keeps_what_follows_the_first_colon_and_forty_characters():
    assert catalog.describe({"name": "Mistral: Nano: 2026"})["label"] == "Nano: 2026"
    assert catalog.describe({"name": "x" * 50})["label"] == "x" * 40


def test_a_flag_that_is_not_a_boolean_is_ignored():
    assert catalog.describe({"capabilities": {"vision": "oui", "function_calling": 1}}) == {}


def test_cache_writes_are_priced_too():
    assert catalog.describe({"pricing": {"input_cache_write": "0.00000375"}}) == {"cache_write_in": 3.75}


def test_a_local_server_is_asked_without_a_key(tmp_path):
    lists = Lists([{"id": "qwen3:32b"}])
    config = catalog.complete(cfg.parse("""
providers:
  ollama: {type: openai-compatible, baseURL: "http://127.0.0.1:11434/v1", models: {"qwen3:32b": {}}}
  anthropic: {type: anthropic, baseURL: "https://anthropic.test", models: {claude-x: {}}}
"""), tmp_path / "info.json", now=0.0, transport=lists.transport)
    assert "authorization" not in lists.asked[0].headers
    assert "x-api-key" not in lists.asked[1].headers
    assert lists.asked[1].headers["anthropic-version"] == "2023-06-01"
    assert config.providers["ollama"].models["qwen3:32b"].filled == frozenset()


def test_the_lookup_has_its_own_timeout(conf, tmp_path, monkeypatch):
    made = []
    real = httpx.Client
    monkeypatch.setattr(catalog.httpx, "Client", lambda **kw: made.append(kw) or real(**kw))
    catalog.complete(conf(), tmp_path / "info.json", now=0.0, transport=Lists().transport)
    assert made[0]["timeout"] == catalog.TIMEOUT_S


def test_a_fake_provider_is_never_asked(tmp_path):
    lists, path = Lists(), tmp_path / "info.json"
    catalog.complete(cfg.parse("providers:\n  essai: {type: fake, models: {m: {}}}\n"),
                     path, now=0.0, transport=lists.transport)
    assert lists.asked == [] and not path.exists()


def test_a_failing_provider_does_not_stop_the_next_one_nor_an_unknown_model_the_next(tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_OR_KEY", "k")

    def handler(request):
        if request.url.host == "down.test":
            return httpx.Response(500)
        return httpx.Response(200, json={"data": [NANO]})
    config = catalog.complete(cfg.parse("""
providers:
  panne: {type: openai-compatible, baseURL: "https://down.test/v1", models: {m: {}}}
  openrouter:
    type: openai-compatible
    baseURL: https://openrouter.ai/api/v1
    models: {inconnu: {}, mistralai/mistral-5-nano: {}}
"""), tmp_path / "info.json", now=0.0, transport=httpx.MockTransport(handler))
    assert config.providers["openrouter"].models["mistralai/mistral-5-nano"].context == 1_000_000
    assert config.problems == ["openrouter/inconnu : inconnu du fournisseur, réglages du fichier seuls"]


def test_the_cache_goes_in_new_folders_and_a_bad_one_is_ignored(conf, tmp_path, caplog):
    path = tmp_path / "a" / "b" / "info.json"
    catalog.complete(conf(), path, now=0.0, transport=Lists().transport)
    assert path.exists()
    path.write_text("[1, 2]")
    lists = Lists()
    catalog.complete(conf(), path, now=1.0, transport=lists.transport)
    assert len(lists.asked) == 1


def test_failures_are_logged_with_where_and_why(conf, tmp_path, caplog):
    blocker = tmp_path / "file"
    blocker.write_text("")
    catalog.complete(conf(), blocker / "info.json", now=0.0, transport=Lists(status=503).transport)
    assert [r.getMessage() for r in caplog.records] == [
        "model_info: https://openrouter.ai/api/v1 n'a pas donné ses modèles (HTTPStatusError)",
        f"model_info: {blocker / 'info.json'} non écrit (FileExistsError)"]


def test_without_a_time_now_is_used(conf, tmp_path):
    path = tmp_path / "info.json"
    catalog.complete(conf(), path, transport=Lists().transport)
    assert abs(json.loads(path.read_text())["openai-compatible https://openrouter.ai/api/v1"]["at"]
               - __import__("time").time()) < 60


def test_the_switch(monkeypatch):
    monkeypatch.delenv("ARPENT_MODEL_INFO")
    assert catalog.enabled()
    monkeypatch.setenv("ARPENT_MODEL_INFO", "1")
    assert catalog.enabled()
    monkeypatch.setenv("ARPENT_MODEL_INFO", "0")
    assert not catalog.enabled()


def test_the_lists_are_kept_beside_the_data(monkeypatch, tmp_path):
    monkeypatch.setattr(catalog.paths, "data_home", lambda: tmp_path)
    assert catalog.cache_path() == tmp_path / "model_info.json"

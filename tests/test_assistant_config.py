"""providers.yaml loading (assistant/config.py)."""
from __future__ import annotations

import re

import pytest

from arpent.assistant import config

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
                         "provider": "anthropic", "tools": True, "vision": False,
                         "default": True, "price_level": 3}  # the dearest of the file: « $$$ », never its prices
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
    monkeypatch.setenv("ARPENT_PROVIDERS", str(tmp_path / "absent.yaml"))
    c = config.load()
    assert c.providers == {} and "assistant désactivé" in c.problems[0]
    assert c.public_models() == []


def test_the_example_file_is_valid(monkeypatch):
    from pathlib import Path

    for var in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.setenv(var, "x")
    c = config.load(Path(__file__).parent.parent / "deploy" / "providers.example.yaml")
    assert c.problems == [] and c.default_model in c.model_ids()


RENAMABLE = """\
# Les modèles du site
providers:
  openrouter:
    type: fake
    models:
      meta/muse-ember-1.1:free: {label: Muse, context: 64000}   # gratuit
      "other:free": {label: Autre}
  local:
    type: fake
    models:
      meta/muse-ember-1.1:free: {label: Local}
default_model: openrouter/meta/muse-ember-1.1:free
council_model: 'openrouter/meta/muse-ember-1.1:free'  # spécialistes
"""


def test_renaming_a_model_keeps_its_settings_and_the_comments():
    text = config.rename_model(RENAMABLE, "openrouter", "meta/muse-ember-1.1:free",
                               "meta/muse-ember-1.1")
    assert text.startswith("# Les modèles du site\n")
    assert '"meta/muse-ember-1.1": {label: Muse, context: 64000}   # gratuit' in text
    assert "council_model: \"openrouter/meta/muse-ember-1.1\"  # spécialistes" in text
    cfg = config.parse(text)
    assert cfg.model_ids() == ["openrouter/meta/muse-ember-1.1", "openrouter/other:free",
                               "local/meta/muse-ember-1.1:free"]  # the other provider's is kept
    assert cfg.providers["openrouter"].models["meta/muse-ember-1.1"].context == 64000
    assert cfg.default_model == cfg.council_model == "openrouter/meta/muse-ember-1.1"


def test_renaming_a_quoted_model_of_the_second_provider():
    text = config.rename_model(RENAMABLE, "openrouter", "other:free", "other")
    assert '      "other": {label: Autre}\n' in text
    text = config.rename_model(RENAMABLE, "local", "meta/muse-ember-1.1:free", "x")
    assert config.parse(text).model_ids()[-1] == "local/x"
    assert "default_model: openrouter/meta/muse-ember-1.1:free" in text


@pytest.mark.parametrize("provider, old, new, why", [
    ("openrouter", "nope", "x", "modèle introuvable dans le fichier"),
    ("ollama", "meta/muse-ember-1.1:free", "x", "modèle introuvable dans le fichier"),
    ("openrouter", "meta/muse-ember-1.1:free", "bad name", "nom de modèle invalide"),
    ("openrouter", "meta/muse-ember-1.1:free", "-x", "nom de modèle invalide"),
    ("openrouter", "meta/muse-ember-1.1:free", "other:free", "openrouter/other:free existe déjà"),
])
def test_a_rename_that_cannot_be_done_says_why(provider, old, new, why):
    with pytest.raises(ValueError, match=f"^{re.escape(why)}$"):
        config.rename_model(RENAMABLE, provider, old, new)


@pytest.mark.parametrize("text", ["", "providers: []\n", "providers:\n  p: {type: fake}\n"])
def test_a_file_without_that_model_says_so(text):
    with pytest.raises(ValueError, match="^modèle introuvable dans le fichier$"):
        config.rename_model(text, "p", "a", "b")


def test_only_the_model_key_is_renamed_whatever_its_style():
    # A model named like a provider setting, a flow-style provider, CRLF line ends.
    text = ("providers:\r\n  p:\r\n    type: fake\r\n    models:\r\n      type: {}\r\n"
            "  q: {type: fake, models: {a: {label: A}}}\r\n"
            "default_model: q/a\r\ncouncil_model: p/type\r\n")
    text = config.rename_model(text, "p", "type", "other")
    assert text == ("providers:\r\n  p:\r\n    type: fake\r\n    models:\r\n      \"other\": {}\r\n"
                    "  q: {type: fake, models: {a: {label: A}}}\r\n"
                    "default_model: q/a\r\ncouncil_model: \"p/other\"\r\n")
    text = config.rename_model(text, "q", "a", "b")
    assert '  q: {type: fake, models: {"b": {label: A}}}\r\ndefault_model: "q/b"\r\n' in text


LABELLED = """\
providers:
  p:
    type: fake
    models:
      flow: {label: Muse, context: 64000}   # gratuit
      bare: {context: 4096}
      empty: {}
      block:
        context: 8192
      "quoted": {label: 'Vieux'}
default_model: p/flow
"""


@pytest.mark.parametrize("model, line", [
    ("flow", '      flow: {label: "Gemma 3", context: 64000}   # gratuit\n'),
    ("bare", '      bare: {label: "Gemma 3", context: 4096}\n'),
    ("empty", '      empty: {label: "Gemma 3"}\n'),
    ("block", '      block:\n        label: "Gemma 3"\n        context: 8192\n'),
    ("quoted", '      "quoted": {label: "Gemma 3"}\n'),
])
def test_setting_the_label_of_each_kind_of_model(model, line):
    text = config.set_label(LABELLED, "p", model, " Gemma 3 ")
    assert line in text
    cfg = config.parse(text)
    assert cfg.providers["p"].models[model].label == "Gemma 3"
    others = {m: s for m, s in config.parse(LABELLED).providers["p"].models.items() if m != model}
    assert all(cfg.providers["p"].models[m] == s for m, s in others.items())
    assert text.count("\n") == LABELLED.count("\n") + (model == "block")


def test_a_label_keeps_its_accents_and_quotes():
    text = config.set_label(LABELLED, "p", "flow", 'Modèle "rapide"')
    assert 'flow: {label: "Modèle \\"rapide\\"", context: 64000}' in text
    assert config.parse(text).providers["p"].models["flow"].label == 'Modèle "rapide"'


@pytest.mark.parametrize("model, label, why", [
    ("flow", "  ", "le nom affiché doit faire de 1 à 40 caractères"),
    ("flow", "x" * 41, "le nom affiché doit faire de 1 à 40 caractères"),
    ("nope", "X", "modèle introuvable dans le fichier"),
])
def test_a_label_that_cannot_be_set(model, label, why):
    with pytest.raises(ValueError) as e:
        config.set_label(LABELLED, "p", model, label)
    assert str(e.value) == why


def test_a_label_of_forty_characters_is_taken():
    text = config.set_label(LABELLED, "p", "flow", "x" * 40)
    assert config.parse(text).providers["p"].models["flow"].label == "x" * 40


@pytest.mark.parametrize("model, line", [
    ("flow", '      flow: {vision: true, label: Muse, context: 64000}   # gratuit\n'),
    ("bare", '      bare: {vision: true, context: 4096}\n'),
    ("empty", '      empty: {vision: true}\n'),
    ("block", '      block:\n        vision: true\n        context: 8192\n'),
    ("quoted", '      "quoted": {vision: true, label: \'Vieux\'}\n'),
])
def test_marking_a_model_as_reading_images(model, line):
    text = config.set_vision(LABELLED, "p", model, True)
    assert line in text
    cfg = config.parse(text)
    assert cfg.providers["p"].models[model].vision is True
    others = {m: s for m, s in config.parse(LABELLED).providers["p"].models.items() if m != model}
    assert all(cfg.providers["p"].models[m] == s for m, s in others.items())


def test_an_existing_vision_setting_is_replaced_not_doubled():
    text = config.set_vision(LABELLED, "p", "flow", True)
    off = config.set_vision(text, "p", "flow", False)
    assert "      flow: {vision: false, label: Muse, context: 64000}   # gratuit\n" in off
    assert config.parse(off).providers["p"].models["flow"].vision is False
    assert config.set_vision(off, "p", "flow", True) == text


def test_the_vision_of_an_unknown_model_cannot_be_set():
    with pytest.raises(ValueError, match="^modèle introuvable dans le fichier$"):
        config.set_vision(LABELLED, "p", "nope", True)


def test_a_model_whose_settings_are_not_a_mapping_is_refused():
    with pytest.raises(ValueError, match="^réglages du modèle illisibles$"):
        config.set_label("providers:\n  p:\n    models:\n      m: ~\n", "p", "m", "X")


def test_a_model_may_write_256k_tokens(monkeypatch):
    """Mistral writes up to 256 000 tokens: the old 200 000 ceiling made such a
    file invalid, and the whole assistant with it."""
    monkeypatch.setenv("TEST_ANTHROPIC_KEY", "sk-test")
    c = config.parse(GOOD.replace("{label: Rapide, context: 32768}",
                                  "{label: Rapide, context: 262144, max_output: 256000}"))
    assert c.problems == [] and c.resolve("ollama/qwen3:32b")[3].max_output == 256_000
    with pytest.raises(ValueError):
        config.ModelSpec(max_output=1_000_001)

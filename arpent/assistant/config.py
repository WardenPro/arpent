"""`providers.yaml` — which LLMs the assistant may use, opencode-style.

    providers:
      ollama:
        type: openai-compatible          # Ollama, vLLM, LM Studio, OpenRouter, Mistral…
        baseURL: http://127.0.0.1:11434/v1
        models:
          qwen3:32b: {label: Rapide, context: 32768}
      anthropic:
        type: anthropic
        apiKey: "{env:ANTHROPIC_API_KEY}"
        models:
          claude-sonnet-5-5: {label: Approfondi, context: 200000}
    default_model: ollama/qwen3:32b
    council_model: ollama/qwen3:32b   # the specialists of the general agent (optional)

Keys are **references to environment variables**, never literals: the file
can then be committed, shown, or mounted read-only without leaking anything,
and a key never reaches the database or the browser (THREAT_MODEL T2). A
literal key is refused at load time, loudly.

A provider whose variable is missing is not an error that stops the site: it is
left out and reported (`Config.problems`), so one expired key does not take the
whole assistant down. The browser only ever sees `public_models()`.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Literal, Optional

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from .. import paths
from . import catalog

ProviderType = Literal["openai-compatible", "openai", "anthropic", "fake"]
_ENV_REF = re.compile(r"^\{env:([A-Za-z_][A-Za-z0-9_]*)\}$")
DEFAULT_URLS = {"openai": "https://api.openai.com/v1", "anthropic": "https://api.anthropic.com"}


# Prompt-cache prices when a file gives none, as multiples of the input price:
# Anthropic bills a read at 0.1x and a write at 1.25x (5-minute TTL, the only one
# the provider asks for). Opus 5.5 and Sonnet 5.5 read at 0.05x and Fable 5.x at
# 0.025x: their files set `cache_read_in`.
CACHE_READ_RATE = 0.1
CACHE_WRITE_RATE = 1.25


class ModelSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: Optional[str] = Field(None, max_length=40)
    tools: bool = True
    # It reads images: a pasted image is sent to it, not only named.
    vision: bool = False
    context: int = Field(32_768, ge=2_048, le=10_000_000)
    # Some models write up to 256 000 tokens (Mistral): the ceiling only catches typos.
    max_output: int = Field(4_096, ge=256, le=1_000_000)
    # Prices in $ per million tokens, for the « Votre mois » gauge (lot 10) and the
    # admin's cost figures. Self-hosted = 0.
    cost_in: float = Field(0.0, ge=0)
    cost_out: float = Field(0.0, ge=0)
    # Prompt-cache prices, same unit: a cached token read back, a token written.
    cache_read_in: Optional[float] = Field(None, ge=0)
    cache_write_in: Optional[float] = Field(None, ge=0)
    # The settings read from the provider (`catalog.py`) rather than the file.
    filled: frozenset[str] = Field(default_factory=frozenset, exclude=True)

    def cache_read_price(self) -> float:
        if self.cache_read_in is not None:
            return self.cache_read_in
        return self.cost_in * CACHE_READ_RATE

    def cache_write_price(self) -> float:
        if self.cache_write_in is not None:
            return self.cache_write_in
        return self.cost_in * CACHE_WRITE_RATE


class ProviderSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    type: ProviderType
    base_url: Optional[str] = Field(None, alias="baseURL")
    api_key: Optional[str] = Field(None, alias="apiKey")
    models: dict[str, ModelSpec] = Field(min_length=1)
    timeout: float = Field(120.0, gt=0, le=900)

    @field_validator("models", mode="before")
    @classmethod
    def _bare_names(cls, v: Any) -> Any:
        """`mistralai/mistral-5-nano:` alone: its settings come from the provider."""
        return {k: ({} if s is None else s) for k, s in v.items()} if isinstance(v, dict) else v

    @field_validator("api_key")
    @classmethod
    def _only_env_references(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not _ENV_REF.match(v):
            raise ValueError('apiKey must be "{env:VARIABLE}", never the key itself')
        return v

    @field_validator("base_url")
    @classmethod
    def _http_url(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not re.match(r"^https?://[^\s/]+", v):
            raise ValueError("baseURL must be an http(s) URL")
        return v.rstrip("/") if v else v

    @model_validator(mode="after")
    def _url_when_needed(self) -> ProviderSpec:
        if self.type == "openai-compatible" and not self.base_url:
            raise ValueError("an openai-compatible provider needs a baseURL")
        return self

    @property
    def url(self) -> str:
        return self.base_url or DEFAULT_URLS.get(self.type, "")

    @property
    def env_var(self) -> Optional[str]:
        m = _ENV_REF.match(self.api_key or "")
        return m.group(1) if m else None

    def key(self) -> Optional[str]:
        """The secret, read at call time so a rotated key needs no restart."""
        return os.environ.get(self.env_var) if self.env_var else None


class Config(BaseModel):
    model_config = ConfigDict(extra="forbid")

    providers: dict[str, ProviderSpec] = Field(default_factory=dict)
    default_model: Optional[str] = None
    # The model the general agent's specialists run on (`council.py`), when a
    # conversation has not chosen one. Unset, or unavailable: the specialists run
    # on the conversation's own model, as before.
    council_model: Optional[str] = None
    problems: list[str] = Field(default_factory=list, exclude=True)

    def resolve(self, model_id: Optional[str]) -> tuple[str, ProviderSpec, str, ModelSpec]:
        """`"provider/model"` (or the default) → its specs; KeyError if unknown."""
        wanted = model_id or self.default_model or next(iter(self.model_ids()), "")
        provider, _, model = wanted.partition("/")
        spec = self.providers[provider]
        return provider, spec, model, spec.models[model]

    def model_ids(self) -> list[str]:
        return [f"{p}/{m}" for p, spec in self.providers.items() for m in spec.models]

    def price_levels(self) -> dict[str, int]:
        """Each model's relative price, 0 (free) to 3 (the dearest): the picker shows
        « $ », « $$ », « $$$ » rather than the prices, which stay on the server. A model
        costs input plus output per million tokens, and each level is a third of the
        dearest model's cost."""
        prices = {f"{p}/{m}": ms.cost_in + ms.cost_out
                  for p, spec in self.providers.items() for m, ms in spec.models.items()}
        top = max(prices.values(), default=0.0)
        return {mid: 0 if price <= 0 else min(3, 1 + int(3 * price / top))
                for mid, price in prices.items()}

    def public_models(self) -> list[dict[str, Any]]:
        """What the model picker may show: no URL, no key, no variable name, no price."""
        default = self.default_model or next(iter(self.model_ids()), None)
        levels = self.price_levels()
        return [
            {"id": f"{p}/{m}", "label": ms.label or m, "provider": p, "tools": ms.tools,
             "vision": ms.vision,
             "default": f"{p}/{m}" == default, "price_level": levels[f"{p}/{m}"]}
            for p, spec in self.providers.items() for m, ms in spec.models.items()
        ]


def config_path() -> Path:
    return Path(os.environ.get("ARPENT_PROVIDERS", str(paths.data_home() / "providers.yaml"))).expanduser()


def parse(text: str) -> Config:
    """Validate a providers file; providers whose key is unset are set aside."""
    raw = yaml.safe_load(text) or {}
    if not isinstance(raw, dict):
        raise ValueError("providers.yaml must be a mapping")
    config = Config.model_validate(raw)
    for name, spec in list(config.providers.items()):
        if spec.env_var and not os.environ.get(spec.env_var):
            config.problems.append(f"{name} : variable {spec.env_var} absente, fournisseur ignoré")
            del config.providers[name]
    if config.default_model and config.default_model not in config.model_ids():
        config.problems.append(f"modèle par défaut {config.default_model} indisponible")
        config.default_model = None
    if config.council_model and config.council_model not in config.model_ids():
        config.problems.append(f"modèle des spécialistes {config.council_model} indisponible")
        config.council_model = None
    return config


def load(path: Optional[Path] = None) -> Config:
    """The configured providers, or an empty config that says why."""
    path = path or config_path()
    try:
        # equivalent mutant: "UTF-8" names the same codec, and None reads the locale's, UTF-8 here
        config = parse(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Config(problems=[f"aucun fichier {path} : assistant désactivé"])
    except (yaml.YAMLError, ValidationError, ValueError) as e:
        # A broken file disables the assistant rather than the whole site; the
        # admin page (lot 10) and the startup log show the reason.
        return Config(problems=[f"{path} invalide : {_first_line(e)}"])
    if catalog.enabled():
        catalog.complete(config)
    return config


def _first_line(e: Exception) -> str:
    if isinstance(e, ValidationError):
        err = e.errors()[0]
        where = ".".join(str(p) for p in err["loc"])
        return f"{where} : {err['msg']}"[:300]
    text = str(e).strip()
    return text.splitlines()[0][:300] if text else type(e).__name__


MODEL_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,99}$")


def _child(node: Any, key: str) -> tuple[Any, Any]:
    """The key and value nodes of `key` in a composed YAML mapping, or Nones."""
    for k, v in node.value if isinstance(node, yaml.MappingNode) else ():
        if k.value == key:
            return k, v
    return None, None


def rename_model(text: str, provider: str, old: str, new: str) -> str:
    """`text` with model `old` of `provider` renamed `new`, its settings kept.

    Only that model's key changes, plus `default_model` and `council_model` when
    they name it: the parser says where each one stands, so the file keeps its
    comments and its layout. ValueError says why it cannot be done."""
    if not MODEL_NAME.match(new):
        raise ValueError("nom de modèle invalide")
    root = yaml.compose(text)
    models = _child(_child(_child(root, "providers")[1], provider)[1], "models")[1]
    key = _child(models, old)[0]
    if key is None:
        raise ValueError("modèle introuvable dans le fichier")
    if any(k.value == new for k, _ in models.value):
        raise ValueError(f"{provider}/{new} existe déjà")
    edits = [(key, new)] + [
        (ref, f"{provider}/{new}") for name in ("default_model", "council_model")
        if (ref := _child(root, name)[1]) is not None and ref.value == f"{provider}/{old}"]
    # From the end, so the positions of the edits still to make stay right.
    for node, value in sorted(edits, key=lambda e: -e[0].start_mark.index):
        text = text[:node.start_mark.index] + json.dumps(value) + text[node.end_mark.index:]
    return text


def set_label(text: str, provider: str, model: str, label: str) -> str:
    """`text` with model `model` of `provider` shown as `label` in the picker.

    Only that model's `label` changes (added when it has none); its other
    settings, the comments and the layout stay. ValueError says why not."""
    label = label.strip()
    if not 0 < len(label) <= 40:
        raise ValueError("le nom affiché doit faire de 1 à 40 caractères")
    # equivalent mutant: ensure_ascii=None is falsy too, the accents stay as they are
    return _set_setting(text, provider, model, "label", json.dumps(label, ensure_ascii=False))


def set_vision(text: str, provider: str, model: str, vision: bool) -> str:
    """`text` with model `model` of `provider` marked as reading images or not:
    a pasted image is then sent to it rather than only named. Same rules as
    `set_label`: only that setting changes."""
    return _set_setting(text, provider, model, "vision", "true" if vision else "false")


def _set_setting(text: str, provider: str, model: str, name: str, value: str) -> str:
    """`text` with setting `name` of that model written `value` (YAML already)."""
    root = yaml.compose(text)
    models = _child(_child(_child(root, "providers")[1], provider)[1], "models")[1]
    key, spec = _child(models, model)
    if key is None:
        raise ValueError("modèle introuvable dans le fichier")
    if not isinstance(spec, yaml.MappingNode):
        raise ValueError("réglages du modèle illisibles")
    elif (current := _child(spec, name)[1]) is not None:
        start, end, new = current.start_mark.index, current.end_mark.index, value
    elif spec.flow_style:  # {context: 4} → {label: "X", context: 4}
        start = end = spec.start_mark.index + 1
        new = f"{name}: {value}" + (", " if spec.value else "")
    else:  # a block mapping: a line of its own, before the first setting
        first = spec.value[0][0]
        start = end = first.start_mark.index
        new = f"{name}: {value}\n" + " " * first.start_mark.column
    return text[:start] + new + text[end:]

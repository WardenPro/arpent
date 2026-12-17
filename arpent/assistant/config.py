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

import os
import re
from pathlib import Path
from typing import Any, Literal, Optional

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from .. import paths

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
    context: int = Field(32_768, ge=2_048, le=10_000_000)
    max_output: int = Field(4_096, ge=256, le=200_000)
    # Prices in $ per million tokens, for the « Votre mois » gauge (lot 10) and the
    # admin's cost figures. Self-hosted = 0.
    cost_in: float = Field(0.0, ge=0)
    cost_out: float = Field(0.0, ge=0)
    # Prompt-cache prices, same unit: a cached token read back, a token written.
    cache_read_in: Optional[float] = Field(None, ge=0)
    cache_write_in: Optional[float] = Field(None, ge=0)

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
        return parse(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Config(problems=[f"aucun fichier {path} : assistant désactivé"])
    except (yaml.YAMLError, ValidationError, ValueError) as e:
        # A broken file disables the assistant rather than the whole site; the
        # admin page (lot 10) and the startup log show the reason.
        return Config(problems=[f"{path} invalide : {_first_line(e)}"])


def _first_line(e: Exception) -> str:
    if isinstance(e, ValidationError):
        err = e.errors()[0]
        where = ".".join(str(p) for p in err["loc"])
        return f"{where} : {err['msg']}"[:300]
    text = str(e).strip()
    return text.splitlines()[0][:300] if text else type(e).__name__


MODEL_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,99}$")


def rename_model(text: str, provider: str, old: str, new: str) -> str:
    """`text` with model `old` of `provider` renamed `new`, its settings kept.

    Only that model's key line changes, plus `default_model` and `council_model`
    when they name it: the file keeps its comments and its layout. The result is
    validated before it is returned; ValueError says why it cannot be done."""
    if not MODEL_NAME.match(new):
        raise ValueError("nom de modèle invalide")
    current = (yaml.safe_load(text) or {}).get("providers", {}).get(provider, {})
    if new in (current.get("models") or {}):
        raise ValueError(f"{provider}/{new} existe déjà")
    lines = text.splitlines(keepends=True)
    provider_key = re.compile(rf"^(\s*)[\"']?{re.escape(provider)}[\"']?\s*:")
    model_key = re.compile(rf"^(\s*)([\"']?){re.escape(old)}\2(\s*:)")
    inside: Optional[int] = None  # the provider key's indentation, once inside its block
    done = False
    for i, line in enumerate(lines):
        indent = len(line) - len(line.lstrip())
        if inside is not None and line.strip() and not line.lstrip().startswith("#") \
                and indent <= inside:
            inside = None
        if inside is None:
            m = provider_key.match(line)
            if m and indent > 0:
                inside = indent
            continue
        m = model_key.match(line)
        if m:
            lines[i] = f'{m.group(1)}"{new}"{m.group(3)}{line[m.end():]}'
            done = True
            break
    if not done:
        raise ValueError("modèle introuvable dans le fichier")
    ref = re.compile(rf"^((?:default|council)_model\s*:\s*)([\"']?){re.escape(f'{provider}/{old}')}\2(\s*(?:#.*)?)$")
    for i, line in enumerate(lines):
        body, eol = line.rstrip("\r\n"), line[len(line.rstrip("\r\n")):]
        m = ref.match(body)
        if m:
            lines[i] = f'{m.group(1)}"{provider}/{new}"{m.group(3)}{eol}'
    renamed = "".join(lines)
    raw = yaml.safe_load(renamed) or {}
    try:
        models = Config.model_validate(raw).providers[provider].models
    except (ValidationError, KeyError) as e:
        raise ValueError("le fichier ne serait plus valide") from e
    if new not in models or old in models:
        raise ValueError("le fichier ne serait plus valide")
    return renamed

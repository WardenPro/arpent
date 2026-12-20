"""What a provider says about its models, so `providers.yaml` need only name them.

    openrouter:
      type: openai-compatible
      baseURL: https://openrouter.ai/api/v1
      apiKey: "{env:OPENROUTER_API_KEY}"
      models:
        mistralai/mistral-5-nano: {}

is enough: the name, the context, the longest reply, the prices, whether it
reads images and calls tools are read from the provider's model list
(`GET /models`: OpenRouter, Mistral; `GET /v1/models`: Anthropic). A value
written in the file always wins over the one read. A provider that lists only
ids (Ollama, OpenAI) fills nothing, and the file's values or the defaults stay.

The lists are kept a day in `model_info.json`, so a restart does not wait on
the network; a provider that does not answer is asked again an hour later, and
its last good list is used meanwhile. `ARPENT_MODEL_INFO=0` turns all of it off.
"""
from __future__ import annotations

import copy
import json
import logging
import os
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

import httpx
from pydantic import ValidationError

from .. import paths

if TYPE_CHECKING:
    from .config import Config, ProviderSpec

log = logging.getLogger(__name__)

FRESH_S = 24 * 3600     # a list read is trusted this long
RETRY_S = 3600          # a provider that failed is not asked again before this
TIMEOUT_S = 8.0


def enabled() -> bool:
    return os.environ.get("ARPENT_MODEL_INFO") != "0"


def cache_path() -> Path:
    return paths.data_home() / "model_info.json"


def _int(*values: Any) -> Optional[int]:
    """The first positive whole number among `values`."""
    return next((v for v in values if type(v) is int and v > 0), None)


def _per_million(value: Any) -> Optional[float]:
    """An OpenRouter price ($ per token, as a string) in $ per million tokens."""
    try:
        price = float(value)
    except (TypeError, ValueError):
        return None
    # OpenRouter writes -1 for a router whose price depends on the model it picks;
    # the rounding drops the float noise of the product (0.042000000000000003).
    return round(price * 1_000_000, 6) if price >= 0 else None


def _flag(value: Any) -> Optional[bool]:
    return value if isinstance(value, bool) else None


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def describe(raw: dict[str, Any]) -> dict[str, Any]:
    """The `ModelSpec` settings one entry of a provider's model list gives:
    OpenRouter's, Mistral's (`max_context_length`, `capabilities`) or
    Anthropic's (`display_name`, `max_input_tokens`, `max_tokens`)."""
    from .config import ModelSpec

    caps = _dict(raw.get("capabilities"))
    modalities = _dict(raw.get("architecture")).get("input_modalities")
    params = raw.get("supported_parameters")
    price = _dict(raw.get("pricing"))
    name = raw.get("name") or raw.get("display_name")
    found: dict[str, Any] = {
        # « Mistral: Mistral 5 Nano » : the picker already groups by provider.
        "label": name.split(": ", 1)[-1].strip()[:40] if isinstance(name, str) else None,
        "context": _int(raw.get("context_length"), raw.get("max_context_length"),
                        raw.get("max_input_tokens")),
        "max_output": _int(_dict(raw.get("top_provider")).get("max_completion_tokens"),
                           raw.get("max_tokens")),
        "vision": (("image" in modalities) if isinstance(modalities, list)
                   else _flag(caps.get("vision")) if "vision" in caps
                   else _flag(_dict(caps.get("image_input")).get("supported"))),
        "tools": ("tools" in params) if isinstance(params, list) else _flag(caps.get("function_calling")),
        "cost_in": _per_million(price.get("prompt")),
        "cost_out": _per_million(price.get("completion")),
        "cache_read_in": _per_million(price.get("input_cache_read")),
        "cache_write_in": _per_million(price.get("input_cache_write")),
    }
    # Each value is checked alone: one out of bounds (a context the file would
    # refuse, an empty name) is dropped, the others stay.
    kept = {}
    for key, value in found.items():
        try:
            ModelSpec.model_validate({key: value})
        except ValidationError:
            continue
        if value is not None:
            kept[key] = value
    return kept


def _request(spec: ProviderSpec) -> tuple[str, dict[str, str]]:
    key = spec.key()
    if spec.type == "anthropic":
        return (f"{spec.url}/v1/models?limit=1000",
                # equivalent mutant: header names are not case-sensitive (httpx)
                {"anthropic-version": "2023-06-01", **({"x-api-key": key} if key else {})})
    # equivalent mutant: header names are not case-sensitive (httpx)
    return f"{spec.url}/models", ({"Authorization": f"Bearer {key}"} if key else {})


def fetch(spec: ProviderSpec, transport: Optional[httpx.BaseTransport] = None) -> dict[str, dict[str, Any]]:
    """Model id → its settings, as the provider lists them. Raises on failure."""
    url, headers = _request(spec)
    with httpx.Client(timeout=TIMEOUT_S, transport=transport) as client:
        r = client.get(url, headers=headers)
        r.raise_for_status()
        data = r.json()["data"]
    return {str(m["id"]): describe(m) for m in data if isinstance(m, dict) and m.get("id")}


def _read(path: Path) -> dict[str, Any]:
    try:
        # equivalent mutant: "UTF-8" names the same codec, and None reads the locale's, UTF-8 here
        cached = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return cached if isinstance(cached, dict) else {}


def _write(path: Path, cached: dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # equivalent mutant: "UTF-8" names the same codec, and None writes the locale's, UTF-8 here
        path.write_text(json.dumps(cached), encoding="utf-8")
    except OSError as e:  # a read-only volume: the lists are asked again next time
        log.warning("model_info: %s non écrit (%s)", path, type(e).__name__)


def models(spec: ProviderSpec, cached: dict[str, Any], now: float,
           transport: Optional[httpx.BaseTransport] = None) -> Optional[dict[str, dict[str, Any]]]:
    """The provider's list, from `cached` while fresh, else asked (and stored
    in `cached`). None when it never answered."""
    where = f"{spec.type} {spec.url}"
    entry = _dict(cached.get(where))
    last: Optional[dict[str, dict[str, Any]]] = entry.get("models")
    if entry and now - entry["at"] < (FRESH_S if entry.get("ok") else RETRY_S):
        return last
    try:
        listed = fetch(spec, transport)
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
        log.warning("model_info: %s n'a pas donné ses modèles (%s)", spec.url, type(e).__name__)
        cached[where] = {"at": now, "models": last}
        return last
    cached[where] = {"at": now, "ok": True, "models": listed}
    return listed


def complete(config: Config, path: Optional[Path] = None, now: Optional[float] = None,
             transport: Optional[httpx.BaseTransport] = None) -> Config:
    """`config` with each model's unset settings read from its provider."""
    path = path or cache_path()
    now = time.time() if now is None else now
    cached = _read(path)
    # equivalent mutant: copy.copy too, as models() replaces whole entries, never edits one
    before = copy.deepcopy(cached)
    for name, spec in config.providers.items():
        listed = models(spec, cached, now, transport) if spec.type != "fake" else None
        if not listed:
            continue
        for model, ms in list(spec.models.items()):
            known = listed.get(model)
            if known is None:
                config.problems.append(f"{name}/{model} : inconnu du fournisseur, réglages du fichier seuls")
                continue
            fill = {k: v for k, v in known.items() if k not in ms.model_fields_set}
            if fill:
                spec.models[model] = ms.model_copy(update={**fill, "filled": frozenset(fill)})
    if cached != before:
        _write(path, cached)
    return config

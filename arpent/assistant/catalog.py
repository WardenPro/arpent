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
FILLABLE = ("label", "tools", "vision", "context", "max_output",
            "cost_in", "cost_out", "cache_read_in", "cache_write_in")


def enabled() -> bool:
    return os.environ.get("ARPENT_MODEL_INFO", "1").strip().lower() not in {"0", "false", "no", "off"}


def cache_path() -> Path:
    return paths.data_home() / "model_info.json"


def _int(*values: Any) -> Optional[int]:
    for v in values:
        if isinstance(v, bool):
            continue
        try:
            n = int(v)
        except (TypeError, ValueError):
            continue
        if n > 0:
            return n
    return None


def _per_million(value: Any) -> Optional[float]:
    """An OpenRouter price ($ per token, as a string) in $ per million tokens."""
    try:
        price = float(value)
    except (TypeError, ValueError):
        return None
    # OpenRouter writes -1 for a router whose price depends on the model it picks.
    return round(price * 1_000_000, 6) if price >= 0 else None


def _flag(*values: Any) -> Optional[bool]:
    return next((v for v in values if isinstance(v, bool)), None)


def describe(raw: dict[str, Any]) -> dict[str, Any]:
    """The `ModelSpec` settings one entry of a provider's model list gives."""
    from .config import ModelSpec

    caps = raw.get("capabilities") if isinstance(raw.get("capabilities"), dict) else {}
    image = caps.get("image_input") if isinstance(caps.get("image_input"), dict) else {}
    top = raw.get("top_provider") if isinstance(raw.get("top_provider"), dict) else {}
    arch = raw.get("architecture") if isinstance(raw.get("architecture"), dict) else {}
    price = raw.get("pricing") if isinstance(raw.get("pricing"), dict) else {}
    found: dict[str, Any] = {}
    name = raw.get("name") or raw.get("display_name")
    if isinstance(name, str) and name.strip():
        # « Mistral: Mistral 5 Nano » : the picker already groups by provider.
        found["label"] = name.split(": ", 1)[-1].strip()[:40]
    found["context"] = _int(raw.get("context_length"), raw.get("max_context_length"),
                            raw.get("max_input_tokens"), top.get("context_length"))
    found["max_output"] = _int(top.get("max_completion_tokens"), raw.get("max_completion_tokens"),
                               raw.get("max_output_tokens"), raw.get("max_tokens"))
    modalities = arch.get("input_modalities")
    found["vision"] = (("image" in modalities) if isinstance(modalities, list)
                       else _flag(caps.get("vision"), image.get("supported")))
    params = raw.get("supported_parameters")
    found["tools"] = (("tools" in params) if isinstance(params, list)
                      else _flag(caps.get("function_calling")))
    for key, field in (("prompt", "cost_in"), ("completion", "cost_out"),
                       ("input_cache_read", "cache_read_in"), ("input_cache_write", "cache_write_in")):
        found[field] = _per_million(price.get(key))
    # Each value is checked alone: one out of bounds (a context the file would
    # refuse) is dropped, the others stay.
    kept = {}
    for key, value in found.items():
        if value is None:
            continue
        try:
            ModelSpec.model_validate({key: value})
        except ValidationError:
            continue
        kept[key] = value
    return kept


def _request(spec: ProviderSpec) -> tuple[str, dict[str, str]]:
    key = spec.key()
    if spec.type == "anthropic":
        headers = {"anthropic-version": "2023-06-01"}
        if key:
            headers["x-api-key"] = key
        return f"{spec.url}/v1/models?limit=1000", headers
    return f"{spec.url}/models", ({"Authorization": f"Bearer {key}"} if key else {})


def fetch(spec: ProviderSpec, transport: Optional[httpx.BaseTransport] = None) -> dict[str, dict[str, Any]]:
    """Model id → its settings, as the provider lists them. Raises on failure."""
    url, headers = _request(spec)
    with httpx.Client(timeout=TIMEOUT_S, transport=transport) as client:
        r = client.get(url, headers=headers)
        r.raise_for_status()
        data = r.json().get("data")
    if not isinstance(data, list):
        raise ValueError("la liste des modèles n'a pas de champ data")
    return {str(m["id"]): describe(m) for m in data if isinstance(m, dict) and m.get("id")}


def _read(path: Path) -> dict[str, Any]:
    try:
        cached = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return cached if isinstance(cached, dict) else {}


def _write(path: Path, cached: dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(cached, ensure_ascii=False, sort_keys=True), encoding="utf-8")
        tmp.replace(path)
    except OSError as e:  # a read-only volume: the lists are asked again next time
        log.warning("model_info: %s non écrit (%s)", path, type(e).__name__)


def models(spec: ProviderSpec, cached: dict[str, Any], now: float,
           transport: Optional[httpx.BaseTransport] = None) -> Optional[dict[str, dict[str, Any]]]:
    """The provider's list, from `cached` while fresh, else asked (and stored
    in `cached`). None when it never answered."""
    where = f"{spec.type} {spec.url}"
    entry = cached.get(where) if isinstance(cached.get(where), dict) else {}
    if entry and now - float(entry.get("at") or 0) < (FRESH_S if entry.get("ok") else RETRY_S):
        return entry.get("models")
    try:
        listed = fetch(spec, transport)
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
        log.warning("model_info: %s n'a pas donné ses modèles (%s)", spec.url, type(e).__name__)
        cached[where] = {"at": now, "ok": False, "models": entry.get("models")}
        return entry.get("models")
    cached[where] = {"at": now, "ok": True, "models": listed}
    return listed


def complete(config: Config, path: Optional[Path] = None, now: Optional[float] = None,
             transport: Optional[httpx.BaseTransport] = None) -> Config:
    """`config` with each model's unset settings read from its provider."""
    path = path or cache_path()
    now = time.time() if now is None else now
    cached = _read(path)
    before = json.dumps(cached, sort_keys=True)
    for name, spec in config.providers.items():
        if spec.type == "fake":
            continue
        listed = models(spec, cached, now, transport)
        if not listed:
            continue
        for model, ms in list(spec.models.items()):
            known = listed.get(model)
            if known is None:
                config.problems.append(f"{name}/{model} : inconnu du fournisseur, réglages du fichier seuls")
                continue
            fill = {k: v for k, v in known.items() if k in FILLABLE and k not in ms.model_fields_set}
            if fill:
                spec.models[model] = ms.model_copy(update={**fill, "filled": frozenset(fill)})
    if json.dumps(cached, sort_keys=True) != before:
        _write(path, cached)
    return config

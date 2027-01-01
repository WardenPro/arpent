"""The provider-neutral shapes the tool loop speaks.

Messages, tools and stream events are plain dataclasses here; each adapter
translates them to and from its wire format. Keeping that translation inside
the adapter is what lets one loop drive Ollama, Anthropic and OpenAI alike.
"""
from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator, Iterable
from dataclasses import dataclass, field
from typing import Any, Literal, Optional, Protocol, Union

import httpx

log = logging.getLogger(__name__)

Role = Literal["system", "user", "assistant", "tool"]

# Heads the system prompt of the loop's end-of-reply check (`loop.CHECK`): the
# scripted provider answers it without playing a turn of its script.
CHECK_MARK = "# Contrôle de fin de réponse"


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]
    # The model's raw argument text when it was not valid JSON: the loop sends
    # the error back to the model instead of guessing what it meant.
    invalid: Optional[str] = None


@dataclass(frozen=True)
class Image:
    """An image joined to a user message, for a model with vision."""
    media_type: str  # image/png, image/jpeg, image/gif, image/webp
    data: str  # base64


@dataclass
class Message:
    role: Role
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_call_id: Optional[str] = None  # role == "tool": which call this answers
    images: list[Image] = field(default_factory=list)  # role == "user" only


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass(frozen=True)
class TextDelta:
    text: str


@dataclass(frozen=True)
class Usage:
    # input_tokens counts every token read, cached or not; the two below say
    # how many of them were read from the prompt cache or written to it. Their
    # price is the model's own (`config.ModelSpec`), not the input price.
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read: int = 0
    cache_write: int = 0
    # What the provider billed for the call, in $, when it says so. None: the call is
    # priced from the file's prices instead (`config.ModelSpec`).
    cost_usd: Optional[float] = None


@dataclass(frozen=True)
class Done:
    stop_reason: str = "end"  # "end" | "tool_use" | "length" | provider-specific


Event = Union[TextDelta, ToolCall, Usage, Done]


class ProviderError(RuntimeError):
    """The provider answered with an error or broke the stream; the message
    is safe to show (no key, no URL with credentials)."""


class Provider(Protocol):
    def stream(self, messages: list[Message], tools: list[ToolSpec],
               max_tokens: int, answer_only: bool = False) -> AsyncIterator[Event]:
        """`answer_only`: the tools stay listed (the conversation holds their
        calls) but the model may not call one: it writes its answer."""
        ...


def whole_characters(text: str) -> str:
    """`text` with the two halves of a character above U+FFFF (an emoji) put back
    together, and a half without its other one removed. A stream may part them
    between two JSON chunks, or stop between them: UTF-8 cannot write what is
    left, so neither the page, the database nor the next request could."""
    try:
        text.encode()  # nearly every text
    except UnicodeEncodeError:
        # equivalent mutant (2): a codec is found whatever the case of its name
        return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "ignore")
    return text


async def whole_text(events: AsyncIterator[Event]) -> AsyncIterator[Event]:
    """The same events, no text delta with half a character: a first half at the
    end of one waits for the next, the rest goes out at once."""
    held = ""
    async for event in events:
        if not isinstance(event, TextDelta):
            yield event
            continue
        text = held + event.text
        held = text[-1:] if "\ud800" <= text[-1:] <= "\udbff" else ""
        if text := whole_characters(text.removesuffix(held)):
            yield TextDelta(text)


def parse_arguments(call_id: str, name: str, raw: str) -> ToolCall:
    """A tool call from the model's JSON argument string, tolerating the empty
    string some servers send for a call without arguments."""
    try:
        args = json.loads(raw) if raw.strip() else {}
    except json.JSONDecodeError:
        return ToolCall(call_id, name, {}, invalid=raw[:2000])
    if not isinstance(args, dict):
        return ToolCall(call_id, name, {}, invalid=raw[:2000])
    # Halves come as characters of `raw` (parted between two chunks) or as its
    # escapes: both are characters of the arguments written back out.
    # equivalent mutant: ensure_ascii=None is as falsy as False
    args = json.loads(whole_characters(json.dumps(args, ensure_ascii=False)))
    return ToolCall(call_id, name, args)


async def sse_data(lines: AsyncIterator[str]) -> AsyncIterator[str]:
    """The `data:` payloads of a server-sent-event stream (one per event)."""
    buffer: list[str] = []
    async for line in lines:
        if line.startswith("data:"):
            buffer.append(line[5:].lstrip())
        elif not line.strip() and buffer:
            yield "\n".join(buffer)
            buffer = []
    if buffer:
        yield "\n".join(buffer)


def error_text(status: int, body: bytes) -> str:
    """A short, key-free description of an HTTP error from a provider. The
    whole answer goes to the log: what the page shows is cut short, and a 400
    is only understood from what the upstream said in full."""
    log.warning("le fournisseur a répondu %s : %s", status,
                body[:4000].decode("utf-8", "replace"))
    try:
        data = json.loads(body)
        detail = data.get("error", data)
        msg = _detail(detail) if isinstance(detail, dict) else str(detail)
    except (ValueError, AttributeError):
        msg = body[:200].decode("utf-8", "replace")
    return whole_characters(f"le fournisseur a répondu {status} : {str(msg)[:500]}")


def _detail(error: dict[str, Any]) -> str:
    """The error's message, and what a router says its upstream answered:
    OpenRouter's own message is only « Provider returned error », the cause
    is in `metadata.raw`, with the model's host in `metadata.provider_name`."""
    msg = str(error.get("message") or "")
    meta = error.get("metadata")
    if not isinstance(meta, dict) or not meta.get("raw"):
        return msg
    raw = meta["raw"] if isinstance(meta["raw"], str) else json.dumps(meta["raw"], ensure_ascii=False)
    try:  # the upstream's own JSON error: its message is enough
        inner = json.loads(raw)
        inner = inner.get("error", inner) if isinstance(inner, dict) else inner
        if isinstance(inner, dict) and inner.get("message"):
            raw = str(inner["message"])
    except ValueError:
        pass
    host = f"{meta['provider_name']} : " if meta.get("provider_name") else ""
    return f"{msg} ({host}{raw[:300]})"


def transport_error(e: httpx.HTTPError, timeout: float) -> ProviderError:
    """The request never got a full answer. A model that stays silent past
    the provider's `timeout` is said to be slow, not unreachable: the first
    sends the admin to the model's load, the second to the network."""
    if isinstance(e, httpx.TimeoutException):
        return ProviderError(f"le modèle n'a pas répondu à temps (délai de {timeout:g} s dépassé)")
    return ProviderError(f"fournisseur injoignable : {type(e).__name__}")


def system_text(messages: Iterable[Message]) -> str:
    return "\n\n".join(m.content for m in messages if m.role == "system")

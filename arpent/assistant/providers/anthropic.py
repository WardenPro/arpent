"""Anthropic Messages API, streamed, with `tool_use` blocks.

Prompt caching: an agent turn re-sends the whole conversation at every model
call (up to `loop.MAX_MODEL_CALLS`), and the rules, the memory block and the
earlier turns at every new message. Two cache breakpoints, on the system
prompt and on the last message, make each call read that prefix from the
cache, at a fraction of the input price (a tenth on most models: the file's
`cache_read_in` says the real one) instead of paying it again.
"""
from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any, Optional

import httpx

from ..config import ProviderSpec
from .base import (
    Done,
    Event,
    Message,
    ProviderError,
    TextDelta,
    ToolSpec,
    Usage,
    error_text,
    parse_arguments,
    sse_data,
    system_text,
    transport_error,
    whole_text,
)

API_VERSION = "2023-06-01"
CACHE = {"type": "ephemeral"}
STOP = {"end_turn": "end", "tool_use": "tool_use", "max_tokens": "length", "stop_sequence": "end"}


def _blocks(m: Message) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = [{"type": "text", "text": m.content}] if m.content else []
    blocks += [{"type": "tool_use", "id": c.id, "name": c.name, "input": c.arguments}
               for c in m.tool_calls]
    return blocks


def wire_messages(messages: list[Message]) -> list[dict[str, Any]]:
    """Tool results travel as `tool_result` blocks in a *user* turn, and
    consecutive results must share that turn — the API rejects two user
    messages in a row."""
    out: list[dict[str, Any]] = []
    for m in messages:
        if m.role == "system":
            continue
        if m.role == "tool":
            block = {"type": "tool_result", "tool_use_id": m.tool_call_id, "content": m.content}
            if out and out[-1]["role"] == "user" and isinstance(out[-1]["content"], list):
                out[-1]["content"].append(block)
            else:
                out.append({"role": "user", "content": [block]})
        elif m.role == "assistant":
            out.append({"role": "assistant", "content": _blocks(m)})
        else:
            # The images first, then the words that speak of them.
            blocks: list[dict[str, Any]] = [
                *({"type": "image", "source": {"type": "base64", "media_type": i.media_type,
                                               "data": i.data}} for i in m.images),
                {"type": "text", "text": m.content}]
            if out and out[-1]["role"] == "user" and isinstance(out[-1]["content"], list):
                # Text after tool results (a note, or the next question after a turn
                # that ended on them) joins their turn: never two user turns in a row.
                out[-1]["content"].extend(blocks)
            else:
                out.append({"role": "user", "content": blocks if m.images else m.content})
    return out


def mark_cache(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A cache breakpoint on the last block of the last message: the next
    call, which repeats all of it, reads it back from the cache."""
    if not messages:
        return messages
    last = messages[-1]
    content = last["content"]
    if isinstance(content, str):
        content = [{"type": "text", "text": content}] if content else []
    if content:
        content = [*content[:-1], {**content[-1], "cache_control": CACHE}]
        messages[-1] = {**last, "content": content}
    return messages


class AnthropicProvider:
    def __init__(self, spec: ProviderSpec, model: str,
                 transport: Optional[httpx.AsyncBaseTransport] = None) -> None:
        self.spec, self.model, self.transport = spec, model, transport

    def _request(self, messages: list[Message], tools: list[ToolSpec],
                 max_tokens: int, answer_only: bool = False) -> dict[str, Any]:
        body: dict[str, Any] = {"model": self.model, "max_tokens": max_tokens, "stream": True,
                                "messages": mark_cache(wire_messages(messages))}
        if system := system_text(messages):
            # Tools come before the system prompt in the cached prefix: this
            # one breakpoint covers both.
            body["system"] = [{"type": "text", "text": system, "cache_control": CACHE}]
        if tools:
            body["tools"] = [{"name": t.name, "description": t.description,
                              "input_schema": t.input_schema} for t in tools]
            if answer_only:
                body["tool_choice"] = {"type": "none"}
        return body

    async def stream(self, messages: list[Message], tools: list[ToolSpec],
                     max_tokens: int = 4096, answer_only: bool = False) -> AsyncIterator[Event]:
        headers = {"x-api-key": self.spec.key() or "", "anthropic-version": API_VERSION}
        async with httpx.AsyncClient(timeout=self.spec.timeout, transport=self.transport) as client:
            try:
                async with client.stream("POST", f"{self.spec.url}/v1/messages",
                                         json=self._request(messages, tools, max_tokens, answer_only),
                                         headers=headers) as resp:
                    if resp.status_code >= 400:
                        raise ProviderError(error_text(resp.status_code, await resp.aread()))
                    async for event in whole_text(_events(resp.aiter_lines())):
                        yield event
            except httpx.HTTPError as e:
                raise transport_error(e, self.spec.timeout) from e


async def _events(lines: AsyncIterator[str]) -> AsyncIterator[Event]:
    tool: Optional[dict[str, str]] = None
    stop, tokens_in, cache_read, cache_write = "end", 0, 0, 0
    async for data in sse_data(lines):
        ev = json.loads(data)
        kind = ev.get("type")
        if kind == "error":
            raise ProviderError(error_text(200, data.encode()))
        if kind == "message_start":
            usage = ev["message"].get("usage", {})
            cache_read = usage.get("cache_read_input_tokens") or 0
            cache_write = usage.get("cache_creation_input_tokens") or 0
            # input_tokens leaves the cached part out: added back, so quotas
            # in tokens keep counting everything the model read.
            tokens_in = (usage.get("input_tokens") or 0) + cache_read + cache_write
        elif kind == "content_block_start" and ev["content_block"]["type"] == "tool_use":
            block = ev["content_block"]
            tool = {"id": block["id"], "name": block["name"], "args": ""}
        elif kind == "content_block_delta":
            delta = ev["delta"]
            if delta["type"] == "text_delta":
                yield TextDelta(delta["text"])
            elif delta["type"] == "input_json_delta" and tool is not None:
                tool["args"] += delta.get("partial_json", "")
        elif kind == "content_block_stop" and tool is not None:
            yield parse_arguments(tool["id"], tool["name"], tool["args"])
            tool = None
        elif kind == "message_delta":
            stop = STOP.get(ev["delta"].get("stop_reason") or "", stop)
            yield Usage(tokens_in, ev.get("usage", {}).get("output_tokens", 0),
                        cache_read, cache_write)
    yield Done(stop)

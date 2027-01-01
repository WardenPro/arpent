"""`/chat/completions` with streaming and tools: OpenAI, and everything that
speaks its dialect (Ollama, vLLM, LM Studio, OpenRouter, Mistral, Groq…)."""
from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any, Optional
from urllib.parse import urlparse

import httpx

from ..config import ProviderSpec
from .base import (
    Done,
    Event,
    Message,
    ProviderError,
    TextDelta,
    ToolCall,
    ToolSpec,
    Usage,
    error_text,
    parse_arguments,
    sse_data,
    transport_error,
    whole_text,
)

FINISH = {"stop": "end", "tool_calls": "tool_use", "length": "length"}
OPENROUTER_HOST = "openrouter.ai"
CLAUDE_ON_OPENROUTER = ("anthropic/", "~anthropic/")  # the ids OpenRouter gives Claude


def _is_openrouter(spec: ProviderSpec) -> bool:
    """Used for the request only: OpenRouter needs a marker to cache a Claude prompt."""
    return urlparse(spec.url).hostname == OPENROUTER_HOST


def _count(value: Any) -> int:
    """A token count; 0 when the server sent none, or something that is not a number."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return int(value)


def _number(value: Any) -> Optional[float]:
    """A price in dollars, when the server sent one."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _usage(u: dict[str, Any]) -> Usage:
    """A usage block as OpenAI-style servers send it. Every detail is optional: a server
    that sends none (Ollama, vLLM) gets its token counts and no bill.

    - `prompt_tokens` counts every token read, cached ones included: the convention of
      `Usage.input_tokens`, so nothing is added to it.
    - `prompt_tokens_details.cached_tokens` were read from the prompt cache;
      `cache_write_tokens` were written to it, and only models with cache write pricing
      report them.
    - `cost` is what the account was charged. OpenRouter calls it « credits » on its usage
      page and « total_cost, in USD » in its generation schema: it is taken as dollars.
    """
    details = u.get("prompt_tokens_details")
    details = details if isinstance(details, dict) else {}
    billing = u.get("cost_details")
    billing = billing if isinstance(billing, dict) else {}
    cost = _number(u.get("cost"))
    if u.get("is_byok") is True:
        cost = _byok_cost(cost, _number(billing.get("upstream_inference_cost")))
    return Usage(_count(u.get("prompt_tokens")), _count(u.get("completion_tokens")),
                 cache_read=_count(details.get("cached_tokens")),
                 cache_write=_count(details.get("cache_write_tokens")),
                 cost_usd=cost)


def _byok_cost(cost: Optional[float], upstream: Optional[float]) -> Optional[float]:
    """The bill of a call made with the caller's own provider key (`is_byok`).

    `cost` then covers only what OpenRouter bills. The provider bills the rest, and
    OpenRouter reports it as `cost_details.upstream_inference_cost`, « the actual cost
    charged by the upstream AI provider ». The call costs their sum. Without that figure
    (or without `cost`) the cost is unknown: None, and the price comes from the file.
    Source, OpenRouter's usage accounting page:
    https://openrouter.ai/docs/cookbook/administration/usage-accounting
    The wording is not yet checked against a live BYOK response.
    """
    if cost is None or upstream is None:
        return None
    return cost + upstream


def wire_messages(messages: list[Message]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in messages:
        if m.role == "tool":
            out.append({"role": "tool", "tool_call_id": m.tool_call_id, "content": m.content})
        elif m.role == "assistant" and m.tool_calls:
            out.append({"role": "assistant", "content": m.content or None, "tool_calls": [
                {"id": c.id, "type": "function",
                 "function": {"name": c.name, "arguments": json.dumps(c.arguments)}}
                for c in m.tool_calls]})
        elif m.images:
            out.append({"role": m.role, "content": [
                *({"type": "image_url",
                   "image_url": {"url": f"data:{i.media_type};base64,{i.data}"}}
                  for i in m.images),
                {"type": "text", "text": m.content}]})
        else:
            out.append({"role": m.role, "content": m.content})
    return out


def wire_tools(tools: list[ToolSpec]) -> list[dict[str, Any]]:
    return [{"type": "function", "function": {
        "name": t.name, "description": t.description, "parameters": t.input_schema}}
        for t in tools]


class _Calls:
    """Tool calls arrive in fragments keyed by index: id and name first, the
    JSON arguments spread over many chunks."""

    def __init__(self) -> None:
        self.parts: dict[int, dict[str, str]] = {}

    def add(self, fragments: list[dict[str, Any]]) -> None:
        for f in fragments:
            slot = self.parts.setdefault(int(f.get("index", 0)), {"id": "", "name": "", "args": ""})
            slot["id"] = f.get("id") or slot["id"]
            fn = f.get("function") or {}
            slot["name"] = fn.get("name") or slot["name"]
            slot["args"] += fn.get("arguments") or ""

    def done(self) -> list[ToolCall]:
        return [parse_arguments(p["id"] or f"call_{i}", p["name"], p["args"])
                for i, p in sorted(self.parts.items())]


class OpenAICompatProvider:
    def __init__(self, spec: ProviderSpec, model: str,
                 transport: Optional[httpx.AsyncBaseTransport] = None) -> None:
        self.spec, self.model, self.transport = spec, model, transport

    def _request(self, messages: list[Message], tools: list[ToolSpec],
                 max_tokens: int, answer_only: bool = False) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": self.model, "messages": wire_messages(messages), "stream": True,
            "max_tokens": max_tokens, "stream_options": {"include_usage": True},
        }
        if tools:
            body["tools"] = wire_tools(tools)
            if answer_only:
                body["tool_choice"] = "none"
        if _is_openrouter(self.spec) and self.model.startswith(CLAUDE_ON_OPENROUTER):
            # OpenRouter caches a Claude prompt only when asked: this root marker asks for
            # the automatic 5-minute cache, which bills reads and writes as Anthropic does.
            body["cache_control"] = {"type": "ephemeral"}
        return body

    async def stream(self, messages: list[Message], tools: list[ToolSpec],
                     max_tokens: int = 4096, answer_only: bool = False) -> AsyncIterator[Event]:
        headers = {"Authorization": f"Bearer {key}"} if (key := self.spec.key()) else {}
        async with httpx.AsyncClient(timeout=self.spec.timeout, transport=self.transport) as client:
            try:
                async with client.stream("POST", f"{self.spec.url}/chat/completions",
                                         json=self._request(messages, tools, max_tokens, answer_only),
                                         headers=headers) as resp:
                    if resp.status_code >= 400:
                        raise ProviderError(error_text(resp.status_code, await resp.aread()))
                    async for event in whole_text(self._events(resp.aiter_lines())):
                        yield event
            except httpx.HTTPError as e:
                raise transport_error(e, self.spec.timeout) from e

    async def _events(self, lines: AsyncIterator[str]) -> AsyncIterator[Event]:
        calls, finish = _Calls(), "end"
        async for data in sse_data(lines):
            if data == "[DONE]":
                break
            chunk = json.loads(data)
            if "error" in chunk:
                raise ProviderError(error_text(200, data.encode()))
            if usage := chunk.get("usage"):
                yield _usage(usage)
            for choice in chunk.get("choices") or []:
                delta = choice.get("delta") or {}
                if text := delta.get("content"):
                    yield TextDelta(text)
                calls.add(delta.get("tool_calls") or [])
                if reason := choice.get("finish_reason"):
                    finish = FINISH.get(reason, reason)
        for call in calls.done():
            yield call
        yield Done("tool_use" if calls.parts else finish)

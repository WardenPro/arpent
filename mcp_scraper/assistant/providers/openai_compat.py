"""`/chat/completions` with streaming and tools: OpenAI, and everything that
speaks its dialect (Ollama, vLLM, LM Studio, OpenRouter, Mistral, Groq…)."""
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
    ToolCall,
    ToolSpec,
    Usage,
    error_text,
    parse_arguments,
    sse_data,
    transport_error,
)

FINISH = {"stop": "end", "tool_calls": "tool_use", "length": "length"}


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
                 max_tokens: int) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": self.model, "messages": wire_messages(messages), "stream": True,
            "max_tokens": max_tokens, "stream_options": {"include_usage": True},
        }
        if tools:
            body["tools"] = wire_tools(tools)
        return body

    async def stream(self, messages: list[Message], tools: list[ToolSpec],
                     max_tokens: int = 4096) -> AsyncIterator[Event]:
        headers = {"Authorization": f"Bearer {key}"} if (key := self.spec.key()) else {}
        async with httpx.AsyncClient(timeout=self.spec.timeout, transport=self.transport) as client:
            try:
                async with client.stream("POST", f"{self.spec.url}/chat/completions",
                                         json=self._request(messages, tools, max_tokens),
                                         headers=headers) as resp:
                    if resp.status_code >= 400:
                        raise ProviderError(error_text(resp.status_code, await resp.aread()))
                    async for event in self._events(resp.aiter_lines()):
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
                yield Usage(usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0))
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

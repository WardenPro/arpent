"""The usage block of a Chat Completions answer from OpenRouter, streamed: it comes in the
last chunk. The shapes are those quoted from OpenRouter's usage-accounting and
prompt-caching pages (verified on 09/12/2026). Other servers send no details and keep
the behaviour they had."""
from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from mcp_scraper.assistant.providers import Message, Usage, openai_compat

from .test_assistant_providers import collect, spec, sse, transport

OPENROUTER = "https://openrouter.ai/api/v1"
CLAUDE = "anthropic/claude-sonnet-5"
TEXT = {"id": "gen-1", "object": "chat.completion.chunk",
        "choices": [{"index": 0, "delta": {"content": "ok"}, "finish_reason": "stop"}]}
# The last chunk, with a cache write and a billed cost.
FINAL_WITH_WRITE = {"id": "gen-1", "object": "chat.completion.chunk", "choices": [], "usage": {
    "completion_tokens": 2, "completion_tokens_details": {"reasoning_tokens": 0},
    "cost": 0.95, "cost_details": {"upstream_inference_cost": 19},
    "prompt_tokens": 194,
    "prompt_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 100, "audio_tokens": 0},
    "total_tokens": 196}}
# A cached prompt read back, and no cost in the answer.
FINAL_READ_ONLY = {"id": "gen-2", "object": "chat.completion.chunk", "choices": [], "usage": {
    "completion_tokens": 5, "prompt_tokens": 10339,
    "prompt_tokens_details": {"cached_tokens": 10318}, "total_tokens": 10344}}


# A call made with the account's own provider key (BYOK): `cost` covers what OpenRouter
# bills, and the upstream provider's part is reported in `cost_details`.
BYOK_WITH_UPSTREAM = {"id": "gen-3", "object": "chat.completion.chunk", "choices": [], "usage": {
    "completion_tokens": 2, "prompt_tokens": 194, "is_byok": True,
    "cost": 0.25, "cost_details": {"upstream_inference_cost": 0.5},
    "prompt_tokens_details": {"cached_tokens": 0}, "total_tokens": 196}}
BYOK_WITHOUT_UPSTREAM = {"id": "gen-4", "object": "chat.completion.chunk", "choices": [], "usage": {
    "completion_tokens": 2, "prompt_tokens": 194, "is_byok": True,
    "cost": 0.25, "cost_details": {}, "total_tokens": 196}}


async def _usages(base: str, model: str, final: dict[str, Any]) -> list[Usage]:
    p = openai_compat.OpenAICompatProvider(spec("openai-compatible", baseURL=base), model,
                                           transport(sse(TEXT, final)))
    events = await collect(p, [Message("user", "Bonjour")], tools=())
    return [e for e in events if isinstance(e, Usage)]


async def test_the_last_chunk_gives_the_tokens_the_cache_write_and_the_billed_cost():
    assert await _usages(OPENROUTER, CLAUDE, FINAL_WITH_WRITE) == [
        Usage(194, 2, cache_read=0, cache_write=100, cost_usd=0.95)]


async def test_a_byok_call_is_billed_as_openrouter_plus_the_upstream_provider():
    assert await _usages(OPENROUTER, CLAUDE, BYOK_WITH_UPSTREAM) == [
        Usage(194, 2, cost_usd=0.75)]  # 0,25 $ chez OpenRouter + 0,50 $ chez le fournisseur


async def test_a_byok_call_without_the_upstream_cost_falls_back_on_the_file_prices():
    assert await _usages(OPENROUTER, CLAUDE, BYOK_WITHOUT_UPSTREAM) == [
        Usage(194, 2, cost_usd=None)]


async def test_a_cached_prompt_read_back_is_counted_and_a_missing_bill_stays_missing():
    assert await _usages(OPENROUTER, CLAUDE, FINAL_READ_ONLY) == [
        Usage(10339, 5, cache_read=10318, cache_write=0, cost_usd=None)]


async def test_a_server_that_sends_no_details_gets_its_counts_and_no_bill():
    final = {"choices": [], "usage": {"prompt_tokens": 120, "completion_tokens": 30}}
    assert await _usages("http://llm.test/v1", "qwen", final) == [Usage(120, 30)]


async def test_a_bill_is_taken_from_any_server_that_sends_one_even_when_it_is_zero():
    final = {"choices": [], "usage": {"prompt_tokens": 120, "completion_tokens": 30, "cost": 0}}
    assert await _usages("http://llm.test/v1", "qwen", final) == [
        Usage(120, 30, cost_usd=0.0)]


@pytest.mark.parametrize(("base", "model", "marked"), [
    (OPENROUTER, CLAUDE, True),
    (OPENROUTER, "~anthropic/claude-sonnet-latest", True),
    (OPENROUTER, "mistralai/mistral-medium-3", False),
    ("http://llm.test/v1", CLAUDE, False),
])
async def test_only_a_claude_on_openrouter_is_asked_for_the_cache(base, model, marked):
    seen: list[httpx.Request] = []
    p = openai_compat.OpenAICompatProvider(spec("openai-compatible", baseURL=base), model,
                                           transport(sse(TEXT), seen=seen))
    await collect(p, [Message("user", "Bonjour")], tools=())
    body = json.loads(seen[0].content)
    assert ("cache_control" in body) is marked
    if marked:
        assert body["cache_control"] == {"type": "ephemeral"}

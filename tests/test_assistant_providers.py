"""LLM adapters against recorded wire streams (no network): httpx.MockTransport
replays what OpenAI-style servers and Anthropic send."""
from __future__ import annotations

import json

import httpx
import pytest

from arpent.assistant.config import ProviderSpec
from arpent.assistant.providers import (
    Done,
    Message,
    TextDelta,
    ToolCall,
    ToolSpec,
    Usage,
    anthropic,
    make,
    openai_compat,
)
from arpent.assistant.providers.base import ProviderError, sse_data
from arpent.assistant.providers.fake import FakeProvider

TOOL = ToolSpec("search_cache", "Search the cache", {"type": "object", "properties": {"city": {"type": "string"}}})
HISTORY = [
    Message("system", "Tu es un assistant."),
    Message("user", "Appartements à Nancy"),
    Message("assistant", "Je cherche.", [ToolCall("c1", "search_cache", {"city": "Nancy"}),
                                         ToolCall("c2", "geocode", {"q": "Nancy"})]),
    Message("tool", '{"total": 3}', tool_call_id="c1"),
    Message("tool", '{"lat": 48.7}', tool_call_id="c2"),
]


def sse(*events, done=True):
    body = "".join(f"data: {json.dumps(e)}\n\n" for e in events)
    return body + ("data: [DONE]\n\n" if done else "")


def transport(body, status=200, seen=None):
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        return httpx.Response(status, text=body, headers={"content-type": "text/event-stream"})
    return httpx.MockTransport(handler)


async def collect(provider, messages=HISTORY, tools=(TOOL,)):
    return [e async for e in provider.stream(list(messages), list(tools), 512)]


def spec(kind, key_var=None, **kw):
    return ProviderSpec.model_validate({"type": kind, "models": {"m": {}},
                                        **({"apiKey": f"{{env:{key_var}}}"} if key_var else {}), **kw})


async def test_openai_compatible_text_tools_and_usage(monkeypatch):
    monkeypatch.setenv("TEST_OAI", "sk-oai")
    seen: list[httpx.Request] = []
    body = sse(
        {"choices": [{"delta": {"content": "Voici "}}]},
        {"choices": [{"delta": {"content": "les biens."}}]},
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_a", "function": {"name": "search_cache", "arguments": '{"ci'}}]}}]},
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": 'ty": "Nancy"}'}}]}, "finish_reason": "tool_calls"}]},
        {"choices": [], "usage": {"prompt_tokens": 120, "completion_tokens": 30}},
    )
    p = openai_compat.OpenAICompatProvider(spec("openai-compatible", "TEST_OAI", baseURL="http://llm.test/v1"), "qwen", transport(body, seen=seen))
    events = await collect(p)
    assert events == [TextDelta("Voici "), TextDelta("les biens."), Usage(120, 30),
                      ToolCall("call_a", "search_cache", {"city": "Nancy"}), Done("tool_use")]
    req = seen[0]
    assert str(req.url) == "http://llm.test/v1/chat/completions"
    assert req.headers["authorization"] == "Bearer sk-oai"
    sent = json.loads(req.content)
    assert sent["tools"][0]["function"]["name"] == "search_cache"
    assert [m["role"] for m in sent["messages"]] == ["system", "user", "assistant", "tool", "tool"]
    assert json.loads(sent["messages"][2]["tool_calls"][0]["function"]["arguments"]) == {"city": "Nancy"}


async def test_openai_without_key_or_tools_and_bad_arguments():
    seen: list[httpx.Request] = []
    body = sse({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "x", "function": {"name": "geocode", "arguments": "{oops"}}]}}]},
               {"choices": [{"delta": {}, "finish_reason": "length"}]})
    p = openai_compat.OpenAICompatProvider(spec("openai-compatible", baseURL="http://llm.test/v1"), "m", transport(body, seen=seen))
    events = await collect(p, [Message("user", "hi")], tools=())
    assert "authorization" not in seen[0].headers and "tools" not in json.loads(seen[0].content)
    call = events[0]
    assert isinstance(call, ToolCall) and call.invalid == "{oops" and call.arguments == {}
    assert events[-1] == Done("tool_use")


async def test_openai_plain_finish():
    body = sse({"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]})
    p = openai_compat.OpenAICompatProvider(spec("openai"), "m", transport(body))
    assert (await collect(p))[-1] == Done("end")
    assert p.spec.url == "https://api.openai.com/v1"


@pytest.mark.parametrize("kind", ["openai-compatible", "anthropic"])
async def test_http_errors_become_safe_provider_errors(kind, monkeypatch):
    monkeypatch.setenv("K", "sk-secret-value")
    body = json.dumps({"error": {"message": "invalid model"}})
    cls = anthropic.AnthropicProvider if kind == "anthropic" else openai_compat.OpenAICompatProvider
    p = cls(spec(kind, "K", baseURL="http://llm.test/v1"), "m", transport(body, status=400))
    with pytest.raises(ProviderError) as e:
        await collect(p)
    assert "400" in str(e.value) and "invalid model" in str(e.value)
    assert "sk-secret" not in str(e.value)


@pytest.mark.parametrize("kind", ["openai-compatible", "anthropic"])
async def test_unreachable_provider(kind):
    def boom(request):
        raise httpx.ConnectError("refused")
    cls = anthropic.AnthropicProvider if kind == "anthropic" else openai_compat.OpenAICompatProvider
    p = cls(spec(kind, baseURL="http://llm.test/v1"), "m", httpx.MockTransport(boom))
    with pytest.raises(ProviderError, match="injoignable"):
        await collect(p)


@pytest.mark.parametrize("kind", ["openai-compatible", "anthropic"])
async def test_a_slow_provider_is_called_slow_not_unreachable(kind):
    def silent(request):
        raise httpx.ReadTimeout("no answer")
    cls = anthropic.AnthropicProvider if kind == "anthropic" else openai_compat.OpenAICompatProvider
    p = cls(spec(kind, baseURL="http://llm.test/v1", timeout=30), "m", httpx.MockTransport(silent))
    with pytest.raises(ProviderError, match=r"^le modèle n'a pas répondu à temps \(délai de 30 s dépassé\)$"):
        await collect(p)


async def test_an_error_inside_the_stream():
    p = openai_compat.OpenAICompatProvider(spec("openai"), "m", transport(sse({"error": {"message": "overloaded"}})))
    with pytest.raises(ProviderError, match="overloaded"):
        await collect(p)
    a = anthropic.AnthropicProvider(spec("anthropic"), "m", transport(sse({"type": "error", "error": {"message": "overloaded"}}, done=False)))
    with pytest.raises(ProviderError, match="overloaded"):
        await collect(a)


async def test_anthropic_stream(monkeypatch):
    monkeypatch.setenv("TEST_ANT", "sk-ant")
    seen: list[httpx.Request] = []
    body = sse(
        {"type": "message_start", "message": {"usage": {"input_tokens": 200}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Je regarde."}},
        {"type": "content_block_stop", "index": 0},
        {"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "id": "toolu_1", "name": "search_cache", "input": {}}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": '{"city":'}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": ' "Nancy"}'}},
        {"type": "content_block_stop", "index": 1},
        {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 40}},
        {"type": "message_stop"}, done=False,
    )
    p = anthropic.AnthropicProvider(spec("anthropic", "TEST_ANT"), "claude-x", transport(body, seen=seen))
    events = await collect(p)
    assert events == [TextDelta("Je regarde."), ToolCall("toolu_1", "search_cache", {"city": "Nancy"}),
                      Usage(200, 40), Done("tool_use")]
    req = seen[0]
    assert str(req.url) == "https://api.anthropic.com/v1/messages"
    assert req.headers["x-api-key"] == "sk-ant" and req.headers["anthropic-version"]
    sent = json.loads(req.content)
    # Two cache breakpoints: the system prompt (tools included) and the last message.
    assert sent["system"] == [{"type": "text", "text": "Tu es un assistant.",
                               "cache_control": {"type": "ephemeral"}}]
    assert sent["messages"][2]["content"][-1]["cache_control"] == {"type": "ephemeral"}
    assert "cache_control" not in sent["messages"][2]["content"][0]
    assert [m["role"] for m in sent["messages"]] == ["user", "assistant", "user"]
    # Both tool results share one user turn.
    assert [b["tool_use_id"] for b in sent["messages"][2]["content"]] == ["c1", "c2"]
    assert sent["messages"][1]["content"][1] == {"type": "tool_use", "id": "c1", "name": "search_cache", "input": {"city": "Nancy"}}
    assert sent["tools"][0]["input_schema"]["type"] == "object"


async def test_fake_provider_plays_its_script(tmp_path, monkeypatch):
    script = [{"text": "Je cherche", "tool_calls": [{"name": "search_cache", "arguments": {"city": "Nancy"}}]},
              {"text": "Trois biens."}, {"error": "panne"}]
    path = tmp_path / "s.json"
    path.write_text(json.dumps(script))
    monkeypatch.setenv("ARPENT_FAKE_LLM_SCRIPT", str(path))
    fake = make(spec("fake"), "m")
    assert isinstance(fake, FakeProvider)
    first = await collect(fake)
    assert [e for e in first if isinstance(e, TextDelta)] == [TextDelta("Je "), TextDelta("cherche")]
    assert first[-1] == Done("tool_use")
    assert (await collect(fake))[-1] == Done("end")
    with pytest.raises(ProviderError, match="panne"):
        await collect(fake)
    assert len(fake.seen) == 3


async def test_fake_provider_writes_at_the_pace_of_its_script(monkeypatch):
    waits = []

    async def sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr("arpent.assistant.providers.fake.asyncio.sleep", sleep)
    fake = FakeProvider([{"text": "Trois biens.", "pace_s": 0.3}, {"text": "Voilà tout."}])
    await collect(fake)
    assert waits == [0.3, 0.3]
    await collect(fake)
    assert waits == [0.3, 0.3]  # no pace given: all at once


def test_factory_and_sse_parser():
    assert isinstance(make(spec("anthropic"), "m"), anthropic.AnthropicProvider)
    assert isinstance(make(spec("openai"), "m"), openai_compat.OpenAICompatProvider)

    async def lines():
        for line in ["event: x", "data: a", "data: b", "", ": comment", "data: c"]:
            yield line

    async def run():
        return [d async for d in sse_data(lines())]

    import asyncio
    assert asyncio.run(run()) == ["a\nb", "c"]


async def test_anthropic_cache_usage_counts_every_token_read(monkeypatch):
    monkeypatch.setenv("TEST_ANT", "sk-ant")
    body = sse(
        {"type": "message_start", "message": {"usage": {
            "input_tokens": 50, "cache_read_input_tokens": 9000,
            "cache_creation_input_tokens": 1000}}},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 7}},
        done=False,
    )
    p = anthropic.AnthropicProvider(spec("anthropic", "TEST_ANT"), "claude-x", transport(body))
    events = await collect(p, [Message("user", "Bonjour")])
    assert Usage(10050, 7, cache_read=9000, cache_write=1000) in events


def test_mark_cache_turns_a_plain_message_into_a_block():
    out = anthropic.mark_cache([{"role": "user", "content": "Bonjour"}])
    assert out == [{"role": "user", "content": [
        {"type": "text", "text": "Bonjour", "cache_control": {"type": "ephemeral"}}]}]
    assert anthropic.mark_cache([]) == []
    # An empty assistant message gets no breakpoint (the API refuses an empty block).
    assert anthropic.mark_cache([{"role": "assistant", "content": []}]) == [
        {"role": "assistant", "content": []}]


async def test_an_answer_only_call_keeps_the_tools_and_forbids_them(monkeypatch):
    """The last call of a turn: the history holds tool calls, so the tools stay
    listed (Anthropic refuses tool blocks without them), but none may be called."""
    monkeypatch.setenv("TEST_OAI", "sk-oai")
    monkeypatch.setenv("TEST_ANT", "sk-ant")
    oai = sse({"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]})
    ant = sse({"type": "message_stop"}, done=False)
    for build, body, choice in (
            (lambda t: openai_compat.OpenAICompatProvider(
                spec("openai-compatible", "TEST_OAI", baseURL="http://llm.test/v1"), "m", t),
             oai, "none"),
            (lambda t: anthropic.AnthropicProvider(spec("anthropic", "TEST_ANT"), "m", t),
             ant, {"type": "none"})):
        for answer_only, expected in ((True, choice), (False, None)):
            seen: list[httpx.Request] = []
            p = build(transport(body, seen=seen))
            [e async for e in p.stream(list(HISTORY), [TOOL], 512, answer_only=answer_only)]
            sent = json.loads(seen[0].content)
            assert sent["tools"] and sent.get("tool_choice") == expected
        # No tool listed: nothing to forbid.
        seen = []
        p = build(transport(body, seen=seen))
        [e async for e in p.stream(list(HISTORY), [], 512, answer_only=True)]
        assert "tool_choice" not in json.loads(seen[0].content)

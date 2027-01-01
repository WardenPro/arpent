"""An emoji cut in two by a model's stream: its halves in two JSON chunks, or one
half and then nothing. UTF-8 cannot write half a character: the page's stream
broke, the answer was not stored, and a tool call kept with it made Anthropic's
requests of the conversation fail from then on."""
from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
from hypothesis import example, given, strategies as st

from arpent.appdb.models import ChatMessage
from arpent.assistant import service
from arpent.assistant.providers import Done, Message, TextDelta, ToolCall, anthropic, openai_compat
from arpent.assistant.providers.base import ProviderError, error_text, whole_text
from tests.test_api_chats import ALONE, app_with, events, login
from tests.test_assistant_providers import collect, spec

# json.dumps writes each half as its escape: the wire carries what a model sends.
HIGH, LOW, WAVE = "\ud83c", "\udf0a", "\U0001f30a"
KINDS = ["openai-compatible", "anthropic"]


def wire(kind: str, text: tuple[str, ...] = (), arguments: tuple[str, ...] = ()) -> str:
    sent: list[dict[str, Any]] = []
    if kind == "anthropic":
        sent += [{"type": "content_block_delta", "delta": {"type": "text_delta", "text": t}}
                 for t in text]
        if arguments:
            sent.append({"type": "content_block_start",
                         "content_block": {"type": "tool_use", "id": "c1", "name": "geocode"}})
            sent += [{"type": "content_block_delta",
                      "delta": {"type": "input_json_delta", "partial_json": a}} for a in arguments]
            sent.append({"type": "content_block_stop"})
    else:
        sent += [{"choices": [{"delta": {"content": t}}]} for t in text]
        sent += [{"choices": [{"delta": {"tool_calls": [
            {"index": 0, "id": "c1" if not i else "",
             "function": {"name": "geocode" if not i else "", "arguments": a}}]}}]}
            for i, a in enumerate(arguments)]
    return "".join(f"data: {json.dumps(e)}\n\n" for e in sent)


def provider(kind: str, handler):
    cls = (anthropic.AnthropicProvider if kind == "anthropic"
           else openai_compat.OpenAICompatProvider)
    return cls(spec(kind, baseURL="http://llm.test"), "m", httpx.MockTransport(handler))


def answering(kind: str, body: str):
    return provider(kind, lambda _: httpx.Response(200, text=body))


@pytest.mark.parametrize("kind", KINDS)
async def test_halves_in_two_chunks_are_joined_and_a_lone_one_dropped(kind):
    body = wire(kind, text=("Vue " + HIGH, LOW + " mer. " + HIGH))

    got = await collect(answering(kind, body))

    assert [e.text for e in got if isinstance(e, TextDelta)] == ["Vue ", WAVE + " mer. "]
    assert isinstance(got[-1], Done)


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("arguments, place", [
    (('{"place": "Vue ' + HIGH, LOW + '"}'), "Vue " + WAVE),  # characters, parted
    ((r'{"place": "Vue \ud8', r'3c"}'), "Vue "),  # the model's own escape, alone
    ((r'{"place": "Vue \ud83c', r'\udf0a"}'), "Vue " + WAVE),
])
async def test_the_arguments_of_a_tool_call_are_whole(kind, arguments, place):
    got = await collect(answering(kind, wire(kind, arguments=arguments)))

    assert [e for e in got if isinstance(e, ToolCall)] == [ToolCall("c1", "geocode",
                                                                    {"place": place})]


@pytest.mark.parametrize("kind", KINDS)
async def test_the_error_of_a_provider_is_whole(kind):
    body = f"data: {json.dumps({'type': 'error', 'error': {'message': 'Trop long ' + HIGH}})}\n\n"

    with pytest.raises(ProviderError) as refused:
        await collect(answering(kind, body))

    assert str(refused.value) == "le fournisseur a répondu 200 : Trop long "


def test_a_long_error_of_a_provider_is_cut_short():
    assert error_text(400, b'{"error": {"message": "' + b"x" * 600 + b'"}}') == (
        "le fournisseur a répondu 400 : " + "x" * 500)


@given(st.lists(st.lists(st.sampled_from([HIGH, LOW, WAVE, "é", "a"]) | st.characters())
                .map("".join)))
@example([HIGH, "", LOW])
@example(["a" + HIGH, HIGH + LOW])
@example(["\ud800", "\udc00"])  # the first and the last of the first halves
@example(["\udbff", "\udfff"])
def test_however_a_text_is_parted_what_is_written_is_the_same(deltas):
    async def sent():
        for text in deltas:
            yield TextDelta(text)

    async def read() -> list[str]:
        return [e.text async for e in whole_text(sent())]

    got = asyncio.run(read())

    # The whole text read at once: pairs joined, lone halves gone.
    assert "".join(got) == "".join(deltas).encode("utf-16-le", "surrogatepass").decode(
        "utf-16-le", "ignore")
    assert all(got)


@pytest.mark.parametrize("kind", KINDS)
def test_the_answer_reaches_the_page_the_database_and_the_next_request(kind):
    asked: list[bytes] = []
    replies = [wire(kind, arguments=(r'{"place": "Nancy \ud83c"}',)),
               wire(kind, text=("Vue " + HIGH, LOW + " mer." + HIGH))]

    def handler(request: httpx.Request) -> httpx.Response:
        if "Contrôle de fin de réponse" in request.content.decode():
            return httpx.Response(200, text=wire(kind, text=("NON",)))
        asked.append(request.content)
        return httpx.Response(200, text=replies.pop(0) if replies else wire(kind, text=("Oui.",)))

    @asynccontextmanager
    async def no_tools(policy):  # the call is answered « unavailable »: no network
        yield None

    app, _ = app_with([], tools=no_tools)
    app.state.assistant.provider_for = lambda s, m: provider(kind, handler)
    with login(app, "a@x.fr") as c:
        chat = c.post("/api/v1/chats", json=ALONE).json()["id"]
        url = f"/api/v1/chats/{chat}/messages"

        first = events(c.post(url, json={"text": "Une vue ?"}))
        second = events(c.post(url, json={"text": "Encore ?"}))
        shown = c.get(f"/api/v1/chats/{chat}").json()["messages"]

    assert "".join(d["text"] for t, d in first if t == "token") == f"Vue {WAVE} mer."
    assert [t for t, _ in first][-1] == "done" and [t for t, _ in second][-1] == "done"
    assert [m["content"] for m in shown][1] == f"Vue {WAVE} mer."
    assert WAVE in asked[-1].decode()


def test_a_call_stored_with_half_an_emoji_is_read_without_it():
    row = ChatMessage(role="assistant", content="", tool_calls=json.dumps(
        [{"id": "c1", "name": "geocode", "arguments": {"place": "Nancy " + HIGH}}]))

    assert service.to_message(row) == Message("assistant", "",
                                              [ToolCall("c1", "geocode", {"place": "Nancy "})])

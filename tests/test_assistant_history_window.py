"""« continue » after a long turn: the model still sees what to continue.

One turn of many tool calls filled the last `HISTORY_LIMIT` messages by itself;
the window then started on a tool result, `history` dropped everything up to
the next question, and the model answered « je n'ai pas le contexte »."""
from __future__ import annotations

import json

import pytest

from arpent.api import main
from arpent.appdb import db
from arpent.appdb.models import Agent, Chat, ChatMessage
from arpent.assistant import agents, loop, service
from arpent.assistant.providers import Message
from arpent.assistant.providers.anthropic import wire_messages

from .test_api_chats import login


def _chat(email: str = "a@x.fr") -> str:
    c = login(main.create_app(), email)
    return c.post("/api/v1/chats", json={}).json()["id"]


def _store(chat_id: str, rows: list[tuple[str, str, str | None, str | None]]) -> None:
    with db.session() as s:
        for role, content, call_id, calls in rows:
            s.add(ChatMessage(chat_id=chat_id, role=role, content=content,
                              tool_call_id=call_id, tool_calls=calls))
        s.commit()


def _long_turn(question: str, rounds: int) -> list[tuple[str, str, str | None, str | None]]:
    rows: list[tuple[str, str, str | None, str | None]] = [("user", question, None, None)]
    for i in range(rounds):
        rows.append(("assistant", "", None,
                     json.dumps([{"id": f"c{i}", "name": "get_listing", "arguments": {}}])))
        rows.append(("tool", f"fiche {i}", f"c{i}", None))
    return rows


def test_a_turn_longer_than_the_limit_keeps_its_question():
    chat_id, other = _chat(), _chat("b@x.fr")
    _store(chat_id, [("user", "vieille question", None, None), ("assistant", "vieille réponse",
                                                                  None, None)])
    turn = _long_turn("cash-flow des immeubles de Nancy ?", service.HISTORY_LIMIT)
    _store(chat_id, turn[:1])
    # Another conversation's question, stored in the middle of this turn: never ours.
    _store(other, [("user", "question d'une autre conversation", None, None)])
    _store(chat_id, turn[1:])
    _store(other, [("user", "autre question, plus tard", None, None)])
    _store(chat_id, [("user", "continue", None, None)])
    with db.session() as s:
        msgs = service.history(s, s.get(Chat, chat_id))
    users = [m.content for m in msgs if m.role == "user"]
    assert users == ["cash-flow des immeubles de Nancy ?", "continue"]
    assert sum(m.role == "tool" for m in msgs) == service.HISTORY_LIMIT


def test_a_window_already_on_a_question_is_not_widened():
    chat_id = _chat()
    _store(chat_id, [("user", "q0", None, None), ("assistant", "r0", None, None)])
    _store(chat_id, [r for i in range(1, service.HISTORY_LIMIT // 2 + 1)
                     for r in (("user", f"q{i}", None, None), ("assistant", f"r{i}", None, None))])
    with db.session() as s:
        msgs = service.history(s, s.get(Chat, chat_id))
    assert len(msgs) == 1 + service.HISTORY_LIMIT and msgs[1].content == "q1"


def test_a_window_with_no_question_starts_on_its_oldest_message():
    chat_id = _chat()
    _store(chat_id, [("assistant", "réponse orpheline", None, None)])
    with db.session() as s:
        rows = service.window(s, s.get(Chat, chat_id))
    assert [r.content for r in rows] == ["réponse orpheline"]


def test_an_empty_conversation_has_only_the_rules():
    with db.session() as s:
        msgs = service.history(s, s.get(Chat, _chat()))
    assert [m.role for m in msgs] == ["system"]


def test_a_question_after_tool_results_shares_their_turn():
    wire = wire_messages([Message("user", "q"), Message("assistant", "", []),
                          Message("tool", "r", tool_call_id="c"), Message("user", "continue")])
    assert [m["role"] for m in wire] == ["user", "assistant", "user"]
    assert wire[-1]["content"][-1] == {"type": "text", "text": "continue"}
    assert wire_messages([Message("user", "a"), Message("user", "b")])[-1]["content"] == "b"


@pytest.mark.parametrize("slug", [None, agents.GENERAL.slug, "autre"])
def test_the_prompt_is_the_one_of_this_agent_and_of_what_it_may_do(slug, monkeypatch):
    agent = slug and Agent(slug=slug, name="Zoé", instructions="Sois brève.")
    monkeypatch.setattr(loop, "system_prompt", lambda paid, *, delegate, acts: str((paid, delegate, acts)))
    general, role = slug == agents.GENERAL.slug, "\n\n# Ton rôle : Zoé\n\nSois brève." if slug else ""
    seen = []
    monkeypatch.setattr(service, "to_message",
                        lambda row, docs, *, vision, **_: seen.append(vision) or Message("user", "?"))
    chat_id = _chat()
    _store(chat_id, [("user", "?", None, None)])
    with db.session() as s:
        chat = s.get(Chat, chat_id)
        for args in ({}, {"paid": True}, {"acts": True}, {"vision": True}):
            paid, acts = args.get("paid", False), args.get("acts", False)
            first = service.history(s, chat, agent, **args)[0]
            assert (first.role, first.content) == ("system", f"({paid}, {general}, {acts}){role}")
    assert seen == [False, False, False, True]
    assert service.system_prompt(agent) == f"(False, {general}, False){role}"

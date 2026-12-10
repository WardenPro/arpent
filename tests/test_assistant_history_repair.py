"""A conversation whose turn was killed mid-answer can still be continued.

An API redeployed or restarted during a turn never runs `service.interrupted`:
the stored history kept a tool call without its result, and every later message
of that conversation failed with a 400 (« Provider returned error » through
OpenRouter)."""
from __future__ import annotations

import json

from arpent.assistant import service
from arpent.assistant.providers import Message, ToolCall
from arpent.assistant.providers.base import error_text


def shape(msgs):
    return [(m.role, m.tool_call_id or ",".join(c.id for c in m.tool_calls)) for m in msgs]


def test_a_call_left_without_its_result_is_closed_before_the_next_message():
    killed = [Message("user", "Thonon ?"),
              Message("assistant", "Je vérifie.", [ToolCall("a", "get_listing", {}),
                                                   ToolCall("b", "get_listing", {})]),
              Message("tool", "{}", tool_call_id="a"),
              # the process died here
              Message("user", "Alors ?")]
    fixed = service.well_formed(killed)
    assert shape(fixed) == [("user", ""), ("assistant", "a,b"), ("tool", "a"), ("tool", "b"),
                            ("user", "")]
    assert fixed[3].content == service.STOPPED_TOOL


def test_a_result_without_its_call_is_dropped_and_an_empty_reply_is_marked():
    msgs = [Message("user", "x"), Message("tool", "{}", tool_call_id="ghost"),
            Message("assistant", ""), Message("user", "y")]
    fixed = service.well_formed(msgs)
    assert shape(fixed) == [("user", ""), ("assistant", ""), ("user", "")]
    assert fixed[1].content == service.STOPPED_NOTE


def test_a_well_formed_conversation_is_left_alone():
    msgs = [Message("user", "x"),
            Message("assistant", "", [ToolCall("a", "dvf", {})]),
            Message("tool", "{}", tool_call_id="a"),
            Message("assistant", "Voilà."), Message("user", "merci")]
    assert service.well_formed(msgs) == msgs


def test_openrouter_s_upstream_error_is_shown_not_only_its_generic_message():
    raw = json.dumps({"type": "error", "error": {
        "type": "invalid_request_error",
        "message": "messages.3: tool_use ids were found without tool_result blocks"}})
    body = json.dumps({"error": {"code": 400, "message": "Provider returned error",
                                 "metadata": {"raw": raw, "provider_name": "Anthropic"}}})
    text = error_text(400, body.encode())
    assert text.startswith("le fournisseur a répondu 400 : Provider returned error (Anthropic : ")
    assert "tool_use ids were found without tool_result blocks" in text


def test_a_raw_upstream_error_that_is_not_json_is_kept_as_it_is():
    body = json.dumps({"error": {"message": "Provider returned error",
                                 "metadata": {"raw": "upstream timeout"}}})
    assert error_text(400, body.encode()).endswith("Provider returned error (upstream timeout)")
    plain = json.dumps({"error": {"message": "invalid model"}})
    assert error_text(400, plain.encode()) == "le fournisseur a répondu 400 : invalid model"


def test_the_provider_s_whole_answer_goes_to_the_log(caplog):
    """The page shows a cut-down message; the log keeps all of it for the admin."""
    long = "x" * 900
    body = json.dumps({"error": {"message": "Provider returned error",
                                 "metadata": {"raw": long, "provider_name": "Anthropic"}}})
    with caplog.at_level("WARNING", logger="arpent.assistant.providers.base"):
        shown = error_text(400, body.encode())
    assert long not in shown
    assert long in caplog.text and "400" in caplog.text

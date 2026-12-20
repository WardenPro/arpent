"""Earlier turns' long tool results leave the context; read_result greps them back."""
from __future__ import annotations

import json

from arpent.appdb.models import Document
from arpent.assistant import attachments, compact, mcp_bridge
from arpent.assistant.config import ModelSpec
from arpent.assistant.providers import Message, ToolCall
from arpent.assistant.service import usage_cost

BIG = json.dumps({"rows": [{"commune": f"Ville {i}", "prix_m2": 2000 + i} for i in range(200)]
                  + [{"commune": "Nancy", "prix_m2": 2650, "note": "centre"}]})


def conversation():
    return [
        Message("system", "règles"),
        Message("user", "Prix à Nancy ?"),
        Message("assistant", "", [ToolCall("t1", "dvf_stats", {"city": "Nancy"}),
                                  ToolCall("t2", "geocode", {"q": "Nancy"})]),
        Message("tool", BIG, tool_call_id="t1"),
        Message("tool", '{"lat": 48.69}', tool_call_id="t2"),
        Message("assistant", "2 650 €/m²."),
        Message("user", "Et le centre ?"),
        Message("assistant", "", [ToolCall("t3", "dvf_stats", {"city": "Nancy"})]),
        Message("tool", BIG, tool_call_id="t3"),
    ]


def test_earlier_long_results_are_stubbed_the_current_turn_is_whole():
    msgs, shelf = compact.compact(conversation())
    stub = json.loads(msgs[3].content)
    assert "dvf_stats" in stub["masque"] and 'tool_call_id="t1"' in stub["masque"]
    assert len(msgs[3].content) < 600 and msgs[3].tool_call_id == "t1"
    assert msgs[4].content == '{"lat": 48.69}'      # short: kept
    assert msgs[8].content == BIG                     # this turn: kept
    assert set(shelf.results) == {"t1"}
    # Stubbing is stable: the same history gives the same prefix (prompt cache).
    assert compact.compact(conversation())[0][3].content == msgs[3].content


def test_read_result_greps_and_reads_parts():
    _, shelf = compact.compact(conversation())
    text, ok = shelf.handle("read_result", {"tool_call_id": "t1", "query": "Nancy centre"})
    found = json.loads(text)
    assert ok and found["passages"][0]["words_found"] == 2
    assert "2650" in found["passages"][0]["excerpt"]
    text, ok = shelf.handle("read_result", {"tool_call_id": "t1", "part": 1})
    assert ok and json.loads(text)["text"] == BIG[:attachments.PART_CHARS]
    for args in ({"tool_call_id": "t3"}, {"tool_call_id": "t1", "part": 99}, {}):
        assert shelf.handle("read_result", args)[1] is False
    # A query with no word to look for reads the first part instead of failing.
    text, ok = shelf.handle("read_result", {"tool_call_id": "t1", "query": "!"})
    assert ok and json.loads(text)["part"] == 1


def test_an_unknown_id_is_answered_with_the_ids_that_exist():
    """Seen on the site: eight read_result failures in a row on guessed ids."""
    _, shelf = compact.compact(conversation())
    text, ok = shelf.handle("read_result", {"tool_call_id": "call_inventé"})
    answer = json.loads(text)
    assert not ok and answer["error"] == ("résultat inconnu : reprends un tool_call_id de cette "
                                          "liste (ceux des résultats masqués)")
    assert "résultat" in text  # written as is, not \u00e9
    assert answer["results"] == [{"tool_call_id": "t1", "tool": "dvf_stats"}]
    many = {f"c{i}": ("dossier", "x") for i in range(40)}
    listed = json.loads(compact.Shelf(many).handle("read_result", {"tool_call_id": "?"})[0])
    assert [r["tool_call_id"] for r in listed["results"]] == [f"c{i}" for i in range(10, 40)]


def test_a_short_earlier_result_is_read_whole_too():
    """Kept in the context, but asked for anyway: answered, not refused."""
    _, shelf = compact.compact(conversation())
    assert shelf.kept == (("t2", "geocode", '{"lat": 48.69}'),)
    text, ok = shelf.handle("read_result", {"tool_call_id": " t2 "})
    assert ok and json.loads(text) == {"tool_call_id": "t2", "tool": "geocode", "part": 1,
                                       "parts": 1, "text": '{"lat": 48.69}'}
    text, ok = shelf.handle("read_result", {"tool_call_id": "t1", "query": "Strasbourg"})
    assert ok and "note" in json.loads(text)


def test_documents_of_earlier_turns_are_only_referenced():
    doc = Document(id="d1", user_id="u", name="compromis.pdf", text="x" * 20_000, pages=9)
    full = attachments.frame(doc, {"id": "d1", "name": "compromis.pdf"})
    brief = attachments.frame(doc, {"id": "d1", "name": "compromis.pdf"}, brief=True)
    assert len(full) > attachments.PART_CHARS and len(brief) < 300
    assert 'id="d1"' in brief and "grep_documents" in brief


def test_cached_tokens_cost_less():
    m = ModelSpec(cost_in=3.0, cost_out=15.0)
    plain = usage_cost(m, {"input_tokens": 10_000, "output_tokens": 100})
    cached = usage_cost(m, {"input_tokens": 10_000, "output_tokens": 100,
                            "cache_read": 9_000, "cache_write": 0})
    assert round(plain, 6) == 0.0315 and round(cached, 6) == round((1000 + 900) * 3e-6 + 1.5e-3, 6)


def test_stub_fits_well_under_a_result():
    assert compact.STUB_OVER < mcp_bridge.MAX_RESULT_CHARS


async def test_a_turn_greps_an_earlier_result_back():
    from arpent.assistant import loop
    from arpent.assistant.providers.fake import FakeProvider

    msgs, shelf = compact.compact(conversation()[:7])  # the second question, unanswered
    fake = FakeProvider([
        {"tool_calls": [{"name": "read_result",
                         "arguments": {"tool_call_id": "t1", "query": "Nancy centre"}}]},
        {"text": "2 650 €/m² au centre."},
    ])
    turn = loop.Turn(fake, None, lambda ids: set(), shelf=shelf)
    events = [e async for e in loop.run(turn, msgs)]
    assert events[-1].data["text"] == "2 650 €/m² au centre."
    end = next(e.data for e in events if e.type == "tool_end")
    assert end["name"] == "read_result" and end["ok"]
    # The first call saw the stub, not the 10 kB result.
    assert all(len(m.content) < 1000 for m in fake.seen[0])


def test_a_result_without_its_call_is_named_outil_and_stubbed_as_a_tool():
    msgs = [Message("user", "a"), Message("tool", "y" * (compact.STUB_OVER + 1), tool_call_id="x1"),
            Message("tool", "court", tool_call_id="x2"), Message("user", "b")]
    out, shelf = compact.compact(msgs)
    assert out[1].role == "tool" and out[1].tool_call_id == "x1"
    assert shelf.results["x1"][0] == "outil" and shelf.kept == (("x2", "outil", "court"),)


def test_a_result_of_exactly_the_threshold_stays_whole():
    msgs = [Message("user", "a"), Message("tool", "y" * compact.STUB_OVER, tool_call_id="x1"),
            Message("user", "b")]
    out, shelf = compact.compact(msgs)
    assert out[1].content == "y" * compact.STUB_OVER and not shelf.results

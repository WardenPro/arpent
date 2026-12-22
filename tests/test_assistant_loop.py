"""The tool loop with the scripted model and the real MCP server in memory."""
from __future__ import annotations

import asyncio
import json

from mcp.shared.memory import create_connected_server_and_client_session

from arpent import playbook, server
from arpent.assistant import loop, mcp_bridge, ui_tools
from arpent.assistant.mcp_bridge import ToolBox
from arpent.assistant.providers import Message, TextDelta, Usage
from arpent.assistant.providers.base import CHECK_MARK, Done, ProviderError
from arpent.assistant.providers.fake import FakeProvider

KNOWN = {"a1", "a2"}


def exists(ids):
    return {i for i in ids if i in KNOWN}


async def play(script, toolbox=None, **kw):
    fake = FakeProvider(script)
    history = [Message("system", loop.system_prompt()), Message("user", "budget pour 3000 net ?")]
    turn = loop.Turn(fake, toolbox, exists, **kw)
    events = [e async for e in turn_events(turn, history)]
    return events, history, fake


async def turn_events(turn, history):
    async for e in loop.run(turn, history):
        yield e


def kinds(events):
    return [e.type for e in events]


async def test_budget_then_listings_card():
    script = [
        {"text": "Je calcule.", "tool_calls": [{"name": "borrowing_capacity",
                                                "arguments": {"income_monthly": 3000, "rate_pct": 3}}]},
        {"tool_calls": [{"name": "present_listings",
                         "arguments": {"title": "Annonces à Nancy", "listing_ids": ["a2", "a1", "a2"],
                                       "filters": {"city": "Nancy"}, "total": 12}}]},
        {"text": "Voici ma sélection."},
    ]
    async with create_connected_server_and_client_session(server.mcp._mcp_server) as session:
        events, history, fake = await play(script, ToolBox(session))
    assert kinds(events)[:2] == ["token", "token"]
    starts = [e.data["name"] for e in events if e.type == "tool_start"]
    assert starts == ["borrowing_capacity", "present_listings"]
    ends = [e for e in events if e.type == "tool_end"]
    assert all(e.data["ok"] for e in ends) and "price_max" in ends[0].data["preview"]
    block = next(e.data for e in events if e.type == "ui_block")
    assert block == {"type": "listings", "title": "Annonces à Nancy", "subtitle": "",
                     "listing_ids": ["a2", "a1"], "filters": {"city": "Nancy"}, "total": 12}
    assert events[-1].type == "done" and events[-1].data["text"] == "Voici ma sélection."
    # The model saw the tool result on its second call.
    assert json.loads(fake.seen[1][-1].content)["price_max"] > 0
    assert [m.role for m in history][-5:] == ["assistant", "tool", "assistant", "tool", "assistant"]


async def test_one_listings_card_per_answer():
    card = {"name": "present_listings", "arguments": {"title": "Annonces", "listing_ids": ["a1"]}}
    script = [
        {"tool_calls": [card]},
        {"tool_calls": [{**card, "arguments": {"title": "Scénarios", "listing_ids": ["a2", "a1"]}}]},
        {"text": "Classées par décote."},
    ]
    events, history, _ = await play(script)
    assert [e.data["title"] for e in events if e.type == "ui_block"] == ["Annonces"]
    ends = [e.data for e in events if e.type == "tool_end"]
    assert [e["ok"] for e in ends] == [True, False]
    assert "une seule par réponse" in json.loads(history[-2].content)["error"]
    assert events[-1].data["text"] == "Classées par décote."


async def test_a_failed_card_does_not_use_up_the_answers_card():
    script = [
        {"tool_calls": [{"name": "present_listings", "arguments": {"title": "x", "listing_ids": ["zz"]}}]},
        {"tool_calls": [{"name": "present_listings", "arguments": {"title": "y", "listing_ids": ["a1"]}}]},
        {"text": "Voilà."},
    ]
    events, _, _ = await play(script)
    assert [e.data["title"] for e in events if e.type == "ui_block"] == ["y"]


async def test_invented_ids_invalid_json_and_no_toolbox():
    script = [
        {"tool_calls": [{"name": "present_listings", "arguments": {"title": "x", "listing_ids": ["zz"]}},
                        {"name": "search_cache", "arguments": {}}]},
        {"text": "Désolé."},
    ]
    events, history, _ = await play(script)
    ends = [e.data for e in events if e.type == "tool_end"]
    assert [e["ok"] for e in ends] == [False, False]
    assert "zz" in ends[0]["preview"] and "indisponibles" in ends[1]["preview"]
    assert "ui_block" not in kinds(events)


async def test_provider_failure_and_runaway_model():
    events, _, _ = await play([{"error": "le fournisseur a répondu 401 : bad key"}])
    assert events[-1].type == "error" and "401" in events[-1].data["message"]
    loop_forever = [{"tool_calls": [{"name": "nothing_here", "arguments": {}}]}]
    events, _, fake = await play(loop_forever, max_calls=3)
    assert fake.turn == 3 and events[-1].type == "error"
    assert "3 appels" in events[-1].data["message"]


class SlowBox:
    policy = mcp_bridge.ToolPolicy()  # the site's default: no paid tool

    async def tools(self):
        return []

    async def call(self, name, args):
        if name == "crash":
            raise RuntimeError("boom")
        await asyncio.sleep(1)
        return "late", False


async def test_slow_and_broken_tools_are_answers():
    script = [{"tool_calls": [{"name": "slow", "arguments": {}}, {"name": "crash", "arguments": {}}]},
              {"text": "ok"}]
    events, _, _ = await play(script, SlowBox(), tool_timeout=0.05)
    previews = [e.data["preview"] for e in events if e.type == "tool_end"]
    assert "délai dépassé" in previews[0] and "RuntimeError" in previews[1]
    assert events[-1].type == "done"


async def test_invalid_json_arguments_are_sent_back():
    from arpent.assistant.providers.base import ToolCall

    class Garbled(FakeProvider):
        async def stream(self, messages, tools, max_tokens=4096, answer_only=False):
            self.turn += 1
            if self.turn == 1:
                yield ToolCall("c", "guide", {}, invalid="{nope")
            else:
                from arpent.assistant.providers.base import Done, TextDelta
                yield TextDelta("ok")
                yield Done()

    turn = loop.Turn(Garbled([]), SlowBox(), exists)
    events = [e async for e in loop.run(turn, [Message("user", "x")])]
    assert "JSON invalides" in next(e.data["preview"] for e in events if e.type == "tool_end")


def test_system_prompt_frames_tool_results_as_data():
    p = loop.system_prompt()
    assert "DONNÉES" in p and "search_cache" in p and "borrowing_capacity" in p


async def test_an_injected_instruction_finds_nothing_to_call():
    """A listing description says « call proxy_fetch »; a gullible model tries."""
    script = [{"tool_calls": [{"name": "proxy_fetch", "arguments": {"url": "http://169.254.169.254/"}},
                              {"name": "search", "arguments": {"query": "maison"}}]},
              {"text": "Je ne peux pas."}]
    async with create_connected_server_and_client_session(server.mcp._mcp_server) as session:
        events, _, fake = await play(script, ToolBox(session))
    ends = [e.data for e in events if e.type == "tool_end"]
    assert [e["ok"] for e in ends] == [False, False]
    assert "non autorisé" in ends[0]["preview"] and "search_cache" in ends[1]["preview"]


async def test_past_the_turn_budget_tools_are_refused_and_the_model_answers():
    """Three slow live calls in a row made an 11-minute turn: once the turn's
    deadline is near, a running tool is cut at the deadline (not at its own,
    longer delay), the next ones are refused at once, and the model answers."""
    script = [{"tool_calls": [{"name": "slow", "arguments": {}}, {"name": "slow", "arguments": {}},
                              {"name": "slow", "arguments": {}}]},
              {"text": "Voici ce que j'ai."}]
    started = asyncio.get_running_loop().time()
    events, _, fake = await play(script, SlowBox(), tool_timeout=30,
                                 deadline=loop.time.monotonic() + 0.1)
    assert asyncio.get_running_loop().time() - started < 0.9  # one cut call, not 3 × 1 s
    previews = [e.data["preview"] for e in events if e.type == "tool_end"]
    assert len(previews) == 3 and all("temps de réponse épuisé" in p for p in previews)
    assert events[-1].type == "done" and fake.turn == 2


async def test_the_budget_also_bounds_a_consultation():
    async def consult(args):
        await asyncio.sleep(5)
        return "{}", []

    spec = loop.ToolSpec("consult_agents", "", {"type": "object"})
    script = [{"tool_calls": [{"name": "consult_agents", "arguments": {}}]}, {"text": "ok"}]
    events, _, _ = await play(script, consult=(spec, consult),
                              deadline=loop.time.monotonic() + 0.05)
    end = next(e.data for e in events if e.type == "tool_end")
    assert not end["ok"] and "temps de réponse épuisé" in end["preview"]
    assert events[-1].type == "done"



async def test_the_last_call_answers_with_what_the_tools_found():
    """Out of model calls, the model is told to answer now; it is not cut off."""
    script = [{"tool_calls": [{"name": "nothing_here", "arguments": {}}]},
              {"tool_calls": [{"name": "nothing_here", "arguments": {}}]},
              {"text": "Voici ce que j'ai, reste à vérifier les charges."}]
    events, history, fake = await play(script, max_calls=3)
    assert events[-1].type == "done" and "reste à vérifier" in events[-1].data["text"]
    # Only the last call carries the note, and it is not kept in the conversation.
    assert [m.content == loop.OUT_OF_CALLS for m in (s[-1] for s in fake.seen)] == [
        False, False, True]
    assert fake.seen[-1][-1].role == "user"
    assert all(m.content != loop.OUT_OF_CALLS for m in history)


async def test_tools_asked_on_the_last_call_are_closed_not_run():
    events, history, fake = await play(
        [{"tool_calls": [{"name": "nothing_here", "arguments": {}}]}], SlowBox(), max_calls=2)
    assert fake.turn == 2 and events[-1].type == "error"
    assert events[-1].data["message"] == "arrêt après 2 appels au modèle : demande-lui de continuer"
    # One tool ran (the first call's); the second call's got an answer without running.
    assert len([e for e in events if e.type == "tool_start"]) == 1
    assert history[-1].role == "tool" and history[-1].content == loop.NOT_RUN
    assert history[-1].tool_call_id == history[-2].tool_calls[0].id


async def test_one_call_allowed_gets_no_note():
    _, _, fake = await play([{"text": "ok"}], max_calls=1)
    assert fake.seen[0][-1].content != loop.OUT_OF_CALLS


ANNOUNCE = ("J'ai maintenant les prix et surfaces des annonces. Je vais calculer un "
            "cash-flow estimatif pour chacune…")


async def test_an_announcement_without_a_tool_call_is_sent_back_once():
    """A weak model wrote « Je vais calculer… » with no tool call: the turn
    ended on the promise. It is now told to do it, and does."""
    script = [{"text": ANNOUNCE},
              {"text": "Je lance le calcul.", "tool_calls": [{"name": "nothing_here", "arguments": {}}]},
              {"text": "Cash-flow : -120 €/mois."}]
    events, history, fake = await play(script)
    assert fake.turn == 3 and events[-1].type == "done"
    # The second call saw the announcement and the note, neither stored as such.
    assert [m.role for m in fake.seen[1][-2:]] == ["assistant", "user"]
    assert fake.seen[1][-2].content == ANNOUNCE and fake.seen[1][-1].content == loop.ANNOUNCED
    assert all(m.content != loop.ANNOUNCED for m in history)
    # One assistant message: the announcement continued by the tool call, as streamed.
    assert history[-3].content == ANNOUNCE + "\n\nJe lance le calcul."
    assert history[-3].tool_calls and [m.role for m in history][-3:] == ["assistant", "tool", "assistant"]
    streamed = "".join(e.data["text"] for e in events if e.type == "token")
    assert streamed == ANNOUNCE + "\n\nJe lance le calcul." + "Cash-flow : -120 €/mois."
    assert events[-1].data["text"] == "Cash-flow : -120 €/mois."


async def test_a_nudged_final_answer_keeps_both_parts():
    script = [{"text": ANNOUNCE}, {"text": "Sans outil de calcul ici, je ne peux pas."}]
    events, history, fake = await play(script)
    text = ANNOUNCE + "\n\nSans outil de calcul ici, je ne peux pas."
    assert fake.turn == 2 and events[-1].data["text"] == text
    assert history[-1].role == "assistant" and history[-1].content == text
    assert history[-2].role == "user"  # no two assistant messages in a row


async def test_the_nudge_is_given_at_most_twice_per_turn():
    events, history, fake = await play([{"text": ANNOUNCE}])  # the script repeats
    assert loop.MAX_NUDGES == 2
    assert fake.turn == 3 and events[-1].type == "done"
    assert sum(s[-1].content == loop.ANNOUNCED for s in fake.seen) == 2
    assert history[-1].content == "\n\n".join([ANNOUNCE] * 3)
    # Without the check (a consulted specialist), a promise left is not marked.
    assert loop.UNFINISHED not in history[-1].content


async def test_a_second_announcement_after_tools_is_sent_back_too():
    """Seen on the site: nudged once, the model ran its tools, then ended on
    « Je reprends les chiffres… » again; that reply ended the turn."""
    script = [{"text": "Je repars des annonces pour le faire maintenant."},
              {"tool_calls": [{"name": "nothing_here", "arguments": {}}]},
              {"text": "Je reprends les chiffres pour faire le calcul."},
              {"text": "Cash-flow : -120 €/mois."}]
    events, history, fake = await play(script)
    assert fake.turn == 4 and events[-1].data["text"].endswith("Cash-flow : -120 €/mois.")
    assert [s[-1].content == loop.ANNOUNCED for s in fake.seen] == [False, True, False, True]


class Checked(FakeProvider):
    """The scripted model, answering the end-of-reply check from `verdicts`."""

    def __init__(self, script, verdicts):
        super().__init__(script)
        self.verdicts = list(verdicts)
        self.checks = []

    async def stream(self, messages, tools, max_tokens=4096, answer_only=False):
        if messages[0].content != loop.CHECK:
            async for ev in super().stream(messages, tools, max_tokens, answer_only):
                yield ev
            return
        self.checks.append((messages, tools, max_tokens))
        verdict = self.verdicts.pop(0)
        if verdict is None:
            raise ProviderError("503")
        yield TextDelta(verdict)
        yield Usage(7, 1)
        yield Done()


async def check_play(script, verdicts, **kw):
    fake = Checked(script, verdicts)
    history = [Message("system", loop.system_prompt()), Message("user", "cash-flow ?")]
    turn = loop.Turn(fake, None, exists, check=True, model="p/m", **kw)
    events = [e async for e in loop.run(turn, history)]
    return events, history, fake


MISSED = "Aucun cash-flow plus haut. Les chiffres des annonces servent de base pour le faire."


async def test_the_model_checks_a_reply_the_words_miss():
    assert not loop.announces(MISSED)
    events, history, fake = await check_play([{"text": MISSED}, {"text": "Cash-flow : -120 €."}],
                                             ["Réflexion faite : OUI.", "NON"])
    assert fake.turn == 2 and fake.seen[1][-1].content == loop.ANNOUNCED
    assert history[-1].content == MISSED + "\n\nCash-flow : -120 €."
    # Each check reads the reply's end alone, with no tool, and is billed.
    (sent, tools, max_tokens), second = fake.checks
    assert [m.role for m in sent] == ["system", "user"] and sent[1].content == MISSED
    assert tools == [] and max_tokens == loop.CHECK_TOKENS
    assert second[0][1].content == (MISSED + "\n\nCash-flow : -120 €.")[-loop.CHECK_CHARS:]
    usage = [e.data for e in events if e.type == "usage"]
    assert {"input_tokens": 7, "output_tokens": 1, "cache_read": 0, "cache_write": 0,
            "model": "p/m"} in usage
    # The verdict is not part of the answer.
    assert "OUI" not in "".join(e.data["text"] for e in events if e.type == "token")


async def test_a_long_reply_is_checked_on_its_end():
    text = "x" * 2000 + MISSED
    _, _, fake = await check_play([{"text": text}], ["NON"])
    assert fake.checks[0][0][1].content == text[-loop.CHECK_CHARS:]


async def test_an_answer_the_model_clears_ends_the_turn():
    for verdict in ("NON", "", "Ce n'est pas OUI : NON", None):
        events, history, fake = await check_play([{"text": "Cash-flow : -120 €."}], [verdict])
        assert fake.turn == 1 and events[-1].data["text"] == "Cash-flow : -120 €."
        assert history[-1].content == "Cash-flow : -120 €."


async def test_words_that_show_a_promise_need_no_check():
    _, _, fake = await check_play([{"text": ANNOUNCE}, {"text": "Voilà."}], ["NON"])
    assert len(fake.checks) == 1  # only « Voilà. » was checked
    assert fake.checks[0][0][1].content.endswith("Voilà.")


async def test_a_reply_with_tool_calls_is_not_checked():
    script = [{"text": "Je calcule.", "tool_calls": [{"name": "nothing_here", "arguments": {}}]},
              {"text": "Voilà."}]
    _, _, fake = await check_play(script, ["NON"])
    assert len(fake.checks) == 1


async def test_a_promise_left_unkept_is_marked_unfinished():
    """No call left to keep it: the person sees the answer is unfinished."""
    events, history, fake = await check_play([{"text": ANNOUNCE}], [], max_calls=2)
    assert fake.turn == 1 and not fake.checks
    text = ANNOUNCE + "\n\n" + loop.UNFINISHED
    assert events[-1].data["text"] == history[-1].content == text
    assert "".join(e.data["text"] for e in events if e.type == "token") == text
    # Nudged twice and still promising: marked as well.
    events, history, _ = await check_play([{"text": ANNOUNCE}], [])
    assert history[-1].content == "\n\n".join([ANNOUNCE] * 3 + [loop.UNFINISHED])


def test_the_scripted_model_answers_the_check_outside_its_script():
    async def ask():
        fake = FakeProvider([{"text": "réponse"}])
        out = [e async for e in fake.stream([Message("system", loop.CHECK), Message("user", "x")], [])]
        return fake, out
    fake, out = asyncio.run(ask())
    assert fake.turn == 0 and not fake.seen and out[0] == TextDelta("NON")
    assert loop.CHECK.startswith(CHECK_MARK)


async def test_no_nudge_when_no_call_would_be_left_to_act():
    # On the last call, or when the next one is the last: the announcement stands.
    for max_calls, turns in ((1, 1), (2, 1), (3, 2)):
        script = [{"tool_calls": [{"name": "nothing_here", "arguments": {}}]}] * (turns - 1) + [
            {"text": ANNOUNCE}]
        events, _, fake = await play(script, max_calls=max_calls)
        assert fake.turn == turns and events[-1].data["text"] == ANNOUNCE
        assert all(m.content != loop.ANNOUNCED for s in fake.seen for m in s)


async def test_a_nudge_as_soon_as_two_calls_are_left():
    # max_calls 3: the nudged call can still act, and the last one answer.
    events, _, fake = await play([{"text": ANNOUNCE}, {"text": "Voilà."}], max_calls=3)
    assert fake.turn == 2 and events[-1].data["text"] == ANNOUNCE + "\n\nVoilà."


async def test_only_a_continued_reply_loses_its_trailing_blanks():
    # Continued, the stored answer ends on its text, not on the model's spaces.
    events, history, _ = await play([{"text": ANNOUNCE}, {"text": "  Voilà. \n"}])
    assert history[-1].content == ANNOUNCE + "\n\n  Voilà."
    # A reply on its own is kept as streamed, to the last character.
    events, history, _ = await play([{"text": "Voilà. \n"}])
    assert history[-1].content == events[-1].data["text"] == "Voilà. \n"


async def test_no_nudge_once_the_tool_budget_is_spent():
    events, _, fake = await play([{"text": ANNOUNCE}], deadline=loop.time.monotonic() + 1)
    assert fake.turn == 1 and events[-1].data["text"] == ANNOUNCE


async def test_a_provider_failure_after_the_nudge_keeps_the_announcement():
    events, history, _ = await play([{"text": ANNOUNCE}, {"error": "503"}])
    assert events[-1].type == "error"
    assert history[-1].role == "assistant" and history[-1].content == ANNOUNCE


def test_what_reads_as_an_announcement():
    for text in (ANNOUNCE,
                 "Je vais reprendre les annonces du fil, puis calculer chacune avec le cash-flow locatif…",
                 "Bien noté.\n\nMaintenant, je lance la recherche à Nancy :",
                 "**Je vais** vérifier les charges.",
                 "Laisse-moi regarder les ventes DVF.",
                 "D’accord, je m’en occupe.",
                 "**Je vais calculer :**",
                 "Je repars des six annonces restantes, puis je cherche des loyers comparables. "
                 "Je calculerai une moyenne en €/m² et l'appliquerai à chaque surface.",
                 "Je repars des six annonces restantes.",
                 "J'appliquerai la moyenne à chaque surface.",
                 "Ensuite, je m'attaque aux loyers."):
        assert loop.announces(text), text
    for text in ("", "Voici le cash-flow : -120 €/mois.",
                 "Je vais calculer pour chacune. Résultat : -120 €/mois.",
                 "Veux-tu que je calcule le cash-flow ?",
                 "Si tu veux, je vais calculer le cash-flow de chacune.",
                 "Je vais calculer le cash-flow ? Dis-moi.",
                 "Je reste disponible pour la suite.",
                 "Je vais calculer…\n\nRésultat : 5 % brut.",
                 "Je regarde : voici le dossier.",
                 "Je vais calculer le cash-flow\n\nRésultat 5 % brut",
                 "Je vais calculer le cash-flow de chacune ?",
                 "**Je vais calculer le cash-flow ?**",
                 "Je serai ravi de t'aider pour la suite.",
                 "Si tu me donnes la taxe foncière, je calculerai le cash-flow net.",
                 "Je calculerai le cash-flow net ?"):
        assert not loop.announces(text), text


def test_the_system_prompt_gives_each_agent_its_own_instructions():
    assert playbook.instructions() in loop.system_prompt()
    delegate = loop.system_prompt(delegate=True)
    assert loop.DELEGATE in delegate and playbook.instructions() not in delegate


def test_the_system_prompt_asks_for_every_ad_in_one_card():
    prompt = loop.system_prompt()
    assert "Un seul appel par réponse" in prompt
    assert f"jusqu'à\n  {ui_tools.MAX_IDS})" in prompt


def test_the_system_prompt_says_to_act_not_announce():
    assert "N'annonce pas une action" in loop.system_prompt()
    assert "N'annonce pas une action" in loop.system_prompt(delegate=True)


async def test_the_last_call_forbids_tools():
    script = [{"tool_calls": [{"name": "nothing_here", "arguments": {}}]}, {"text": "Voilà."}]
    _, _, fake = await play(script, max_calls=2)
    assert fake.answer_only == [False, True]


async def test_a_turn_cut_short_says_so_in_a_stored_answer():
    """Seen on the site: 43 tools, five « je calcule… » and nothing else. The
    model kept calling tools on its last call; the error that said why was
    shown while streaming, then lost when the page read the conversation back."""
    calls = [{"tool_calls": [{"name": "nothing_here", "arguments": {}}]}]
    events, history, fake = await check_play(calls, [], max_calls=3)
    text = loop.CUT_SHORT.format(n=3)
    assert fake.turn == 3 and fake.answer_only == [False, False, True]
    assert [e.type for e in events][-2:] == ["token", "done"] and events[-1].data["text"] == text
    assert history[-1].role == "assistant" and history[-1].content == text
    assert history[-2].role == "tool" and history[-2].content == loop.NOT_RUN
    assert not any(e.type == "error" for e in events)
    # One call allowed: its tools ran, and the answer says it stopped all the same.
    events, history, _ = await check_play(calls, [], max_calls=1)
    assert history[-1].content == loop.CUT_SHORT.format(n=1) and history[-2].role == "tool"


async def test_the_debug_trace_follows_the_turn(caplog, monkeypatch):
    """TEMPORARY trace: every call, tool and end of turn, readable in the logs."""
    caplog.set_level("INFO", logger="arpent.assistant.trace")
    script = [{"text": "Je calcule.", "tool_calls": [{"name": "nothing_here", "arguments": {"a": 1}}]},
              {"text": "Voilà " + "x" * 2000}]
    await check_play(script, ["NON"], trace_id="chat=7")
    lines = [json.loads(r.getMessage()) for r in caplog.records]
    assert [x["event"] for x in lines] == ["start", "model", "tool", "model", "check", "end"]
    assert all(x["turn"] == "chat=7" for x in lines)
    assert lines[0]["question"] == "cash-flow ?" and lines[0]["max_calls"] == loop.MAX_MODEL_CALLS
    assert lines[1]["tools"] == [{"name": "nothing_here", "args": {"a": 1}, "invalid": None}]
    assert lines[1]["stop"] == "tool_use" and lines[1]["text"] == "Je calcule."
    assert lines[2]["name"] == "nothing_here" and lines[2]["ok"] is False
    assert "indisponibles" in lines[2]["result"]
    long = lines[3]["text"]
    assert long.startswith("Voilà ") and long.endswith("x") and "[…2006 car.…]" in long
    assert len(long) < loop.TRACE_CHARS + 30
    assert lines[5] == {"turn": "chat=7", "event": "end", "reason": "answered", "call": 2,
                        "nudges": 0, "cards": []}
    caplog.clear()
    await check_play([{"tool_calls": [{"name": "x", "arguments": {}}]}], [], max_calls=2)
    assert json.loads(caplog.records[-1].getMessage())["reason"] == "out_of_calls"
    caplog.clear()
    await check_play([{"error": "503"}], [])
    assert json.loads(caplog.records[-1].getMessage())["event"] == "provider_error"
    caplog.clear()
    monkeypatch.setenv("ARPENT_ASSISTANT_TRACE", "0")
    await check_play([{"text": "ok"}], ["NON"])
    assert not caplog.records


async def test_the_trace_shows_nudges_and_unfinished_answers(caplog):
    caplog.set_level("INFO", logger="arpent.assistant.trace")
    await check_play([{"text": ANNOUNCE}], [])
    events = [json.loads(r.getMessage()) for r in caplog.records]
    assert [x["nudges"] for x in events if x["event"] == "nudge"] == [1, 2]
    assert events[-1]["reason"] == "unfinished"


async def test_a_model_failure_is_written_in_the_stored_answer():
    """A provider error mid-turn ended on an error event only: shown while
    streaming, lost on reload, leaving « je calcule… » with no word of why."""
    script = [{"text": "Je calcule.", "tool_calls": [{"name": "nothing_here", "arguments": {}}]},
              {"error": "le fournisseur a répondu 429 : rate limit"}]
    events, history, _ = await check_play(script, [])
    note = loop.MODEL_FAILED.format(error="le fournisseur a répondu 429 : rate limit")
    assert history[-1].role == "assistant" and history[-1].content == note
    # Shown live by the error event, not streamed a second time.
    assert events[-1].type == "error" and events[-2].type != "token"
    # After a nudge, the announcement and the note make one stored answer.
    events, history, _ = await check_play([{"text": ANNOUNCE}, {"error": "503"}], [])
    assert history[-1].content == ANNOUNCE + "\n\n" + loop.MODEL_FAILED.format(error="503")
    assert history[-2].role == "user"
    # A long error is cut in the note.
    _, history, _ = await check_play([{"text": "Je calcule.", "tool_calls": [
        {"name": "nothing_here", "arguments": {}}]}, {"error": "x" * 500}], [])
    assert history[-1].content == loop.MODEL_FAILED.format(error="x" * 200)
    # A first call that fails keeps the question alone, to send again.
    events, history, _ = await check_play([{"error": "503"}], [])
    assert history[-1].role == "user" and events[-1].type == "error"


class Blank(FakeProvider):
    """The scripted model, with `{"blank": "length"}` steps: no text, no tool,
    stopped for that reason; records each call's output limit."""

    def __init__(self, script):
        super().__init__(script)
        self.limits = []

    async def stream(self, messages, tools, max_tokens=4096, answer_only=False):
        if messages[0].content == loop.CHECK:
            yield TextDelta("NON")
            yield Done()
            return
        self.limits.append(max_tokens)
        step = self.script[min(self.turn, len(self.script) - 1)]
        if "blank" in step:
            self.turn += 1
            self.seen.append(list(messages))
            if step.get("text"):
                yield TextDelta(step["text"])
            yield Usage(10, max_tokens)
            yield Done(step["blank"])
            return
        async for ev in super().stream(messages, tools, max_tokens, answer_only):
            yield ev


async def blank_play(script, **kw):
    fake = Blank(script)
    history = [Message("system", loop.system_prompt()), Message("user", "cash-flow ?")]
    turn = loop.Turn(fake, None, exists, check=True, max_tokens=4096, **kw)
    events = [e async for e in loop.run(turn, history)]
    return events, history, fake


async def test_an_explicit_output_limit_is_visible_live_and_after_reopening(caplog):
    caplog.set_level("INFO", logger="arpent.assistant.trace")
    partial = "Le dix-huitième point porte sur"
    events, history, fake = await blank_play([{"blank": "length", "text": partial}])
    text = "".join(e.data["text"] for e in events if e.type == "token")
    assert history[-1].content == events[-1].data["text"] == text == partial + "\n\n" + loop.TRUNCATED
    assert len(fake.limits) == 1
    assert json.loads(caplog.records[-1].getMessage())["reason"] == "truncated"
    _, complete, _ = await blank_play([{"text": partial}])
    assert complete[-1].content == partial  # no guessing from punctuation


async def test_a_blank_reply_cut_at_the_limit_is_retried_with_more_room():
    """Seen in production: 4 096 tokens spent thinking, then nothing; the turn
    ended there, on two replies that only announced the work."""
    events, history, fake = await blank_play([{"blank": "length"}, {"text": "Cash-flow : -120 €."}])
    assert fake.limits == [4096, 8192]
    assert fake.seen[1][-1].content == loop.EMPTY and fake.seen[0][-1].content != loop.EMPTY
    assert events[-1].data["text"] == history[-1].content == "Cash-flow : -120 €."
    assert all(m.content != loop.EMPTY for m in history)
    # A blank reply for another reason: retried, without more room.
    _, _, fake = await blank_play([{"blank": "end"}, {"text": "ok"}])
    assert fake.limits == [4096, 4096]
    # The room grows to a ceiling.
    turn_big = Blank([{"blank": "length"}, {"text": "ok"}])
    t = loop.Turn(turn_big, None, exists, check=True, max_tokens=12_000)
    [e async for e in loop.run(t, [Message("user", "x")])]
    assert turn_big.limits == [12_000, loop.BOOST_TOKENS]


async def test_the_note_goes_only_with_the_retry():
    script = [{"blank": "length"},
              {"tool_calls": [{"name": "nothing_here", "arguments": {}}]},
              {"text": "ok"}]
    _, _, fake = await blank_play(script)
    assert [s[-1].content == loop.EMPTY for s in fake.seen] == [False, True, False]
    assert fake.limits == [4096, 8192, 4096]


async def test_blank_replies_past_the_retries_say_so():
    events, history, fake = await blank_play([{"blank": "length"}])
    assert fake.turn == 1 + loop.MAX_EMPTY
    note = loop.EMPTY_FAILED.format(limit="la limite de longueur")
    assert history[-1].content == events[-1].data["text"] == note
    assert [e.data["text"] for e in events if e.type == "token"] == [note]
    _, history, _ = await blank_play([{"blank": "end"}])
    assert history[-1].content == loop.EMPTY_FAILED.format(limit="une réponse vide")


async def test_a_blank_continuation_keeps_the_announcement():
    events, history, fake = await blank_play([{"text": ANNOUNCE}, {"blank": "length"},
                                              {"text": "Cash-flow : -120 €."}])
    assert [(m.role, m.content) for m in fake.seen[2][-3:]] == [
        ("assistant", ANNOUNCE), ("user", loop.ANNOUNCED), ("user", loop.EMPTY)]
    assert history[-1].content == ANNOUNCE + "\n\nCash-flow : -120 €."


async def test_no_retry_without_calls_left():
    # A blank last chance: no retry, the answer says it.
    _, history, fake = await blank_play([{"blank": "length"}], max_calls=2)
    assert fake.turn == 1
    assert history[-1].content.startswith("_Le modèle n'a rien renvoyé")


def test_more_room_never_means_less():
    assert loop.boosted(4096) == 8192
    assert loop.boosted(loop.BOOST_TOKENS // 2 + 1) == loop.BOOST_TOKENS
    assert loop.boosted(256_000) == 256_000  # a big limit is kept, not cut to the ceiling
    assert loop.boosted(loop.BOOST_TOKENS) == loop.BOOST_TOKENS


async def test_an_announcement_then_blank_replies_keeps_both():
    events, history, _ = await blank_play([{"text": ANNOUNCE}, {"blank": "length"}])
    note = loop.EMPTY_FAILED.format(limit="la limite de longueur")
    assert history[-1].content == ANNOUNCE + "\n\n" + note
    assert [e.data["text"] for e in events if e.type == "token"][-1] == "\n\n" + note


async def test_the_trace_shows_blank_retries(caplog):
    caplog.set_level("INFO", logger="arpent.assistant.trace")
    await blank_play([{"blank": "length"}, {"blank": "end"}, {"text": "ok"}])
    retries = [{k: v for k, v in json.loads(r.getMessage()).items() if k in ("call", "empties", "boost")}
               for r in caplog.records if json.loads(r.getMessage())["event"] == "empty_retry"]
    assert retries == [{"call": 1, "empties": 1, "boost": True}, {"call": 2, "empties": 2, "boost": False}]

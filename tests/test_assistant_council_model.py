"""Le modèle des spécialistes de l'agent général : celui de la conversation, à défaut celui de
providers.yaml, à défaut celui du modèle principal. Leurs appels passent par le provider de ce
modèle et sont facturés à ses prix, jamais à ceux du modèle principal."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from arpent.api import main
from arpent.appdb import accounts, db
from arpent.appdb.models import Agent, Chat, Usage
from arpent.assistant import config, loop, mcp_bridge, service
from arpent.assistant.providers.fake import FakeProvider

from .test_api_chats import events, login, memory_tools

MASTER = "maitre: {type: fake, models: {grand: {label: Principal, cost_in: 10, cost_out: 50}}}"
CHEAP = "eco: {type: fake, models: {petit: {label: Économique, cost_in: 1, cost_out: 2}}}"
PROVIDERS = f"providers:\n  {MASTER}\n  {CHEAP}\n"
# The general agent consults the analyst, then answers — twice, one pair per message.
CONSULT_THEN_ANSWER = [
    {"tool_calls": [{"name": "consult_agents", "arguments": {"consultations": [
        {"agent": "analyste-foncier", "question": "Ce terrain à Fessy : risques ?"}]}}]},
    {"text": "Synthèse."},
]
SCRIPT = {
    "default": CONSULT_THEN_ANSWER * 3,
    "roles": {"L'Analyste foncier": [{"text": "Risque faible."}]},
}


def app_with(yaml_text: str):
    """One scripted model per model name: the conversation's (`grand`) and the cheap one."""
    app = main.create_app()
    fakes = {"grand": FakeProvider(SCRIPT), "petit": FakeProvider(SCRIPT)}
    app.state.assistant = service.Assistant(
        config=config.parse(yaml_text), provider_for=lambda spec, model: fakes[model],
        tools=memory_tools, exists=lambda ids: set())
    return app, fakes


def general(c) -> str:
    return next(a["id"] for a in c.get("/api/v1/agents").json() if a["consults"])


def chat_with_general(c) -> str:
    return c.post("/api/v1/chats", json={"agent_id": general(c)}).json()["id"]


def say(c, chat_id, text="Ce terrain à Fessy ?", **body):
    return events(c.post(f"/api/v1/chats/{chat_id}/messages", json={"text": text, **body}))


def usage_rows(chat_id):
    with db.session() as s:
        return [(r.model, r.agent_id, r.input_tokens, r.output_tokens, r.cost_usd)
                for r in s.scalars(select(Usage).where(Usage.chat_id == chat_id).order_by(Usage.id))]


def stored_council(chat_id) -> str | None:
    with db.session() as s:
        return s.get(Chat, chat_id).council_model


# --- which model: conversation, then the file, then the conversation's own -----------------

def test_the_specialists_model_is_the_conversations_choice_then_the_files_then_the_masters():
    with_file = config.parse(PROVIDERS + "council_model: eco/petit\n")
    without = config.parse(PROVIDERS)

    def chosen(cfg, council):
        return service._specialists_model(service.Assistant(config=cfg),
                                          Chat(council_model=council))

    assert chosen(with_file, "maitre/grand") == "maitre/grand"  # the conversation's choice wins
    assert chosen(with_file, None) == "eco/petit"  # no choice: the file's council_model
    assert chosen(with_file, "gone/x") == "eco/petit"  # a choice no longer offered: ignored
    assert chosen(without, "eco/petit") == "eco/petit"
    assert chosen(without, None) is None  # neither: the conversation's own model


def test_an_unavailable_council_model_in_the_file_is_reported_and_set_aside():
    cfg = config.parse(PROVIDERS + "council_model: gone/x\n")
    assert cfg.council_model is None
    assert cfg.problems == ["modèle des spécialistes gone/x indisponible"]
    assert config.parse(PROVIDERS + "council_model: eco/petit\n").council_model == "eco/petit"


def test_prices_are_three_relative_levels_and_zero_for_free_never_the_prices():
    cfg = config.parse("""
providers:
  p:
    type: fake
    models:
      gratuit: {label: Gratuit}
      petit: {label: Petit, cost_in: 1}
      moyen: {label: Moyen, cost_in: 6}
      cher: {label: Cher, cost_in: 18}
""")
    assert cfg.price_levels() == {"p/gratuit": 0, "p/petit": 1, "p/moyen": 2, "p/cher": 3}
    public = cfg.public_models()
    assert {m["id"]: m["price_level"] for m in public} == cfg.price_levels()
    assert all(set(m) == {"id", "label", "provider", "tools", "vision", "default",
                         "price_level"}
               for m in public)


# --- the consultation itself ---------------------------------------------------------------

def test_the_specialists_run_on_the_file_model_with_its_provider_and_its_prices():
    app, fakes = app_with(PROVIDERS + "council_model: eco/petit\n")
    c = login(app, "conseil@x.fr")
    chat_id = chat_with_general(c)
    say(c, chat_id)

    rows = usage_rows(chat_id)
    # The general agent asks, the analyst answers on the cheap model, the general agent concludes.
    assert [model for model, *_ in rows] == ["maitre/grand", "eco/petit", "maitre/grand"]
    assert len(fakes["petit"].seen) == 1 and "# Ton rôle : L'Analyste foncier" in fakes["petit"].seen[0][0].content
    for model, _, tokens_in, tokens_out, cost in rows:
        cost_in, cost_out = (1, 2) if model == "eco/petit" else (10, 50)
        assert cost == pytest.approx((tokens_in * cost_in + tokens_out * cost_out) / 1e6)


def test_the_choice_is_kept_on_the_conversation_and_checked_against_the_configuration():
    app, fakes = app_with(PROVIDERS)  # no council_model in the file
    c = login(app, "choix@x.fr")
    chat_id = chat_with_general(c)

    # Refused before anything is stored: a model the configuration does not offer.
    refused = c.post(f"/api/v1/chats/{chat_id}/messages",
                     json={"text": "Ce terrain ?", "council_model": "gone/x"})
    assert refused.status_code == 400 and stored_council(chat_id) is None

    say(c, chat_id, council_model="eco/petit")  # chosen on this message…
    assert stored_council(chat_id) == "eco/petit"
    assert c.get(f"/api/v1/chats/{chat_id}").json()["chat"]["council_model"] == "eco/petit"
    say(c, chat_id)  # …and kept when the next message says nothing
    assert stored_council(chat_id) == "eco/petit"
    say(c, chat_id, council_model="")  # "" goes back to the default: the conversation's model
    assert stored_council(chat_id) is None

    models_of_calls = [model for model, *_ in usage_rows(chat_id)]
    # Message 1 and 2 consulted on the cheap model, message 3 on the conversation's own.
    assert models_of_calls.count("eco/petit") == 2 and models_of_calls[-1] == "maitre/grand"


def test_a_choice_no_longer_offered_falls_back_to_the_file_then_the_conversation():
    app, _ = app_with(PROVIDERS + "council_model: eco/petit\n")
    c = login(app, "retire@x.fr")
    chat_id = chat_with_general(c)
    with db.session() as s:
        s.get(Chat, chat_id).council_model = "gone/x"  # a model removed from the file since
        s.commit()
    say(c, chat_id)
    assert [model for model, *_ in usage_rows(chat_id)][1] == "eco/petit"


def test_only_the_general_agent_offers_the_specialists_choice():
    app, _ = app_with(PROVIDERS)
    c = login(app, "agents@x.fr")
    flags = {a["name"]: a["consults"] for a in c.get("/api/v1/agents").json()}
    assert flags["L'Agent général"] is True
    assert not any(v for k, v in flags.items() if k != "L'Agent général")


# --- imputation: each usage line is charged at its own model -------------------------------

def test_a_specialists_line_is_charged_at_its_own_model_and_a_providers_bill_wins():
    small = config.ModelSpec(cost_in=1, cost_out=2)
    big = config.ModelSpec(cost_in=10, cost_out=50)
    with db.session() as s:
        user = accounts.create_user(s, "imputation@x.fr", "Imp", "Imputation-cache-2026!")
        chat = Chat(user_id=user.id, title="Conseil")
        s.add(chat)
        s.flush()
        rec = service.Recorder(s, chat, "maitre/grand", big, specialists={"analyste": "agent-1"},
                               priced={"eco/petit": small})
        rec.event(loop.LoopEvent("usage", {"input_tokens": 1_000_000, "output_tokens": 500_000,
                                           "model": "eco/petit", "agent": "analyste"}), {})
        rec.event(loop.LoopEvent("usage", {"input_tokens": 1_000_000, "output_tokens": 0,
                                           "model": "maitre/grand"}), {})
        rec.event(loop.LoopEvent("usage", {"input_tokens": 100, "output_tokens": 0,
                                           "cost_usd": 0.25, "model": "eco/petit"}), {})
        rows = list(s.scalars(select(Usage).where(Usage.chat_id == chat.id).order_by(Usage.id)))
    assert [(r.model, r.agent_id) for r in rows] == [
        ("eco/petit", "agent-1"), ("maitre/grand", None), ("eco/petit", None)]
    assert rows[0].cost_usd == pytest.approx(1_000_000 * 1 / 1e6 + 500_000 * 2 / 1e6)  # 2.0 $
    assert rows[1].cost_usd == pytest.approx(10.0)  # the master's own price
    assert rows[2].cost_usd == 0.25  # the provider's bill, not the file's price


# --- the admin's figures add up at each model's own price ----------------------------------

PRICED = (
    "providers:\n"
    "  maitre: {type: fake, models: {grand: {label: Principal, cost_in: 4, cost_out: 16}}}\n"
    "  eco: {type: fake, models: {petit: {label: Économique, cost_in: 0.1, cost_out: 0.4}}}\n"
    "council_model: eco/petit\n"
)


def price_of(model: str, tokens_in: int, tokens_out: int) -> float:
    """Dollars for one call, at the model's own prices (per million tokens)."""
    cost_in, cost_out = {"maitre/grand": (4, 16), "eco/petit": (0.1, 0.4)}[model]
    return (tokens_in * cost_in + tokens_out * cost_out) / 1e6


def test_each_line_is_priced_at_its_model_and_the_admin_report_adds_up():
    app, _ = app_with(PRICED)
    c = login(app, "rapport@x.fr", admin=True)
    chat_id = chat_with_general(c)
    say(c, chat_id)

    rows = usage_rows(chat_id)
    assert [model for model, *_ in rows] == ["maitre/grand", "eco/petit", "maitre/grand"]
    for model, _, tokens_in, tokens_out, cost in rows:
        assert cost == pytest.approx(price_of(model, tokens_in, tokens_out))

    with db.session() as s:
        general_id = s.scalar(select(Agent.id).where(Agent.slug == "agent-general"))
        foncier_id = s.scalar(select(Agent.id).where(Agent.slug == "analyste-foncier"))
    # The specialist's lines are on its own model; the general agent's are on the master's.
    assert {m for m, agent_id, *_ in rows if agent_id == foncier_id} == {"eco/petit"}
    assert {m for m, agent_id, *_ in rows if agent_id == general_id} == {"maitre/grand"}

    body = c.get("/api/v1/admin/usage?days=30").json()
    by_label = {line["label"]: line for line in body["agents"]}
    general_cost = sum(price_of(m, i, o) for m, a, i, o, _ in rows if a == general_id)
    foncier_cost = sum(price_of(m, i, o) for m, a, i, o, _ in rows if a == foncier_id)
    assert by_label["L'Agent général"]["calls"] == 2
    assert by_label["L'Agent général"]["cost_usd"] == pytest.approx(general_cost)
    assert by_label["L'Analyste foncier"]["calls"] == 1
    assert by_label["L'Analyste foncier"]["cost_usd"] == pytest.approx(foncier_cost)
    assert body["total"]["cost_usd"] == pytest.approx(general_cost + foncier_cost)


def test_the_specialists_may_write_as_long_as_their_model_allows(monkeypatch):
    """A 2 048-token cap left a model that reasons first with nothing to write."""
    monkeypatch.setattr(service.agents, "is_general", lambda agent: True)
    made = []
    monkeypatch.setattr(service.council, "Council", lambda *a, **kw: made.append(kw) or type(
        "C", (), {"consult": None})())
    assistant = service.Assistant(config=config.parse(PROVIDERS), tools=memory_tools, exists=lambda ids: set())
    spec = config.ModelSpec(max_output=262_144)
    service._council(assistant, None, "eco/petit", FakeProvider(SCRIPT), spec,
                     mcp_bridge.ToolPolicy(read_pages=2, claim=bool))
    assert made[0]["max_tokens"] == 262_144
    # The pages of ads the site may read for them, and what each must be granted by.
    assert (made[0]["read_pages"], made[0]["claim"]) == (2, bool)

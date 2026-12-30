"""The free offer and the subscription (`appdb/plan.py`): what a free account is refused,
402 and never less, what it keeps, and what closing a subscription switches off."""
from __future__ import annotations

import asyncio
import threading

import pytest
from sqlalchemy import select

from arpent.api import ratelimit
from arpent.appdb import db, plan, quota
from arpent.appdb.models import AgentRun, AgentSchedule, Document, SavedSearch, Usage, User, now
from arpent.assistant import runs
from arpent.tools import listing_offer

from .pdfs import make_pdf
from .test_api_chats import app_with, events, login
from .test_appdb import _hold_until_all_write, _start_and_join
from .test_ratelimit import counted

SCRIPT = [{"text": "ok"}]
DEC = 1_796_083_200  # 2026-12-01T00:00:00Z
CASHFLOW = {"price": 150_000, "rent_monthly": 800}


def _user(email: str) -> User:
    with db.session() as s:
        user = s.scalars(select(User).where(User.email == email)).one()
        s.expunge(user)
        return user


def _asked(email: str, *status: str, at: int | None = None) -> None:
    """Questions already asked, one per status."""
    with db.session() as s:
        uid = s.scalars(select(User.id).where(User.email == email)).one()
        s.add_all(AgentRun(user_id=uid, question="?", status=st,
                           created_at=now() if at is None else at) for st in status)
        s.commit()


def _chat(c) -> str:
    return c.post("/api/v1/chats", json={}).json()["id"]


def _ask(c, chat: str, **body):
    return c.post(f"/api/v1/chats/{chat}/messages", json={"text": "x", **body})


# --------------------------------------------------------- who has what


def test_a_new_account_is_free_and_an_admin_has_everything():
    app, _ = app_with(SCRIPT)
    free, sub, boss = (login(app, "f@x.fr", subscribed=False), login(app, "s@x.fr"),
                       login(app, "boss@x.fr", admin=True, subscribed=False))
    assert free.get("/api/v1/me").json()["plan"] == {
        "subscriber": False, "price_eur": 5, "free_questions": 3, "month_questions": 30,
        "offer_listing_id": None}
    assert sub.get("/api/v1/me").json()["plan"]["subscriber"]
    assert boss.get("/api/v1/me").json()["plan"]["subscriber"]
    # The login answers the same thing: the page never waits to know its padlocks.
    with db.session() as s:
        assert not s.scalars(select(User).where(User.email == "f@x.fr")).one().subscribed


# ------------------------------------------------------------ questions


def test_three_questions_are_offered_once():
    app, fake = app_with(SCRIPT)
    c = login(app, "f@x.fr", subscribed=False)
    chat = _chat(c)
    # Last month's questions count too, a failed one never does.
    _asked("f@x.fr", "done", "error", at=DEC - 10)
    _asked("f@x.fr", "stopped", "error")
    month = c.get("/api/v1/me/month").json()
    assert (month["questions"], month["limit_questions"], month["once"]) == (2, 3, True)
    assert month["percent"] == 66.7
    assert events(_ask(c, chat))[-1][0] == "done"
    asked = len(fake.seen)
    r = _ask(c, chat)
    assert r.status_code == 402
    assert r.json()["detail"] == ("Vos questions offertes sont utilisées. "
                                  "L'abonnement en donne 30 par mois.")
    assert len(fake.seen) == asked  # the model was never called
    # Deleting the conversation gives nothing back.
    assert c.delete(f"/api/v1/chats/{chat}").status_code == 204
    assert c.get("/api/v1/me/month").json()["questions"] == 3
    # An agent asked in the background is the same question.
    agent = c.get("/api/v1/agents").json()[0]["id"]
    assert c.post(f"/api/v1/agents/{agent}/runs", json={"question": "x"}).status_code == 402


def test_the_questions_of_the_others_are_not_mine():
    app, _ = app_with(SCRIPT)
    c = login(app, "f@x.fr", subscribed=False)
    login(app, "s@x.fr")
    _asked("s@x.fr", "done", "done", "done")
    month = c.get("/api/v1/me/month").json()
    assert (month["questions"], month["percent"]) == (0, 0)
    assert events(_ask(c, _chat(c)))[-1][0] == "done"


def test_a_subscriber_asks_thirty_times_a_month(monkeypatch):
    monkeypatch.setenv("ARPENT_QUOTA_QUESTIONS", "2")
    app, _ = app_with(SCRIPT)
    c = login(app, "s@x.fr")
    _asked("s@x.fr", "done", "done", "done", at=DEC - 10)  # last month: forgotten
    _asked("s@x.fr", "done")
    month = c.get("/api/v1/me/month").json()
    assert (month["questions"], month["limit_questions"], month["once"]) == (1, 2, False)
    chat = _chat(c)
    assert events(_ask(c, chat))[-1][0] == "done"
    r = _ask(c, chat)
    assert r.status_code == 429  # comes back by itself: nothing to buy
    assert r.json()["detail"].startswith("Vos 2 questions du mois sont utilisées : l'assistant repart")


def test_the_cost_of_the_month_is_said_to_a_hundredth_of_a_cent():
    app, _ = app_with(SCRIPT)
    c = login(app, "s@x.fr")
    with db.session() as s:
        s.add(Usage(user_id=_user("s@x.fr").id, model="m", cost_usd=0.123456, at=now()))
        s.commit()
    assert c.get("/api/v1/me/month").json()["spent_usd"] == 0.1235


def test_the_month_counts_from_its_first_second_to_its_last():
    app, _ = app_with(SCRIPT)
    login(app, "s@x.fr")
    start, end = quota.month_bounds(DEC)
    _asked("s@x.fr", "done", at=start)
    _asked("s@x.fr", "done", at=end - 1)
    _asked("s@x.fr", "done", at=end)
    with db.session() as s:
        user = s.scalars(select(User)).one()
        assert quota.month(s, user, DEC).questions == 2
        assert quota.month(s, user, end).questions == 1


@pytest.mark.parametrize(("env", "said"), [("30", "30 par mois."), ("0", "sans limite.")])
def test_what_the_subscription_gives_is_the_sites_setting(monkeypatch, env, said):
    monkeypatch.setenv("ARPENT_QUOTA_QUESTIONS", env)
    m = quota.Month(0, 0, 0, 0, DEC, questions=3, limit_questions=3, once=True)
    assert quota.refusal(m).endswith(said)


def test_no_limit_leaves_the_gauge_to_the_cost():
    m = quota.Month(1, 0, 4, 0, DEC, questions=900)
    assert m.percent == 25 and not m.exhausted and not m.no_question_left
    # The cost of a month used up is not a question of offer: it comes back.
    spent = quota.Month(4, 0, 4, 0, DEC, questions=1, limit_questions=3, once=True)
    assert spent.over_budget
    assert quota.refusal(spent).startswith("Votre quota du mois est atteint : l'assistant repart")
    asked = quota.Month(0, 0, 4, 0, DEC, questions=3, limit_questions=3)
    assert asked.exhausted and not asked.over_budget


def test_a_free_account_over_its_budget_is_told_when_it_comes_back(monkeypatch):
    monkeypatch.setenv("ARPENT_QUOTA_USD", "1")
    app, _ = app_with(SCRIPT)
    c = login(app, "f@x.fr", subscribed=False)
    with db.session() as s:
        s.add(Usage(user_id=_user("f@x.fr").id, model="m", input_tokens=1, output_tokens=1,
                    cost_usd=1.0))
        s.commit()
    assert _ask(c, _chat(c)).status_code == 429


def test_the_last_question_of_the_month_is_answered_in_the_background(monkeypatch):
    """The run is recorded before it starts: its own count must not refuse it."""
    monkeypatch.setenv("ARPENT_QUOTA_QUESTIONS", "2")
    app, _ = app_with(SCRIPT)
    c = login(app, "s@x.fr")
    agent = c.get("/api/v1/agents").json()[0]["id"]
    first = c.post(f"/api/v1/agents/{agent}/runs", json={"question": "un"})
    last = c.post(f"/api/v1/agents/{agent}/runs", json={"question": "deux"})
    assert (first.status_code, last.status_code) == (202, 202)
    assert c.post(f"/api/v1/agents/{agent}/runs", json={"question": "trois"}).status_code == 429
    for _ in range(2):  # both made in the same second: in either order
        with db.session() as s:
            run_id = runs.claim(s)
        assert asyncio.run(runs.execute(app.state.assistant, run_id)) == "done"


def test_a_question_left_waiting_is_refused_once_the_others_filled_the_month(monkeypatch):
    app, _ = app_with(SCRIPT)
    c = login(app, "s@x.fr")
    agent = c.get("/api/v1/agents").json()[0]["id"]
    for question in ("un", "deux", "trois"):
        assert c.post(f"/api/v1/agents/{agent}/runs", json={"question": question}).status_code == 202
    monkeypatch.setenv("ARPENT_QUOTA_QUESTIONS", "2")  # lowered while they waited
    with db.session() as s:
        run_id = runs.claim(s)
    assert asyncio.run(runs.execute(app.state.assistant, run_id)) == "error"
    with db.session() as s:
        assert s.get(AgentRun, run_id).error.startswith("Vos 2 questions du mois sont utilisées")


def _at_once(*asks) -> list[tuple[int, str]]:
    """Requests sent at the same instant, each having counted the questions asked
    before any wrote its own; the status and the body each got, lowest status first."""
    got: list[tuple[int, str]] = []

    def send(ask) -> None:
        r = ask()
        got.append((r.status_code, r.text))

    threads = [threading.Thread(target=send, args=(ask,)) for ask in asks]
    with _hold_until_all_write(db.engine(), writers=len(asks)):
        _start_and_join(threads)
    assert len(got) == len(asks), got  # none of them raised instead of answering
    return sorted(got)


OFFERED_ARE_USED = {
    "detail": "Vos questions offertes sont utilisées. L'abonnement en donne 30 par mois."}


def test_the_last_question_asked_in_two_conversations_at_once_is_answered_once():
    """Two tabs: each request counted the last question as left, and both were
    answered. The second is now told what a later one is told."""
    app, _ = app_with(SCRIPT)
    c = login(app, "f@x.fr", subscribed=False)
    _asked("f@x.fr", *["done"] * (plan.FREE_QUESTIONS - 1))
    here, there = _chat(c), _chat(c)
    (ok, answer), refused = _at_once(lambda: _ask(c, here), lambda: _ask(c, there))
    later = _ask(c, here)
    assert ok == 200 and answer.endswith('event: done\ndata: {"text": "ok"}\n\n')
    assert refused == (402, later.text) and later.json() == OFFERED_ARE_USED
    with db.session() as s:
        assert s.scalars(select(AgentRun.status).where(AgentRun.chat_id.is_not(None))).all() == [
            "done"]


def test_the_last_question_queued_twice_at_once_makes_one_run():
    app, _ = app_with(SCRIPT)
    c = login(app, "f@x.fr", subscribed=False)
    _asked("f@x.fr", *["done"] * (plan.FREE_QUESTIONS - 1))
    url = f"/api/v1/agents/{c.get('/api/v1/agents').json()[0]['id']}/runs"
    (ok, _), refused = _at_once(*[lambda: c.post(url, json={"question": "Nancy ?"})] * 2)
    later = c.post(url, json={"question": "Metz ?"})
    assert ok == 202
    assert refused == (402, later.text) and later.json() == OFFERED_ARE_USED
    assert [r["question"] for r in c.get("/api/v1/runs").json() if r["chat_id"]] == ["Nancy ?"]


def _last_question() -> str:
    """An account with one question left; returns its id."""
    _asked("f@x.fr", *["done"] * (plan.FREE_QUESTIONS - 1))
    with db.session() as s:
        return s.scalars(select(User.id).where(User.email == "f@x.fr")).one()


def test_a_run_refused_at_the_last_moment_takes_no_place_in_the_rate_limit(counted_in):
    """Whether the quota is found spent before the run is written or as it is, a
    question that was not queued is not a message."""
    app, _ = app_with(SCRIPT)
    c = login(app, "f@x.fr", subscribed=False)
    user_id = _last_question()
    url = f"/api/v1/agents/{c.get('/api/v1/agents').json()[0]['id']}/runs"
    (ok, _), refused = _at_once(*[lambda: c.post(url, json={"question": "Nancy ?"})] * 2)
    assert ok == 202
    assert counted(ratelimit.CHAT, counted_in, user_id) == 1  # the one that was queued
    early = c.post(url, json={"question": "Metz ?"})
    assert refused == (early.status_code, early.text) and early.json() == OFFERED_ARE_USED
    assert counted(ratelimit.CHAT, counted_in, user_id) == 1


def test_a_message_refused_at_the_last_moment_counts_as_one_refused_at_once(counted_in):
    """In a conversation a question refused for the quota does count in the rate
    limit, early or late: the same refusal, the same effect."""
    app, _ = app_with(SCRIPT)
    c = login(app, "f@x.fr", subscribed=False)
    user_id = _last_question()
    here, there = _chat(c), _chat(c)
    (ok, _), refused = _at_once(lambda: _ask(c, here), lambda: _ask(c, there))
    assert ok == 200
    assert counted(ratelimit.CHAT, counted_in, user_id) == 2  # the answered one and the late one
    early = _ask(c, here)
    assert refused == (early.status_code, early.text) and early.json() == OFFERED_ARE_USED
    assert counted(ratelimit.CHAT, counted_in, user_id) == 3


def test_no_question_left_is_said_before_what_is_wrong_with_the_question():
    """As before the questions were counted again when the run is written: an
    account with none left is not told about its model first, to be refused next."""
    app, _ = app_with(SCRIPT)
    c = login(app, "f@x.fr", subscribed=False)
    _asked("f@x.fr", *["done"] * plan.FREE_QUESTIONS)
    url = f"/api/v1/agents/{c.get('/api/v1/agents').json()[0]['id']}/runs"
    for refused in (_ask(c, _chat(c), model="nope/nope"),
                    c.post(url, json={"question": "x", "model": "nope/nope"})):
        assert refused.status_code == 402 and refused.json() == OFFERED_ARE_USED


def test_a_question_refused_leaves_nothing_open():
    """The quota and the queue are counted while the person's row is held: a
    refusal lets go of it at once, not when the request ends. Until then another
    request of theirs, or the worker, would wait."""
    app, _ = app_with(SCRIPT)
    c = login(app, "f@x.fr", subscribed=False)
    url = f"/api/v1/agents/{c.get('/api/v1/agents').json()[0]['id']}/runs"
    waiting = [c.post(url, json={"question": "?"}).json()["id"]
               for _ in range(plan.FREE_QUESTIONS)]
    with db.session() as s, db.session() as other:
        user = s.scalars(select(User)).one()
        with pytest.raises(quota.Exhausted, match="^Vos questions offertes sont utilisées"):
            runs.enqueue(s, user, None, "encore")
        assert runs.stop(other, waiting[0]) is True
        user.subscribed = True
        s.commit()
        for _ in range(runs.MAX_PENDING_PER_USER - len(waiting) + 1):
            runs.enqueue(s, user, None, "encore")
        with pytest.raises(runs.TooManyRuns):
            runs.enqueue(s, user, None, "encore")
        assert runs.stop(other, waiting[1]) is True
        assert runs.pending(s, user.id) == runs.MAX_PENDING_PER_USER - 1


# ------------------------------------------- what only a subscriber does


def test_a_free_account_is_refused_what_the_subscription_opens():
    app, fake = app_with(SCRIPT)
    c = login(app, "f@x.fr", subscribed=False)
    agent = c.get("/api/v1/agents").json()[0]["id"]
    pdf = {"file": ("c.pdf", make_pdf(["Compromis"]), "application/pdf")}
    schedule = {"agent_id": agent, "question": "Quoi de neuf ?", "days": [1], "time": "08:00",
                "tz": "Europe/Paris"}
    search = {"name": "n", "query": "city=Nancy", "alert_new": True, "alert_price_drop": True}
    refused = {
        "documents": [c.post("/api/v1/documents", files=pdf),
                      _ask(c, _chat(c), document_ids=["0" * 32])],
        "schedules": [c.post("/api/v1/schedules", json=schedule)],
        "watch": [c.post("/api/v1/me/searches", json={**search, "watch": True})],
        "cashflow": [c.post("/api/v1/cashflow", json=CASHFLOW),
                     c.put(f"/api/v1/chats/{_chat(c)}/messages/1/blocks/0/items/0", json=CASHFLOW)],
    }
    for feature, answers in refused.items():
        for r in answers:
            assert (r.status_code, r.json()["detail"]) == (402, plan.LOCKED[feature]), feature
    assert fake.seen == []
    # A plain alert is free; only the veille is refused.
    saved = c.post("/api/v1/me/searches", json=search)
    assert saved.status_code == 201
    url = f"/api/v1/me/searches/{saved.json()['id']}"
    assert c.patch(url, json={"watch": True}).status_code == 402
    assert c.patch(url, json={"alert_new": False, "watch": False}).status_code == 200
    with db.session() as s:
        assert s.scalars(select(Document)).all() == []
        assert s.scalars(select(AgentSchedule)).all() == []


def test_a_subscriber_and_an_admin_are_refused_none_of_it():
    app, _ = app_with(SCRIPT)
    for c in (login(app, "s@x.fr"), login(app, "boss@x.fr", admin=True, subscribed=False)):
        assert c.post("/api/v1/cashflow", json=CASHFLOW).status_code == 200
        assert c.post("/api/v1/me/searches", json={
            "name": "n", "query": "city=Nancy", "alert_new": True, "watch": True}).status_code == 201


# --------------------------------------------- the offer price of one ad


@pytest.fixture
def offers(monkeypatch):
    """Two ads with an offer, one whose sales are too few, none else."""
    asked: list[tuple[str, float | None]] = []

    def find(listing_id, works=None):
        asked.append((listing_id, works))
        if listing_id not in ("a1", "a2", "few"):
            return None
        if listing_id == "few":
            return {"listing_id": listing_id, "status": "refused", "reason": "Trop peu de ventes."}
        return {"listing_id": listing_id, "status": "advice", "reason": None, "advice": {
            "opening": 1, "target": 2, "ceiling": 3, "price": 4, "position": "above", "gap_pct": 1.0,
            "verdict": "v", "confidence": "high", "n_sales": 9, "radius_m": 500, "margin_pct": 1.0,
            "works": 0, "lines": [], "checks": [], "assumptions": []}}

    monkeypatch.setattr(listing_offer, "find", find)
    return asked


def _offer(listing_id: str) -> str:
    return f"/api/v1/listings/{listing_id}/offer"


def test_a_free_account_sees_the_offer_price_of_one_ad(offers):
    app, _ = app_with(SCRIPT)
    c = login(app, "f@x.fr", subscribed=False)
    r = c.get(_offer("a1"))
    assert (r.status_code, r.json()["detail"]) == (402, plan.LOCKED["offer"])
    assert offers == []  # refused before anything is computed
    # An ad with no offer to give, or that does not exist, does not use the one it has.
    assert c.post(_offer("few")).json()["reason"] == "Trop peu de ventes."
    assert c.post(_offer("nope")).status_code == 404
    assert c.get("/api/v1/me").json()["plan"]["offer_listing_id"] is None
    assert c.post(_offer("a1")).json()["advice"]["target"] == 2
    assert c.get("/api/v1/me").json()["plan"]["offer_listing_id"] == "a1"
    # That one is read again as often as wanted, works included; no other is.
    assert c.get(_offer("a1"), params={"works": 5000}).status_code == 200
    assert offers[-1] == ("a1", 5000)
    assert c.post(_offer("a1")).status_code == 200
    seen = len(offers)
    assert (c.get(_offer("a2")).status_code, c.post(_offer("a2")).status_code) == (402, 402)
    assert len(offers) == seen


def test_the_trial_of_one_account_leaves_the_others_theirs(offers):
    app, _ = app_with(SCRIPT)
    one, two = (login(app, f"{who}@x.fr", subscribed=False) for who in ("one", "two"))
    assert one.post(_offer("a1")).status_code == 200
    assert _user("two@x.fr").offer_listing_id is None
    assert two.post(_offer("a2")).status_code == 200
    assert [_user(f"{who}@x.fr").offer_listing_id for who in ("one", "two")] == ["a1", "a2"]


def test_a_subscriber_sees_them_all_and_spends_no_trial(offers):
    app, _ = app_with(SCRIPT)
    c = login(app, "s@x.fr")
    assert [c.get(_offer(i)).status_code for i in ("a1", "a2")] == [200, 200]
    assert c.post(_offer("a1")).status_code == 200
    assert c.get("/api/v1/me").json()["plan"]["offer_listing_id"] is None


def test_two_pages_opened_at_once_get_one_offer(offers, monkeypatch):
    app, _ = app_with(SCRIPT)
    c = login(app, "f@x.fr", subscribed=False)
    uid = _user("f@x.fr").id
    find = listing_offer.find

    def slow(listing_id, works=None):
        with db.session() as s:  # the other page is quicker
            assert plan.take_offer(s, uid, "a2")
            s.commit()
        return find(listing_id, works)

    monkeypatch.setattr(listing_offer, "find", slow)
    assert c.post(_offer("a1")).status_code == 402
    with db.session() as s:
        assert plan.take_offer(s, uid, "a2")  # the same ad again, a double click: still its own


# ------------------------------------------------- opened and closed by hand


def test_an_admin_opens_and_closes_the_subscription():
    app, _ = app_with(SCRIPT)
    boss = login(app, "boss@x.fr", admin=True)
    c, other = login(app, "f@x.fr", subscribed=False), login(app, "s@x.fr")
    uid = _user("f@x.fr").id
    url = f"/api/v1/admin/users/{uid}"
    opened = boss.patch(url, json={"subscribed": True}).json()
    assert opened["subscribed"] and opened["month"]["limit_questions"] == 30
    agent = c.get("/api/v1/agents").json()[0]["id"]
    for who in (c, other):
        assert who.post("/api/v1/schedules", json={
            "agent_id": agent, "question": "Quoi de neuf ?", "days": [1], "time": "08:00",
            "tz": "Europe/Paris"}).status_code == 201
        assert who.post("/api/v1/me/searches", json={
            "name": "n", "query": "city=Nancy", "alert_new": True, "watch": True}).status_code == 201
    # Another change of the same account touches none of it.
    boss.patch(url, json={"quota_questions": 5})
    assert c.get("/api/v1/schedules").json()[0]["active"]
    closed = boss.patch(url, json={"subscribed": False}).json()
    assert not closed["subscribed"] and closed["month"]["once"]
    assert (closed["quota_questions"], closed["month"]["limit_questions"]) == (5, 5)
    [sched] = c.get("/api/v1/schedules").json()
    assert (sched["active"], sched["next_run_at"]) == (False, None)
    [search] = c.get("/api/v1/me/searches").json()
    assert (search["watch"], search["alert_new"]) == (False, True)  # its plain alert stays
    assert c.patch(f"/api/v1/schedules/{sched['id']}", json={"active": True}).status_code == 402
    assert c.patch(f"/api/v1/schedules/{sched['id']}", json={"active": False}).status_code == 200
    # Nobody else's.
    assert other.get("/api/v1/schedules").json()[0]["active"]
    with db.session() as s:
        assert list(s.scalars(select(SavedSearch.watch).order_by(SavedSearch.watch))) == [
            False, True]
    back = boss.patch(url, json={"quota_questions": None}).json()
    assert back["quota_questions"] is None and back["month"]["limit_questions"] == 3


def test_an_admin_made_a_member_again_loses_what_was_the_admins():
    app, _ = app_with(SCRIPT)
    boss = login(app, "boss@x.fr", admin=True)
    was = login(app, "was@x.fr", admin=True, subscribed=False)
    was.post("/api/v1/me/searches", json={"name": "n", "query": "city=Nancy", "alert_new": True,
                                          "watch": True})
    boss.patch(f"/api/v1/admin/users/{_user('was@x.fr').id}", json={"is_admin": False})
    assert was.get("/api/v1/me/searches").json()[0]["watch"] is False


def test_a_document_kept_from_a_subscription_stays_theirs_but_is_not_read():
    app, _ = app_with(SCRIPT)
    boss, c = login(app, "boss@x.fr", admin=True), login(app, "s@x.fr")
    doc = c.post("/api/v1/documents",
                 files={"file": ("c.pdf", make_pdf(["Compromis"]), "application/pdf")}).json()["id"]
    boss.patch(f"/api/v1/admin/users/{_user('s@x.fr').id}", json={"subscribed": False})
    url = f"/api/v1/documents/{doc}"
    assert _ask(c, _chat(c), document_ids=[doc]).status_code == 402
    assert c.patch(url, json={"memory": True}).status_code == 402
    assert c.patch(url, json={"memory": False, "note": "n"}).status_code == 200
    assert c.get(f"{url}/file").status_code == 200
    assert c.delete(url).status_code == 204

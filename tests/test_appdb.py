"""App database: migrations and the account service (arpent/appdb)."""
from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, event, func, inspect, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from arpent.appdb import accounts, db, plan, quota
from arpent.appdb.models import (
    AgentRun,
    AgentSchedule,
    AuditLog,
    Base,
    Chat,
    Favorite,
    Invite,
    User,
    UserSession,
)
from arpent.assistant import agents, runs, schedules, turns

TABLES = {"users", "sessions", "invites", "favorites", "recent_views", "saved_searches", "audit_log"}

# The `integration` CI job points this at a Postgres service; locally the
# Postgres half is skipped rather than faked.
POSTGRES = os.getenv("ARPENT_TEST_POSTGRES_URL")
URLS = ["sqlite", pytest.param("postgres", marks=pytest.mark.skipif(not POSTGRES, reason="no ARPENT_TEST_POSTGRES_URL"))]


def _url(kind: str, tmp_path) -> str:
    return POSTGRES if kind == "postgres" else f"sqlite:///{tmp_path / 'm.db'}"


@pytest.mark.parametrize("kind", URLS)
def test_migrations_up_down_up(kind, tmp_path):
    url = _url(kind, tmp_path)
    cfg = db.alembic_config(url)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    eng = create_engine(url)
    assert TABLES <= set(inspect(eng).get_table_names())
    command.downgrade(cfg, "base")
    assert not TABLES & set(inspect(eng).get_table_names())
    command.upgrade(cfg, "head")
    eng.dispose()


@pytest.mark.parametrize("kind", URLS)
def test_models_and_migrations_agree(kind, tmp_path):
    """`alembic check`: a model change without its migration fails here."""
    url = _url(kind, tmp_path)
    db.upgrade(url)
    eng = create_engine(url)
    with eng.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    eng.dispose()
    assert diff == []


@pytest.mark.parametrize("kind", URLS)
def test_favourites_kept_before_the_tracking_start_at_the_first_stage(kind, tmp_path):
    url = _url(kind, tmp_path)
    cfg = db.alembic_config(url)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "0016")
    eng = create_engine(url)
    with eng.begin() as conn:
        conn.execute(text("INSERT INTO users (id, email, name, password_hash, is_admin, disabled, "
                          "created_at) VALUES ('u', 'a@b.fr', 'A', 'x', FALSE, FALSE, 1)"))
        conn.execute(text("INSERT INTO favorites (user_id, listing_id, snapshot, created_at) "
                          "VALUES ('u', 'lbc1', '{}', 2)"))
    command.upgrade(cfg, "head")
    with eng.connect() as conn:
        rows = conn.execute(text("SELECT listing_id, snapshot, created_at, stage, note, visit_at, "
                                 "offer_amount FROM favorites")).all()
    assert rows == [("lbc1", "{}", 2, "to_review", "", None, None)]
    command.downgrade(cfg, "base")   # the Postgres of the CI is shared
    command.upgrade(cfg, "head")
    eng.dispose()


@pytest.mark.parametrize("kind", URLS)
def test_the_accounts_made_before_the_offer_are_subscribers(kind, tmp_path):
    url = _url(kind, tmp_path)
    cfg = db.alembic_config(url)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "0019")
    eng = create_engine(url)
    account = ("INSERT INTO users (id, email, name, password_hash, is_admin, disabled, created_at) "
               "VALUES ('{0}', '{0}@b.fr', 'A', 'x', FALSE, FALSE, 1)")
    with eng.begin() as conn:
        conn.execute(text(account.format("before")))
    command.upgrade(cfg, "head")
    with eng.begin() as conn:
        conn.execute(text(account.format("since")))
        rows = conn.execute(text("SELECT id, subscribed, quota_questions, offer_listing_id "
                                 "FROM users ORDER BY id")).all()
    assert rows == [("before", True, None, None), ("since", False, None, None)]
    command.downgrade(cfg, "base")   # the Postgres of the CI is shared
    command.upgrade(cfg, "head")
    eng.dispose()


RUN_STATUSES = ("queued", "running", "done", "error", "stopped")


# The tables as the migrations make them, or straight from the models: what a test
# building its own engine gets. `alembic check` does not compare the WHERE of a
# partial index, so both are tried.
NO_POSTGRES = pytest.mark.skipif(not POSTGRES, reason="no ARPENT_TEST_POSTGRES_URL")
MADE = [*URLS, "models-sqlite", pytest.param("models-postgres", marks=NO_POSTGRES)]


@pytest.fixture
def tables(request, tmp_path):
    """An empty database with its tables, as `MADE` says."""
    from_models = request.param.startswith("models-")
    url = _url(request.param.removeprefix("models-"), tmp_path)
    cfg = db.alembic_config(url)
    command.downgrade(cfg, "base")
    eng = create_engine(url)
    if from_models:
        Base.metadata.create_all(eng)
    else:
        command.upgrade(cfg, "head")
    yield eng
    if from_models:
        Base.metadata.drop_all(eng)
    eng.dispose()
    command.downgrade(cfg, "base")   # the Postgres of the CI is shared
    command.upgrade(cfg, "head")


@pytest.mark.parametrize("tables", MADE, indirect=True)
def test_a_conversation_has_one_pending_run_at_a_time(tables):
    with Session(tables) as s:
        user = User(email="a@b.fr", name="A", password_hash="x")
        s.add(user)
        s.flush()
        here, there = Chat(user_id=user.id), Chat(user_id=user.id)
        s.add_all([here, there])
        s.commit()

        def add(status: str, chat: Chat | None) -> None:
            s.add(AgentRun(user_id=user.id, chat_id=chat.id if chat else None, question="?",
                           status=status))
            s.commit()

        for first in runs.PENDING:
            for second in runs.PENDING:
                add(first, here)
                with pytest.raises(IntegrityError):
                    add(second, here)
                s.rollback()
                add(second, there)  # each conversation has its own
                # Ended, however it ended, a run leaves the place to the next.
                s.execute(update(AgentRun).values(status="done"))
                s.commit()
        for ended in set(RUN_STATUSES) - set(runs.PENDING):
            add(ended, here)
            add(ended, here)
        add("running", here)
        # A run without a conversation holds no place.
        for status in runs.PENDING:
            add(status, None)
            add(status, None)
        counts = dict(s.execute(text("SELECT status, count(*) FROM agent_runs GROUP BY status")).all())
    assert counts == {"queued": 2, "running": 3, "done": 10, "error": 2, "stopped": 2}


@pytest.mark.parametrize("kind", URLS)
def test_answers_doubled_before_the_rule_are_ended_when_it_comes(kind, tmp_path):
    """Two requests arriving together both began an answer: a database migrated with
    such a pair still pending keeps the latest, and ends the others."""
    url = _url(kind, tmp_path)
    cfg = db.alembic_config(url)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "0021")
    eng = create_engine(url)
    run = text("INSERT INTO agent_runs (id, user_id, chat_id, question, status, error, created_at, "
               "finished_at) VALUES (:id, 'u', :chat, '?', :status, :error, :created, :finished)")
    doubled = "une autre réponse était déjà en cours dans cette conversation"
    rows = [  # id, conversation, status, error, created_at, finished_at
        ("c1-done", "c1", "done", None, 1, 2),
        ("c1-first", "c1", "running", None, 10, None),
        ("c1-queued", "c1", "queued", None, 20, None),
        ("c1-last", "c1", "running", None, 30, None),
        # Begun in the same second: one stays all the same.
        ("c2-a", "c2", "running", None, 10, None),
        ("c2-b", "c2", "running", None, 10, None),
        # An ended run, even a later one, takes nobody's place.
        ("c3-pending", "c3", "running", None, 10, None),
        ("c3-ended", "c3", "error", "délai dépassé", 20, 21),
        ("c4-alone", "c4", "queued", None, 10, None),
        ("none-a", None, "queued", None, 10, None),
        ("none-b", None, "running", None, 20, None),
    ]
    with eng.begin() as conn:
        conn.execute(text("INSERT INTO users (id, email, name, password_hash, is_admin, disabled, "
                          "subscribed, created_at) VALUES ('u', 'a@b.fr', 'A', 'x', FALSE, FALSE, "
                          "TRUE, 1)"))
        for chat in ("c1", "c2", "c3", "c4"):
            conn.execute(text("INSERT INTO chats (id, user_id, title, created_at, updated_at) "
                              "VALUES (:id, 'u', 'Nancy', 1, 1)"), {"id": chat})
        for id_, chat, status, error, created, finished in rows:
            conn.execute(run, {"id": id_, "chat": chat, "status": status, "error": error,
                               "created": created, "finished": finished})

    def stored() -> list[tuple]:
        with eng.connect() as conn:
            return [tuple(r) for r in conn.execute(text(
                "SELECT id, chat_id, status, error, created_at, finished_at FROM agent_runs "
                "ORDER BY id"))]

    before = int(time.time())
    command.upgrade(cfg, "head")
    after = int(time.time())
    ended = {"c1-first", "c1-queued", "c2-a"}
    got = stored()
    assert [r for r in got if r[0] not in ended] == sorted(r for r in rows if r[0] not in ended)
    assert [r[:5] for r in got if r[0] in ended] == [
        ("c1-first", "c1", "error", doubled, 10), ("c1-queued", "c1", "error", doubled, 20),
        ("c2-a", "c2", "error", doubled, 10)]
    assert all(before <= r[5] <= after for r in got if r[0] in ended)
    again = {"id": "c1-again", "chat": "c1", "status": "queued", "error": None, "created": 40,
             "finished": None}
    with pytest.raises(IntegrityError), eng.begin() as conn:
        conn.execute(run, again)
    # Without the rule nothing is refused any more, and what was ended stays ended.
    command.downgrade(cfg, "0021")
    assert stored() == got
    with eng.begin() as conn:
        conn.execute(run, again)
    # The same pair again, queued and running: the rule comes back all the same.
    command.upgrade(cfg, "head")
    assert [r[2] for r in stored() if r[1] == "c1"] == ["queued", "done", "error", "error", "error"]
    command.downgrade(cfg, "base")   # the Postgres of the CI is shared
    command.upgrade(cfg, "head")
    eng.dispose()


@pytest.fixture
def app_url(request, tmp_path, monkeypatch):
    """The app database of the test, emptied, on SQLite or on the Postgres of the
    CI: what `db.session()` opens. Parametrized indirectly with `URLS`."""
    url = _url(request.param, tmp_path)
    cfg = db.alembic_config(url)
    command.downgrade(cfg, "base")
    monkeypatch.setenv("ARPENT_APP_DB_URL", url)
    yield url
    db.dispose_all()
    command.downgrade(cfg, "base")   # the Postgres of the CI is shared
    command.upgrade(cfg, "head")


def _a_person(email: str = "a@b.fr", **given) -> str:
    """An account of the free offer, unless `given` says otherwise; its id."""
    with db.session() as s:
        user = accounts.create_user(s, email, "A", "correct horse battery")
        for name, value in given.items():
            setattr(user, name, value)
        s.commit()
        return user.id


def _a_conversation(user_id: str) -> str:
    with db.session() as s:
        chat = Chat(user_id=user_id, title="Nancy")
        s.add(chat)
        s.commit()
        return chat.id


# A guard, never part of what a test says: only so that it never hangs. Waiting for
# what must happen in the end, reached it is a failure, however slow the machine.
GUARD_S = 30.0
JOIN_S = 3 * GUARD_S


def _start_and_join(threads: list[threading.Thread]) -> None:
    for t in threads:
        t.daemon = True  # one that hangs must not keep pytest from ending
        t.start()
    end = time.monotonic() + JOIN_S
    for t in threads:
        t.join(max(0.0, end - time.monotonic()))
    assert not any(t.is_alive() for t in threads), f"une requête n'a pas fini en {JOIN_S:.0f} s"


def _patient(eng) -> None:
    """On SQLite a write waits 5 s for another's to be committed, then fails with
    « database is locked »: on a slow machine, a failure that says nothing."""
    if eng.dialect.name == "sqlite":
        event.listen(eng, "checkout", lambda conn, record, proxy: conn.execute(
            f"PRAGMA busy_timeout={GUARD_S * 1000:.0f}"))


@contextmanager
def _hold_until_all_write(eng, writers: int) -> Iterator[list[tuple]]:
    """Hold each session where it is about to write its run, or the conversation
    that goes with it, until `writers` sessions are there: every one of them has then
    read and counted what it wanted, which is the moment requests arriving together
    used to slip through.

    Once a session holds the person's row (`quota.held`), the others cannot get
    there before it is done. So a session whose write is under way while another
    holds the row counts as being there: it is waiting for that one, and waiting
    for it here would be waiting for the timeout.

    Fails on leaving if the others did not come within `GUARD_S`: the one held then
    went on alone, and whatever the block saw was not requests arriving together.

    Gives the list that fills with whose row was held, each time one was."""
    _patient(eng)
    met = threading.Condition()
    parked: set[int] = set()   # the threads that got to the write held here
    writing: set[int] = set()  # those with a write under way in the database
    holding: set[int] = set()  # those whose open transaction has the person's row
    rows: list[tuple] = []
    alone: list[str] = []      # what was written by a session nobody came to join

    def all_there() -> bool:
        return len(parked | (writing - holding if holding else set())) >= writers

    @event.listens_for(eng, "before_cursor_execute")
    def before(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith(("INSERT", "UPDATE", "DELETE")):
            me = threading.get_ident()
            with met:
                if statement.startswith(("INSERT INTO chats", "INSERT INTO agent_runs")):
                    parked.add(me)
                    met.notify_all()
                    if not met.wait_for(all_there, timeout=GUARD_S):
                        alone.append(statement.split(" (")[0])
                writing.add(me)
                met.notify_all()

    @event.listens_for(eng, "after_cursor_execute")
    def after(conn, cursor, statement, parameters, context, executemany):
        with met:
            writing.discard(threading.get_ident())
            if statement.startswith("UPDATE users SET"):
                holding.add(threading.get_ident())
                rows.append(tuple(parameters.values() if isinstance(parameters, dict)
                                  else parameters))

    @event.listens_for(eng, "commit")
    @event.listens_for(eng, "rollback")
    def done(conn):
        with met:
            writing.discard(threading.get_ident())
            holding.discard(threading.get_ident())

    try:
        yield rows
    finally:  # said even when the block failed: it is why it did
        assert not alone, (f"le chevauchement n'a pas eu lieu : {writers} requêtes attendues "
                           f"ensemble, pas toutes là après {GUARD_S:.0f} s ({alone})")


def _together(*asks: Callable[[Session], object]) -> list[object]:
    """Each in its own thread and its own database session, as requests are; what
    each returned, or the exception it raised."""
    got: list[object] = [None] * len(asks)

    def ask(i: int) -> None:
        try:
            with db.session() as s:
                got[i] = asks[i](s)
        except Exception as e:  # noqa: BLE001 — the test reads what each request got
            got[i] = e

    threads = [threading.Thread(target=ask, args=(i,)) for i in range(len(asks))]
    _start_and_join(threads)
    return got


def _begun(chat_id: str, question: str) -> Callable[[Session], str]:
    """A message sent in this conversation, choosing a specialists' model named after it."""
    return lambda s: turns.begin(s, s.get(Chat, chat_id), question, None,
                                 council=f"local/{question}").id


def _queued(user_id: str, question: str) -> Callable[[Session], str]:
    """A question put to an agent in the background."""
    return lambda s: runs.enqueue(s, s.get(User, user_id), None, question).id


def _runs(*where) -> list[tuple[str, str, str]]:
    with db.session() as s:
        return [tuple(r) for r in s.execute(select(AgentRun.id, AgentRun.status, AgentRun.question)
                                            .where(*where).order_by(AgentRun.question))]


@pytest.mark.parametrize("app_url", URLS, indirect=True)
def test_two_questions_sent_at_once_start_one_answer(app_url):
    """A double click, two tabs, two API processes: both requests read the
    conversation as free before either had written its run, and both answered."""
    user_id = _a_person()
    chat_id = _a_conversation(user_id)
    with _hold_until_all_write(db.engine(), writers=2) as held:
        got = _together(_begun(chat_id, "Nancy ?"), _begun(chat_id, "Metz ?"))
    refused = [g for g in got if isinstance(g, Exception)]
    begun = [g for g in got if not isinstance(g, Exception)]
    assert len(begun) == 1 and len(refused) == 1, got
    assert type(refused[0]) is turns.Busy
    assert str(refused[0]) == "une réponse est déjà en cours dans cette conversation"
    asked = ["Nancy ?", "Metz ?"][got.index(begun[0])]
    assert _runs(AgentRun.chat_id == chat_id) == [(begun[0], "running", asked)]
    # What the refused request chose is not kept: its turn never was.
    with db.session() as s:
        assert s.get(Chat, chat_id).council_model == f"local/{asked}"
    # Each of them held this person's row, and no other, while it counted.
    assert held == [(user_id,)] * 2


@pytest.mark.parametrize("app_url", URLS, indirect=True)
def test_questions_queued_at_once_do_not_pass_the_ceiling(app_url):
    """Each request counted four questions waiting, and all three added theirs."""
    user_id = _a_person(subscribed=True)
    with db.session() as s:
        for i in range(runs.MAX_PENDING_PER_USER - 1):
            runs.enqueue(s, s.get(User, user_id), None, f"avant {i}")
    with _hold_until_all_write(db.engine(), writers=3) as held:
        got = _together(*(_queued(user_id, f"ensemble {i}") for i in range(3)))
    with db.session() as s:
        assert runs.pending(s, user_id) == runs.MAX_PENDING_PER_USER, got
    refused = [g for g in got if isinstance(g, Exception)]
    assert [type(g) for g in refused] == [runs.TooManyRuns] * 2, got
    assert {str(g) for g in refused} == {
        "5 questions déjà en attente : attendez qu'une réponse arrive"}
    queued = [g for g in got if not isinstance(g, Exception)]
    assert [(r[0], r[1]) for r in _runs(AgentRun.question.like("ensemble %"))] == [
        (queued[0], "queued")]
    # Each of them held this person's row, and no other, while it counted.
    assert held == [(user_id,)] * 3


@pytest.mark.parametrize("app_url", URLS, indirect=True)
def test_an_occurrence_and_a_question_at_once_do_not_pass_the_ceiling(app_url):
    """The worker firing a schedule while the API queues a question: two processes."""
    user_id = _a_person(subscribed=True)
    with db.session() as s:
        user = s.get(User, user_id)
        agent = agents.visible(s, user_id)[0]
        for i in range(runs.MAX_PENDING_PER_USER - 1):
            runs.enqueue(s, user, agent, f"avant {i}")
        at = schedules.create(s, user, agent, "Le point", None, (1,), "08:00", "UTC").next_run_at
    with _hold_until_all_write(db.engine(), writers=2) as held:
        got = _together(lambda s: schedules.fire_due(s, at, offered_models=list),
                        _queued(user_id, "ensemble"))
    with db.session() as s:
        assert runs.pending(s, user_id) == runs.MAX_PENDING_PER_USER, got
        skipped = s.scalar(select(AgentSchedule.skipped))
    # One of the two got the last place, and the other was told the usual way.
    fired, queued = got
    if fired:
        assert type(queued) is runs.TooManyRuns and skipped is None
        assert _runs(AgentRun.id == fired[0]) == [(fired[0], "queued", "Le point")]
    else:
        assert fired == [] and skipped == schedules.SKIP_QUEUE
        assert _runs(AgentRun.id == queued) == [(queued, "queued", "ensemble")]
    # Each of them held this person's row, and no other, while it counted.
    assert held == [(user_id,)] * 2


@pytest.mark.parametrize("app_url", URLS, indirect=True)
def test_questions_asked_at_once_do_not_pass_the_quota(app_url):
    """An account with one question left asks three at once, in two conversations
    and in the background: each counted two questions asked, and all three passed."""
    user_id = _a_person()
    _a_person("b@b.fr")  # whose own questions, all left, are not the ones counted
    with db.session() as s:
        s.add_all(AgentRun(user_id=user_id, question="avant", status="done")
                  for _ in range(plan.FREE_QUESTIONS - 1))
        s.commit()
    here, there = _a_conversation(user_id), _a_conversation(user_id)
    with _hold_until_all_write(db.engine(), writers=3) as held:
        got = _together(_begun(here, "Nancy ?"), _begun(there, "Metz ?"), _queued(user_id, "Toul ?"))
    asked = _runs(AgentRun.question != "avant")
    assert len(asked) == 1, got
    refused = [g for g in got if isinstance(g, Exception)]
    assert [type(g) for g in refused] == [quota.Exhausted] * 2, got
    assert {str(g) for g in refused} == {
        "Vos questions offertes sont utilisées. L'abonnement en donne 30 par mois."}
    assert all(g.month.once and g.month.no_question_left for g in refused)
    assert [g for g in got if not isinstance(g, Exception)] == [asked[0][0]]
    with db.session() as s:  # nor is anything kept of the conversations refused
        assert s.scalar(select(func.count()).select_from(Chat)) == 2 + (asked[0][2] == "Toul ?")
        assert {c.council_model for c in s.scalars(select(Chat))} - {None} <= {
            f"local/{asked[0][2]}"}
    # Each of them held this person's row, and no other, while it counted.
    assert held == [(user_id,)] * 3


def _a_rival(eng, user_id: str, chat_id: str, *, stays: bool) -> list[str]:
    """Another answer begun in the conversation by a request that held nothing (an
    API of the version before), at the worst moment: its run is written just before
    ours, which the database then refuses. `stays`: it is still being written when
    we look again; otherwise it has ended by then, and no trace of it is pending.
    Returns the list that fills with each write of a run tried from then on."""
    rival = text("INSERT INTO agent_runs (id, user_id, chat_id, question, status, created_at) "
                 "VALUES ('rival', :user, :chat, 'Metz ?', 'running', 1)"
                 ).bindparams(user=user_id, chat=chat_id)
    tried: list[str] = []
    todo = ["first", "for good"] if stays else ["first"]

    @event.listens_for(eng, "before_cursor_execute")
    def come_first(conn, cursor, statement, parameters, context, executemany):
        if "'rival'" in statement:
            return
        ours = statement.startswith("INSERT INTO agent_runs")
        if ours:
            tried.append(statement)
        if ours and todo[:1] == ["first"]:
            todo.pop(0)
            conn.execute(rival)  # in our transaction: gone with it once ours is refused
        elif not ours and todo == ["for good"]:  # ours was refused: we look again
            todo.pop(0)
            with eng.begin() as other:
                other.execute(rival)

    return tried


@pytest.mark.parametrize("app_url", URLS, indirect=True)
def test_a_turn_refused_by_the_database_begins_when_the_conversation_is_free_again(app_url):
    """The other answer ended between our write, refused, and our second look: the
    conversation is free, and the request used to end in an error for all that."""
    user_id = _a_person()
    chat_id = _a_conversation(user_id)
    with db.session() as s:
        agent_id = agents.visible(s, user_id)[0].id
        s.get(Chat, chat_id).agent_id = agent_id
        s.commit()
    tried = _a_rival(db.engine(), user_id, chat_id, stays=False)
    with db.session() as s:
        run = turns.begin(s, s.get(Chat, chat_id), "Nancy ?", None, council="local/rapide")
    assert len(tried) == 2
    assert (run.user_id, run.agent_id, run.chat_id) == (user_id, agent_id, chat_id)
    assert _runs() == [(run.id, "running", "Nancy ?")]
    with db.session() as s:
        assert s.get(Chat, chat_id).council_model == "local/rapide"


@pytest.mark.parametrize("app_url", URLS, indirect=True)
def test_a_turn_refused_by_the_database_is_busy_when_the_other_answer_goes_on(app_url):
    user_id = _a_person()
    chat_id = _a_conversation(user_id)
    tried = _a_rival(db.engine(), user_id, chat_id, stays=True)
    with db.session() as s:
        with pytest.raises(turns.Busy, match="^une réponse est déjà en cours dans cette conversation$"):
            turns.begin(s, s.get(Chat, chat_id), "Nancy ?", None, council="local/rapide")
        # Refused, it leaves nothing open: another session writes at once.
        with db.session() as other:
            assert runs.stop(other, "rival") is True
    assert len(tried) == 1
    assert _runs() == [("rival", "stopped", "Metz ?")]
    with db.session() as s:
        assert s.get(Chat, chat_id).council_model is None


@pytest.mark.parametrize("ends", ["commit", "rollback"])
@pytest.mark.parametrize("app_url", URLS, indirect=True)
def test_a_turn_waits_for_a_run_that_a_request_holding_nothing_is_writing(app_url, ends):
    """An API of the version before writes its run without asking for the person's
    row. Ours holds that row and waits for the other's write: at the unique index on
    PostgreSQL, at the one write lock on SQLite. The other waits for nothing of ours,
    so neither stops the other for good; ours is then busy, or begins if the other
    gave up."""
    user_id = _a_person()
    chat_id = _a_conversation(user_id)
    eng = db.engine()
    postgres = eng.dialect.name == "postgresql"
    _patient(eng)
    ours_writes = threading.Event()

    @event.listens_for(eng, "before_cursor_execute")
    def seen(conn, cursor, statement, parameters, context, executemany):
        if threading.current_thread() is not threading.main_thread() and statement.startswith(
                "INSERT INTO agent_runs" if postgres else "UPDATE"):
            ours_writes.set()

    with eng.connect() as other:
        other.execute(text("INSERT INTO agent_runs (id, user_id, chat_id, question, status, "
                           "created_at) VALUES ('rival', :user, :chat, 'Metz ?', 'running', 1)"),
                      {"user": user_id, "chat": chat_id})
        got: list[object] = []
        ours = threading.Thread(target=lambda: got.extend(_together(_begun(chat_id, "Nancy ?"))))
        ours.start()
        assert ours_writes.wait(GUARD_S)
        if postgres:  # it has the person's row, and waits for the run of the other
            with eng.connect() as watch:
                waits = text("SELECT count(*) FROM pg_locks WHERE NOT granted")
                end = time.monotonic() + GUARD_S
                while not watch.execute(waits).scalar() and time.monotonic() < end:
                    time.sleep(0.01)
                assert watch.execute(waits).scalar() == 1
        assert got == []
        getattr(other, ends)()
    ours.join(JOIN_S)
    assert not ours.is_alive()
    if ends == "commit":
        assert [type(g) for g in got] == [turns.Busy]
        assert _runs() == [("rival", "running", "Metz ?")]
    else:
        assert _runs() == [(got[0], "running", "Nancy ?")]


def _migrate_in_another_process(url: str) -> None:
    db.upgrade(url)


@pytest.mark.skipif(os.name != "posix", reason="the lock is fcntl's")
def test_concurrent_first_migrations_of_one_sqlite_file(tmp_path):
    """On a fresh volume the worker, the API and `arpent-api create-admin`
    migrated app.db at the same moment: « table … already exists », and the
    admin of the compose smoke was never created."""
    import multiprocessing

    url = f"sqlite:///{tmp_path / 'fresh' / 'app.db'}"
    ctx = multiprocessing.get_context("spawn")
    procs = [ctx.Process(target=_migrate_in_another_process, args=(url,)) for _ in range(4)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(120)
    assert [p.exitcode for p in procs] == [0, 0, 0, 0]
    eng = create_engine(url)
    assert TABLES <= set(inspect(eng).get_table_names())
    eng.dispose()


@pytest.mark.parametrize("url", ["postgresql://x/y", "sqlite://", "sqlite:///:memory:"])
def test_no_lock_file_without_a_sqlite_file(url, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with db._migration_lock(url):
        pass
    assert list(tmp_path.iterdir()) == []


@pytest.fixture
def s():
    with db.session() as session:
        yield session


def test_users_are_normalised_and_unique(s):
    user = accounts.create_user(s, "  Alice@Example.FR ", "", "correct horse battery")
    assert user.email == "alice@example.fr"
    assert user.name == "alice"
    assert user.password_hash.startswith("$argon2id$")
    with pytest.raises(accounts.AccountError, match="existe déjà"):
        accounts.create_user(s, "alice@example.fr", "A", "correct horse battery")
    for bad in ("", "nope", "@x.fr", "x@"):
        with pytest.raises(accounts.AccountError):
            accounts.create_user(s, bad, "x", "correct horse battery")
    with pytest.raises(accounts.AccountError, match="entre 10"):
        accounts.create_user(s, "bob@example.fr", "Bob", "short")


def test_authenticate(s):
    user = accounts.create_user(s, "a@b.fr", "A", "correct horse battery")
    assert accounts.authenticate(s, "A@B.FR", "correct horse battery") is user
    assert accounts.authenticate(s, "a@b.fr", "wrong password!!") is None
    assert accounts.authenticate(s, "ghost@b.fr", "correct horse battery") is None
    assert accounts.authenticate(s, "not an email", "x") is None
    user.disabled = True
    assert accounts.authenticate(s, "a@b.fr", "correct horse battery") is None


def test_sessions_are_stored_hashed_expire_and_close(s, monkeypatch):
    user = accounts.create_user(s, "a@b.fr", "A", "correct horse battery")
    new = accounts.open_session(s, user, "UA " * 200)
    s.commit()
    row = s.scalar(select(UserSession))
    assert row.id != new.token and row.id == accounts.digest(new.token)
    assert len(row.user_agent) == 200
    found = accounts.resolve_session(s, new.token)
    assert found and found[1].id == user.id
    assert accounts.csrf_ok(found[0], new.csrf_token)
    assert not accounts.csrf_ok(found[0], "forged")
    assert not accounts.csrf_ok(found[0], None)
    assert accounts.resolve_session(s, "unknown") is None
    assert accounts.resolve_session(s, "x" * 101) is None
    # Touched at most every TOUCH_EVERY_S, then expired and purged.
    t0 = row.last_seen_at
    monkeypatch.setattr("arpent.appdb.accounts.now", lambda: t0 + accounts.TOUCH_EVERY_S + 1)
    accounts.resolve_session(s, new.token)
    assert s.get(UserSession, row.id).last_seen_at == t0 + accounts.TOUCH_EVERY_S + 1
    monkeypatch.setattr("arpent.appdb.accounts.now", lambda: row.expires_at + 1)
    assert accounts.resolve_session(s, new.token) is None
    assert s.scalar(select(UserSession)) is None


def test_disabled_user_loses_live_sessions(s):
    user = accounts.create_user(s, "a@b.fr", "A", "correct horse battery")
    new = accounts.open_session(s, user)
    user.disabled = True
    s.commit()
    assert accounts.resolve_session(s, new.token) is None


def test_invites_are_single_use_bound_and_expiring(s, monkeypatch):
    admin = accounts.create_user(s, "admin@b.fr", "Admin", "correct horse battery", is_admin=True)
    token, invite = accounts.create_invite(s, admin, "Guest@B.fr")
    s.commit()
    assert invite.id == accounts.digest(token) and invite.email == "guest@b.fr"
    with pytest.raises(accounts.AccountError, match="autre adresse"):
        accounts.accept_invite(s, token, "other@b.fr", "O", "correct horse battery")
    user = accounts.accept_invite(s, token, "guest@b.fr", "Guest", "correct horse battery")
    assert s.get(Invite, invite.id).used_by == user.id
    with pytest.raises(accounts.AccountError, match="invalide"):
        accounts.accept_invite(s, token, "guest2@b.fr", "G", "correct horse battery")
    open_token, _ = accounts.create_invite(s, None, days=1)
    s.commit()
    assert accounts.pending_invite(s, open_token) is not None
    assert accounts.pending_invite(s, "") is None
    monkeypatch.setattr("arpent.appdb.accounts.now", lambda: 10**12)
    assert accounts.pending_invite(s, open_token) is None


def test_deleting_a_user_cascades(s):
    user = accounts.create_user(s, "a@b.fr", "A", "correct horse battery")
    s.add(Favorite(user_id=user.id, listing_id="x", snapshot="{}"))
    accounts.audit(s, "login", user_id=user.id, ip="1.2.3.4", why="test")
    s.commit()
    s.delete(user)
    s.commit()
    assert s.scalar(select(Favorite)) is None
    # The audit trail outlives the account it describes.
    assert s.scalar(select(AuditLog)).detail == '{"why": "test"}'
    assert s.scalar(select(User)) is None

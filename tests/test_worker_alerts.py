"""arpent-worker (lot 9): alerts on saved searches, from listings.db only.

The clock is passed in (`run_once(now=…)`), so every window is exact; the
listings and price history are written straight into the demo world's
SQLite file, as the indexer would."""
from __future__ import annotations

import sqlite3
from email.message import EmailMessage

import pytest
from sqlalchemy import select

from arpent import duck, store
from arpent.appdb import accounts, db
from arpent.appdb.models import Notification, SavedSearch
from arpent.worker import __main__ as worker_main, alerts, mail

from .test_cache_search import _COLUMNS, _ad
from .test_web import world  # noqa: F401 — fixture re-export

T0 = 1_800_000_000  # the moment the searches were saved
HOUR = 3600


def _user(email="a@x.fr"):
    with db.session() as s:
        user = accounts.create_user(s, email, "Camille", "correct horse battery")
        s.commit()
        return user.id


def _search(user_id, query="city=Nancy", *, new=True, drop=True, email=False, name="Nancy"):
    with db.session() as s:
        row = SavedSearch(user_id=user_id, name=name, query=query, created_at=T0,
                          alert_new=new, alert_price_drop=drop, alert_email=email)
        s.add(row)
        s.commit()
        return row.id


@pytest.fixture
def listings(world):  # noqa: F811 — pytest fixture injection
    """Ads first seen before and after T0, and two price histories."""
    path = world / "listings.db"
    conn = sqlite3.connect(path)
    conn.executescript(store._VIEWS)
    conn.executemany(f"INSERT INTO listings ({_COLUMNS}) VALUES ({','.join('?' * 21)})", [
        _ad("old", 100_000, title="Déjà là", first_seen=T0 - HOUR),
        _ad("fresh", 150_000, title="T3 lumineux", first_seen=T0 + HOUR),
        _ad("elsewhere", 150_000, title="Strasbourg", city="Strasbourg", zipcode="67000",
            dept="67", first_seen=T0 + HOUR),
        _ad("symbolic", 1, title="Prix à débattre", first_seen=T0 - HOUR),
        _ad("cut", 180_000, title="Maison à saisir", first_seen=T0 - 30 * 86400),
    ])
    conn.executemany("INSERT INTO price_history (listing_id, observed_at, price) VALUES (?,?,?)", [
        ("cut", T0 - 30 * 86400, 200_000), ("cut", T0 + 2 * HOUR, 180_000),
        # A raise is not a drop.
        ("old", T0 - HOUR, 90_000), ("old", T0 + 2 * HOUR, 100_000),
        # Nor is « 1 € », which stands for no price at all.
        ("symbolic", T0 - HOUR, 90_000), ("symbolic", T0 + 2 * HOUR, 1),
    ])
    conn.commit()
    conn.close()
    duck.close()
    yield path
    duck.close()


def _notes(user_id=None):
    with db.session() as s:
        stmt = select(Notification).order_by(Notification.kind, Notification.listing_id)
        if user_id:
            stmt = stmt.where(Notification.user_id == user_id)
        return [(n.kind, n.listing_id, n.detail) for n in s.scalars(stmt)]


def test_new_ads_and_price_drops_once_each(listings):
    uid = _user()
    sid = _search(uid)
    first = alerts.run_once(now=T0 + 3 * HOUR)
    assert (first.searches, first.created, first.failed) == (1, 2, [])
    assert _notes() == [
        ("new_listing", "fresh", "150 000 € · Nancy"),
        ("price_drop", "cut", "−10 % : 200 000 € → 180 000 € · Nancy"),
    ]
    with db.session() as s:
        assert s.get(SavedSearch, sid).checked_at == T0 + 3 * HOUR - alerts.SETTLE_S
    # Run again, or with the watermark wound back: nothing new, nothing doubled.
    assert alerts.run_once(now=T0 + 4 * HOUR).created == 0
    with db.session() as s:
        s.get(SavedSearch, sid).checked_at = None
        s.commit()
    assert alerts.run_once(now=T0 + 4 * HOUR).created == 0
    assert len(_notes()) == 2


def test_only_what_was_asked_and_settled(listings):
    uid = _user()
    _search(uid, new=False, drop=True)
    # The drop happened at T0 + 2h: a pass 60 s later leaves it to settle.
    assert alerts.run_once(now=T0 + 2 * HOUR + 60).created == 0
    assert alerts.run_once(now=T0 + 3 * HOUR).created == 1
    assert [k for k, *_ in _notes()] == ["price_drop"]


def test_two_searches_one_ad_one_notification_per_person(listings):
    alice, bob = _user(), _user("b@x.fr")
    _search(alice, "city=Nancy")
    _search(alice, "city=Nancy&price_max=160000", drop=False, name="Pas cher")
    _search(bob, "city=Strasbourg", drop=False)
    alerts.run_once(now=T0 + 3 * HOUR)
    assert [n[1] for n in _notes(alice)] == ["fresh", "cut"]
    assert [n[1] for n in _notes(bob)] == ["elsewhere"]


def test_a_failing_read_keeps_the_watermark_and_catches_up(listings, monkeypatch):
    uid = _user()
    sid = _search(uid)

    def down(*_a, **_k):
        raise OSError("listings.db locked")

    monkeypatch.setattr(alerts, "query", down)
    result = alerts.run_once(now=T0 + 3 * HOUR)
    assert result.failed == [sid] and result.created == 0
    with db.session() as s:
        assert s.get(SavedSearch, sid).checked_at is None
    monkeypatch.setattr(alerts, "query", duck.query)
    assert alerts.run_once(now=T0 + 5 * HOUR).created == 2


def test_a_full_batch_moves_the_watermark_only_to_what_was_read(listings, monkeypatch):
    uid = _user()
    sid = _search(uid, drop=False)
    monkeypatch.setattr(alerts, "MAX_EVENTS", 1)
    conn = sqlite3.connect(listings)
    conn.execute(f"INSERT INTO listings ({_COLUMNS}) VALUES ({','.join('?' * 21)})",
                 _ad("later", 120_000, title="Encore", first_seen=T0 + 2 * HOUR))
    conn.commit()
    conn.close()
    duck.close()
    assert alerts.run_once(now=T0 + 3 * HOUR).created == 1
    with db.session() as s:
        assert s.get(SavedSearch, sid).checked_at == T0 + HOUR
    assert alerts.run_once(now=T0 + 3 * HOUR).created == 1
    assert [n[1] for n in _notes()] == ["fresh", "later"]


def test_the_worker_survives_an_unreachable_database(monkeypatch):
    def broken():
        raise OSError("app.db unreachable")

    monkeypatch.setattr(alerts, "run_once", lambda: broken())
    assert worker_main.main(["--once"]) == 1


def test_digest_mails_only_opted_in_fresh_unread(listings):
    alice, bob = _user(), _user("b@x.fr")
    _search(alice, email=True)
    _search(bob, "city=Strasbourg", drop=False, email=False)
    alerts.run_once(now=T0 + 3 * HOUR)
    with db.session() as s:
        for n in s.scalars(select(Notification)):
            n.created_at = T0 + 3 * HOUR
        s.commit()
    outbox: list[EmailMessage] = []

    def failing(msg):
        raise OSError("smtp down")

    with db.session() as s:
        assert mail.send_digests(s, T0 + 3 * HOUR, send=failing) == 0
        assert mail.send_digests(s, T0 + 3 * HOUR, send=outbox.append) == 1
        assert mail.send_digests(s, T0 + 3 * HOUR, send=outbox.append) == 0  # once only
    (msg,) = outbox
    assert msg["To"] == "a@x.fr" and msg["Subject"] == "2 nouveautés sur vos recherches"
    body = msg.get_content()
    assert "T3 lumineux" in body and "/annonces/fresh" in body and "Strasbourg" not in body


def test_digest_is_off_without_smtp(monkeypatch):
    monkeypatch.delenv("ARPENT_SMTP_HOST", raising=False)
    with db.session() as s:
        assert mail.send_digests(s, T0) == 0


def test_french_numbers():
    assert [alerts.percent(v) for v in (9.0909, 10.0, 0.04)] == ["9,1", "10", "0"]
    assert alerts.euros(464_400) == "464\u202f400 €"


def test_query_of_drops_view_and_paging():
    search = SavedSearch(query="city=Nancy&vue=carte&sort=price_asc&page=3&price_max=1000")
    assert alerts.query_of(search).model_dump(exclude_defaults=True) == {
        "city": "Nancy", "price_max": 1000.0}


def test_smtp_send_uses_tls_and_the_env_credentials(monkeypatch):
    calls = []

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            calls.append(("connect", host, port))

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def starttls(self):
            calls.append(("starttls",))

        def login(self, user, password):
            calls.append(("login", user, password))

        def send_message(self, msg):
            calls.append(("send", msg["To"]))

    monkeypatch.setattr(mail.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setenv("ARPENT_SMTP_HOST", "smtp.example")
    monkeypatch.setenv("ARPENT_SMTP_USER", "bot")
    monkeypatch.setenv("ARPENT_SMTP_PASSWORD", "s3cret")
    msg = EmailMessage()
    msg["To"] = "a@x.fr"
    assert mail.configured()
    mail.smtp_send(msg)
    assert calls == [("connect", "smtp.example", 587), ("starttls",),
                     ("login", "bot", "s3cret"), ("send", "a@x.fr")]


def test_a_long_digest_is_cut(listings):
    from arpent.appdb.models import User

    items = [Notification(title=f"Annonce {i}", detail="1 €", listing_id=f"l{i}") for i in range(25)]
    body = mail.message(User(email="a@x.fr", name="Camille"), items).get_content()
    assert body.count("/annonces/") == mail.MAX_LINES and "… et 5 autres." in body

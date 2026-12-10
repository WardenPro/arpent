"""Web Push (worker/push.py, /api/v1/push): who gets what, on which devices,
and never to an endpoint outside the known push services.

The browser side is played by a real P-256 key pair, so the message really is
encrypted (RFC 8291) and VAPID-signed; only the HTTP POST is caught."""
from __future__ import annotations

import base64
import os

import pytest
import pywebpush
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import select

from arpent.appdb import db
from arpent.appdb.models import Notification, PushSubscription
from arpent.worker import push

from .test_api_chats import app_with, login

NOW = 1_800_000_000
FCM = "https://fcm.googleapis.com/fcm/send/abc"


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _browser_keys() -> dict[str, str]:
    key = ec.generate_private_key(ec.SECP256R1())
    point = key.public_key().public_bytes(serialization.Encoding.X962,
                                          serialization.PublicFormat.UncompressedPoint)
    return {"p256dh": _b64(point), "auth": _b64(os.urandom(16))}


@pytest.fixture
def vapid(monkeypatch):
    key = push.generate_key()
    monkeypatch.setenv("ARPENT_VAPID_PRIVATE_KEY", key)
    monkeypatch.setenv("ARPENT_VAPID_SUBJECT", "mailto:admin@exemple.fr")
    return key


def _uid(c):
    return c.get("/api/v1/me").json()["id"]


def _note(user_id, listing, *, kind="ai_pick", search="Nancy", created=NOW - 60, **kw):
    with db.session() as s:
        n = Notification(user_id=user_id, kind=kind, listing_id=listing, event_at=1,
                         title=f"T3 {listing}", detail="12 % sous le marché",
                         search_name=search, created_at=created, **kw)
        s.add(n)
        s.commit()
        return n.id


def _device(user_id, endpoint=FCM):
    with db.session() as s:
        s.add(PushSubscription(user_id=user_id, endpoint=endpoint, **_browser_keys()))
        s.commit()


@pytest.mark.parametrize(("url", "ok"), [
    (FCM, True),
    ("https://updates.push.services.mozilla.com/wpush/v2/x", True),
    ("https://web.push.apple.com/QH", True),
    ("https://db5p.notify.windows.com/w/?token=x", True),
    ("http://fcm.googleapis.com/fcm/send/abc", False),
    ("https://fcm.googleapis.com:8443/x", False),
    ("https://evil-fcm.googleapis.com.attacker.fr/x", False),
    ("https://169.254.169.254/latest", False),
    ("https://arpent-api:8003/api", False),
])
def test_only_known_push_services(url, ok):
    assert push.endpoint_allowed(url) is ok


def test_keys_are_generated_and_the_public_one_derived(vapid, capsys):
    public = base64.urlsafe_b64decode(push.public_key() + "==")
    assert len(public) == 65 and public[0] == 4  # an uncompressed P-256 point
    assert push.main(["--keys"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("ARPENT_VAPID_PRIVATE_KEY=") and "clé publique" in out
    assert push.main([]) == 2


def test_messages_say_what_was_found():
    one = Notification(id=7, kind="price_drop", listing_id="a1", title="Maison",
                       detail="−10 %", search_name="Nancy")
    assert push.message([one]) == {"title": "Baisse de prix · Nancy", "body": "Maison — −10 %",
                                   "url": "/annonces/a1", "tag": "arpent-7"}
    picks = [Notification(kind="ai_pick", listing_id=f"p{i}", title=f"T{i}", detail="",
                          search_name="Nancy") for i in range(5)]
    msg = push.message(picks)
    assert msg["title"] == "Sélection IA · Nancy : 5 biens retenus"
    assert msg["body"] == "T0 · T1 · T2 et 2 autres" and msg["url"] == "/notifications"
    mixed = [picks[0], one]
    assert push.message(mixed)["title"] == "2 nouveautés sur vos recherches"


def test_each_person_gets_one_message_per_device_once(vapid):
    app, _ = app_with([{"text": "ok"}])
    alice, bob, carol = (_uid(login(app, f"{n}@x.fr")) for n in "abc")
    _device(alice)
    _device(alice, "https://updates.push.services.mozilla.com/wpush/v2/gone")
    _device(bob, "https://web.push.apple.com/bob")
    _note(alice, "x1")
    _note(alice, "x2")
    _note(alice, "old", created=NOW - 2 * push.FRESH_S)  # stale: never pushed
    _note(alice, "seen", read_at=NOW)  # already read: not news
    _note(bob, "y1", kind="new_listing")
    _note(carol, "z1")  # no device: nothing to do
    sent: list[tuple[str, dict]] = []
    bob_tries = []

    def send(device, data):
        if device.endpoint.endswith("/gone"):
            raise push.Gone
        if device.endpoint.endswith("/bob"):
            bob_tries.append(1)
            if len(bob_tries) == 1:
                raise OSError("push service down")
        sent.append((device.endpoint, data))

    with db.session() as s:
        assert push.send_pending(s, NOW, send=send) == 1  # Alice's FCM; Bob's failed
    assert [(e, d["title"]) for e, d in sent] == [(FCM, "Sélection IA · Nancy : 2 biens retenus")]
    with db.session() as s:
        endpoints = set(s.scalars(select(PushSubscription.endpoint)))
        assert endpoints == {FCM, "https://web.push.apple.com/bob"}  # the gone one forgotten
        assert push.send_pending(s, NOW, send=send) == 1  # Bob's retry; Alice's not again
    assert sent[-1][1]["title"] == "Nouvelle annonce · Nancy"
    with db.session() as s:
        assert push.send_pending(s, NOW, send=send) == 0


def test_nothing_is_sent_while_push_is_not_configured(monkeypatch):
    monkeypatch.delenv("ARPENT_VAPID_PRIVATE_KEY", raising=False)
    with db.session() as s:
        assert push.send_pending(s, NOW) == 0
    assert push.public_key() is None


class _Response:
    def __init__(self, status):
        self.status_code, self.text, self.headers, self.reason = status, "", {}, "Gone"


def test_a_real_message_is_encrypted_signed_and_posted(vapid, monkeypatch):
    posted = []

    def post(url, data=None, headers=None, timeout=None, **_kw):
        posted.append((url, data, headers))
        return _Response(201 if len(posted) == 1 else 410)

    monkeypatch.setattr(pywebpush.requests, "post", post)
    device = PushSubscription(endpoint=FCM, **_browser_keys())
    push.webpush_send(device, {"title": "Sélection IA", "body": "x"})
    ((url, body, headers),) = posted
    assert url == FCM and b"S\xc3\xa9lection" not in body  # encrypted, not plain JSON
    assert headers["content-encoding"] == "aes128gcm" and headers["ttl"] == str(push.TTL_S)
    assert headers["authorization"].startswith("vapid t=")
    with pytest.raises(push.Gone):
        push.webpush_send(device, {"title": "x"})


def test_api_subscribes_a_device_and_forgets_it(vapid):
    app, _ = app_with([{"text": "ok"}])
    alice, bob = login(app, "a@x.fr"), login(app, "b@x.fr")
    assert alice.get("/api/v1/push").json() == {"public_key": push.public_key()}
    keys = _browser_keys()
    assert alice.post("/api/v1/push/subscriptions",
                      json={"endpoint": "https://arpent-api:8003/x", "keys": keys}).status_code == 400
    assert alice.post("/api/v1/push/subscriptions",
                      json={"endpoint": FCM, "keys": keys}).status_code == 204
    # The same browser, now signed in as Bob, takes the device over.
    assert bob.post("/api/v1/push/subscriptions",
                    json={"endpoint": FCM, "keys": keys}).status_code == 204
    with db.session() as s:
        (row,) = s.scalars(select(PushSubscription)).all()
        assert row.user_id == _uid(bob)
    # Alice cannot forget Bob's device; Bob can.
    alice.post("/api/v1/push/unsubscribe", json={"endpoint": FCM})
    with db.session() as s:
        assert s.scalar(select(PushSubscription.id)) is not None
    assert bob.post("/api/v1/push/unsubscribe", json={"endpoint": FCM}).status_code == 204
    with db.session() as s:
        assert s.scalar(select(PushSubscription.id)) is None


def test_api_caps_the_devices_and_refuses_when_push_is_off(vapid, monkeypatch):
    app, _ = app_with([{"text": "ok"}])
    c = login(app, "a@x.fr")
    keys = _browser_keys()
    for i in range(10):
        assert c.post("/api/v1/push/subscriptions",
                      json={"endpoint": f"{FCM}/{i}", "keys": keys}).status_code == 204
    r = c.post("/api/v1/push/subscriptions", json={"endpoint": f"{FCM}/10", "keys": keys})
    assert r.status_code == 409
    monkeypatch.delenv("ARPENT_VAPID_PRIVATE_KEY")
    assert c.get("/api/v1/push").json() == {"public_key": None}
    r = c.post("/api/v1/push/subscriptions", json={"endpoint": f"{FCM}/0", "keys": keys})
    assert r.status_code == 503

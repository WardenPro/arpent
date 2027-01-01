"""Lot 10: the monthly quota, the admin's accounts and invitations, the
service status page. Every admin route refuses members (403)."""
from __future__ import annotations

import time
from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from arpent import budget
from arpent.appdb import db, quota
from arpent.appdb.models import (
    AuditLog,
    Chat,
    Document,
    PriceWatchDay,
    Usage,
    User,
    UserSession,
    now,
)
from arpent.assistant import config
from arpent.documents import store

from .pdfs import make_pdf
from .test_api_chats import app_with, events, login

DEC = 1_796_083_200  # 2026-12-01T00:00:00Z


def _spend(user_id: str, *, usd: float = 0.0, tokens: int = 0, at: int | None = None) -> None:
    with db.session() as s:
        s.add(Usage(user_id=user_id, model="local/rapide", input_tokens=tokens, output_tokens=0,
                    cost_usd=usd, at=now() if at is None else at))
        s.commit()


def _user(email: str) -> User:
    with db.session() as s:
        user = s.scalar(select(User).where(User.email == email))
        assert user is not None
        s.expunge(user)
        return user


def test_month_is_the_utc_calendar_month():
    assert quota.month_bounds(DEC) == (DEC, 1_798_761_600)
    assert quota.month_bounds(1_798_761_599) == (DEC, 1_798_761_600)  # 31 Dec, 23:59:59
    m = quota.Month(spent_usd=1, tokens=10, limit_usd=4, limit_tokens=20, resets_at=1_798_761_600)
    assert m.percent == 50 and not m.exhausted  # the fuller measure counts
    assert quota.Month(5, 0, 0, 0, 0).percent == 0  # 0 = no limit
    assert "1er janvier" in quota.refusal(m)


def test_my_month_counts_this_month_only(monkeypatch):
    monkeypatch.setenv("ARPENT_QUOTA_USD", "2")
    monkeypatch.setenv("ARPENT_QUOTA_TOKENS", "0")
    app, _ = app_with([{"text": "ok"}])
    c = login(app, "a@x.fr")
    uid = _user("a@x.fr").id
    _spend(uid, usd=0.5, tokens=1000)
    _spend(uid, usd=9, at=DEC - 10)  # last month: forgotten
    month = c.get("/api/v1/me/month").json()
    assert month["spent_usd"] == 0.5 and month["tokens"] == 1000
    assert (month["limit_usd"], month["limit_tokens"], month["percent"]) == (2, 0, 25)


def test_a_used_up_month_refuses_new_messages(monkeypatch):
    monkeypatch.setenv("ARPENT_QUOTA_USD", "1")
    app, fake = app_with([{"text": "ok"}])
    c = login(app, "a@x.fr")
    chat = c.post("/api/v1/chats", json={}).json()
    _spend(_user("a@x.fr").id, usd=1.0)
    r = c.post(f"/api/v1/chats/{chat['id']}/messages", json={"text": "x"})
    assert r.status_code == 429 and "quota du mois" in r.json()["detail"]
    assert fake.seen == []  # the model was never called


def test_the_admin_sets_a_quota_and_resets_it(monkeypatch):
    monkeypatch.setenv("ARPENT_QUOTA_USD", "1")
    app, _ = app_with([{"text": "ok"}])
    admin, member = login(app, "boss@x.fr", admin=True), login(app, "a@x.fr")
    uid = _user("a@x.fr").id
    _spend(uid, usd=1.0)
    chat = member.post("/api/v1/chats", json={}).json()
    assert member.post(f"/api/v1/chats/{chat['id']}/messages", json={"text": "x"}).status_code == 429
    raised = admin.patch(f"/api/v1/admin/users/{uid}", json={"quota_usd": 10}).json()
    assert raised["quota_usd"] == 10 and raised["month"]["percent"] == 10
    evs = events(member.post(f"/api/v1/chats/{chat['id']}/messages", json={"text": "x"}))
    assert evs[-1][0] == "done"
    back = admin.patch(f"/api/v1/admin/users/{uid}", json={"quota_usd": None}).json()
    assert back["quota_usd"] is None and back["month"]["limit_usd"] == 1
    listed = {u["email"]: u for u in admin.get("/api/v1/admin/users").json()}
    assert listed["a@x.fr"]["month"]["spent_usd"] > 1


def test_disabling_signs_out_and_an_admin_keeps_their_own_access():
    app, _ = app_with([{"text": "ok"}])
    admin, member = login(app, "boss@x.fr", admin=True), login(app, "a@x.fr")
    boss, uid = _user("boss@x.fr").id, _user("a@x.fr").id
    for body in ({"disabled": True}, {"is_admin": False}):
        assert admin.patch(f"/api/v1/admin/users/{boss}", json=body).status_code == 400
    assert admin.delete(f"/api/v1/admin/users/{boss}").status_code == 400
    assert admin.patch(f"/api/v1/admin/users/{uid}", json={"disabled": True}).json()["disabled"]
    assert member.get("/api/v1/me").status_code == 401
    with db.session() as s:
        assert s.scalars(select(UserSession).where(UserSession.user_id == uid)).all() == []
    assert admin.patch(f"/api/v1/admin/users/{'0' * 32}", json={}).status_code == 404


def test_deleting_an_account_removes_its_data_and_files():
    app, _ = app_with([{"text": "ok"}])
    admin, member = login(app, "boss@x.fr", admin=True), login(app, "a@x.fr")
    uid = _user("a@x.fr").id
    doc = member.post("/api/v1/documents",
                      files={"file": ("c.pdf", make_pdf(["Compromis"]), "application/pdf")}).json()
    chat = member.post("/api/v1/chats", json={}).json()
    events(member.post(f"/api/v1/chats/{chat['id']}/messages", json={"text": "x"}))
    path = store.path_for(uid, doc["id"])
    assert path.exists()
    assert admin.delete(f"/api/v1/admin/users/{uid}").status_code == 204
    assert not path.exists() and not path.parent.exists()
    with db.session() as s:
        assert s.get(User, uid) is None
        assert s.scalars(select(Document).where(Document.user_id == uid)).all() == []
        assert s.scalars(select(Usage).where(Usage.user_id == uid)).all() == []
        # The trace of who deleted whom stays (T14).
        assert s.scalar(select(AuditLog).where(AuditLog.action == "user_deleted")) is not None
    assert member.get("/api/v1/me").status_code == 401
    assert admin.delete(f"/api/v1/admin/users/{uid}").status_code == 404


def test_pending_invites_are_listed_and_revoked():
    app, _ = app_with([{"text": "ok"}])
    admin = login(app, "boss@x.fr", admin=True)
    token = admin.post("/api/v1/admin/invites", json={"email": "ami@x.fr"}).json()["token"]
    (pending,) = admin.get("/api/v1/admin/invites").json()
    assert pending["email"] == "ami@x.fr" and token not in str(pending)
    assert admin.delete(f"/api/v1/admin/invites/{pending['id']}").status_code == 204
    assert admin.get("/api/v1/admin/invites").json() == []
    assert admin.delete(f"/api/v1/admin/invites/{pending['id']}").status_code == 404
    guest = app_with([])[0]
    r = TestClient(guest, base_url="https://testserver").post(
        "/api/v1/auth/register",
        json={"token": token, "email": "ami@x.fr", "password": "correct horse battery"})
    assert r.status_code == 404


def test_status_shows_providers_mcp_and_databases_without_secrets(monkeypatch):
    monkeypatch.setenv("ARPENT_RELEASE", "v0.1.90")
    monkeypatch.setenv("SECRET_KEY_VAR", "sk-live-123")
    app, _ = app_with([{"text": "OK"}])
    admin = login(app, "boss@x.fr", admin=True)
    body = admin.get("/api/v1/admin/status").json()
    assert body["release"] == "v0.1.90"
    assert body["providers"] == [{"name": "local", "type": "fake", "models": ["local/rapide"], "labels": ["Rapide"],
                                  "vision": [False], "key_set": True}]
    assert body["mcp"]["ok"] and body["mcp"]["tools"] > 10
    assert set(body["databases"]) >= {"listings_db", "dvf_db"}
    assert "sk-live" not in str(body)
    monkeypatch.delenv("ARPENT_RELEASE")
    assert admin.get("/api/v1/admin/status").json()["release"] is None


def test_status_tells_the_price_readings_of_the_day():
    app, _ = app_with([])
    admin = login(app, "boss@x.fr", admin=True)

    def watch():
        return admin.get("/api/v1/admin/status").json()["price_watch"]

    assert watch() is None  # no worker ever ran
    t = int(time.time())
    yesterday = budget.utc_day(t - 86400)
    with db.session() as s:
        s.add(PriceWatchDay(day=yesterday, usd=0.09, favorites=40, areas=6, last_pass_at=t - 86400,
                            ceiling_usd=0.1, stopped="ceiling"))
        s.commit()
    # Yesterday's figures are not today's, nor is the ceiling it reached; its
    # last pass is still the last one.
    assert watch() == {"last_pass_at": t - 86400, "favorites": 0, "areas": 0, "spent_usd": 0,
                       "ceiling_usd": 0.1, "stopped": None, "paused_until": None}
    with db.session() as s:
        s.add(PriceWatchDay(day=budget.utc_day(t), usd=0.012345, favorites=7, areas=1, last_pass_at=t,
                            ceiling_usd=0.1, stopped="blocked", paused_until=t + 60))
        s.commit()
    assert watch() == {"last_pass_at": t, "favorites": 7, "areas": 1, "spent_usd": 0.0123,
                       "ceiling_usd": 0.1, "stopped": "blocked", "paused_until": t + 60}


@pytest.mark.parametrize(("age_days", "stopped", "told"), [
    (0, "ceiling", "ceiling"), (0, "global_ceiling", "global_ceiling"),
    (1, "ceiling", None), (1, "global_ceiling", None),
    # Not a matter of the day: still true until a pass says otherwise.
    (1, "blocked", "blocked"),
])
def test_status_tells_a_ceiling_for_its_day_alone(age_days, stopped, told, monkeypatch):
    t = int(time.time())
    monkeypatch.setattr("arpent.api.routers.admin.now", lambda: t)
    app, _ = app_with([])
    admin = login(app, "boss@x.fr", admin=True)
    at = t - age_days * 86400
    paused_until = t + 60 if stopped == "blocked" else None
    with db.session() as s:
        s.add(PriceWatchDay(day=budget.utc_day(at), usd=0.1, favorites=1, areas=0, last_pass_at=at,
                            ceiling_usd=0.1, stopped=stopped, paused_until=paused_until))
        s.commit()
    watch = admin.get("/api/v1/admin/status").json()["price_watch"]
    assert (watch["stopped"], watch["paused_until"]) == (told, paused_until)


def test_status_when_the_mcp_is_down():
    @asynccontextmanager
    async def broken(policy):
        raise OSError("refused")
        yield  # pragma: no cover

    app, _ = app_with([], tools=broken)
    assert login(app, "boss@x.fr", admin=True).get("/api/v1/admin/status").json()["mcp"] == {
        "ok": False, "tools": 0}


@pytest.mark.parametrize("script, ok", [([{"text": "OK"}], True),
                                        ([{"error": "le fournisseur a répondu 401"}], False)])
def test_testing_a_provider(script, ok):
    app, _ = app_with(script)
    admin = login(app, "boss@x.fr", admin=True)
    r = admin.post("/api/v1/admin/providers/test", json={"model": "local/rapide"}).json()
    assert r["ok"] is ok and (ok or "401" in r["error"])
    assert admin.post("/api/v1/admin/providers/test", json={"model": "nope/x"}).status_code == 400
    with db.session() as s:
        assert s.scalars(select(Usage)).all() == []  # a test costs nobody's month


def test_renaming_a_model_rewrites_the_file_and_moves_its_conversations(tmp_path, monkeypatch):
    path = tmp_path / "providers.yaml"
    path.write_text("providers:\n  local:\n    type: fake\n    models:\n"
                    "      rapide:free: {label: Rapide}  # gratuit\n"
                    "default_model: local/rapide:free\n", encoding="utf-8")
    monkeypatch.setenv("ARPENT_PROVIDERS", str(path))
    app, _ = app_with([{"text": "OK"}])
    app.state.assistant.config = config.load(path)
    admin = login(app, "boss@x.fr", admin=True)
    boss = _user("boss@x.fr")
    with db.session() as s:
        s.add_all([Chat(user_id=boss.id, model="local/rapide:free", council_model="local/rapide:free"),
                   Chat(user_id=boss.id, model="local/autre")])
        s.commit()

    r = admin.put("/api/v1/admin/providers/model", json={"model": "local/rapide:free", "name": " rapide "})
    assert r.status_code == 200
    assert r.json()["providers"][0]["models"] == ["local/rapide"]
    assert r.json()["default_model"] == "local/rapide"
    assert '      "rapide": {label: Rapide}  # gratuit\n' in path.read_text(encoding="utf-8")
    assert app.state.assistant.config.model_ids() == ["local/rapide"]
    with db.session() as s:
        assert sorted((c.model, c.council_model) for c in s.scalars(select(Chat))) == [
            ("local/autre", None), ("local/rapide", "local/rapide")]
        assert s.scalar(select(AuditLog).where(AuditLog.action == "model_renamed")) is not None

    same = admin.put("/api/v1/admin/providers/model", json={"model": "local/rapide", "name": "rapide"})
    assert same.status_code == 200
    for body, why in [({"model": "local/nope", "name": "x"}, "modèle inconnu"),
                      ({"model": "nope/rapide", "name": "x"}, "modèle inconnu"),
                      ({"model": "local/rapide", "name": "a b"}, "invalide")]:
        r = admin.put("/api/v1/admin/providers/model", json=body)
        assert r.status_code == 400 and why in r.json()["detail"], body


def test_a_read_only_providers_file_is_said(tmp_path, monkeypatch):
    path = tmp_path / "providers.yaml"
    path.write_text("providers:\n  local:\n    type: fake\n    models:\n      rapide: {}\n",
                    encoding="utf-8")
    monkeypatch.setenv("ARPENT_PROVIDERS", str(path))
    app, _ = app_with([])
    admin = login(app, "boss@x.fr", admin=True)
    monkeypatch.setattr(type(path), "write_text", lambda *a, **k: (_ for _ in ()).throw(
        PermissionError("read-only")))
    r = admin.put("/api/v1/admin/providers/model", json={"model": "local/rapide", "name": "x"})
    assert r.status_code == 400
    assert r.json()["detail"] == "providers.yaml n'a pas pu être réécrit (PermissionError)"
    assert app.state.assistant.config.model_ids() == ["local/rapide"]


def test_every_admin_route_refuses_members():
    app, _ = app_with([])
    c = login(app, "a@x.fr")
    some = "0" * 32
    for method, path, body in [
        ("get", "/api/v1/admin/invites", None), ("delete", f"/api/v1/admin/invites/{'0' * 64}", None),
        ("patch", f"/api/v1/admin/users/{some}", {}), ("delete", f"/api/v1/admin/users/{some}", None),
        ("get", "/api/v1/admin/status", None),
        ("post", "/api/v1/admin/providers/test", {"model": "local/rapide"}),
        ("put", "/api/v1/admin/providers/model", {"model": "local/rapide", "name": "x"}),
    ]:
        kwargs = {"json": body} if body is not None else {}
        assert getattr(c, method)(path, **kwargs).status_code == 403, path


def test_changing_the_name_the_picker_shows(tmp_path, monkeypatch):
    path = tmp_path / "providers.yaml"
    path.write_text("providers:\n  local:\n    type: fake\n    models:\n"
                    "      rapide:free: {label: Muse, context: 64000}  # gratuit\n"
                    "      autre: {}\n"
                    "default_model: local/rapide:free\n", encoding="utf-8")
    monkeypatch.setenv("ARPENT_PROVIDERS", str(path))
    app, _ = app_with([{"text": "OK"}])
    app.state.assistant.config = config.load(path)
    admin = login(app, "boss@x.fr", admin=True)
    assert admin.get("/api/v1/admin/status").json()["providers"][0]["labels"] == ["Muse", "autre"]

    # The slug and the label in one go: the rename, then the label on the new key.
    r = admin.put("/api/v1/admin/providers/model",
                  json={"model": "local/rapide:free", "name": "gemma", "label": " Gemma "})
    assert r.status_code == 200
    assert r.json()["providers"][0]["models"] == ["local/gemma", "local/autre"]
    assert r.json()["providers"][0]["labels"] == ["Gemma", "autre"]
    assert '      "gemma": {label: "Gemma", context: 64000}  # gratuit\n' in path.read_text(encoding="utf-8")
    assert app.state.assistant.config.public_models()[0]["label"] == "Gemma"

    # The label alone: the slug stays, the conversations are not touched.
    r = admin.put("/api/v1/admin/providers/model",
                  json={"model": "local/autre", "name": "autre", "label": "Autre"})
    assert r.json()["providers"][0]["labels"] == ["Gemma", "Autre"]
    with db.session() as s:
        actions = [a.action for a in s.scalars(select(AuditLog).order_by(AuditLog.id))]
    assert actions.count("model_renamed") == 1 and actions.count("model_relabeled") == 2

    unchanged = path.read_text(encoding="utf-8")
    r = admin.put("/api/v1/admin/providers/model",
                  json={"model": "local/autre", "name": "autre", "label": "Autre"})
    assert r.status_code == 200 and path.read_text(encoding="utf-8") == unchanged
    r = admin.put("/api/v1/admin/providers/model",
                  json={"model": "local/autre", "name": "autre", "label": "   "})
    assert r.status_code == 400 and "nom affiché" in r.json()["detail"]
    r = admin.put("/api/v1/admin/providers/model",
                  json={"model": "local/autre", "name": "autre", "label": "x" * 41})
    assert r.status_code == 422


def test_marking_a_model_as_reading_images(tmp_path, monkeypatch):
    path = tmp_path / "providers.yaml"
    path.write_text("providers:\n  local:\n    type: fake\n    models:\n"
                    "      nano: {label: Mistral 5, context: 64000}  # gratuit\n"
                    "      autre: {vision: true}\n", encoding="utf-8")
    monkeypatch.setenv("ARPENT_PROVIDERS", str(path))
    app, _ = app_with([{"text": "OK"}])
    app.state.assistant.config = config.load(path)
    admin = login(app, "boss@x.fr", admin=True)
    assert admin.get("/api/v1/admin/status").json()["providers"][0]["vision"] == [False, True]

    r = admin.put("/api/v1/admin/providers/model",
                  json={"model": "local/nano", "name": "nano", "vision": True})
    assert r.status_code == 200
    assert r.json()["providers"][0]["vision"] == [True, True]
    assert r.json()["providers"][0]["labels"] == ["Mistral 5", "autre"]
    assert "      nano: {vision: true, label: Mistral 5, context: 64000}  # gratuit\n" in path.read_text(
        encoding="utf-8")
    # The picker learns it: the composer stops warning that the image stays out.
    assert app.state.assistant.config.public_models()[0]["vision"] is True

    unchanged = path.read_text(encoding="utf-8")
    r = admin.put("/api/v1/admin/providers/model",
                  json={"model": "local/nano", "name": "nano", "vision": True})
    assert r.status_code == 200 and path.read_text(encoding="utf-8") == unchanged
    r = admin.put("/api/v1/admin/providers/model",
                  json={"model": "local/autre", "name": "autre", "vision": False})
    assert r.json()["providers"][0]["vision"] == [True, False]
    with db.session() as s:
        actions = [a.action for a in s.scalars(select(AuditLog).order_by(AuditLog.id))]
    assert actions.count("model_vision_set") == 2
    assert "model_renamed" not in actions and "model_relabeled" not in actions

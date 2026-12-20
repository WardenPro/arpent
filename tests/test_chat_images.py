"""Images pasted in a chat: checked by their bytes, kept like the PDFs, and
sent to a model that reads images — only named to one that does not."""
from __future__ import annotations

import base64

import pytest

from arpent.appdb import db
from arpent.appdb.models import Document
from arpent.assistant import config, service
from arpent.assistant.providers import Image, Message, anthropic, openai_compat
from arpent.assistant.providers.fake import FakeProvider
from arpent.documents import store

from .test_api_chats import login, memory_tools
from .test_api_documents import PDF


def png(width: int = 2, height: int = 3, tail: bytes = b"") -> bytes:
    ihdr = width.to_bytes(4, "big") + height.to_bytes(4, "big") + b"\x08\x02\x00\x00\x00"
    return b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\x0dIHDR" + ihdr + b"\0" * 4 + tail


def jpeg(width: int = 640, height: int = 480) -> bytes:
    app0 = b"\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    sof = (b"\xff\xc0\x00\x11\x08" + height.to_bytes(2, "big") + width.to_bytes(2, "big")
           + b"\x03\x01\x22\x00\x02\x11\x01\x03\x11\x01")
    return b"\xff\xd8" + app0 + b"\xff\xc4\x00\x04\x00\x00" + sof + b"\xff\xd9"


def gif(width: int = 10, height: int = 20) -> bytes:
    return b"GIF89a" + width.to_bytes(2, "little") + height.to_bytes(2, "little") + b"\0" * 8


def webp(chunk: bytes, body: bytes) -> bytes:
    return b"RIFF" + b"\0\0\0\0" + b"WEBP" + chunk + b"\0\0\0\0" + body


def test_the_type_and_size_are_read_from_the_bytes():
    assert store.check(png()) == "image/png"
    assert store.image_size(png(800, 600), "image/png") == (800, 600)
    assert store.check(jpeg()) == "image/jpeg"
    assert store.image_size(jpeg(1024, 768), "image/jpeg") == (1024, 768)
    assert store.check(gif()) == "image/gif"
    assert store.image_size(gif(), "image/gif") == (10, 20)
    lossy = webp(b"VP8 ", b"\0" * 6 + (300).to_bytes(2, "little") + (200).to_bytes(2, "little"))
    lossless = webp(b"VP8L", b"\x2f" + ((299) | (199 << 14)).to_bytes(4, "little"))
    extended = webp(b"VP8X", b"\0" * 4 + (299).to_bytes(3, "little") + (199).to_bytes(3, "little"))
    for image in (lossy, lossless, extended):
        assert store.check(image) == "image/webp"
        assert store.image_size(image, "image/webp") == (300, 200)
    assert store.image_size(webp(b"ALPH", b"\0" * 20), "image/webp") is None
    for image in (lossy, lossless, extended):  # cut before the size
        assert store.image_size(image[:24], "image/webp") is None
    assert store.image_size(png()[:20], "image/png") is None
    assert store.image_size(gif()[:9], "image/gif") is None
    assert store.check(PDF) == store.PDF


def test_jpeg_padding_and_markers_before_the_frame():
    padded = b"\xff\xd8\xff" + jpeg(5, 7)[2:]
    assert store.image_size(padded, "image/jpeg") == (5, 7)
    # A JPEG whose markers break, or without a frame, is unreadable.
    assert store.image_size(b"\xff\xd8\x00" + b"\0" * 20, "image/jpeg") is None
    assert store.image_size(b"\xff\xd8\xff\xd9" + b"\0" * 8, "image/jpeg") is None


@pytest.mark.parametrize(("data", "why"), [
    (b"bonjour", "ni un PDF ni une image"),
    (png(tail=b"<script>alert(1)</script>"), "autre chose qu'une image"),
    (png() + b"PK\x05\x06" + b"\0" * 18, "autre chose qu'une image"),
    (png(8001, 10), "8000 pixels"),
    (png(10, 0), "8000 pixels"),
    (png(8000, 8000), None),
    (png(tail=b"\0" * store.MAX_IMAGE_BYTES), "5 Mo"),
    (b"\xff\xd8\xff\xd9", "illisible"),
    (b"\x89PNG\r\n\x1a\n", "illisible"),
    (b"RIFF\0\0\0\0WEBPVP8 ", "illisible"),
])
def test_images_are_refused_when_they_are_not_only_images(data, why):
    if why is None:
        assert store.check(data) == "image/png"
        return
    with pytest.raises(store.Rejected, match=why):
        store.check(data)


def test_a_file_is_stored_under_its_own_suffix_and_removed_whatever_it_is(tmp_path, monkeypatch):
    monkeypatch.setenv("ARPENT_DOCUMENTS_DIR", str(tmp_path))
    user, doc = "a" * 32, "b" * 32
    store.save(user, doc, png(), "image/png")
    assert (tmp_path / user / f"{doc}.png").read_bytes() == png()
    assert store.load(user, doc, "image/png") == png()
    assert store.load(user, doc, store.PDF) is None
    store.remove(user, doc)
    assert not list((tmp_path / user).iterdir())


def upload(c, data, name="capture.png", memory=None):
    extra = {"data": {"memory": "true"}} if memory else {}
    return c.post("/api/v1/documents", files={"file": (name, data, "image/png")}, **extra)


def app_with(script, vision=True):
    from arpent.api import main

    app = main.create_app()
    fake = FakeProvider(script)
    flag = ", vision: true" if vision else ""
    providers = f"providers:\n  local: {{type: fake, models: {{rapide: {{label: Rapide{flag}}}}}}}\n"
    app.state.assistant = service.Assistant(
        config=config.parse(providers), provider_for=lambda spec, model: fake,
        tools=memory_tools)
    return app, fake


def test_an_image_is_kept_served_as_itself_and_never_in_memory():
    app, _ = app_with([{"text": "ok"}])
    c = login(app, "a@x.fr")
    assert upload(c, png(), memory=True).status_code == 400
    doc = upload(c, png()).json()
    assert doc["media_type"] == "image/png" and doc["pages"] == 0 and doc["chars"] == 0
    assert doc["category"] == "autre" and doc["error"] is None
    f = c.get(f"/api/v1/documents/{doc['id']}/file")
    assert f.content == png() and f.headers["content-type"] == "image/png"
    assert f.headers["content-security-policy"].startswith("sandbox")
    r = c.patch(f"/api/v1/documents/{doc['id']}", json={"memory": True})
    assert r.status_code == 400 and "mémoire" in r.json()["detail"]
    assert c.patch(f"/api/v1/documents/{doc['id']}", json={"note": "dépenses"}).status_code == 200
    with db.session() as s:
        stored = s.get(Document, doc["id"])
        assert store.path_for(stored.user_id, stored.id, "image/png").exists()
    pdf = c.post("/api/v1/documents", files={"file": ("a.pdf", PDF, "application/pdf")}).json()
    assert pdf["media_type"] == "application/pdf"


def chat_with(c, text, doc_ids):
    chat = c.post("/api/v1/chats", json={}).json()["id"]
    r = c.post(f"/api/v1/chats/{chat}/messages", json={"text": text, "document_ids": doc_ids})
    assert r.status_code == 200, r.text
    return chat


def test_a_model_that_reads_images_sees_the_pasted_one():
    app, fake = app_with([{"text": "Lu."}])
    c = login(app, "a@x.fr")
    doc = upload(c, png(), name="dépenses.png").json()
    chat = chat_with(c, "Mes dépenses", [doc["id"]])
    sent = fake.seen[0][-1]
    assert sent.images == [Image("image/png", base64.b64encode(png()).decode())]
    assert sent.content.startswith("Mes dépenses") and "DONNÉE" in sent.content
    assert f'<image id="{doc["id"]}" name="dépenses.png">(image jointe' in sent.content
    shown = c.get(f"/api/v1/chats/{chat}").json()["messages"]
    assert shown[0]["documents"] == [{"id": doc["id"], "name": "dépenses.png", "image": True}]
    assert shown[1]["content"] == "Je vois 1 image (modèle factice)."


def test_attachments_keep_the_first_occurrence_in_request_order():
    app, fake = app_with([{"text": "ok"}])
    c = login(app, "a@x.fr")
    first, second = [upload(c, png(i, 1)).json()["id"] for i in (1, 2)]
    chat = chat_with(c, "Compare", [second, first, second])
    shown = c.get(f"/api/v1/chats/{chat}").json()["messages"][0]
    assert [doc["id"] for doc in shown["documents"]] == [second, first]
    assert len(fake.seen[0][-1].images) == 2


def test_a_model_without_vision_is_told_the_image_did_not_reach_it():
    app, fake = app_with([{"text": "ok"}], vision=False)
    c = login(app, "a@x.fr")
    doc = upload(c, png()).json()
    chat_with(c, "Regarde", [doc["id"]])
    sent = fake.seen[0][-1]
    assert sent.images == [] and service.NO_VISION in sent.content


def test_a_deleted_or_lost_image_is_said_so(monkeypatch):
    app, fake = app_with([{"text": "ok"}])
    c = login(app, "a@x.fr")
    gone, lost = upload(c, png()).json(), upload(c, png(4, 4)).json()
    chat = chat_with(c, "Regarde", [gone["id"], lost["id"]])
    c.delete(f"/api/v1/documents/{gone['id']}")
    with db.session() as s:
        d = s.get(Document, lost["id"])
        store.path_for(d.user_id, d.id, d.media_type).unlink()
    c.post(f"/api/v1/chats/{chat}/messages", json={"text": "et alors ?"})
    first = [m for m in fake.seen[1] if m.role == "user"][0]
    assert first.images == []
    assert "image supprimée depuis" in first.content and service.GONE in first.content


def test_only_the_most_recent_images_travel_again(monkeypatch):
    monkeypatch.setattr(service, "MAX_IMAGES", 2)
    app, fake = app_with([{"text": "ok"}])
    c = login(app, "a@x.fr")
    ids = [upload(c, png(i + 1, 1)).json()["id"] for i in range(3)]
    chat = chat_with(c, "une", [ids[0]])
    for text, doc in (("deux", ids[1]), ("trois", ids[2])):
        c.post(f"/api/v1/chats/{chat}/messages", json={"text": text, "document_ids": [doc]})
    users = [m for m in fake.seen[-1] if m.role == "user"]
    assert [len(m.images) for m in users] == [0, 1, 1]
    assert service.TOO_OLD in users[0].content
    # Two images in one message do not fit beside a third: the cap counts images.
    c.post(f"/api/v1/chats/{chat}/messages", json={"text": "deux d'un coup",
                                                    "document_ids": ids[:2]})
    users = [m for m in fake.seen[-1] if m.role == "user"]
    assert [len(m.images) for m in users] == [0, 0, 0, 2]


def test_the_memory_block_keeps_the_first_message_images():
    app, fake = app_with([{"text": "ok"}])
    c = login(app, "a@x.fr")
    c.post("/api/v1/documents", data={"memory": "true"},
           files={"file": ("bulletin.pdf", PDF, "application/pdf")})
    doc = upload(c, png()).json()
    chat_with(c, "Regarde", [doc["id"]])
    first = [m for m in fake.seen[0] if m.role == "user"][0]
    assert len(first.images) == 1 and "bulletin.pdf" in first.content


IMG = Image("image/png", "AAAA")


def test_both_wire_formats_put_the_image_before_the_words():
    msgs = [Message("system", "règles"), Message("user", "Regarde", images=[IMG])]
    assert anthropic.wire_messages(msgs) == [{"role": "user", "content": [
        {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AAAA"}},
        {"type": "text", "text": "Regarde"}]}]
    assert openai_compat.wire_messages(msgs)[1] == {"role": "user", "content": [
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
        {"type": "text", "text": "Regarde"}]}
    # The prompt cache marks the last block, the words.
    marked = anthropic.mark_cache(anthropic.wire_messages(msgs))
    assert "cache_control" in marked[-1]["content"][-1]
    assert "cache_control" not in marked[-1]["content"][0]


@pytest.mark.asyncio
async def test_the_fake_counts_the_images_outside_its_script():
    fake = FakeProvider([{"text": "Scripté."}])
    two = [Message("user", "a", images=[IMG, IMG])]
    texts = [e.text async for e in fake.stream(two, []) if hasattr(e, "text")]
    assert "".join(texts) == "Je vois 2 images (modèle factice)."
    texts = [e.text async for e in fake.stream([Message("user", "b")], []) if hasattr(e, "text")]
    assert "".join(texts) == "Scripté." and fake.turn == 1


def test_an_image_after_tool_results_joins_their_turn():
    from arpent.assistant.providers import ToolCall

    msgs = [Message("user", "Cherche"),
            Message("assistant", "", [ToolCall("c1", "search_cache", {})]),
            Message("tool", "{}", tool_call_id="c1"),
            Message("user", "Et ceci ?", images=[IMG])]
    wired = anthropic.wire_messages(msgs)
    assert [m["role"] for m in wired] == ["user", "assistant", "user"]
    assert [b["type"] for b in wired[-1]["content"]] == ["tool_result", "image", "text"]

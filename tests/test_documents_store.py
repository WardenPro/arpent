"""documents/store.py and the extraction child (THREAT_MODEL T11): whatever
bytes arrive, the API gets an answer — text or a reason — and never a crash,
a hang or a blown memory."""
from __future__ import annotations

import subprocess
import sys

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from arpent.api import upload_limit
from arpent.documents import store

from .hypothesis_profiles import examples
from .pdfs import flate_bomb, make_pdf


def test_text_comes_out_page_by_page():
    got = store.extract(make_pdf(["Page un", "Page (deux)"], compress=True))
    # A line with a form feed between pages: the assistant's grep counts them.
    assert got == store.Extracted(pages=2, text="Page un\n\f\nPage (deux)")


def test_a_decompression_bomb_is_contained():
    got = store.extract(flate_bomb())
    assert got.error and got.text == ""


def test_the_child_cannot_take_more_memory_than_its_cap():
    if sys.platform == "win32":
        pytest.skip("no RLIMIT_AS on Windows: the wall-clock timeout is the limit there")
    code = ("from arpent.documents.extract import _limit_self\n_limit_self()\n"
            "x = bytearray(2 * 1024 ** 3)")
    done = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, check=False)
    assert done.returncode != 0 and b"MemoryError" in done.stderr


def test_a_slow_file_times_out():
    assert store.extract(make_pdf(["x"]), timeout=0.001).error == "PDF trop long à lire"


@settings(max_examples=examples(12), deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.binary(max_size=4000))
def test_any_bytes_after_the_magic_get_an_answer(tail):
    data = b"%PDF-1.7\n" + tail
    try:
        store.check(data)
    except store.Rejected:
        return
    got = store.extract(data)
    assert isinstance(got, store.Extracted) and (got.error is None or got.text == "")


@given(st.binary(max_size=200))
def test_check_only_lets_pdfs_through(data):
    try:
        store.check(data)
    except store.Rejected:
        return
    assert data.startswith(b"%PDF-")


@given(st.text(max_size=300))
def test_displayed_names_are_flat_and_printable(name):
    clean = store.clean_name(name)
    assert clean and len(clean) <= 120 and "/" not in clean and "\\" not in clean
    assert all(c.isprintable() for c in clean)


def test_paths_only_from_server_ids(tmp_path, monkeypatch):
    monkeypatch.setenv("ARPENT_DOCUMENTS_DIR", str(tmp_path))
    good = "a" * 32
    assert store.path_for(good, good) == tmp_path / good / f"{good}.pdf"
    for bad in ("../" + "a" * 29, "A" * 32, ""):
        with pytest.raises(ValueError):
            store.path_for(bad, good)


def test_a_chunked_upload_is_cut_off_while_it_streams(monkeypatch):
    monkeypatch.setattr(upload_limit, "SLACK", 0)

    async def sink(request: Request) -> JSONResponse:
        return JSONResponse({"size": len(await request.body())})

    app = upload_limit.UploadLimit(Starlette(routes=[Route("/up", sink, methods=["POST"])]),
                                   path="/up", max_bytes=10)
    c = TestClient(app, raise_server_exceptions=False)
    assert c.post("/up", content=b"x" * 5).json() == {"size": 5}
    assert c.post("/up", content=b"x" * 50).status_code == 413  # declared length

    def chunks():
        yield b"x" * 8
        yield b"x" * 8

    r = c.post("/up", content=chunks())  # no Content-Length: counted as it comes
    assert r.status_code == 413


def test_the_child_in_process(monkeypatch, capsys):
    """The same code as the child, run here so coverage sees it."""
    import io
    import json

    from arpent.documents import extract

    assert extract.extract(make_pdf(["a\x00b"]))["text"] == "ab"
    # An empty page keeps its place in the numbering; a scan with no text stays empty.
    assert extract.extract(make_pdf(["un", "", "trois"]))["text"] == "un\n\f\n\n\f\ntrois"
    assert extract.extract(make_pdf(["", ""]))["text"] == ""
    many = make_pdf(["page"] * 3)
    monkeypatch.setattr(extract, "MAX_PAGES", 2)
    assert extract.extract(many)["truncated"] is True
    monkeypatch.setattr(extract, "_limit_self", lambda: None)
    for data, key in ((make_pdf(["ok"]), "text"), (b"%PDF-1.4 junk", "error")):
        monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(data)))
        assert extract.main() == 0
        assert key in json.loads(capsys.readouterr().out)

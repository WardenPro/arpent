"""documents/store.py and the extraction child (THREAT_MODEL T11): whatever
bytes arrive, the API gets an answer — text or a reason — and never a crash,
a hang or a blown memory."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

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


@pytest.mark.skipif(sys.platform in ("win32", "darwin"),
                    reason="RLIMIT_AS refused by macOS, absent on Windows: the timeout "
                           "(and the CPU cap on macOS) bound the child there")
def test_the_child_cannot_take_more_memory_than_its_cap():
    # The same file the API runs (`store._CHILD`), not whatever copy `-I` would import.
    code = ("import runpy, sys\n"
            "assert runpy.run_path(sys.argv[1])['_limit_self']() is True\n"
            "x = bytearray(2 * 1024 ** 3)")
    done = subprocess.run([sys.executable, "-I", "-c", code, str(store._CHILD)],
                          capture_output=True, check=False)
    assert done.returncode != 0 and b"MemoryError" in done.stderr


def test_the_child_ignores_the_environment_s_python_path(tmp_path, monkeypatch):
    # `-I`: a module planted on PYTHONPATH (here a pypdf that fails) is never imported.
    (tmp_path / "pypdf").mkdir()
    (tmp_path / "pypdf" / "__init__.py").write_text("raise RuntimeError('planted')\n")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    assert store.extract(make_pdf(["Un", "Deux"])).pages == 2


@pytest.mark.skipif(sys.platform == "win32", reason="no `resource` module on Windows")
def test_both_caps_are_asked_for(monkeypatch):
    import resource

    from arpent.documents import extract

    asked: list[tuple[int, tuple[int, int]]] = []
    monkeypatch.setattr(resource, "setrlimit", lambda which, limits: asked.append((which, limits)))
    assert extract._limit_self() is True
    assert asked == [(resource.RLIMIT_AS, (extract.MEMORY_BYTES, extract.MEMORY_BYTES)),
                     (resource.RLIMIT_CPU, (extract.CPU_SECONDS, extract.CPU_SECONDS))]


def test_without_resource_only_the_timeout_bounds_the_child(monkeypatch):
    from arpent.documents import extract

    monkeypatch.setitem(sys.modules, "resource", None)  # as on Windows: the import fails
    assert extract._limit_self() is False


class _Rlimits:
    """`resource.setrlimit` as macOS answers it: the address-space cap refused."""

    def __init__(self) -> None:
        self.set: list[int] = []

    def __call__(self, which: int, limits: tuple[int, int]) -> None:
        import resource
        if which == resource.RLIMIT_AS:
            raise ValueError("current limit exceeds maximum limit")
        self.set.append(which)


@pytest.mark.skipif(sys.platform == "win32", reason="no `resource` module on Windows")
def test_a_refused_memory_cap_is_tolerated_on_macos_only(monkeypatch):
    import resource

    from arpent.documents import extract

    rlimits = _Rlimits()
    monkeypatch.setattr(resource, "setrlimit", rlimits)
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(ValueError):
        extract._limit_self()  # where the server runs, no cap means no extraction
    monkeypatch.setattr(sys, "platform", "darwin")
    assert extract._limit_self() is False
    assert rlimits.set == [resource.RLIMIT_CPU]  # the CPU cap still holds


def test_an_uncapped_child_is_logged_once(monkeypatch, caplog):
    import json
    import logging

    answer = {"pages": 1, "text": "x", "truncated": False, "memory_capped": False}
    done = subprocess.CompletedProcess([], 0, stdout=json.dumps(answer).encode(), stderr=b"")
    monkeypatch.setattr(store.subprocess, "run", lambda *a, **k: done)
    monkeypatch.setattr(store, "_warned_uncapped", False)
    with caplog.at_level(logging.WARNING, logger=store.__name__):
        assert store.extract(b"%PDF-") == store.Extracted(pages=1, text="x")
        assert store.extract(b"%PDF-").pages == 1
    assert [r.getMessage() for r in caplog.records if "memory cap" in r.getMessage()] == [
        "documents: this system refuses the extraction child's memory cap (macOS, Windows); "
        "the 30 s timeout and, where it exists, the CPU cap remain"]
    answer.pop("memory_capped")
    done = subprocess.CompletedProcess([], 0, stdout=json.dumps(answer).encode(), stderr=b"")
    monkeypatch.setattr(store, "_warned_uncapped", False)
    caplog.clear()
    assert store.extract(b"%PDF-").text == "x"
    assert not caplog.records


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
    for capped in (True, False):
        monkeypatch.setattr(extract, "_limit_self", lambda capped=capped: capped)
        for data, key in ((make_pdf(["ok"]), "text"), (b"%PDF-1.4 junk", "error")):
            monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(data)))
            assert extract.main() == 0
            out = json.loads(capsys.readouterr().out)
            assert key in out
            # Only an uncapped child says so; a capped one answers as before.
            assert out.get("memory_capped", "absent") == ("absent" if capped else False)


# --- Two extractions at a time on the machine, whichever process runs them -------------------

def _quick_child(monkeypatch):
    import json

    answer = {"pages": 1, "text": "x", "truncated": False}
    done = subprocess.CompletedProcess([], 0, stdout=json.dumps(answer).encode(), stderr=b"")
    monkeypatch.setattr(store.subprocess, "run", lambda *a, **k: done)


def _held_elsewhere(path):
    """The slot as another process holds it: a lock on an open file of its own."""
    import fcntl

    other = open(path, "a")
    fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return other


def _free(path) -> bool:
    import fcntl

    with open(path, "a") as probe:
        try:
            fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True


def test_the_slots_are_two_files_of_this_user_in_the_temporary_directory(monkeypatch, tmp_path):
    import os
    import tempfile

    assert [p.name for p in store._slot_files()] == [
        f"arpent-extract-{os.getuid()}-0.lock", f"arpent-extract-{os.getuid()}-1.lock"]
    assert {p.parent for p in store._slot_files()} == {tmp_path}  # this test's own (conftest)
    monkeypatch.undo()
    assert store._slot_dir() == Path(tempfile.gettempdir())
    assert store.SLOTS == 2


def test_an_extraction_waits_while_two_run_in_other_processes(monkeypatch):
    import threading

    _quick_child(monkeypatch)
    monkeypatch.setattr(store, "SLOT_POLL_S", 0.01)
    first, second = (_held_elsewhere(p) for p in store._slot_files())
    got = []
    waiting = threading.Thread(target=lambda: got.append(store.extract(b"%PDF-")))
    waiting.start()
    waiting.join(0.3)
    assert waiting.is_alive() and got == []  # eight children with four workers, otherwise
    second.close()  # one of them ends
    waiting.join(5)
    assert got == [store.Extracted(pages=1, text="x")]
    first.close()


def test_one_free_slot_is_enough_and_is_given_back(monkeypatch):
    _quick_child(monkeypatch)
    first, second = store._slot_files()
    elsewhere = _held_elsewhere(first)
    seen = []
    real = store.subprocess.run

    def running(*a, **k):
        seen.append((_free(first), _free(second)))
        return real(*a, **k)

    monkeypatch.setattr(store.subprocess, "run", running)
    assert store.extract(b"%PDF-").pages == 1
    assert seen == [(False, False)]  # while it runs, both are taken
    assert not _free(first) and _free(second)  # then only the other process's
    elsewhere.close()
    assert store.extract(b"%PDF-").pages == 1
    assert seen[-1] == (False, True)  # the first free one is taken


def test_a_child_that_times_out_gives_its_slot_back(monkeypatch):
    def too_slow(*a, **k):
        raise subprocess.TimeoutExpired("extract", 30)

    monkeypatch.setattr(store.subprocess, "run", too_slow)
    assert store.extract(b"%PDF-").error == "PDF trop long à lire"
    assert all(_free(p) for p in store._slot_files())


def test_a_temporary_directory_that_cannot_be_written_does_not_refuse_the_upload(
        monkeypatch, tmp_path, caplog):
    import logging

    _quick_child(monkeypatch)
    monkeypatch.setattr(store, "_slot_dir", lambda: tmp_path / "missing")
    with caplog.at_level(logging.WARNING, logger=store.__name__):
        assert store.extract(b"%PDF-").pages == 1
    assert [r.getMessage() for r in caplog.records] == [
        "documents: no extraction slot file (FileNotFoundError), limit held per process only"]

"""Offline tests of the mafrance.app rankings (docker/dvf/build_mafrance.py):
the answers are stubs in the shape its API gave on 2026-12-23."""
from __future__ import annotations

import io
import json

import duckdb
import pytest

from .living_world import build_mafrance

ANSWER = {"total_count": 3, "fields": "insecurite_score,degradation_env_score", "data": [
    {"COG": "54395", "departement": "54", "insecurite_score": 307, "degradation_env_score": 217},
    {"COG": "2A004", "departement": "2A", "insecurite_score": 90.6, "degradation_env_score": 12},
    # Unusable: a score missing, a code cut short, no object at all; then a repeat.
    {"COG": "01001", "insecurite_score": None, "degradation_env_score": 4},
    {"COG": "1004", "insecurite_score": 1, "degradation_env_score": 4},
    "?",
    {"COG": "54395", "insecurite_score": 307, "degradation_env_score": 217},
]}


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "dvf.duckdb"
    duckdb.connect(str(path)).close()
    return path


def table(db, name="ref_mafrance"):
    con = duckdb.connect(str(db), read_only=True)
    try:
        return con.execute(f"SELECT * FROM {name} ORDER BY 1").fetchall()
    finally:
        con.close()


def test_only_the_two_scores_are_asked_for():
    """Never the site's scores on origin or religion, not even downloaded."""
    assert build_mafrance.request_url() == (
        "https://mafrance.app/api/rankings/communes"
        "?limit=40000&fields=insecurite_score,degradation_env_score")


def test_build_keeps_the_communes_scored_on_both(db, capsys):
    asked = []
    assert build_mafrance.build(db, fetch_json=lambda u: asked.append(u) or ANSWER, min_rows=2) == 0
    assert asked == [build_mafrance.request_url()]
    assert table(db) == [("2A004", 91, 12), ("54395", 307, 217)]
    ((url, rows, built_at),) = table(db, "ref_mafrance_meta")
    assert (url, rows) == (asked[0], 2) and built_at is not None
    assert "[mafrance] 2 communes" in capsys.readouterr().out


@pytest.mark.parametrize("answer", [None, [], {}, {"data": None}, {"error": True},
                                    {"data": ANSWER["data"][:1]}])
def test_too_few_communes_keep_the_previous_tables(db, capsys, answer):
    build_mafrance.build(db, fetch_json=lambda u: ANSWER, min_rows=2)
    assert build_mafrance.build(db, fetch_json=lambda u: answer, min_rows=2) == 1
    assert "previous tables kept" in capsys.readouterr().out
    assert len(table(db)) == 2


def test_fetch_retries_then_decodes():
    waits, answers = [], [OSError("reset"), io.BytesIO(b"<html>"), io.BytesIO(b'{"data": []}')]

    def opener(req, timeout):
        assert req.get_header("User-agent") == "arpent-dvf-builder"
        assert req.get_header("Accept") == "application/json"
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    assert build_mafrance.fetch("https://x", opener=opener, sleep=waits.append) == {"data": []}
    assert waits == [10.0, 20.0]


def test_fetch_gives_up():
    waits = []

    def opener(req, timeout):
        raise OSError("down")

    assert build_mafrance.fetch("https://x", retries=2, opener=opener, sleep=waits.append) is None
    assert waits == [10.0]


def test_main_needs_the_file_and_builds_into_it(db, tmp_path, monkeypatch, capsys):
    assert build_mafrance.main([str(tmp_path / "none.duckdb")]) == 1
    assert "run build_dvf.py first" in capsys.readouterr().err
    monkeypatch.setattr(build_mafrance.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(
        json.dumps(ANSWER).encode()))
    monkeypatch.setattr(build_mafrance, "build", lambda path: 0 if path == db else 1)
    assert build_mafrance.main([str(db)]) == 0

"""Offline tests of the stations and schools reference (docker/dvf/build_pois.py).

The two exports are never downloaded: `tests/pois_world.py` holds them in
their real shape, and `download` / `opener` are replaced.
"""
from __future__ import annotations

import io
import urllib.error

import duckdb
import pytest

from .pois_world import (
    SCHOOL_ROWS,
    SCHOOLS_CSV,
    STATION_ROWS,
    build_pois,
    stations_bytes,
    write_reference,
)


def _schools():
    return build_pois._schools_from(SCHOOLS_CSV.encode())


def test_a_primary_school_is_two_levels_and_the_traps_are_dropped():
    rows = _schools()
    assert len(rows) == SCHOOL_ROWS
    by_uai = {}
    for uai, _name, level, _public, code, _commune, lat, lng in rows:
        by_uai.setdefault(uai, []).append(level)
        assert code == "54395" or uai.startswith("067")
        assert isinstance(lat, float) and isinstance(lng, float)
    assert by_uai["0540001A"] == ["maternelle", "elementaire"]
    assert by_uai["0540002B"] == ["maternelle"]
    assert by_uai["0540003C"] == ["college"]
    assert by_uai["0540004D"] == ["lycee"]
    # Closed, without coordinates, without a level: none of them.
    assert not {"0540005E", "0540006F", "0540007G"} & set(by_uai)


def test_public_and_private_are_read_and_the_bom_does_not_eat_the_first_column():
    rows = {r[0]: r for r in _schools()}
    assert rows["0540001A"][3] is True
    assert rows["0540002B"][3] is False
    assert rows["0540001A"][1] == "École primaire Jules Ferry"


@pytest.mark.parametrize("raw,expected", [("1004", "01004"), ("2a004", "2A004"), ("", None),
                                          (None, None), ("75115", "75115")])
def test_commune_codes_get_their_leading_zero_back(raw, expected):
    assert build_pois._commune(raw) == expected


def test_a_school_with_a_comma_decimal_or_swapped_coordinates():
    csv = "\n".join([
        "identifiant_de_l_etablissement;type_etablissement;etat;latitude;longitude",
        "A;Collège;OUVERT;48,69;6,18",        # decimal comma: read
        "B;Collège;OUVERT;6.18;148.69",       # off the map: dropped
        "C;Collège;;48.7;6.2",                # no state column value: kept
        "D;Inconnu;OUVERT;48.7;6.2",          # neither école, collège nor lycée
    ])
    rows = list(build_pois.school_rows(io.StringIO(csv)))
    assert [(r[0], r[2], r[6]) for r in rows] == [("A", "college", 48.69), ("C", "college", 48.7)]


def test_stations_read_their_keys_whatever_the_casing():
    rows = build_pois._stations_from(stations_bytes())
    assert len(rows) == STATION_ROWS
    by_name = {r[1]: r for r in rows}
    assert by_name["Nancy-Ville"][0] == "87141002"
    assert by_name["Nancy-Ville"][2] == "A"            # segment, upper-cased
    assert by_name["Nancy-Ville"][3] == "54395"
    assert by_name["Pompey"][2] == "C"
    assert by_name["Pompey"][4:] == (48.75, 6.2)       # lat, lng from [lng, lat]
    assert by_name["Frouard"][4:] == (48.76, 6.13)     # from position_geographique
    assert by_name["Frouard"][0].startswith("gare-")   # no id: one made up


@pytest.mark.parametrize("body", [b"", b"not json", b"[1, 2]", b'{"features": "x"}'])
def test_unreadable_stations_give_no_row(body):
    assert build_pois._stations_from(body) == []


def test_write_replaces_and_records_the_source(tmp_path):
    db = tmp_path / "dvf.duckdb"
    write_reference(db)
    write_reference(db)  # twice: replaced, not appended
    con = duckdb.connect(str(db), read_only=True)
    assert con.execute("SELECT count(*) FROM ref_schools").fetchone()[0] == SCHOOL_ROWS
    assert con.execute("SELECT count(*) FROM ref_stations").fetchone()[0] == STATION_ROWS
    meta = dict(con.execute("SELECT source, rows FROM ref_pois_meta").fetchall())
    assert meta == {"schools": SCHOOL_ROWS, "stations": STATION_ROWS}
    con.close()


def test_an_empty_source_keeps_the_previous_table(tmp_path):
    db = tmp_path / "dvf.duckdb"
    write_reference(db)
    calls = []

    def download(url):
        calls.append(url)
        return b"" if "education" in url else stations_bytes()

    assert build_pois.build(db, download=download) == 1   # one source failed
    assert len(calls) == 2
    con = duckdb.connect(str(db), read_only=True)
    assert con.execute("SELECT count(*) FROM ref_schools").fetchone()[0] == SCHOOL_ROWS
    con.close()


def test_build_from_local_files_and_main(tmp_path, capsys):
    db = tmp_path / "dvf.duckdb"
    duckdb.connect(str(db)).close()
    schools, stations = tmp_path / "annuaire.csv", tmp_path / "gares.geojson"
    schools.write_text(SCHOOLS_CSV, encoding="utf-8")
    stations.write_bytes(stations_bytes())
    assert build_pois.main([str(db), "--schools-file", str(schools),
                            "--stations-file", str(stations)]) == 0
    out = capsys.readouterr().out
    assert "schools by level: maternelle 2, elementaire 1, college 1, lycee 2" in out
    assert build_pois.main([str(tmp_path / "absent.duckdb")]) == 1


def test_a_failed_write_rolls_back(tmp_path):
    db = tmp_path / "dvf.duckdb"
    write_reference(db)
    con = duckdb.connect(str(db))
    with pytest.raises(duckdb.Error):
        build_pois.write_stations(con, [("only", "two")], "bad")   # wrong arity
    assert con.execute("SELECT count(*) FROM ref_stations").fetchone()[0] == STATION_ROWS
    con.close()


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_fetch_waits_on_429_then_gets_the_body(monkeypatch):
    monkeypatch.setattr(build_pois.time, "sleep", lambda s: None)
    answers = [urllib.error.HTTPError("u", 429, "Too Many", {"Retry-After": "1"}, None),
               urllib.error.HTTPError("u", 503, "Busy", None, None),
               _Response(b"ok")]

    def opener(req, timeout):
        assert req.get_header("User-agent") == "arpent-dvf-builder"
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    assert build_pois.fetch("https://example.test/x", opener=opener, pause_s=0) == b"ok"


@pytest.mark.parametrize("error", [
    urllib.error.HTTPError("u", 404, "Not found", None, None),   # not retried
    OSError("network down"),                                     # retried, then given up
])
def test_fetch_gives_up(monkeypatch, error):
    monkeypatch.setattr(build_pois.time, "sleep", lambda s: None)
    calls = []

    def opener(req, timeout):
        calls.append(1)
        raise error

    assert build_pois.fetch("https://example.test/x", opener=opener, retries=3) is None
    assert len(calls) == (1 if isinstance(error, urllib.error.HTTPError) else 3)


def test_the_dvf_build_runs_it_from_its_own_directory(tmp_path, monkeypatch, capsys):
    """`build_dvf._build_pois` loads the script by path, as in the builder
    image; the sources are local files through the URL variables."""
    from .sections_world import build_dvf

    schools, stations = tmp_path / "annuaire.csv", tmp_path / "gares.geojson"
    schools.write_text(SCHOOLS_CSV, encoding="utf-8")
    stations.write_bytes(stations_bytes())
    monkeypatch.setenv("POIS_SCHOOLS_URL", schools.as_uri())
    monkeypatch.setenv("POIS_STATIONS_URL", stations.as_uri())
    db = tmp_path / "dvf.duckdb"
    build_dvf._build_pois(db)
    con = duckdb.connect(str(db), read_only=True)
    assert con.execute("SELECT count(*) FROM ref_stations").fetchone()[0] == STATION_ROWS
    con.close()
    # A failure is reported, never raised: the sales are the valuable part.
    build_dvf._build_pois(tmp_path / "missing-dir" / "dvf.duckdb")
    assert "stations and schools failed" in capsys.readouterr().out

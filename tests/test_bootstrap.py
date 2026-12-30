"""`arpent-init` (arpent/bootstrap.py): build what is missing or too old, date it.

The builders are replaced by small scripts in a temporary ARPENT_BUILDERS_DIR
that write the same tables on a real DuckDB file and note each call, so the
decisions (build, keep, adopt, retry) are checked on what the file holds.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import duckdb
import pytest

from arpent import bootstrap
from arpent.bootstrap import DATASETS, State

from .sections_world import bordeaux  # noqa: F401

NOW = dt.datetime(2026, 12, 19, 8, 0, 0)
BY_NAME = {ds.name: ds for ds in DATASETS}

# Each fake builder appends {"name", "env"} to CALLS, then returns $FAKE_<NAME>
# (default 0), or raises when it is "raise"; FAKE_CRASH=<name> raises once its
# table is written, like a builder that dies halfway.
_COMMON = """
import json, os
from pathlib import Path
import duckdb

_current = None

def _note(name, **extra):
    global _current
    _current = name
    with open(os.environ["FAKE_CALLS"], "a") as f:
        f.write(json.dumps({"name": name, **extra}) + "\\n")
    outcome = os.environ.get("FAKE_" + name.upper(), "0")
    if outcome == "raise":
        raise RuntimeError(name + " down")
    return int(outcome)

def _sql(path, *statements):
    con = duckdb.connect(str(path))
    for s in statements:
        con.execute(s)
    con.close()
    if os.environ.get("FAKE_CRASH") == _current:
        raise RuntimeError(_current + " died halfway")

# The two builders that store their rows in an order mark their table once it
# is, like the real ones; `tidy` gives the order to a table that has none.
def _marked(con, table):
    row = con.execute(
        "SELECT comment FROM duckdb_tables() WHERE table_name = ?", [table]).fetchone()
    return row is not None and row[0] == "in order"

def _tidy(name, table, path):
    _note("tidy_" + name, path=Path(path).name)
    _sql(path, "COMMENT ON TABLE " + table + " IS 'in order'")
"""

FAKES = {
    "build_dvf.py": """
def main():
    keys = ("DVF_DB_PATH", "DVF_TMP_DIR", "DVF_SKIP_H3", "DVF_SKIP_SECTIONS",
            "DVF_SKIP_POIS", "DVF_SKIP_PLACES", "DVF_SKIP_RENTS")
    code = _note("dvf", env={k: os.environ.get(k) for k in keys})
    if os.environ.get("FAKE_DVF_EMPTY") != "1":
        _sql(os.environ["DVF_DB_PATH"],
             "CREATE OR REPLACE TABLE dvf AS SELECT 2026 AS year, DATE '2026-06-30' AS date_mutation "
             "UNION ALL SELECT 2025, DATE '2025-01-02'",
             "COMMENT ON TABLE dvf IS 'in order'")
    return code

def is_tidy(con):
    return _marked(con, "dvf")

def tidy(path):
    _tidy("dvf", "dvf", path)
""",
    "build_h3.py": """
def build(path):
    code = _note("h3")
    _sql(path, "CREATE OR REPLACE TABLE dvf_h3 AS SELECT 1 AS cell",
         "COMMENT ON TABLE dvf_h3 IS 'in order'")
    return code

def is_tidy(con):
    return _marked(con, "dvf_h3")

def tidy(path):
    _tidy("h3", "dvf_h3", path)
""",
    "build_sections.py": """
def departments_from_env():
    return ["68"]

def build(path, departments=None, workdir=None):
    code = _note("sections", departments=departments, workdir=str(workdir))
    _sql(path, "CREATE OR REPLACE TABLE dvf_sections AS SELECT 1 AS id")
    return code
""",
    "build_pois.py": """
def build(path):
    code = _note("pois")
    _sql(path, "CREATE OR REPLACE TABLE ref_schools AS SELECT 1 AS uai",
         "CREATE OR REPLACE TABLE ref_pois_meta AS "
         "SELECT TIMESTAMP '2026-12-01 10:00:00' AS built_at")
    return code
""",
    "build_places.py": """
def build(path):
    code = _note("places")
    _sql(path, "CREATE OR REPLACE TABLE ref_places AS SELECT 'bakery' AS kind",
         "CREATE OR REPLACE TABLE ref_places_meta AS "
         "SELECT TIMESTAMP '2026-12-02 10:00:00' AS built_at")
    return code
""",
    "build_rents.py": """
def build(path):
    code = _note("rents")
    _sql(path, "CREATE OR REPLACE TABLE ref_rents AS SELECT 2025 AS year "
               "UNION ALL SELECT 2024")
    return code

# Not one of the ordered datasets: nobody asks, whatever this would answer.
def is_tidy(con):
    return False
""",
    "build_property_tax.py": """
def build(path):
    code = _note("property_tax")
    _sql(path, "CREATE OR REPLACE TABLE ref_property_tax AS SELECT 2025 AS year")
    return code
""",
    "build_living.py": """
def build(path):
    code = _note("living")
    _sql(path, "CREATE OR REPLACE TABLE ref_living AS SELECT '54395' AS code_commune",
         "CREATE OR REPLACE TABLE ref_living_meta AS SELECT 2025 AS to_year")
    return code
""",
    "build_mafrance.py": """
def build(path):
    code = _note("mafrance")
    _sql(path, "CREATE OR REPLACE TABLE ref_mafrance AS SELECT '54395' AS code_commune",
         "CREATE OR REPLACE TABLE ref_mafrance_meta AS "
         "SELECT TIMESTAMP '2026-12-03 10:00:00' AS built_at")
    return code
""",
}


@pytest.fixture(autouse=True)
def log_setups(monkeypatch):
    """`main` sets the process's logging up; here that would take pytest's away."""
    from arpent import logs

    calls = []
    monkeypatch.setattr(logs, "setup", lambda: calls.append(1))
    return calls


class _Clock:
    """`time` for bootstrap.build: each monotonic() is two seconds later."""

    def __init__(self) -> None:
        self.t = 100.0

    def monotonic(self) -> float:
        self.t += 2.0
        return self.t


@pytest.fixture
def world(tmp_path, monkeypatch):
    builders = tmp_path / "builders"
    builders.mkdir()
    for name, body in FAKES.items():
        (builders / name).write_text(_COMMON + textwrap.dedent(body), encoding="utf-8")
    calls = tmp_path / "calls.jsonl"
    monkeypatch.setenv("ARPENT_BUILDERS_DIR", str(builders))
    monkeypatch.setenv("FAKE_CALLS", str(calls))
    for name in ("DVF", "H3", "SECTIONS", "POIS", "RENTS", "PROPERTY_TAX", "LIVING", "MAFRANCE",
                 "DVF_EMPTY", "CRASH", "TIDY_DVF", "TIDY_H3"):
        monkeypatch.delenv(f"FAKE_{name}", raising=False)
    backfills = []
    monkeypatch.setattr(bootstrap, "backfill",
                        lambda refresh_distances=False: backfills.append(refresh_distances)
                        or {"insee": "fait", "distances": "fait"})
    monkeypatch.setattr(bootstrap, "time", _Clock())
    path = tmp_path / "data" / "dvf.duckdb"
    path.parent.mkdir()

    class World:
        def __init__(self):
            self.path, self.backfills = path, backfills

        def calls(self) -> list[dict]:
            if not calls.exists():
                return []
            out = [json.loads(line) for line in calls.read_text().splitlines()]
            calls.unlink()
            return out

        def names(self) -> list[str]:
            return [c["name"] for c in self.calls()]

        def run(self, **kw):
            return bootstrap.run(path, now=kw.pop("now", NOW), **kw)

        def dates(self) -> dict[str, tuple]:
            con = duckdb.connect(str(path), read_only=True)
            try:
                return {r[0]: r[1:] for r in con.execute(
                    "SELECT name, edition, built_at, rows, complete FROM arpent_datasets").fetchall()}
            finally:
                con.close()

        def scatter(self, *tables: str) -> None:
            """Take the mark of ordered rows away, as on a file built before
            the builders ordered anything."""
            con = duckdb.connect(str(path))
            for table in tables:
                con.execute(f"COMMENT ON TABLE {table} IS NULL")
            con.close()

        def age(self, name: str, days: int, complete: bool = True) -> None:
            con = duckdb.connect(str(path))
            con.execute("UPDATE arpent_datasets SET built_at = ?, complete = ? WHERE name = ?",
                        [NOW - dt.timedelta(days=days), complete, name])
            con.close()

    return World()


ALL = ["dvf", "h3", "sections", "pois", "places", "rents", "property_tax", "living", "mafrance"]


# ------------------------------------------------------------------- runs

def test_an_empty_disk_gets_everything_in_order_and_dated(world):
    done = world.run()
    assert world.names() == ALL
    assert done == {
        "dvf": "construit (absent)", "h3": "construit (absent)",
        "sections": "construit (absent)", "pois": "construit (absent)",
        "places": "construit (absent)", "rents": "construit (absent)",
        "property_tax": "construit (absent)", "living": "construit (absent)",
        "mafrance": "construit (absent)", "insee": "fait", "distances": "fait",
    }
    assert world.dates() == {
        "dvf": ("2026-06-30", NOW, 2, True),
        "h3": ("2026-06-30", NOW, 1, True),
        "sections": ("2026-06-30", NOW, 1, True),
        "pois": ("2026-12-01", NOW, 1, True),
        "places": ("2026-12-02", NOW, 1, True),
        "rents": ("2025", NOW, 2, True),
        "property_tax": ("2025", NOW, 1, True),
        "living": ("2025", NOW, 1, True),
        "mafrance": ("2026-12-03", NOW, 1, True),
    }
    assert world.backfills == [True]


def test_a_second_launch_builds_nothing(world):
    world.run()
    world.calls()
    done = world.run(now=NOW + dt.timedelta(days=30))
    assert world.names() == []
    assert {k: v for k, v in done.items() if k in ALL} == dict.fromkeys(ALL, "à jour")
    assert world.backfills == [True, False]


def test_data_built_by_hand_is_adopted_not_rebuilt(world):
    world.run()
    world.calls()
    con = duckdb.connect(str(world.path))
    con.execute("DROP TABLE arpent_datasets")
    con.close()
    later = NOW + dt.timedelta(days=3)
    done = world.run(now=later)
    assert world.names() == []
    assert done["rents"] == "adopté (déjà là, daté d'aujourd'hui)"
    assert world.dates()["rents"] == ("2025", later, 2, True)


def test_old_sales_are_rebuilt_with_the_grid_and_sections(world):
    world.run()
    world.calls()
    world.age("dvf", 183)
    world.age("h3", 183)
    world.age("sections", 183)
    done = world.run()
    assert world.names() == ["dvf", "h3", "sections"]
    assert done["dvf"] == f"construit (construit le {(NOW - dt.timedelta(days=183)).date()}, plus de 183 jours)"
    assert done["h3"] == "construit (dvf reconstruit)"
    assert done["sections"] == "construit (dvf reconstruit)"
    assert done["pois"] == done["rents"] == "à jour"
    assert world.backfills[-1] is False


def test_the_day_before_its_age_nothing_is_rebuilt(world):
    world.run()
    world.calls()
    world.age("dvf", 182)
    world.age("rents", 182)
    world.age("pois", 89)
    world.run()
    assert world.names() == []


def test_stations_and_schools_age_faster_and_refresh_the_distances(world):
    world.run()
    world.calls()
    world.age("pois", 90)
    world.age("rents", 90)
    world.run()
    assert world.names() == ["pois"]
    assert world.backfills[-1] is True


def test_refresh_rebuilds_everything(world):
    world.run()
    world.calls()
    done = world.run(refresh=True)
    assert world.names() == ALL
    assert done["rents"] == "construit (rafraîchissement demandé)"
    assert done["h3"] == "construit (rafraîchissement demandé)"


def test_a_failed_build_keeps_the_previous_data_and_its_date(world, monkeypatch):
    world.run()
    world.calls()
    world.age("rents", 200)
    monkeypatch.setenv("FAKE_RENTS", "raise")
    done = world.run()
    assert world.names() == ["rents"]
    assert done["rents"] == (f"échec (construit le {(NOW - dt.timedelta(days=200)).date()}, "
                             "plus de 183 jours), réessayé au prochain lancement")
    assert world.dates()["rents"][1] == NOW - dt.timedelta(days=200)
    world.run()
    assert world.names() == ["rents"]


def test_a_first_build_that_fails_is_tried_at_the_next_launch(world, monkeypatch):
    monkeypatch.setenv("FAKE_RENTS", "raise")
    done = world.run()
    assert done["rents"] == "échec (absent), réessayé au prochain lancement"
    assert "rents" not in world.dates()
    world.calls()
    monkeypatch.delenv("FAKE_RENTS")
    assert world.run()["rents"] == "construit (absent)"


def test_a_build_that_writes_nothing_is_a_failure(world, monkeypatch):
    monkeypatch.setenv("FAKE_DVF_EMPTY", "1")
    done = world.run()
    assert world.names() == ["dvf"]
    assert done["dvf"] == "échec (absent), réessayé au prochain lancement"
    assert done["h3"] == done["rents"] == "remis à plus tard (pas encore de ventes DVF)"


def test_a_partial_build_is_dated_and_retried_the_next_day(world, monkeypatch):
    monkeypatch.setenv("FAKE_DVF", "1")
    done = world.run()
    assert done["dvf"] == "construit en partie (absent), complété demain"
    assert world.dates()["dvf"][3] is False
    world.calls()
    monkeypatch.delenv("FAKE_DVF")
    world.run(now=NOW + dt.timedelta(hours=23))
    assert world.names() == []
    done = world.run(now=NOW + dt.timedelta(days=1))
    assert world.names() == ["dvf", "h3", "sections"]
    assert done["dvf"] == "construit (incomplet la dernière fois)"
    assert world.dates()["dvf"][3] is True


def test_the_sales_build_does_only_the_sales_with_its_downloads_on_disk(world, monkeypatch):
    monkeypatch.delenv("DVF_SKIP_RENTS", raising=False)
    world.run()
    calls = world.calls()
    tmp = world.path.parent / ".init-tmp"
    assert calls[0]["env"] == {
        "DVF_DB_PATH": str(world.path) + ".next", "DVF_TMP_DIR": str(tmp / "dvf"),
        "DVF_SKIP_H3": "1", "DVF_SKIP_SECTIONS": "1", "DVF_SKIP_POIS": "1",
        "DVF_SKIP_PLACES": "1", "DVF_SKIP_RENTS": "1",
    }
    assert calls[2] == {"name": "sections", "departments": ["68"],
                        "workdir": str(tmp / "cadastre")}
    assert "DVF_SKIP_RENTS" not in os.environ
    assert not tmp.exists()


def test_the_environment_is_restored_to_its_previous_values(monkeypatch):
    monkeypatch.setenv("DVF_SKIP_H3", "0")
    monkeypatch.delenv("DVF_TMP_DIR", raising=False)
    with bootstrap._env(DVF_SKIP_H3="1", DVF_TMP_DIR="/x"):
        assert (os.environ["DVF_SKIP_H3"], os.environ["DVF_TMP_DIR"]) == ("1", "/x")
    assert os.environ["DVF_SKIP_H3"] == "0"
    assert "DVF_TMP_DIR" not in os.environ


def test_one_run_at_a_time(world, caplog):
    caplog.set_level("INFO", logger="arpent.bootstrap")
    with bootstrap._exclusive(world.path) as mine:
        assert mine is True
        with bootstrap._exclusive(world.path) as other:
            assert other is False
        done = world.run()
    assert world.names() == []
    assert done == dict.fromkeys(ALL, "déjà en cours ailleurs")
    assert caplog.messages == ["init : déjà en cours dans un autre processus"]
    assert world.backfills == []
    with bootstrap._exclusive(world.path) as again:
        assert again is True


def test_a_reader_in_another_process_does_not_stop_a_build(world, monkeypatch):
    world.run()
    world.calls()
    world.age("rents", 200)
    holder = subprocess.Popen(
        [sys.executable, "-c", "import duckdb, sys, time; c = duckdb.connect(sys.argv[1], "
         "read_only=True); print(c.execute('SELECT count(*) FROM ref_rents').fetchone()[0], "
         "flush=True); time.sleep(30)", str(world.path)],
        stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "2"
        assert world.run()["rents"].startswith("construit (")
    finally:
        holder.kill()
        holder.wait()
    assert world.dates()["rents"][1] == NOW
    assert sorted(p.name for p in world.path.parent.iterdir()) == [
        "dvf.duckdb", "dvf.duckdb.init.lock"]


def test_a_builder_that_dies_halfway_leaves_the_file_as_it_was(world, monkeypatch):
    world.run()
    world.calls()
    con = duckdb.connect(str(world.path))
    con.execute("DROP TABLE dvf_h3")
    con.close()
    before = world.path.stat().st_mtime_ns
    monkeypatch.setenv("FAKE_CRASH", "h3")
    done = world.run()
    assert done["h3"] == "échec (absent), réessayé au prochain lancement"
    assert world.path.stat().st_mtime_ns == before
    assert bootstrap.read_state(world.path)["h3"].rows == 0


def test_an_up_to_date_file_is_neither_copied_nor_rewritten(world, monkeypatch):
    world.run()
    before = world.path.stat().st_mtime_ns
    monkeypatch.setattr(bootstrap, "_update", lambda *a: pytest.fail("updated"))
    done = world.run(now=NOW + dt.timedelta(days=1))
    assert {k: done[k] for k in ALL} == dict.fromkeys(ALL, "à jour")
    assert world.path.stat().st_mtime_ns == before


def test_each_build_is_logged_with_its_reason_and_time(world, monkeypatch, caplog):
    caplog.set_level("INFO", logger="arpent.bootstrap")
    world.run()
    assert [m for m in caplog.messages if m.startswith("init rents")] == [
        "init rents : construction (absent)", "init rents : construit en 2 s"]
    caplog.clear()
    world.age("rents", 1, complete=False)
    monkeypatch.setenv("FAKE_RENTS", "1")
    world.run()
    assert [m for m in caplog.messages if m.startswith("init rents")] == [
        "init rents : construction (incomplet la dernière fois)",
        "init rents : incomplet en 2 s"]


def test_the_data_folder_is_made_when_missing(tmp_path, monkeypatch):
    monkeypatch.setenv("ARPENT_BUILDERS_DIR", str(tmp_path / "none"))
    monkeypatch.setattr(bootstrap, "backfill", lambda refresh_distances=False: {})
    path = tmp_path / "a" / "b" / "dvf.duckdb"
    done = bootstrap.run(path, now=NOW)
    assert done["dvf"] == "échec (absent), réessayé au prochain lancement"
    assert (tmp_path / "a" / "b" / "dvf.duckdb.init.lock").exists()


def test_now_is_utc_to_the_second(monkeypatch):
    import time

    monkeypatch.setenv("TZ", "Pacific/Kiritimati")  # UTC+14: never mistaken for UTC
    time.tzset()
    try:
        got = bootstrap._now()
    finally:
        monkeypatch.undo()
        time.tzset()
    utc = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    assert got.tzinfo is None and got.microsecond == 0
    assert abs((utc - got).total_seconds()) < 5


def test_a_log_left_by_a_writer_that_died_is_folded_in(tmp_path):
    src, work, path = (tmp_path / n for n in ("a.duckdb", "w.duckdb", "p.duckdb"))
    con = duckdb.connect(str(src))
    con.execute("CREATE TABLE t AS SELECT 42 AS x")
    # Still open: the table is in a.duckdb.wal only, as after a crash.
    assert (tmp_path / "a.duckdb.wal").exists()
    bootstrap._copy(src, work)
    con.close()
    bootstrap._swap(work, path)
    assert not (tmp_path / "w.duckdb.wal").exists()
    check = duckdb.connect(str(path), read_only=True)
    assert check.execute("SELECT x FROM t").fetchall() == [(42,)]
    check.close()


def test_the_copy_takes_the_log_and_the_swap_drops_the_old_one(tmp_path):
    src, dst = tmp_path / "a.duckdb", tmp_path / "b.duckdb"
    con = duckdb.connect(str(src))
    con.execute("CREATE TABLE t AS SELECT 42 AS x")
    con.close()
    (tmp_path / "a.duckdb.wal").write_bytes(b"log")
    (tmp_path / "b.duckdb.wal").write_bytes(b"stale")
    bootstrap._copy(src, dst)
    assert dst.read_bytes() == src.read_bytes()
    assert (tmp_path / "b.duckdb.wal").read_bytes() == b"log"
    (tmp_path / "b.duckdb.wal").unlink()
    bootstrap._copy(tmp_path / "none.duckdb", dst)
    assert not dst.exists()
    bootstrap._copy(src, dst)
    (tmp_path / "a.duckdb.wal").unlink()
    con = duckdb.connect(str(dst))
    con.execute("INSERT INTO t VALUES (7)")
    con.close()
    (tmp_path / "a.duckdb.wal").write_bytes(b"old log")
    bootstrap._swap(dst, src)
    assert not dst.exists()
    assert not (tmp_path / "a.duckdb.wal").exists()
    con = duckdb.connect(str(src), read_only=True)
    assert con.execute("SELECT sum(x) FROM t").fetchone()[0] == 49
    con.close()


def test_the_map_reads_the_new_file_once_swapped(bordeaux):  # noqa: F811
    from arpent import duck

    path = bordeaux / "dvf.duckdb"
    count = "SELECT count(*) AS n FROM dvf"
    before = duck.query(count)[0]["n"]
    work = bordeaux / "dvf.duckdb.next"
    bootstrap._copy(path, work)
    con = duckdb.connect(str(work))
    con.execute("DELETE FROM dvf WHERE rowid IN (SELECT rowid FROM dvf LIMIT 1)")
    con.close()
    assert duck.query(count)[0]["n"] == before
    bootstrap._swap(work, path)
    assert duck.query(count)[0]["n"] == before - 1


def test_the_connection_is_kept_while_the_file_stays(bordeaux):  # noqa: F811
    from arpent import duck

    first = duck.connect()
    assert duck.connect() is first
    os.utime(bordeaux / "dvf.duckdb", ns=(1, 1))
    assert duck.connect() is not first


def test_a_connection_put_in_by_hand_is_left_alone(bordeaux, monkeypatch):  # noqa: F811
    # Tests hand `duck` an in-memory database: a change of the DVF file on disk
    # says nothing about it.
    from arpent import duck

    duck.query("SELECT 1")
    mine = duckdb.connect()
    monkeypatch.setattr(duck, "_con", mine)
    path = bordeaux / "dvf.duckdb"
    os.utime(path, ns=(1, 1))
    assert duck.connect() is mine
    monkeypatch.undo()
    duck.close()
    assert duck._opened is None


# ----------------------------------------------------------------- reason

DVF, H3 = BY_NAME["dvf"], BY_NAME["h3"]


@pytest.mark.parametrize("state, rebuilt, refresh, expected", [
    (State(0), set(), False, "absent"),
    (State(0, NOW, True), set(), True, "absent"),
    (State(5), set(), True, "rafraîchissement demandé"),
    (State(5), set(), False, None),
    (State(5, NOW - dt.timedelta(days=500)), set(), False,
     f"construit le {(NOW - dt.timedelta(days=500)).date()}, plus de 183 jours"),
    (State(5, NOW - dt.timedelta(days=1), False), set(), False, "incomplet la dernière fois"),
    (State(5, NOW - dt.timedelta(hours=23, minutes=59), False), set(), False, None),
])
def test_why_the_sales_are_built(state, rebuilt, refresh, expected):
    assert bootstrap.reason(DVF, state, rebuilt, refresh, NOW) == expected


def test_a_dataset_that_follows_the_sales_has_no_age_of_its_own():
    state = State(5, NOW - dt.timedelta(days=5000))
    assert bootstrap.reason(H3, state, set(), False, NOW) is None
    assert bootstrap.reason(H3, state, {"dvf"}, False, NOW) == "dvf reconstruit"
    assert bootstrap.refresh_after(H3, state) is None
    assert bootstrap.refresh_after(DVF, State(5)) is None
    assert bootstrap.refresh_after(DVF, State(5, NOW)) == dt.date(2027, 6, 20)


# ----------------------------------------------------------------- builds

def test_a_missing_builder_is_a_failure_not_a_crash(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("ARPENT_BUILDERS_DIR", str(tmp_path))
    assert bootstrap.build(BY_NAME["rents"], tmp_path / "x.duckdb", tmp_path) is None
    assert caplog.messages == [
        f"init rents : échec (FileNotFoundError: {tmp_path / 'build_rents.py'} introuvable "
        "(ARPENT_BUILDERS_DIR)), données précédentes gardées"]


def test_the_real_builders_are_found_in_the_checkout(monkeypatch):
    monkeypatch.delenv("ARPENT_BUILDERS_DIR", raising=False)
    assert bootstrap.builders_dir() == Path(bootstrap.__file__).resolve().parents[1] / "docker" / "dvf"
    for ds in DATASETS:
        module = bootstrap._load(ds.script)
        assert callable(getattr(module, "main" if ds.name == "dvf" else "build"))
    assert callable(bootstrap._load("build_sections.py").departments_from_env)


def test_backfill_fills_the_ads_and_reports_a_failure(monkeypatch):
    from arpent import insee, proximity

    seen = {}
    monkeypatch.setattr(insee, "backfill", lambda **kw: seen.setdefault("insee", kw) and {"filled": 3})
    monkeypatch.setattr(proximity, "backfill",
                        lambda **kw: seen.setdefault("prox", kw) and (_ for _ in ()).throw(OSError("no db")))
    assert bootstrap.backfill(refresh_distances=True) == {
        "insee": "3 annonce(s) complétée(s)", "distances": "échec (OSError: no db)"}
    assert seen == {"insee": {"limit": 500_000},
                    "prox": {"limit": 500_000, "refresh": True}}


# ------------------------------------------------------------ status, CLI

def test_status_without_a_file_says_nothing_is_there(tmp_path):
    rows = bootstrap.status(tmp_path / "none.duckdb")
    assert [r["rows"] for r in rows] == [0] * len(ALL)
    assert bootstrap.describe(rows[0]) == (
        "ventes DVF                        0 lignes  données non datées, jamais daté")


def test_undated_data_is_not_called_incomplete(world):
    world.run()
    con = duckdb.connect(str(world.path))
    con.execute("DROP TABLE arpent_datasets")
    con.close()
    rows = bootstrap.status(world.path)
    assert [r["complete"] for r in rows] == [True] * len(ALL)
    assert bootstrap.describe(rows[5]) == (
        "loyers par commune                2 lignes  données non datées, jamais daté")


def test_status_dates_each_dataset(world):
    world.run()
    world.age("dvf", 0, complete=False)
    rows = {r["name"]: r for r in bootstrap.status(world.path)}
    assert rows["rents"] == {
        "name": "rents", "label": "loyers par commune", "rows": 2, "edition": "2025",
        "built_at": "2026-12-19T08:00:00", "complete": True, "refresh_after": "2027-06-20"}
    assert bootstrap.describe(rows["dvf"]) == (
        "ventes DVF                        2 lignes  données du 2026-06-30, "
        "construit le 2026-12-19 (incomplet), à refaire après le 2027-06-20")
    assert bootstrap.describe(rows["h3"]).endswith("construit le 2026-12-19")


def test_main_can_be_switched_off(monkeypatch, capsys):
    monkeypatch.setenv("ARPENT_INIT", "0")
    monkeypatch.setattr(bootstrap, "run", lambda *a, **k: pytest.fail("ran"))
    assert bootstrap.main([]) == 0
    assert capsys.readouterr().out == "init : désactivée (ARPENT_INIT=0)\n"


@pytest.mark.parametrize("argv, env, refresh", [
    ([], None, False), (["--refresh"], None, True), ([], "1", True), ([], "0", False),
])
def test_main_runs_then_prints_the_dates(world, monkeypatch, capsys, argv, env, refresh):
    monkeypatch.delenv("ARPENT_INIT", raising=False)
    if env is None:
        monkeypatch.delenv("ARPENT_INIT_REFRESH", raising=False)
    else:
        monkeypatch.setenv("ARPENT_INIT_REFRESH", env)
    monkeypatch.setattr(bootstrap, "_dvf_path", lambda: world.path)
    seen = []
    monkeypatch.setattr(bootstrap, "run", lambda path, refresh: seen.append((path, refresh))
                        or {"rents": "à jour"})
    assert bootstrap.main(argv) == 0
    assert seen == [(world.path, refresh)]
    out = capsys.readouterr().out.splitlines()
    assert out == ["init rents : à jour", f"base {world.path}",
                   *(bootstrap.describe(r) for r in bootstrap.status(world.path))]
    assert out[2].startswith("ventes DVF")


def test_status_builds_nothing_even_when_switched_off(world, monkeypatch, capsys):
    monkeypatch.setenv("ARPENT_INIT", "0")
    monkeypatch.setattr(bootstrap, "_dvf_path", lambda: world.path)
    monkeypatch.setattr(bootstrap, "run", lambda *a, **k: pytest.fail("ran"))
    assert bootstrap.main(["--status"]) == 0
    assert capsys.readouterr().out.splitlines()[0] == f"base {world.path}"


def test_main_sets_the_logs_up_and_says_what_it_does(monkeypatch, capsys, log_setups):
    with pytest.raises(SystemExit):
        bootstrap.main(["--help"])
    out = capsys.readouterr().out
    assert out.startswith("usage: arpent-init [-h] [--status] [--refresh]")
    for text in ("Les données de référence de dvf.duckdb : construites quand elles "
                 "manquent, refaites quand elles ont passé leur âge.",
                 "dire ce que la base contient, sans rien construire",
                 "tout reconstruire maintenant (ARPENT_INIT_REFRESH=1)"):
        # Whole: nothing glued before or after (the line ends with it).
        assert f" {text} " in f" {' '.join(out.split())} ", text
    monkeypatch.setenv("ARPENT_INIT", "0")
    bootstrap.main([])
    assert log_setups == [1]


def test_main_never_stops_the_site(monkeypatch, capsys):
    monkeypatch.delenv("ARPENT_INIT", raising=False)

    def boom(*a, **k):
        raise OSError("disque plein")

    monkeypatch.setattr(bootstrap, "run", boom)
    assert bootstrap.main([]) == 0
    assert capsys.readouterr().err == (
        "init : interrompue (OSError: disque plein), le site démarre quand même\n")


# --------------------------------------------------------------- dvf_db_info

def test_dvf_db_info_returns_the_dates(world, monkeypatch):
    import asyncio

    from arpent import opendata

    world.run()
    monkeypatch.setattr(opendata, "DVF_DB_PATH", str(world.path))
    info = asyncio.run(opendata.dvf_db_info())
    assert info["datasets"][-1] == {
        "name": "sections", "data_until": "2026-06-30",
        "built_at": "2026-12-19 08:00:00", "complete": True}
    assert [d["name"] for d in info["datasets"]] == [
        "dvf", "h3", "living", "mafrance", "places", "pois", "property_tax", "rents", "sections"]


def test_dvf_db_info_without_dates(tmp_path, monkeypatch):
    import asyncio

    from arpent import opendata

    path = tmp_path / "dvf.duckdb"
    con = duckdb.connect(str(path))
    con.execute("CREATE TABLE dvf AS SELECT 2025 AS year, DATE '2025-03-01' AS date_mutation")
    con.execute("INSERT INTO dvf VALUES (2024, '2024-01-01'), (2025, '2025-10-01')")
    con.close()
    monkeypatch.setattr(opendata, "DVF_DB_PATH", str(path))
    info = asyncio.run(opendata.dvf_db_info())
    assert info["datasets"] == []
    assert info["total_rows"] == 3
    assert info["by_year"] == [
        {"year": 2024, "rows": 1, "last_mutation": "2024-01-01"},
        {"year": 2025, "rows": 2, "last_mutation": "2025-10-01"},
    ]


# ------------------------------------------------------------------ worker

class _Child:
    def __init__(self) -> None:
        self.returncode = None


def test_the_worker_runs_init_at_start_then_every_day(monkeypatch):
    import asyncio

    from arpent.worker import __main__ as worker_main

    started = []

    async def spawn(*argv, **kw):
        started.append((argv, kw))
        return _Child()

    monkeypatch.delenv("ARPENT_INIT", raising=False)
    monkeypatch.setenv("ARPENT_INIT_REFRESH", "1")
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    data = worker_main.DataRefresh(24)

    async def ticks():
        out = [await data.tick(now=1000.0)]
        out.append(await data.tick(now=1000.0 + 86_400))   # still running
        data.proc.returncode = 0
        out.append(await data.tick(now=1000.0 + 86_399))   # done, not due
        out.append(await data.tick(now=1000.0 + 86_400))
        return out

    assert asyncio.run(ticks()) == [True, False, False, True]
    assert started[0] == ((sys.executable, "-m", "arpent.bootstrap"),
                          {"stdin": asyncio.subprocess.DEVNULL, "env": dict(os.environ)})
    assert len(started) == 2
    # The full rebuild asked for is the first run's only.
    assert started[1][1]["env"] == {**os.environ, "ARPENT_INIT_REFRESH": "0"}


def test_the_worker_can_be_told_not_to(monkeypatch, caplog):
    import asyncio

    from arpent.worker import __main__ as worker_main

    async def spawn(*argv, **kw):
        raise OSError("no python")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setenv("ARPENT_INIT", "0")
    assert asyncio.run(worker_main.DataRefresh(24).tick(now=5.0)) is False
    monkeypatch.setenv("ARPENT_INIT", "1")
    data = worker_main.DataRefresh(24)
    assert asyncio.run(data.tick(now=5.0)) is False
    assert "init: not started: no python" in caplog.text
    assert data.proc is None


def test_without_a_dvf_file_the_error_says_who_builds_it(tmp_path, monkeypatch):
    from arpent import opendata

    monkeypatch.setattr(opendata, "DVF_DB_PATH", str(tmp_path / "none.duckdb"))
    with pytest.raises(RuntimeError) as err:
        opendata._open_duckdb()
    assert str(err.value) == (
        f"DVF DuckDB file not found at {tmp_path / 'none.duckdb'}. The worker builds it at "
        "start (or run arpent-init; set DVF_DB_PATH to use an existing .duckdb file).")


# ------------------------------------------------------------- row order
#
# build_dvf.py and build_h3.py store their rows in the order of their readers
# and mark the table. A file built before that, or whose sales were merged by
# hand, holds the same rows in another order: `arpent-init` rewrites them in
# order on a copy, without building anything.

def test_only_the_sales_and_the_grid_are_ordered():
    assert [ds.name for ds in DATASETS if ds.ordered] == ["dvf", "h3"]
    assert State(3).tidy is True


def test_a_file_built_before_the_order_is_tidied_without_building_anything(world, caplog):
    world.run()
    world.calls()
    world.scatter("dvf", "dvf_h3")
    before = world.dates()
    state = bootstrap.read_state(world.path)
    assert (state["dvf"].tidy, state["h3"].tidy, state["rents"].tidy) == (False, False, True)
    caplog.set_level("INFO", logger="arpent.bootstrap")

    done = world.run(now=NOW + dt.timedelta(days=30))

    # On the copy, the sales first; no builder ran, nothing was downloaded.
    assert world.calls() == [{"name": "tidy_dvf", "path": "dvf.duckdb.next"},
                             {"name": "tidy_h3", "path": "dvf.duckdb.next"}]
    assert done["dvf"] == done["h3"] == "rangé (mêmes données, lignes dans l'ordre des lectures)"
    assert {k: done[k] for k in ALL[2:]} == dict.fromkeys(ALL[2:], "à jour")
    # The data did not change: neither did its dates.
    assert world.dates() == before
    state = bootstrap.read_state(world.path)
    assert state["dvf"].tidy and state["h3"].tidy
    assert [m for m in caplog.messages if "dvf " in m] == [
        "init dvf : rangement des lignes (mêmes données, rien à télécharger)",
        "init dvf : rangé en 2 s"]
    assert sorted(p.name for p in world.path.parent.iterdir()) == [
        "dvf.duckdb", "dvf.duckdb.init.lock"]

    # Once in order, the next launch has nothing to do.
    stamp = world.path.stat().st_mtime_ns
    done = world.run(now=NOW + dt.timedelta(days=31))
    assert world.calls() == []
    assert {k: done[k] for k in ALL} == dict.fromkeys(ALL, "à jour")
    assert world.path.stat().st_mtime_ns == stamp


def test_only_the_table_out_of_order_is_tidied(world):
    world.run()
    world.calls()
    world.scatter("dvf_h3")
    done = world.run()
    assert world.names() == ["tidy_h3"]
    assert (done["dvf"], done["h3"]) == (
        "à jour", "rangé (mêmes données, lignes dans l'ordre des lectures)")


def test_sales_to_rebuild_are_rebuilt_not_tidied(world):
    # The build orders them: tidying first would be a second pass for nothing.
    world.run()
    world.calls()
    world.scatter("dvf", "dvf_h3")
    world.age("dvf", 183)
    done = world.run()
    assert world.names() == ["dvf", "h3", "sections"]
    assert done["dvf"] == "construit (construit le 2026-06-19, plus de 183 jours)"
    assert bootstrap.read_state(world.path)["dvf"].tidy


def test_a_tidy_that_fails_keeps_the_file_and_is_tried_again(world, monkeypatch, caplog):
    world.run()
    world.calls()
    world.scatter("dvf")
    stamp = world.path.stat().st_mtime_ns
    monkeypatch.setenv("FAKE_TIDY_DVF", "raise")
    caplog.set_level("INFO", logger="arpent.bootstrap")

    done = world.run()

    assert done["dvf"] == "rangement en échec, réessayé au prochain lancement"
    assert done["h3"] == "à jour"
    assert caplog.messages[:2] == [
        "init dvf : rangement des lignes (mêmes données, rien à télécharger)",
        "init dvf : rangement en échec (RuntimeError: tidy_dvf down), base gardée telle quelle"]
    assert world.path.stat().st_mtime_ns == stamp
    assert sorted(p.name for p in world.path.parent.iterdir()) == [
        "dvf.duckdb", "dvf.duckdb.init.lock"]
    world.calls()

    monkeypatch.delenv("FAKE_TIDY_DVF")
    assert world.run()["dvf"] == "rangé (mêmes données, lignes dans l'ordre des lectures)"
    assert world.names() == ["tidy_dvf"]


def test_a_tidy_that_dies_halfway_leaves_the_file_as_it_was(world, monkeypatch):
    world.run()
    world.scatter("dvf_h3")
    stamp = world.path.stat().st_mtime_ns
    # The copy has its mark already when the builder dies: it is thrown away whole.
    monkeypatch.setenv("FAKE_CRASH", "tidy_h3")
    assert world.run()["h3"] == "rangement en échec, réessayé au prochain lancement"
    assert world.path.stat().st_mtime_ns == stamp
    assert not bootstrap.read_state(world.path)["h3"].tidy
    assert not world.path.with_name("dvf.duckdb.next").exists()


def test_a_table_that_is_absent_has_nothing_to_tidy(world):
    assert bootstrap.read_state(world.path)["dvf"].tidy is True  # no file at all
    world.run()
    con = duckdb.connect(str(world.path))
    con.execute("DROP TABLE dvf_h3")
    con.close()
    state = bootstrap.read_state(world.path)["h3"]
    assert (state.rows, state.tidy) == (0, True)


def test_builders_that_cannot_tell_the_order_leave_the_file_alone(world, tmp_path):
    # A builders folder older than the order (ARPENT_BUILDERS_DIR on a checkout
    # that is behind), or one that does not load: the build reports that, not this.
    world.run()
    world.calls()
    world.scatter("dvf", "dvf_h3")
    builders = tmp_path / "builders"
    old = (builders / "build_dvf.py").read_text(encoding="utf-8")
    (builders / "build_dvf.py").write_text(
        old.replace("def is_tidy(con):", "def was_tidy(con):"), encoding="utf-8")
    (builders / "build_h3.py").write_text("raise ImportError('no h3 here')", encoding="utf-8")
    state = bootstrap.read_state(world.path)
    assert state["dvf"].tidy and state["h3"].tidy
    done = world.run()
    assert world.names() == []
    assert (done["dvf"], done["h3"]) == ("à jour", "à jour")

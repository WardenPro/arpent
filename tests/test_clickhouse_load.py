"""The loader: what leaves DuckDB, in which order ClickHouse is told, and what a
reader can see meanwhile.

The order of the statements is checked on a recording client; the load itself
(types, NULLs, the swap) on a real server when `ARPENT_TEST_CLICKHOUSE_URL`
names one (tests/clickhouse_world.py).
"""
from __future__ import annotations

import threading

import duckdb
import pytest

from arpent import clickhouse, duck, duckdb_ext
from arpent.clickhouse import client as ch, load
from arpent.clickhouse.tables import DVF_H3, TABLES, Table

from . import clickhouse_world as world
from .clickhouse_world import clickhouse_server  # noqa: F401 — a fixture

SECRET = "s3cr3t-p4ss"

THINGS = Table(
    name="things",
    ddl="CREATE TABLE {name} (id UInt32, label Nullable(String)) ENGINE = MergeTree ORDER BY id",
    export="SELECT id, label FROM things",
)


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.delenv(ch.URL_ENV, raising=False)
    monkeypatch.delenv(ch.PASSWORD_ENV, raising=False)
    clickhouse.reset()
    yield
    clickhouse.reset()
    duck.close()


@pytest.fixture
def things():
    con = duckdb.connect()
    con.execute("CREATE TABLE things AS SELECT * FROM (VALUES (1::UINTEGER, 'a'), (2, NULL), (3, 'c')) "
                "AS t(id, label)")
    yield con
    con.close()


class _Recorder:
    """A ClickHouse that remembers every statement and answers from a script."""

    def __init__(self, *, exists: bool, fingerprint: str | None = None, counted: int = 3) -> None:
        self.exists, self.fingerprint, self.counted = exists, fingerprint, counted
        self.calls: list[tuple] = []

    def command(self, sql, params=None):
        self.calls.append(("command", sql, params))

    def insert(self, sql, data):
        self.calls.append(("insert", sql, b"".join(data)))

    def query(self, sql, params=None):
        self.calls.append(("query", sql, params))
        if sql is load.EXISTS:
            return [{"n": int(self.exists)}]
        if sql is load.LAST_LOAD:
            return [{"fingerprint": self.fingerprint}] if self.fingerprint else []
        return [{"n": self.counted}]

    def statements(self) -> list[str]:
        return [sql for _, sql, _ in self.calls]


# --- The export --------------------------------------------------------------------------------

def test_the_export_is_the_table_as_parquet_with_its_count_and_fingerprint(things, tmp_path):
    parquet = tmp_path / "it's.parquet"  # a quote in the path must not end the SQL literal
    rows, fingerprint = load.export(things, THINGS, parquet)
    assert rows == 3 and type(rows) is int
    assert duckdb.execute("SELECT id, label FROM read_parquet(?) ORDER BY id",
                          [str(parquet)]).fetchall() == [(1, "a"), (2, None), (3, "c")]
    assert duckdb.execute("SELECT compression FROM parquet_metadata(?) LIMIT 1",
                          [str(parquet)]).fetchone() == ("ZSTD",)
    count, _, digest = fingerprint.partition(":")
    assert count == "3" and digest.isdigit()


def test_the_fingerprint_follows_the_content_not_the_order(things, tmp_path):
    _, first = load.export(things, THINGS, tmp_path / "a.parquet")
    backwards = Table("things", THINGS.ddl, "SELECT id, label FROM things ORDER BY id DESC")
    assert load.export(things, backwards, tmp_path / "b.parquet")[1] == first
    things.execute("UPDATE things SET label = 'b' WHERE id = 2")
    rows, changed = load.export(things, THINGS, tmp_path / "c.parquet")
    assert rows == 3 and changed != first and changed.startswith("3:")
    things.execute("DELETE FROM things")
    assert load.export(things, THINGS, tmp_path / "d.parquet") == (0, "0:None")


def test_the_file_is_streamed_in_pieces(tmp_path, monkeypatch):
    path = tmp_path / "rows.bin"
    path.write_bytes(b"abcdefghij")
    monkeypatch.setattr(load, "CHUNK", 4)
    assert list(load._chunks(path)) == [b"abcd", b"efgh", b"ij"]
    assert load.CHUNK == 4 and list(load._chunks(tmp_path / "rows.bin"))[0] == b"abcd"


def test_a_megabyte_at_a_time():
    assert load.CHUNK == 1024 * 1024


# --- The order of the statements ---------------------------------------------------------------

def test_a_first_load_fills_the_work_table_then_gives_it_the_name(things, tmp_path):
    client = _Recorder(exists=False)
    assert load.load(client, things, THINGS, workdir=tmp_path) == "loaded"
    parquet_bytes = client.calls[4][2]
    assert parquet_bytes[:4] == b"PAR1" == parquet_bytes[-4:]
    assert client.calls == [
        ("command", load.JOURNAL_DDL, None),
        ("query", load.EXISTS, {"name": "things"}),
        ("command", "DROP TABLE IF EXISTS things_next SYNC", None),
        ("command", "CREATE TABLE things_next (id UInt32, label Nullable(String)) "
                    "ENGINE = MergeTree ORDER BY id", None),
        ("insert", "INSERT INTO things_next SETTINGS input_format_null_as_default = 0, "
                   "input_format_parquet_allow_missing_columns = 0 FORMAT Parquet", parquet_bytes),
        ("command", "OPTIMIZE TABLE things_next FINAL", None),
        ("query", "SELECT count() AS n FROM things_next", None),
        ("query", load.EXISTS, {"name": "things"}),
        ("command", "RENAME TABLE things_next TO things", None),
        ("command", load.RECORD, {"name": "things", "fingerprint": client.calls[-1][2]["fingerprint"],
                                  "rows": 3}),
    ]
    assert client.calls[-1][2]["fingerprint"] == load.export(things, THINGS, tmp_path / "x.parquet")[1]
    # The export is gone with its directory.
    assert list(tmp_path.iterdir()) == [tmp_path / "x.parquet"]


def test_a_table_already_there_is_swapped_in_one_statement_then_the_old_rows_go(things, tmp_path):
    client = _Recorder(exists=True, fingerprint="3:1")
    assert load.load(client, things, THINGS, workdir=tmp_path) == "loaded"
    assert client.statements()[-4:] == [
        load.EXISTS,
        "EXCHANGE TABLES things_next AND things",
        "DROP TABLE IF EXISTS things_next SYNC",
        load.RECORD,
    ]
    assert "RENAME TABLE things_next TO things" not in client.statements()


def test_the_same_content_is_not_loaded_twice(things, tmp_path):
    _, fingerprint = load.export(things, THINGS, tmp_path / "x.parquet")
    client = _Recorder(exists=True, fingerprint=fingerprint)
    assert load.load(client, things, THINGS, workdir=tmp_path) == "current"
    assert client.calls == [
        ("command", load.JOURNAL_DDL, None),
        ("query", load.EXISTS, {"name": "things"}),
        ("query", load.LAST_LOAD, {"name": "things"}),
    ]


def test_force_loads_the_same_content_again(things, tmp_path):
    _, fingerprint = load.export(things, THINGS, tmp_path / "x.parquet")
    client = _Recorder(exists=True, fingerprint=fingerprint)
    assert load.load(client, things, THINGS, force=True, workdir=tmp_path) == "loaded"
    assert "EXCHANGE TABLES things_next AND things" in client.statements()
    assert load.LAST_LOAD not in client.statements()


@pytest.mark.parametrize("exists, fingerprint, expected", [
    (False, "3:1", None),        # a journal line for a table someone dropped: load it again
    (True, None, None),          # a table nobody journaled: not ours to trust
    (True, "3:1", "3:1"),
])
def test_what_is_loaded_is_what_the_journal_says_of_a_table_that_exists(exists, fingerprint, expected):
    assert load.loaded(_Recorder(exists=exists, fingerprint=fingerprint), THINGS) == expected


def test_a_work_table_with_the_wrong_number_of_rows_never_takes_the_name(things, tmp_path):
    client = _Recorder(exists=True, fingerprint="3:1", counted=2)
    with pytest.raises(ch.ClickHouseError) as caught:
        load.load(client, things, THINGS, workdir=tmp_path)
    assert str(caught.value) == "things_next holds 2 rows, the export has 3: not swapped in"
    assert client.statements()[-1] == "SELECT count() AS n FROM things_next"
    for statement in client.statements():
        assert not statement.startswith(("EXCHANGE", "RENAME")) and statement is not load.RECORD
    assert list(tmp_path.iterdir()) == []  # the export does not outlive the failure


def test_the_journal_keeps_one_line_per_load_and_reads_the_last():
    assert "CREATE TABLE IF NOT EXISTS arpent_loads" in load.JOURNAL_DDL
    assert "ORDER BY loaded_at DESC LIMIT 1" in load.LAST_LOAD
    assert "{name:String}" in load.LAST_LOAD and "{name:String}" in load.EXISTS
    assert "currentDatabase()" in load.EXISTS


# --- The tables --------------------------------------------------------------------------------

def test_the_sales_grid_is_the_only_table_of_this_lot():
    assert TABLES == (DVF_H3,) and DVF_H3.name == "dvf_h3"
    assert DVF_H3.extensions == (("h3", True),)
    assert THINGS.extensions == ()


def test_the_export_of_the_grid_has_the_columns_of_its_clickhouse_table(tmp_path):
    path = world.make_dvf(tmp_path / "dvf.duckdb")
    con = load.open_duck(str(path), [DVF_H3])
    try:
        exported = [d[0] for d in con.execute(DVF_H3.export + " LIMIT 0").description]
        with pytest.raises(duckdb.Error):
            con.execute("DELETE FROM dvf_h3")  # opened read-only
    finally:
        con.close()
    declared = [line.split()[0] for line in DVF_H3.ddl.splitlines()
                if line.startswith("    ") and not line.strip().startswith("INDEX")]
    assert exported == declared
    assert DVF_H3.ddl.format(name="dvf_h3_next").lstrip().startswith("CREATE TABLE dvf_h3_next (")


def test_duckdb_is_opened_with_each_extension_the_exports_call_once(tmp_path, monkeypatch):
    path = tmp_path / "empty.duckdb"
    duckdb.connect(str(path)).close()
    asked = []
    monkeypatch.setattr(duckdb_ext, "load_extension",
                        lambda con, name, community=False: asked.append((name, community)))
    twice = [Table("a", "", "", (("h3", True), ("sqlite", False))), Table("b", "", "", (("h3", True),))]
    load.open_duck(str(path), twice).close()
    assert asked == [("h3", True), ("sqlite", False)]
    asked.clear()
    load.open_duck(str(path), [THINGS]).close()
    assert asked == []


# --- The command -------------------------------------------------------------------------------

def test_the_command_needs_a_clickhouse_and_a_duckdb_file(tmp_path, capsys, monkeypatch):
    assert load.main(["--dvf", str(tmp_path / "dvf.duckdb")]) == 2
    assert capsys.readouterr().err == "ARPENT_CLICKHOUSE_URL is not set: nothing to load into\n"
    monkeypatch.setenv(ch.URL_ENV, f"http://loader:{SECRET}@127.0.0.1:1/arpent")
    assert load.main(["--dvf", str(tmp_path / "dvf.duckdb")]) == 2
    assert capsys.readouterr().err == f"no DuckDB file at {tmp_path / 'dvf.duckdb'}\n"


def test_the_command_reads_the_default_file_from_the_environment_s_path(monkeypatch, capsys):
    from arpent import opendata

    monkeypatch.setenv(ch.URL_ENV, f"http://loader:{SECRET}@127.0.0.1:1/arpent")
    monkeypatch.setattr(opendata, "DVF_DB_PATH", "/nowhere/dvf.duckdb")
    assert load.main([]) == 2
    assert capsys.readouterr().err == "no DuckDB file at /nowhere/dvf.duckdb\n"


def test_the_command_refuses_a_table_it_does_not_know(capsys):
    with pytest.raises(SystemExit) as caught:
        load.main(["--table", "listings"])
    assert caught.value.code == 2
    assert "invalid choice: 'listings'" in capsys.readouterr().err


def test_a_failed_load_says_why_without_naming_the_server(tmp_path, capsys, monkeypatch):
    path = world.make_dvf(tmp_path / "dvf.duckdb")
    capsys.readouterr()
    monkeypatch.setenv(ch.URL_ENV, f"http://loader:{SECRET}@127.0.0.1:1/arpent")
    assert load.main(["--dvf", str(path)]) == 1
    out = capsys.readouterr()
    assert out.err == "load failed: ConnectError\n" and out.out == ""
    # The export went next to the DuckDB file, and did not stay there.
    assert sorted(p.name for p in tmp_path.iterdir()) == ["dvf.duckdb"]


def test_the_command_loads_what_was_asked_and_closes_what_it_opened(tmp_path, capsys, monkeypatch):
    path = tmp_path / "dvf.duckdb"
    duckdb.connect(str(path)).close()
    other = Table("other", "", "")
    monkeypatch.setattr(load, "TABLES", (THINGS, other))
    monkeypatch.setenv(ch.URL_ENV, f"http://loader:{SECRET}@ch:8123/arpent")
    seen = []

    def fake_load(client, con, table, *, force, workdir):
        seen.append((client, con, table.name, force, workdir))
        return "current" if table is other else "loaded"

    monkeypatch.setattr(load, "load", fake_load)
    assert load.main(["--dvf", str(path), "--force"]) == 0
    assert capsys.readouterr().out == "things: loaded\nother: current\n"
    client, con = seen[0][0], seen[0][1]
    assert [(name, force, workdir) for _, _, name, force, workdir in seen] == [
        ("things", True, tmp_path), ("other", True, tmp_path)]
    assert client.database == "arpent" and client.closed is True
    with pytest.raises(duckdb.Error):
        con.execute("SELECT 1")  # closed too

    seen.clear()
    work = tmp_path / "elsewhere"
    assert load.main(["--dvf", str(path), "--table", "other", "--workdir", str(work)]) == 0
    assert capsys.readouterr().out == "other: current\n"
    assert [(name, force, workdir) for _, _, name, force, workdir in seen] == [("other", False, work)]


# --- On a real server --------------------------------------------------------------------------

def _dump(client, table: str = "dvf_h3") -> list[dict]:
    return client.query(f"SELECT * FROM {table} ORDER BY res, cell")


def _source(con) -> list[dict]:
    cur = con.execute(f"SELECT * FROM ({DVF_H3.export}) ORDER BY res, cell")
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row, strict=True)) for row in cur.fetchall()]


def _tables(client) -> list[str]:
    return [r["name"] for r in client.query(
        "SELECT name FROM system.tables WHERE database = currentDatabase() ORDER BY name")]


@pytest.fixture
def grid(tmp_path):
    path = world.make_dvf(tmp_path / "dvf.duckdb")
    con = load.open_duck(str(path), [DVF_H3])
    yield con
    con.close()


@world.needs_server
def test_every_value_of_the_grid_arrives_as_it_left(grid, clickhouse_server, tmp_path):  # noqa: F811
    assert load.load(clickhouse_server, grid, DVF_H3, workdir=tmp_path) == "loaded"
    there, here = _dump(clickhouse_server), _source(grid)
    assert there == here and len(here) > 500
    assert [[type(v) for v in row.values()] for row in there] == [
        [type(v) for v in row.values()] for row in here]
    # NULLs stayed NULL: not 0, not ''.
    for column in ("median_ppsqm_appart", "median_price", "commune", "code_commune"):
        assert any(row[column] is None for row in there), column
    assert _tables(clickhouse_server) == ["arpent_loads", "dvf_h3"]
    assert list(tmp_path.glob("arpent-clickhouse-*")) == []
    # One compact part: what the layout of tables.py asks for.
    assert clickhouse_server.query(
        "SELECT part_type, count() AS parts FROM system.parts WHERE database = currentDatabase() "
        "AND table = 'dvf_h3' AND active GROUP BY part_type") == [{"part_type": "Compact", "parts": 1}]


@world.needs_server
def test_loading_twice_changes_nothing_and_force_loads_again(grid, clickhouse_server, tmp_path):  # noqa: F811
    journal = "SELECT name, fingerprint, rows FROM arpent_loads ORDER BY loaded_at"
    assert load.load(clickhouse_server, grid, DVF_H3, workdir=tmp_path) == "loaded"
    first = clickhouse_server.query(journal)
    assert len(first) == 1 and first[0]["name"] == "dvf_h3" and first[0]["rows"] == len(_source(grid))
    assert load.load(clickhouse_server, grid, DVF_H3, workdir=tmp_path) == "current"
    assert clickhouse_server.query(journal) == first
    assert load.load(clickhouse_server, grid, DVF_H3, force=True, workdir=tmp_path) == "loaded"
    assert clickhouse_server.query(journal) == first * 2
    assert _dump(clickhouse_server) == _source(grid)
    assert _tables(clickhouse_server) == ["arpent_loads", "dvf_h3"]


@world.needs_server
def test_new_content_replaces_the_old_whole(clickhouse_server, tmp_path):  # noqa: F811
    old = world.make_dvf(tmp_path / "old.duckdb")
    new = world.make_dvf(tmp_path / "new.duckdb", world.sales()[:40])
    for path in (old, new, old):
        con = load.open_duck(str(path), [DVF_H3])
        try:
            assert load.load(clickhouse_server, con, DVF_H3, workdir=tmp_path) == "loaded"
            assert _dump(clickhouse_server) == _source(con)
        finally:
            con.close()
    assert _tables(clickhouse_server) == ["arpent_loads", "dvf_h3"]


@world.needs_server
def test_a_reader_sees_the_old_table_or_the_new_one_never_a_mix(clickhouse_server, tmp_path):  # noqa: F811
    paths = (world.make_dvf(tmp_path / "old.duckdb"),
             world.make_dvf(tmp_path / "new.duckdb", world.sales()[:40]))
    whole = []
    for path in paths:
        con = load.open_duck(str(path), [DVF_H3])
        whole.append(tuple(con.execute("SELECT count(*), sum(n) FROM dvf_h3").fetchone()))
        con.close()
    assert whole[0] != whole[1]

    def swap(path):
        con = load.open_duck(str(path), [DVF_H3])
        try:
            assert load.load(clickhouse_server, con, DVF_H3, workdir=tmp_path) == "loaded"
        finally:
            con.close()

    swap(paths[0])
    seen, failures, done = set(), [], threading.Event()

    def read():
        reader = ch.Client(ch.target())
        while not done.is_set():
            try:
                row = reader.query("SELECT count() AS cells, sum(n) AS sales FROM dvf_h3")[0]
                seen.add((row["cells"], row["sales"]))
            except Exception as error:  # noqa: BLE001 — any failure of a read is the finding
                failures.append(error)
        reader.close()

    readers = [threading.Thread(target=read) for _ in range(4)]
    for thread in readers:
        thread.start()
    try:
        for path in (paths[1], paths[0], paths[1], paths[0]):
            swap(path)
    finally:
        done.set()
        for thread in readers:
            thread.join()
    assert failures == []
    assert seen == set(whole)


@world.needs_server
def test_a_load_that_fails_leaves_the_table_being_read_as_it_was(grid, clickhouse_server, tmp_path,  # noqa: F811
                                                                 monkeypatch):
    assert load.load(clickhouse_server, grid, DVF_H3, workdir=tmp_path) == "loaded"
    before = _dump(clickhouse_server)

    # A NULL where the table takes none: refused, not stored as 0.
    holed = Table("dvf_h3", DVF_H3.ddl, DVF_H3.export.replace("SELECT res, cell, lat,",
                                                              "SELECT res, cell, NULL::DOUBLE AS lat,"))
    with pytest.raises(ch.ClickHouseError):
        load.load(clickhouse_server, grid, holed, workdir=tmp_path)
    assert _dump(clickhouse_server) == before

    # A column missing from the file: refused, not filled with its default.
    short = Table("dvf_h3", DVF_H3.ddl, DVF_H3.export.replace("last_year, ", ""))
    with pytest.raises(ch.ClickHouseError):
        load.load(clickhouse_server, grid, short, workdir=tmp_path)
    assert _dump(clickhouse_server) == before

    # Fewer rows in the work table than exported: counted, not swapped.
    real_export = load.export
    with monkeypatch.context() as miscounted:
        miscounted.setattr(load, "export", lambda *a: (real_export(*a)[0] + 1, "changed"))
        with pytest.raises(ch.ClickHouseError, match="not swapped in"):
            load.load(clickhouse_server, grid, DVF_H3, workdir=tmp_path)
    assert _dump(clickhouse_server) == before
    assert len(clickhouse_server.query("SELECT 1 AS one FROM arpent_loads")) == 1

    # The leftovers of the failures do not stop the next load.
    assert load.load(clickhouse_server, grid, DVF_H3, force=True, workdir=tmp_path) == "loaded"
    assert _dump(clickhouse_server) == before
    assert _tables(clickhouse_server) == ["arpent_loads", "dvf_h3"]


@world.needs_server
def test_the_command_loads_the_grid_end_to_end(tmp_path, clickhouse_server, capsys):  # noqa: F811
    path = world.make_dvf(tmp_path / "dvf.duckdb")
    capsys.readouterr()
    assert load.main(["--dvf", str(path)]) == 0
    assert load.main(["--dvf", str(path), "--table", "dvf_h3"]) == 0
    assert capsys.readouterr().out == "dvf_h3: loaded\ndvf_h3: current\n"
    assert clickhouse_server.query("SELECT count() AS n FROM dvf_h3")[0]["n"] > 500
    assert sorted(p.name for p in tmp_path.iterdir()) == ["dvf.duckdb"]

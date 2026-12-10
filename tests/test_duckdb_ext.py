"""Offline tests for the DuckDB extension loader.

The point of `duckdb_ext` is behaviour on a machine that cannot reach the
extension repository, so the tests use a fake connection: a real DuckDB would
either succeed (developer laptop) or 403 (sandbox) depending on where the suite
runs, and neither would pin the ordering down.
"""
from __future__ import annotations

import pytest

from arpent.duckdb_ext import (
    EXTENSION_DIR_ENV,
    EXTENSION_REPO_ENV,
    ExtensionUnavailable,
    load_extension,
)


class FakeCon:
    """Records every statement; fails the ones matching `fail`."""

    def __init__(self, fail: tuple[str, ...] = ()):
        self.fail = fail
        self.executed: list[str] = []

    def execute(self, sql: str):
        self.executed.append(sql)
        if any(f in sql for f in self.fail):
            raise RuntimeError(f"refused: {sql}")
        return self


def test_an_installed_extension_touches_no_network(monkeypatch):
    # The whole reason LOAD comes first: a warm machine must not pay a round
    # trip to the extension repository on every connect.
    monkeypatch.delenv(EXTENSION_REPO_ENV, raising=False)
    con = FakeCon()
    load_extension(con, "h3", community=True)
    assert con.executed == ["LOAD h3"]


def test_a_missing_extension_falls_back_to_the_community_repository(monkeypatch):
    monkeypatch.delenv(EXTENSION_REPO_ENV, raising=False)
    con = FakeCon(fail=("LOAD h3",))
    with pytest.raises(ExtensionUnavailable):
        load_extension(con, "h3", community=True)
    assert "INSTALL h3 FROM community" in con.executed


def test_a_core_extension_installs_without_the_community_repository(monkeypatch):
    monkeypatch.delenv(EXTENSION_REPO_ENV, raising=False)
    con = FakeCon(fail=("LOAD sqlite",))
    with pytest.raises(ExtensionUnavailable):
        load_extension(con, "sqlite")
    assert "INSTALL sqlite" in con.executed
    assert not any("community" in sql for sql in con.executed)


def test_a_local_mirror_is_tried_before_the_upstream_repository(monkeypatch):
    monkeypatch.setenv(EXTENSION_REPO_ENV, "/opt/duckdb-extensions")
    con = FakeCon(fail=("LOAD h3", "/opt/duckdb-extensions"))
    with pytest.raises(ExtensionUnavailable):
        load_extension(con, "h3", community=True)
    assert con.executed.index("INSTALL h3 FROM '/opt/duckdb-extensions'") < con.executed.index(
        "INSTALL h3 FROM community"
    )


def test_the_local_mirror_short_circuits_the_upstream_repository(monkeypatch):
    monkeypatch.setenv(EXTENSION_REPO_ENV, "/opt/duckdb-extensions")
    # LOAD fails once (not installed), then succeeds after the local install.
    class OnceFailing(FakeCon):
        def execute(self, sql):
            self.executed.append(sql)
            if sql == "LOAD h3" and self.executed.count("LOAD h3") == 1:
                raise RuntimeError("not installed")
            return self

    con = OnceFailing()
    load_extension(con, "h3", community=True)
    assert not any("community" in sql for sql in con.executed)


def test_the_error_lists_every_attempt(monkeypatch):
    monkeypatch.delenv(EXTENSION_REPO_ENV, raising=False)
    con = FakeCon(fail=("h3",))
    with pytest.raises(ExtensionUnavailable) as exc:
        load_extension(con, "h3", community=True)
    # A bare "HTTP 403" sends the reader to the wrong place; the message has to
    # name what was tried and how to seed the extension offline.
    assert len(exc.value.attempts) == 2
    assert EXTENSION_REPO_ENV in str(exc.value)


@pytest.mark.parametrize("name", ["h3; DROP TABLE dvf", "H3", "h3-extra", ""])
def test_an_extension_name_is_not_interpolated_blindly(name):
    # The name reaches SQL unparameterised — DuckDB has no slot for it.
    with pytest.raises(ValueError):
        load_extension(FakeCon(), name)


def test_a_quoted_repository_path_is_refused(monkeypatch):
    monkeypatch.setenv(EXTENSION_REPO_ENV, "/tmp/it's-here")
    with pytest.raises(ValueError):
        load_extension(FakeCon(fail=("LOAD h3",)), "h3", community=True)


def test_another_uid_loads_the_image_install_in_place(monkeypatch):
    # The image's extensions belong to uid 10001; a container run as uid 1000
    # (Unraid, data shared with the workspace) has an empty $HOME. LOAD from
    # the named directory, no INSTALL: a copied community extension fails
    # INSTALL's signature check.
    monkeypatch.delenv(EXTENSION_REPO_ENV, raising=False)
    monkeypatch.setenv(EXTENSION_DIR_ENV, "/home/arpent/.duckdb/extensions")

    class HomeEmpty(FakeCon):
        def execute(self, sql):
            self.executed.append(sql)
            if sql == "LOAD h3" and not any("extension_directory" in s for s in self.executed):
                raise RuntimeError("not in $HOME")
            return self

    con = HomeEmpty()
    load_extension(con, "h3", community=True)
    assert con.executed == [
        "LOAD h3",
        "SET extension_directory = '/home/arpent/.duckdb/extensions'",
        "LOAD h3",
    ]


def test_an_extension_directory_without_it_is_undone_before_installing(monkeypatch):
    monkeypatch.delenv(EXTENSION_REPO_ENV, raising=False)
    monkeypatch.setenv(EXTENSION_DIR_ENV, "/home/arpent/.duckdb/extensions")
    con = FakeCon(fail=("LOAD h3",))
    with pytest.raises(ExtensionUnavailable) as err:
        load_extension(con, "h3", community=True)
    assert con.executed.index("RESET extension_directory") < con.executed.index(
        "INSTALL h3 FROM community"
    )
    assert any("from /home/arpent/.duckdb/extensions" in a for a in err.value.attempts)


def test_the_extension_directory_may_not_carry_a_quote(monkeypatch):
    monkeypatch.setenv(EXTENSION_DIR_ENV, "/tmp/x'; DROP")
    with pytest.raises(ValueError):
        load_extension(FakeCon(fail=("LOAD h3",)), "h3", community=True)

"""The `.env` loader shared by arpent-api, arpent-mcp and the indexer."""
from __future__ import annotations

from arpent import dotenv


def test_loads_the_first_existing_file_without_overriding(tmp_path, monkeypatch):
    monkeypatch.delenv("ARPENT_DOTENV", raising=False)
    env = tmp_path / ".env"
    env.write_text("# comment\nARPENT_X_NEW='fresh'\nexport ARPENT_X_SET=from-file\nARPENT_X_EMPTY=filled\nnot a line\n")
    monkeypatch.setenv("ARPENT_X_SET", "from-shell")
    monkeypatch.setenv("ARPENT_X_EMPTY", "")
    monkeypatch.delenv("ARPENT_X_NEW", raising=False)
    assert dotenv.load((tmp_path / "missing", env)) == env
    import os

    assert os.environ["ARPENT_X_NEW"] == "fresh"
    assert os.environ["ARPENT_X_SET"] == "from-shell"
    assert os.environ["ARPENT_X_EMPTY"] == "filled"
    monkeypatch.delenv("ARPENT_X_NEW")


def test_off_switch_and_no_file(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("ARPENT_X_OFF=1\n")
    monkeypatch.delenv("ARPENT_X_OFF", raising=False)
    monkeypatch.setenv("ARPENT_DOTENV", "0")
    assert dotenv.load((env,)) is None
    monkeypatch.delenv("ARPENT_DOTENV")
    assert dotenv.load((tmp_path / "nope",)) is None


def test_indexer_reads_the_spending_limit_before_sweeping(tmp_path, monkeypatch):
    import importlib
    import os

    from arpent.indexer import __main__ as cli

    async def sweep(department, **kwargs):
        assert os.environ["BRD_MAX_USD_PER_DAY"] == "0.10"
        return {"stopped": None, "complete": True}

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ARPENT_DOTENV")
    monkeypatch.setenv("BRD_MAX_USD_PER_DAY", "")
    (tmp_path / ".env").write_text("BRD_MAX_USD_PER_DAY=0.10\n")
    importlib.reload(cli)  # The entry point now loads .env at import time.
    monkeypatch.setattr(cli, "sweep", sweep)
    monkeypatch.setattr("sys.argv", ["arpent.indexer", "--department", "54"])
    assert cli.main() == 0


def test_arpent_api_reads_the_env_file(tmp_path, monkeypatch):
    """`arpent-api create-admin` must reach the database the site uses."""
    from arpent.api import __main__ as cli

    monkeypatch.delenv("ARPENT_DOTENV", raising=False)
    monkeypatch.chdir(tmp_path)
    url = f"sqlite:///{tmp_path / 'from-env.db'}"
    monkeypatch.delenv("ARPENT_APP_DB_URL")
    (tmp_path / ".env").write_text(f"ARPENT_APP_DB_URL={url}\nARPENT_ADMIN_PASSWORD=a long enough password\n")
    monkeypatch.delenv("ARPENT_ADMIN_PASSWORD", raising=False)
    cli.main(["create-admin", "--email", "env@b.fr"])
    assert (tmp_path / "from-env.db").is_file()
    import os

    # Hand the two variables .env set over to monkeypatch, which removes them.
    monkeypatch.setenv("ARPENT_APP_DB_URL", os.environ["ARPENT_APP_DB_URL"])
    monkeypatch.setenv("ARPENT_ADMIN_PASSWORD", os.environ["ARPENT_ADMIN_PASSWORD"])


def test_a_pre_rename_env_file_still_counts(tmp_path, monkeypatch):
    """A `.env` written when the project was lbc keeps working after the rename."""
    monkeypatch.delenv("ARPENT_DOTENV", raising=False)
    env = tmp_path / ".env"
    env.write_text("LBC_X_OLD=legacy\nLBC_X_BOTH=old\n")
    monkeypatch.setenv("ARPENT_X_BOTH", "new")
    for name in ("LBC_X_OLD", "LBC_X_BOTH", "ARPENT_X_OLD"):
        monkeypatch.delenv(name, raising=False)
    assert dotenv.load((env,)) == env
    import os

    assert os.environ["ARPENT_X_OLD"] == "legacy"
    assert os.environ["ARPENT_X_BOTH"] == "new"
    for name in ("LBC_X_OLD", "LBC_X_BOTH", "ARPENT_X_OLD"):
        monkeypatch.delenv(name)


def test_the_indexer_writes_to_the_cache_db_of_the_env_file(tmp_path):
    """`python -m arpent.indexer` must load `.env` before the store is imported.

    In a subprocess: the store reads ARPENT_CACHE_DB once, when it is imported,
    and this process imported it long ago. The unlocker has no token here, so
    no page is asked for: the sweep opens its spend ledger, misses, and reports.
    """
    import json
    import os
    import subprocess
    import sys
    from pathlib import Path

    import arpent

    db = tmp_path / "from-env" / "listings.db"
    (tmp_path / ".env").write_text(f"ARPENT_CACHE_DB={db}\n")
    home = tmp_path / "home"
    home.mkdir()
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("ARPENT_", "LBC_", "BRD_")) and k != "XDG_DATA_HOME"}
    env |= {"HOME": str(home), "PYTHONPATH": str(Path(arpent.__file__).parent.parent)}
    run = subprocess.run(
        [sys.executable, "-m", "arpent.indexer", "--department", "74",
         "--backend", "unlocker", "--pause", "0", "--checkpoint", str(tmp_path / "sweep.json")],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120,
    )
    assert json.loads(run.stdout)["department"] == "74", run.stderr
    assert db.is_file()
    assert not list(home.rglob("listings.db"))


def test_the_indexer_package_still_exports_the_sweep():
    import pytest

    import arpent.indexer as indexer
    from arpent.indexer import area

    assert {name: getattr(indexer, name) for name in indexer.__all__} == {
        "Band": area.Band, "Sweeper": area.Sweeper, "sweep": area.sweep,
        "PAGE_SIZE": area.PAGE_SIZE, "DEPTH_CAP": area.DEPTH_CAP,
    }
    with pytest.raises(AttributeError, match="'arpent.indexer' has no attribute 'area_'"):
        _ = indexer.area_

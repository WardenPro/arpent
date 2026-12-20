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
    import os

    from arpent.indexer import __main__ as cli

    async def sweep(department, **kwargs):
        assert os.environ["BRD_MAX_USD_PER_DAY"] == "0.10"
        return {"stopped": None, "complete": True}

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ARPENT_DOTENV")
    monkeypatch.setenv("BRD_MAX_USD_PER_DAY", "")
    (tmp_path / ".env").write_text("BRD_MAX_USD_PER_DAY=0.10\n")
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

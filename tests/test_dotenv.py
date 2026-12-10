"""The `.env` loader shared by lbc-api, lbc-mcp and the indexer."""
from __future__ import annotations

from mcp_scraper import dotenv


def test_loads_the_first_existing_file_without_overriding(tmp_path, monkeypatch):
    monkeypatch.delenv("LBC_DOTENV", raising=False)
    env = tmp_path / ".env"
    env.write_text("# comment\nLBC_X_NEW='fresh'\nexport LBC_X_SET=from-file\nLBC_X_EMPTY=filled\nnot a line\n")
    monkeypatch.setenv("LBC_X_SET", "from-shell")
    monkeypatch.setenv("LBC_X_EMPTY", "")
    monkeypatch.delenv("LBC_X_NEW", raising=False)
    assert dotenv.load((tmp_path / "missing", env)) == env
    import os

    assert os.environ["LBC_X_NEW"] == "fresh"
    assert os.environ["LBC_X_SET"] == "from-shell"
    assert os.environ["LBC_X_EMPTY"] == "filled"
    monkeypatch.delenv("LBC_X_NEW")


def test_off_switch_and_no_file(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("LBC_X_OFF=1\n")
    monkeypatch.delenv("LBC_X_OFF", raising=False)
    monkeypatch.setenv("LBC_DOTENV", "0")
    assert dotenv.load((env,)) is None
    monkeypatch.delenv("LBC_DOTENV")
    assert dotenv.load((tmp_path / "nope",)) is None


def test_lbc_api_reads_the_env_file(tmp_path, monkeypatch):
    """`lbc-api create-admin` must reach the database the site uses."""
    from mcp_scraper.api import __main__ as cli

    monkeypatch.delenv("LBC_DOTENV", raising=False)
    monkeypatch.chdir(tmp_path)
    url = f"sqlite:///{tmp_path / 'from-env.db'}"
    monkeypatch.delenv("LBC_APP_DB_URL")
    (tmp_path / ".env").write_text(f"LBC_APP_DB_URL={url}\nLBC_ADMIN_PASSWORD=a long enough password\n")
    monkeypatch.delenv("LBC_ADMIN_PASSWORD", raising=False)
    cli.main(["create-admin", "--email", "env@b.fr"])
    assert (tmp_path / "from-env.db").is_file()
    import os

    # Hand the two variables .env set over to monkeypatch, which removes them.
    monkeypatch.setenv("LBC_APP_DB_URL", os.environ["LBC_APP_DB_URL"])
    monkeypatch.setenv("LBC_ADMIN_PASSWORD", os.environ["LBC_ADMIN_PASSWORD"])

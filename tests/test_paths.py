"""The names from before the rename to Arpent keep an install working."""
from __future__ import annotations

import re
from pathlib import Path

from arpent import paths

ROOT = Path(__file__).resolve().parent.parent


def test_legacy_variables_fill_only_what_is_unset():
    env = {"LBC_SECRET_KEY": "old", "LBC_MCP_TOKEN": "old", "ARPENT_MCP_TOKEN": "new",
           "LBC_DOTENV": "0", "ARPENT_DOTENV": "", "OTHER": "x"}
    paths.adopt_legacy_env(env)
    assert env["ARPENT_SECRET_KEY"] == "old"
    assert env["ARPENT_MCP_TOKEN"] == "new"
    assert env["ARPENT_DOTENV"] == "0"
    assert "ARPENT_OTHER" not in env


def test_the_old_data_folder_serves_until_the_new_one_exists(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert paths.data_home() == tmp_path / ".arpent"
    assert paths.dvf_home() == tmp_path / "arpent" / ".cache" / "dvf"
    (tmp_path / ".lbc-cache").mkdir()
    (tmp_path / "lbc" / ".cache" / "dvf").mkdir(parents=True)
    assert paths.data_home() == tmp_path / ".lbc-cache"
    assert paths.dvf_home() == tmp_path / "lbc" / ".cache" / "dvf"
    (tmp_path / ".arpent").mkdir()
    assert paths.data_home() == tmp_path / ".arpent"


def test_a_choice_beats_an_old_name_which_beats_the_image():
    env = {
        # The Unraid case: template, shared env file, image.
        "ARPENT_API_HOST": "0.0.0.0", "LBC_API_HOST": "127.0.0.1", "ARPENT_DEFAULT_API_HOST": "0.0.0.0",
        "LBC_APP_DB_URL": "postgresql+psycopg://db/arpent", "ARPENT_DEFAULT_APP_DB_URL": "sqlite:////data/app.db",
        "ARPENT_DEFAULT_LOG_FORMAT": "json",
    }
    paths.adopt_legacy_env(env)
    assert env["ARPENT_API_HOST"] == "0.0.0.0"
    assert env["ARPENT_APP_DB_URL"] == "postgresql+psycopg://db/arpent"
    assert env["ARPENT_LOG_FORMAT"] == "json"
    assert paths.from_image(env) == {"ARPENT_LOG_FORMAT"}


def test_a_later_old_name_or_env_file_still_replaces_an_image_default(tmp_path, monkeypatch):
    from arpent import dotenv

    env = {"ARPENT_DEFAULT_CACHE_DB": "/data/listings.db"}
    paths.adopt_legacy_env(env)
    env["LBC_CACHE_DB"] = "/data/lbc-cache/listings.db"     # a .env read afterwards
    paths.adopt_legacy_env(env)
    assert env["ARPENT_CACHE_DB"] == "/data/lbc-cache/listings.db"
    assert paths.FROM_IMAGE not in env

    for name in ("ARPENT_DOTENV", "ARPENT_LOG_FORMAT", "ARPENT_API_PORT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ARPENT_DEFAULT_LOG_FORMAT", "json")
    monkeypatch.setenv("ARPENT_API_PORT", "9000")
    paths.adopt_legacy_env()
    (tmp_path / ".env").write_text("ARPENT_LOG_FORMAT=text\nARPENT_API_PORT=1\n")
    dotenv.load((tmp_path / ".env",))
    import os

    assert os.environ["ARPENT_LOG_FORMAT"] == "text"      # replaced the image's default
    assert os.environ["ARPENT_API_PORT"] == "9000"        # a choice stays
    assert "ARPENT_LOG_FORMAT" not in paths.from_image()
    monkeypatch.delenv("ARPENT_LOG_FORMAT")
    monkeypatch.delenv(paths.FROM_IMAGE, raising=False)


def test_the_image_sets_only_defaults():
    text = (ROOT / "deploy" / "Dockerfile").read_text()
    stage = text[text.rindex("\nFROM "):]                # the runtime image
    names = set(re.findall(r"^\s*(?:ENV\s+)?(ARPENT_[A-Z_]+)=", stage, re.M))
    assert names, "the runtime image sets its defaults"
    assert all(n.startswith(paths.DEFAULT_PREFIX) for n in names), sorted(names)

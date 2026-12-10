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


def test_an_env_file_from_before_the_rename_beats_the_images_defaults():
    """The Unraid case: the image sets ARPENT_APP_DB_URL to SQLite, the env
    file says LBC_APP_DB_URL=postgresql…, and Postgres must win."""
    env = {
        "ARPENT_IMAGE_DEFAULTS": "ARPENT_APP_DB_URL=sqlite:////data/app.db ARPENT_CACHE_DB=/data/listings.db",
        "ARPENT_APP_DB_URL": "sqlite:////data/app.db",
        "LBC_APP_DB_URL": "postgresql+psycopg://db/arpent",
        "ARPENT_CACHE_DB": "/data/chosen.db",          # an operator's choice, not the default
        "LBC_CACHE_DB": "/data/lbc-cache/listings.db",
    }
    paths.adopt_legacy_env(env)
    assert env["ARPENT_APP_DB_URL"] == "postgresql+psycopg://db/arpent"
    assert env["ARPENT_CACHE_DB"] == "/data/chosen.db"


def test_the_image_declares_every_default_it_sets():
    text = (ROOT / "deploy" / "Dockerfile").read_text()
    stage = text[text.rindex("\nFROM "):]                # the runtime image
    set_here = set(re.findall(r"^\s*(?:ENV\s+)?(ARPENT_[A-Z_]+)=", stage, re.M)) - {paths.IMAGE_DEFAULTS}
    declared = re.search(r'ARPENT_IMAGE_DEFAULTS="([^"]*)"', stage)
    assert declared, "deploy/Dockerfile must set ARPENT_IMAGE_DEFAULTS"
    pairs = dict(item.split("=", 1) for item in declared.group(1).split())
    assert set(pairs) == set_here
    assert all(value == "${%s}" % name for name, value in pairs.items())

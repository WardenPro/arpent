"""The names from before the rename to Arpent keep an install working."""
from __future__ import annotations

from pathlib import Path

from arpent import paths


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

from pathlib import Path

from mycoder import paths


def test_locations(home, tmp_path):
    assert paths.user_config_path() == home / "config.yaml"
    assert paths.local_config_path(tmp_path) == tmp_path / "mycoder.yaml"
    assert paths.logs_dir() == home / "logs"


def test_default_home_is_under_user_home():
    assert paths.mycoder_home() == Path.home() / ".mycoder"


def test_find_prefers_local(home, tmp_path):
    cwd = tmp_path / "proj"
    cwd.mkdir()
    home.mkdir(parents=True)
    (home / "config.yaml").write_text("x", encoding="utf-8")
    (cwd / "mycoder.yaml").write_text("x", encoding="utf-8")
    assert paths.find_config(cwd) == cwd / "mycoder.yaml"


def test_find_falls_back_to_user(home, tmp_path):
    cwd = tmp_path / "proj"
    cwd.mkdir()
    home.mkdir(parents=True)
    (home / "config.yaml").write_text("x", encoding="utf-8")
    assert paths.find_config(cwd) == home / "config.yaml"


def test_find_none(home, tmp_path):
    assert paths.find_config(tmp_path) is None

from mycoder import paths


def test_paths_follow_home(home):
    assert paths.config_path() == home / "config.yaml"
    assert paths.sessions_dir() == home / "sessions"
    assert paths.logs_dir() == home / "logs"


def test_default_home_is_under_user_home():
    from pathlib import Path

    assert paths.mycoder_home() == Path.home() / ".mycoder"

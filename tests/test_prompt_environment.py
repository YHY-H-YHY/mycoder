import subprocess
from datetime import date

import pytest

from mycoder.prompt import environment
from mycoder.prompt.environment import gather_environment, run_git_status, summarize_git


def test_render_contains_every_item(tmp_path):
    env = gather_environment(
        tmp_path, "0.5.0", "deepseek-chat", today=date(2026, 1, 2),
        git_runner=lambda p: "## main...origin/main [ahead 1]\n M a.py\n?? b.py\n",
    )
    text = env.render()
    assert text.startswith("# 环境信息")
    assert "快照" in text
    assert "只有 git 状态可能在会话中变化" in text  # the rest can be used without re-checking
    assert f"- 工作目录：{tmp_path}" in text
    assert "- 操作系统：" in text and "中执行" in text
    assert "- 日期：2026-01-02" in text
    assert "- git：分支 main，2 个文件有未提交的改动" in text
    assert "- mycoder 版本：0.5.0" in text
    assert "- 模型：deepseek-chat" in text


def test_shell_matches_bash_tool():
    from mycoder.tools.bash import IS_WINDOWS
    env = gather_environment(environment.Path("."), "v", "m", git_runner=lambda p: None)
    assert env.shell == ("PowerShell" if IS_WINDOWS else "/bin/sh")


@pytest.mark.parametrize("porcelain, expected", [
    ("## main\n", "分支 main，工作区干净"),
    ("## main...origin/main\n", "分支 main，工作区干净"),
    ("## No commits yet on dev\n?? x\n", "分支 dev，1 个文件有未提交的改动"),
    ("## HEAD (no branch)\n M a\n M b\n M c\n", "分支 HEAD (no branch)，3 个文件有未提交的改动"),
    ("", None),
    ("garbage\n", None),
])
def test_summarize_git(porcelain, expected):
    assert summarize_git(porcelain) == expected


def test_no_git_line_when_git_unavailable(tmp_path):
    text = gather_environment(tmp_path, "v", "m", git_runner=lambda p: None).render()
    assert "git：" not in text
    assert "- 工作目录：" in text and "- 模型：m" in text


def test_real_git_in_non_repo_dir_returns_none(tmp_path):
    assert run_git_status(tmp_path) is None


@pytest.mark.parametrize("exc", [
    subprocess.TimeoutExpired(["git"], 2.0),
    FileNotFoundError("git"),
    PermissionError("denied"),
])
def test_git_failures_degrade_to_none(monkeypatch, tmp_path, exc):
    def boom(*args, **kwargs):
        raise exc
    monkeypatch.setattr(environment.subprocess, "run", boom)
    assert run_git_status(tmp_path) is None
    assert gather_environment(tmp_path, "v", "m").git is None


def test_git_call_is_bounded(monkeypatch, tmp_path):
    seen = {}

    def fake_run(*args, **kwargs):
        seen.update(kwargs)
        return subprocess.CompletedProcess(args, 0, "## main\n", "")
    monkeypatch.setattr(environment.subprocess, "run", fake_run)
    assert run_git_status(tmp_path) == "## main\n"
    assert seen["timeout"] <= 2.0


def test_environment_variables_never_leak(monkeypatch, tmp_path):
    monkeypatch.setenv("MYCODER_SECRET", "sk-zzz-should-not-appear")
    text = gather_environment(tmp_path, "v", "m", git_runner=lambda p: None).render()
    assert "sk-zzz" not in text


def test_same_inputs_render_identically(tmp_path):
    def make():
        return gather_environment(tmp_path, "v", "m", today=date(2026, 1, 2),
                                  git_runner=lambda p: "## main\n").render()
    assert make() == make()

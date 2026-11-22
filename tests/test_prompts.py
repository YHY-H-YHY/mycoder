from pathlib import Path, PurePosixPath

from mycoder.prompts import (
    EXECUTE_DIRECTIVE,
    PLAN_MODE_REMINDER,
    SYSTEM_PROMPT,
    build_system_prompt,
)


def test_base_prompt_unchanged():
    assert "mycoder" in SYSTEM_PROMPT
    assert "Markdown" in SYSTEM_PROMPT


def test_windows_prompt():
    cwd = Path("D:/work/demo")
    text = build_system_prompt(cwd, "Windows")
    assert text.startswith(SYSTEM_PROMPT)
    assert str(cwd) in text
    assert "PowerShell" in text
    for name in ("read_file", "write_file", "edit_file", "bash", "glob", "grep"):
        assert name in text
    assert "只能执行一次工具调用" not in text
    assert "直到任务完成" in text
    assert "修改已有文件时用 edit_file" in text


def test_linux_prompt():
    text = build_system_prompt(PurePosixPath("/home/me/proj"), "Linux")
    assert "/home/me/proj" in text
    assert "PowerShell" not in text
    assert "Linux" in text


def test_plan_mode_prompts():
    for name in ("read_file", "glob", "grep", "/do"):
        assert name in PLAN_MODE_REMINDER
    assert EXECUTE_DIRECTIVE.strip()

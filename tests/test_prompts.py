from pathlib import Path, PurePosixPath

from mycoder.prompts import SYSTEM_PROMPT, build_system_prompt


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
    assert "每轮对话只能执行一次工具调用" in text
    assert "修改已有文件时用 edit_file" in text


def test_linux_prompt():
    text = build_system_prompt(PurePosixPath("/home/me/proj"), "Linux")
    assert "/home/me/proj" in text
    assert "PowerShell" not in text
    assert "Linux" in text

import pytest

from mycoder.prompt import EXECUTE_DIRECTIVE, plan_reminder, system_reminder
from mycoder.prompt.reminder import PLAN_REMINDER_BRIEF, PLAN_REMINDER_FULL


def test_system_reminder_tags():
    assert system_reminder("x") == "<system-reminder>\nx\n</system-reminder>"


@pytest.mark.parametrize("n", [1, 5, 9, 13])
def test_full_reminder_on_first_and_every_fourth_iteration(n):
    assert plan_reminder(n) == system_reminder(PLAN_REMINDER_FULL)


@pytest.mark.parametrize("n", [2, 3, 4, 6, 7, 8, 10])
def test_brief_reminder_otherwise(n):
    assert plan_reminder(n) == system_reminder(PLAN_REMINDER_BRIEF)


def test_full_reminder_content():
    for word in ("计划模式", "read_file", "glob", "grep", "/do", "不能写文件"):
        assert word in PLAN_REMINDER_FULL
    assert "/do" in PLAN_REMINDER_BRIEF
    assert len(PLAN_REMINDER_BRIEF) < len(PLAN_REMINDER_FULL) / 2


def test_execute_directive():
    assert EXECUTE_DIRECTIVE.strip()

"""Supplementary messages (spec F6) and the Plan Mode reminder cadence (F7)."""

from __future__ import annotations

PLAN_REMINDER_INTERVAL = 4  # the full reminder repeats on iterations 1, 5, 9, ...

PLAN_REMINDER_FULL = (
    "当前处于计划模式（Plan Mode）：只能使用只读工具（read_file、glob、grep）调研代码，"
    "不能写文件、改文件或执行命令。请先调研，然后给出清晰的分步计划，说明要改哪些文件、"
    "怎么改，最后停下来，等待用户输入 /do 确认后再执行。"
)
PLAN_REMINDER_BRIEF = "仍处于计划模式：只用只读工具调研，给出计划后停下，等待用户输入 /do。"

# Sent as a normal (persisted) user message when the user types /do.
EXECUTE_DIRECTIVE = "计划已确认，请按上面的计划开始执行。"


def system_reminder(body: str) -> str:
    return f"<system-reminder>\n{body}\n</system-reminder>"


def plan_reminder(iteration: int) -> str:
    """The reminder for the given 1-based iteration of a Plan Mode turn, already tagged."""
    full = (iteration - 1) % PLAN_REMINDER_INTERVAL == 0
    return system_reminder(PLAN_REMINDER_FULL if full else PLAN_REMINDER_BRIEF)

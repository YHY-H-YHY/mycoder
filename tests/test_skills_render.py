"""ch11 F3/F7/F9/F12/F15: placeholders, prompt sections, activation and fork history."""

from pathlib import Path

from mycoder.providers.base import ChatMessage, ToolCall
from mycoder.skills import (
    RECENT_TURNS,
    ActiveSkill,
    ActiveSkills,
    ForkContext,
    Skill,
    Tier,
    active_entry,
    active_section,
    catalog_section,
    fork_history,
    fork_request,
    render_body,
)


def skill(name="a", body="正文", tools=None, is_directory=False, path=None, description="说明"):
    return Skill(name, description, body, path or Path(f"/skills/{name}/SKILL.md"), Tier.USER,
                 tools=tools, is_directory=is_directory)


def test_render_placeholders():
    s = skill(body="目录 $SKILL_DIR；参数：$ARGUMENTS；再一次 $ARGUMENTS")
    out = render_body(s, "  只提交文档 ")
    assert out == f"目录 {Path('/skills/a')}；参数：只提交文档；再一次 只提交文档"
    assert render_body(s, "") == f"目录 {Path('/skills/a')}；参数：；再一次 "


def test_render_appends_user_input_without_placeholder():
    s = skill(body="按步骤做。")
    assert render_body(s, "") == "按步骤做。"
    assert render_body(s, "fix bug") == "按步骤做。\n\n## 用户输入\n\nfix bug"


def test_catalog_section():
    assert catalog_section([]) == ""
    text = catalog_section([skill("commit", body="SECRET", description="提交"),
                            skill("test", description="测试")])
    assert text.startswith("# 可用 Skill\n")
    assert "load_skill" in text and "/名字" in text
    assert text.endswith("- commit：提交\n- test：测试")
    assert "SECRET" not in text


def test_active_section():
    assert active_section([]) == ""
    single = active_entry(skill("one", body="第一份 $ARGUMENTS"), "参数")
    pack = active_entry(skill("two", body="第二份", is_directory=True,
                              path=Path(__file__).parent / "fixtures" / "SKILL.md"))
    text = active_section([single, pack])
    assert text.startswith("# 已激活的 Skill\n")
    assert text.index("## Skill：one") < text.index("## Skill：two")
    assert "第一份 参数" in text and "第二份" in text
    assert f"（目录：{Path(__file__).parent / 'fixtures'}" in text  # directory Skills only
    assert "目录" not in text.split("## Skill：one")[1].split("## Skill：two")[0]


def test_active_section_lists_resources():
    entry = ActiveSkill("pack", "body", None, Path("/p"), ("checklist.md", "t.md"))
    text = active_section([entry])
    assert "附带文件：checklist.md、t.md" in text
    assert 'load_skill(name="pack", file="…")' in text


def test_active_skills_order_replace_and_union():
    active = ActiveSkills()
    assert not active and active.allowed_tools() is None
    active.activate(ActiveSkill("a", "v1", ("bash",)))
    active.activate(ActiveSkill("b", "b", ("read_file", "bash")))
    assert active.allowed_tools() == {"bash", "read_file"}
    active.activate(ActiveSkill("a", "v2", ("grep",)))
    assert active.names() == ["a", "b"] and active.entries()[0].text == "v2"
    assert active.allowed_tools() == {"grep", "read_file", "bash"}
    active.activate(ActiveSkill("c", "c", None))  # needs every tool
    assert active.allowed_tools() is None
    active.clear()
    assert len(active) == 0 and active.names() == []
    active.activate(ActiveSkill("empty", "x", ()))
    assert active.allowed_tools() == frozenset()


def history(turns):
    out = []
    for i in range(turns):
        out += [ChatMessage("user", f"q{i}"),
                ChatMessage("assistant", "", tool_calls=(ToolCall(f"c{i}", "glob", "{}"),)),
                ChatMessage("tool", "r", tool_call_id=f"c{i}"),
                ChatMessage("assistant", f"a{i}")]
    return out


def test_fork_history():
    h = history(5)
    assert fork_history(h, ForkContext.NONE) == []
    full = fork_history(h, ForkContext.FULL)
    assert full == h and full is not h
    recent = fork_history(h, ForkContext.RECENT)
    assert recent[0] == ChatMessage("user", "q2") and len(recent) == RECENT_TURNS * 4
    assert fork_history(history(2), ForkContext.RECENT) == history(2)
    assert fork_history([], ForkContext.RECENT) == []
    tail_only = [ChatMessage("assistant", "x")]
    assert fork_history(tail_only, ForkContext.RECENT) == []


def test_fork_request():
    assert fork_request("review", "") == "（已在独立对话中执行 Skill「review」）"
    expected = "（已在独立对话中执行 Skill「test」：tests/a.py）"
    assert fork_request("test", " tests/a.py ") == expected

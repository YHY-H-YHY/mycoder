from datetime import date
from pathlib import Path

from mycoder.prompt import FIXED_MODULES, Module, assemble, build_system_prompt, optional_modules


def first_line(module: Module) -> str:
    return module.content.strip().splitlines()[0][:20]


def test_fixed_modules_in_priority_order():
    names = [m.name for m in FIXED_MODULES]
    assert names == ["身份", "系统约束", "任务模式", "动作执行", "工具使用", "语气风格", "文本输出"]
    text = build_system_prompt()
    positions = [text.index(first_line(m)) for m in FIXED_MODULES]
    assert positions == sorted(positions)


def test_modules_separated_by_one_blank_line():
    text = build_system_prompt()
    assert text == "\n\n".join(m.content.strip() for m in FIXED_MODULES)
    assert "\n\n\n" not in text
    assert text == text.strip()


def test_assemble_sorts_by_priority_and_keeps_ties_in_order():
    mods = [Module("c", 30, "C"), Module("a", 10, "A"), Module("b1", 20, "B1"),
            Module("b2", 20, "B2")]
    assert assemble(mods) == "A\n\nB1\n\nB2\n\nC"


def test_blank_optional_slots_are_skipped():
    text = build_system_prompt()
    assert text == assemble(FIXED_MODULES)
    assert assemble([Module("x", 1, "X"), Module("empty", 2, "  \n "), Module("y", 3, "Y")]) \
        == "X\n\nY"


def test_filled_optional_slot_comes_after_fixed_modules():
    text = assemble([*FIXED_MODULES, *optional_modules(custom="自定义X", memory="记忆Y")])
    assert text.index("自定义X") > text.index(first_line(FIXED_MODULES[-1]))
    assert text.index("记忆Y") > text.index("自定义X")
    assert "\n\n\n" not in text


def test_instructions_and_memory_parameters():
    text = build_system_prompt(instructions="指令X", memory="记忆Y")
    assert text.index(first_line(FIXED_MODULES[-1])) < text.index("指令X") < text.index("记忆Y")
    assert build_system_prompt(instructions="", memory="") == build_system_prompt()
    assert "记忆Y" not in build_system_prompt(instructions="指令X")
    assert "指令X" not in build_system_prompt(memory="记忆Y")


def test_mounting_a_new_module_needs_no_assembler_change():
    text = build_system_prompt([Module("测试", 55, "插入的模块")])
    tool_use = next(m for m in FIXED_MODULES if m.name == "工具使用")
    tone = next(m for m in FIXED_MODULES if m.name == "语气风格")
    assert text.index(first_line(tool_use)) < text.index("插入的模块") < text.index(
        first_line(tone))


def test_stable_prompt_is_deterministic_and_has_no_volatile_content():
    a, b = build_system_prompt(), build_system_prompt()
    assert a == b
    for volatile in (date.today().isoformat(), str(Path.cwd()), "分支", "计划模式", "deepseek"):
        assert volatile not in a


def test_keeps_every_ch04_convention():
    text = build_system_prompt()
    for phrase in ("用户提问时所用的语言", "Markdown", "代码块标注语言", "不确定时直接说明",
                   "不要凭空猜测", "直到任务完成", "不要只描述打算做什么而不去做",
                   "read_file", "edit_file", "有几处就分几次调用",
                   "write_file 只用于新建文件或用户明确要求整体重写", "逐字复制", "行号前缀",
                   "足够唯一", "简洁"):
        assert phrase in text, phrase


def test_key_rules_reinforced_and_reminder_explained():
    text = build_system_prompt()
    assert "优先用这些专用工具" in text
    assert "必须先用 read_file" in text
    assert "<system-reminder>" in text
    assert "不是用户说的话" in text

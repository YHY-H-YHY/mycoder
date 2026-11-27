"""ch12 F5-F8 / F12-F15: loading and validating hooks.yaml."""

import subprocess
import sys
import textwrap

import pytest

from mycoder.hook import (
    Combine,
    Event,
    HttpAction,
    PromptAction,
    ShellAction,
    SubagentAction,
    evaluate,
    field_text,
    hook_paths,
    load_hooks,
    parse_duration,
    payload_json,
)


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(text), encoding="utf-8")
    return path


@pytest.fixture
def dirs(tmp_path):
    root, home = tmp_path / "proj", tmp_path / "home"
    root.mkdir()
    home.mkdir()
    return root, home


def project(root):
    return root / ".mycoder" / "hooks.yaml"


GOOD = """\
hooks:
  - name: block-write
    event: PreToolUse
    if:
      all_of:
        - field: tool_name
          match: { type: exact, value: write_file }
        - field: tool_input.path
          match: { type: glob, value: "**/*.py" }
    action:
      type: shell
      command: "exit 2"
    timeout: 5s
  - name: zh
    event: SessionStart
    only_once: true
    action: { type: prompt, text: 用 zh-CN 回复 }
  - name: notify
    event: Stop
    async: true
    action:
      type: http
      url: http://127.0.0.1:9/done
      method: put
      headers: { X-Token: abc }
      body: '{{"e": "{event}", "p": "{tool_input[path]}"}}'
  - name: later
    event: Notification
    if:
      any_of:
        - field: kind
          match: { type: not, inner: { type: regex, value: "^app" } }
    action: { type: subagent, agent_name: foo, prompt: test }
"""


def test_good_file(dirs):
    root, home = dirs
    write(project(root), GOOD)
    engine, warnings = load_hooks(root, home)
    assert warnings == []
    assert [r.name for r in engine.rules] == ["block-write", "zh", "notify", "later"]
    assert engine.sources == (project(root),)
    block, zh, notify, later = engine.rules
    assert block.event is Event.PRE_TOOL_USE and isinstance(block.action, ShellAction)
    assert block.timeout == 5.0 and block.condition.combine is Combine.ALL_OF
    assert zh.only_once and isinstance(zh.action, PromptAction) and zh.timeout == 30.0
    assert notify.is_async and isinstance(notify.action, HttpAction)
    assert notify.action.method == "PUT" and notify.action.headers == (("X-Token", "abc"),)
    assert isinstance(later.action, SubagentAction) and later.condition.combine is Combine.ANY_OF
    assert block.flags == [] and zh.flags == ["[once]"] and notify.flags == ["[async]"]
    assert engine.has(Event.STOP) and not engine.has(Event.SESSION_END)


def test_missing_and_empty_files(dirs):
    root, home = dirs
    engine, warnings = load_hooks(root, home)
    assert warnings == [] and engine.rules == () and engine.sources == () and not engine
    write(project(root), "")
    write(home / "hooks.yaml", "hooks:\n")
    engine, warnings = load_hooks(root, home)
    assert warnings == [] and engine.sources == (project(root), home / "hooks.yaml")


def test_merge_order_and_duplicates(dirs):
    root, home = dirs
    write(project(root), """\
    hooks:
      - {name: a, event: Stop, action: {type: prompt, text: p1}}
      - {name: a, event: Stop, action: {type: prompt, text: p2}}
    """)
    write(home / "hooks.yaml", """\
    hooks:
      - {name: u, event: Stop, action: {type: prompt, text: u}}
      - {name: a, event: Stop, action: {type: prompt, text: u2}}
    """)
    engine, warnings = load_hooks(root, home)
    assert [(r.name, r.action.text) for r in engine.rules] == [("a", "p1"), ("u", "u")]
    assert len(warnings) == 2 and all("名字重复" in w for w in warnings)
    assert str(project(root)) in warnings[1]  # the user file's copy names the first file


@pytest.mark.parametrize(("entry", "needle"), [
    ("- 3", "条目必须是映射"),
    ("- {event: Stop, action: {type: prompt, text: x}}", "缺少 name"),
    ("- {name: 'a b', event: Stop, action: {type: prompt, text: x}}", "name 只能"),
    ("- {name: x, event: Stop, action: {type: prompt, text: x}, color: red}", "未知字段 color"),
    ("- {name: x, event: UnknownEvent, action: {type: prompt, text: x}}",
     '未知事件 "UnknownEvent"'),
    ("- {name: x, event: Stop}", "缺少 action"),
    ("- {name: x, event: Stop, action: {type: email}}", "action.type"),
    ("- {name: x, event: Stop, action: {type: shell}}", "action.command"),
    ("- {name: x, event: Stop, action: {type: shell, command: a, text: b}}", "不接受字段 text"),
    ("- {name: x, event: Stop, action: {type: subagent, agent_name: a}}", "action.prompt"),
    ("- {name: x, event: Stop, action: {type: http, url: 'ftp://a'}}", "http://"),
    ("- {name: x, event: Stop, action: {type: http, url: 'http://a', method: BREW}}",
     "action.method"),
    ("- {name: x, event: Stop, action: {type: http, url: 'http://a', headers: {a: 1}}}",
     "action.headers"),
    ("- {name: x, event: Stop, action: {type: http, url: 'http://a', body: '{p.__class__}'}}",
     "只支持"),
    ("- {name: x, event: Stop, action: {type: http, url: 'http://a', body: '{}'}}", "位置参数"),
    ("- {name: x, event: Stop, action: {type: http, url: 'http://a', body: '{a!r}'}}", "只支持"),
    ("- {name: x, event: Stop, action: {type: prompt, text: x}, if: {all_of: [], any_of: []}}",
     "all_of 或 any_of 中的一个"),
    ("- {name: x, event: Stop, action: {type: prompt, text: x}, if: {none_of: []}}",
     "all_of 或 any_of 中的一个"),
    ("- {name: x, event: Stop, action: {type: prompt, text: x}, if: {all_of: []}}", "非空列表"),
    ("- {name: x, event: Stop, action: {type: prompt, text: x}, if: {all_of: [{field: a}]}}",
     "恰好包含 field 和 match"),
    ("- {name: x, event: Stop, action: {type: prompt, text: x},"
     " if: {all_of: [{field: a, match: {type: fuzzy, value: b}}]}}", "match.type"),
    ("- {name: x, event: Stop, action: {type: prompt, text: x},"
     " if: {all_of: [{field: a, match: {type: not}}]}}", "缺少 inner"),
    ("- {name: x, event: Stop, action: {type: prompt, text: x},"
     " if: {all_of: [{field: a, match: {type: regex, value: '('}}]}}", "正则错误"),
    ("- {name: x, event: Stop, action: {type: prompt, text: x},"
     " if: {all_of: [{field: a, match: {type: all_of, value: b}}]}}", "match.type"),
    ("- {name: x, event: PreToolUse, async: true, action: {type: shell, command: a}}",
     "不允许 async"),
    ("- {name: x, event: UserPromptSubmit, async: true, action: {type: prompt, text: a}}",
     "不允许 async"),
    ("- {name: x, event: Stop, only_once: yes please, action: {type: prompt, text: a}}",
     "only_once 必须"),
    ("- {name: x, event: Stop, timeout: soon, action: {type: prompt, text: a}}", "timeout 格式"),
    ("- {name: x, event: Stop, timeout: 11m, action: {type: prompt, text: a}}", "超出范围"),
])
def test_entry_errors(dirs, entry, needle):
    root, home = dirs
    write(project(root), "hooks:\n  " + entry + "\n  - {name: ok, event: Stop,"
                         " action: {type: prompt, text: fine}}\n")
    engine, warnings = load_hooks(root, home)
    assert [r.name for r in engine.rules] == ["ok"]  # only the broken entry is skipped
    assert len(warnings) == 1 and needle in warnings[0], warnings
    assert str(project(root)) in warnings[0] and warnings[0].endswith("已跳过")


@pytest.mark.parametrize(("text", "needle"), [
    ("hooks: [\n", "YAML 格式错误"),
    ("- a\n", "顶层必须只有 hooks"),
    ("hooks: []\nother: 1\n", "顶层必须只有 hooks"),
    ("hooks: {a: 1}\n", "必须是列表"),
])
def test_file_errors(dirs, text, needle):
    root, home = dirs
    write(project(root), text)
    write(home / "hooks.yaml", "hooks:\n  - {name: u, event: Stop, action: {type: prompt,"
                               " text: u}}\n")
    engine, warnings = load_hooks(root, home)
    assert [r.name for r in engine.rules] == ["u"]
    assert engine.sources == (home / "hooks.yaml",)
    assert len(warnings) == 1 and needle in warnings[0]


def test_warning_names_hook(dirs):
    root, home = dirs
    write(project(root), "hooks:\n  - {name: bad-async, event: PreToolUse, async: true,"
                         " action: {type: shell, command: x}}\n  - {event: Stop}\n")
    _, warnings = load_hooks(root, home)
    assert 'Hook "bad-async"' in warnings[0] and "第 2 条" in warnings[1]


@pytest.mark.parametrize(("value", "seconds"), [
    ("500ms", 0.5), ("30s", 30), ("5m", 300), (2, 2.0), (1.5, 1.5), ("10", 10), ("0.1s", 0.1)])
def test_parse_duration(value, seconds):
    assert parse_duration(value) == pytest.approx(seconds)


@pytest.mark.parametrize("value", ["", "1h", "fast", True, [1], 0, "50ms", "601s"])
def test_parse_duration_errors(value):
    with pytest.raises(ValueError):
        parse_duration(value)


def test_hook_paths(tmp_path):
    assert hook_paths(tmp_path / "p", tmp_path / "h") == [
        tmp_path / "p" / ".mycoder" / "hooks.yaml", tmp_path / "h" / "hooks.yaml"]


# ---- field access and conditions (F14) ----

PAYLOAD = {"event": "PostToolUse", "tool_name": "write_file", "is_error": False,
           "tool_input": {"path": "D:\\proj\\src\\a.py", "n": 3, "opts": {"b": 1, "a": [1]}}}


def test_field_text():
    assert field_text(PAYLOAD, "tool_name") == "write_file"
    assert field_text(PAYLOAD, "is_error") == "false"
    assert field_text(PAYLOAD, "tool_input.n") == "3"
    assert field_text(PAYLOAD, "tool_input.opts") == '{"a":[1],"b":1}'
    assert field_text(PAYLOAD, "tool_input.missing") == ""
    assert field_text(PAYLOAD, "tool_name.deeper") == ""
    assert field_text({"x": None}, "x") == ""


def test_conditions(dirs):
    root, home = dirs
    write(project(root), """\
    hooks:
      - name: fmt
        event: PostToolUse
        if:
          all_of:
            - {field: tool_name, match: {type: exact, value: write_file}}
            - {field: tool_input.path, match: {type: glob, value: "**/*.py"}}
            - {field: is_error, match: {type: exact, value: false}}
        action: {type: prompt, text: x}
      - name: either
        event: PostToolUse
        if:
          any_of:
            - {field: tool_name, match: {type: exact, value: bash}}
            - {field: missing, match: {type: exact, value: ""}}
        action: {type: prompt, text: x}
    """)
    engine, warnings = load_hooks(root, home)
    assert warnings == []
    fmt, either = engine.rules
    assert evaluate(fmt.condition, PAYLOAD)
    assert not evaluate(fmt.condition, {**PAYLOAD, "is_error": True})
    assert not evaluate(fmt.condition, {**PAYLOAD, "tool_input": {"path": "a.txt"}})
    assert evaluate(either.condition, PAYLOAD)  # the missing field is ""
    assert evaluate(None, PAYLOAD)


def test_payload_json_is_stable():
    text = payload_json({"b": 1, "a": "中文", "c": {"z": 1, "y": True}})
    assert text == '{"a":"中文","b":1,"c":{"y":true,"z":1}}'


def test_hook_package_does_not_import_textual():
    code = "import sys, mycoder.hook; print('textual' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert out.stdout.strip() == "False"

"""ch11 in the agent loop: catalog, pinning, narrowing, blocking and fork Skills."""

import pytest

from mycoder.agent import StopReason, TextChunk, ToolFinished, TurnEnded
from mycoder.agent.loop import Agent, Mode
from mycoder.context.compact import SUMMARY_SYSTEM, Trigger
from mycoder.context.session import SessionRuntime
from mycoder.conversation import Conversation
from mycoder.prompt import build_system_prompt
from mycoder.providers.base import ChatMessage, SystemPrompt, TextDelta, UsageEvent
from mycoder.providers.errors import ServerError
from mycoder.skills import (
    FORK_SUFFIX,
    Catalog,
    SkillRoots,
    catalog_section,
    fork_request,
    render_body,
)
from mycoder.tools import ToolContext, default_registry
from tests.conftest import HANG, FakeProvider, FakeTool, calls_event, engine_for, provider_cfg
from tests.conftest import run_events as _run_events
from tests.test_loop_context import SUMMARY_REPLY, long_history
from tests.test_skills_render import history as turns

ENV = "环境信息"


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def skill_file(name, body, tools=None, mode="inline", context="none", directory=False):
    head = ["---", f"name: {name}", f"description: {name} 的说明", f"mode: {mode}",
            f"context: {context}"]
    if tools is not None:
        head.append(f"tools: [{', '.join(tools)}]")
    return "\n".join([*head, "---", body]), directory


@pytest.fixture
def catalog(tmp_path):
    root = tmp_path / "skills"
    write(root / "reader.md", skill_file("reader", "READER-SOP $ARGUMENTS", ["read_file"])[0])
    write(root / "shell.md", skill_file("shell", "SHELL-SOP", ["bash"])[0])
    write(root / "free.md", skill_file("free", "FREE-SOP")[0])
    write(root / "forker" / "SKILL.md",
          skill_file("forker", "FORK-SOP $ARGUMENTS", ["read_file"], "fork")[0])
    write(root / "forker" / "notes.md", "n")
    write(root / "recent.md", skill_file("recent", "RECENT-SOP", ["read_file"], "fork",
                                         "recent")[0])
    write(root / "full.md", skill_file("full", "FULL-SOP", None, "fork", "full")[0])
    empty = tmp_path / "empty"
    empty.mkdir()
    c = Catalog(SkillRoots(root, tmp_path / "user", empty))
    assert c.load() == []
    return c


def make(tmp_path, catalog=None, script=None, script_fn=None, history=(), registry=None):
    (tmp_path / "a.txt").write_text("hello\n", encoding="utf-8")
    provider = FakeProvider(provider_cfg(), script=script or [], script_fn=script_fn)
    text = catalog_section(catalog.skills()) if catalog is not None else ""
    agent = Agent(provider, registry or default_registry(), ToolContext(tmp_path),
                  system=SystemPrompt(build_system_prompt(skills=text), ENV),
                  permissions=engine_for(tmp_path), conversation=Conversation(history),
                  runtime=SessionRuntime(tmp_path), catalog=catalog, skills_text=text)
    return agent, provider


async def run_events(turn):
    return await _run_events(turn)  # no approvals expected


def requests_env(provider):
    return [r[0].environment for r in provider.requests]


# ---- catalog in the stable prompt (F7) ----

def test_catalog_only_names(tmp_path, catalog):
    agent, _ = make(tmp_path, catalog)
    stable = agent.system.stable
    assert "# 可用 Skill" in stable and "- reader：reader 的说明" in stable
    assert "READER-SOP" not in stable and "FORK-SOP" not in stable
    assert build_system_prompt(skills="") == build_system_prompt()  # no Skills: as ch10
    agent.set_skill_catalog("")
    assert agent.system.stable == build_system_prompt()


def test_load_skill_registered_once(tmp_path, catalog):
    registry = default_registry()
    make(tmp_path, catalog, registry=registry)
    make(tmp_path, catalog, registry=registry)
    assert registry.names().count("load_skill") == 1
    agent, _ = make(tmp_path)
    assert "load_skill" not in agent.registry.names()


# ---- load_skill, pinning and narrowing (F8/F9/F15) ----

async def test_load_skill_pins_and_narrows(tmp_path, catalog):
    script = {0: [calls_event(("l1", "load_skill", '{"name": "reader"}'))],
              1: [TextDelta("好")]}
    agent, provider = make(tmp_path, catalog, script_fn=lambda i: script.get(i, []))
    events = await run_events(agent.start_turn("帮我读文件"))
    assert events[-1].reason is StopReason.COMPLETED
    env0, env1 = requests_env(provider)
    assert env0 == ENV
    assert env1.startswith(ENV + "\n\n# 已激活的 Skill") and "READER-SOP" in env1
    tool_msg = agent.history[2]
    assert tool_msg.role == "tool" and "READER-SOP" not in tool_msg.content
    assert "已激活 Skill「reader」" in tool_msg.content
    assert "load_skill" in provider.tool_names[0] and len(provider.tool_names[0]) == 7
    assert provider.tool_names[1] == ["read_file", "load_skill"]
    # Not part of the history: a later turn still carries it.
    await run_events(agent.start_turn("再来"))
    assert "READER-SOP" in requests_env(provider)[-1]


async def test_load_skill_fork_skill_only_pins(tmp_path, catalog):
    script = {0: [calls_event(("l1", "load_skill", '{"name": "forker"}'))], 1: [TextDelta("ok")]}
    agent, provider = make(tmp_path, catalog, script_fn=lambda i: script.get(i, []))
    await run_events(agent.start_turn("审查一下"))
    assert len(provider.requests) == 2  # no sub-conversation
    assert "FORK-SOP" in requests_env(provider)[1]
    assert "附带文件：notes.md" in requests_env(provider)[1]


async def test_order_replace_and_unrestricted(tmp_path, catalog):
    agent, provider = make(tmp_path, catalog, script=[TextDelta("ok")])
    agent.activate_skill(catalog.get("reader"), "v1")
    agent.activate_skill(catalog.get("shell"))
    agent.activate_skill(catalog.get("reader"), "v2")
    await run_events(agent.start_turn("x"))
    env = requests_env(provider)[0]
    assert env.index("## Skill：reader") < env.index("## Skill：shell")
    assert "READER-SOP v2" in env and "READER-SOP v1" not in env
    assert provider.tool_names[0] == ["read_file", "bash", "load_skill"]
    agent.activate_skill(catalog.get("free"))
    await run_events(agent.start_turn("y"))
    assert len(provider.tool_names[1]) == 7  # an unrestricted Skill: no narrowing


async def test_plan_mode_keeps_load_skill(tmp_path, catalog):
    agent, provider = make(tmp_path, catalog, script=[TextDelta("ok")])
    agent.activate_skill(catalog.get("shell"))
    await run_events(agent.start_turn("x", Mode.PLAN))
    assert provider.tool_names[0] == ["load_skill"]


async def test_blocked_tool_is_not_run(tmp_path, catalog):
    registry = default_registry()
    probe = FakeTool.make("probe", read_only=True)
    registry.register(probe)
    script = {0: [calls_event(("p1", "probe", "{}"))], 1: [TextDelta("ok")]}
    agent, provider = make(tmp_path, catalog, script_fn=lambda i: script.get(i, []),
                           registry=registry)
    agent.activate_skill(catalog.get("reader"))
    events = await run_events(agent.start_turn("x"))
    assert probe.calls == []
    finished = [e for e in events if isinstance(e, ToolFinished)]
    assert finished[0].result.is_error and "未开放工具 probe" in finished[0].result.content
    assert "未开放工具 probe" in agent.history[2].content


async def test_compaction_keeps_active_skills(tmp_path, catalog):
    def script_fn(i):
        return SUMMARY_REPLY if i == 0 else [TextDelta("ok")]

    agent, provider = make(tmp_path, catalog, script_fn=script_fn, history=long_history())
    agent.activate_skill(catalog.get("reader"))
    await run_events(agent.start_compact(Mode.DEFAULT, Trigger.MANUAL))
    assert provider.requests[0][0].stable == SUMMARY_SYSTEM
    await run_events(agent.start_turn("继续"))
    assert "READER-SOP" in requests_env(provider)[-1]


async def test_new_session_clears(tmp_path, catalog):
    agent, provider = make(tmp_path, catalog, script=[TextDelta("ok")])
    agent.activate_skill(catalog.get("reader"))
    agent.switch_session(Conversation(), SessionRuntime(tmp_path))
    await run_events(agent.start_turn("x"))
    assert requests_env(provider)[0] == ENV and len(provider.tool_names[0]) == 7
    assert agent.allowed_tools() is None


# ---- fork (F12/F13) ----

async def test_fork_none(tmp_path, catalog):
    agent, provider = make(tmp_path, catalog, script=[TextDelta("结果摘要"), UsageEvent(9, 3)],
                           history=turns(2))
    before = list(agent.history)
    events = await run_events(agent.start_fork(catalog.get("forker"), "参数"))
    assert events[-1].reason is StopReason.COMPLETED
    assert any(isinstance(e, TextChunk) for e in events)
    sent = provider.requests[0][1]
    assert len(sent) == 1 and sent[0].role == "user"
    assert sent[0].content == render_body(catalog.get("forker"), "参数") + FORK_SUFFIX
    assert "FORK-SOP 参数" in sent[0].content
    assert provider.tool_names[0] == ["read_file", "load_skill"]
    assert agent.history == [*before, ChatMessage("user", fork_request("forker", "参数")),
                             ChatMessage("assistant", "结果摘要")]
    assert agent.runtime.active_skills.names() == []  # the main session pins nothing


@pytest.mark.parametrize(("name", "expected"), [("recent", 12), ("full", 20)])
async def test_fork_context(tmp_path, catalog, name, expected):
    agent, provider = make(tmp_path, catalog, script=[TextDelta("ok")], history=turns(5))
    await run_events(agent.start_fork(catalog.get(name)))
    sent = provider.requests[0][1]
    assert len(sent) == expected + 1 and sent[0].role == "user"
    assert sent[:-1] == turns(5)[-expected:]
    if name == "full":
        assert len(provider.tool_names[0]) == 7  # no whitelist: every tool


async def test_fork_with_tools_keeps_main_history_clean(tmp_path, catalog):
    lengths = []
    agent, provider = make(tmp_path, catalog, history=turns(1))
    script = {0: [calls_event(("r1", "read_file", '{"path": "a.txt"}'))],
              1: [lambda: lengths.append(len(agent.history)), TextDelta("读完了")]}
    provider.script_fn = lambda i: script.get(i, [])
    events = await run_events(agent.start_fork(catalog.get("forker")))
    assert any(isinstance(e, ToolFinished) and not e.result.is_error for e in events)
    assert lengths == [4]  # N3: unchanged while the fork runs
    assert len(agent.history) == 6 and agent.history[-1].content == "读完了"
    assert all(not m.tool_calls for m in agent.history[4:])


async def test_fork_error(tmp_path, catalog):
    agent, _ = make(tmp_path, catalog, script=[ServerError("HTTP 500：down", 500)])
    events = await run_events(agent.start_fork(catalog.get("forker")))
    assert events[-1].reason is StopReason.ERROR
    assert agent.history[-1].content == "（Skill「forker」未完成：请求出错）"
    assert agent.history[-2].role == "user"


async def test_fork_empty_reply(tmp_path, catalog):
    agent, _ = make(tmp_path, catalog, script=[TextDelta("  ")])
    await run_events(agent.start_fork(catalog.get("forker")))
    assert agent.history[-1].content == "（Skill「forker」未完成：子对话没有输出）"


async def test_fork_cancel(tmp_path, catalog):
    import asyncio

    agent, provider = make(tmp_path, catalog, script=[HANG])
    turn = agent.start_fork(catalog.get("forker"))
    for _ in range(50):
        await asyncio.sleep(0)
        if provider.requests:
            break
    turn.cancel()
    events = await run_events(turn)
    assert isinstance(events[-1], TurnEnded) and events[-1].reason is StopReason.CANCELLED
    assert [m.role for m in agent.history] == ["user", "assistant"]
    assert agent.history[-1].content == "（Skill「forker」未完成：用户已取消）"


async def test_fork_uses_given_provider(tmp_path, catalog):
    agent, main = make(tmp_path, catalog, script=[TextDelta("main")])
    other = FakeProvider(provider_cfg("other", model="other-model"), script=[TextDelta("其它")])
    await run_events(agent.start_fork(catalog.get("forker"), provider=other))
    assert main.requests == [] and len(other.requests) == 1
    assert agent.history[-1].content == "其它"

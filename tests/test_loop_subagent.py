"""ch13 in the agent loop: run_to_completion, notifications, guard, dontAsk, labels."""

import asyncio

import pytest

from mycoder.agent import ApprovalRequested
from mycoder.agent.loop import Agent
from mycoder.agent.subagent import MaxTurnsReached, SubAgentFailed, child_registry
from mycoder.context.session import SessionRuntime
from mycoder.conversation import Conversation
from mycoder.permission import Choice, Mode
from mycoder.providers.base import ChatMessage, SystemPrompt, TextDelta
from mycoder.providers.errors import ServerError
from mycoder.tools import ToolContext, default_registry
from tests.conftest import HANG, FakeProvider, calls_event, engine_for, provider_cfg, run_events


def make(tmp_path, script_fn, **kwargs):
    (tmp_path / "a.txt").write_text("hello\n", encoding="utf-8")
    provider = FakeProvider(provider_cfg(), script_fn=script_fn)
    agent = Agent(provider, kwargs.pop("registry", default_registry()), ToolContext(tmp_path),
                  system=SystemPrompt("S", "E"), permissions=engine_for(tmp_path),
                  conversation=Conversation(), runtime=SessionRuntime(tmp_path), **kwargs)
    return agent, provider


async def test_run_to_completion_text(tmp_path):
    agent, provider = make(tmp_path, lambda i: [TextDelta("ok")])
    assert await agent.run_to_completion("hi") == "ok"
    assert [m.role for m in agent.history] == ["user", "assistant"]


async def test_run_to_completion_tools(tmp_path):
    script = {0: [calls_event(("r1", "read_file", '{"path": "a.txt"}'))], 1: [TextDelta("读完")]}
    agent, _ = make(tmp_path, lambda i: script.get(i, []))
    events = []
    assert await agent.run_to_completion("read", emit=events.append) == "读完"
    assert any(type(e).__name__ == "ToolStarted" for e in events)
    assert not any(type(e).__name__ == "TurnEnded" for e in events)  # swallowed


async def test_max_turns(tmp_path):
    def script(i):
        return [TextDelta(f"第{i}轮"), calls_event((f"r{i}", "read_file", '{"path": "a.txt"}'))]

    agent, provider = make(tmp_path, script, max_turns=3)
    with pytest.raises(MaxTurnsReached) as info:
        await agent.run_to_completion("loop")
    assert len(provider.requests) == 3 and info.value.turns == 3
    assert info.value.text == "第2轮"


async def test_error_raises(tmp_path):
    agent, _ = make(tmp_path, lambda i: [ServerError("HTTP 500：down", 500)])
    with pytest.raises(SubAgentFailed, match="500"):
        await agent.run_to_completion("x")


async def test_cancel_raises(tmp_path):
    agent, provider = make(tmp_path, lambda i: [HANG])
    task = asyncio.create_task(agent.run_to_completion("x"))
    for _ in range(50):
        await asyncio.sleep(0)
        if provider.requests:
            break
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_no_emit_denies_approvals(tmp_path):
    script = {0: [calls_event(("b1", "bash", '{"command": "echo x"}'))], 1: [TextDelta("done")]}
    agent, provider = make(tmp_path, lambda i: script.get(i, []), label="w")
    assert await agent.run_to_completion("x") == "done"
    tool = [m for m in provider.requests[1][1] if m.role == "tool"][0]
    assert "用户拒绝" in tool.content


async def test_label_and_dont_ask(tmp_path):
    script = {0: [calls_event(("b1", "bash", '{"command": "echo x"}'))], 1: [TextDelta("done")]}
    agent, _ = make(tmp_path, lambda i: script.get(i, []), label="helper")
    seen = []

    def emit(event):
        if isinstance(event, ApprovalRequested):
            seen.append(event.display_name)
            event.future.set_result(Choice.ALLOW_ONCE)

    await agent.run_to_completion("x", emit=emit)
    assert seen == ["[来自 SubAgent helper] Bash"]
    quiet, _ = make(tmp_path, lambda i: script.get(i, []), label="q", dont_ask=True)
    assert await quiet.run_to_completion("x", emit=lambda e: seen.append(e)) == "done"
    assert not any(isinstance(e, ApprovalRequested) for e in seen[1:])
    # dontAsk never overrides an explicit ask rule (only the mode fallback)
    assert quiet.dont_ask and quiet.is_subagent


async def test_main_agent_approval_unlabelled(tmp_path):
    script = {0: [calls_event(("b1", "bash", '{"command": "echo x"}'))], 1: [TextDelta("done")]}
    agent, _ = make(tmp_path, lambda i: script.get(i, []))
    names = []
    await run_events(agent.start_turn("x"),
                     answer=lambda ev: names.append(ev.display_name) or Choice.ALLOW_ONCE)
    assert names == ["Bash"] and not agent.is_subagent


async def test_tool_guard(tmp_path):
    script = {0: [calls_event(("b1", "bash", '{"command": "echo x"}'),
                              ("r1", "read_file", '{"path": "a.txt"}'))], 1: [TextDelta("ok")]}
    agent, provider = make(tmp_path, lambda i: script.get(i, []), label="g",
                           tool_guard=frozenset({"read_file"}))
    await agent.run_to_completion("x")
    assert "bash" in provider.tool_names[0]  # still offered (cache identity)
    results = [m.content for m in provider.requests[1][1] if m.role == "tool"]
    assert "子 Agent 不能使用工具 bash" in results[0] and "hello" in results[1]


async def test_notifications_injected_once(tmp_path):
    agent, provider = make(tmp_path, lambda i: [TextDelta("ok")])
    agent.runtime.notifications.append("<task-notification>\nTask t: completed\n"
                                       "</task-notification>")
    await run_events(agent.start_turn("a"))
    await run_events(agent.start_turn("b", Mode.PLAN))
    assert "<task-notification>" in provider.reminders[0]
    assert "<task-notification>" not in provider.reminders[1]
    assert all("task-notification" not in m.content for m in agent.history)
    assert agent.runtime.notifications == []


async def test_fork_prefix_includes_inflight(tmp_path):
    seen = []
    agent, _ = make(tmp_path, lambda i: [])

    async def capture():
        seen.append(agent.fork_prefix())

    agent.conversation.commit([ChatMessage("user", "old"), ChatMessage("assistant", "a")])
    agent._inflight = [ChatMessage("user", "now")]
    await capture()
    assert [m.content for m in seen[0]] == ["old", "a", "now"]


def test_child_registry_order(tmp_path):
    from mycoder.skills.tool import LOAD_SKILL

    registry = default_registry()
    names = ["grep", "read_file", LOAD_SKILL]
    child = child_registry(registry, names)
    assert child.names() == ["read_file", "grep"]


async def test_fork_skill_hides_subagent_tools(tmp_path):
    """C34: a fork Skill without a whitelist gets every tool except Agent and task tools."""
    from mycoder.agent.agent_tool import AgentTool
    from mycoder.skills import Catalog, SkillRoots, catalog_section
    from mycoder.task import TaskManager, task_tools
    from tests.subagent_support import catalog_for

    root = tmp_path / "skills"
    root.mkdir()
    (root / "full.md").write_text("---\nname: full\ndescription: d\nmode: fork\n---\nSOP",
                                  encoding="utf-8")
    empty = tmp_path / "empty"
    empty.mkdir()
    skills = Catalog(SkillRoots(root, empty, empty))
    skills.load()
    registry = default_registry()
    manager = TaskManager()
    registry.register(AgentTool(catalog_for(tmp_path), manager))
    for tool in task_tools(manager):
        registry.register(tool)
    provider = FakeProvider(provider_cfg(), script=[TextDelta("ok")])
    text = catalog_section(skills.skills())
    agent = Agent(provider, registry, ToolContext(tmp_path), system=SystemPrompt("S", "E"),
                  permissions=engine_for(tmp_path), conversation=Conversation(),
                  runtime=SessionRuntime(tmp_path), catalog=skills, skills_text=text)
    await run_events(agent.start_fork(skills.get("full")))
    names = provider.tool_names[0]
    assert names[-1] == "load_skill" and "read_file" in names
    assert not {"Agent", "TaskList", "TaskGet", "TaskStop", "SendMessage"} & set(names)


def test_build_child_isolation(tmp_path):
    agent, _ = make(tmp_path, lambda i: [])
    agent.runtime.hooks.fired.add("x")
    child = agent.build_child(registry=default_registry(), system=SystemPrompt("C"),
                              label="c", max_turns=4, dont_ask=True)
    assert child.runtime.session_id.startswith(agent.runtime.session_id + "/agent-")
    assert child.runtime.hooks.fired is agent.runtime.hooks.fired
    assert child.conversation is not agent.conversation and child.memory is None
    assert child.permissions is agent.permissions and child.provider is agent.provider
    assert (child.max_turns, child.label, child.dont_ask) == (4, "c", True)

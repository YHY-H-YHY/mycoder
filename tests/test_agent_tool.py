"""ch13: the Agent tool — defined roles, fork, background, nesting, permissions."""

import asyncio
import json

import pytest

from mycoder.agent import ApprovalRequested, StopReason, ToolFinished
from mycoder.agent.agent_tool import Foreground
from mycoder.agent.subagent import FORK_NESTED, SUB_NESTED
from mycoder.permission import Choice, Mode
from mycoder.providers.base import ChatMessage, TextDelta, UsageEvent
from mycoder.providers.errors import ServerError
from mycoder.subagent import FORK_BOILERPLATE, FORK_PLACEHOLDER, FORK_TAG
from mycoder.task import TaskStatus
from mycoder.tools import ToolContext
from tests.conftest import HANG, calls_event, run_events
from tests.subagent_support import (
    MAIN,
    RouteProvider,
    agent_call,
    catalog_for,
    make_main,
    tool_messages,
    wait_tasks,
)

EXPLORE_HEAD = "你是一个代码搜索专家"


def write_role(tmp_path, name, text):
    path = tmp_path / ".mycoder" / "agents" / f"{name}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def main_then(call, final="完成"):
    """Main agent: request 1 makes ``call``; the next one answers ``final``."""
    def main(req):
        return [calls_event(call)] if req.tool_results == 0 else [TextDelta(final)]
    return main


def route(main, child):
    return lambda req: main(req) if req.is_main else child(req)


def result_json(agent):
    return json.loads(tool_messages(agent)[0].content)


# ---- AC1/AC2: a defined role in the foreground ----

async def test_explore_foreground(tmp_path):
    agent, provider, manager = make_main(tmp_path, route(
        main_then(agent_call(prompt="找 a.txt", subagent_type="Explore")),
        lambda req: [TextDelta("子结果：a.txt 在根目录"), UsageEvent(5, 2)]))
    events = await run_events(agent.start_turn("帮我找"))
    assert events[-1].reason is StopReason.COMPLETED
    assert "Agent" in provider.tool_names[0] and "TaskList" in provider.tool_names[0]
    child = provider.where(lambda r: not r.is_main)
    assert len(child) == 1
    assert child[0].system.stable.startswith(EXPLORE_HEAD)
    assert child[0].system.environment == "环境信息"
    assert [m.content for m in child[0].messages] == ["找 a.txt"]
    assert "write_file" not in child[0].tools and "edit_file" not in child[0].tools
    assert "Agent" not in child[0].tools and "read_file" in child[0].tools
    assert [m.role for m in agent.history] == ["user", "assistant", "tool", "assistant"]
    assert agent.history[2].content == "子结果：a.txt 在根目录"
    finished = [e for e in events if isinstance(e, ToolFinished)]
    assert "子 Agent 完成" in finished[0].result.summary
    assert manager.list() == []  # foreground: never a background task


async def test_unknown_type(tmp_path):
    agent, provider, _ = make_main(tmp_path, route(
        main_then(agent_call(subagent_type="non-existent")), lambda req: []))
    await run_events(agent.start_turn("x"))
    content = tool_messages(agent)[0].content
    assert "未知 subagent_type：non-existent" in content and "Explore" in content
    assert provider.where(lambda r: not r.is_main) == []


@pytest.mark.parametrize("args", [{"prompt": " "}, {"description": ""}])
async def test_missing_arguments(tmp_path, args):
    agent, _, _ = make_main(tmp_path, route(main_then(agent_call(**args)), lambda req: []))
    await run_events(agent.start_turn("x"))
    assert "不能为空" in tool_messages(agent)[0].content


async def test_no_parent():
    from mycoder.agent.agent_tool import AgentTool
    from mycoder.task import TaskManager

    tool = AgentTool(catalog_for_none(), TaskManager())
    result = await tool.run({"prompt": "p", "description": "d"}, ToolContext(cwd=None))
    assert result.is_error and "只能在 Agent 循环中调用" in result.content


def catalog_for_none():
    from pathlib import Path

    from mycoder.subagent import AgentCatalog, AgentRoots

    c = AgentCatalog(AgentRoots(Path("/nonexistent/p"), Path("/nonexistent/u")))
    c.load()
    return c


def test_description_lists_roles(tmp_path):
    agent, _, _ = make_main(tmp_path, lambda req: [])
    spec = agent.registry.get("Agent").spec()
    assert "- Explore：" in spec.description and "- Plan：" in spec.description
    assert spec.parameters["required"] == ["prompt", "description"]


# ---- AC19: a project role ----

async def test_custom_role(tmp_path):
    write_role(tmp_path, "auditor", "---\nname: auditor\ndescription: 审计\n"
               "disallowedTools: [bash]\nmaxTurns: 2\npermissionMode: plan\n---\nAUDITOR-BODY")
    loops = {"n": 0}

    def child(req):
        loops["n"] += 1
        return [calls_event((f"r{loops['n']}", "read_file", '{"path": "a.txt"}'))]

    agent, provider, _ = make_main(tmp_path, route(
        main_then(agent_call(subagent_type="auditor")), child))
    await run_events(agent.start_turn("x"))
    reqs = provider.where(lambda r: not r.is_main)
    assert len(reqs) == 2  # maxTurns
    assert reqs[0].system.stable == "AUDITOR-BODY"
    assert reqs[0].tools == ["read_file", "glob", "grep"]  # plan mode, no bash
    assert "plan" in reqs[0].reminder.lower() or "计划模式" in reqs[0].reminder
    content = tool_messages(agent)[0].content
    assert "达到最大轮次 2" in content


# ---- modes (F11) ----

async def test_plan_main_forces_plan_child(tmp_path):
    agent, provider, _ = make_main(tmp_path, route(
        main_then(agent_call(subagent_type="general-purpose")), lambda req: [TextDelta("ok")]))
    await run_events(agent.start_turn("x", Mode.PLAN))
    child = provider.where(lambda r: not r.is_main)[0]
    assert child.tools == ["read_file", "glob", "grep"]


async def test_mode_inherited(tmp_path):
    from tests.conftest import bypass_engine

    def child(req):
        if req.tool_results == 0:
            return [calls_event(("b1", "bash", '{"command": "echo hi"}'))]
        return [TextDelta("ran")]

    agent, _, _ = make_main(tmp_path, route(
        main_then(agent_call(subagent_type="general-purpose")), child),
        engine=bypass_engine(tmp_path))
    await run_events(agent.start_turn("x", Mode.BYPASS))  # no approval: bypass inherited
    assert tool_messages(agent)[0].content == "ran"


# ---- permissions (F12/F13) ----

async def test_dont_ask(tmp_path):
    write_role(tmp_path, "runner", "---\nname: runner\ndescription: 跑命令\n"
               "permissionMode: dontAsk\n---\nRUNNER")

    def child(req):
        if req.tool_results == 0:
            return [calls_event(("b1", "bash", '{"command": "echo dont-ask-ok"}'),
                                ("b2", "bash", '{"command": "rm -rf /"}'))]
        return [TextDelta("done")]

    agent, provider, _ = make_main(tmp_path, route(
        main_then(agent_call(subagent_type="runner")), child))
    await run_events(agent.start_turn("x"))  # an approval would fail the test
    last = provider.where(lambda r: not r.is_main)[-1].messages
    results = [m.content for m in last if m.role == "tool"]
    assert "dont-ask-ok" in results[0]
    assert "黑名单" in results[1]


async def test_foreground_approval_label_and_shared_rules(tmp_path):
    def child(req):
        if req.tool_results == 0:
            return [calls_event(("b1", "bash", '{"command": "echo shared"}'))]
        return [TextDelta("child done")]

    def main(req):
        if req.tool_results == 0:
            return [calls_event(agent_call(subagent_type="general-purpose"))]
        if req.tool_results == 1:
            return [calls_event(("m1", "bash", '{"command": "echo shared"}'))]
        return [TextDelta("all done")]

    agent, _, _ = make_main(tmp_path, route(main, child))
    asked = []

    def answer(ev):
        asked.append(ev.display_name)
        return Choice.ALLOW_SESSION

    await run_events(agent.start_turn("x"), answer=answer)
    assert asked == ["[来自 SubAgent general-purpose] Bash"]  # the main bash asks nothing
    assert tool_messages(agent)[0].content == "child done"


async def test_foreground_denied(tmp_path):
    def child(req):
        if req.tool_results == 0:
            return [calls_event(("b1", "bash", '{"command": "echo no"}'))]
        return [TextDelta(req.last_tool)]

    agent, _, _ = make_main(tmp_path, route(
        main_then(agent_call(subagent_type="general-purpose")), child))
    await run_events(agent.start_turn("x"), answer=Choice.DENY)
    assert "用户拒绝" in tool_messages(agent)[0].content


# ---- background (F16/F17) ----

async def test_explicit_background(tmp_path):
    gate = asyncio.Event()
    agent, provider, manager = make_main(tmp_path, route(
        main_then(agent_call(subagent_type="Explore", run_in_background=True, name="bg")),
        lambda req: [gate, TextDelta("后台结果")]))
    events = await run_events(agent.start_turn("x"))
    assert events[-1].reason is StopReason.COMPLETED  # did not wait for the child
    data = result_json(agent)
    assert data["status"] == "async_launched" and data["task_id"].startswith("task_")
    task = manager.get(data["task_id"])
    assert task.status is TaskStatus.RUNNING and task.name == "bg"
    assert task.description == "子任务"
    gate.set()
    await wait_tasks(manager)
    assert task.status is TaskStatus.COMPLETED and task.result == "后台结果"
    child = provider.where(lambda r: not r.is_main)[0]
    assert "Agent" not in child.tools and "TaskList" not in child.tools  # async whitelist


async def test_role_background_flag(tmp_path):
    write_role(tmp_path, "slow", "---\nname: slow\ndescription: d\nbackground: true\n---\nS")
    agent, _, manager = make_main(tmp_path, route(
        main_then(agent_call(subagent_type="slow")), lambda req: [TextDelta("s")]))
    await run_events(agent.start_turn("x"))
    assert result_json(agent)["status"] == "async_launched"
    await wait_tasks(manager)


async def test_timeout_moves_to_background(tmp_path):
    gate = asyncio.Event()

    def child(req):
        if req.tool_results == 0:
            return [calls_event(("r1", "read_file", '{"path": "a.txt"}'))]
        return [gate, TextDelta("慢结果")]

    agent, _, manager = make_main(tmp_path, route(
        main_then(agent_call(subagent_type="Explore")), child), auto=0.3)
    await run_events(agent.start_turn("x"))
    data = result_json(agent)
    assert data["status"] == "timed_out_to_background"
    task = manager.get(data["task_id"])
    assert task.status is TaskStatus.RUNNING and task.tool_count == 1
    assert task.last_activity == "Read"
    gate.set()
    await wait_tasks(manager)
    assert task.status is TaskStatus.COMPLETED and task.result == "慢结果"


async def test_approval_time_not_counted(tmp_path):
    def child(req):
        if req.tool_results == 0:
            # write_file asks too and, unlike PowerShell, starts in no time
            return [calls_event(("b1", "write_file",
                                 '{"path": "wait.txt", "content": "x"}'))]
        return [TextDelta("finished in foreground")]

    agent, _, manager = make_main(tmp_path, route(
        main_then(agent_call(subagent_type="general-purpose")), child), auto=0.3)
    turn = agent.start_turn("x")
    async for ev in turn.events():
        if isinstance(ev, ApprovalRequested):
            asyncio.get_running_loop().call_later(0.8, ev.future.set_result, Choice.ALLOW_ONCE)
    assert tool_messages(agent)[0].content == "finished in foreground"
    assert manager.list() == []


async def test_detach_moves_to_background(tmp_path):
    gate = asyncio.Event()
    agent, provider, manager = make_main(tmp_path, route(
        main_then(agent_call(subagent_type="Explore")), lambda req: [gate, TextDelta("后来")]))
    turn = agent.start_turn("x")
    collected = asyncio.ensure_future(run_events(turn))
    for _ in range(200):
        await asyncio.sleep(0.01)
        if agent.foreground:
            break
    fg = next(iter(agent.foreground))
    assert isinstance(fg, Foreground) and fg.label == "Explore"
    fg.detach.set()
    await collected
    assert result_json(agent)["status"] == "moved_to_background"
    assert agent.foreground == set()
    gate.set()
    await wait_tasks(manager)
    assert manager.list()[0].result == "后来"


async def test_detach_reroutes_pending_approval(tmp_path):
    def child(req):
        if req.tool_results == 0:
            return [calls_event(("b1", "bash", '{"command": "echo late"}'))]
        return [TextDelta("approved later")]

    agent, _, manager = make_main(tmp_path, route(
        main_then(agent_call(subagent_type="general-purpose")), child))
    rerouted = []
    manager.on_approval = lambda ev, task: rerouted.append((ev, task))
    turn = agent.start_turn("x")
    async for ev in turn.events():
        if isinstance(ev, ApprovalRequested):
            next(iter(agent.foreground)).detach.set()
    assert result_json(agent)["status"] == "moved_to_background"
    assert len(rerouted) == 1 and rerouted[0][0].display_name.startswith("[来自 SubAgent")
    rerouted[0][0].future.set_result(Choice.ALLOW_ONCE)
    await wait_tasks(manager)
    assert manager.list()[0].result == "approved later"


async def test_main_cancel_cancels_foreground_child(tmp_path):
    agent, provider, manager = make_main(tmp_path, route(
        main_then(agent_call(subagent_type="Explore")), lambda req: [HANG]))
    turn = agent.start_turn("x")
    collected = asyncio.ensure_future(run_events(turn))
    for _ in range(200):
        await asyncio.sleep(0.01)
        if provider.where(lambda r: not r.is_main):
            break
    turn.cancel()
    events = await collected
    assert events[-1].reason is StopReason.CANCELLED
    assert manager.list() == [] and agent.foreground == set()


async def test_background_disabled(tmp_path):
    agent, _, manager = make_main(tmp_path, route(
        main_then(agent_call(subagent_type="Explore", run_in_background=True)),
        lambda req: [TextDelta("同步结果")]), background=False, auto=0.0)
    await run_events(agent.start_turn("x"))
    assert tool_messages(agent)[0].content == "同步结果" and manager.list() == []
    agent2, provider2, _ = make_main(tmp_path, route(main_then(agent_call()), lambda req: []),
                                     background=False)
    await run_events(agent2.start_turn("x"))
    assert "后台已禁用" in tool_messages(agent2)[0].content
    assert provider2.where(lambda r: not r.is_main) == []


# ---- errors (AC18) ----

async def test_child_error_foreground_and_background(tmp_path):
    agent, _, manager = make_main(tmp_path, route(
        main_then(agent_call(subagent_type="Explore")),
        lambda req: [ServerError("HTTP 500：down", 500)]))
    await run_events(agent.start_turn("x"))
    assert tool_messages(agent)[0].content.startswith("子 Agent 出错：")
    agent2, _, manager2 = make_main(tmp_path, route(
        main_then(agent_call(subagent_type="Explore", run_in_background=True)),
        lambda req: [ServerError("HTTP 500：down", 500)]))
    await run_events(agent2.start_turn("x"))
    await wait_tasks(manager2)
    task = manager2.list()[0]
    assert task.status is TaskStatus.FAILED and "500" in task.error


# ---- model (F4) ----

async def test_model_selects_provider(tmp_path):
    other = RouteProvider(lambda req: [TextDelta("来自 other")], name="other")
    picked = []

    def resolve(model):
        picked.append(model)
        return other if model == "other" else None

    agent, provider, _ = make_main(tmp_path, route(
        main_then(agent_call(subagent_type="Explore", model="other")), lambda req: []),
        resolve=resolve)
    await run_events(agent.start_turn("x"))
    assert picked == ["other"] and len(other.log) == 1
    assert provider.where(lambda r: not r.is_main) == []
    assert tool_messages(agent)[0].content == "来自 other"


async def test_role_model_selects_provider(tmp_path):
    write_role(tmp_path, "fast", "---\nname: fast\ndescription: d\nmodel: other\n---\nF")
    other = RouteProvider(lambda req: [TextDelta("角色模型")], name="other")
    agent, _, _ = make_main(tmp_path, route(
        main_then(agent_call(subagent_type="fast")), lambda req: []),
        resolve=lambda m: other if m == "other" else None)
    await run_events(agent.start_turn("x"))
    assert tool_messages(agent)[0].content == "角色模型" and len(other.log) == 1


# ---- fork (AC4/AC5, F22-F26) ----

async def test_fork_prefix_and_cache_identity(tmp_path):
    gate = asyncio.Event()

    def main(req):
        if req.tool_results == 0:
            return [TextDelta("我分一下"),
                    calls_event(agent_call("f1", prompt="去查 a.txt", name="forky"),
                                ("r1", "read_file", '{"path": "a.txt"}'))]
        return [TextDelta("主完成")]

    agent, provider, manager = make_main(
        tmp_path, lambda req: (main(req) if req.is_main else [gate, TextDelta("Scope: 查完")]),
        history=[ChatMessage("user", "早先"), ChatMessage("assistant", "好")])
    await run_events(agent.start_turn("开始"))
    data = result_json(agent)
    assert data["status"] == "async_launched"
    gate.set()
    await wait_tasks(manager)
    main0 = provider.log[0]
    fork = provider.where(lambda r: r.is_fork)[0]
    assert fork.system == main0.system and fork.tools == main0.tools  # cache identity (N2)
    assert fork.messages[:3] == main0.messages
    assistant = fork.messages[3]
    assert assistant.role == "assistant" and len(assistant.tool_calls) == 2
    assert [(m.role, m.tool_call_id, m.content) for m in fork.messages[4:6]] == [
        ("tool", "f1", FORK_PLACEHOLDER), ("tool", "r1", FORK_PLACEHOLDER)]
    last = fork.messages[-1]
    assert last.role == "user" and last.content.startswith(FORK_TAG)
    assert last.content == FORK_BOILERPLATE + "去查 a.txt"
    task = manager.list()[0]
    assert task.name == "forky" and task.result == "Scope: 查完"
    assert task.agent.is_fork and task.agent.label == "forky"
    assert agent.history[-1].content == "主完成"


async def test_fork_nesting_and_guard(tmp_path):
    def fork(req):
        if req.tool_results == 0:
            return [calls_event(agent_call("n1", subagent_type="Explore"),
                                ("s1", "TaskList", "{}"),
                                ("r1", "read_file", '{"path": "a.txt"}'))]
        return [TextDelta("Scope: done")]

    agent, provider, manager = make_main(
        tmp_path, lambda req: (main_then(agent_call())(req) if req.is_main else fork(req)))
    await run_events(agent.start_turn("x"))
    await wait_tasks(manager)
    last = provider.where(lambda r: r.is_fork)[-1].messages
    results = [m.content for m in last if m.role == "tool"][-3:]
    assert FORK_NESTED in results[0]
    assert "子 Agent 不能使用工具 TaskList" in results[1]
    assert "hello" in results[2]
    assert len(manager.list()) == 1  # nothing nested was started


async def test_nested_definition_child_refused(tmp_path):
    agent, _, _ = make_main(tmp_path, lambda req: [])
    child = agent.build_child(registry=agent.registry, system=agent.system, label="Explore")
    tool = agent.registry.get("Agent")
    result = await tool.run({"prompt": "p", "description": "d", "subagent_type": "Explore"},
                            ToolContext(tmp_path, agent=child))
    assert result.is_error and result.content == SUB_NESTED


async def test_boilerplate_in_history_refused(tmp_path):
    history = [ChatMessage("user", FORK_BOILERPLATE + "旧任务"), ChatMessage("assistant", "ok")]
    main = main_then(agent_call(subagent_type="Explore"))
    agent, provider, _ = make_main(  # the main request carries the tag: route by prompt
        tmp_path, lambda req: main(req) if req.system.stable == MAIN else [], history=history)
    await run_events(agent.start_turn("x"))
    assert FORK_NESTED in tool_messages(agent)[0].content
    assert [r for r in provider.log if r.system.stable != MAIN] == []


async def test_parallel_foreground_children(tmp_path):
    seen = []

    def child(req):
        seen.append(req.messages[0].content)
        return [TextDelta(f"结果-{req.messages[0].content}")]

    def main(req):
        if req.tool_results == 0:
            return [calls_event(agent_call("a", prompt="甲", subagent_type="Explore"),
                                agent_call("b", prompt="乙", subagent_type="Explore"))]
        return [TextDelta("ok")]

    agent, _, _ = make_main(tmp_path, route(main, child))
    await run_events(agent.start_turn("x"))
    assert sorted(seen) == ["乙", "甲"]
    assert [m.content for m in tool_messages(agent)] == ["结果-甲", "结果-乙"]


def test_catalog_helper(tmp_path):
    assert catalog_for(tmp_path).resolve("plan") is not None

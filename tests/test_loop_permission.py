"""ch06 T9: the permission pipeline inside the agent loop."""

import asyncio
import time

import yaml

from mycoder.agent import ApprovalRequested, StopReason, ToolFinished, TurnEnded
from mycoder.agent.executor import USER_DENIED
from mycoder.agent.loop import CANCELLED_RESULT, HISTORY_NOTES, Mode
from mycoder.permission import Choice
from mycoder.providers.base import TextDelta
from mycoder.tools import ToolRegistry
from tests.conftest import FakeTool, calls_event, run_events
from tests.test_loop import assert_well_formed, make_agent


def local_settings(root, **perms):
    path = root / ".mycoder" / "settings.local.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump({"permissions": perms}), encoding="utf-8")
    return path


def write_call(id="w1", path="new.txt", content="x"):
    return (id, "write_file", f'{{"path": "{path}", "content": "{content}"}}')


def tool_messages(agent):
    return [m for m in agent.history if m.role == "tool"]


async def test_sandbox_denial_is_fed_back_and_loop_continues(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    (tmp_path / "outside.txt").write_text("secret", encoding="utf-8")
    script = [[calls_event(("r1", "read_file", '{"path": "../outside.txt"}'))],
              [TextDelta("那个文件在项目外，读不了。")]]
    agent, provider = make_agent(proj, script)
    events = await run_events(agent.start_turn("读一下", Mode.DEFAULT))
    assert events[-1].reason is StopReason.COMPLETED
    assert len(provider.requests) == 2
    [msg] = tool_messages(agent)
    assert "路径在项目目录之外" in msg.content and "secret" not in msg.content
    finished = [e for e in events if isinstance(e, ToolFinished)]
    assert finished[0].result.is_error


async def test_order_and_pairing_with_mixed_denials(tmp_path, caplog):
    import logging

    caplog.set_level(logging.INFO, logger="mycoder")
    proj = tmp_path / "proj"
    proj.mkdir()
    local_settings(proj, deny=["Write(locked.txt)"])
    script = [[calls_event(("r1", "read_file", '{"path": "../x.txt"}'),
                           ("r2", "read_file", '{"path": "a.txt"}'),
                           write_call("w1", "locked.txt"))],
              [TextDelta("好")]]
    agent, _ = make_agent(proj, script)
    await run_events(agent.start_turn("q", Mode.BYPASS))
    msgs = tool_messages(agent)
    assert [m.tool_call_id for m in msgs] == ["r1", "r2", "w1"]
    assert "路径在项目目录之外" in msgs[0].content
    assert "hello" in msgs[1].content
    assert "deny 规则 Write(locked.txt)" in msgs[2].content
    assert not (proj / "locked.txt").exists()
    assert_well_formed(agent.history)
    # denied calls are logged by tool name only; the allowed read keeps its key arg
    assert "x.txt" not in caplog.text and "locked.txt" not in caplog.text
    assert "tool read_file rejected" in caplog.text
    assert "tool write_file rejected" in caplog.text
    assert "read_file(a.txt)" in caplog.text


async def test_blacklist_in_bypass(tmp_path):
    script = [[calls_event(("b1", "bash", '{"command": "rm -rf /"}'))], [TextDelta("好")]]
    agent, _ = make_agent(tmp_path, script)
    events = await run_events(agent.start_turn("q", Mode.BYPASS))
    assert not [e for e in events if isinstance(e, ApprovalRequested)]
    [msg] = tool_messages(agent)
    assert "危险命令黑名单" in msg.content


async def ask_write(tmp_path, choice):
    script = [[calls_event(write_call())], [TextDelta("好")]]
    agent, provider = make_agent(tmp_path, script)
    events = await run_events(agent.start_turn("写", Mode.DEFAULT), answer=choice)
    return agent, provider, events


async def test_approval_allow_once(tmp_path):
    agent, _, events = await ask_write(tmp_path, Choice.ALLOW_ONCE)
    [req] = [e for e in events if isinstance(e, ApprovalRequested)]
    assert req.display_name == "Write" and req.detail == "new.txt"
    assert "default 模式下文件写操作需要确认" == req.reason
    assert len(req.choices) == 4
    assert (tmp_path / "new.txt").read_text(encoding="utf-8") == "x"
    assert events[-1].reason is StopReason.COMPLETED
    kinds = [type(e).__name__ for e in events]
    assert kinds.index("ToolStarted") < kinds.index("ApprovalRequested") \
        < kinds.index("ToolFinished")


async def test_approval_deny(tmp_path):
    agent, provider, events = await ask_write(tmp_path, Choice.DENY)
    assert not (tmp_path / "new.txt").exists()
    [msg] = tool_messages(agent)
    assert msg.content == USER_DENIED
    assert events[-1].reason is StopReason.COMPLETED
    assert len(provider.requests) == 2  # the denial went back to the model


async def test_approval_session_is_remembered(tmp_path):
    script = [[calls_event(write_call(content="1"))], [TextDelta("好")],
              [calls_event(write_call(content="2"))], [TextDelta("好")]]
    agent, _ = make_agent(tmp_path, script)
    await run_events(agent.start_turn("写", Mode.DEFAULT), answer=Choice.ALLOW_SESSION)
    # Same call again: no prompt (run_events fails on an unexpected approval).
    await run_events(agent.start_turn("再写", Mode.DEFAULT))
    assert (tmp_path / "new.txt").read_text(encoding="utf-8") == "2"
    assert not (tmp_path / ".mycoder" / "settings.local.yaml").exists()


async def test_approval_always_is_saved(tmp_path):
    await ask_write(tmp_path, Choice.ALLOW_ALWAYS)
    data = yaml.safe_load((tmp_path / ".mycoder" / "settings.local.yaml")
                          .read_text(encoding="utf-8"))
    assert data["permissions"]["allow"] == ["Write(new.txt)"]


async def test_bash_prompt_shows_full_command(tmp_path):
    command = "git status && python -m pytest -q"
    script = [[calls_event(("b1", "bash", f'{{"command": "{command}"}}'))], [TextDelta("好")]]
    agent, _ = make_agent(tmp_path, script)
    events = await run_events(agent.start_turn("q", Mode.DEFAULT), answer=Choice.DENY)
    [req] = [e for e in events if isinstance(e, ApprovalRequested)]
    assert req.display_name == "Bash" and req.detail == command


async def test_read_only_batch_stays_concurrent(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    from mycoder.tools.read import ReadFileTool

    reg = ToolRegistry()
    reg.register(ReadFileTool())
    reg.register(FakeTool.make("slow_a", "SlowA", result=0.3, read_only=True))
    reg.register(FakeTool.make("slow_b", "SlowB", result=0.3, read_only=True))
    script = [[calls_event(("a", "slow_a", "{}"), ("x", "read_file", '{"path": "../x"}'),
                           ("b", "slow_b", "{}"))],
              [TextDelta("好")]]
    agent, _ = make_agent(proj, script, registry=reg)
    t0 = time.monotonic()
    events = await run_events(agent.start_turn("q", Mode.DEFAULT))
    assert time.monotonic() - t0 < 0.55  # the two 0.3 s reads overlapped
    assert not [e for e in events if isinstance(e, ApprovalRequested)]
    msgs = tool_messages(agent)
    assert [m.tool_call_id for m in msgs] == ["a", "x", "b"]
    assert "路径在项目目录之外" in msgs[1].content
    assert msgs[0].content == msgs[2].content == "slept"


async def test_ask_rule_isolates_read_and_offers_two_choices(tmp_path):
    (tmp_path / ".env").write_text("K=V", encoding="utf-8")
    local_settings(tmp_path, ask=["Read(.env)"])
    script = [[calls_event(("e", "read_file", '{"path": ".env"}'),
                           ("r", "read_file", '{"path": "a.txt"}'))],
              [TextDelta("好")]]
    agent, _ = make_agent(tmp_path, script)
    seen = []

    def answer(ev):
        seen.append(ev)
        return Choice.ALLOW_ONCE

    await run_events(agent.start_turn("q", Mode.BYPASS), answer=answer)
    assert [e.detail for e in seen] == [".env"]
    assert seen[0].choices == (Choice.ALLOW_ONCE, Choice.DENY)
    assert "命中 ask 规则 Read(.env)" == seen[0].reason
    msgs = tool_messages(agent)
    assert "K=V" in msgs[0].content and "hello" in msgs[1].content


async def test_cancel_while_waiting_for_approval(tmp_path):
    script = [[calls_event(write_call())], [TextDelta("好")], [TextDelta("第二轮")]]
    agent, provider = make_agent(tmp_path, script)
    turn = agent.start_turn("写", Mode.DEFAULT)
    events = []
    request = None
    async for ev in turn.events():
        events.append(ev)
        if isinstance(ev, ApprovalRequested):
            request = ev
            turn.cancel()
    assert isinstance(events[-1], TurnEnded) and events[-1].reason is StopReason.CANCELLED
    assert request is not None and request.future.cancelled()
    assert not (tmp_path / "new.txt").exists()
    assert [m.content for m in tool_messages(agent)] == [CANCELLED_RESULT]
    assert agent.history[-1].content == HISTORY_NOTES[StopReason.CANCELLED]
    assert_well_formed(agent.history)

    events = await run_events(agent.start_turn("继续", Mode.DEFAULT))
    assert events[-1].reason is StopReason.COMPLETED
    assert_well_formed(provider.requests[-1][1])
    await asyncio.sleep(0)
    assert all(t.done() or t is asyncio.current_task() for t in asyncio.all_tasks()
               if "_run" in repr(t.get_coro()))


async def test_plan_mode_still_blocks_writes_before_permissions(tmp_path):
    script = [[calls_event(write_call())], [TextDelta("好")]]
    agent, _ = make_agent(tmp_path, script)
    events = await run_events(agent.start_turn("q", Mode.PLAN))
    assert not [e for e in events if isinstance(e, ApprovalRequested)]
    [msg] = tool_messages(agent)
    assert "计划模式下不可用" in msg.content

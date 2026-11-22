import asyncio

import pytest

from mycoder.agent import Agent
from mycoder.providers.base import ChatMessage, TextDelta, ThinkingDelta, ToolCall, ToolCallsEvent
from mycoder.providers.errors import RateLimitError, ServerError
from mycoder.tools.base import ToolContext, ToolResult
from mycoder.tools.registry import ToolRegistry
from tests.conftest import HANG, FakeClock, FakeProvider, FakeTool, FakeView, provider_cfg

SYSTEM = "SYS"


def make(script=None, thinking=False, clock=None, tools=(), per_request=False, cwd="."):
    provider = FakeProvider(provider_cfg(thinking=thinking), script=script or [])
    provider.per_request = per_request
    registry = ToolRegistry()
    for t in tools:
        registry.register(t)
    agent = Agent(provider, registry, ToolContext(cwd), system_prompt=SYSTEM,
                  clock=clock or FakeClock())
    return agent, provider


def calls(*items):
    return ToolCallsEvent(tuple(ToolCall(i, n, a) for i, n, a in items))


# ---- migrated from ch02 test_conversation (no tools requested) ----

async def test_single_turn():
    agent, provider = make([TextDelta("你"), TextDelta("好")])
    view = FakeView()
    await agent.run_turn("hi", view)
    assert agent.history == [ChatMessage("user", "hi"), ChatMessage("assistant", "你好")]
    assert view.kinds() == ["started", "text", "text", "finished"]
    system, messages, _ = provider.requests[0]
    assert system == SYSTEM
    assert messages == [ChatMessage("user", "hi")]


async def test_second_turn_carries_history():
    agent, provider = make([TextDelta("ok")])
    await agent.run_turn("我叫小明", FakeView())
    await agent.run_turn("我叫什么", FakeView())
    _, messages, _ = provider.requests[1]
    assert messages == [
        ChatMessage("user", "我叫小明"),
        ChatMessage("assistant", "ok"),
        ChatMessage("user", "我叫什么"),
    ]


async def test_thinking_hidden_but_kept_for_api():
    script = [ThinkingDelta("思考甲"), ThinkingDelta("思考乙"), TextDelta("答"), TextDelta("案")]
    agent, _ = make(script, thinking=True)
    view = FakeView()
    await agent.run_turn("q", view)
    assert [c[1] for c in view.calls if c[0] == "text"] == ["答", "案"]
    assert agent.history[1] == ChatMessage("assistant", "答案", reasoning="思考甲思考乙")
    assert all("思考" not in str(c) for c in view.calls)


async def test_elapsed_reported():
    clock = FakeClock()
    agent, _ = make([lambda: clock.advance(2.0), TextDelta("x"), lambda: clock.advance(3.0)],
                    clock=clock)
    view = FakeView()
    await agent.run_turn("q", view)
    assert view.calls[-1] == ("finished", 5.0)


async def test_failure_keeps_history_clean():
    clock = FakeClock()
    agent, provider = make([TextDelta("半截"), lambda: clock.advance(1.5),
                            RateLimitError("slow")], clock=clock)
    view = FakeView()
    await agent.run_turn("first", view)
    kind, error, elapsed = view.calls[-1]
    assert kind == "failed" and isinstance(error, RateLimitError) and elapsed == 1.5
    assert agent.history == []
    provider.script = [TextDelta("ok")]
    await agent.run_turn("second", FakeView())
    _, messages, _ = provider.requests[-1]
    assert messages == [ChatMessage("user", "second")]
    assert len(agent.history) == 2


async def test_cancel_propagates_and_keeps_history():
    agent, _ = make([TextDelta("part"), HANG])
    view = FakeView()
    task = asyncio.ensure_future(agent.run_turn("q", view))
    for _ in range(100):
        if "text" in view.kinds():
            break
        await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert agent.history == []


async def test_thinking_flag_passed_through():
    for flag in (True, False):
        agent, provider = make([TextDelta("x")], thinking=flag)
        await agent.run_turn("q", FakeView())
        assert provider.requests[0][2] is flag


async def test_tool_specs_offered_on_every_request():
    tool = FakeTool.make("read_file", display="Read")
    agent, provider = make([[calls(("c1", "read_file", '{"path": "a"}'))], [TextDelta("done")]],
                           tools=[tool], per_request=True)
    await agent.run_turn("q", FakeView())
    assert provider.tool_names == [["read_file"], ["read_file"]]


# ---- tool path (AC8, AC9, AC10) ----

async def test_tool_round_trip():
    read = FakeTool.make("read_file", display="Read",
                         result=ToolResult("项目代号是青鸟", summary="读取 1 行"))
    script = [
        [ThinkingDelta("先读"), TextDelta("我先看看。"),
         calls(("c1", "read_file", '{"path": "README.md"}'))],
        [ThinkingDelta("读到了"), TextDelta("代号是青鸟。")],
    ]
    agent, provider = make(script, tools=[read], per_request=True)
    view = FakeView()
    await agent.run_turn("代号是什么", view)

    assert read.calls == [{"path": "README.md"}]
    assert view.kinds() == ["started", "text", "tool_started", "tool_finished", "text",
                            "finished"]
    assert view.calls[2] == ("tool_started", "c1", "Read", "README.md")
    assert view.calls[3][2].summary == "读取 1 行"

    call = ToolCall("c1", "read_file", '{"path": "README.md"}')
    expected = [
        ChatMessage("user", "代号是什么"),
        ChatMessage("assistant", "我先看看。", tool_calls=(call,), reasoning="先读"),
        ChatMessage("tool", "项目代号是青鸟", tool_call_id="c1"),
        ChatMessage("assistant", "代号是青鸟。", reasoning="读到了"),
    ]
    assert agent.history == expected
    # the follow-up request carried the call and its result
    assert provider.requests[1][1] == expected[:3]


async def test_multiple_calls_run_in_order_with_errors_as_results():
    a = FakeTool.make("a", display="A", result=ToolResult("A ok", summary="ok"))
    b = FakeTool.make("b", display="B", required=("path",))
    script = [
        [calls(("1", "a", '{"path": "x"}'), ("2", "nope", "{}"), ("3", "b", "{}"),
               ("4", "a", '{"path": '))],
        [TextDelta("好")],
    ]
    agent, _ = make(script, tools=[a, b], per_request=True)
    view = FakeView()
    await agent.run_turn("q", view)
    finished = [c for c in view.calls if c[0] == "tool_finished"]
    assert [c[1] for c in finished] == ["1", "2", "3", "4"]
    assert [c[2].is_error for c in finished] == [False, True, True, True]
    assert b.calls == [] and a.calls == [{"path": "x"}]
    tool_msgs = [m for m in agent.history if m.role == "tool"]
    assert [m.tool_call_id for m in tool_msgs] == ["1", "2", "3", "4"]
    assert "未知工具：nope" in tool_msgs[1].content
    assert "缺少必填参数：path" in tool_msgs[2].content
    assert "JSON" in tool_msgs[3].content


async def test_tool_log_has_name_and_key_arg_but_not_content(caplog):
    read = FakeTool.make("read_file", display="Read",
                         result=ToolResult("项目代号是青鸟", summary="读取 1 行"))
    agent, _ = make([[calls(("c1", "read_file", '{"path": "README.md"}'))], [TextDelta("好")]],
                    tools=[read], per_request=True)
    with caplog.at_level("INFO", logger="mycoder.agent"):
        await agent.run_turn("q", FakeView())
    text = caplog.text
    assert "read_file(README.md)" in text and "ok" in text
    assert "青鸟" not in text


async def test_tool_crash_does_not_end_turn():
    boom = FakeTool.make("boom", display="Boom", result=RuntimeError("bad"))
    agent, _ = make([[calls(("1", "boom", "{}"))], [TextDelta("工具出错了")]],
                    tools=[boom], per_request=True)
    view = FakeView()
    await agent.run_turn("q", view)
    assert view.kinds()[-1] == "finished"
    assert agent.history[2].content.startswith("工具 Boom 内部错误")


# ---- single-round limit and failure paths (AC11, AC12) ----

async def test_follow_up_tool_calls_are_skipped():
    w = FakeTool.make("write_file", display="Write")
    script = [
        [calls(("1", "write_file", '{"path": "a.txt"}'))],
        [TextDelta("还要再写"), calls(("2", "write_file", '{"path": "b.txt"}'),
                                     ("3", "nope", "{}"))],
    ]
    agent, provider = make(script, tools=[w], per_request=True)
    view = FakeView()
    await agent.run_turn("q", view)
    assert w.calls == [{"path": "a.txt"}]
    assert ("tools_skipped", ["Write(b.txt)", "nope()"]) in view.calls
    assert view.kinds()[-1] == "finished"
    last = agent.history[-1]
    assert last.role == "assistant" and last.tool_calls == ()
    assert last.content.startswith("还要再写\n\n（单轮工具调用已达上限")
    assert "Write(b.txt)" in last.content
    assert len(provider.requests) == 2


async def test_skipped_with_empty_text_still_has_content():
    w = FakeTool.make("w", display="W")
    agent, _ = make([[calls(("1", "w", "{}"))], [calls(("2", "w", "{}"))]],
                    tools=[w], per_request=True)
    await agent.run_turn("q", FakeView())
    assert agent.history[-1].content.startswith("（单轮工具调用已达上限")


async def test_follow_up_failure_keeps_tool_results():
    t = FakeTool.make("t", display="T")
    agent, provider = make([[calls(("1", "t", "{}"))], [ServerError("HTTP 500")]],
                           tools=[t], per_request=True)
    view = FakeView()
    await agent.run_turn("q", view)
    assert view.kinds()[-1] == "failed"
    assert [m.role for m in agent.history] == ["user", "assistant", "tool"]
    # next turn starts from a well-formed history
    provider.script = [[], [], [TextDelta("ok")]]
    await agent.run_turn("again", FakeView())
    assert [m.role for m in provider.requests[2][1]] == ["user", "assistant", "tool", "user"]


async def test_first_request_failure_after_partial_calls_keeps_history_empty():
    t = FakeTool.make("t")
    agent, _ = make([[TextDelta("x"), RateLimitError("slow")]], tools=[t], per_request=True)
    await agent.run_turn("q", FakeView())
    assert agent.history == [] and t.calls == []


async def test_cancel_during_tool_propagates():
    slow = FakeTool.make("slow", display="Slow", result=10.0)
    agent, _ = make([[calls(("1", "slow", "{}"))]], tools=[slow], per_request=True)
    view = FakeView()
    task = asyncio.ensure_future(agent.run_turn("q", view))
    for _ in range(200):
        if "tool_started" in view.kinds():
            break
        await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert agent.history == []

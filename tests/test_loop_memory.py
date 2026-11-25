"""ch09: the agent's memory trigger, prompt refresh and resume support."""

import asyncio

from mycoder.agent import CompactStarted, StopReason, TurnEnded
from mycoder.agent.loop import Agent, Mode
from mycoder.config import ProviderConfig
from mycoder.context.compact import SUMMARY_SYSTEM, Trigger
from mycoder.memory import Level, MemoryManager
from mycoder.memory.prompts import MEMORY_SYSTEM
from mycoder.prompt import build_system_prompt
from mycoder.providers.base import ChatMessage, SystemPrompt, TextDelta, ToolCall, UsageEvent
from mycoder.providers.errors import ServerError
from mycoder.tools import ToolContext, default_registry
from tests.conftest import HANG, FakeProvider, calls_event, engine_for, run_events

KEY = "sk-fake-1234567890"
CREATE = ('[{"action":"create","level":"project","type":"project_knowledge","title":"电商",'
          '"slug":"shop","description":"在写电商系统","content":"用户在写电商系统。"}]')


def is_memory(request) -> bool:
    return request[0].stable == MEMORY_SYSTEM


def make(tmp_path, *, memory_reply=None, window=None, with_memory=True):
    cfg = ProviderConfig("fake", "fake", "m", KEY, None, False, window)
    provider = FakeProvider(cfg)

    def script_fn(i):
        request = provider.requests[i]
        if is_memory(request):
            return memory_reply(request) if memory_reply else [TextDelta("[]")]
        if request[0].stable == SUMMARY_SYSTEM:
            return [TextDelta("<summary>摘要</summary>"), UsageEvent(500, 20)]
        return [TextDelta("好的"), UsageEvent(1000, 5)]

    provider.script_fn = script_fn
    memory = MemoryManager(tmp_path / "pm", tmp_path / "um") if with_memory else None
    stable = build_system_prompt(instructions="指令", memory="")
    agent = Agent(provider, default_registry(), ToolContext(tmp_path),
                  system=SystemPrompt(stable, "环境"), permissions=engine_for(tmp_path),
                  memory=memory, instructions="指令")
    return agent, provider, memory


async def turn(agent, text="你好", mode=Mode.DEFAULT):
    return await run_events(agent.start_turn(text, mode))


async def settle(agent):
    await agent.wait_memory(5)
    await asyncio.sleep(0)


def memory_requests(provider):
    return [r for r in provider.requests if is_memory(r)]


async def test_every_fifth_turn(tmp_path):
    agent, provider, _ = make(tmp_path)
    for i in range(4):
        await turn(agent, f"问题{i}")
    await settle(agent)
    assert memory_requests(provider) == []
    await turn(agent, "问题4")
    await settle(agent)
    [request] = memory_requests(provider)
    sent = request[1][0].content
    assert all(f"问题{i}" in sent for i in range(5))  # the buffered turns since last update
    assert provider.tool_names[provider.requests.index(request)] == []
    assert request[2] is False  # no thinking
    assert agent.runtime.turns_completed == 5


async def test_keyword_triggers_immediately(tmp_path):
    agent, provider, _ = make(tmp_path)
    await turn(agent, "你好")
    await turn(agent, "记住：我在写一个电商系统")
    await settle(agent)
    [request] = memory_requests(provider)
    assert "电商" in request[1][0].content and "[用户]\n你好" in request[1][0].content
    await turn(agent, "继续")
    await settle(agent)
    assert len(memory_requests(provider)) == 1  # buffer was emptied; turn 3 does not trigger


async def test_tool_turn_counts_once_with_all_messages(tmp_path):
    cfg = ProviderConfig("fake", "fake", "m", KEY, None, False)
    provider = FakeProvider(cfg)
    provider.per_request = True
    provider.script = [
        [calls_event(("c1", "glob", '{"pattern":"*"}'))],
        [TextDelta("找到了")],
        [TextDelta("[]")],
    ]
    agent = Agent(provider, default_registry(), ToolContext(tmp_path),
                  system=SystemPrompt("s"), permissions=engine_for(tmp_path),
                  memory=MemoryManager(tmp_path / "p", tmp_path / "u"))
    await run_events(agent.start_turn("remember: 列出文件", Mode.BYPASS))
    await settle(agent)
    assert agent.runtime.turns_completed == 1
    text = provider.requests[2][1][0].content
    assert "[助手调用工具 glob]" in text and "[工具结果]" in text and "找到了" in text


async def test_failed_and_cancelled_turns_do_not_count(tmp_path):
    cfg = ProviderConfig("fake", "fake", "m", KEY, None, False)
    provider = FakeProvider(cfg)
    provider.per_request = True
    provider.script = [[ServerError("boom")], [HANG]]
    agent = Agent(provider, default_registry(), ToolContext(tmp_path),
                  system=SystemPrompt("s"), permissions=engine_for(tmp_path),
                  memory=MemoryManager(tmp_path / "p", tmp_path / "u"))
    await run_events(agent.start_turn("记住 a"))
    t = agent.start_turn("记住 b")
    await asyncio.sleep(0.05)
    t.cancel()
    await run_events(t)
    assert agent.runtime.turns_completed == 0
    assert agent.memory_tasks == set() and len(provider.requests) == 2


async def test_next_turn_not_blocked_by_hanging_update(tmp_path):
    agent, provider, _ = make(tmp_path, memory_reply=lambda _: [HANG])
    await turn(agent, "记住这个")
    assert len(agent.memory_tasks) == 1
    events = await turn(agent, "下一句")
    assert isinstance(events[-1], TurnEnded) and events[-1].reason is StopReason.COMPLETED
    assert len(agent.memory_tasks) == 1  # still hanging in the background
    for task in list(agent.memory_tasks):
        task.cancel()
    await asyncio.sleep(0)


async def test_failed_update_is_silent(tmp_path, caplog):
    agent, provider, _ = make(tmp_path, memory_reply=lambda _: [ServerError("down")])
    await turn(agent, "记住这个")
    await settle(agent)
    events = await turn(agent, "继续")
    assert events[-1].reason is StopReason.COMPLETED
    assert "memory update failed" in caplog.text


async def test_changed_index_refreshes_system_prompt(tmp_path):
    agent, provider, memory = make(tmp_path, memory_reply=lambda _: [TextDelta(CREATE)])
    before = agent.system
    await turn(agent, "记住：我在写一个电商系统")
    await settle(agent)
    assert "电商" in memory.stores[Level.PROJECT].load_index()
    await turn(agent, "你好")
    last = [r for r in provider.requests if not is_memory(r)][-1]
    assert "电商" in last[0].stable and "# 长期记忆" in last[0].stable
    assert last[0].stable.index("指令") < last[0].stable.index("# 长期记忆")
    assert last[0].environment == before.environment


async def test_unchanged_index_keeps_system_prompt(tmp_path):
    agent, provider, _ = make(tmp_path)  # memory replies []
    before = agent.system
    await turn(agent, "记住点什么")
    await settle(agent)
    assert agent.system is before


async def test_without_memory_nothing_is_sent(tmp_path):
    agent, provider, _ = make(tmp_path, with_memory=False)
    for _ in range(5):
        await turn(agent, "记住")
    assert memory_requests(provider) == []
    assert agent.runtime.turns_completed == 5


async def test_needs_compaction_and_auto_trigger(tmp_path):
    agent, provider, _ = make(tmp_path, window=40_000, with_memory=False)
    assert not agent.needs_compaction()
    big = []
    for i in range(6):
        big += [ChatMessage("user", "q" * 20_000),
                ChatMessage("assistant", "", tool_calls=(ToolCall(f"h{i}", "glob", "{}"),)),
                ChatMessage("tool", "r" * 20_000, tool_call_id=f"h{i}"),
                ChatMessage("assistant", f"done {i}")]
    agent.conversation.commit(big)
    assert agent.needs_compaction()
    events = await run_events(agent.start_compact(Mode.DEFAULT, Trigger.AUTO))
    started = [e for e in events if isinstance(e, CompactStarted)]
    assert started and started[0].trigger is Trigger.AUTO
    assert len(agent.history) < len(big)

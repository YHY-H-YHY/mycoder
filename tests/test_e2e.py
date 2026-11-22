"""Checklist scenario 4: the whole offline flow through MyCoderApp with a fake provider."""

from mycoder.providers.base import ChatMessage, TextDelta, ThinkingDelta
from mycoder.providers.errors import NetworkError
from mycoder.tui.select_provider import ProviderSelectScreen
from mycoder.tui.widgets import AssistantMessage
from tests.test_tui import SIZE, make_app, plain, submit, wait_idle


async def test_offline_full_flow(fake_protocol):
    app = make_app("first", "second")
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        assert isinstance(app.screen, ProviderSelectScreen)
        await pilot.press("down", "enter")
        await pilot.pause()
        assert app.provider_config.name == "second"

        fake_protocol.script[:] = [ThinkingDelta("想一想"), TextDelta("```python\n"),
                                   TextDelta("print('hi')\n```")]
        await submit(pilot, "我叫小明，写 hello world")
        await wait_idle(pilot)
        first = app.query(AssistantMessage).last()
        assert first.rendered_markdown and "想一想" not in first.buffer

        fake_protocol.script[:] = [TextDelta("print('小明')")]
        await submit(pilot, "改成打印我的名字")
        await wait_idle(pilot)
        _, messages, _ = fake_protocol.requests[-1]
        # ch03: reasoning is kept in history (DeepSeek requires it back with tools), not shown
        assert messages[:2] == [ChatMessage("user", "我叫小明，写 hello world"),
                                ChatMessage("assistant", "```python\nprint('hi')\n```",
                                            reasoning="想一想")]

        fake_protocol.script[:] = [NetworkError("连接失败")]
        await submit(pilot, "这一轮会失败")
        await wait_idle(pilot)
        assert "网络不可达" in plain(app.query(AssistantMessage).last().error)

        fake_protocol.script[:] = [TextDelta("你叫小明")]
        await submit(pilot, "我叫什么")
        await wait_idle(pilot)
        _, messages, _ = fake_protocol.requests[-1]
        assert len(messages) == 5  # two good turns + this one; the failed turn is absent
        assert all("失败" not in m.content for m in messages)

        await pilot.press("ctrl+c")
        await pilot.pause()
    assert not app.is_running

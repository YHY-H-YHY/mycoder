"""ch10 F22-F27: the slash-command completion menu."""

from mycoder.tui.complete import MAX_ROWS, NO_MATCH, command_prefix
from mycoder.tui.widgets import ModeNotice, UserMessage
from tests.conftest import HANG
from tests.test_tui import SIZE, make_app, plain, submit, wait_idle

ALL = ["clear", "compact", "do", "exit", "help", "hooks", "memory", "permission", "plan",
       "resume", "session", "skills", "status", "team", "worktree"]


async def type_text(pilot, text: str) -> None:
    for ch in text:
        await pilot.press(ch)
    await pilot.pause()


def shown(app) -> list[str]:
    return [c.name for c in app.completion.shown]


def last_notice(app) -> str:
    notices = list(app.query(ModeNotice))
    return plain(notices[-1]) if notices else ""


def test_command_prefix():
    assert command_prefix("/") == ""
    assert command_prefix("/st") == "st"
    for text in ("", "st", "/plan x", "/a\nb", " /st"):
        assert command_prefix(text) is None


async def test_slash_shows_menu_and_scrolls(fake_protocol):
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        menu = app.completion
        assert not menu.active and menu.display is False
        await type_text(pilot, "/")
        assert menu.active and menu.display is True
        assert [c.name for c in menu.items] == ALL
        assert shown(app) == ALL[:MAX_ROWS] and menu.selected.name == "clear"
        rows = menu.render_rows().plain.splitlines()
        assert len(rows) == MAX_ROWS and rows[0].startswith("/clear")
        # sits between the input box and the status bar
        assert app.prompt.region.bottom <= menu.region.y < app.status.region.y
        for _ in range(MAX_ROWS):
            await pilot.press("down")
        assert menu.selected.name == ALL[MAX_ROWS]
        assert shown(app) == ALL[1:MAX_ROWS + 1]
        for _ in range(20):
            await pilot.press("down")
        assert menu.selected.name == "worktree" and shown(app)[-1] == "worktree"
        for _ in range(20):
            await pilot.press("up")
        assert menu.selected.name == "clear" and shown(app)[0] == "clear"
        assert app.prompt.text == "/"  # arrows moved the highlight, not the cursor


async def test_prefix_filter_and_no_alias(fake_protocol):
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await type_text(pilot, "/s")
        assert shown(app) == ["session", "skills", "status"]
        await pilot.press("backspace", "backspace", "slash", "q")
        await pilot.pause()
        assert app.prompt.text == "/q"
        assert app.completion.active and app.completion.items == []  # /quit is an alias
        assert app.completion.render_rows().plain == NO_MATCH


async def test_down_enter_runs_second_item(fake_protocol):
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await type_text(pilot, "/s")
        await pilot.press("down", "enter")
        await pilot.pause()
        assert last_notice(app) == "没有可用的 Skill"  # /skills, the second item
        assert app.prompt.text == "" and not app.completion.active
        assert fake_protocol.requests == []


async def test_tab_completes(fake_protocol):
    from mycoder.permission import Mode
    from mycoder.providers.base import TextDelta

    fake_protocol.script[:] = [TextDelta("ok")]
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await type_text(pilot, "/sta")
        await pilot.press("tab")
        await pilot.pause()
        assert app.prompt.text == "/status " and not app.completion.active
        assert not app.query(ModeNotice) and app.focused is app.prompt
        app.prompt.text = ""
        await type_text(pilot, "/pl")
        await pilot.press("tab")
        await type_text(pilot, "写个函数")
        await pilot.press("enter")
        await wait_idle(pilot)
        assert app.mode is Mode.PLAN
        assert fake_protocol.requests[-1][1][-1].content == "写个函数"


async def test_escape_closes_and_reopens(fake_protocol):
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await type_text(pilot, "/s")
        await pilot.press("escape")
        await pilot.pause()
        assert not app.completion.active and app.prompt.text == "/s"
        assert app.focused is app.prompt and app.is_running
        await type_text(pilot, "t")
        assert app.completion.active and shown(app) == ["status"]


async def test_escape_does_not_cancel_running_turn(fake_protocol):
    fake_protocol.script[:] = [HANG]
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await submit(pilot, "长任务")
        assert app.busy
        await type_text(pilot, "/st")
        assert app.completion.active
        await pilot.press("escape")
        await pilot.pause()
        assert app.busy and not app.completion.active
        await pilot.press("enter")  # menu closed: plain submit of a local command
        await pilot.pause()
        assert last_notice(app).startswith("未知命令 /st")
        await pilot.press("escape")  # now Esc cancels the turn again
        await wait_idle(pilot)
        assert not app.busy


async def test_menu_closes_on_empty_space_and_newline(fake_protocol):
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await type_text(pilot, "/s")
        await pilot.press("backspace", "backspace")
        await pilot.pause()
        assert app.prompt.text == "" and not app.completion.active
        await type_text(pilot, "/plan")
        assert app.completion.active
        await pilot.press("space")
        await pilot.pause()
        assert not app.completion.active
        app.prompt.text = ""
        await type_text(pilot, "/s")
        await pilot.press("ctrl+j")
        await pilot.pause()
        assert "\n" in app.prompt.text and not app.completion.active


async def test_no_match(fake_protocol):
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await type_text(pilot, "/zz")
        assert app.completion.render_rows().plain == NO_MATCH
        await pilot.press("tab")
        await pilot.pause()
        assert app.prompt.text == "/zz"
        await pilot.press("enter")
        await pilot.pause()
        assert last_notice(app) == "未知命令 /zz，输入 /help 查看可用命令"
        assert fake_protocol.requests == []


async def test_closed_menu_keeps_default_keys(fake_protocol):
    from mycoder.providers.base import TextDelta

    fake_protocol.script[:] = [TextDelta("ok")]
    app = make_app()
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await type_text(pilot, "ab")
        await pilot.press("ctrl+j")
        await type_text(pilot, "cd")
        await pilot.press("up")
        assert app.prompt.cursor_location[0] == 0  # up moved the cursor
        await pilot.press("enter")
        await wait_idle(pilot)
        assert [u.text for u in app.query(UserMessage)] == ["ab\ncd"]

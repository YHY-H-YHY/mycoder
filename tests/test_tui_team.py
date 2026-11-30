"""ch15 F20, F32, F33, F36-F43: the TUI side of teams — tool visibility, Coordinator mode,
the lead's mail loop and /team."""

from textual.widgets import Static

from mycoder.config import AppConfig
from mycoder.providers.base import TextDelta
from mycoder.skills import BUILTIN_DIR, Catalog, SkillRoots
from mycoder.team import TEAM_UPDATE_PROMPT, Mailbox, Member, Message
from mycoder.tui.app import MyCoderApp
from mycoder.tui.widgets import ModeNotice
from tests.conftest import calls_event, engine_for, provider_cfg
from tests.subagent_support import RouteProvider, catalog_for
from tests.team_support import call
from tests.test_tui import SIZE, DummyClient, plain, submit, wait_for, wait_idle


def make_app(tmp_path, **kw):
    empty = tmp_path / "no-skills"
    empty.mkdir(exist_ok=True)
    skills = Catalog(SkillRoots(empty, empty, BUILTIN_DIR))
    skills.load()
    return MyCoderApp(AppConfig([provider_cfg("fake")]), client_factory=DummyClient,
                      cwd=tmp_path, permissions=engine_for(tmp_path), skills=skills,
                      agents=catalog_for(tmp_path), **kw)


def notices(app):
    return [plain(n) for n in app.query(ModeNotice)]


def use(app, route):
    provider = RouteProvider(route)
    app.agent.provider = provider
    return provider


async def test_team_task_tools_appear_after_create(fake_protocol, tmp_path):
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        provider = use(app, lambda req: [calls_event(call("TeamCreate", "c", team_name="t"))]
                       if req.tool_results == 0 else [TextDelta("好")])
        await submit(pilot, "建个团队")
        await wait_idle(pilot)
        first, second = provider.tool_names[0], provider.tool_names[1]
        assert "TeamCreate" in first and "TeamDelete" in first and "Agent" in first
        assert "TeamTaskList" not in first and "TeamTaskCreate" not in first
        assert "TeamTaskList" in second and "TeamTaskUpdate" in second
        assert app.team_manager.get("t") is not None
        assert (tmp_path / ".mycoder-teams" / "t" / "config.json").is_file()


async def test_coordinator_mode(fake_protocol, tmp_path):
    app = make_app(tmp_path, coordinator=True)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        mode = plain(app.status.query_one("#status-mode", Static))
        assert "[COORDINATOR]" in mode
        assert any("Coordinator 模式已开启" in n for n in notices(app))
        provider = use(app, lambda req: [TextDelta("ok")])
        await submit(pilot, "hi")
        await wait_idle(pilot)
        tools = provider.tool_names[0]
        assert "write_file" not in tools and "edit_file" not in tools
        for name in ("Agent", "TeamCreate", "SendMessage", "bash", "read_file", "grep"):
            assert name in tools
        stable = provider.log[0].system.stable
        assert stable.rstrip().endswith(app.agent.extra_prompt.rstrip())
        assert "Verification" in stable
        app.status.set_mode(app.mode)  # the badge survives a mode change
        assert "[COORDINATOR]" in plain(app.status.query_one("#status-mode", Static))


async def test_coordinator_refuses_a_named_write_tool(fake_protocol, tmp_path):
    """F37: a hidden tool the model names anyway is never run."""
    app = make_app(tmp_path, coordinator=True)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        use(app, lambda req: [calls_event(call("write_file", "w", path="x.txt",
                                                content="x"))]
            if req.tool_results == 0 else [TextDelta("ok")])
        await submit(pilot, "写文件")
        await wait_idle(pilot)
        tool = [m for m in app.agent.history if m.role == "tool"][0]
        assert "当前不可用" in tool.content and not (tmp_path / "x.txt").exists()


async def test_no_coordinator_keeps_write_tools(fake_protocol, tmp_path):
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        provider = use(app, lambda req: [TextDelta("ok")])
        await submit(pilot, "hi")
        await wait_idle(pilot)
        assert "write_file" in provider.tool_names[0]
        assert "[COORDINATOR]" not in plain(app.status.query_one("#status-mode", Static))


async def test_lead_mail_starts_a_turn(fake_protocol, tmp_path):
    app = make_app(tmp_path)
    app.LEAD_MAIL_INTERVAL = 0.05
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        provider = use(app, lambda req: [TextDelta("收到汇报")])
        team = await app.team_manager.create("t")
        await Mailbox(team.mailbox_dir).write("lead", Message(
            "alice", "[idle] alice (reason: available)\n\n做完了"))
        await wait_for(pilot, lambda: provider.log, timeout=5)
        await wait_idle(pilot)
        req = provider.log[0]
        blob = "\n".join(m.content for m in req.messages) + req.reminder
        assert "<team-update>" in blob and "做完了" in blob and "团队 t · 来自 alice" in blob
        assert any(m.role == "user" and TEAM_UPDATE_PROMPT in m.content for m in req.messages)
        assert any("收到 1 条队员消息（alice）" in n for n in notices(app))
        assert not Mailbox(team.mailbox_dir).has_unread("lead")


async def test_team_task_done_is_not_a_task_notification(fake_protocol, tmp_path):
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()

        class T:
            team = "t"

        before = list(app.agent.runtime.notifications)
        app._on_task_done(T())
        assert app.agent.runtime.notifications == before


async def test_team_command(fake_protocol, tmp_path):
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await submit(pilot, "/team")
        assert any("还没有 Team" in n for n in notices(app))
        team = await app.team_manager.create("alpha", "登录")
        await team.add_member(Member("alice", "agent-1", "Explore", worktree_path="/w",
                                     branch="worktree-team-alpha+alice", is_active=True))
        await submit(pilot, "/team list")
        await wait_for(pilot, lambda: any("[1/1] 活跃" in n for n in notices(app)))
        await submit(pilot, "/team info alpha")
        await wait_for(pilot, lambda: any("Team alpha（in-process）" in n for n in notices(app)))
        info = next(n for n in notices(app) if "Team alpha（" in n)
        assert "alice  agent-1  in-process  活跃  任务 0 个" in info and "描述：登录" in info
        await submit(pilot, "/team delete alpha")
        await wait_for(pilot, lambda: any("还有活跃成员：alice" in n for n in notices(app)))
        await submit(pilot, "/team kill ghost")
        await wait_for(pilot, lambda: any("没有名为 ghost 的队员" in n for n in notices(app)))
        await submit(pilot, "/team kill alice")
        await wait_for(pilot, lambda: any("已终止队员 alice" in n for n in notices(app)))
        await submit(pilot, "/team delete alpha")
        await wait_for(pilot, lambda: any("已删除 Team alpha" in n for n in notices(app)))
        assert not team.dir.exists()
        await submit(pilot, "/team frob")
        assert any(n.startswith("用法：/team") for n in notices(app))
        await submit(pilot, "/team info nope")
        await wait_for(pilot, lambda: any("没有名为 nope 的 Team" in n for n in notices(app)))

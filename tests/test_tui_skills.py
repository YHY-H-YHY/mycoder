"""ch11 in the app: Skill commands, inline / fork runs, /skills, /clear and hot update."""

import json
import os

from mycoder.command import WAIT_FOR_TURN, build_registry, sync_skill_commands
from mycoder.config import AppConfig
from mycoder.providers.base import TextDelta
from mycoder.skills import BUILTIN_DIR, INLINE_TRIGGER, Catalog, SkillRoots
from mycoder.tui.app import MyCoderApp
from mycoder.tui.widgets import AssistantMessage, ModeNotice, UserMessage
from tests.conftest import HANG, bypass_engine, calls_event, provider_cfg
from tests.test_tui import SIZE, DummyClient, plain, submit, wait_idle


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    st = path.stat()  # make every rewrite visible to the fingerprint
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))
    return path


def skill_text(name, body, tools=None, mode="inline", extra=""):
    head = f"---\nname: {name}\ndescription: {name} 说明\nmode: {mode}\n{extra}"
    if tools is not None:
        head += f"tools: [{', '.join(tools)}]\n"
    return head + "---\n" + body


def project_skills(tmp_path):
    return tmp_path / ".mycoder" / "skills"


def make_app(tmp_path, builtin=True):
    (tmp_path / "a.txt").write_text("hello\n", encoding="utf-8")
    empty = tmp_path / "no-builtin"
    empty.mkdir(exist_ok=True)
    catalog = Catalog(SkillRoots(project_skills(tmp_path), tmp_path / "home" / "skills",
                                 BUILTIN_DIR if builtin else empty))
    warnings = catalog.load()
    commands = build_registry()
    notices = [f"⚠ {w}" for w in [*warnings, *sync_skill_commands(commands, catalog.skills())]]
    return MyCoderApp(AppConfig([provider_cfg("fake")]), client_factory=DummyClient,
                      cwd=tmp_path, permissions=bypass_engine(tmp_path), persist_sessions=True,
                      commands=commands, skills=catalog, notices=notices)


def notices(app):
    return [plain(n) for n in app.query(ModeNotice)]


def last_request(backend):
    return backend.requests[-1]


async def test_builtin_skill_commands_in_help_and_menu(fake_protocol, tmp_path):
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await submit(pilot, "/help")
        lines = notices(app)[-1].splitlines()
        rows = {x.split()[0]: x for x in lines[1:]}
        for name in ("/commit", "/review", "/test"):
            assert rows[name].startswith(f"  {name} [参数]") and rows[name].endswith("[skill]")
        assert "/skills" in rows and "/hooks" in rows and len(rows) == 18
        await pilot.press("slash", "r")
        await pilot.pause()
        assert [c.name for c in app.completion.items] == ["resume", "review"]
        assert "# 可用 Skill" in app.agent.system.stable
        assert "load_skill" in app.agent.registry.names()


async def test_inline_skill(fake_protocol, tmp_path):
    write(project_skills(tmp_path) / "note.md",
          skill_text("note", "NOTE-SOP：$ARGUMENTS", ["read_file"]))
    fake_protocol.script[:] = [TextDelta("好的")]
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await submit(pilot, "/note 只看文档")
        await wait_idle(pilot)
        assert app.query(UserMessage).last().text == "/note 只看文档"
        system, messages, _ = last_request(fake_protocol)
        assert messages[-1].content == INLINE_TRIGGER.format(name="note")
        assert "NOTE-SOP：只看文档" in system.environment
        assert fake_protocol.providers[0].tool_names[-1] == ["read_file", "load_skill"]
        assert [m.role for m in app.agent.history] == ["user", "assistant"]
        await submit(pilot, "/skills")
        rows = notices(app)[-1].splitlines()
        assert rows[0].startswith("可用 Skill")
        note = next(r for r in rows if "note" in r)
        assert note.split()[:4] == ["*", "note", "inline", "项目"]
        assert next(r for r in rows if "review" in r).split()[:3] == ["review", "fork", "内置"]
        # /clear drops the active Skill (F21)
        await submit(pilot, "/clear")
        await submit(pilot, "你好")
        await wait_idle(pilot)
        system, _, _ = last_request(fake_protocol)
        assert "已激活的 Skill" not in system.environment
        assert len(fake_protocol.providers[0].tool_names[-1]) == 7
        assert app.active_skills() == []


async def test_fork_review_skill(fake_protocol, tmp_path):
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        provider = app.agent.provider
        provider.per_request = True
        fake_protocol.script[:] = [
            [calls_event(("r1", "read_file", '{"path": "a.txt"}'))],
            [TextDelta("审查结果：没有问题")],
        ]
        await submit(pilot, "/review a.txt")
        await wait_idle(pilot)
        assert app.query(UserMessage).last().text == "/review a.txt"
        view = app.query(AssistantMessage).last()
        assert len(view.tool_lines) == 1
        first = provider.requests[0][1]
        assert len(first) == 1 and "代码审查者" in first[0].content
        assert "审查范围（可能为空）：a.txt" in first[0].content
        assert sorted(provider.tool_names[0]) == sorted(
            ["read_file", "grep", "glob", "bash", "load_skill"])
        history = app.agent.history
        assert [m.role for m in history] == ["user", "assistant"]
        assert history[-1].content == "审查结果：没有问题"
        path = app.agent.runtime.session_dir / "conversation.jsonl"
        rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]
        assert [r.get("role") for r in rows if "role" in r] == ["user", "assistant"]
        assert all("tool_calls" not in r for r in rows)


async def test_skill_command_while_busy(fake_protocol, tmp_path):
    fake_protocol.script[:] = [HANG]
    app = make_app(tmp_path)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await submit(pilot, "长任务")
        assert app.busy
        await submit(pilot, "/commit")
        assert notices(app)[-1] == WAIT_FOR_TURN
        await pilot.press("escape")
        await wait_idle(pilot)


async def test_hot_update(fake_protocol, tmp_path):
    fake_protocol.script[:] = [TextDelta("ok")]
    app = make_app(tmp_path, builtin=False)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await submit(pilot, "/skills")
        assert notices(app)[-1] == "没有可用的 Skill"
        assert "# 可用 Skill" not in app.agent.system.stable
        path = write(project_skills(tmp_path) / "fresh.md", skill_text("fresh", "V1-SOP"))
        await submit(pilot, "/help")
        assert "Skill 已更新：新增 fresh" in notices(app)
        assert "/fresh" in notices(app)[-1]
        assert "- fresh：fresh 说明" in app.agent.system.stable
        # content edits take effect on the next run
        write(path, skill_text("fresh", "V2-SOP"))
        await submit(pilot, "/fresh")
        await wait_idle(pilot)
        assert "V2-SOP" in last_request(fake_protocol)[0].environment
        assert "Skill 已更新：修改 fresh" in notices(app)
        # a broken file: the last good version, with a notice
        write(path, "---\nname: fresh\n")
        app.skill_catalog._fingerprint = app.skill_catalog._fingerprint_now()  # no rescan
        await submit(pilot, "/fresh")
        await wait_idle(pilot)
        assert any("重新读取失败" in n for n in notices(app))
        assert "V2-SOP" in last_request(fake_protocol)[0].environment
        # removal
        path.unlink()
        await submit(pilot, "/skills")
        assert "Skill 已更新：移除 fresh" in notices(app)
        assert app.commands.lookup("fresh") is None
        assert "# 可用 Skill" not in app.agent.system.stable


async def test_menu_opening_refreshes(fake_protocol, tmp_path):
    app = make_app(tmp_path, builtin=False)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        write(project_skills(tmp_path) / "menu" / "SKILL.md", skill_text("menu", "x"))
        await pilot.press("slash")
        await pilot.pause()
        assert "menu" in [c.name for c in app.completion.items]


async def test_hot_update_clash_and_unknown_tool(fake_protocol, tmp_path):
    app = make_app(tmp_path, builtin=False)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        write(project_skills(tmp_path) / "help.md", skill_text("help", "x"))
        write(project_skills(tmp_path) / "typo.md", skill_text("typo", "x", ["read_flie"]))
        write(project_skills(tmp_path) / "ok.md", skill_text("ok", "x", ["read_file"]))
        await submit(pilot, "/skills")
        shown = notices(app)
        assert any("与内置命令 /help 同名" in n for n in shown)
        assert any("Skill typo 已停用" in n and "read_flie" in n for n in shown)
        assert app.commands.lookup("help").skill is False
        assert app.commands.lookup("typo") is None and app.commands.lookup("ok").skill
        assert app.skill_catalog.names() == ["help", "ok"]


async def test_fork_model_selection(fake_protocol, tmp_path):
    write(project_skills(tmp_path) / "byname.md",
          skill_text("byname", "x", mode="fork", extra="model: other\n"))
    write(project_skills(tmp_path) / "bymodel.md",
          skill_text("bymodel", "x", mode="fork", extra="model: special-model\n"))
    write(project_skills(tmp_path) / "inline.md",
          skill_text("inline", "x", extra="model: special-model\n"))
    fake_protocol.script[:] = [TextDelta("ok")]
    app = make_app(tmp_path, builtin=False)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        app.config.providers.append(provider_cfg("other"))
        await submit(pilot, "/byname")
        await wait_idle(pilot)
        assert fake_protocol.providers[-1].config.name == "other"
        assert len(fake_protocol.providers[-1].requests) == 1
        await submit(pilot, "/bymodel")
        await wait_idle(pilot)
        cfg = fake_protocol.providers[-1].config
        assert (cfg.name, cfg.model) == ("fake", "special-model")
        count = len(fake_protocol.providers)
        await submit(pilot, "/inline")
        await wait_idle(pilot)
        assert len(fake_protocol.providers) == count  # inline ignores model
        assert fake_protocol.providers[0].requests[-1][1][-1].content == INLINE_TRIGGER.format(
            name="inline")


async def test_startup_notices(fake_protocol, tmp_path):
    write(project_skills(tmp_path) / "bad.md", "---\nname: bad\n")
    app = make_app(tmp_path, builtin=False)
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        assert any(n.startswith("⚠ 跳过 Skill 文件") and "bad.md" in n for n in notices(app))

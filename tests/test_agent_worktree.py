"""ch14 F21-F23: isolated sub-agents in temporary Worktrees (real git repositories)."""

import json

import pytest

from mycoder.agent.worktree_run import NO_WORKTREE
from mycoder.providers.base import TextDelta
from mycoder.worktree import EPHEMERAL, WorktreeManager
from tests.conftest import calls_event, run_events
from tests.subagent_support import agent_call, catalog_for, make_main, tool_messages, wait_tasks
from tests.worktree_support import make_repo

ROLE = """---
name: writer
description: 在隔离副本里改文件
isolation: worktree
permissionMode: dontAsk
---
你是写手。
"""


@pytest.fixture
def repo(tmp_path):
    root = make_repo(tmp_path / "repo")
    (root / ".mycoder" / "agents").mkdir(parents=True)
    (root / ".mycoder" / "agents" / "writer.md").write_text(ROLE, encoding="utf-8")
    return root


def wt_dirs(repo):
    base = repo / ".mycoder" / "worktrees"
    return sorted(p for p in base.iterdir() if p.is_dir()) if base.exists() else []


def setup(repo, child_steps, *, worktrees=True, call=None, env_for=None):
    """Main: one Agent call, then "完成". Child: ``child_steps[i]`` at step i, else text."""
    call = call or agent_call(prompt="改 README", subagent_type="writer")

    def route(req):
        if req.is_main:
            return [calls_event(call)] if req.tool_results == 0 else [TextDelta("完成")]
        step = req.tool_results
        return child_steps[step] if step < len(child_steps) else [TextDelta("子任务结束")]

    agent, provider, manager = make_main(repo, route, catalog=catalog_for(repo))
    mgr = WorktreeManager(repo) if worktrees else None
    tool = agent.registry.get("Agent")
    tool.worktrees = mgr
    tool.environment_for = env_for
    return agent, provider, manager, mgr


def write(path, content="CHILD\n", call_id="w1"):
    return [calls_event((call_id, "write_file",
                         json.dumps({"path": path, "content": content})))]


async def test_write_kept(repo):
    agent, provider, _, mgr = setup(repo, [write("README.md")])
    await run_events(agent.start_turn("go"))
    result = tool_messages(agent)[0].content
    (wt,) = wt_dirs(repo)
    assert EPHEMERAL.fullmatch(wt.name)
    assert (repo / "README.md").read_text(encoding="utf-8").startswith("# demo")  # untouched
    assert (wt / "README.md").read_text(encoding="utf-8") == "CHILD\n"
    assert result.startswith("子任务结束")
    assert result.endswith(f"[Worktree 保留在 {wt}，分支 worktree-{wt.name}]")
    assert mgr.get(wt.name) is not None and not mgr.get(wt.name).manual


async def test_read_only_removed(repo):
    agent, provider, _, mgr = setup(repo, [])
    await run_events(agent.start_turn("go"))
    result = tool_messages(agent)[0].content
    assert result == "子任务结束" and wt_dirs(repo) == [] and mgr.list() == []


async def test_main_dir_denied(repo):
    agent, provider, _, _ = setup(repo, [write(str(repo / "README.md"))])
    await run_events(agent.start_turn("go"))
    child = provider.where(lambda r: not r.is_main)
    assert "项目目录之外" in child[-1].last_tool
    assert (repo / "README.md").read_text(encoding="utf-8").startswith("# demo")
    assert wt_dirs(repo) == []  # nothing changed in the Worktree: cleaned up


async def test_notice_and_environment(repo):
    agent, provider, _, _ = setup(repo, [], env_for=lambda p: f"ENV-OF:{p}")
    await run_events(agent.start_turn("go"))
    first = provider.where(lambda r: not r.is_main)[0]
    text = first.messages[0].content
    assert text.startswith("<worktree-context>") and text.endswith("改 README")
    assert f"父项目目录：{repo}" in text and ".mycoder" in text and "worktrees" in text
    assert first.system.environment.startswith("ENV-OF:")
    assert "worktrees" in first.system.environment


async def test_no_manager(repo):
    agent, provider, _, _ = setup(repo, [], worktrees=False)
    await run_events(agent.start_turn("go"))
    assert NO_WORKTREE in tool_messages(agent)[0].content
    assert provider.where(lambda r: not r.is_main) == []


async def test_background(repo):
    call = agent_call(prompt="改 README", subagent_type="writer", run_in_background=True)
    agent, provider, manager, mgr = setup(repo, [write("README.md")], call=call)
    await run_events(agent.start_turn("go"))
    await wait_tasks(manager)
    (task,) = manager.list()
    (wt,) = wt_dirs(repo)
    assert (wt / "README.md").read_text(encoding="utf-8") == "CHILD\n"
    assert f"[Worktree 保留在 {wt}" in (task.result or "")


async def test_send_message_recreates(repo):
    seen = []
    call = agent_call(prompt="看看", subagent_type="writer", run_in_background=True, name="w")
    agent, provider, manager, mgr = setup(
        repo, [[lambda: seen.append(len(wt_dirs(repo))), TextDelta("看完")]], call=call)
    await run_events(agent.start_turn("go"))
    await wait_tasks(manager)
    assert seen == [1] and wt_dirs(repo) == []  # ran inside it, then cleaned up
    manager.send_message("w", "再看一次")
    await wait_tasks(manager)
    assert seen == [1, 1] and wt_dirs(repo) == []  # re-created, then cleaned up again

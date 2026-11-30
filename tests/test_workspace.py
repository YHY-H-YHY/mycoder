"""ch14 F17/F20/F21: per-directory context, switching the main agent, search skipping."""

import json

from mycoder.context.workspace import Workspace, WorkspaceCache
from mycoder.memory import MemoryManager
from mycoder.prompt import gather_environment
from mycoder.providers.base import TextDelta
from mycoder.tools.limits import SKIP_DIRS
from mycoder.tools.text import walk_files
from tests.conftest import calls_event, engine_for, run_events
from tests.subagent_support import ENV, make_main, tool_messages


def counting_gather():
    calls = []

    def gather(cwd, version, model):
        calls.append(cwd)
        return gather_environment(cwd, version, model, git_runner=lambda _: None)

    return gather, calls


def test_cache_once_per_dir(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    (b / "MYCODER.md").write_text("B 的规则\n", encoding="utf-8")
    gather, calls = counting_gather()
    cache = WorkspaceCache(version="9", model=lambda: "m", home=tmp_path / "home",
                           gather=gather)
    first = cache.get(b)
    assert cache.get(b / "." ) is first and len(calls) == 1
    assert str(b) in first.environment and "B 的规则" in first.instructions
    assert first.instruction_files == (b / "MYCODER.md",)
    assert isinstance(first.memory, MemoryManager)
    cache.get(a)
    assert len(calls) == 2 and a in cache and b in cache
    no_mem = WorkspaceCache(version="9", model=lambda: "m", home=tmp_path / "home",
                            memory=False, gather=gather)
    assert no_mem.get(a).memory is None


def test_put_wins(tmp_path):
    gather, calls = counting_gather()
    cache = WorkspaceCache(version="9", model=lambda: "m", gather=gather)
    ws = Workspace(tmp_path, "ENV", "INS", (), None)
    cache.put(ws)
    assert cache.get(tmp_path) is ws and calls == []


def read_call(path, call_id="r1"):
    return calls_event((call_id, "read_file", json.dumps({"path": path})))


async def test_switch_and_back(tmp_path):
    wt = tmp_path / ".mycoder" / "worktrees" / "w"
    wt.mkdir(parents=True)
    (wt / "probe.txt").write_text("WORKTREE-ONLY\n", encoding="utf-8")
    (tmp_path / "main.txt").write_text("MAIN-ONLY\n", encoding="utf-8")
    script = []

    def route(req):
        return [script.pop(0)] if req.tool_results == 0 else [TextDelta("好")]

    agent, provider, _ = make_main(tmp_path, route)
    engine = agent.permissions
    agent._rebuild_stable()  # as the app builds it (make_main uses a placeholder)
    before = agent._system()
    cache = WorkspaceCache(version="9", model=lambda: "m", home=tmp_path / "home",
                           memory=False, gather=counting_gather()[0])
    cache.put(Workspace(tmp_path, ENV, "", (), None))

    ws = cache.get(wt)
    agent.switch_workspace(wt, engine.scoped(wt), ws.environment, ws.instructions, ws.memory)
    assert agent.ctx.cwd == wt and str(wt) in agent._system().environment
    script.append(read_call("probe.txt"))
    await run_events(agent.start_turn("读 probe"))
    assert "WORKTREE-ONLY" in tool_messages(agent)[-1].content
    script.append(read_call(str(tmp_path / "main.txt"), "r2"))
    await run_events(agent.start_turn("读主目录"))
    assert "MAIN-ONLY" not in tool_messages(agent)[-1].content
    assert "项目目录之外" in tool_messages(agent)[-1].content
    tools_in_wt = provider.tool_names[-1]

    home = cache.get(tmp_path)
    agent.switch_workspace(tmp_path, engine, home.environment, home.instructions, home.memory)
    assert agent._system() == before  # exactly the same prompt again
    script.append(read_call("main.txt", "r3"))
    await run_events(agent.start_turn("再读"))
    assert "MAIN-ONLY" in tool_messages(agent)[-1].content
    assert provider.tool_names[-1] == tools_in_wt  # the tool list never changes (C24)


def test_walk_skips_worktrees(tmp_path):
    (tmp_path / "a.txt").write_text("x", encoding="utf-8")
    wt = tmp_path / ".mycoder" / "worktrees" / "w"
    wt.mkdir(parents=True)
    (wt / "a.txt").write_text("x", encoding="utf-8")
    (tmp_path / ".mycoder" / "notes.txt").write_text("n", encoding="utf-8")
    rels = [rel for _, rel in walk_files(tmp_path, SKIP_DIRS)]
    assert "a.txt" in rels and ".mycoder/notes.txt" in rels
    assert not any("worktrees" in r for r in rels)
    assert [rel for _, rel in walk_files(wt, SKIP_DIRS)] == ["a.txt"]  # inside: normal


def test_engine_for_exists(tmp_path):
    assert engine_for(tmp_path).root == tmp_path.resolve()

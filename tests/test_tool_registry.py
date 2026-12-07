import asyncio
import re
import time

import pytest

from mycoder.providers.base import ToolCall
from mycoder.tools import default_registry
from mycoder.tools.base import ToolContext, ToolResult
from mycoder.tools.registry import ToolRegistry
from tests.conftest import FakeTool


def registry(*tools):
    reg = ToolRegistry()
    for t in tools:
        reg.register(t)
    return reg


def call(name="fake", arguments="{}", id="c1"):
    return ToolCall(id, name, arguments)


@pytest.fixture
def ctx(tmp_path):
    return ToolContext(tmp_path)


# ---- registration and export (AC1) ----

def test_specs_follow_registration_order():
    reg = registry(FakeTool.make("b"), FakeTool.make("a"), FakeTool.make("c"))
    assert reg.names() == ["b", "a", "c"]
    assert [s.name for s in reg.specs()] == ["b", "a", "c"]
    assert reg.specs()[0].parameters["type"] == "object"


def test_duplicate_name_rejected():
    reg = registry(FakeTool.make("a"))
    with pytest.raises(ValueError):
        reg.register(FakeTool.make("a"))


def test_get_unknown_is_none():
    assert registry().get("nope") is None


# ---- validation (AC13) ----

def test_validation_errors_are_distinct():
    reg = registry(FakeTool.make("t", required=("path",),
                                 props={"path": {"type": "string"}, "n": {"type": "integer"},
                                        "flag": {"type": "boolean"}}))
    errors = {
        "unknown": reg.prepare(call("nope")).error,
        "json": reg.prepare(call("t", '{"path": "a"')).error,
        "object": reg.prepare(call("t", "[1, 2]")).error,
        "required": reg.prepare(call("t", "{}")).error,
        "type": reg.prepare(call("t", '{"path": "a", "n": "3"}')).error,
        "bool_is_not_int": reg.prepare(call("t", '{"path": "a", "n": true}')).error,
        "bool": reg.prepare(call("t", '{"path": "a", "flag": "yes"}')).error,
    }
    assert all(e is not None and e.is_error for e in errors.values())
    texts = [e.content for e in errors.values()]
    assert "未知工具：nope" in errors["unknown"].content and "t" in errors["unknown"].content
    assert "JSON" in errors["json"].content
    assert "对象" in errors["object"].content
    assert "缺少必填参数：path" in errors["required"].content
    assert "参数 n" in errors["type"].content
    assert len(set(texts[:5])) == 5


def test_union_type_list_is_accepted():
    # real MCP servers (e.g. sequential-thinking) declare "type": ["boolean", "string"]
    reg = registry(FakeTool.make("t", props={"flag": {"type": ["boolean", "string"]},
                                             "n": {"type": ["integer", "null"]}}))
    assert reg.prepare(call("t", '{"flag": true}')).error is None
    assert reg.prepare(call("t", '{"flag": "false"}')).error is None
    assert reg.prepare(call("t", '{"n": 3}')).error is None
    bad = reg.prepare(call("t", '{"flag": 1}')).error
    assert bad is not None and "参数 flag 应为布尔值或字符串" in bad.content


def test_valid_call_prepared():
    reg = registry(FakeTool.make("t", display="Tee", required=("path",)))
    p = reg.prepare(call("t", '{"path": "src/a\\nb.py"}'))
    assert p.error is None
    assert p.args == {"path": "src/a\nb.py"}
    assert p.display_name == "Tee"
    assert p.key_arg == "src/a b.py"
    assert p.label == "Tee(src/a b.py)"


def test_empty_arguments_mean_empty_object():
    reg = registry(FakeTool.make("t"))
    assert reg.prepare(call("t", "")).error is None
    assert reg.prepare(call("t", "  ")).args == {}


def test_key_arg_guessed_from_broken_json():
    reg = registry(FakeTool.make("t", key="path"))
    p = reg.prepare(call("t", '{"path": "README.md", "x": '))
    assert p.error is not None
    assert p.key_arg == "README.md"


def test_key_arg_is_truncated():
    reg = registry(FakeTool.make("t", key="path"))
    p = reg.prepare(call("t", '{"path": "' + "x" * 200 + '"}'))
    assert len(p.key_arg) == 60 and p.key_arg.endswith("…")


# ---- execution ----

async def test_execute_success(ctx):
    tool = FakeTool.make("t", result=ToolResult("done", summary="ok"))
    reg = registry(tool)
    result = await reg.execute(reg.prepare(call("t", '{"path": "a"}')), ctx)
    assert result == ToolResult("done", summary="ok")
    assert tool.calls == [{"path": "a"}]


async def test_execute_returns_validation_error_without_running(ctx):
    tool = FakeTool.make("t", required=("path",))
    reg = registry(tool)
    result = await reg.execute(reg.prepare(call("t", "{}")), ctx)
    assert result.is_error
    assert tool.calls == []


async def test_execute_timeout(ctx, monkeypatch):
    monkeypatch.setattr("mycoder.tools.registry.TIMEOUT_GRACE", 0.0)
    reg = registry(FakeTool.make("t", display="Slow", result=10.0, timeout=0.1))
    started = time.monotonic()
    result = await reg.execute(reg.prepare(call("t")), ctx)
    assert time.monotonic() - started < 2
    assert result.is_error and "Slow 执行超时" in result.content


async def test_execute_crash_becomes_error(ctx):
    reg = registry(FakeTool.make("t", display="Boom", result=RuntimeError("kaboom")))
    result = await reg.execute(reg.prepare(call("t")), ctx)
    assert result.is_error and "Boom 内部错误：kaboom" in result.content


# ---- default registry (AC1) ----

def test_default_registry_has_six_tools_in_order():
    reg = default_registry()
    assert reg.names() == ["read_file", "write_file", "edit_file", "bash", "glob", "grep"]
    assert [reg.get(n).display_name for n in reg.names()] == [
        "Read", "Write", "Edit", "Bash", "Glob", "Grep"]
    for spec in reg.specs():
        assert re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", spec.name)
        assert spec.description
        assert spec.parameters["type"] == "object"
        assert spec.parameters["properties"]
        assert spec.parameters["required"]
        for req in spec.parameters["required"]:
            assert req in spec.parameters["properties"]


async def test_default_registry_runs_through_validation(ctx, tmp_path):
    (tmp_path / "a.txt").write_text("hi", encoding="utf-8")
    reg = default_registry()
    ok = await reg.execute(reg.prepare(call("read_file", '{"path": "a.txt"}')), ctx)
    bad = await reg.execute(reg.prepare(call("read_file", '{"path": 3}')), ctx)
    assert not ok.is_error and "hi" in ok.content
    assert bad.is_error and "参数 path" in bad.content


async def test_execute_cancellation_propagates(ctx):
    reg = registry(FakeTool.make("t", result=10.0))
    task = asyncio.ensure_future(reg.execute(reg.prepare(call("t")), ctx))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


# ---- read-only classification (ch04) ----

def test_read_only_specs_are_the_three_readers():
    reg = default_registry()
    assert [s.name for s in reg.specs(read_only=True)] == ["read_file", "glob", "grep"]
    assert len(reg.specs()) == 6


@pytest.mark.parametrize(("name", "arguments", "safe"), [
    ("read_file", '{"path": "a"}', True),
    ("glob", '{"pattern": "*"}', True),
    ("grep", '{"pattern": "x"}', True),
    ("write_file", '{"path": "a", "content": "x"}', False),
    ("edit_file", '{"path": "a", "old_string": "x", "new_string": "y"}', False),
    ("bash", '{"command": "ls"}', False),
    ("nope", "{}", True),  # unknown: never runs
    ("write_file", "{not json", True),  # invalid arguments: never runs
    ("bash", "{}", True),  # missing required argument: never runs
])
def test_concurrent_safe(name, arguments, safe):
    assert default_registry().prepare(call(name, arguments)).concurrent_safe is safe

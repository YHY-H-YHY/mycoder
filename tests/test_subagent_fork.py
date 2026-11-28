"""ch13 F22/F23/F25: fork messages and the boilerplate fallback check."""

from mycoder.providers.base import ChatMessage, ToolCall
from mycoder.subagent import (
    FORK_BOILERPLATE,
    FORK_PLACEHOLDER,
    FORK_TAG,
    build_forked_messages,
    is_fork_context,
)


def call(i):
    return ToolCall(i, "read_file", "{}")


def test_empty():
    assert build_forked_messages([]) == []


def test_boilerplate_shape():
    assert FORK_BOILERPLATE.startswith(FORK_TAG) and "Scope:" in FORK_BOILERPLATE
    assert "</fork_boilerplate>" in FORK_BOILERPLATE


def test_complete_tail_is_copied():
    msgs = [ChatMessage("user", "q"), ChatMessage("assistant", "", tool_calls=(call("a"),)),
            ChatMessage("tool", "r", tool_call_id="a"), ChatMessage("assistant", "done")]
    out = build_forked_messages(msgs)
    assert out == msgs and out is not msgs


def test_unanswered_calls_get_placeholders():
    msgs = [ChatMessage("user", "q"),
            ChatMessage("assistant", "", tool_calls=(call("a"), call("b"), call("c"))),
            ChatMessage("tool", "r", tool_call_id="b")]
    out = build_forked_messages(msgs)
    assert out[:3] == msgs
    assert [(m.role, m.tool_call_id, m.content) for m in out[3:]] == [
        ("tool", "a", FORK_PLACEHOLDER), ("tool", "c", FORK_PLACEHOLDER)]
    assert len(msgs) == 3  # the input is untouched


def test_is_fork_context():
    assert not is_fork_context([ChatMessage("user", "hi")])
    assert is_fork_context([ChatMessage("user", FORK_BOILERPLATE + "task")])
    assert not is_fork_context([ChatMessage("assistant", FORK_TAG)])  # only user messages

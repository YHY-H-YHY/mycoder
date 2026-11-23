import pytest

from mycoder.context.compact import (
    ACK_TEXT,
    SUMMARY_INSTRUCTION,
    SUMMARY_SECTIONS,
    CompactError,
    assemble,
    group_messages,
    parse_summary,
    render_transcript,
    split_history,
    summarize,
)
from mycoder.context.recovery import BOUNDARY_NOTICE
from mycoder.providers.base import ChatMessage, TextDelta, ToolCall, UsageEvent
from mycoder.providers.errors import AuthError, ContextTooLongError
from tests.conftest import FakeProvider, provider_cfg

KEY = "sk-fake-1234567890"


def user(t="u"):
    return ChatMessage("user", t)


def asst(t="a", calls=()):
    return ChatMessage("assistant", t, tool_calls=tuple(calls))


def call(i):
    return ToolCall(f"c{i}", "read_file", '{"path": "x"}')


def res(i, t="r"):
    return ChatMessage("tool", t, tool_call_id=f"c{i}")


def exchange(n_chars: int, i: int):
    """user -> assistant(tool call) -> tool -> assistant: 4 messages, 3 groups."""
    return [user("q" * n_chars), asst("", [call(i)]), res(i, "r" * n_chars), asst("done")]


# ---- grouping and splitting ----

def test_group_keeps_tool_pairs():
    h = [user(), asst("", [call(1), call(2)]), res(1), res(2), asst(), user()]
    groups = group_messages(h)
    assert [len(g) for g in groups] == [1, 3, 1, 1]


def test_split_none_when_short():
    assert split_history(exchange(10, 1)) is None
    assert split_history([]) is None


def test_split_tail_rules():
    history = []
    for i in range(10):
        history += exchange(20_000, i)  # ~11.4k tokens per exchange
    old, tail = split_history(history)
    assert old + tail == history
    assert len(tail) >= 5
    assert tail[0].role != "tool"
    tail_chars = sum(len(m.content) for m in tail)
    assert tail_chars / 3.5 >= 10_000
    # never a tool result whose call is in old
    ids = {c.id for m in tail for c in m.tool_calls}
    assert all(m.tool_call_id in ids for m in tail if m.role == "tool")


def test_split_skips_when_old_is_only_previous_summary():
    tail = []
    for i in range(3):
        tail += exchange(20_000, i)
    head = assemble("S", "R" * 50_000, [user("x")])[:2]  # summary + ack
    assert split_history(head + tail[-5:]) is None
    # once real messages are pushed out of the tail, compaction is possible again
    old, _ = split_history(head + tail)
    assert old[:2] == head and len(old) > 2


def test_split_needs_five_messages_even_if_tokens_reached():
    big = "a" * 10_000
    history = [user(big), asst("b"), user("c"), asst("d"), user("e"),
               asst("x" * 100_000)]
    old, tail = split_history(history)
    assert len(tail) == 5 and old == [user(big)]


def test_split_none_when_old_part_is_tiny():
    history = [user("just a short request")]
    for i in range(3):
        history += [asst("", [call(i)]), res(i, "r" * 40_000)]
    assert split_history(history) is None  # summarizing one short line gains nothing
    history = [user("q" * 7_000)] + history[1:]
    old, _ = split_history(history)
    assert old == [history[0]]


# ---- transcript and parsing ----

def test_transcript_has_no_reasoning():
    m = ChatMessage("assistant", "答", tool_calls=(call(1),), reasoning="秘密思考")
    text = render_transcript([user("问"), m, res(1, "结果")])
    assert "[用户]\n问" in text and "[助手]\n答" in text
    assert "[助手调用工具 read_file]" in text and "[工具结果]\n结果" in text
    assert "秘密思考" not in text


def test_instruction_lists_nine_sections():
    assert len(SUMMARY_SECTIONS) == 9
    for i, title in enumerate(SUMMARY_SECTIONS, start=1):
        assert f"{i}. {title}" in SUMMARY_INSTRUCTION
    assert "<analysis>" in SUMMARY_INSTRUCTION and "<summary>" in SUMMARY_INSTRUCTION


def test_parse_summary_variants():
    assert parse_summary("<analysis>想</analysis>\n<summary>\n摘要\n</summary>") == "摘要"
    assert parse_summary("<analysis>想</analysis>\n只有正文") == "只有正文"
    assert parse_summary("<summary>没闭合") == "没闭合"
    with pytest.raises(CompactError):
        parse_summary("<analysis>全是分析</analysis>")
    with pytest.raises(CompactError):
        parse_summary("  ")


# ---- assemble ----

def test_assemble_inserts_ack_before_user_tail():
    out = assemble("S", "R", [user("next"), asst()])
    assert out[0].role == "user" and out[0].content.startswith(BOUNDARY_NOTICE)
    assert "<summary>\nS\n</summary>" in out[0].content and out[0].content.endswith("R")
    assert out[1] == ChatMessage("assistant", ACK_TEXT)
    assert out[2:] == [user("next"), asst()]


def test_assemble_no_ack_before_assistant_tail():
    tail = [asst("", [call(1)]), res(1)]
    out = assemble("S", "", tail)
    assert [m.role for m in out] == ["user", "assistant", "tool"]


def test_assemble_never_two_users_in_a_row():
    for tail in ([user()], [asst()], []):
        roles = [m.role for m in assemble("S", "R", tail)]
        assert all(not (a == b == "user") for a, b in zip(roles, roles[1:], strict=False))


# ---- summarize ----

def fake(script_fn):
    return FakeProvider(provider_cfg(key=KEY), script_fn=script_fn)


async def test_summarize_ok_without_tools():
    p = fake(lambda i: [TextDelta("<analysis>a</analysis><summary>好"), TextDelta("</summary>"),
                        UsageEvent(100, 20)])
    summary, usages = await summarize(p, [user("hi"), asst("yo")])
    assert summary == "好"
    assert usages == [UsageEvent(100, 20)]
    assert p.tool_names == [[]]
    system, msgs, thinking = p.requests[0]
    assert len(msgs) == 1 and msgs[0].role == "user" and thinking is False
    assert "[用户]\nhi" in msgs[0].content


async def test_summarize_ptl_drops():
    old = [user(f"m{i}") for i in range(20)]  # 20 single-message groups
    p = fake(lambda i: [ContextTooLongError("x", 400)] if i < 6 else [TextDelta("<summary>S")])
    summary, _ = await summarize(p, old)
    assert summary == "S"
    counts = [p.requests[i][1][0].content.count("[用户]") for i in range(7)]
    # 20 -> drop 1,1,1 -> 17 -> drop ceil(3.4)=4 -> 13 -> ceil(2.6)=3 -> 10 -> 2 -> 8
    assert counts == [20, 19, 18, 17, 13, 10, 8]


async def test_summarize_ptl_exhausted():
    p = fake(lambda i: [ContextTooLongError("x", 400)])
    with pytest.raises(CompactError, match="无可丢弃"):
        await summarize(p, [user(str(i)) for i in range(5)])
    assert len(p.requests) == 5


async def test_summarize_other_error_redacted():
    p = fake(lambda i: [AuthError("HTTP 401：bad sk-****7890", 401)])
    with pytest.raises(CompactError) as info:
        await summarize(p, [user()])
    assert "认证失败" in str(info.value) and KEY not in str(info.value)

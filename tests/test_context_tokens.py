import math

from mycoder.context.tokens import (
    TokenEstimator,
    message_chars,
    request_chars,
    tokens_of,
)
from mycoder.providers.base import ChatMessage, SystemPrompt, ToolCall, ToolSpec


def test_tokens_of_rounds_up():
    assert tokens_of("") == 0
    assert tokens_of("a") == 1
    assert tokens_of("a" * 7) == 2
    assert tokens_of("a" * 8) == 3


def test_message_chars_counts_reasoning_and_calls():
    m = ChatMessage("assistant", "abc", tool_calls=(ToolCall("id1", "glob", '{"p":1}'),),
                    reasoning="xy")
    assert message_chars(m) == 3 + 2 + 3 + 4 + 7


def test_request_chars_covers_system_tools_messages():
    system = SystemPrompt("s" * 10, "e" * 5)
    tool = ToolSpec("t", "d", {"type": "object"})
    msgs = [ChatMessage("user", "u" * 4)]
    base = request_chars(SystemPrompt(""), [], [])
    assert base == 0
    total = request_chars(system, [tool], msgs)
    assert total == 15 + 1 + 1 + len('{"type": "object"}') + 4


def test_estimate_without_anchor():
    est = TokenEstimator()
    assert not est.has_anchor
    assert est.estimate(35) == 10
    assert est.estimate(36) == 11


def test_estimate_with_anchor():
    est = TokenEstimator()
    est.anchor(5000, 10_000)
    assert est.has_anchor
    assert est.estimate(10_000) == 5000
    assert est.estimate(10_007) == 5002
    assert est.estimate(10_000 + 350) == 5000 + math.ceil(350 / 3.5)
    assert est.estimate(9000) == 5000  # less content than at the anchor: never below it


def test_zero_usage_is_not_an_anchor():
    est = TokenEstimator()
    est.anchor(0, 100)
    assert not est.has_anchor


def test_reset_drops_anchor():
    est = TokenEstimator()
    est.anchor(5000, 100)
    est.reset()
    assert not est.has_anchor
    assert est.estimate(35) == 10

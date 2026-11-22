import json

import httpx
import pytest

from mycoder.config import ProviderConfig
from mycoder.providers.base import (
    ChatMessage,
    SystemPrompt,
    TextDelta,
    ThinkingDelta,
    ToolCall,
    ToolCallsEvent,
)
from mycoder.providers.deepseek import DeepSeekProvider
from mycoder.providers.errors import StreamInterruptedError
from mycoder.providers.openai import OpenAIProvider
from mycoder.providers.tool_calls import ToolCallAccumulator
from tests.conftest import load_sse, make_client, sse_response


def frag(index=None, id=None, name=None, arguments=None):
    f = {}
    if index is not None:
        f["index"] = index
    if id is not None:
        f["id"] = id
    function = {}
    if name is not None:
        function["name"] = name
    if arguments is not None:
        function["arguments"] = arguments
    if function:
        f["function"] = function
    return f


# ---- ToolCallAccumulator (AC7) ----

def test_single_call_split_anywhere():
    args = '{"path": "D:\\\\a \\"b\\".txt", "limit": 5}'
    cuts = [3, 9, 15, 17, len(args) - 2]
    pieces, last = [], 0
    for c in cuts:
        pieces.append(args[last:c])
        last = c
    pieces.append(args[last:])
    acc = ToolCallAccumulator()
    acc.feed([frag(0, id="call_a", name="read_file", arguments="")])
    for p in pieces:
        acc.feed([frag(0, arguments=p)])
    (call,) = acc.result()
    assert call == ToolCall("call_a", "read_file", args)
    assert json.loads(call.arguments) == {"path": 'D:\\a "b".txt', "limit": 5}


def test_two_calls_interleaved_sorted_by_index():
    acc = ToolCallAccumulator()
    acc.feed([frag(1, id="c2", name="grep", arguments='{"pat')])
    acc.feed([frag(0, id="c1", name="read_file", arguments='{"pa')])
    acc.feed([frag(1, arguments='tern": "TODO"}')])
    acc.feed([frag(0, arguments='th": "x"}')])
    first, second = acc.result()
    assert (first.id, first.name, json.loads(first.arguments)) == ("c1", "read_file", {"path": "x"})
    assert (second.id, second.name, json.loads(second.arguments)) == (
        "c2", "grep", {"pattern": "TODO"})


def test_two_fragments_in_one_chunk():
    acc = ToolCallAccumulator()
    acc.feed([frag(0, id="a", name="glob", arguments="{}"),
              frag(1, id="b", name="grep", arguments='{"pattern": "x"}')])
    assert [c.name for c in acc.result()] == ["glob", "grep"]


def test_split_name_and_id_are_concatenated():
    acc = ToolCallAccumulator()
    acc.feed([frag(0, id="", name="", arguments="")])
    acc.feed([frag(0, id="call_", name="read_")])
    acc.feed([frag(0, id="9", name="file", arguments='{"path": "x"}')])
    (call,) = acc.result()
    assert (call.id, call.name) == ("call_9", "read_file")


def test_repeated_full_name_and_id_are_not_duplicated():
    acc = ToolCallAccumulator()
    acc.feed([frag(0, id="call_1", name="bash", arguments='{"command":')])
    acc.feed([frag(0, id="call_1", name="bash", arguments=' "ls"}')])
    (call,) = acc.result()
    assert (call.id, call.name, call.arguments) == ("call_1", "bash", '{"command": "ls"}')


def test_empty_arguments_become_empty_object():
    acc = ToolCallAccumulator()
    acc.feed([frag(0, id="a", name="glob")])
    acc.feed([frag(0, arguments="  ")])
    assert acc.result()[0].arguments == "{}"


def test_missing_index_split_by_id():
    acc = ToolCallAccumulator()
    acc.feed([frag(id="a", name="read_file", arguments='{"path":')])
    acc.feed([frag(arguments=' "x"}')])
    acc.feed([frag(id="b", name="glob", arguments='{"pattern": "*"}')])
    first, second = acc.result()
    assert (first.id, json.loads(first.arguments)) == ("a", {"path": "x"})
    assert (second.id, second.name) == ("b", "glob")


def test_missing_id_gets_generated():
    acc = ToolCallAccumulator()
    acc.feed([frag(0, name="glob", arguments="{}")])
    assert acc.result()[0].id == "call_0"


def test_nothing_fed():
    acc = ToolCallAccumulator()
    acc.feed(None)
    acc.feed(["junk", 3])
    assert not acc.has_calls()
    assert acc.result() == ()


# ---- streamed tool calls through both protocols (AC7) ----

async def stream(provider_cls, fixture=None, body=None):
    cfg = ProviderConfig("p", "x", "m", "sk-test-1234567890")
    text = body if body is not None else load_sse(fixture)

    def handler(request: httpx.Request):
        return sse_response(text)

    async with make_client(handler) as client:
        provider = provider_cls(cfg, client)
        return [e async for e in provider.stream_chat(SystemPrompt("s"), [ChatMessage("user", "q")],
                                                      thinking=True)]


@pytest.mark.parametrize(
    ("provider_cls", "fixture", "ids"),
    [
        (DeepSeekProvider, "deepseek_tool_calls", ("call_00_", "call_01_")),
        (OpenAIProvider, "openai_tool_calls", ("call_abc", "call_def")),
    ],
)
async def test_tool_calls_stream(provider_cls, fixture, ids):
    events = await stream(provider_cls, fixture)
    text = "".join(e.text for e in events if isinstance(e, TextDelta))
    assert text == "我先看看。"
    assert isinstance(events[-1], ToolCallsEvent)
    assert sum(isinstance(e, ToolCallsEvent) for e in events) == 1
    first, second = events[-1].calls
    assert (first.id, first.name) == (ids[0], "read_file")
    assert json.loads(first.arguments) == {"path": "README.md"}
    assert (second.id, second.name) == (ids[1], "grep")
    assert json.loads(second.arguments) == {"pattern": "TODO", "glob": "*.py"}


async def test_deepseek_thinking_is_separate_from_text():
    events = await stream(DeepSeekProvider, "deepseek_tool_calls")
    thinking = "".join(e.text for e in events if isinstance(e, ThinkingDelta))
    assert thinking == "需要先读文件。"
    assert all("需要先读" not in e.text for e in events if isinstance(e, TextDelta))


async def test_tool_calls_without_done_are_not_emitted():
    body = load_sse("openai_tool_calls").replace("data: [DONE]", "")
    with pytest.raises(StreamInterruptedError):
        await stream(OpenAIProvider, body=body)


async def test_plain_text_stream_has_no_tool_event():
    events = await stream(OpenAIProvider, "openai_text")
    assert not any(isinstance(e, ToolCallsEvent) for e in events)

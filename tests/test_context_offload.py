from pathlib import Path

from mycoder.context.limits import PREVIEW_MAX_BYTES
from mycoder.context.offload import make_preview, offload_results
from mycoder.providers.base import ChatMessage


def tool(content: str, call_id: str = "call_1") -> ChatMessage:
    return ChatMessage("tool", content, tool_call_id=call_id)


def big(n_bytes: int, line: str = "x" * 99) -> str:
    text = "\n".join([line] * (n_bytes // (len(line) + 1) + 1))
    return text[:n_bytes]


def preview_part(content: str) -> str:
    return content.rsplit("\n…\n", 1)[0]


def test_single_large_result_is_saved(tmp_path: Path):
    content = big(60_000)
    out = offload_results([tool(content)], tmp_path / "r")
    assert out.offloaded == 1 and out.bytes == 60_000
    saved = tmp_path / "r" / "call_1"
    assert saved.read_bytes().decode("utf-8") == content
    msg = out.messages[0]
    assert msg.role == "tool" and msg.tool_call_id == "call_1"
    preview = preview_part(msg.content)
    assert len(preview.split("\n")) <= 20
    assert len(preview.encode("utf-8")) <= PREVIEW_MAX_BYTES
    assert str(saved) in msg.content and "60000 字节" in msg.content
    assert "read_file" in msg.content


def test_small_result_untouched_and_no_dir(tmp_path: Path):
    m = tool(big(49_999))
    out = offload_results([m], tmp_path / "r")
    assert out.messages == [m] and out.offloaded == 0
    assert not (tmp_path / "r").exists()


def test_aggregate_limit_offloads_largest_first(tmp_path: Path):
    msgs = [tool(big(40_000), "a"), tool(big(45_000), "b"), tool(big(44_000), "c"),
            tool(big(43_000), "d"), tool(big(42_000), "e")]  # 214000 bytes
    out = offload_results(msgs, tmp_path)
    assert out.offloaded == 1
    assert (tmp_path / "b").exists()
    assert sum(len(m.content.encode()) for m in out.messages) <= 200_000
    assert [m.tool_call_id for m in out.messages] == ["a", "b", "c", "d", "e"]


def test_aggregate_needs_several(tmp_path: Path):
    msgs = [tool(big(49_000), str(i)) for i in range(8)]  # 392000 bytes
    out = offload_results(msgs, tmp_path)
    total = sum(len(m.content.encode()) for m in out.messages)
    assert total <= 200_000
    assert out.offloaded == 5  # previews count toward the total too


def test_multibyte_preview_not_broken():
    text = "中" * 3000  # one line, 9000 bytes
    preview = make_preview(text)
    assert len(preview.encode("utf-8")) <= PREVIEW_MAX_BYTES
    assert set(preview) == {"中"}


def test_preview_line_limit():
    assert make_preview("\n".join(str(i) for i in range(100))).split("\n") == \
        [str(i) for i in range(20)]


def test_unwritable_dir_falls_back(tmp_path: Path):
    blocker = tmp_path / "blocked"
    blocker.write_text("i am a file")
    out = offload_results([tool(big(60_000))], blocker / "sub")
    msg = out.messages[0].content
    assert "未能保存" in msg
    assert len(preview_part(msg).encode()) <= PREVIEW_MAX_BYTES


def test_unsafe_call_id_and_non_tool(tmp_path: Path):
    user = ChatMessage("user", big(60_000))
    out = offload_results([user, tool(big(60_000), "../evil:id")], tmp_path)
    assert out.messages[0] is user
    assert (tmp_path / "___evil_id").exists()
    assert [p.name for p in tmp_path.iterdir()] == ["___evil_id"]
    assert out.offloaded == 1


def test_same_input_gives_identical_preview(tmp_path: Path):
    content = big(70_000)
    a = offload_results([tool(content)], tmp_path).messages[0].content
    b = offload_results([tool(content)], tmp_path).messages[0].content
    assert a == b

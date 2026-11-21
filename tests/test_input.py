from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from mycoder.ui.input import NEWLINE_KEYS, InputReader


async def read_with(*chunks: str, reads: int = 1):
    with create_pipe_input() as inp:
        reader = InputReader(input=inp, output=DummyOutput())
        results = []
        for chunk in chunks:
            inp.send_text(chunk)
        for _ in range(reads):
            results.append(await reader.read())
        return results


async def test_enter_sends():
    assert await read_with("hello\r") == ["hello"]


async def test_alt_enter_inserts_newline():
    assert await read_with("a\x1b\rb\x1b\rc\r") == ["a\nb\nc"]


async def test_empty_input_skipped():
    assert await read_with("\r   \rx\r") == ["x"]


async def test_history_up_arrow():
    with create_pipe_input() as inp:
        reader = InputReader(input=inp, output=DummyOutput())
        inp.send_text("one\r")
        assert await reader.read() == "one"
        inp.send_text("\x1b[A\r")
        assert await reader.read() == "one"


async def test_ctrl_d_returns_none():
    assert await read_with("\x04") == [None]


async def test_ctrl_c_clears_line():
    with create_pipe_input() as inp:
        reader = InputReader(input=inp, output=DummyOutput())
        inp.send_text("abc\x03")
        # after Ctrl+C the reader keeps waiting; feed the next line
        import asyncio

        task = asyncio.ensure_future(reader.read())
        await asyncio.sleep(0.2)
        inp.send_text("xyz\r")
        assert await task == "xyz"


def test_help_lists_alt_enter():
    assert ("Alt+Enter", "换行") in NEWLINE_KEYS

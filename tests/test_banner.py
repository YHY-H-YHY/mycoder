from pathlib import Path

from rich.cells import cell_len

from mycoder.tui.banner import YHY_ART, banner_text


def test_banner_content():
    text = banner_text("0.2.0", Path("D:/x"))
    plain = text.plain
    assert YHY_ART.splitlines()[0] in plain
    assert "mycoder v0.2.0" in plain
    assert "cwd: " in plain and "x" in plain


def test_art_is_cyan():
    text = banner_text("0.2.0", Path("."))
    art_spans = [s for s in text.spans if s.start == 0]
    assert art_spans and "cyan" in str(art_spans[0].style)


def test_art_shape():
    lines = YHY_ART.splitlines()
    assert len(lines) == 6
    assert all(cell_len(line) <= 30 for line in lines)
    assert all(line == line.rstrip() for line in lines)

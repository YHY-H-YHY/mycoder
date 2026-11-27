"""ch11 F4-F6/F16/F20: three tiers, duplicates, re-reading, hot update, validation."""

import logging
import os
import time

import pytest

from mycoder.skills import BUILTIN_DIR, Catalog, ExecMode, ForkContext, SkillRoots, Tier


def skill_text(name, description="说明", body="正文", **extra):
    lines = ["---", f"name: {name}", f"description: {description}"]
    lines += [f"{k}: {v}" for k, v in extra.items()]
    return "\n".join([*lines, "---", body])


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def bump(path):
    """Make sure the fingerprint sees a change even on coarse file systems."""
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))


@pytest.fixture
def roots(tmp_path):
    empty = tmp_path / "builtin"
    empty.mkdir()
    return SkillRoots(tmp_path / "project", tmp_path / "user", empty)


def test_tiers_override_by_priority(roots):
    write(roots.project / "a.md", skill_text("a", body="项目"))
    write(roots.user / "a" / "SKILL.md", skill_text("a", body="用户"))
    write(roots.builtin / "a.md", skill_text("a", body="内置"))
    catalog = Catalog(roots)
    assert catalog.load() == []
    assert catalog.get("a").body == "项目" and catalog.get("a").tier is Tier.PROJECT
    (roots.project / "a.md").unlink()
    catalog.load()
    assert catalog.get("a").body == "用户" and catalog.get("a").is_directory
    (roots.user / "a" / "SKILL.md").unlink()
    catalog.load()
    assert catalog.get("a").tier is Tier.BUILTIN


def test_layouts_order_and_skips(roots):
    write(roots.project / "b.md", skill_text("b"))
    write(roots.project / "a" / "SKILL.md", skill_text("a"))
    write(roots.project / "no-entry" / "README.md", "not a skill")
    write(roots.project / "notes.txt", "ignored")
    write(roots.project / ".hidden.md", skill_text("hidden"))
    catalog = Catalog(roots)
    catalog.load()
    assert catalog.names() == ["a", "b"]
    assert [s.name for s in catalog.skills()] == ["a", "b"]


def test_broken_file_is_skipped_others_load(roots, caplog):
    write(roots.project / "good.md", skill_text("good", body="SECRET-BODY"))
    write(roots.project / "bad.md", "---\nname: bad\n")
    write(roots.user / "other.md", skill_text("other"))
    catalog = Catalog(roots)
    with caplog.at_level(logging.INFO, logger="mycoder.skills"):
        warnings = catalog.load()
    assert catalog.names() == ["good", "other"]
    assert len(warnings) == 1
    assert str(roots.project / "bad.md") in warnings[0] and "没有结束标记" in warnings[0]
    assert "SECRET-BODY" not in caplog.text and "skills loaded: 2 (skipped 1)" in caplog.text


def test_duplicate_in_one_tier(roots):
    write(roots.project / "a.md", skill_text("same", body="first"))
    write(roots.project / "b" / "SKILL.md", skill_text("same", body="second"))
    catalog = Catalog(roots)
    warnings = catalog.load()
    assert catalog.get("same").body == "first"
    assert len(warnings) == 1 and "重复" in warnings[0] and "b" in warnings[0]


def test_missing_roots_are_fine(tmp_path):
    catalog = Catalog(SkillRoots(tmp_path / "x", tmp_path / "y", tmp_path / "z"))
    assert catalog.load() == [] and catalog.skills() == [] and not catalog.changed()


def test_builtin_samples():
    catalog = Catalog(SkillRoots(BUILTIN_DIR / "nope", BUILTIN_DIR / "nope2"))
    assert catalog.load() == []
    commit, review, test = (catalog.get(n) for n in ("commit", "review", "test"))
    assert catalog.names() == ["commit", "review", "test"]
    assert commit.mode is ExecMode.INLINE and set(commit.tools) == {"bash", "read_file", "grep",
                                                                    "glob"}
    assert review.mode is ExecMode.FORK and review.context is ForkContext.FULL
    assert test.mode is ExecMode.FORK and test.context is ForkContext.RECENT
    for s in (commit, review, test):
        assert s.tier is Tier.BUILTIN and s.is_directory and "$ARGUMENTS" in s.body
        assert set(s.tools) == {"bash", "read_file", "grep", "glob"}
    assert review.resources() == ["checklist.md"]
    assert "checklist.md" in review.body


def test_fresh_rereads_and_falls_back(roots):
    path = write(roots.project / "a.md", skill_text("a", body="v1"))
    catalog = Catalog(roots)
    catalog.load()
    write(path, skill_text("a", body="v2"))
    skill, warning = catalog.fresh("a")
    assert skill.body == "v2" and warning is None and catalog.get("a").body == "v2"
    write(path, "---\nname: a\n")  # broken
    skill, warning = catalog.fresh("a")
    assert skill.body == "v2" and "重新读取失败" in warning and "没有结束标记" in warning
    write(path, skill_text("renamed", body="v3"))
    skill, warning = catalog.fresh("a")
    assert skill.body == "v2" and "renamed" in warning
    path.unlink()
    skill, warning = catalog.fresh("a")
    assert skill.body == "v2" and "无法读取" in warning
    assert catalog.fresh("nope") == (None, None)


def test_fresh_rejects_unknown_tool(roots):
    path = write(roots.project / "a.md", skill_text("a", tools="[bash]", body="v1"))
    catalog = Catalog(roots)
    catalog.load()
    catalog.set_known_tools(["bash", "read_file"])
    write(path, skill_text("a", tools="[bash, nope]", body="v2"))
    skill, warning = catalog.fresh("a")
    assert skill.body == "v1" and "nope" in warning


def test_changed_and_reload_diff(roots):
    a = write(roots.project / "a.md", skill_text("a", body="v1"))
    write(roots.project / "b.md", skill_text("b"))
    catalog = Catalog(roots)
    catalog.load()
    assert not catalog.changed()
    write(a, skill_text("a", body="v2-longer"))
    bump(a)
    (roots.project / "b.md").unlink()
    write(roots.user / "c" / "SKILL.md", skill_text("c"))
    assert catalog.changed()
    diff, warnings = catalog.reload()
    assert (diff.added, diff.removed, diff.modified) == (("c",), ("b",), ("a",))
    assert diff.describe() == "Skill 已更新：新增 c；移除 b；修改 a"
    assert warnings == [] and not catalog.changed()
    diff, _ = catalog.reload()
    assert not diff


def test_tool_errors_and_rejection(roots):
    write(roots.project / "a.md", skill_text("a", tools="[bash, read_flie]"))
    write(roots.project / "b.md", skill_text("b", tools="[bash]"))
    write(roots.project / "c.md", skill_text("c"))
    catalog = Catalog(roots)
    catalog.load()
    catalog.set_known_tools(["bash", "read_file", "load_skill"])
    errors = catalog.tool_errors()
    assert len(errors) == 1
    assert "Skill a" in errors[0] and "read_flie" in errors[0]
    assert str(roots.project / "a.md") in errors[0] and "read_file" in errors[0]
    notices = catalog.reject_unknown_tools()
    assert catalog.names() == ["b", "c"] and "已停用" in notices[0]
    # A reload applies the same rule (hot update).
    write(roots.project / "d.md", skill_text("d", tools="mcp__x__y"))
    time.sleep(0.01)
    diff, warnings = catalog.reload()
    assert "d" not in catalog.names() and any("mcp__x__y" in w for w in warnings)
    assert diff.added == ()

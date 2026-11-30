"""The permission engine: layers 1-4 of the pipeline (spec F6).

blacklist -> sandbox -> rules -> mode fallback, short-circuiting on the first verdict.
Layer 5 (asking the user) lives in the agent; the engine only remembers the answer.
"""

from __future__ import annotations

import copy
import logging
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from mycoder import paths
from mycoder.permission.blacklist import match_blacklist
from mycoder.permission.rules import (
    MCP_RULE,
    RuleSet,
    Target,
    exact_pattern,
    parse_rule,
    split_command,
)
from mycoder.permission.sandbox import Sandbox, temp_roots
from mycoder.permission.settings import LoadedSettings, append_allow, load_settings
from mycoder.permission.types import Category, Choice, Decision, Effect, Mode, Source, Verdict

log = logging.getLogger(__name__)

# Internal tool name -> rule name. Tools not listed here are never matched by rules.
RULE_NAMES = {
    "bash": "Bash",
    "read_file": "Read",
    "write_file": "Write",
    "edit_file": "Edit",
    "glob": "Glob",
    "grep": "Grep",
}
FILE_TOOLS = {"read_file", "write_file", "edit_file"}
SEARCH_TOOLS = {"glob", "grep"}  # their optional ``path`` is a search root, default "."
WRITE_TOOLS = {"write_file", "edit_file"}
EXEC_TOOLS = {"bash"}

BAD_PATH = "无法解析文件路径参数，已安全拒绝。"
MCP_PREFIX = "mcp__"


def rule_name(tool_name: str) -> str | None:
    """The rule name a tool is matched under, or None when rules never apply to it."""
    if tool_name in RULE_NAMES:
        return RULE_NAMES[tool_name]
    if tool_name.startswith(MCP_PREFIX):
        return MCP_RULE
    return None


def categorize(tool_name: str, read_only: bool) -> Category:
    if tool_name in WRITE_TOOLS:
        return Category.WRITE
    if tool_name in EXEC_TOOLS:
        return Category.EXEC
    if read_only:
        return Category.READ
    return Category.EXEC  # unknown side effects: treat as the most dangerous class (N7)


def mode_fallback(mode: Mode, category: Category) -> Decision:
    if category is Category.READ or mode is Mode.BYPASS:
        return Decision.ALLOW
    if mode is Mode.ACCEPT_EDITS and category is Category.WRITE:
        return Decision.ALLOW
    return Decision.ASK


class PermissionEngine:
    def __init__(self, root: Path, layers: list[LoadedSettings],
                 warnings: list[str] | None = None) -> None:
        self.sandbox = Sandbox(root)
        self.root = self.sandbox.root
        self.layers = layers
        self.warnings = list(warnings or [])
        for layer in layers:
            self.warnings.extend(layer.warnings)
        self.rules = RuleSet(rule for layer in layers for rule in layer.rules)
        by_layer = {layer.layer: layer.default_mode for layer in layers}
        self.start_mode = next(
            (m for m in (by_layer.get("local"), by_layer.get("project"), by_layer.get("user"))
             if m is not None), Mode.DEFAULT)
        self._local_path = paths.local_settings_path(self.root)

    @classmethod
    def load(cls, root: Path, *, home: Path | None = None) -> PermissionEngine:
        """Load the three settings layers for project ``root``. Never raises.

        ``home`` overrides the mycoder home directory (``~/.mycoder``) for the user layer.
        """
        warnings: list[str] = []
        try:
            real = Path(os.path.realpath(root))
        except (OSError, ValueError):
            real = Path(root).absolute()
            warnings.append(f"无法解析项目目录，按原路径使用：{real}")
        user = (home / "settings.yaml") if home is not None else paths.user_settings_path()
        layers = [
            load_settings(user, "user"),
            load_settings(paths.project_settings_path(real), "project"),
            load_settings(paths.local_settings_path(real), "local"),
        ]
        return cls(real, layers, warnings)

    @property
    def local_path(self) -> Path:
        return self._local_path

    def scoped(self, root: Path) -> PermissionEngine:
        """A view whose sandbox is ``root`` (a Worktree, ch14 F19). The rule set, the layers
        and the start mode are shared; "always allow" still writes to the main project."""
        view = copy.copy(self)
        view.sandbox = Sandbox(root, self.sandbox.extra)
        view.root = view.sandbox.root
        return view

    def allow_temp_dirs(self) -> PermissionEngine:
        """ch15 F44: file tools may also use the system temp directories. Turned on by
        the app and the teammate process; scoped views keep it."""
        self.sandbox = Sandbox(self.sandbox.root, temp_roots())
        return self

    # ---- target extraction ----

    def _target(self, tool_name: str, args: Mapping[str, Any],
                cwd: Path | None = None) -> tuple[Target, str | None]:
        if tool_name in EXEC_TOOLS:
            command = args.get("command")
            command = command if isinstance(command, str) else ""
            return Target("command", command=command,
                          segments=tuple(split_command(command))), None
        if tool_name in FILE_TOOLS or tool_name in SEARCH_TOOLS:
            raw = args.get("path", "." if tool_name in SEARCH_TOOLS else None)
            if tool_name in SEARCH_TOOLS and raw in (None, ""):
                raw = "."
            if not isinstance(raw, str) or not raw.strip():
                return Target("none"), BAD_PATH
            try:
                real = self.sandbox.resolve(raw, cwd if cwd is not None else self.root)
            except (OSError, ValueError):
                return Target("none"), BAD_PATH
            return Target("path", path=real, rel=self.sandbox.relative(real), raw=raw), None
        if tool_name.startswith(MCP_PREFIX):  # matched by name; no blacklist / sandbox
            return Target("name", name=tool_name), None
        return Target("none"), None

    # ---- layers 1-4 ----

    def check(self, tool_name: str, args: Mapping[str, Any], read_only: bool,
              mode: Mode, *, cwd: Path | None = None) -> Verdict:
        """``cwd``: the directory the tool will run in (relative paths); default the root."""
        verdict = self._check(tool_name, args, read_only, mode, cwd)
        log.info("permission %s -> %s (%s)", tool_name, verdict.decision.value,
                 verdict.source.name.lower())
        return verdict

    def _check(self, tool_name: str, args: Mapping[str, Any], read_only: bool,
               mode: Mode, cwd: Path | None = None) -> Verdict:
        target, error = self._target(tool_name, args, cwd)

        # 1. Blacklist (bash only, every mode).
        if target.kind == "command":
            hit = match_blacklist(target.command)
            if hit is not None:
                return Verdict(Decision.DENY, Source.BLACKLIST,
                               f"命中危险命令黑名单（{hit}），已拒绝执行。"
                               "这条限制不能通过配置或模式解除。")

        # 2. Sandbox (file tools only).
        if error is not None:
            return Verdict(Decision.DENY, Source.SANDBOX, error)
        if target.kind == "path":
            assert target.path is not None
            if not self.sandbox.allows(target.path):
                where = f"{self.root} 内的文件"
                if self.sandbox.extra:
                    where += "和系统临时目录"
                return Verdict(Decision.DENY, Source.SANDBOX,
                               f"路径在项目目录之外：{target.raw}。只能访问 {where}。")

        # 3. Rules (one merged set: deny > ask > allow).
        name = rule_name(tool_name)
        if name is not None:
            found = self.rules.evaluate(name, target)
            if found is not None:
                effect, rule = found
                if effect is Effect.DENY:
                    return Verdict(Decision.DENY, Source.RULE,
                                   f"命中 deny 规则 {rule.text}，已拒绝。", rule.text)
                if effect is Effect.ASK:
                    return Verdict(Decision.ASK, Source.RULE,
                                   f"命中 ask 规则 {rule.text}", rule.text)
                return Verdict(Decision.ALLOW, Source.RULE, rule=rule.text)

        # 4. Mode fallback.
        category = categorize(tool_name, read_only)
        decision = mode_fallback(mode, category)
        if decision is Decision.ALLOW:
            return Verdict(Decision.ALLOW, Source.MODE)
        return Verdict(Decision.ASK, Source.MODE, f"{mode.value} 模式下{category.value}需要确认")

    # ---- remembering approvals ----

    def rules_for(self, tool_name: str, args: Mapping[str, Any], *,
                  cwd: Path | None = None) -> list[str]:
        """Exact allow rules that would let this very call through next time."""
        name = rule_name(tool_name)
        if name is None:
            return []
        target, error = self._target(tool_name, args, cwd)
        if error is not None:
            return []
        if target.kind == "command":
            return [f"{name}({exact_pattern(s)})" for s in target.segments]
        if target.kind == "path":
            return [f"{name}({exact_pattern(target.rel)})"]
        if target.kind == "name" and parse_rule(target.name, Effect.ALLOW, "session"):
            return [target.name]
        return []

    def remember(self, tool_name: str, args: Mapping[str, Any], choice: Choice, *,
                 cwd: Path | None = None) -> None:
        """Remember an approval. ALLOW_ALWAYS also writes to the local settings file and may
        raise OSError; the rules are in the session set either way."""
        if choice not in (Choice.ALLOW_SESSION, Choice.ALLOW_ALWAYS):
            return
        texts = self.rules_for(tool_name, args, cwd=cwd)
        for text in texts:
            rule = parse_rule(text, Effect.ALLOW, "session")
            if rule is not None:
                self.rules.add(rule)
        if choice is Choice.ALLOW_ALWAYS:
            for text in texts:
                append_allow(self.local_path, text)

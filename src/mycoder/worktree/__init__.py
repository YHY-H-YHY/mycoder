"""Git Worktree isolation (ch14). No dependency on the agent, the TUI or textual."""

from mycoder.worktree.git import (
    GitError,
    git_env,
    has_changes,
    has_unique_commits,
    private_gitdir,
    read_head_sha,
    run_git,
)
from mycoder.worktree.manager import (
    EPHEMERAL,
    META_NAME,
    NOT_REPO_ROOT,
    WORKTREES_DIR,
    WorktreeManager,
    random_agent_name,
)
from mycoder.worktree.model import (
    BRANCH_PREFIX,
    CleanupReport,
    ExitAction,
    ExitOptions,
    ExitReport,
    Worktree,
    WorktreeError,
    WorktreeHasChangesError,
    WorktreeSession,
)
from mycoder.worktree.session import SESSION_NAME, load_session, save_session
from mycoder.worktree.setup import LINK_DIRS, is_link, make_link, post_create, remove_links
from mycoder.worktree.slug import MAX_SLUG, SlugError, flat_slug, validate_slug

__all__ = [
    "BRANCH_PREFIX", "EPHEMERAL", "LINK_DIRS", "MAX_SLUG", "META_NAME", "NOT_REPO_ROOT",
    "SESSION_NAME", "WORKTREES_DIR", "CleanupReport", "ExitAction", "ExitOptions",
    "ExitReport", "GitError", "SlugError", "Worktree", "WorktreeError",
    "WorktreeHasChangesError", "WorktreeManager", "WorktreeSession", "flat_slug", "git_env",
    "has_changes", "has_unique_commits", "is_link", "load_session", "make_link",
    "post_create", "private_gitdir", "random_agent_name", "read_head_sha", "remove_links",
    "run_git", "save_session", "validate_slug",
]

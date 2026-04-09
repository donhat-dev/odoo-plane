"""Git/repository metadata helpers."""

from __future__ import annotations

from pathlib import Path
import subprocess


def find_repo_root(start_path: Path) -> Path | None:
    """Walk upward from a path until a `.git` marker is found."""

    current = start_path if start_path.is_dir() else start_path.parent
    for candidate in [current, *current.parents]:
        if (candidate / ".git").exists():
            return candidate.resolve()
    return None


def read_git_commit(repo_root: Path) -> str | None:
    """Return HEAD commit for a repo, or None when unavailable."""

    result = subprocess.run(
        ["git", "-C", str(repo_root), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


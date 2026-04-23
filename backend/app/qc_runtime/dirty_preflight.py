from __future__ import annotations

import argparse
import subprocess
from dataclasses import dataclass
from pathlib import Path

from app.core.config import get_settings


@dataclass(frozen=True)
class DirtyPreflightResult:
    status: str  # clean | warn | block
    dirty: bool
    message: str


def inspect_worktree(*, repo_root: Path | None = None, allow_dirty: bool = False) -> DirtyPreflightResult:
    root = Path(repo_root or get_settings().repo_root)
    try:
        completed = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=root,
            check=True,
            capture_output=True,
            text=True,
        )
    except Exception as exc:
        return DirtyPreflightResult(status="warn", dirty=False, message=f"git status unavailable: {exc}")

    dirty = bool(completed.stdout.strip())
    if not dirty:
        return DirtyPreflightResult(status="clean", dirty=False, message="worktree clean")
    if allow_dirty:
        return DirtyPreflightResult(status="warn", dirty=True, message="worktree dirty; continuing because --allow-dirty is set")
    return DirtyPreflightResult(status="block", dirty=True, message="worktree dirty; demo run blocked")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Chart-QC demo dirty-worktree preflight")
    parser.add_argument("--allow-dirty", action="store_true", help="downgrade dirty worktree from block to warn")
    args = parser.parse_args(argv)
    result = inspect_worktree(allow_dirty=bool(args.allow_dirty))
    print(result.message)
    return 0 if result.status in {"clean", "warn"} else 1


if __name__ == "__main__":
    raise SystemExit(main())

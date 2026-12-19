"""Retire finished git worktrees safely (repo hygiene).

A worktree is removed only when ALL of these hold:
- it is not the main checkout;
- it is not locked (`git worktree lock`), so an agent that still owns it keeps it;
- it is clean: no tracked changes and no untracked files (an `apps/web/node_modules` symlink
  to the shared install is allowed and removed first);
- its HEAD is already contained in the remote default branch (`origin/main` after a fetch);
- nothing in it changed for `--idle-minutes` (default 60);
- no running process has its working directory inside it.

Dry run by default; `--apply` removes. A local branch whose tip is merged is deleted with
`git branch -d` (never `-D`). No history is rewritten and nothing tracked is deleted.

    uv run python scripts/worktree_gc.py            # report
    uv run python scripts/worktree_gc.py --apply    # remove eligible worktrees
"""

from __future__ import annotations

import argparse
import contextlib
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

SYMLINK_ALLOWED = Path("apps/web/node_modules")


def git(*args: str, cwd: Path | None = None, check: bool = True) -> str:
    out = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False)
    if check and out.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {out.stderr.strip()}")
    return out.stdout


@dataclass
class Tree:
    path: Path
    branch: str | None
    locked: bool


def worktrees(root: Path) -> list[Tree]:
    trees: list[Tree] = []
    cur: dict[str, str] = {}
    for line in [*git("worktree", "list", "--porcelain", cwd=root).splitlines(), ""]:
        if not line:
            if cur:
                trees.append(
                    Tree(
                        Path(cur["worktree"]),
                        cur.get("branch", "").removeprefix("refs/heads/") or None,
                        "locked" in cur,
                    )
                )
            cur = {}
            continue
        key, _, val = line.partition(" ")
        cur[key] = val
    return trees


def newest_change(path: Path) -> float:
    newest = path.stat().st_mtime
    for dirpath, dirnames, filenames in os.walk(path):
        dirnames[:] = [d for d in dirnames if d not in {".git", ".venv", "node_modules", ".next"}]
        for name in filenames:
            with contextlib.suppress(OSError):
                newest = max(newest, (Path(dirpath) / name).lstat().st_mtime)
    return newest


def busy(path: Path) -> bool:
    out = subprocess.run(["lsof", "-a", "-d", "cwd", "-Fn"], capture_output=True, text=True)
    prefix = str(path.resolve())
    return any(
        line[1:].startswith(prefix) for line in out.stdout.splitlines() if line.startswith("n")
    )


def reasons(t: Tree, main: Path, base: str, idle_s: float) -> list[str]:
    why: list[str] = []
    if t.path.resolve() == main.resolve():
        return ["main checkout"]
    if t.locked:
        why.append("locked")
    status = [
        ln
        for ln in git("status", "--porcelain", cwd=t.path, check=False).splitlines()
        if ln[3:].rstrip("/") != str(SYMLINK_ALLOWED)
    ]
    if status:
        why.append(f"dirty ({len(status)} paths)")
    head = git("rev-parse", "HEAD", cwd=t.path).strip()
    merged = subprocess.run(
        ["git", "merge-base", "--is-ancestor", head, base], cwd=main, capture_output=True
    )
    if merged.returncode != 0:
        why.append(f"HEAD not in {base}")
    if time.time() - newest_change(t.path) < idle_s:
        why.append("recently active")
    if busy(t.path):
        why.append("a process is running in it")
    return why


def dir_kb(path: Path) -> int:
    out = subprocess.run(["du", "-sk", str(path)], capture_output=True, text=True)
    return int(out.stdout.split()[0]) if out.stdout else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--apply", action="store_true", help="remove eligible worktrees")
    ap.add_argument("--base", default="origin/main")
    ap.add_argument("--idle-minutes", type=float, default=60)
    args = ap.parse_args()
    main_tree = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir").strip()).parent
    git("fetch", "--quiet", "--prune", "origin", cwd=main_tree, check=False)
    freed = 0
    for t in worktrees(main_tree):
        why = reasons(t, main_tree, args.base, args.idle_minutes * 60)
        name = t.path.name
        if why:
            print(f"keep    {name:40} {t.branch or '-':40} {'; '.join(why)}")
            continue
        kb = dir_kb(t.path)
        if not args.apply:
            print(f"retire  {name:40} {t.branch or '-':40} {kb / 1048576:.1f} GB (dry run)")
            continue
        link = t.path / SYMLINK_ALLOWED
        if link.is_symlink():
            link.unlink()
        git("worktree", "remove", str(t.path), cwd=main_tree)
        if t.branch:
            git("branch", "-d", t.branch, cwd=main_tree, check=False)
        freed += kb
        print(f"removed {name:40} {t.branch or '-':40} {kb / 1048576:.1f} GB")
    if args.apply:
        print(f"freed about {freed / 1048576:.1f} GB (du, before APFS clone sharing)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

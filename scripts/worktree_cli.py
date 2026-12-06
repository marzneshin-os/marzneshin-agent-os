#!/usr/bin/env python3
"""Worktree CLI — Multi-Agent Parallel Execution via Git Worktrees (Boris Cherny Architecture)."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Iterator

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
from lib import clock  # noqa: E402

WORKTREES_DIR = REPO_ROOT / ".worktrees"
_LOCK_FILE = WORKTREES_DIR / ".worktree.lock"
_TRANSIENT_GIT_ERRORS = ("commondir", "index.lock", "unable to create", "already locked")


def run_git(args: list[str], cwd: Path | None = None) -> tuple[int, str, str]:
    res = subprocess.run(
        ["git"] + args,
        cwd=str(cwd or REPO_ROOT),
        capture_output=True,
        text=True,
    )
    return res.returncode, res.stdout.strip(), res.stderr.strip()


@contextlib.contextmanager
def _worktree_lock(*, worktrees_dir: Path = WORKTREES_DIR, max_wait_attempts: int = 8) -> Iterator[None]:
    """Serialize concurrent worktree creation (fixes v2.1.335 commondir race)."""
    worktrees_dir.mkdir(parents=True, exist_ok=True)
    lock_path = worktrees_dir / ".worktree.lock"
    acquired = False
    for attempt in range(max_wait_attempts):
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                os.write(fd, f"{os.getpid()} {clock.iso()}\n".encode("utf-8"))
            finally:
                os.close(fd)
            acquired = True
            break
        except FileExistsError:
            clock.sleep(0.15 * (attempt + 1))
    if not acquired:
        raise RuntimeError(f"worktree lock busy at {lock_path}; concurrent creation timed out")
    try:
        yield
    finally:
        try:
            lock_path.unlink(missing_ok=True)
        except OSError:
            pass


def _is_transient_commondir_error(stderr: str) -> bool:
    low = (stderr or "").lower()
    return any(tok in low for tok in _TRANSIENT_GIT_ERRORS)


def cmd_create(branch: str, base: str = "main", *, retries: int = 3) -> int:
    WORKTREES_DIR.mkdir(exist_ok=True)
    target = WORKTREES_DIR / branch
    if target.exists():
        print(f"[!] Worktree path already exists: {target}")
        return 1

    # Ensure parent directories exist for slashed branch names like evo/evo-5516be88f9
    target.parent.mkdir(parents=True, exist_ok=True)

    print(f"[*] Creating worktree for branch '{branch}' at {target}...")
    with _worktree_lock(worktrees_dir=WORKTREES_DIR):
        last_err = ""
        created = False
        for attempt in range(max(1, retries)):
            code, _stdout, stderr = run_git(["worktree", "add", "-b", branch, str(target), base])
            if code == 0:
                created = True
                break
            if _is_transient_commondir_error(stderr) and attempt + 1 < retries:
                last_err = stderr
                clock.sleep(0.25 * (attempt + 1))
                continue
            # Maybe branch already exists? Try without -b
            code2, _stdout2, stderr2 = run_git(["worktree", "add", str(target), branch])
            if code2 == 0:
                created = True
                break
            last_err = stderr or stderr2
            if _is_transient_commondir_error(last_err) and attempt + 1 < retries:
                clock.sleep(0.25 * (attempt + 1))
                continue
            break

        if not created:
            print(f"[x] Error creating worktree: {last_err}")
            return 1

    # Link or copy essential files if present
    for fname in [".env", ".env.local"]:
        src = REPO_ROOT / fname
        dst = target / fname
        if src.exists() and not dst.exists():
            try:
                shutil.copy2(src, dst)
            except Exception:
                pass

    print(f"[+] Worktree created successfully at: {target}")
    print("[*] To launch an isolated subagent or terminal session:")
    print(f"    cd {target}")
    return 0


def cmd_list(as_json: bool = False) -> int:
    code, stdout, stderr = run_git(["worktree", "list", "--porcelain"])
    if code != 0:
        print(f"[x] Git worktree list failed: {stderr}")
        return 1

    worktrees = []
    current: dict[str, str] = {}
    for line in stdout.splitlines():
        if not line.strip():
            if current:
                worktrees.append(current)
                current = {}
            continue
        parts = line.split(maxsplit=1)
        if len(parts) == 2:
            current[parts[0]] = parts[1]
        elif len(parts) == 1:
            current[parts[0]] = "true"
    if current:
        worktrees.append(current)

    if as_json:
        print(json.dumps(worktrees, indent=2))
        return 0

    print("=" * 70)
    print("  Active Git Worktrees (Boris Cherny Parallelism Architecture)")
    print("=" * 70)
    for wt in worktrees:
        path = wt.get("worktree", "")
        branch = wt.get("branch", "detached")
        head = wt.get("HEAD", "")[:8]
        is_bare = "bare" in wt
        status = (
            "BARE" if is_bare else ("MAIN" if path == str(REPO_ROOT) else "WORKTREE")
        )
        print(f"[{status}] {branch} ({head}) -> {path}")
    print("=" * 70)
    return 0


def cmd_remove(branch: str, force: bool = False, delete_branch: bool = False) -> int:
    target = WORKTREES_DIR / branch
    if not target.exists():
        print(f"[!] Worktree path does not exist: {target}")
        return 1

    print(f"[*] Removing worktree '{branch}' at {target}...")
    args = ["worktree", "remove", str(target)]
    if force:
        args.append("--force")
    code, _stdout, stderr = run_git(args)
    if code != 0:
        print(f"[x] Failed to remove worktree: {stderr}")
        return 1

    if delete_branch:
        b_flag = "-D" if force else "-d"
        run_git(["branch", b_flag, branch])

    print(f"[+] Worktree '{branch}' removed successfully.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Git Worktree Manager for Multi-Agent Parallelism"
    )
    sub = parser.add_subparsers(dest="action", required=True)

    create_p = sub.add_parser("create", help="Create new worktree for branch")
    create_p.add_argument("branch", help="Branch name")
    create_p.add_argument("--base", default="main", help="Base branch (default: main)")

    list_p = sub.add_parser("list", help="List active worktrees")
    list_p.add_argument("--json", action="store_true", help="Output JSON")

    remove_p = sub.add_parser("remove", help="Remove existing worktree")
    remove_p.add_argument("branch", help="Branch name")
    remove_p.add_argument("--force", "-f", action="store_true", help="Force removal")
    remove_p.add_argument("--delete-branch", action="store_true", help="Also delete local git branch (rollback)")

    args = parser.parse_args()
    if args.action == "create":
        return cmd_create(args.branch, args.base)
    elif args.action == "list":
        return cmd_list(args.json)
    elif args.action == "remove":
        return cmd_remove(args.branch, args.force, args.delete_branch)
    return 0


if __name__ == "__main__":
    sys.exit(main())

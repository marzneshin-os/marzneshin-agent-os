#!/usr/bin/env python3
"""Marzneshin Sync Fabric v2 — Zero-Touch Bidirectional Git Sync Engine.

Monitors local workspace and remote origin continuously:
- Inbound (Remote -> Local): safely fast-forwards or stashes+rebases incoming
  commits from origin/<base> without losing local work; fails closed on conflict.
- Outbound (Local -> Remote): validates changes via Two-Key Gate, snapshots the
  verified tree into an ephemeral shadow index (never mutating local HEAD or
  staging index), pushes to origin:autosync/<host>-<branch>, and optionally
  opens/updates an auto-merge PR via GitHub CLI (`gh`).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

if __package__:
    from .killswitch_state import PAUSED, RUNNING, STOPPED, read_verdict
    from .lib.clock import RealClock
    from .sensitive_paths import is_sensitive_path
else:
    from killswitch_state import PAUSED, RUNNING, STOPPED, read_verdict
    from lib.clock import RealClock
    from sensitive_paths import is_sensitive_path

_CLOCK = RealClock()

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
STATE_DIR = PROJECT_ROOT / "state"
STATUS_FILE = STATE_DIR / "SYNC_STATUS.json"
LOG_FILE = STATE_DIR / "sync_fabric.log"

_REMOTE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_PROTECTED_BRANCHES = {"main", "master", "develop", "production"}
_TRANSIENT_PREFIXES = (
    ".gravitas/",
    ".agents/plugins/gravitas-antigravity/.gravitas/",
    "graphify-out/",
    "state/SYNC_STATUS.json",
    "state/sync_fabric.log",
    "state/sync_fabric.pid",
    "state/sync_fabric.lock",
    "state/DAEMON_STATUS.json",
    "state/daemon.log",
    "state/events/",
    ".k3_doctor_probe",
)
_WATCH_EXCLUDE_DIRS = {
    ".git",
    "node_modules",
    "dist",
    "data",
    "coverage",
    ".gravitas",
    "graphify-out",
    "__pycache__",
}


class SyncFabricError(RuntimeError):
    pass


class SyncLock:
    """Atomic file lock preventing concurrent sync_fabric processes from racing on git state."""

    def __init__(self, lock_path: Path):
        self.lock_path = Path(lock_path)
        self._acquired = False

    def __enter__(self) -> "SyncLock":
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(str(self.lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(f"{os.getpid()}\n")
                self._acquired = True
                return self
            except FileExistsError:
                try:
                    age = _CLOCK.now().timestamp() - self.lock_path.stat().st_mtime
                    if age > 600:
                        self.lock_path.unlink(missing_ok=True)
                        continue
                except OSError:
                    continue
                raise SyncFabricError("another sync_fabric cycle is currently running")
        raise SyncFabricError("could not acquire sync_fabric lock")

    def __exit__(self, exc_type, exc, tb) -> None:
        if self._acquired:
            try:
                self.lock_path.unlink(missing_ok=True)
            except OSError:
                pass
            self._acquired = False


def utc_now() -> str:
    return _CLOCK.now().isoformat()


def log(msg: str, log_file: Path = LOG_FILE) -> None:
    line = f"[{utc_now()}] {msg}"
    print(line)
    try:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        with open(log_file, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError:
        pass


def write_status(data: dict, status_file: Path = STATUS_FILE) -> None:
    try:
        status_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = status_file.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, status_file)
    except OSError as error:
        log(f"Failed to write sync status: {error}")


def read_status(status_file: Path = STATUS_FILE) -> dict:
    if not status_file.exists():
        return {}
    try:
        value = json.loads(status_file.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def get_killswitch_verdict(root: Path = PROJECT_ROOT) -> str:
    state_dir = Path(root) / "state"
    return read_verdict(state_dir / "killswitch.json", state_dir / "STATE.json")


def require_running(root: Path, phase: str) -> None:
    verdict = get_killswitch_verdict(root)
    if verdict != RUNNING:
        raise SyncFabricError(f"kill switch is {verdict}; refusing sync {phase}")


def sanitize_slug(raw: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", raw.strip().lower()).strip("-._")
    return slug or "local"


def build_shadow_branch(prefix: str, base_branch: str, host: str | None = None) -> str:
    host_slug = sanitize_slug(host or socket.gethostname())
    base_slug = sanitize_slug(base_branch)
    prefix_slug = sanitize_slug(prefix)
    branch = f"{prefix_slug}/{host_slug}-{base_slug}"
    if branch in _PROTECTED_BRANCHES:
        raise ValueError(f"refusing protected shadow branch {branch!r}")
    return branch


def validate_remote(remote: str) -> str:
    if not isinstance(remote, str) or not _REMOTE_PATTERN.fullmatch(remote):
        raise ValueError(f"invalid git remote name: {remote!r}")
    return remote


def is_transient_path(path: str) -> bool:
    normalized = path.replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    for prefix in _TRANSIENT_PREFIXES:
        if prefix.endswith("/"):
            if normalized.startswith(prefix) or f"/{prefix}" in f"/{normalized}":
                return True
        elif normalized == prefix:
            return True
    return False


def run_cmd(
    command: list[str],
    cwd: Path = PROJECT_ROOT,
    timeout: int = 300,
    env: dict[str, str] | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        command,
        cwd=str(cwd),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=timeout,
        shell=False,
        env=env,
    )
    if check and proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip() or f"exit code {proc.returncode}"
        raise SyncFabricError(f"command {command!r} failed: {detail}")
    return proc


def git(
    args: list[str],
    root: Path = PROJECT_ROOT,
    timeout: int = 120,
    env: dict[str, str] | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess:
    merged_env = dict(os.environ if env is None else env)
    merged_env.setdefault("GIT_TERMINAL_PROMPT", "0")
    merged_env.setdefault("GCM_INTERACTIVE", "never")
    return run_cmd(["git", *args], cwd=root, timeout=timeout, env=merged_env, check=check)


def parse_porcelain_z(output: str) -> list[tuple[str, str]]:
    records = output.split("\0")
    entries: list[tuple[str, str]] = []
    idx = 0
    while idx < len(records):
        rec = records[idx]
        idx += 1
        if not rec:
            continue
        if len(rec) < 4 or rec[2] != " ":
            raise SyncFabricError("malformed git status porcelain output")
        status = rec[:2]
        path = rec[3:]
        entries.append((status, path))
        if "R" in status or "C" in status:
            if idx < len(records) and records[idx]:
                entries.append((status, records[idx]))
            idx += 1
    return entries


def classify_working_tree(root: Path = PROJECT_ROOT) -> tuple[list[tuple[str, str]], list[str]]:
    """Return (syncable_entries, sensitive_paths) from git status."""
    raw = git(["status", "--porcelain=v1", "-z", "--untracked-files=all"], root=root).stdout
    entries = parse_porcelain_z(raw)
    syncable: list[tuple[str, str]] = []
    sensitive: list[str] = []
    for status, path in entries:
        if is_transient_path(path):
            continue
        if is_sensitive_path(path):
            sensitive.append(path)
            continue
        syncable.append((status, path))
    return syncable, sorted(set(sensitive))


def current_branch(root: Path = PROJECT_ROOT) -> str:
    res = git(["rev-parse", "--abbrev-ref", "HEAD"], root=root).stdout.strip()
    return res or "HEAD"


def rev_parse_optional(ref: str, root: Path = PROJECT_ROOT) -> str | None:
    res = git(["rev-parse", "--verify", "--quiet", ref], root=root, check=False)
    if res.returncode != 0:
        return None
    val = res.stdout.strip()
    return val or None


def ahead_behind(local_ref: str, remote_ref: str, root: Path = PROJECT_ROOT) -> tuple[int, int]:
    res = git(["rev-list", "--left-right", "--count", f"{local_ref}...{remote_ref}"], root=root, check=False)
    if res.returncode != 0:
        return (0, 0)
    parts = res.stdout.strip().split()
    if len(parts) != 2:
        return (0, 0)
    return int(parts[0]), int(parts[1])


def run_two_key_gate(root: Path = PROJECT_ROOT) -> tuple[bool, str]:
    gate_script = Path(root) / "scripts" / "two_key_gate.py"
    if gate_script.exists():
        res = run_cmd([sys.executable, str(gate_script), "run"], cwd=root, timeout=600, check=False)
        if res.returncode == 0:
            return True, "Two-Key verification APPROVED"
        tail = (res.stderr.strip() or res.stdout.strip()).splitlines()[-5:]
        return False, " | ".join(tail)

    verify_script = Path(root) / "scripts" / "verify.py"
    if not verify_script.exists():
        return False, "neither scripts/two_key_gate.py nor scripts/verify.py found"
    res = run_cmd([sys.executable, str(verify_script), "--all"], cwd=root, timeout=600, check=False)
    if res.returncode == 0:
        return True, "verify.py --all PASSED"
    tail = (res.stderr.strip() or res.stdout.strip()).splitlines()[-5:]
    return False, " | ".join(tail)


def run_post_pull_hooks(changed_files: list[str], root: Path = PROJECT_ROOT) -> list[str]:
    actions: list[str] = []
    needs_build = any(
        f.startswith("src/") or f in {"package.json", "tsconfig.json", "tsdown.config.ts"}
        for f in changed_files
    )
    if needs_build and (Path(root) / "package.json").exists():
        npm_argv = ["cmd.exe", "/d", "/s", "/c", "npm run build"] if os.name == "nt" else ["npm", "run", "build"]
        res = run_cmd(npm_argv, cwd=root, timeout=180, check=False)
        actions.append("npm_build:ok" if res.returncode == 0 else f"npm_build:fail({res.returncode})")
    if (Path(root) / "graphify-out" / "graph.json").exists() and shutil.which("graphify"):
        res = run_cmd(["graphify", "--update"], cwd=root, timeout=180, check=False)
        actions.append("graphify_update:ok" if res.returncode == 0 else f"graphify_update:fail({res.returncode})")
    return actions


def inbound_sync(
    remote: str,
    base_branch: str,
    root: Path = PROJECT_ROOT,
    dry_run: bool = False,
) -> dict:
    """Pull incoming commits from remote/base_branch safely without losing local work."""
    validate_remote(remote)
    require_running(root, "before inbound fetch")
    git(["fetch", remote, "--quiet"], root=root)

    remote_ref = f"{remote}/{base_branch}"
    remote_sha = rev_parse_optional(remote_ref, root=root)
    if not remote_sha:
        return {"action": "skip", "reason": f"remote ref {remote_ref} not found"}

    branch = current_branch(root)
    if branch != base_branch:
        return {"action": "skip", "reason": f"checked out on {branch!r}, not {base_branch!r}"}

    ahead, behind = ahead_behind("HEAD", remote_ref, root=root)
    if behind == 0:
        return {"action": "up_to_date", "ahead": ahead, "behind": 0}

    if ahead > 0:
        return {
            "action": "diverged_skip",
            "ahead": ahead,
            "behind": behind,
            "remote_sha": remote_sha,
            "conflict_detected": False,
            "detail": f"Branch {base_branch} diverged (ahead {ahead}, behind {behind}); skipping automatic rebase to protect local commits",
        }

    prior = read_status(Path(root) / "state" / "SYNC_STATUS.json")
    prior_inbound = prior.get("inbound") if isinstance(prior.get("inbound"), dict) else {}
    if (
        not dry_run
        and prior_inbound.get("conflict_detected")
        and prior_inbound.get("remote_sha") == remote_sha
    ):
        return {
            "action": "conflict_backoff",
            "conflict_detected": True,
            "remote_sha": remote_sha,
            "detail": "Waiting for manual resolution or new remote commit before retrying inbound sync",
        }

    if dry_run:
        return {"action": "dry_run_pull", "ahead": ahead, "behind": behind, "remote_sha": remote_sha}

    syncable, sensitive = classify_working_tree(root)
    if sensitive:
        raise SyncFabricError(f"sensitive files present in working tree: {', '.join(sensitive)}")

    before_sha = rev_parse_optional("HEAD", root=root) or ""
    tracked_dirty = [entry for entry in syncable if entry[0] != "??"]
    stashed = False
    if tracked_dirty:
        stash_res = git(
            ["stash", "push", "-m", f"marzneshin-sync-fabric-{utc_now()}"],
            root=root,
            check=False,
        )
        if stash_res.returncode != 0:
            raise SyncFabricError(f"failed to stash local edits before inbound pull: {stash_res.stderr.strip()}")
        stashed = "No local changes to save" not in stash_res.stdout

    try:
        pull_res = git(["merge", "--ff-only", remote_ref], root=root, check=False)
        if pull_res.returncode != 0:
            if stashed:
                git(["stash", "pop"], root=root, check=False)
            return {
                "action": "conflict",
                "conflict_detected": True,
                "remote_sha": remote_sha,
                "detail": pull_res.stderr.strip() or pull_res.stdout.strip(),
            }
    except Exception:
        if stashed:
            git(["stash", "pop"], root=root, check=False)
        raise

    if stashed:
        pop_res = git(["stash", "pop"], root=root, check=False)
        if pop_res.returncode != 0:
            return {
                "action": "stash_conflict",
                "conflict_detected": True,
                "remote_sha": remote_sha,
                "detail": pop_res.stderr.strip() or pop_res.stdout.strip(),
            }

    after_sha = rev_parse_optional("HEAD", root=root) or ""
    changed = []
    if before_sha and after_sha and before_sha != after_sha:
        diff_res = git(["diff", "--name-only", before_sha, after_sha], root=root, check=False)
        changed = [line.strip() for line in diff_res.stdout.splitlines() if line.strip()]
    post_hooks = run_post_pull_hooks(changed, root=root)

    return {
        "action": "pulled",
        "before_sha": before_sha,
        "after_sha": after_sha,
        "changed_files": len(changed),
        "post_hooks": post_hooks,
        "conflict_detected": False,
    }


def create_shadow_commit(
    root: Path,
    parent_sha: str,
    syncable_entries: list[tuple[str, str]],
    commit_message: str,
) -> tuple[str, str]:
    """Snapshot verified workspace changes into a commit using a temporary GIT_INDEX_FILE.

    Never modifies the user's .git/index, HEAD, or checked-out branch.
    Returns (tree_sha, commit_sha).
    """
    with tempfile.TemporaryDirectory(prefix="marzneshin-sync-idx-") as tmpdir:
        temp_index = Path(tmpdir) / "index"
        env = dict(os.environ)
        env["GIT_INDEX_FILE"] = str(temp_index)

        git(["read-tree", parent_sha], root=root, env=env)

        add_paths: list[str] = []
        remove_paths: list[str] = []
        for status, path in syncable_entries:
            full = Path(root) / path
            if "D" in status and not full.exists():
                remove_paths.append(path)
            elif full.exists() and not full.is_symlink():
                add_paths.append(path)

        if add_paths:
            git(["update-index", "--add", "--replace", "--", *add_paths], root=root, env=env)
        if remove_paths:
            git(["update-index", "--force-remove", "--", *remove_paths], root=root, env=env)

        tree_sha = git(["write-tree"], root=root, env=env).stdout.strip()
        commit_sha = git(
            ["commit-tree", tree_sha, "-p", parent_sha, "-m", commit_message],
            root=root,
            env=env,
        ).stdout.strip()
        return tree_sha, commit_sha


def ensure_auto_merge_pr(
    shadow_branch: str,
    base_branch: str,
    title: str,
    body: str,
    root: Path = PROJECT_ROOT,
) -> dict:
    """Create or update a PR for shadow_branch -> base_branch and enable auto-merge via gh CLI."""
    if not shutil.which("gh"):
        return {"pr_status": "skipped", "reason": "gh CLI not installed"}

    view = run_cmd(
        ["gh", "pr", "view", shadow_branch, "--json", "url,number,state"],
        cwd=root,
        timeout=60,
        check=False,
    )
    pr_url = ""
    if view.returncode == 0:
        try:
            info = json.loads(view.stdout)
            if info.get("state") == "OPEN":
                pr_url = info.get("url", "")
        except json.JSONDecodeError:
            pass

    if not pr_url:
        create = run_cmd(
            [
                "gh", "pr", "create",
                "--head", shadow_branch,
                "--base", base_branch,
                "--title", title,
                "--body", body,
            ],
            cwd=root,
            timeout=60,
            check=False,
        )
        if create.returncode != 0:
            return {"pr_status": "create_failed", "detail": create.stderr.strip() or create.stdout.strip()}
        pr_url = create.stdout.strip()

    merge = run_cmd(
        ["gh", "pr", "merge", shadow_branch, "--auto", "--squash", "--delete-branch"],
        cwd=root,
        timeout=60,
        check=False,
    )
    auto_merge_enabled = merge.returncode == 0
    return {
        "pr_status": "open",
        "pr_url": pr_url,
        "auto_merge_enabled": auto_merge_enabled,
        "merge_note": "" if auto_merge_enabled else (merge.stderr.strip() or merge.stdout.strip()),
    }


def outbound_sync(
    remote: str,
    base_branch: str,
    branch_prefix: str = "autosync",
    mode: str = "pr",
    root: Path = PROJECT_ROOT,
    skip_verify: bool = False,
    dry_run: bool = False,
) -> dict:
    """Verify local changes and push a shadow commit to origin:autosync/<host>-<branch>."""
    validate_remote(remote)
    require_running(root, "before outbound scan")

    syncable, sensitive = classify_working_tree(root)
    if sensitive:
        raise SyncFabricError(f"refusing outbound sync; sensitive paths detected: {', '.join(sensitive)}")
    if not syncable:
        return {"action": "clean", "files": 0}

    shadow_branch = build_shadow_branch(branch_prefix, base_branch)
    if dry_run:
        return {
            "action": "dry_run_push",
            "shadow_branch": shadow_branch,
            "files": len(syncable),
        }

    if not skip_verify:
        passed, detail = run_two_key_gate(root)
        if not passed:
            return {"action": "verification_failed", "detail": detail, "files": len(syncable)}

    require_running(root, "before outbound push")
    git(["fetch", remote, "--quiet"], root=root)

    parent_sha = rev_parse_optional("HEAD", root=root)
    if not parent_sha:
        raise SyncFabricError("cannot resolve HEAD commit")

    remote_shadow_ref = f"{remote}/{shadow_branch}"
    existing_remote_tree = rev_parse_optional(f"{remote_shadow_ref}^{{tree}}", root=root)

    msg = f"chore(autosync): verified snapshot ({len(syncable)} file(s)) at {utc_now()}"
    tree_sha, commit_sha = create_shadow_commit(root, parent_sha, syncable, msg)

    if existing_remote_tree and existing_remote_tree == tree_sha:
        return {
            "action": "unchanged_snapshot",
            "shadow_branch": shadow_branch,
            "tree_sha": tree_sha,
            "files": len(syncable),
        }

    require_running(root, "immediately before git push")
    git(
        ["push", "--no-verify", "--force-with-lease", remote, f"{commit_sha}:refs/heads/{shadow_branch}"],
        root=root,
        timeout=180,
    )

    result: dict = {
        "action": "pushed",
        "shadow_branch": shadow_branch,
        "commit_sha": commit_sha,
        "tree_sha": tree_sha,
        "files": len(syncable),
    }

    if mode == "pr":
        pr_title = f"chore(autosync): verified workspace sync ({shadow_branch})"
        pr_body = (
            "Automated verified snapshot created by **Marzneshin Sync Fabric v2**.\n\n"
            f"- Shadow branch: `{shadow_branch}`\n"
            f"- Base branch: `{base_branch}`\n"
            f"- Files included: `{len(syncable)}`\n"
            f"- Local Two-Key Gate: `{'SKIPPED' if skip_verify else 'APPROVED'}`\n"
        )
        result["pr"] = ensure_auto_merge_pr(shadow_branch, base_branch, pr_title, pr_body, root=root)

    return result


def run_cycle(
    remote: str = "origin",
    base_branch: str = "main",
    branch_prefix: str = "autosync",
    mode: str = "pr",
    enable_pull: bool = True,
    enable_push: bool = True,
    skip_verify: bool = False,
    dry_run: bool = False,
    root: Path = PROJECT_ROOT,
) -> dict:
    status_file = Path(root) / "state" / "SYNC_STATUS.json"
    lock_file = Path(root) / "state" / "sync_fabric.lock"
    summary: dict = {
        "timestamp": utc_now(),
        "remote": remote,
        "base_branch": base_branch,
        "mode": mode,
        "killswitch": get_killswitch_verdict(root),
        "inbound": None,
        "outbound": None,
        "ok": True,
    }
    try:
        with SyncLock(lock_file):
            if enable_pull:
                summary["inbound"] = inbound_sync(remote, base_branch, root=root, dry_run=dry_run)
                if summary["inbound"].get("conflict_detected"):
                    summary["ok"] = False
                    write_status(summary, status_file)
                    return summary
            if enable_push:
                summary["outbound"] = outbound_sync(
                    remote,
                    base_branch,
                    branch_prefix=branch_prefix,
                    mode=mode,
                    root=root,
                    skip_verify=skip_verify,
                    dry_run=dry_run,
                )
                if summary["outbound"].get("action") == "verification_failed":
                    summary["ok"] = False
    except (SyncFabricError, ValueError, OSError, subprocess.TimeoutExpired) as error:
        summary["ok"] = False
        summary["error"] = str(error)

    write_status(summary, status_file)
    return summary


def workspace_fingerprint(root: Path = PROJECT_ROOT) -> dict[str, float]:
    """Fast workspace fingerprint backed by git status (respects .gitignore, near-zero CPU)."""
    syncable, _ = classify_working_tree(root)
    snapshot: dict[str, float] = {}
    for status, rel_path in syncable:
        fpath = Path(root) / rel_path
        try:
            snapshot[f"{status}:{rel_path}"] = fpath.stat().st_mtime
        except OSError:
            snapshot[f"{status}:{rel_path}"] = -1.0
    return snapshot


def watch_loop(args: argparse.Namespace) -> int:
    log("=" * 60)
    log("  MARZNESHIN SYNC FABRIC v2 — BIDIRECTIONAL DAEMON STARTED")
    log("=" * 60)
    log(f"Remote={args.remote} Base={args.base} Mode={args.mode} Interval={args.interval}s Debounce={args.debounce}s")

    last_snap = workspace_fingerprint(PROJECT_ROOT)
    pending_since: float | None = None
    last_inbound = 0.0

    try:
        while True:
            verdict = get_killswitch_verdict(PROJECT_ROOT)
            if verdict == STOPPED:
                log("Kill switch STOPPED — exiting Sync Fabric cleanly.")
                write_status({"daemon": "stopped_by_killswitch", "timestamp": utc_now()})
                return 0
            if verdict == PAUSED:
                write_status({"daemon": "paused_by_killswitch", "timestamp": utc_now()})
                _CLOCK.sleep(args.poll_interval)
                continue

            now = _CLOCK.now().timestamp()
            if not args.no_pull and (now - last_inbound >= args.interval):
                last_inbound = now
                res = run_cycle(
                    remote=args.remote,
                    base_branch=args.base,
                    branch_prefix=args.branch_prefix,
                    mode=args.mode,
                    enable_pull=True,
                    enable_push=False,
                    dry_run=args.dry_run,
                )
                log(f"Inbound check: {json.dumps(res.get('inbound'))}")

            current_snap = workspace_fingerprint(PROJECT_ROOT)
            if current_snap != last_snap:
                last_snap = current_snap
                pending_since = now
                log("Workspace change detected — waiting for debounce window...")

            if not args.no_push and pending_since and (now - pending_since >= args.debounce):
                pending_since = None
                res = run_cycle(
                    remote=args.remote,
                    base_branch=args.base,
                    branch_prefix=args.branch_prefix,
                    mode=args.mode,
                    enable_pull=False,
                    enable_push=True,
                    skip_verify=args.skip_verify,
                    dry_run=args.dry_run,
                )
                log(f"Outbound sync: {json.dumps(res.get('outbound') or res.get('error'))}")

            _CLOCK.sleep(args.poll_interval)
    except KeyboardInterrupt:
        log("Sync Fabric received SIGINT — shutting down cleanly.")
        write_status({"daemon": "stopped", "timestamp": utc_now()})
        return 0


def cmd_bootstrap(args: argparse.Namespace) -> int:
    """Verify GitHub CLI auth and configure repo auto-merge + delete-branch-on-merge."""
    report: dict = {"gh_installed": bool(shutil.which("gh")), "gh_authenticated": False}
    if not report["gh_installed"]:
        print(json.dumps(report, indent=2))
        return 1

    auth = run_cmd(["gh", "auth", "status"], cwd=PROJECT_ROOT, timeout=30, check=False)
    report["gh_authenticated"] = auth.returncode == 0
    report["gh_auth_detail"] = (auth.stdout.strip() or auth.stderr.strip())[:400]
    if not report["gh_authenticated"]:
        print(json.dumps(report, indent=2))
        return 1

    view = run_cmd(
        ["gh", "repo", "view", "--json", "nameWithOwner,autoMergeAllowed,deleteBranchOnMerge"],
        cwd=PROJECT_ROOT,
        timeout=30,
        check=False,
    )
    if view.returncode == 0:
        try:
            repo_info = json.loads(view.stdout)
        except json.JSONDecodeError:
            repo_info = {}
        report["repo"] = repo_info.get("nameWithOwner")
        report["before"] = {
            "autoMergeAllowed": repo_info.get("autoMergeAllowed"),
            "deleteBranchOnMerge": repo_info.get("deleteBranchOnMerge"),
        }
        if not repo_info.get("autoMergeAllowed") or not repo_info.get("deleteBranchOnMerge"):
            edit = run_cmd(
                ["gh", "repo", "edit", "--enable-auto-merge", "--delete-branch-on-merge"],
                cwd=PROJECT_ROOT,
                timeout=30,
                check=False,
            )
            report["repo_edit_ok"] = edit.returncode == 0
            if edit.returncode != 0:
                report["repo_edit_error"] = (edit.stderr.strip() or edit.stdout.strip())[:300]
        else:
            report["repo_edit_ok"] = True

    print(json.dumps(report, indent=2))
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    syncable, sensitive = classify_working_tree(PROJECT_ROOT)
    branch = current_branch(PROJECT_ROOT)
    remote_ref = f"{args.remote}/{args.base}"
    ahead, behind = ahead_behind("HEAD", remote_ref, root=PROJECT_ROOT)
    payload = {
        "branch": branch,
        "remote_ref": remote_ref,
        "ahead": ahead,
        "behind": behind,
        "dirty_syncable_files": len(syncable),
        "sensitive_files_blocking": sensitive,
        "killswitch": get_killswitch_verdict(PROJECT_ROOT),
        "shadow_branch": build_shadow_branch(args.branch_prefix, args.base),
        "last_status": read_status(),
    }
    print(json.dumps(payload, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Marzneshin Sync Fabric v2 — Bidirectional Auto-Sync")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--remote", default="origin", help="Git remote name (default: origin)")
        p.add_argument("--base", default="main", help="Base branch name (default: main)")
        p.add_argument("--branch-prefix", default="autosync", help="Shadow branch prefix (default: autosync)")

    p_status = sub.add_parser("status", help="Show live bidirectional sync status")
    add_common(p_status)

    sub.add_parser("bootstrap", help="Verify gh auth and enable GitHub repo auto-merge settings")

    p_once = sub.add_parser("once", help="Run a single bidirectional sync cycle")
    add_common(p_once)
    p_once.add_argument("--mode", choices=["pr", "push-only"], default="pr")
    p_once.add_argument("--no-pull", action="store_true")
    p_once.add_argument("--no-push", action="store_true")
    p_once.add_argument("--skip-verify", action="store_true")
    p_once.add_argument("--dry-run", action="store_true")

    p_watch = sub.add_parser("watch", help="Run continuous always-alive bidirectional sync daemon")
    add_common(p_watch)
    p_watch.add_argument("--mode", choices=["pr", "push-only"], default="pr")
    p_watch.add_argument("--interval", type=int, default=45, help="Inbound remote check interval seconds")
    p_watch.add_argument("--debounce", type=int, default=8, help="Outbound quiet period seconds")
    p_watch.add_argument("--poll-interval", type=int, default=3, help="Local filesystem poll seconds")
    p_watch.add_argument("--no-pull", action="store_true")
    p_watch.add_argument("--no-push", action="store_true")
    p_watch.add_argument("--skip-verify", action="store_true")
    p_watch.add_argument("--dry-run", action="store_true")

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "status":
        return cmd_status(args)
    if args.command == "bootstrap":
        return cmd_bootstrap(args)
    if args.command == "once":
        result = run_cycle(
            remote=args.remote,
            base_branch=args.base,
            branch_prefix=args.branch_prefix,
            mode=args.mode,
            enable_pull=not args.no_pull,
            enable_push=not args.no_push,
            skip_verify=args.skip_verify,
            dry_run=args.dry_run,
        )
        print(json.dumps(result, indent=2))
        return 0 if result.get("ok") else 1
    return watch_loop(args)


if __name__ == "__main__":
    sys.exit(main())

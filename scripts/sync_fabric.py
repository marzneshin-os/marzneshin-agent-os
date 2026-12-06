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
import fnmatch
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
    from .lib import readme_sync
    from .lib.clock import RealClock
    from .sensitive_paths import is_sensitive_path
else:
    from killswitch_state import PAUSED, RUNNING, STOPPED, read_verdict
    from lib import readme_sync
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
    ".v2c/",
    ".video_agent/",
    "tmpwebapp-node-modulesprepare.log",
    "graphify-out/",
    "state/SYNC_STATUS.json",
    "state/sync_fabric.log",
    "state/sync_fabric.pid",
    "state/sync_fabric.lock",
    "state/DAEMON_STATUS.json",
    "state/daemon.log",
    "state/logs/",
    "state/events/",
    ".k3_doctor_probe",
)
_TRANSIENT_GLOBS = (
    "state/a2a/inbox/orchestrator/autonomy_review_test-*.json",
)
_DERIVED_STATE_EXACT = frozenset(
    {
        "state/STATE.json",
        "state/KILL",
        "state/KILL.heartbeat.json",
        "state/intel/seen_hashes.json",
    }
)
_DERIVED_STATE_PREFIXES = ("state/events/", "state/intel/digests/")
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
            if normalized == prefix[:-1] or normalized.startswith(prefix) or f"/{prefix}" in f"/{normalized}":
                return True
        elif normalized == prefix:
            return True
    for pattern in _TRANSIENT_GLOBS:
        if fnmatch.fnmatch(normalized, pattern):
            return True
    return False


def _is_wsl_drvfs(root: Path = PROJECT_ROOT) -> bool:
    """Return True when running on Linux/WSL against a Windows /mnt/<drive> 9P mount."""
    if os.name == "nt":
        return False
    try:
        resolved = str(Path(root).resolve())
    except OSError:
        resolved = str(root)
    return bool(re.match(r"^/mnt/[a-zA-Z](/|$)", resolved))


def is_derived_state_path(path: str) -> bool:
    """Return True strictly for derived/rebuildable state paths safe to auto-resolve."""
    normalized = path.replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    if normalized in _DERIVED_STATE_EXACT:
        return True
    return any(normalized.startswith(prefix) for prefix in _DERIVED_STATE_PREFIXES)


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


def classify_working_tree(
    root: Path = PROJECT_ROOT,
    untracked_mode: str = "all",
) -> tuple[list[tuple[str, str]], list[str]]:
    """Return (syncable_entries, sensitive_paths) from git status."""
    raw = git(
        ["--no-optional-locks", "status", "--porcelain=v1", "-z", f"--untracked-files={untracked_mode}"],
        root=root,
    ).stdout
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


def list_unpushed_commits(
    remote_ref: str,
    head_ref: str = "HEAD",
    root: Path = PROJECT_ROOT,
) -> tuple[list[str], list[str]]:
    """Classify commits ahead of remote_ref via `git cherry`.

    Returns (unique_local_shas, equivalent_shas):
    - unique_local_shas ('+'): commits not patch-equivalent to anything in remote_ref
    - equivalent_shas ('-'): commits patch-equivalent to commits already in remote_ref
    """
    res = git(["cherry", remote_ref, head_ref], root=root, check=False)
    if res.returncode != 0:
        return ([], [])
    unique: list[str] = []
    equivalent: list[str] = []
    for raw_line in res.stdout.splitlines():
        line = raw_line.strip()
        if line.startswith("+ "):
            unique.append(line[2:].strip())
        elif line.startswith("- "):
            equivalent.append(line[2:].strip())
    return unique, equivalent


def _local_commit_paths_match_remote(remote_ref: str, root: Path = PROJECT_ROOT) -> bool:
    """Return True if every path modified in merge_base..HEAD has the exact same blob/absence in remote_ref.

    Handles multi-commit local sequences that were squash-merged into remote_ref.
    """
    mb_res = git(["merge-base", "HEAD", remote_ref], root=root, check=False)
    if mb_res.returncode != 0 or not mb_res.stdout.strip():
        return False
    merge_base = mb_res.stdout.strip()
    diff_res = git(["diff", "--name-only", "-z", merge_base, "HEAD"], root=root, check=False)
    if diff_res.returncode != 0:
        return False
    paths = [p for p in diff_res.stdout.split("\0") if p]
    if not paths:
        return False
    for rel_path in paths:
        head_blob = rev_parse_optional(f"HEAD:{rel_path}", root=root)
        remote_blob = rev_parse_optional(f"{remote_ref}:{rel_path}", root=root)
        if head_blob != remote_blob:
            return False
    return True


def _commit_range_sensitive_paths(remote_ref: str, root: Path = PROJECT_ROOT) -> list[str]:
    """Return any sensitive paths touched in merge_base(HEAD, remote_ref)..HEAD."""
    mb_res = git(["merge-base", "HEAD", remote_ref], root=root, check=False)
    if mb_res.returncode != 0 or not mb_res.stdout.strip():
        return []
    merge_base = mb_res.stdout.strip()
    diff_res = git(["diff", "--name-only", "-z", merge_base, "HEAD"], root=root, check=False)
    if diff_res.returncode != 0:
        return []
    paths = [p for p in diff_res.stdout.split("\0") if p]
    return sorted({p for p in paths if is_sensitive_path(p)})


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


def compute_backoff_seconds(consecutive_failures: int, base_s: int = 15, max_s: int = 300) -> int:
    """Deterministic exponential backoff for transient network/gate failures."""
    if consecutive_failures <= 0:
        return 0
    return min(max_s, base_s * (2 ** (consecutive_failures - 1)))


def _sync_readme_if_managed(root: Path, changed_paths: list[str]) -> dict:
    """Auto-sync deterministic README blocks if README.md has managed markers,
    and compute the Executive Change-Impact verdict for the current change set."""
    impact = readme_sync.analyze_change_impact(changed_paths)
    readme_file = Path(root) / "README.md"
    result: dict = {
        "managed": False,
        "updated": False,
        "changed_sections": [],
        "verdict": impact["verdict"],
        "executive_review_sections": impact["executive_review_sections"],
        "auto_sync_sections": impact["auto_sync_sections"],
        "strategic_pillars": impact["strategic_pillars"],
        "needs_executive_action": impact["needs_executive_action"],
    }
    if not readme_file.is_file():
        return result
    try:
        text = readme_file.read_text(encoding="utf-8")
    except OSError:
        return result
    if "<!-- AUTO:BADGES:START -->" not in text:
        return result

    result["managed"] = True
    upd = readme_sync.update_readme(root)
    result["updated"] = bool(upd.get("updated"))
    result["changed_sections"] = list(upd.get("changed_sections", []))
    result["ok"] = bool(upd.get("ok"))
    if upd.get("problems"):
        result["problems"] = list(upd["problems"])
    return result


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
    if (Path(root) / "README.md").is_file():
        chk = readme_sync.check_readme(root)
        if not chk.get("missing_markers"):
            actions.append("readme_check:ok" if chk["ok"] else f"readme_check:drift({','.join(chk['drifted_sections'])})")
    return actions


def _list_unmerged_paths(root: Path) -> list[str]:
    res = git(["diff", "--name-only", "-z", "--diff-filter=U"], root=root, check=False)
    if res.returncode != 0 or not res.stdout:
        return []
    return [p for p in res.stdout.split("\0") if p]


def _resolve_derived_state_conflicts(paths: list[str], root: Path) -> list[str]:
    """Accept HEAD (origin/main) for derived state paths and drop the conflicted stash."""
    resolved: list[str] = []
    for rel_path in paths:
        if rev_parse_optional(f"HEAD:{rel_path}", root=root) is not None:
            git(["checkout", "HEAD", "--", rel_path], root=root)
        else:
            git(["rm", "-f", "--", rel_path], root=root)
        resolved.append(rel_path)
    if rev_parse_optional("refs/stash", root=root):
        git(["stash", "drop", "stash@{0}"], root=root, check=False)
    return resolved


def _rebuild_derived_state(root: Path) -> list[str]:
    """Rebuild derived state files via killswitch reconcile and event compaction."""
    actions: list[str] = []
    ks_script = Path(root) / "scripts" / "killswitch.py"
    if ks_script.exists():
        res = run_cmd([sys.executable, str(ks_script), "reconcile"], cwd=root, timeout=60, check=False)
        actions.append("killswitch_reconcile:ok" if res.returncode == 0 else f"killswitch_reconcile:fail({res.returncode})")
    compact_script = Path(root) / "scripts" / "compact.py"
    if compact_script.exists():
        res = run_cmd([sys.executable, str(compact_script)], cwd=root, timeout=60, check=False)
        actions.append("compact:ok" if res.returncode == 0 else f"compact:fail({res.returncode})")
    return actions


def _reconcile_identical_working_tree(root: Path) -> list[str]:
    """Clean phantom dirty entries whose working tree content is identical to HEAD.

    Preserves any genuinely distinct local edits.
    """
    git(["update-index", "-q", "--refresh"], root=root, check=False)
    raw = git(["status", "--porcelain=v1", "-z", "--untracked-files=all"], root=root, check=False).stdout
    if not raw:
        return []
    cleaned: list[str] = []
    for status, rel_path in parse_porcelain_z(raw):
        if "U" in status or status in ("AA", "DD"):
            continue
        head_blob = rev_parse_optional(f"HEAD:{rel_path}", root=root)
        local_path = Path(root) / rel_path
        if head_blob is None:
            if not local_path.exists() and status != "??":
                git(["reset", "-q", "HEAD", "--", rel_path], root=root, check=False)
                cleaned.append(rel_path)
            continue
        if not local_path.is_file() or local_path.is_symlink():
            continue
        local_blob_res = git(["hash-object", "--", rel_path], root=root, check=False)
        if local_blob_res.returncode == 0 and local_blob_res.stdout.strip() == head_blob:
            git(["reset", "-q", "HEAD", "--", rel_path], root=root, check=False)
            git(["checkout", "HEAD", "--", rel_path], root=root, check=False)
            cleaned.append(rel_path)
    if cleaned:
        git(["update-index", "-q", "--refresh"], root=root, check=False)
    return cleaned


def inbound_sync(
    remote: str,
    base_branch: str,
    root: Path = PROJECT_ROOT,
    dry_run: bool = False,
) -> dict:
    """Pull incoming commits from remote/base_branch safely without losing local work."""
    validate_remote(remote)
    require_running(root, "before inbound fetch")
    git(["fetch", remote, "--prune", "--quiet"], root=root)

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

    reconcile_equivalent = False
    equivalent_commits = 0
    if ahead > 0:
        unique_local, equivalent_local = list_unpushed_commits(remote_ref, "HEAD", root=root)
        patch_equiv = (not unique_local and bool(equivalent_local)) or _local_commit_paths_match_remote(
            remote_ref, root=root
        )
        if not patch_equiv:
            return {
                "action": "diverged_skip",
                "ahead": ahead,
                "behind": behind,
                "unique_local_commits": len(unique_local),
                "remote_sha": remote_sha,
                "conflict_detected": False,
                "detail": (
                    f"Branch {base_branch} diverged (ahead {ahead}, behind {behind}, "
                    f"unique_local={len(unique_local)}); skipping automatic rebase to protect local commits"
                ),
            }
        reconcile_equivalent = True
        equivalent_commits = len(equivalent_local) or ahead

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
        dry_res: dict = {
            "action": "dry_run_reconcile_equivalent" if reconcile_equivalent else "dry_run_pull",
            "ahead": ahead,
            "behind": behind,
            "remote_sha": remote_sha,
        }
        if reconcile_equivalent:
            dry_res["equivalent_commits"] = equivalent_commits
        return dry_res

    syncable, sensitive = classify_working_tree(root)
    if sensitive:
        raise SyncFabricError(f"sensitive files present in working tree: {', '.join(sensitive)}")

    before_sha = rev_parse_optional("HEAD", root=root) or ""
    raw_status = git(["status", "--porcelain=v1", "-z", "--untracked-files=all"], root=root).stdout
    all_entries = parse_porcelain_z(raw_status)
    tracked_dirty = [
        entry
        for entry in all_entries
        if entry[0] != "??" and (not is_transient_path(entry[1]) or is_derived_state_path(entry[1]))
    ]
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

    # Pass 1: inspect all candidate untracked files while `.gitattributes` remains
    # on disk so `git hash-object` applies line-ending/text filters consistently.
    # Also handle untracked derived-state files (e.g. daily intel digests / events)
    # that collide with incoming remote_ref commits (remote wins, with full rollback).
    matched_identical_untracked: list[tuple[Path, bytes, str]] = []
    for status, rel_path in all_entries:
        if status != "??":
            continue
        remote_blob = rev_parse_optional(f"{remote_ref}:{rel_path}", root=root)
        if not remote_blob:
            continue
        local_path = Path(root) / rel_path
        if not local_path.is_file() or local_path.is_symlink():
            continue
        if is_derived_state_path(rel_path):
            matched_identical_untracked.append((local_path, local_path.read_bytes(), rel_path))
            continue
        local_blob_res = git(["hash-object", "--", rel_path], root=root, check=False)
        if local_blob_res.returncode == 0 and local_blob_res.stdout.strip() == remote_blob:
            matched_identical_untracked.append((local_path, local_path.read_bytes(), rel_path))

    # Pass 2: unlink collected files after all hash-object checks finish,
    # preserving rollback on unlink/merge failure.
    removed_identical_untracked: list[tuple[Path, bytes, str]] = []

    def _restore_untracked() -> None:
        for local_path, content, _ in removed_identical_untracked:
            local_path.parent.mkdir(parents=True, exist_ok=True)
            local_path.write_bytes(content)

    try:
        for local_path, content, rel_path in matched_identical_untracked:
            local_path.unlink()
            removed_identical_untracked.append((local_path, content, rel_path))

        if reconcile_equivalent:
            pull_res = git(["reset", "--merge", remote_ref], root=root, check=False)
        else:
            pull_res = git(["merge", "--ff-only", remote_ref], root=root, check=False)
        if pull_res.returncode != 0:
            _restore_untracked()
            if stashed:
                git(["stash", "pop"], root=root, check=False)
            return {
                "action": "conflict",
                "conflict_detected": True,
                "remote_sha": remote_sha,
                "detail": pull_res.stderr.strip() or pull_res.stdout.strip(),
            }
    except Exception:
        _restore_untracked()
        if stashed:
            git(["stash", "pop"], root=root, check=False)
        raise

    resolved_derived_conflicts: list[str] = []
    state_rebuild_actions: list[str] = []
    if stashed:
        pop_res = git(["stash", "pop"], root=root, check=False)
        if pop_res.returncode != 0:
            unmerged = _list_unmerged_paths(root)
            if unmerged and all(is_derived_state_path(p) for p in unmerged):
                resolved_derived_conflicts = _resolve_derived_state_conflicts(unmerged, root=root)
                remaining_unmerged = _list_unmerged_paths(root)
                if remaining_unmerged:
                    return {
                        "action": "stash_conflict",
                        "conflict_detected": True,
                        "remote_sha": remote_sha,
                        "detail": f"Unmerged paths remain after derived resolution: {', '.join(remaining_unmerged)}",
                    }
                state_rebuild_actions = _rebuild_derived_state(root)
            else:
                return {
                    "action": "stash_conflict",
                    "conflict_detected": True,
                    "remote_sha": remote_sha,
                    "detail": pop_res.stderr.strip() or pop_res.stdout.strip(),
                }

    cleaned_identical = [rel for _, _, rel in removed_identical_untracked]
    for rel in _reconcile_identical_working_tree(root):
        if rel not in cleaned_identical:
            cleaned_identical.append(rel)

    after_sha = rev_parse_optional("HEAD", root=root) or ""
    changed = []
    if before_sha and after_sha and before_sha != after_sha:
        diff_res = git(["diff", "--name-only", before_sha, after_sha], root=root, check=False)
        changed = [line.strip() for line in diff_res.stdout.splitlines() if line.strip()]
    post_hooks = run_post_pull_hooks(changed, root=root)

    result: dict = {
        "action": "pulled",
        "before_sha": before_sha,
        "after_sha": after_sha,
        "changed_files": len(changed),
        "post_hooks": post_hooks,
        "conflict_detected": False,
    }
    if resolved_derived_conflicts:
        result["resolved_derived_conflicts"] = resolved_derived_conflicts
        result["state_rebuild"] = state_rebuild_actions
    if cleaned_identical:
        result["cleaned_identical_files"] = cleaned_identical
    if reconcile_equivalent:
        result["reconciled_equivalent_commits"] = equivalent_commits
    return result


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


def _github_repo_slug(remote: str, root: Path = PROJECT_ROOT) -> str | None:
    """Extract `owner/repo` from a GitHub remote URL so `gh` skips slow local git scans."""
    res = git(["remote", "get-url", remote], root=root, check=False)
    if res.returncode != 0:
        return None
    url = res.stdout.strip()
    match = re.search(r"github\.com[:/]([^/\s]+/[^/\s]+?)(?:\.git)?$", url)
    return match.group(1) if match else None


def ensure_auto_merge_pr(
    shadow_branch: str,
    base_branch: str,
    title: str,
    body: str,
    root: Path = PROJECT_ROOT,
    remote: str = "origin",
) -> dict:
    """Create or update a PR for shadow_branch -> base_branch and enable auto-merge via gh CLI."""
    if not shutil.which("gh"):
        return {"pr_status": "skipped", "reason": "gh CLI not installed"}

    repo_slug = _github_repo_slug(remote, root=root)
    repo_args = ["--repo", repo_slug] if repo_slug else []

    view = run_cmd(
        ["gh", "pr", "view", shadow_branch, *repo_args, "--json", "url,number,state"],
        cwd=root,
        timeout=120,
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
                *repo_args,
                "--head", shadow_branch,
                "--base", base_branch,
                "--title", title,
                "--body", body,
            ],
            cwd=root,
            timeout=120,
            check=False,
        )
        if create.returncode != 0:
            return {"pr_status": "create_failed", "detail": create.stderr.strip() or create.stdout.strip()}
        pr_url = create.stdout.strip()

    merge = run_cmd(
        ["gh", "pr", "merge", shadow_branch, *repo_args, "--auto", "--squash", "--delete-branch"],
        cwd=root,
        timeout=120,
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
    auto_sync_readme: bool = True,
) -> dict:
    """Verify local changes, auto-sync managed README blocks, and push a shadow
    commit to origin:autosync/<host>-<branch>."""
    validate_remote(remote)
    require_running(root, "before outbound scan")

    syncable, sensitive = classify_working_tree(root)
    if sensitive:
        raise SyncFabricError(f"refusing outbound sync; sensitive paths detected: {', '.join(sensitive)}")

    remote_base_ref = f"{remote}/{base_branch}"
    unique_local: list[str] = []
    if rev_parse_optional(remote_base_ref, root=root):
        ahead, _ = ahead_behind("HEAD", remote_base_ref, root=root)
        if ahead > 0:
            unique_local, _ = list_unpushed_commits(remote_base_ref, "HEAD", root=root)
            if unique_local:
                commit_sensitive = _commit_range_sensitive_paths(remote_base_ref, root=root)
                if commit_sensitive:
                    raise SyncFabricError(
                        f"refusing outbound sync; sensitive paths in unpushed commits: {', '.join(commit_sensitive)}"
                    )

    if not syncable and not unique_local:
        return {"action": "clean", "files": 0}

    readme_report: dict | None = None
    if auto_sync_readme and not dry_run and syncable:
        readme_report = _sync_readme_if_managed(root, [p for _, p in syncable])
        if readme_report.get("updated"):
            # Re-classify so the freshly updated README.md is included in the shadow snapshot.
            syncable, sensitive = classify_working_tree(root)
            if sensitive:
                raise SyncFabricError(f"refusing outbound sync; sensitive paths detected: {', '.join(sensitive)}")

    shadow_branch = build_shadow_branch(branch_prefix, base_branch)
    if dry_run:
        dry_out: dict = {
            "action": "dry_run_push",
            "shadow_branch": shadow_branch,
            "files": len(syncable),
        }
        if unique_local:
            dry_out["unpushed_commits"] = len(unique_local)
        return dry_out

    if not skip_verify:
        passed, detail = run_two_key_gate(root)
        if not passed:
            return {"action": "verification_failed", "detail": detail, "files": len(syncable)}

    require_running(root, "before outbound push")
    git(["fetch", remote, "--prune", "--quiet"], root=root)

    head_sha = rev_parse_optional("HEAD", root=root)
    if not head_sha:
        raise SyncFabricError("cannot resolve HEAD commit")

    remote_base_sha = rev_parse_optional(remote_base_ref, root=root)
    if unique_local:
        parent_sha = head_sha
    else:
        parent_sha = remote_base_sha or head_sha

    remote_shadow_ref = f"refs/remotes/{remote}/{shadow_branch}"
    expected_remote_oid = rev_parse_optional(remote_shadow_ref, root=root) or ""
    existing_remote_tree = rev_parse_optional(f"{remote_shadow_ref}^{{tree}}", root=root)

    if syncable:
        msg = f"chore(autosync): verified snapshot ({len(syncable)} file(s)) at {utc_now()}"
        tree_sha, commit_sha = create_shadow_commit(root, parent_sha, syncable, msg)
    else:
        commit_sha = head_sha
        tree_sha = rev_parse_optional(f"{commit_sha}^{{tree}}", root=root) or ""

    if existing_remote_tree and existing_remote_tree == tree_sha:
        out = {
            "action": "unchanged_snapshot",
            "shadow_branch": shadow_branch,
            "tree_sha": tree_sha,
            "files": len(syncable),
        }
        if unique_local:
            out["unpushed_commits"] = len(unique_local)
        if readme_report is not None:
            out["readme_governance"] = readme_report
        if mode == "pr":
            pr_title = f"chore(autosync): verified workspace sync ({shadow_branch})"
            pr_body = (
                "Automated verified snapshot created by **Marzneshin Sync Fabric v3 (Zero-Touch Automation)**.\n\n"
                f"- Shadow branch: `{shadow_branch}`\n"
                f"- Base branch: `{base_branch}`\n"
                f"- Files included: `{len(syncable)}`\n"
                f"- Local Two-Key Gate: `{'SKIPPED' if skip_verify else 'APPROVED'}`\n"
            )
            out["pr"] = ensure_auto_merge_pr(shadow_branch, base_branch, pr_title, pr_body, root=root, remote=remote)
        return out

    require_running(root, "immediately before git push")
    lease_arg = f"--force-with-lease=refs/heads/{shadow_branch}:{expected_remote_oid}"
    git(
        ["push", "--no-verify", lease_arg, remote, f"{commit_sha}:refs/heads/{shadow_branch}"],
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
    if unique_local:
        result["unpushed_commits"] = len(unique_local)
    if readme_report is not None:
        result["readme_governance"] = readme_report

    if mode == "pr":
        pr_title = f"chore(autosync): verified workspace sync ({shadow_branch})"
        readme_lines = ""
        if readme_report is not None:
            synced = ", ".join(readme_report["changed_sections"]) or "none (already fresh)"
            exec_secs = ", ".join(readme_report["executive_review_sections"]) or "none"
            readme_lines = (
                f"- README Auto-Synced Blocks: `{synced}`\n"
                f"- Executive README Verdict: `{readme_report['verdict']}`\n"
                f"- Executive Review Sections: `{exec_secs}`\n"
            )
        pr_body = (
            "Automated verified snapshot created by **Marzneshin Sync Fabric v3 (Zero-Touch Automation)**.\n\n"
            f"- Shadow branch: `{shadow_branch}`\n"
            f"- Base branch: `{base_branch}`\n"
            f"- Files included: `{len(syncable)}`\n"
            f"- Local Two-Key Gate: `{'SKIPPED' if skip_verify else 'APPROVED'}`\n"
            f"{readme_lines}"
        )
        result["pr"] = ensure_auto_merge_pr(shadow_branch, base_branch, pr_title, pr_body, root=root, remote=remote)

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
    """Fast workspace fingerprint backed by git status (respects .gitignore, low CPU on WSL /mnt/*)."""
    untracked_mode = "normal" if _is_wsl_drvfs(root) else "all"
    syncable, _ = classify_working_tree(root, untracked_mode=untracked_mode)
    snapshot: dict[str, float] = {}
    for status, rel_path in syncable:
        fpath = Path(root) / rel_path
        try:
            snapshot[f"{status}:{rel_path}"] = fpath.stat().st_mtime
        except OSError:
            snapshot[f"{status}:{rel_path}"] = -1.0
    head_sha = rev_parse_optional("HEAD", root=root)
    if head_sha:
        snapshot[f"HEAD:{head_sha}"] = 0.0
    return snapshot


def watch_loop(args: argparse.Namespace) -> int:
    effective_poll = args.poll_interval
    if _is_wsl_drvfs(PROJECT_ROOT) and effective_poll < 15:
        effective_poll = 15
    log("=" * 60)
    log("  MARZNESHIN SYNC FABRIC v3 — ZERO-TOUCH BIDIRECTIONAL DAEMON")
    log("=" * 60)
    log(
        f"Remote={args.remote} Base={args.base} Mode={args.mode} "
        f"Interval={args.interval}s Debounce={args.debounce}s Poll={effective_poll}s"
    )

    last_snap = workspace_fingerprint(PROJECT_ROOT)
    has_dirty = any(not k.startswith("HEAD:") for k in last_snap)
    remote_base_ref = f"{args.remote}/{args.base}"
    initial_ahead = ahead_behind("HEAD", remote_base_ref, root=PROJECT_ROOT)[0] if rev_parse_optional(remote_base_ref, root=PROJECT_ROOT) else 0
    pending_since: float | None = _CLOCK.now().timestamp() if (has_dirty or initial_ahead > 0) else None
    if pending_since is not None:
        log(f"Initial pending sync detected (dirty={sum(1 for k in last_snap if not k.startswith('HEAD:'))}, ahead={initial_ahead}) — scheduling startup outbound sweep...")
    last_inbound = 0.0
    consecutive_failures = 0
    backoff_until = 0.0

    try:
        while True:
            verdict = get_killswitch_verdict(PROJECT_ROOT)
            if verdict == STOPPED:
                log("Kill switch STOPPED — exiting Sync Fabric cleanly.")
                write_status({"version": "3.0", "daemon": "stopped_by_killswitch", "timestamp": utc_now()})
                return 0
            if verdict == PAUSED:
                write_status({"version": "3.0", "daemon": "paused_by_killswitch", "timestamp": utc_now()})
                _CLOCK.sleep(effective_poll)
                continue

            now = _CLOCK.now().timestamp()
            if not args.no_pull and (now - last_inbound >= args.interval) and now >= backoff_until:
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
                if res.get("ok"):
                    consecutive_failures = 0
                    backoff_until = 0.0
                else:
                    consecutive_failures += 1
                    wait_s = compute_backoff_seconds(consecutive_failures)
                    backoff_until = now + wait_s
                    log(f"Inbound failure #{consecutive_failures}; backing off {wait_s}s")
                log(f"Inbound check: {json.dumps(res.get('inbound') or res.get('error'))}")

            current_snap = workspace_fingerprint(PROJECT_ROOT)
            if current_snap != last_snap:
                last_snap = current_snap
                pending_since = now
                # New local edit resets failure backoff so user fixes ship promptly.
                consecutive_failures = 0
                backoff_until = 0.0
                log("Workspace change detected — waiting for debounce window...")

            if (
                not args.no_push
                and pending_since
                and (now - pending_since >= args.debounce)
                and now >= backoff_until
            ):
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
                if res.get("ok"):
                    consecutive_failures = 0
                    backoff_until = 0.0
                else:
                    consecutive_failures += 1
                    wait_s = compute_backoff_seconds(consecutive_failures)
                    backoff_until = now + wait_s
                    log(f"Outbound failure #{consecutive_failures}; backing off {wait_s}s")
                log(f"Outbound sync: {json.dumps(res.get('outbound') or res.get('error'))}")

            _CLOCK.sleep(effective_poll)
    except KeyboardInterrupt:
        log("Sync Fabric received SIGINT — shutting down cleanly.")
        write_status({"version": "3.0", "daemon": "stopped", "timestamp": utc_now()})
        return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    """Comprehensive zero-touch automation readiness & health diagnostic."""
    syncable, sensitive = classify_working_tree(PROJECT_ROOT)
    branch = current_branch(PROJECT_ROOT)
    remote_ref = f"{args.remote}/{args.base}"
    ahead, behind = ahead_behind("HEAD", remote_ref, root=PROJECT_ROOT)
    ks = get_killswitch_verdict(PROJECT_ROOT)
    readme_chk = readme_sync.check_readme(PROJECT_ROOT)
    gh_ok = bool(shutil.which("gh"))
    gh_auth = False
    gh_detail = ""
    if gh_ok:
        try:
            auth = run_cmd(["gh", "auth", "status"], cwd=PROJECT_ROOT, timeout=20, check=False)
            gh_auth = auth.returncode == 0
        except (OSError, subprocess.TimeoutExpired) as exc:
            gh_detail = str(exc)

    checks = {
        "killswitch_running": ks == RUNNING,
        "no_sensitive_files": len(sensitive) == 0,
        "on_base_branch": branch == args.base,
        "readme_fresh": bool(readme_chk.get("ok")),
        "gh_authenticated": gh_auth,
    }
    actions: list[str] = []
    if ks != RUNNING:
        actions.append("Kill switch is not 'running' (fail-closed I12); refresh heartbeat / release killswitch before enabling daemon.")
    if sensitive:
        actions.append(f"Remove or gitignore sensitive paths: {', '.join(sensitive)}")
    if not readme_chk.get("ok"):
        actions.append("Run `python3 scripts/readme_sync.py --update` to clear README drift.")
    if not gh_auth:
        actions.append("Authenticate GitHub CLI (`gh auth login`) for automated PR creation and auto-merge.")

    report = {
        "ok": all(checks.values()),
        "version": "3.0",
        "branch": branch,
        "remote_ref": remote_ref,
        "ahead": ahead,
        "behind": behind,
        "dirty_syncable_files": len(syncable),
        "killswitch": ks,
        "checks": checks,
        "recommended_actions": actions,
    }
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["ok"] else 1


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

    p_doctor = sub.add_parser("doctor", help="Run full zero-touch automation readiness diagnostics")
    add_common(p_doctor)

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
    if args.command == "doctor":
        return cmd_doctor(args)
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

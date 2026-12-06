"""Regression tests for Sync Fabric v3 resilience fixes (stale lease, equivalent divergence, unpushed commits, transient isolation)."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))

import sync_fabric


def _git(args: list[str], cwd: Path) -> str:
    res = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
    )
    return res.stdout.strip()


def _init_repo_pair(tmp: Path) -> tuple[Path, Path]:
    """Create a bare origin repo and a local clone on `main` with a running killswitch."""
    bare = tmp / "origin.git"
    local = tmp / "local"
    bare.mkdir()
    _git(["init", "--bare", "-b", "main"], bare)
    _git(["clone", str(bare), str(local)], tmp)
    _git(["config", "user.email", "test@marzneshin.local"], local)
    _git(["config", "user.name", "Marzneshin Test"], local)
    _git(["checkout", "-B", "main"], local)

    (local / "state").mkdir(parents=True, exist_ok=True)
    (local / "state" / "KILL").write_text("running\n", encoding="utf-8")
    (local / "scripts" / "lib").mkdir(parents=True, exist_ok=True)
    (local / "scripts" / "lib" / "oob_notifier.py").write_text("# base\n", encoding="utf-8")
    (local / "app.txt").write_text("v1\n", encoding="utf-8")

    _git(["add", "."], local)
    _git(["commit", "-m", "initial"], local)
    _git(["push", "-u", "origin", "main"], local)
    return bare, local


class TestSyncFabricResilience(unittest.TestCase):
    def test_outbound_recovers_from_deleted_remote_shadow_branch(self) -> None:
        """Fix 1: Deleting remote autosync branch (post-PR-merge) must not fail with stale info."""
        with tempfile.TemporaryDirectory() as td:
            bare, local = _init_repo_pair(Path(td))
            (local / "app.txt").write_text("v2\n", encoding="utf-8")

            with mock.patch.object(sync_fabric, "get_killswitch_verdict", return_value=sync_fabric.RUNNING):
                first = sync_fabric.outbound_sync(
                    remote="origin",
                    base_branch="main",
                    mode="push-only",
                    root=local,
                    skip_verify=True,
                    auto_sync_readme=False,
                )
                self.assertEqual(first["action"], "pushed")
                shadow = first["shadow_branch"]

                # Simulate GitHub PR auto-merge deleting the remote shadow branch
                # while local still holds the stale refs/remotes/origin/<shadow>.
                _git(["branch", "-D", shadow], bare)
                self.assertIsNotNone(sync_fabric.rev_parse_optional(f"refs/remotes/origin/{shadow}", root=local))

                # Make a new local edit and push again — must prune and succeed without stale info.
                (local / "app.txt").write_text("v3\n", encoding="utf-8")
                second = sync_fabric.outbound_sync(
                    remote="origin",
                    base_branch="main",
                    mode="push-only",
                    root=local,
                    skip_verify=True,
                    auto_sync_readme=False,
                )
                self.assertEqual(second["action"], "pushed")
                remote_sha = _git(["rev-parse", f"refs/heads/{shadow}"], bare)
                self.assertEqual(remote_sha, second["commit_sha"])

    def test_inbound_reconciles_patch_equivalent_commit_preserving_local_edits(self) -> None:
        """Fix 2: Patch-equivalent local commit reconciles cleanly onto origin/main without losing dirty edits."""
        with tempfile.TemporaryDirectory() as td:
            bare, local = _init_repo_pair(Path(td))

            # Second clone represents remote history advancing + cherry-picking the same patch
            other = Path(td) / "other"
            _git(["clone", str(bare), str(other)], Path(td))
            _git(["config", "user.email", "ci@marzneshin.local"], other)
            _git(["config", "user.name", "CI Bot"], other)
            (other / "remote_only.txt").write_text("from remote\n", encoding="utf-8")
            _git(["add", "remote_only.txt"], other)
            _git(["commit", "-m", "remote advance"], other)
            (other / "feature.txt").write_text("shared feature\n", encoding="utf-8")
            _git(["add", "feature.txt"], other)
            _git(["commit", "-m", "feat: shared feature"], other)
            _git(["push", "origin", "main"], other)

            # Local creates patch-equivalent commit on older base -> ahead 1, behind 2
            (local / "feature.txt").write_text("shared feature\n", encoding="utf-8")
            _git(["add", "feature.txt"], local)
            _git(["commit", "-m", "feat: shared feature"], local)

            # Real uncommitted edit to scripts/lib/oob_notifier.py that MUST survive
            (local / "scripts" / "lib" / "oob_notifier.py").write_text("# base\n# local important edit\n", encoding="utf-8")

            with mock.patch.object(sync_fabric, "get_killswitch_verdict", return_value=sync_fabric.RUNNING):
                res = sync_fabric.inbound_sync("origin", "main", root=local)

            self.assertEqual(res["action"], "pulled")
            self.assertFalse(res["conflict_detected"])
            self.assertEqual(res.get("reconciled_equivalent_commits"), 1)
            self.assertEqual(sync_fabric.ahead_behind("HEAD", "origin/main", root=local), (0, 0))
            self.assertEqual(
                (local / "scripts" / "lib" / "oob_notifier.py").read_text(encoding="utf-8"),
                "# base\n# local important edit\n",
            )
            self.assertTrue((local / "remote_only.txt").exists())

    def test_inbound_still_skips_genuine_diverged_local_commit(self) -> None:
        """Fix 2 safety: Non-equivalent local commits must still fail closed with diverged_skip."""
        with tempfile.TemporaryDirectory() as td:
            bare, local = _init_repo_pair(Path(td))
            other = Path(td) / "other"
            _git(["clone", str(bare), str(other)], Path(td))
            _git(["config", "user.email", "ci@marzneshin.local"], other)
            _git(["config", "user.name", "CI Bot"], other)
            (other / "remote_only.txt").write_text("remote\n", encoding="utf-8")
            _git(["add", "remote_only.txt"], other)
            _git(["commit", "-m", "remote commit"], other)
            _git(["push", "origin", "main"], other)

            (local / "unique_local.txt").write_text("only local\n", encoding="utf-8")
            _git(["add", "unique_local.txt"], local)
            _git(["commit", "-m", "unique local commit"], local)

            with mock.patch.object(sync_fabric, "get_killswitch_verdict", return_value=sync_fabric.RUNNING):
                res = sync_fabric.inbound_sync("origin", "main", root=local)

            self.assertEqual(res["action"], "diverged_skip")
            self.assertEqual(res.get("unique_local_commits"), 1)

    def test_outbound_pushes_clean_tree_with_unpushed_local_commit(self) -> None:
        """Fix 3: Clean working tree with ahead>0 unique local commit must push to shadow branch."""
        with tempfile.TemporaryDirectory() as td:
            bare, local = _init_repo_pair(Path(td))
            (local / "committed_only.txt").write_text("hello\n", encoding="utf-8")
            _git(["add", "committed_only.txt"], local)
            _git(["commit", "-m", "local committed work"], local)

            with mock.patch.object(sync_fabric, "get_killswitch_verdict", return_value=sync_fabric.RUNNING):
                res = sync_fabric.outbound_sync(
                    remote="origin",
                    base_branch="main",
                    mode="push-only",
                    root=local,
                    skip_verify=True,
                    auto_sync_readme=False,
                )

            self.assertEqual(res["action"], "pushed")
            self.assertEqual(res.get("unpushed_commits"), 1)
            shadow = res["shadow_branch"]
            remote_sha = _git(["rev-parse", f"refs/heads/{shadow}"], bare)
            self.assertEqual(remote_sha, _git(["rev-parse", "HEAD"], local))

    def test_transient_glob_isolates_test_artifacts_not_ssot(self) -> None:
        """Fix 4: High-churn test artifacts are transient; SSoT files in state/ are NOT."""
        self.assertTrue(
            sync_fabric.is_transient_path(
                "state/a2a/inbox/orchestrator/autonomy_review_test-agent-5_20261206T130738Z.json"
            )
        )
        self.assertFalse(sync_fabric.is_transient_path("state/HANDOFF.md"))
        self.assertFalse(sync_fabric.is_transient_path("state/control-room/tasks.json"))
        self.assertFalse(sync_fabric.is_transient_path("scripts/lib/oob_notifier.py"))


if __name__ == "__main__":
    unittest.main()

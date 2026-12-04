import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import sync_fabric, sync_service


def _git(cwd: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
    )
    return res.stdout.strip()


def _init_repo_pair(base_dir: Path) -> tuple[Path, Path]:
    bare = base_dir / "remote.git"
    local = base_dir / "local"
    bare.mkdir()
    local.mkdir()
    _git(bare, "init", "--bare", "--initial-branch=main")
    _git(local, "init", "--initial-branch=main")
    _git(local, "config", "user.name", "Test Agent")
    _git(local, "config", "user.email", "test@marzneshin.local")
    _git(local, "remote", "add", "origin", str(bare))

    state_dir = local / "state"
    state_dir.mkdir()
    (state_dir / "STATE.json").write_text(
        json.dumps({"kill_switch": {"verdict": "running"}}), encoding="utf-8"
    )
    (local / "README.md").write_text("# initial\n", encoding="utf-8")
    _git(local, "add", ".")
    _git(local, "commit", "-m", "initial commit")
    _git(local, "push", "-u", "origin", "main")
    return local, bare


class SyncFabricSafetyTests(unittest.TestCase):
    def test_shadow_branch_naming_is_sanitized_and_never_protected(self):
        branch = sync_fabric.build_shadow_branch("autosync", "main", host="My Host!01")
        self.assertEqual(branch, "autosync/my-host-01-main")
        self.assertTrue(branch.startswith("autosync/"))

    def test_invalid_remote_rejected(self):
        for bad in ("", "../evil", "origin;rm", "-bad"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                sync_fabric.validate_remote(bad)

    def test_transient_paths_are_excluded(self):
        self.assertTrue(sync_fabric.is_transient_path(".gravitas/sessions/abc/state.json"))
        self.assertTrue(sync_fabric.is_transient_path("state/SYNC_STATUS.json"))
        self.assertTrue(sync_fabric.is_transient_path("graphify-out/graph.json"))
        self.assertFalse(sync_fabric.is_transient_path("src/index.ts"))

    def test_killswitch_fail_closed_blocks_outbound_and_inbound(self):
        with tempfile.TemporaryDirectory() as tmp:
            local, _ = _init_repo_pair(Path(tmp))
            (local / "state" / "killswitch.json").write_text(
                json.dumps({"verdict": "stopped"}), encoding="utf-8"
            )
            res = sync_fabric.run_cycle(root=local, skip_verify=True)
            self.assertFalse(res["ok"])
            self.assertIn("kill switch is stopped", res["error"])

    def test_sensitive_path_blocks_outbound_sync(self):
        with tempfile.TemporaryDirectory() as tmp:
            local, _ = _init_repo_pair(Path(tmp))
            (local / ".env").write_text("SECRET=123\n", encoding="utf-8")
            res = sync_fabric.run_cycle(root=local, enable_pull=False, skip_verify=True)
            self.assertFalse(res["ok"])
            self.assertIn("sensitive paths detected", res["error"])


class SyncFabricEndToEndTests(unittest.TestCase):
    def test_outbound_shadow_commit_pushes_without_mutating_local_head_or_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            local, bare = _init_repo_pair(Path(tmp))
            head_before = _git(local, "rev-parse", "HEAD")
            (local / "feature.txt").write_text("hello high-tech sync\n", encoding="utf-8")

            with patch.object(sync_fabric.socket, "gethostname", return_value="devbox"):
                first = sync_fabric.outbound_sync(
                    "origin", "main", mode="push-only", root=local, skip_verify=True
                )
                second = sync_fabric.outbound_sync(
                    "origin", "main", mode="push-only", root=local, skip_verify=True
                )

            self.assertEqual(first["action"], "pushed")
            self.assertEqual(first["shadow_branch"], "autosync/devbox-main")
            self.assertEqual(second["action"], "unchanged_snapshot")

            # Local HEAD and branch must remain completely untouched
            self.assertEqual(_git(local, "rev-parse", "HEAD"), head_before)
            self.assertEqual(_git(local, "rev-parse", "--abbrev-ref", "HEAD"), "main")
            # Remote shadow branch contains the new file
            remote_content = _git(bare, "show", "refs/heads/autosync/devbox-main:feature.txt")
            self.assertEqual(remote_content, "hello high-tech sync")

    def test_inbound_fast_forwards_remote_commits_to_local_main(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            local, bare = _init_repo_pair(base)
            peer = base / "peer"
            _git(base, "clone", str(bare), str(peer))
            _git(peer, "config", "user.name", "Peer Bot")
            _git(peer, "config", "user.email", "peer@marzneshin.local")
            (peer / "remote_update.txt").write_text("from remote\n", encoding="utf-8")
            _git(peer, "add", "remote_update.txt")
            _git(peer, "commit", "-m", "remote update")
            _git(peer, "push", "origin", "main")

            res = sync_fabric.inbound_sync("origin", "main", root=local)
            self.assertEqual(res["action"], "pulled")
            self.assertFalse(res["conflict_detected"])
            self.assertEqual((local / "remote_update.txt").read_text(encoding="utf-8"), "from remote\n")

    def test_inbound_conflict_fails_closed_and_preserves_local_work(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            local, bare = _init_repo_pair(base)
            peer = base / "peer"
            _git(base, "clone", str(bare), str(peer))
            _git(peer, "config", "user.name", "Peer Bot")
            _git(peer, "config", "user.email", "peer@marzneshin.local")
            (peer / "README.md").write_text("remote line\n", encoding="utf-8")
            _git(peer, "add", "README.md")
            _git(peer, "commit", "-m", "remote readme edit")
            _git(peer, "push", "origin", "main")

            # Make conflicting uncommitted local edit
            (local / "README.md").write_text("local conflicting line\n", encoding="utf-8")
            res = sync_fabric.inbound_sync("origin", "main", root=local)
            self.assertTrue(res["conflict_detected"])
            self.assertEqual(res["action"], "stash_conflict")


class SyncServiceTests(unittest.TestCase):
    def test_systemd_unit_and_windows_schtasks_generation(self):
        unit = sync_service.render_systemd_unit("/usr/bin/python3", Path("/repo"))
        self.assertIn("ExecStart=\"/usr/bin/python3\"", unit)
        self.assertIn("sync_fabric.py", unit)
        self.assertIn("Restart=on-failure", unit)

        cmd = sync_service.windows_schtasks_create_cmd("C:\\Python\\python.exe", Path("C:\\repo"))
        self.assertEqual(cmd[0], "schtasks")
        self.assertIn(sync_service.TASK_NAME, cmd)

    def test_dry_run_install_does_not_mutate_os(self):
        win = sync_service.install_service(dry_run=True, windows=True)
        self.assertEqual(win["action"], "dry_run_install")
        linux = sync_service.install_service(dry_run=True, windows=False)
        self.assertEqual(linux["action"], "dry_run_install")


if __name__ == "__main__":
    unittest.main()

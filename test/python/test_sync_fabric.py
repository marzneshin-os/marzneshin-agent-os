import argparse
import json
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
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
        self.assertTrue(sync_fabric.is_transient_path("tmpwebapp-node-modulesprepare.log"))
        self.assertTrue(sync_fabric.is_transient_path(".v2c/cache.json"))
        self.assertTrue(sync_fabric.is_transient_path(".v2c"))
        self.assertTrue(sync_fabric.is_transient_path(".video_agent/frame.png"))
        self.assertTrue(sync_fabric.is_transient_path(".video_agent"))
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

    def test_inbound_auto_resolves_derived_state_conflicts_and_rebuilds(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            local, bare = _init_repo_pair(base)

            # Seed all four derived state files on main
            events_dir = local / "state" / "events"
            events_dir.mkdir(parents=True, exist_ok=True)
            (local / "state" / "KILL").write_text("clear\n", encoding="utf-8")
            (local / "state" / "KILL.heartbeat.json").write_text(
                json.dumps({"ts": "2026-04-01T00:00:00Z"}), encoding="utf-8"
            )
            (events_dir / "2026-04-12.jsonl").write_text('{"seq": 1}\n', encoding="utf-8")
            (local / "notes.txt").write_text("base notes\n", encoding="utf-8")
            _git(local, "add", ".")
            _git(local, "commit", "-m", "add derived state files")
            _git(local, "push", "origin", "main")

            # Peer updates all derived state files on origin/main
            peer = base / "peer"
            _git(base, "clone", str(bare), str(peer))
            _git(peer, "config", "user.name", "Peer Bot")
            _git(peer, "config", "user.email", "peer@marzneshin.local")
            (peer / "state" / "STATE.json").write_text(
                json.dumps({"kill_switch": {"verdict": "running"}, "rev": "remote"}), encoding="utf-8"
            )
            (peer / "state" / "KILL").write_text("remote-clear\n", encoding="utf-8")
            (peer / "state" / "KILL.heartbeat.json").write_text(
                json.dumps({"ts": "2026-04-12T12:00:00Z"}), encoding="utf-8"
            )
            (peer / "state" / "events" / "2026-04-12.jsonl").write_text(
                '{"seq": 1}\n{"seq": 2, "src": "remote"}\n', encoding="utf-8"
            )
            _git(peer, "add", ".")
            _git(peer, "commit", "-m", "remote derived state update")
            _git(peer, "push", "origin", "main")

            # Install lightweight stub scripts in local to verify rebuild invocation
            marker = base / "rebuild_calls.log"
            scripts_dir = local / "scripts"
            scripts_dir.mkdir(exist_ok=True)
            (scripts_dir / "killswitch.py").write_text(
                "import sys\n"
                f"open({str(marker)!r}, 'a', encoding='utf-8').write('killswitch:' + ' '.join(sys.argv[1:]) + '\\n')\n",
                encoding="utf-8",
            )
            (scripts_dir / "compact.py").write_text(
                "import sys\n"
                f"open({str(marker)!r}, 'a', encoding='utf-8').write('compact:' + ' '.join(sys.argv[1:]) + '\\n')\n",
                encoding="utf-8",
            )

            # Local makes conflicting edits to all 4 derived files + a non-conflicting edit to notes.txt
            (local / "state" / "STATE.json").write_text(
                json.dumps({"kill_switch": {"verdict": "running"}, "rev": "local"}), encoding="utf-8"
            )
            (local / "state" / "KILL").write_text("local-stale\n", encoding="utf-8")
            (local / "state" / "KILL.heartbeat.json").write_text(
                json.dumps({"ts": "2026-04-12T11:59:00Z"}), encoding="utf-8"
            )
            (local / "state" / "events" / "2026-04-12.jsonl").write_text(
                '{"seq": 1}\n{"seq": 2, "src": "local"}\n', encoding="utf-8"
            )
            (local / "notes.txt").write_text("local non-conflicting note\n", encoding="utf-8")

            res = sync_fabric.inbound_sync("origin", "main", root=local)
            self.assertEqual(res["action"], "pulled")
            self.assertFalse(res["conflict_detected"])
            self.assertEqual(
                set(res.get("resolved_derived_conflicts", [])),
                {
                    "state/STATE.json",
                    "state/KILL",
                    "state/KILL.heartbeat.json",
                    "state/events/2026-04-12.jsonl",
                },
            )
            self.assertEqual(res.get("state_rebuild"), ["killswitch_reconcile:ok", "compact:ok"])

            # Accepted origin/main for derived files, preserved local non-conflicting edit
            self.assertIn('"rev": "remote"', (local / "state" / "STATE.json").read_text(encoding="utf-8"))
            self.assertEqual((local / "state" / "KILL").read_text(encoding="utf-8"), "remote-clear\n")
            self.assertIn("remote", (local / "state" / "events" / "2026-04-12.jsonl").read_text(encoding="utf-8"))
            self.assertEqual((local / "notes.txt").read_text(encoding="utf-8"), "local non-conflicting note\n")

            # Stash dropped & no unmerged paths remain
            self.assertEqual(_git(local, "stash", "list"), "")
            self.assertEqual(_git(local, "diff", "--name-only", "--diff-filter=U"), "")

            # Both rebuild scripts executed with expected args
            calls = marker.read_text(encoding="utf-8").splitlines()
            self.assertEqual(calls, ["killswitch:reconcile", "compact:"])

    def test_inbound_mixed_derived_and_code_conflict_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            local, bare = _init_repo_pair(base)
            peer = base / "peer"
            _git(base, "clone", str(bare), str(peer))
            _git(peer, "config", "user.name", "Peer Bot")
            _git(peer, "config", "user.email", "peer@marzneshin.local")
            (peer / "state" / "STATE.json").write_text(
                json.dumps({"kill_switch": {"verdict": "running"}, "rev": "remote"}), encoding="utf-8"
            )
            (peer / "README.md").write_text("remote code change\n", encoding="utf-8")
            _git(peer, "add", ".")
            _git(peer, "commit", "-m", "remote mixed update")
            _git(peer, "push", "origin", "main")

            marker = base / "rebuild_calls.log"
            scripts_dir = local / "scripts"
            scripts_dir.mkdir(exist_ok=True)
            (scripts_dir / "killswitch.py").write_text(
                f"open({str(marker)!r}, 'a', encoding='utf-8').write('called\\n')\n",
                encoding="utf-8",
            )

            # Local conflicts on BOTH derived state and real file
            (local / "state" / "STATE.json").write_text(
                json.dumps({"kill_switch": {"verdict": "running"}, "rev": "local"}), encoding="utf-8"
            )
            (local / "README.md").write_text("local code change\n", encoding="utf-8")

            res = sync_fabric.inbound_sync("origin", "main", root=local)
            self.assertTrue(res["conflict_detected"])
            self.assertEqual(res["action"], "stash_conflict")
            self.assertFalse(marker.exists())
            self.assertNotEqual(_git(local, "stash", "list"), "")

    def test_inbound_reconciles_identical_working_tree_after_squash_merge_preserving_distinct_edits(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            local, bare = _init_repo_pair(base)
            (local / "tracked.txt").write_text("v1\n", encoding="utf-8")
            (local / "distinct.txt").write_text("base\n", encoding="utf-8")
            _git(local, "add", ".")
            _git(local, "commit", "-m", "add tracked and distinct")
            _git(local, "push", "origin", "main")

            # Simulate a Squash Auto-Merge on origin/main that contains both
            # an updated tracked.txt and a newly added new_feature.py
            peer = base / "peer"
            _git(base, "clone", str(bare), str(peer))
            _git(peer, "config", "user.name", "Peer Bot")
            _git(peer, "config", "user.email", "peer@marzneshin.local")
            (peer / "tracked.txt").write_text("v2-squashed\n", encoding="utf-8")
            (peer / "new_feature.py").write_text("print('squashed')\n", encoding="utf-8")
            _git(peer, "add", ".")
            _git(peer, "commit", "-m", "squash auto-merge PR #42")
            _git(peer, "push", "origin", "main")

            # Locally, the same changes exist (tracked.txt modified + staged,
            # new_feature.py untracked), plus a genuinely distinct local edit
            (local / "tracked.txt").write_text("v2-squashed\n", encoding="utf-8")
            _git(local, "add", "tracked.txt")
            (local / "new_feature.py").write_text("print('squashed')\n", encoding="utf-8")
            (local / "distinct.txt").write_text("genuinely distinct local edit\n", encoding="utf-8")

            res = sync_fabric.inbound_sync("origin", "main", root=local)
            self.assertEqual(res["action"], "pulled")
            self.assertFalse(res["conflict_detected"])
            self.assertIn("new_feature.py", res.get("cleaned_identical_files", []))

            # Identical files must not appear dirty; genuinely distinct edit must remain intact
            syncable_after, _ = sync_fabric.classify_working_tree(local)
            self.assertEqual(syncable_after, [(" M", "distinct.txt")])
            self.assertEqual((local / "tracked.txt").read_text(encoding="utf-8"), "v2-squashed\n")
            self.assertEqual((local / "new_feature.py").read_text(encoding="utf-8"), "print('squashed')\n")
            self.assertEqual((local / "distinct.txt").read_text(encoding="utf-8"), "genuinely distinct local edit\n")

    def test_inbound_reconciles_untracked_gitattributes_and_crlf_file_matching_remote(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            local, bare = _init_repo_pair(base)
            _git(local, "config", "core.autocrlf", "false")

            # Simulate a Squash Auto-Merge on origin/main that adds .gitattributes
            # (* text=auto eol=lf) alongside an LF-normalized file.
            peer = base / "peer"
            _git(base, "clone", str(bare), str(peer))
            _git(peer, "config", "user.name", "Peer Bot")
            _git(peer, "config", "user.email", "peer@marzneshin.local")
            _git(peer, "config", "core.autocrlf", "false")
            (peer / ".gitattributes").write_bytes(b"* text=auto eol=lf\n")
            intel_peer = peer / "state" / "intel"
            intel_peer.mkdir(parents=True, exist_ok=True)
            (intel_peer / "notifications.ndjson").write_bytes(
                b'{"event": "one"}\n{"event": "two"}\n'
            )
            _git(peer, "add", ".")
            _git(peer, "commit", "-m", "squash merge with gitattributes and ndjson")
            _git(peer, "push", "origin", "main")

            # Locally, both files are untracked; notifications.ndjson has CRLF bytes
            # whose LF-filtered blob matches origin/main only while .gitattributes is on disk.
            (local / ".gitattributes").write_bytes(b"* text=auto eol=lf\n")
            intel_local = local / "state" / "intel"
            intel_local.mkdir(parents=True, exist_ok=True)
            (intel_local / "notifications.ndjson").write_bytes(
                b'{"event": "one"}\r\n{"event": "two"}\r\n'
            )

            res = sync_fabric.inbound_sync("origin", "main", root=local)
            self.assertEqual(res["action"], "pulled")
            self.assertFalse(res["conflict_detected"])
            cleaned = res.get("cleaned_identical_files", [])
            self.assertIn(".gitattributes", cleaned)
            self.assertIn("state/intel/notifications.ndjson", cleaned)

            syncable_after, _ = sync_fabric.classify_working_tree(local)
            self.assertEqual(syncable_after, [])
            self.assertEqual(
                (local / "state" / "intel" / "notifications.ndjson").read_bytes(),
                b'{"event": "one"}\n{"event": "two"}\n',
            )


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


class SyncFabricV3IntelligenceTests(unittest.TestCase):
    def test_exponential_backoff_bounds(self):
        self.assertEqual(sync_fabric.compute_backoff_seconds(0), 0)
        self.assertEqual(sync_fabric.compute_backoff_seconds(1), 15)
        self.assertEqual(sync_fabric.compute_backoff_seconds(2), 30)
        self.assertEqual(sync_fabric.compute_backoff_seconds(3), 60)
        self.assertEqual(sync_fabric.compute_backoff_seconds(10), 300)

    def test_outbound_auto_syncs_managed_readme_before_shadow_commit(self):
        with tempfile.TemporaryDirectory() as tmp:
            local, bare = _init_repo_pair(Path(tmp))
            (local / "state" / "HEALTH-BASELINE.json").write_text(
                json.dumps(
                    {
                        "active_slice": "VS-12",
                        "gates": {
                            "tests": {"passed": 500, "total": 500},
                            "verify": {"passed": 7, "total": 7},
                            "sim": {"passed": 51, "total": 51},
                            "coldrestore": {"passed": 1, "total": 1},
                        },
                    }
                ),
                encoding="utf-8",
            )
            managed_readme = (
                "# Managed OS\n"
                "<!-- AUTO:BADGES:START -->\nstale\n<!-- AUTO:BADGES:END -->\n"
                "<!-- AUTO:STATUS:START -->\nstale\n<!-- AUTO:STATUS:END -->\n"
                "<!-- AUTO:SERVICES:START -->\nstale\n<!-- AUTO:SERVICES:END -->\n"
                "<!-- AUTO:LAYOUT:START -->\nstale\n<!-- AUTO:LAYOUT:END -->\n"
            )
            (local / "README.md").write_text(managed_readme, encoding="utf-8")

            with patch.object(sync_fabric.socket, "gethostname", return_value="execbox"):
                res = sync_fabric.outbound_sync(
                    "origin", "main", mode="push-only", root=local, skip_verify=True
                )

            self.assertEqual(res["action"], "pushed")
            gov = res.get("readme_governance", {})
            self.assertTrue(gov.get("managed"))
            self.assertTrue(gov.get("updated"))
            self.assertIn("BADGES", gov.get("changed_sections", []))
            remote_readme = _git(bare, "show", "refs/heads/autosync/execbox-main:README.md")
            self.assertIn("500%20passing", remote_readme)
            self.assertIn("7%2F7", remote_readme)

    def test_watch_loop_initial_dirty_sweep_triggers_outbound_after_debounce(self):
        class _FakeClock:
            def __init__(self, start: float = 1000.0):
                self._t = start

            def now(self) -> datetime:
                return datetime.fromtimestamp(self._t, tz=timezone.utc)

            def sleep(self, seconds: float) -> None:
                self._t += seconds

        fake_clock = _FakeClock(start=1000.0)
        verdicts = iter([
            sync_fabric.RUNNING,
            sync_fabric.RUNNING,
            sync_fabric.RUNNING,
            sync_fabric.STOPPED,
        ])
        calls: list[dict] = []

        def fake_run_cycle(**kwargs):
            calls.append(kwargs)
            return {"ok": True, "outbound": {"action": "pushed", "files": 1}}

        args = argparse.Namespace(
            remote="origin",
            base="main",
            branch_prefix="autosync",
            mode="pr",
            interval=60,
            debounce=5,
            poll_interval=3,
            no_pull=True,
            no_push=False,
            skip_verify=True,
            dry_run=True,
        )

        with (
            patch.object(sync_fabric, "_CLOCK", fake_clock),
            patch.object(sync_fabric, "workspace_fingerprint", return_value={" M feature.py": 123.0}),
            patch.object(sync_fabric, "get_killswitch_verdict", side_effect=lambda *_: next(verdicts)),
            patch.object(sync_fabric, "run_cycle", side_effect=fake_run_cycle),
            patch.object(sync_fabric, "write_status"),
            patch.object(sync_fabric, "log"),
        ):
            rc = sync_fabric.watch_loop(args)

        self.assertEqual(rc, 0)
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0]["enable_push"])
        self.assertFalse(calls[0]["enable_pull"])

    def test_watch_loop_clean_startup_does_not_trigger_outbound(self):
        class _FakeClock:
            def __init__(self, start: float = 1000.0):
                self._t = start

            def now(self) -> datetime:
                return datetime.fromtimestamp(self._t, tz=timezone.utc)

            def sleep(self, seconds: float) -> None:
                self._t += seconds

        fake_clock = _FakeClock(start=1000.0)
        verdicts = iter([
            sync_fabric.RUNNING,
            sync_fabric.RUNNING,
            sync_fabric.RUNNING,
            sync_fabric.STOPPED,
        ])
        calls: list[dict] = []

        args = argparse.Namespace(
            remote="origin",
            base="main",
            branch_prefix="autosync",
            mode="pr",
            interval=60,
            debounce=5,
            poll_interval=3,
            no_pull=True,
            no_push=False,
            skip_verify=True,
            dry_run=True,
        )

        with (
            patch.object(sync_fabric, "_CLOCK", fake_clock),
            patch.object(sync_fabric, "workspace_fingerprint", return_value={}),
            patch.object(sync_fabric, "get_killswitch_verdict", side_effect=lambda *_: next(verdicts)),
            patch.object(sync_fabric, "run_cycle", side_effect=lambda **kw: calls.append(kw) or {"ok": True}),
            patch.object(sync_fabric, "write_status"),
            patch.object(sync_fabric, "log"),
        ):
            rc = sync_fabric.watch_loop(args)

        self.assertEqual(rc, 0)
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()

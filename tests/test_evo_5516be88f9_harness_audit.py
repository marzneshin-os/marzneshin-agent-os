"""test_evo_5516be88f9_harness_audit.py — Isolated tests for evo-5516be88f9 upgrade.

Covers:
  - harness_audit HA-001 (../ hook traversal), HA-002 (legacy model pin),
    HA-003 (unbounded daemon loop), HA-004 (.worktrees gitignore)
  - worktree_cli atomic lockfile serialization & transient commondir retry
  - mcp_evolution `run_harness_audit` JSON-RPC tool
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts import mcp_evolution, worktree_cli
from scripts.lib import clock, harness_audit

REPO = Path(__file__).resolve().parent.parent


class TestEvo5516be88f9HarnessAudit(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="marz-evo5516-"))
        self._saved_env = dict(os.environ)
        os.environ["MARZNESHIN_OPS_ROOT"] = str(self.tmp)
        os.environ["MARZNESHIN_VIRTUAL_CLOCK"] = "1"
        self.vclock = clock.VirtualClock(seed=55)
        clock.set_clock(self.vclock)

    def tearDown(self) -> None:
        clock.set_clock(None)
        os.environ.clear()
        os.environ.update(self._saved_env)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_harness_audit_detects_all_four_pathologies(self) -> None:
        # HA-001: plugin hook with ../ traversal
        p_hook = self.tmp / ".agents" / "plugins" / "demo" / "hooks.json"
        p_hook.parent.mkdir(parents=True, exist_ok=True)
        p_hook.write_text(json.dumps({"PreToolUse": [{"command": "python3 ../../escape.py"}]}), encoding="utf-8")

        # HA-002: legacy model pin
        card = self.tmp / "agents" / "cards" / "legacy.yaml"
        card.parent.mkdir(parents=True, exist_ok=True)
        card.write_text("id: legacy\nmodel_default: claude-3-5-sonnet\n", encoding="utf-8")

        # HA-003: unbounded loop in *_cli.py
        cli = self.tmp / "scripts" / "bad_cli.py"
        cli.parent.mkdir(parents=True, exist_ok=True)
        cli.write_text("def watch():\n    while True:\n        pass\n", encoding="utf-8")

        # HA-004: .gitignore missing .worktrees
        (self.tmp / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")

        rep = harness_audit.run_harness_audit(repo_root=self.tmp, strict=True)
        self.assertFalse(rep.passed)
        rule_ids = {f.rule_id for f in rep.findings}
        self.assertEqual(rule_ids, {"HA-001", "HA-002", "HA-003", "HA-004"})

    def test_harness_audit_passes_clean_repo(self) -> None:
        rep = harness_audit.run_harness_audit(repo_root=REPO, strict=False)
        self.assertTrue(rep.passed, f"Unexpected HIGH findings: {[f.to_dict() for f in rep.findings]}")

    def test_worktree_cli_retries_transient_commondir_race(self) -> None:
        wt_dir = self.tmp / ".worktrees"
        calls: list[list[str]] = []

        def fake_run_git(args: list[str], cwd=None):
            calls.append(args)
            if len(calls) == 1:
                return 128, "", "fatal: failed to read commondir: File exists"
            return 0, "Preparing worktree", ""

        with mock.patch.object(worktree_cli, "WORKTREES_DIR", wt_dir), \
             mock.patch.object(worktree_cli, "REPO_ROOT", self.tmp), \
             mock.patch.object(worktree_cli, "run_git", side_effect=fake_run_git):
            rc = worktree_cli.cmd_create("evo/evo-5516be88f9", "main", retries=3)
            self.assertEqual(rc, 0)
            self.assertEqual(len(calls), 2)
            # Lock file must be cleaned up after exit
            self.assertFalse((wt_dir / ".worktree.lock").exists())

    def test_mcp_evolution_exposes_run_harness_audit(self) -> None:
        resp = mcp_evolution.handle_rpc_request({
            "jsonrpc": "2.0",
            "id": 7,
            "method": "tools/call",
            "params": {"name": "run_harness_audit", "arguments": {"strict": False}},
        })
        payload = json.loads(resp["result"]["content"][0]["text"])
        self.assertIn("passed", payload)
        self.assertIn("summary", payload)


if __name__ == "__main__":
    unittest.main()

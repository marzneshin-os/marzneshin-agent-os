"""Unit and CLI tests for executive README governance (scripts/lib/readme_sync.py)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

from lib import readme_sync  # noqa: E402

PY = sys.executable

MINIMAL_README = """# Demo OS

<!-- AUTO:BADGES:START -->
stale
<!-- AUTO:BADGES:END -->

## Overview
Hand-written executive prose that must be preserved verbatim.

<!-- AUTO:STATUS:START -->
stale
<!-- AUTO:STATUS:END -->

<!-- AUTO:SERVICES:START -->
stale
<!-- AUTO:SERVICES:END -->

<!-- AUTO:LAYOUT:START -->
stale
<!-- AUTO:LAYOUT:END -->

See [BUILD-SPEC.md](BUILD-SPEC.md) and [External](https://example.com).
"""


def _seed_repo(root: Path, *, with_readme: bool = True) -> None:
    (root / "BUILD-SPEC.md").write_text("# Spec\n", encoding="utf-8")
    (root / "state").mkdir(parents=True, exist_ok=True)
    (root / "scripts").mkdir(parents=True, exist_ok=True)
    (root / "tests").mkdir(parents=True, exist_ok=True)
    (root / "decisions" / "ADR").mkdir(parents=True, exist_ok=True)
    (root / "configs").mkdir(parents=True, exist_ok=True)

    (root / "state" / "HEALTH-BASELINE.json").write_text(
        json.dumps(
            {
                "active_slice": "VS-12",
                "gates": {
                    "tests": {"passed": 428, "total": 428},
                    "verify": {"passed": 7, "total": 7},
                    "sim": {"passed": 51, "total": 51},
                    "coldrestore": {"passed": 1, "total": 1},
                },
            }
        ),
        encoding="utf-8",
    )
    (root / "state" / "STATE.json").write_text(
        json.dumps(
            {
                "phase": "P1-agentic-core",
                "active_slice": "VS-12",
                "kpis": {"receipts_total": 34, "receipt_coverage": 1.0},
                "workstreams": {
                    "agentic-core": {
                        "last_receipt": "T-0031",
                        "receipt_chain_length": 34,
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    (root / "decisions" / "ADR" / "ADR-001-init.md").write_text("# ADR 1\n", encoding="utf-8")
    (root / "decisions" / "ADR" / "ADR-035-self-heal.md").write_text("# ADR 35\n", encoding="utf-8")
    (root / "configs" / "services.json").write_text(
        json.dumps(
            {
                "agentmemory": {
                    "port": 3111,
                    "description": "Persistent memory daemon",
                    "health": {"type": "http", "critical": True},
                },
                "self_healer": {
                    "description": "24/7 Self-Healer",
                    "health": {"type": "process", "critical": False},
                },
            }
        ),
        encoding="utf-8",
    )
    if with_readme:
        (root / "README.md").write_text(MINIMAL_README, encoding="utf-8")


class TestReadmeSyncCore(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        _seed_repo(self.tmp)

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_collect_repo_truth(self) -> None:
        truth = readme_sync.collect_repo_truth(self.tmp)
        self.assertEqual(truth["tests_passed"], 428)
        self.assertEqual(truth["verify_passed"], 7)
        self.assertEqual(truth["sim_passed"], 51)
        self.assertEqual(truth["receipts_total"], 34)
        self.assertEqual(truth["last_receipt"], "T-0031")
        self.assertEqual(truth["adr_count"], 2)
        self.assertEqual(truth["latest_adr"], "ADR-035")
        self.assertEqual(len(truth["services"]), 2)
        layout_dirs = [d for d, _ in truth["layout"]]
        self.assertIn("scripts", layout_dirs)
        self.assertIn("state", layout_dirs)

    def test_check_detects_drift_and_update_is_idempotent(self) -> None:
        before = readme_sync.check_readme(self.tmp)
        self.assertFalse(before["ok"])
        self.assertEqual(set(before["drifted_sections"]), set(readme_sync.MANAGED_SECTIONS))

        upd1 = readme_sync.update_readme(self.tmp)
        self.assertTrue(upd1["ok"])
        self.assertTrue(upd1["updated"])
        self.assertEqual(set(upd1["changed_sections"]), set(readme_sync.MANAGED_SECTIONS))

        # Executive prose outside managed blocks must be untouched.
        content = (self.tmp / "README.md").read_text(encoding="utf-8")
        self.assertIn("Hand-written executive prose that must be preserved verbatim.", content)
        self.assertIn("428 / 428", content)
        self.assertIn("ADR-035", content)
        self.assertIn("7%2F7", content)
        self.assertIn("ADR--035", content)
        self.assertIn("`agentmemory`", content)

        after = readme_sync.check_readme(self.tmp)
        self.assertTrue(after["ok"], after["problems"])

        upd2 = readme_sync.update_readme(self.tmp)
        self.assertTrue(upd2["ok"])
        self.assertFalse(upd2["updated"])
        self.assertEqual(upd2["changed_sections"], [])

    def test_missing_markers_fail_closed(self) -> None:
        (self.tmp / "README.md").write_text("# No markers here\n", encoding="utf-8")
        chk = readme_sync.check_readme(self.tmp)
        self.assertFalse(chk["ok"])
        self.assertEqual(set(chk["missing_markers"]), set(readme_sync.MANAGED_SECTIONS))

        upd = readme_sync.update_readme(self.tmp)
        self.assertFalse(upd["ok"])
        self.assertFalse(upd["updated"])

    def test_broken_relative_link_fails_check(self) -> None:
        readme_sync.update_readme(self.tmp)
        readme = self.tmp / "README.md"
        readme.write_text(
            readme.read_text(encoding="utf-8") + "\nSee [missing](docs/DOES-NOT-EXIST.md).\n",
            encoding="utf-8",
        )
        chk = readme_sync.check_readme(self.tmp)
        self.assertFalse(chk["ok"])
        self.assertTrue(any("DOES-NOT-EXIST.md" in b for b in chk["broken_links"]))

    def test_marathon_sourced_from_ssot_with_safe_fallback(self) -> None:
        # Default fallback when absent from STATE.json and HEALTH-BASELINE.json
        truth_default = readme_sync.collect_repo_truth(self.tmp)
        self.assertEqual(truth_default["marathon_passed"], 10)
        self.assertEqual(truth_default["marathon_total"], 10)
        self.assertEqual(truth_default["marathon_score"], 1.0)
        self.assertEqual(truth_default["marathon_interventions"], 0)

        # Sourced from HEALTH-BASELINE.json gates.marathon (even if STATE.json has empty dict)
        st_path = self.tmp / "state" / "STATE.json"
        st = json.loads(st_path.read_text(encoding="utf-8"))
        st["kpis"]["marathon"] = {}
        st_path.write_text(json.dumps(st), encoding="utf-8")
        bl_path = self.tmp / "state" / "HEALTH-BASELINE.json"
        bl = json.loads(bl_path.read_text(encoding="utf-8"))
        bl["gates"]["marathon"] = {"passed": 12, "total": 12, "score": 1.0, "interventions": 0}
        bl_path.write_text(json.dumps(bl), encoding="utf-8")
        truth_bl = readme_sync.collect_repo_truth(self.tmp)
        self.assertEqual(truth_bl["marathon_passed"], 12)
        self.assertEqual(truth_bl["marathon_total"], 12)

        # Sourced from STATE.json kpis.marathon (takes priority over baseline)
        st["kpis"]["marathon"] = {"seeds_passed": 15, "seeds_total": 15, "score": 0.9, "interventions": 1}
        st_path.write_text(json.dumps(st), encoding="utf-8")
        truth_st = readme_sync.collect_repo_truth(self.tmp)
        self.assertEqual(truth_st["marathon_passed"], 15)
        self.assertEqual(truth_st["marathon_total"], 15)
        self.assertEqual(truth_st["marathon_score"], 0.9)
        self.assertEqual(truth_st["marathon_interventions"], 1)
        rendered = readme_sync.render_status(truth_st)
        self.assertIn("15 / 15 seeds (Score 0.9, 1 interventions)", rendered)


class TestExecutiveImpactClassification(unittest.TestCase):
    def test_no_action_for_internal_test_change(self) -> None:
        rep = readme_sync.analyze_change_impact(["tests/test_a2a.py"])
        self.assertEqual(rep["verdict"], "NO_ACTION")
        self.assertFalse(rep["needs_executive_action"])

    def test_workflow_dotfile_triggers_ci_pillar(self) -> None:
        rep = readme_sync.analyze_change_impact([".github/workflows/validate.yml"])
        self.assertEqual(rep["verdict"], "PARTIAL_EXECUTIVE_UPDATE")
        self.assertIn("ci", rep["strategic_pillars"])
        self.assertTrue(rep["needs_executive_action"])

    def test_auto_sync_only_for_baseline_change(self) -> None:
        rep = readme_sync.analyze_change_impact(["state/HEALTH-BASELINE.json"])
        self.assertEqual(rep["verdict"], "AUTO_SYNC_ONLY")
        self.assertIn("Badges", rep["auto_sync_sections"])
        self.assertIn("Verified status", rep["auto_sync_sections"])
        self.assertFalse(rep["needs_executive_action"])

    def test_partial_executive_update_for_adr(self) -> None:
        rep = readme_sync.analyze_change_impact(["decisions/ADR/ADR-036-new-engine.md"])
        self.assertEqual(rep["verdict"], "PARTIAL_EXECUTIVE_UPDATE")
        self.assertTrue(rep["needs_executive_action"])
        self.assertIn("Key capabilities", rep["executive_review_sections"])
        self.assertIn("فارسی", rep["executive_review_sections"])

    def test_full_executive_refresh_when_three_strategic_pillars_change(self) -> None:
        rep = readme_sync.analyze_change_impact(
            [
                "decisions/ADR/ADR-036-new-engine.md",
                "BUILD-SPEC.md",
                "adapters/new_runtime.py",
            ]
        )
        self.assertEqual(rep["verdict"], "FULL_EXECUTIVE_REFRESH")
        self.assertTrue(rep["needs_executive_action"])
        self.assertGreaterEqual(len(rep["strategic_pillars"]), 3)

    def test_readme_touched_or_acknowledged_clears_executive_action(self) -> None:
        rep_touched = readme_sync.analyze_change_impact(
            ["decisions/ADR/ADR-036-new-engine.md", "README.md"]
        )
        self.assertFalse(rep_touched["needs_executive_action"])
        self.assertTrue(rep_touched["readme_touched"])

        rep_ack = readme_sync.analyze_change_impact(
            ["decisions/ADR/ADR-036-new-engine.md"],
            commit_message="docs(adr): add ADR-036 [readme-reviewed]",
        )
        self.assertFalse(rep_ack["needs_executive_action"])
        self.assertTrue(rep_ack["acknowledged"])


class TestReadmeSyncCLI(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        _seed_repo(self.tmp)

    def tearDown(self) -> None:
        self._td.cleanup()

    def _run(self, *args: str) -> subprocess.CompletedProcess[str]:
        env = {**os.environ, "MARZNESHIN_OPS_ROOT": str(self.tmp)}
        return subprocess.run(
            [PY, str(REPO / "scripts" / "readme_sync.py"), *args],
            cwd=REPO,
            capture_output=True,
            text=True,
            env=env,
        )

    def test_cli_check_update_and_strict_impact(self) -> None:
        r_check_fail = self._run("--check")
        self.assertEqual(r_check_fail.returncode, 1)

        r_upd = self._run("--update", "--json")
        self.assertEqual(r_upd.returncode, 0, r_upd.stderr)
        data = json.loads(r_upd.stdout)
        self.assertTrue(data["updated"])

        r_check_ok = self._run("--check")
        self.assertEqual(r_check_ok.returncode, 0, r_check_ok.stdout)

        r_imp_strict = self._run("--impact", "--files", "BUILD-SPEC.md", "--strict")
        self.assertEqual(r_imp_strict.returncode, 1)

        r_imp_ack = self._run(
            "--impact",
            "--files",
            "BUILD-SPEC.md",
            "--commit-msg",
            "chore: spec wording [readme-reviewed]",
            "--strict",
        )
        self.assertEqual(r_imp_ack.returncode, 0, r_imp_ack.stdout)

    def test_verify_readme_gate_on_synced_and_absent_readme(self) -> None:
        env = {**os.environ, "MARZNESHIN_OPS_ROOT": str(self.tmp)}
        # Drifted -> verify --readme fails
        bad = subprocess.run(
            [PY, str(REPO / "scripts" / "verify.py"), "--readme"],
            cwd=REPO,
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(bad.returncode, 1)

        # Updated -> verify --readme passes
        self._run("--update")
        ok = subprocess.run(
            [PY, str(REPO / "scripts" / "verify.py"), "--readme"],
            cwd=REPO,
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)

        # Absent README in minimal tmpdir -> skipped cleanly (bootstrapped test compat)
        (self.tmp / "README.md").unlink()
        skip = subprocess.run(
            [PY, str(REPO / "scripts" / "verify.py"), "--readme"],
            cwd=REPO,
            capture_output=True,
            text=True,
            env=env,
        )
        self.assertEqual(skip.returncode, 0, skip.stdout + skip.stderr)


if __name__ == "__main__":
    unittest.main()

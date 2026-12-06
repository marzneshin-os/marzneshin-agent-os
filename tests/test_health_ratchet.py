"""Unit and CLI tests for health.py --ratchet-baseline and .venv resolution."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
PY = sys.executable


def _load_health_module() -> Any:
    spec = importlib.util.spec_from_file_location(
        "health_ratchet_under_test", REPO / "scripts" / "health.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestHealthRatchetUnit(unittest.TestCase):
    health: Any = None

    @classmethod
    def setUpClass(cls) -> None:
        cls.health = _load_health_module()

    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.baseline_path = self.tmp / "state" / "HEALTH-BASELINE.json"
        self.baseline_path.parent.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._td.cleanup()

    def _write_baseline(self, payload: dict) -> None:
        self.baseline_path.write_text(
            json.dumps(payload, indent=2) + "\n", encoding="utf-8"
        )

    def test_ratchet_upward_only_and_preserves_coldrestore(self) -> None:
        self._write_baseline(
            {
                "note": "Green floor",
                "saved_at": "2026-10-16T19:27:56Z",
                "active_slice": "VS-12",
                "gates": {
                    "tests": {"passed": 428, "total": 428},
                    "verify": {"passed": 6, "total": 6},
                    "sim": {"passed": 51, "total": 51},
                    "coldrestore": {"passed": 1, "total": 1},
                },
            }
        )
        gates = [
            {"gate": "tests", "ok": True, "passed": 450, "total": 450},
            {"gate": "verify", "ok": True, "passed": 7, "total": 7},
            {"gate": "sim", "ok": True, "passed": 51, "total": 51},
        ]
        with mock.patch.object(self.health, "BASELINE", self.baseline_path):
            res = self.health.ratchet_baseline(gates, "VS-12")

        self.assertTrue(res["updated"])
        self.assertEqual(res["ratcheted_gates"], ["tests", "verify"])

        saved = json.loads(self.baseline_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["gates"]["tests"]["passed"], 450)
        self.assertEqual(saved["gates"]["tests"]["total"], 450)
        self.assertIn("updated_at", saved["gates"]["tests"])
        self.assertEqual(saved["gates"]["verify"]["passed"], 7)
        self.assertEqual(saved["gates"]["verify"]["total"], 7)
        self.assertIn("updated_at", saved["gates"]["verify"])
        # Unchanged gate keeps its exact prior entry without spurious updated_at
        self.assertEqual(saved["gates"]["sim"], {"passed": 51, "total": 51})
        # Unexecuted tracked gate (coldrestore) is preserved verbatim
        self.assertEqual(saved["gates"]["coldrestore"], {"passed": 1, "total": 1})

    def test_ratchet_noop_leaves_file_byte_identical(self) -> None:
        self._write_baseline(
            {
                "note": "Green floor",
                "saved_at": "2026-10-16T19:27:56Z",
                "active_slice": "VS-12",
                "gates": {
                    "tests": {"passed": 428, "total": 428},
                    "coldrestore": {"passed": 1, "total": 1},
                },
            }
        )
        before = self.baseline_path.read_text(encoding="utf-8")
        gates = [{"gate": "tests", "ok": True, "passed": 428, "total": 428}]
        with mock.patch.object(self.health, "BASELINE", self.baseline_path):
            res = self.health.ratchet_baseline(gates, "VS-12")

        self.assertFalse(res["updated"])
        self.assertEqual(res["ratcheted_gates"], [])
        self.assertEqual(self.baseline_path.read_text(encoding="utf-8"), before)

    def test_ratchet_refuses_on_non_green_gate(self) -> None:
        self._write_baseline(
            {
                "gates": {
                    "tests": {"passed": 428, "total": 428},
                    "coldrestore": {"passed": 1, "total": 1},
                }
            }
        )
        before = self.baseline_path.read_text(encoding="utf-8")
        gates = [
            {"gate": "tests", "ok": False, "passed": 450, "total": 451},
            {"gate": "verify", "ok": True, "passed": 7, "total": 7},
        ]
        with mock.patch.object(self.health, "BASELINE", self.baseline_path):
            with self.assertRaises(self.health.BaselineRatchetError):
                self.health.ratchet_baseline(gates, "VS-12")

        self.assertEqual(self.baseline_path.read_text(encoding="utf-8"), before)

    def test_ratchet_refuses_on_regression(self) -> None:
        self._write_baseline(
            {
                "gates": {
                    "tests": {"passed": 428, "total": 428},
                    "verify": {"passed": 6, "total": 6},
                    "coldrestore": {"passed": 1, "total": 1},
                }
            }
        )
        before = self.baseline_path.read_text(encoding="utf-8")
        gates = [
            {"gate": "tests", "ok": True, "passed": 420, "total": 420},
            {"gate": "verify", "ok": True, "passed": 7, "total": 7},
        ]
        with mock.patch.object(self.health, "BASELINE", self.baseline_path):
            with self.assertRaises(self.health.BaselineRatchetError):
                self.health.ratchet_baseline(gates, "VS-12")

        self.assertEqual(self.baseline_path.read_text(encoding="utf-8"), before)

    def test_ratchet_creates_baseline_when_missing(self) -> None:
        self.assertFalse(self.baseline_path.exists())
        gates = [{"gate": "tests", "ok": True, "passed": 10, "total": 10}]
        with mock.patch.object(self.health, "BASELINE", self.baseline_path):
            res = self.health.ratchet_baseline(gates, "VS-12")

        self.assertTrue(res["updated"])
        self.assertEqual(res["ratcheted_gates"], ["tests"])
        saved = json.loads(self.baseline_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["gates"]["tests"]["passed"], 10)
        self.assertIn("updated_at", saved["gates"]["tests"])

    def test_resolve_python_prefers_local_venv_and_falls_back(self) -> None:
        # Absent .venv -> falls back to sys.executable
        self.assertEqual(self.health.resolve_python(self.tmp), sys.executable)

        # Windows-style .venv/Scripts/python.exe
        win_py = self.tmp / ".venv" / "Scripts" / "python.exe"
        win_py.parent.mkdir(parents=True, exist_ok=True)
        win_py.write_text("", encoding="utf-8")
        with mock.patch.object(self.health.os, "name", "nt"):
            self.assertEqual(self.health.resolve_python(self.tmp), str(win_py))

        # POSIX-style .venv/bin/python3
        posix_py = self.tmp / ".venv" / "bin" / "python3"
        posix_py.parent.mkdir(parents=True, exist_ok=True)
        posix_py.write_text("", encoding="utf-8")
        with mock.patch.object(self.health.os, "name", "posix"):
            self.assertEqual(self.health.resolve_python(self.tmp), str(posix_py))

    def test_resolve_python_ignores_foreign_os_venv(self) -> None:
        # Only POSIX venv exists -> Windows must ignore it and fall back
        posix_py = self.tmp / ".venv" / "bin" / "python3"
        posix_py.parent.mkdir(parents=True, exist_ok=True)
        posix_py.write_text("", encoding="utf-8")
        with mock.patch.object(self.health.os, "name", "nt"):
            self.assertEqual(self.health.resolve_python(self.tmp), sys.executable)

        # Only Windows venv exists -> POSIX must ignore it and fall back
        posix_py.unlink()
        win_py = self.tmp / ".venv" / "Scripts" / "python.exe"
        win_py.parent.mkdir(parents=True, exist_ok=True)
        win_py.write_text("", encoding="utf-8")
        with mock.patch.object(self.health.os, "name", "posix"):
            self.assertEqual(self.health.resolve_python(self.tmp), sys.executable)


class TestHealthRatchetCLI(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        (self.tmp / "state").mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._td.cleanup()

    def _run(self, *args: str) -> subprocess.CompletedProcess[str]:
        env = {**os.environ, "MARZNESHIN_OPS_ROOT": str(self.tmp)}
        return subprocess.run(
            [PY, str(REPO / "scripts" / "health.py"), *args],
            cwd=REPO,
            capture_output=True,
            text=True,
            env=env,
        )

    def test_cli_ratchet_preserves_coldrestore_with_skipped_gates(self) -> None:
        baseline = self.tmp / "state" / "HEALTH-BASELINE.json"
        baseline.write_text(
            json.dumps(
                {
                    "gates": {
                        "tests": {"passed": 10, "total": 10},
                        "coldrestore": {"passed": 1, "total": 1},
                    }
                }
            ),
            encoding="utf-8",
        )
        before = baseline.read_text(encoding="utf-8")
        proc = self._run(
            "--skip-tests", "--skip-verify", "--skip-sim", "--ratchet-baseline", "--json"
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertTrue(data["ok"])
        self.assertFalse(data["baseline_ratcheted"])
        self.assertEqual(data["ratcheted_gates"], [])
        self.assertEqual(baseline.read_text(encoding="utf-8"), before)

    def test_cli_save_and_ratchet_are_mutually_exclusive(self) -> None:
        proc = self._run(
            "--skip-tests",
            "--skip-verify",
            "--skip-sim",
            "--save-baseline",
            "--ratchet-baseline",
        )
        self.assertEqual(proc.returncode, 2)


if __name__ == "__main__":
    unittest.main()

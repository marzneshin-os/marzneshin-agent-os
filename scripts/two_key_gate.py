#!/usr/bin/env python3
"""two_key_gate.py — Fast Class-A Pre-Commit Gate for Marzneshin Agent OS.

Invoked by `.git/hooks/pre-commit` as `python scripts/two_key_gate.py run`.
Enforces five deterministic, fail-closed checks on staged changes within the
<3s Class-A hook budget (BUILD-SPEC §7.2, CLAUDE.md §6, I6, I15):

  1. Secret scan over staged diff via lib.redact (I6 — zero raw secrets).
  2. AgentShield security & prompt-injection scan on staged files (0 CRIT/HIGH).
  3. Stdlib-only import & virtual-clock lint (`verify.py --lint-imports --lint-clock`)
     whenever Python code under scripts/, hooks/, sim/, or adapters/ is staged.
  4. Agent card & schema validation (`verify.py --agent-cards --schemas`)
     whenever agents/cards/ or analytics/schemas/ is staged.
  5. Receipt hash-chain validation (`verify.py --chain`, I15)
     whenever receipts/ is staged.

Exit codes: 0 = PASS, 1 = BLOCKED (policy/security/lint violation).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from lib import clock, ecc_harness, paths, redact  # noqa: E402


def _git(args: list[str], *, cwd: Path | None = None) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(cwd or paths.repo_root()),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except Exception as exc:
        return 1, "", str(exc)


def _run_verify_flags(flags: list[str], *, cwd: Path | None = None) -> tuple[bool, str]:
    verify_script = SCRIPT_DIR / "verify.py"
    try:
        proc = subprocess.run(
            [sys.executable, str(verify_script), *flags],
            cwd=str(cwd or paths.repo_root()),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        summary = (proc.stdout or proc.stderr or "").strip().splitlines()
        tail = " | ".join(summary[-3:]) if summary else f"exit={proc.returncode}"
        return proc.returncode == 0, tail
    except Exception as exc:
        return False, f"verify crashed: {exc}"


def evaluate_staged(*, repo_root: Path | None = None) -> dict[str, Any]:
    """Run all Two-Key pre-commit gates against the current git index."""
    root = repo_root or paths.repo_root()
    rc, out, err = _git(["diff", "--cached", "--name-only", "--diff-filter=ACMR"], cwd=root)
    if rc != 0:
        return {
            "ok": False,
            "timestamp": clock.iso(),
            "staged_count": 0,
            "checks": [],
            "problems": [f"fail-closed: could not inspect git index: {err.strip()}"],
        }

    staged = [line.strip().replace("\\", "/") for line in out.splitlines() if line.strip()]
    if not staged:
        return {
            "ok": True,
            "timestamp": clock.iso(),
            "staged_count": 0,
            "checks": [{"gate": "index", "ok": True, "detail": "no staged files"}],
            "problems": [],
        }

    checks: list[dict[str, Any]] = []
    problems: list[str] = []

    # Gate 1: Secret scan over staged diff (I6)
    rc_d, diff_text, _ = _git(["diff", "--cached", "-U0", "--no-color"], cwd=root)
    if rc_d != 0:
        problems.append("fail-closed: could not read staged diff for secret scan")
        checks.append({"gate": "secret-scan", "ok": False, "detail": "git diff failed"})
    else:
        scan = redact.scan_text(diff_text[:500_000])
        if scan.clean:
            checks.append({"gate": "secret-scan", "ok": True, "detail": "0 raw secrets (I6)"})
        else:
            kinds = ", ".join(sorted({f.kind for f in scan.findings}))
            msg = f"raw secret detected in staged diff ({kinds}) — I6 violation"
            problems.append(msg)
            checks.append({"gate": "secret-scan", "ok": False, "detail": msg})

    # Gate 2: AgentShield security & prompt-injection scan on staged files
    scanner = ecc_harness.AgentShieldScanner(repo_root=root)
    shield_findings = []
    for rel in staged:
        if rel.startswith(("tests/", "state/reports/")):
            continue
        fp = root / rel
        if fp.is_file():
            shield_findings.extend(scanner.scan_file(fp))
    high_sev = [f for f in shield_findings if f.severity in ("CRITICAL", "HIGH")]
    if not high_sev:
        checks.append({"gate": "agentshield", "ok": True, "detail": f"0 CRITICAL/HIGH across {len(staged)} staged files"})
    else:
        for f in high_sev[:5]:
            problems.append(f"AgentShield [{f.severity}] {f.rule_id} @ {f.file}:{f.line}: {f.description}")
        checks.append({"gate": "agentshield", "ok": False, "detail": f"{len(high_sev)} CRITICAL/HIGH finding(s)"})

    # Gate 3: Conditional verify.py gates (fast Class-A subset)
    verify_flags: list[str] = []
    if any(p.endswith(".py") and p.startswith(("scripts/", "hooks/", "sim/", "adapters/")) for p in staged):
        verify_flags.extend(["--lint-imports", "--lint-clock"])
    if any(p.startswith(("agents/cards/", "analytics/schemas/")) for p in staged):
        verify_flags.extend(["--agent-cards", "--schemas"])
    if any(p.startswith("receipts/") for p in staged):
        verify_flags.append("--chain")

    if verify_flags:
        ok_v, detail_v = _run_verify_flags(verify_flags, cwd=root)
        checks.append({"gate": "verify", "ok": ok_v, "flags": verify_flags, "detail": detail_v})
        if not ok_v:
            problems.append(f"verify {' '.join(verify_flags)} failed: {detail_v}")

    return {
        "ok": not problems,
        "timestamp": clock.iso(),
        "staged_count": len(staged),
        "checks": checks,
        "problems": problems,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Marzneshin Two-Key Pre-Commit Gate")
    sub = parser.add_subparsers(dest="command")

    p_run = sub.add_parser("run", help="Run pre-commit gates on staged changes")
    p_run.add_argument("--json", action="store_true")

    p_st = sub.add_parser("status", help="Inspect current staged gate status")
    p_st.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)
    if not args.command:
        args.command = "run"
        args.json = False

    report = evaluate_staged()
    if getattr(args, "json", False):
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        for chk in report["checks"]:
            mark = "PASS" if chk["ok"] else "FAIL"
            print(f"  [{mark}] {chk['gate']:<14} {chk['detail']}")
        for p in report["problems"]:
            print(f"  [BLOCK] {p}", file=sys.stderr)
        verdict = "GREEN" if report["ok"] else "RED"
        print(f"two_key_gate: {verdict} ({report['staged_count']} staged file(s))")

    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

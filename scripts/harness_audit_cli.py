#!/usr/bin/env python3
"""harness_audit_cli.py — Thin CLI for ADR-035 / evo-5516be88f9 Harness Auditor.

    harness_audit_cli.py audit [--strict] [--json]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib import harness_audit  # noqa: E402


def cmd_audit(args: argparse.Namespace) -> int:
    report = harness_audit.run_harness_audit(strict=args.strict)
    if args.json:
        print(json.dumps(report.to_dict(), indent=2, ensure_ascii=False))
    else:
        verdict = "PASSED" if report.passed else "FAILED"
        s = report.summary
        print(
            f"harness-audit: {verdict} (scanned={report.files_scanned} | "
            f"HIGH={s['HIGH']} MEDIUM={s['MEDIUM']} LOW={s['LOW']} INFO={s['INFO']})"
        )
        for f in report.findings:
            print(f"  [{f.severity}] {f.rule_id} @ {f.file}:{f.line} — {f.message}")
            print(f"       Fix: {f.recommendation}")
    return 0 if report.passed else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Marzneshin Agent Harness Auditor (evo-5516be88f9)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_a = sub.add_parser("audit", help="Scan hooks, agent cards, and daemons for harness issues")
    p_a.add_argument("--strict", action="store_true", help="Fail on MEDIUM findings as well as HIGH")
    p_a.add_argument("--json", action="store_true")
    p_a.set_defaults(func=cmd_audit)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

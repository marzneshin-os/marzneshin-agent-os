#!/usr/bin/env python3
"""self_healer_cli.py — Thin CLI wrapper for ADR-035 Self-Healing & Scar-Harness.

All logic lives in scripts/lib/self_healer.py (stdlib-only, virtual-clock safe).

    self_healer_cli.py observe [--days 2] [--dry-run] [--json]
    self_healer_cli.py heal [--days 2] [--dry-run] [--json]
    self_healer_cli.py status [--json]
    self_healer_cli.py watch [--interval 300] [--max-cycles 0]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib import clock, paths, self_healer  # noqa: E402
from lib.atomic import read_json  # noqa: E402


def cmd_observe(args: argparse.Namespace) -> int:
    report = self_healer.observe_failures(
        lookback_days=args.days,
        dry_run=args.dry_run,
        emit_events=not args.dry_run,
    )
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(
            f"self-healer observe: total={report['total_observed']} "
            f"new={report['new_count']} instincts={len(report['instincts_learned'])}"
        )
    return 0


def cmd_heal(args: argparse.Namespace) -> int:
    report = self_healer.run_heal_cycle(
        dry_run=args.dry_run,
        lookback_days=args.days,
    )
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        if report.get("halted_by_killswitch"):
            print(f"self-healer HALTED (fail-closed): {report['reason']}")
            return 2
        print(
            f"self-healer cycle OK: observed={report['total_observed']} "
            f"new={report['new_failures']} scars={len(report['scars_generated'])} "
            f"zombies={report['zombie_leases_detected']}"
        )
    return 0 if report.get("ok") else 2


def cmd_status(args: argparse.Namespace) -> int:
    scars_dir = paths.state_dir() / "healer" / "scars"
    scar_files = sorted(scars_dir.glob("*.json")) if scars_dir.exists() else []
    seen = read_json(paths.state_dir() / "healer" / "observed_signatures.json", default={})
    summary = {
        "timestamp": clock.iso(),
        "known_failure_signatures": len(seen) if isinstance(seen, dict) else 0,
        "scars_recorded": len(scar_files),
        "latest_scars": [p.stem for p in scar_files[-5:]],
    }
    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        print(
            f"self-healer status: signatures={summary['known_failure_signatures']} "
            f"scars={summary['scars_recorded']}"
        )
    return 0


def cmd_watch(args: argparse.Namespace) -> int:
    cycles = 0
    while True:
        cycles += 1
        report = self_healer.run_heal_cycle(dry_run=args.dry_run, lookback_days=args.days)
        print(json.dumps({
            "cycle": cycles,
            "ok": report.get("ok"),
            "scars": len(report.get("scars_generated", [])),
            "halted": report.get("halted_by_killswitch", False),
        }))
        if args.max_cycles and cycles >= args.max_cycles:
            break
        clock.sleep(args.interval)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Marzneshin Self-Healer & Scar-Harness CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_obs = sub.add_parser("observe", help="Scan failures and record instincts")
    p_obs.add_argument("--days", type=int, default=2)
    p_obs.add_argument("--dry-run", action="store_true")
    p_obs.add_argument("--json", action="store_true")
    p_obs.set_defaults(func=cmd_observe)

    p_heal = sub.add_parser("heal", help="Run one fail-closed self-healing & scar cycle")
    p_heal.add_argument("--days", type=int, default=2)
    p_heal.add_argument("--dry-run", action="store_true")
    p_heal.add_argument("--json", action="store_true")
    p_heal.set_defaults(func=cmd_heal)

    p_st = sub.add_parser("status", help="Show recorded failure signatures and scars")
    p_st.add_argument("--json", action="store_true")
    p_st.set_defaults(func=cmd_status)

    p_w = sub.add_parser("watch", help="Run continuous 24/7 self-healing daemon loop")
    p_w.add_argument("--interval", type=int, default=300)
    p_w.add_argument("--days", type=int, default=2)
    p_w.add_argument("--dry-run", action="store_true")
    p_w.add_argument("--max-cycles", type=int, default=0, help="0 = infinite")
    p_w.set_defaults(func=cmd_watch)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

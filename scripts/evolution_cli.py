#!/usr/bin/env python3
"""evolution_cli.py — Thin CLI for ADR-035 Phase 3 Sandboxed 24/7 Evolution Loop.

    evolution_cli.py plan-from-digest [--date YYYY-MM-DD] [--dry-run] [--notify] [--json]
    evolution_cli.py mobile-brief [--proposal-id id | --all] [--dry-run] [--json]
    evolution_cli.py tri-plane-handoff [--proposal-id id | --all] [--dry-run] [--json]
    evolution_cli.py quota-planes [--json]
    evolution_cli.py approve <proposal_id> --by human:owner [--pin sha256:...] [--notify] [--json]
    evolution_cli.py reject <proposal_id> --by human:owner --reason "..." [--notify] [--json]
    evolution_cli.py remote-control-check [--json]
    evolution_cli.py status [--json]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib import clock, evolution_loop, paths, quota_planes  # noqa: E402
from lib.atomic import read_json  # noqa: E402


def cmd_plan_from_digest(args: argparse.Namespace) -> int:
    day = args.date or clock.now().date().isoformat()
    digest_path = paths.state_dir() / "intel" / "digests" / f"{day}.json"
    digest = read_json(digest_path, default=None)
    if not isinstance(digest, dict):
        out = {"ok": True, "proposals_created": 0, "note": f"no digest found for {day}"}
        print(json.dumps(out, indent=2) if args.json else out["note"])
        return 0
    res = evolution_loop.plan_proposals_from_digest(
        digest,
        dry_run=args.dry_run,
        notify_oob=args.notify,
    )
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(
            f"evolution plan ({day}): created={res.get('proposals_created', 0)} "
            f"skipped={len(res.get('skipped', []))} "
            f"spent=${res.get('daily_ledger', {}).get('usd_spent', 0.0):.2f}/${evolution_loop.DAILY_BUDGET_CAP_USD:.2f}"
        )
    return 0 if res.get("ok") else 2


def cmd_mobile_brief(args: argparse.Namespace) -> int:
    prop_dir = paths.state_dir() / "intel" / "proposals"
    if args.proposal_id:
        ids = [args.proposal_id]
    else:
        ids = [p.stem for p in sorted(prop_dir.glob("evo-*.json"))] if prop_dir.exists() else []
    results = [evolution_loop.render_mobile_approval_artifact(pid, dry_run=args.dry_run) for pid in ids]
    out = {"ok": all(r.get("ok") for r in results), "count": len(results), "artifacts": results}
    if args.json:
        print(json.dumps(out, indent=2, ensure_ascii=False))
    else:
        print(f"mobile-brief: rendered {len(results)} Remote Control PWA artifact(s)")
        for r in results:
            print(f"  - {r.get('proposal_id')}: {r.get('path') or r.get('error')}")
    return 0 if out["ok"] else 1


def cmd_decide(args: argparse.Namespace) -> int:
    res = evolution_loop.approve_proposal(
        args.proposal_id,
        approved_by=args.by,
        decision=args.decision,
        reason=getattr(args, "reason", ""),
        expected_pin=getattr(args, "pin", None),
        notify_oob=args.notify,
        dry_run=args.dry_run,
    )
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        if res.get("ok"):
            print(f"evolution {args.decision}: {res['proposal_id']} -> {res['status']} (pin={res['pin_hash'][:20]}...)")
        else:
            print(f"evolution {args.decision} FAILED: {res.get('error')}")
    return 0 if res.get("ok") else 1


def cmd_remote_control_check(args: argparse.Namespace) -> int:
    import shutil
    agy_bin = shutil.which("agy")
    report = {
        "timestamp": clock.iso(),
        "agy_cli_detected": bool(agy_bin),
        "agy_path": agy_bin,
        "pwa_url": "https://antigravity.google.com",
        "required_permission_preset": "Default / Request Review (NEVER Turbo / Always Proceed)",
        "enable_steps": [
            "Desktop: Settings -> Application -> Enable Remote Control (or run `agy --remote-control`)",
            "Mobile: Open https://antigravity.google.com -> Sign in with same Google Account -> Add to Home Screen (PWA)",
            "Mobile: Allow Push Notifications for antigravity.google.com",
            "Workflow: Generate mobile L1 cards with `python3 scripts/evolution_cli.py mobile-brief --all`",
        ],
    }
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print(f"Antigravity Remote Control Check | agy={agy_bin or 'desktop-app-only'} | PWA={report['pwa_url']}")
        print(f"Safety Preset: {report['required_permission_preset']}")
        for idx, step in enumerate(report["enable_steps"], 1):
            print(f"  {idx}. {step}")
    return 0


def cmd_tri_plane_handoff(args: argparse.Namespace) -> int:
    prop_dir = paths.state_dir() / "intel" / "proposals"
    if args.proposal_id:
        ids = [args.proposal_id]
    else:
        ids = [p.stem for p in sorted(prop_dir.glob("evo-*.json"))] if prop_dir.exists() else []
    results = [quota_planes.build_tri_plane_handoff(pid, dry_run=args.dry_run) for pid in ids]
    out = {"ok": all(r.get("ok") for r in results), "count": len(results), "handoffs": results}
    if args.json:
        print(json.dumps(out, indent=2, ensure_ascii=False))
    else:
        print(f"tri-plane-handoff: generated {len(results)} anti-drift context anchor(s)")
        for r in results:
            if r.get("ok"):
                print(f"  - {r.get('proposal_id')}: {r.get('path')} ({r.get('context_hash', '')[:20]}...)")
            else:
                print(f"  - ERROR: {r.get('error')}")
    return 0 if out["ok"] else 1


def cmd_quota_planes(args: argparse.Namespace) -> int:
    st = quota_planes.get_quota_plane_status()
    if args.json:
        print(json.dumps(st, indent=2, ensure_ascii=False))
    else:
        print(
            f"quota-planes: default_runner={st['default_runner']} "
            f"ide_quota_protected={st['antigravity_ide_quota_protected']} "
            f"handoffs_on_disk={st['handoffs_on_disk']} "
            f"planes={','.join(st['planes'])}"
        )
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    ledger = evolution_loop.load_daily_ledger()
    prop_dir = paths.state_dir() / "intel" / "proposals"
    props = sorted(prop_dir.glob("*.json")) if prop_dir.exists() else []
    summary = {
        "timestamp": clock.iso(),
        "daily_ledger": ledger,
        "daily_cap_usd": evolution_loop.DAILY_BUDGET_CAP_USD,
        "max_prs_per_day": evolution_loop.MAX_PRS_PER_DAY,
        "proposals_on_disk": len(props),
    }
    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        print(
            f"evolution status ({ledger['day']}): spent=${ledger['usd_spent']:.2f}/"
            f"${evolution_loop.DAILY_BUDGET_CAP_USD:.2f} PRs={ledger['prs_created']}/"
            f"{evolution_loop.MAX_PRS_PER_DAY} on_disk={len(props)}"
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Marzneshin Sandboxed Evolution Loop CLI (ADR-035)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_plan = sub.add_parser("plan-from-digest", help="Create L1 sandboxed proposals from daily intel digest")
    p_plan.add_argument("--date", help="Digest date YYYY-MM-DD (defaults to today)")
    p_plan.add_argument("--dry-run", action="store_true")
    p_plan.add_argument("--notify", action="store_true", help="Send redacted OOB notification")
    p_plan.add_argument("--json", action="store_true")
    p_plan.set_defaults(func=cmd_plan_from_digest)

    p_mb = sub.add_parser("mobile-brief", help="Render mobile-PWA artifacts for Antigravity Remote Control")
    p_mb.add_argument("--proposal-id", help="Single proposal ID to render (defaults to all)")
    p_mb.add_argument("--all", action="store_true", help="Render mobile-PWA artifacts for all proposals on disk")
    p_mb.add_argument("--dry-run", action="store_true")
    p_mb.add_argument("--json", action="store_true")
    p_mb.set_defaults(func=cmd_mobile_brief)

    p_tp = sub.add_parser("tri-plane-handoff", help="Generate anti-drift 3-plane context anchor (.context.md)")
    p_tp.add_argument("--proposal-id", help="Single proposal ID to anchor (defaults to all)")
    p_tp.add_argument("--all", action="store_true", help="Generate anchors for all proposals on disk")
    p_tp.add_argument("--dry-run", action="store_true")
    p_tp.add_argument("--json", action="store_true")
    p_tp.set_defaults(func=cmd_tri_plane_handoff)

    p_qp = sub.add_parser("quota-planes", help="Show active 3-plane quota isolation and handoff telemetry")
    p_qp.add_argument("--json", action="store_true")
    p_qp.set_defaults(func=cmd_quota_planes)

    p_app = sub.add_parser("approve", help="Approve an L1 evolution proposal with hash pinning")
    p_app.add_argument("proposal_id")
    p_app.add_argument("--by", default="human:owner")
    p_app.add_argument("--pin", help="Expected sha256 integrity pin from mobile brief")
    p_app.add_argument("--reason", default="")
    p_app.add_argument("--notify", action="store_true")
    p_app.add_argument("--dry-run", action="store_true")
    p_app.add_argument("--json", action="store_true")
    p_app.set_defaults(func=cmd_decide, decision="approve")

    p_rej = sub.add_parser("reject", help="Reject an L1 evolution proposal")
    p_rej.add_argument("proposal_id")
    p_rej.add_argument("--by", default="human:owner")
    p_rej.add_argument("--reason", required=True)
    p_rej.add_argument("--notify", action="store_true")
    p_rej.add_argument("--dry-run", action="store_true")
    p_rej.add_argument("--json", action="store_true")
    p_rej.set_defaults(func=cmd_decide, decision="reject")

    p_rc = sub.add_parser("remote-control-check", help="Print Antigravity Remote Control PWA setup & safety preset")
    p_rc.add_argument("--json", action="store_true")
    p_rc.set_defaults(func=cmd_remote_control_check)

    p_st = sub.add_parser("status", help="Show daily budget ledger and proposal counts")
    p_st.add_argument("--json", action="store_true")
    p_st.set_defaults(func=cmd_status)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

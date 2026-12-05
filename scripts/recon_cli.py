#!/usr/bin/env python3
"""recon_cli.py — Thin CLI for ADR-035 Tier 1 Recon (Verified Tech-Intel Harvester).

    recon_cli.py harvest [--channels github,rss,arxiv,gemini_grounding] [--expert id] [--dry-run] [--json]
    recon_cli.py export-brief [--item-id id] [--date YYYY-MM-DD] [--min-score 0.75] [--dry-run] [--json]
    recon_cli.py verify-expert --id handle --github URL [--stars N] [--years N] [--verified-org]
    recon_cli.py status [--json]
    recon_cli.py watch [--interval 21600] [--max-cycles 0]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib import clock, intel_harvester, intel_trust, paths  # noqa: E402
from lib.atomic import read_json  # noqa: E402


def cmd_harvest(args: argparse.Namespace) -> int:
    channels = {c.strip() for c in args.channels.split(",") if c.strip()} if args.channels else None
    report = intel_harvester.harvest_all(
        channels=channels,
        expert_filter=args.expert,
        dry_run=args.dry_run,
        min_score=args.min_score,
    )
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        st = report["stats"]
        print(
            f"recon harvest ({report['date']}): raw={st['raw_count']} "
            f"accepted={st['accepted_count']} high_value={st['high_value_count']} "
            f"blocked_i16={st['blocked_injection_count']} dup={st['duplicate_count']}"
        )
    return 0


def cmd_verify_expert(args: argparse.Namespace) -> int:
    candidate = {
        "id": args.id,
        "verifiable_links": {
            "github": args.github or "",
            "blog_url": args.blog or "",
            "orcid": args.orcid or "",
        },
        "github_stars": args.stars,
        "years_active": args.years,
        "peer_papers": args.papers,
        "verified_org": args.verified_org,
    }
    res = intel_trust.verify_expert_candidate(candidate)
    print(json.dumps(res.to_dict(), indent=2, ensure_ascii=False))
    return 0 if res.tier != "rejected" else 1


def cmd_status(args: argparse.Namespace) -> int:
    reg = intel_trust.load_experts_registry()
    experts = reg.get("experts", [])
    digests_dir = paths.state_dir() / "intel" / "digests"
    digests = sorted(digests_dir.glob("*.json")) if digests_dir.exists() else []
    seen = read_json(paths.state_dir() / "intel" / "seen_hashes.json", default={})
    summary = {
        "timestamp": clock.iso(),
        "registered_experts": len(experts),
        "tier1_verified": sum(1 for e in experts if e.get("trust_tier") == "tier1_verified"),
        "seen_hashes": len(seen) if isinstance(seen, dict) else 0,
        "digests_count": len(digests),
        "latest_digest": digests[-1].stem if digests else None,
    }
    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    else:
        print(
            f"recon status: experts={summary['registered_experts']} "
            f"(tier1={summary['tier1_verified']}) seen={summary['seen_hashes']} "
            f"digests={summary['digests_count']}"
        )
    return 0


def cmd_export_brief(args: argparse.Namespace) -> int:
    res = intel_harvester.export_desktop_research_brief(
        item_id=args.item_id,
        date_str=args.date,
        min_score=args.min_score,
        dry_run=args.dry_run,
    )
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        if not res.get("ok"):
            print(f"recon export-brief: {res.get('error')}")
            return 1
        print(f"recon export-brief ({res['date']}): exported={res['exported_count']} brief(s)")
        for b in res.get("briefs", []):
            print(f"  - {b['item_id']}: {b['path']}")
    return 0 if res.get("ok") else 1


def cmd_watch(args: argparse.Namespace) -> int:
    cycles = 0
    while True:
        cycles += 1
        rep = intel_harvester.harvest_all(dry_run=args.dry_run, min_score=args.min_score)
        print(json.dumps({"cycle": cycles, "stats": rep["stats"]}))
        if args.max_cycles and cycles >= args.max_cycles:
            break
        clock.sleep(args.interval)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Marzneshin Tier 1 Recon — Verified Tech-Intel CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_h = sub.add_parser("harvest", help="Harvest verified expert sources")
    p_h.add_argument("--channels", help="Comma-separated: github,rss,arxiv,gemini_grounding")
    p_h.add_argument("--expert", help="Filter by single expert id")
    p_h.add_argument("--min-score", type=float, default=0.25)
    p_h.add_argument("--dry-run", action="store_true")
    p_h.add_argument("--json", action="store_true")
    p_h.set_defaults(func=cmd_harvest)

    p_b = sub.add_parser("export-brief", help="Export I16-fenced Markdown briefs for Gemini App Desktop")
    p_b.add_argument("--item-id", help="Specific intel item_id to export (defaults to all items >= min-score)")
    p_b.add_argument("--date", help="Digest date YYYY-MM-DD (defaults to today)")
    p_b.add_argument("--min-score", type=float, default=0.75)
    p_b.add_argument("--dry-run", action="store_true")
    p_b.add_argument("--json", action="store_true")
    p_b.set_defaults(func=cmd_export_brief)

    p_v = sub.add_parser("verify-expert", help="Run multi-signal credibility verification on a candidate")
    p_v.add_argument("--id", required=True)
    p_v.add_argument("--github", default="")
    p_v.add_argument("--blog", default="")
    p_v.add_argument("--orcid", default="")
    p_v.add_argument("--stars", type=int, default=0)
    p_v.add_argument("--years", type=int, default=0)
    p_v.add_argument("--papers", type=int, default=0)
    p_v.add_argument("--verified-org", action="store_true")
    p_v.set_defaults(func=cmd_verify_expert)

    p_s = sub.add_parser("status", help="Show Recon Trust Graph & digest status")
    p_s.add_argument("--json", action="store_true")
    p_s.set_defaults(func=cmd_status)

    p_w = sub.add_parser("watch", help="Run continuous 24/7 Recon loop")
    p_w.add_argument("--interval", type=int, default=21600, help="Seconds between harvests (default 6h)")
    p_w.add_argument("--min-score", type=float, default=0.25)
    p_w.add_argument("--dry-run", action="store_true")
    p_w.add_argument("--max-cycles", type=int, default=0)
    p_w.set_defaults(func=cmd_watch)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

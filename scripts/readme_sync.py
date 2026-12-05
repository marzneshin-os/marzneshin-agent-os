#!/usr/bin/env python3
"""readme_sync.py — Executive README governance & deterministic sync CLI.

Usage:
    python3 scripts/readme_sync.py --check                 # exit 1 on drift or broken links
    python3 scripts/readme_sync.py --update                # atomically sync managed blocks
    python3 scripts/readme_sync.py --impact --staged       # executive impact for staged diff
    python3 scripts/readme_sync.py --impact --range A..B   # executive impact for git range
    python3 scripts/readme_sync.py --impact --files f1 f2  # executive impact for explicit files
    python3 scripts/readme_sync.py --impact --strict       # exit 1 if executive review needed

Exit codes:
    0 = clean / synced / no action required
    1 = drift detected, broken link, or unaddressed executive impact (--strict)
    2 = unexpected error (fail-closed)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from lib import paths, readme_sync  # noqa: E402


def _print_impact_human(report: dict) -> None:
    print(f"README Executive Verdict: {report['verdict']}")
    print(
        f"  changed_files={report['changed_files_count']} "
        f"readme_touched={report['readme_touched']} "
        f"acknowledged={report['acknowledged']}"
    )
    if report["auto_sync_sections"]:
        print(f"  auto-sync sections: {', '.join(report['auto_sync_sections'])}")
    if report["executive_review_sections"]:
        print(
            f"  executive-review sections: {', '.join(report['executive_review_sections'])}"
        )
    if report["strategic_pillars"]:
        print(f"  strategic pillars: {', '.join(report['strategic_pillars'])}")
    for trig in report["triggers"][:15]:
        print(f"  - [{trig['tier']}] {trig['file']} -> {', '.join(trig['sections'])} ({trig['reason']})")
    if report["needs_executive_action"]:
        print(
            "  ACTION REQUIRED: Update impacted README.md sections (or acknowledge with "
            "`[readme-reviewed]` in commit message / MARZ_README_REVIEWED=1 if no prose change is warranted)."
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="readme_sync.py",
        description="Executive README governance, drift check, and deterministic sync.",
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="Verify README.md has no drift or broken links")
    mode.add_argument("--update", action="store_true", help="Atomically sync managed sections in README.md")
    mode.add_argument("--impact", action="store_true", help="Analyze change impact on README.md sections")

    parser.add_argument("--staged", action="store_true", help="With --impact: inspect git staged diff")
    parser.add_argument("--range", dest="git_range", help="With --impact: inspect git diff range (e.g. origin/main...HEAD)")
    parser.add_argument("--files", nargs="*", help="With --impact: explicit list of changed file paths")
    parser.add_argument("--commit-msg", default="", help="With --impact: commit message text to check for [readme-reviewed]")
    parser.add_argument("--strict", action="store_true", help="With --impact: exit 1 if executive review is unaddressed")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON output")
    args = parser.parse_args(argv)

    repo = paths.repo_root()

    if args.check:
        res = readme_sync.check_readme(repo)
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            mark = "PASS" if res["ok"] else "FAIL"
            print(f"[{mark}] readme")
            for p in res["problems"]:
                print(f"  - {p}")
        return 0 if res["ok"] else 1

    if args.update:
        res = readme_sync.update_readme(repo)
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            if not res["ok"]:
                print("[FAIL] readme update")
                for p in res["problems"]:
                    print(f"  - {p}")
            elif res["updated"]:
                print(f"[UPDATED] README.md sections: {', '.join(res['changed_sections'])}")
            else:
                print("[OK] README.md already up to date")
        return 0 if res["ok"] else 1

    # --impact
    if args.files is not None:
        changed = list(args.files)
    else:
        changed = readme_sync.git_changed_files(
            repo, staged=args.staged, git_range=args.git_range
        )
    reviewed_override = os.environ.get("MARZ_README_REVIEWED", "").strip() in ("1", "true", "yes")
    report = readme_sync.analyze_change_impact(
        changed,
        commit_message=args.commit_msg,
        reviewed_override=reviewed_override,
    )
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        _print_impact_human(report)

    if args.strict and report["needs_executive_action"]:
        return 1
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"readme_sync: error: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(2)

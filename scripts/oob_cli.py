#!/usr/bin/env python3
"""oob_cli.py — Secret-Safe Diagnostics & Live Test CLI for ADR-035 Grounding & OOB.

Never prints raw secrets (Iron Rule 4 / I6).

    oob_cli.py status [--json]
    oob_cli.py test [--title "..."] [--dry-run] [--json]
    oob_cli.py test-grounding [--query "..."] [--json]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib import clock, env_loader, intel_harvester, oob_notifier  # noqa: E402


def cmd_status(args: argparse.Namespace) -> int:
    st = env_loader.secret_status()
    dotenv_exists = env_loader.dotenv_path().is_file()
    payload = {
        "timestamp": clock.iso(),
        "dotenv_exists": dotenv_exists,
        "gemini_grounding_ready": bool(st["GEMINI_API_KEY"]["configured"]),
        "telegram_oob_ready": bool(st["TELEGRAM_BOT_TOKEN"]["configured"] and st["TELEGRAM_CHAT_ID"]["configured"]),
        "webhook_oob_ready": bool(st["MARZ_OOB_WEBHOOK_URL"]["configured"]),
        "vertex_adk_ready": bool(st["GOOGLE_CLOUD_PROJECT"]["configured"] and st["VERTEX_AGENT_ENGINE_ID"]["configured"]),
        "keys": st,
    }
    if args.json:
        print(json.dumps(payload, indent=2))
        return 0

    print(f"ADR-035 Live Connectivity & Secrets Status (.env exists={dotenv_exists})")
    print("-" * 68)
    for k, info in st.items():
        mark = "SET    " if info["configured"] else "MISSING"
        print(f"  [{mark}] {k:<24} (source: {info['source']})")
    print("-" * 68)
    print(
        f"Ready: Gemini Grounding={payload['gemini_grounding_ready']} | "
        f"Telegram OOB={payload['telegram_oob_ready']} | "
        f"Webhook OOB={payload['webhook_oob_ready']} | "
        f"Vertex ADK={payload['vertex_adk_ready']}"
    )
    return 0


def cmd_test(args: argparse.Namespace) -> int:
    rec = oob_notifier.notify(
        title=args.title,
        body="Live OOB connectivity verification from Marzneshin Agent OS (ADR-035).",
        severity="INFO",
        dry_run=args.dry_run,
    )
    if args.json:
        print(json.dumps(rec, indent=2, ensure_ascii=False))
    else:
        attempted = rec.get("channels_attempted", [])
        if not attempted:
            print(f"OOB test logged locally (dry_run={args.dry_run}, external_channels=0 configured).")
        else:
            for ch in attempted:
                print(f"  [{ch['channel']}] ok={ch['ok']} status={ch['status']}")
    ok = all(ch.get("ok") for ch in rec.get("channels_attempted", []))
    return 0 if ok else 1


def cmd_test_grounding(args: argparse.Namespace) -> int:
    if not env_loader.get_env("GEMINI_API_KEY"):
        out = {"ok": False, "error": "GEMINI_API_KEY is not configured in environment or .env"}
        print(json.dumps(out, indent=2) if args.json else out["error"])
        return 1
    items = intel_harvester.fetch_gemini_grounded_intel(
        args.query,
        expert_id="google-deepmind-adk",
        trust_tier="tier1_verified",
    )
    out = {
        "ok": len(items) > 0,
        "count": len(items),
        "citations": items[0].citations if items else [],
        "preview": items[0].content[:240] if items else "",
    }
    if args.json:
        print(json.dumps(out, indent=2, ensure_ascii=False))
    else:
        print(f"Gemini Search Grounding: ok={out['ok']} items={out['count']} citations={len(out['citations'])}")
        for c in out["citations"][:5]:
            print(f"  - {c}")
    return 0 if out["ok"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ADR-035 Grounding & OOB Notification CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_st = sub.add_parser("status", help="Inspect secret readiness without printing values")
    p_st.add_argument("--json", action="store_true")
    p_st.set_defaults(func=cmd_status)

    p_t = sub.add_parser("test", help="Send a redacted OOB test alert")
    p_t.add_argument("--title", default="Marzneshin OOB Test Alert")
    p_t.add_argument("--dry-run", action="store_true")
    p_t.add_argument("--json", action="store_true")
    p_t.set_defaults(func=cmd_test)

    p_g = sub.add_parser("test-grounding", help="Verify live Gemini API Google Search Grounding")
    p_g.add_argument("--query", default="Google ADK Vertex AI Agent Engine latest release")
    p_g.add_argument("--json", action="store_true")
    p_g.set_defaults(func=cmd_test_grounding)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

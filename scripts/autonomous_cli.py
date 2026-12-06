#!/usr/bin/env python3
"""autonomous_cli.py — Thin CLI for ADR-035 Unified Closed-Loop Autonomous Engine.

    autonomous_cli.py cycle [--channels github,rss,arxiv,gemini_grounding] [--skip-harvest] [--notify] [--auto-reconcile] [--notify-digest] [--dry-run] [--json]
    autonomous_cli.py status [--json]
    autonomous_cli.py watch [--interval 600] [--max-cycles 0] [--notify] [--auto-reconcile|--no-auto-reconcile] [--notify-digest|--no-notify-digest] [--dry-run]
    autonomous_cli.py notify-digest [--date YYYY-MM-DD] [--force] [--top 5] [--dry-run] [--json]
    autonomous_cli.py install-guide [--target windows|wsl|all]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib import autonomous_daemon, clock, paths  # noqa: E402


def cmd_cycle(args: argparse.Namespace) -> int:
    channels = {c.strip() for c in args.channels.split(",") if c.strip()} if args.channels else None
    snap = autonomous_daemon.run_closed_loop_cycle(
        dry_run=args.dry_run,
        harvest_channels=channels,
        run_harvest=not args.skip_harvest,
        notify_oob=args.notify,
        auto_reconcile=args.auto_reconcile,
        notify_digest=args.notify_digest,
    )
    if args.json:
        print(json.dumps(snap, indent=2, ensure_ascii=False))
    else:
        if snap.get("halted_fail_closed"):
            print(f"autonomous cycle HALTED (fail-closed): {snap.get('reason')}")
            return 2
        sh = snap.get("self_healer") or {}
        rc = snap.get("recon") or {}
        ev = snap.get("evolution") or {}
        dn = snap.get("digest_notification") or {}
        digest_tag = (
            "sent" if dn.get("sent") else ("dup-skip" if dn.get("skipped_duplicate") else "off")
        )
        print(
            f"autonomous cycle {snap['cycle_id']} OK | "
            f"healer(obs={sh.get('total_observed', 0)}, scars={len(sh.get('scars_generated', []))}) | "
            f"recon(acc={rc.get('accepted_count', 0)}, blk_i16={rc.get('blocked_injection_count', 0)}) | "
            f"evo(l1_props={ev.get('proposals_created', 0)}) | digest={digest_tag}"
        )
    return 0 if snap.get("ok") else 2


def cmd_status(args: argparse.Namespace) -> int:
    st = autonomous_daemon.get_unified_status()
    if args.json:
        print(json.dumps(st, indent=2, ensure_ascii=False))
    else:
        s = st["safety"]
        h = st["self_healer"]
        r = st["recon"]
        e = st["evolution"]
        print(
            f"autonomous status [{st['world']}] | ks={s['killswitch_verdict']} dm={s['deadman_name']} | "
            f"scars={h['scars_recorded']} | experts={r['tier1_verified']}/{r['registered_experts']} | "
            f"budget=${e['usd_spent']:.2f}/${e['daily_cap_usd']:.2f} PRs={e['prs_created']}/{e['max_prs_per_day']}"
        )
    return 0


def cmd_watch(args: argparse.Namespace) -> int:
    notify_digest = args.notify_digest if args.notify_digest is not None else bool(args.notify)
    cycles = 0
    while True:
        cycles += 1
        snap = autonomous_daemon.run_closed_loop_cycle(
            dry_run=args.dry_run,
            run_harvest=not args.skip_harvest,
            notify_oob=args.notify,
            auto_reconcile=args.auto_reconcile,
            notify_digest=notify_digest,
        )
        dn = snap.get("digest_notification") or {}
        pm = (snap.get("preflight") or {}).get("pacemaker") or {}
        print(json.dumps({
            "cycle": cycles,
            "cycle_id": snap.get("cycle_id"),
            "ok": snap.get("ok"),
            "halted": snap.get("halted_fail_closed"),
            "pacemaker_verdict": pm.get("verdict"),
            "oob_notified": snap.get("oob_notified"),
            "digest_sent": bool(dn.get("sent", False)),
        }))
        if snap.get("halted_fail_closed") or (args.max_cycles and cycles >= args.max_cycles):
            break
        clock.sleep(args.interval)
    return 0


def cmd_notify_digest(args: argparse.Namespace) -> int:
    res = autonomous_daemon.send_daily_digest_summary(
        date_str=args.date,
        force=args.force,
        dry_run=args.dry_run,
        top_n=args.top,
    )
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        if res.get("sent"):
            chans = (res.get("oob_record") or {}).get("channels_attempted") or []
            chan_summary = ", ".join(f"{c['channel']}:{c['status']}" for c in chans) or "local-audit-only"
            print(
                f"digest SENT ({res['date']}) | items={res.get('items_included', 0)} "
                f"pending_l1={res.get('pending_proposals', 0)} | channels=[{chan_summary}]"
            )
        elif res.get("skipped_duplicate"):
            print(f"digest SKIPPED (anti-spam duplicate for {res['date']}; pass --force to resend)")
        else:
            print(f"digest NOT SENT: {res.get('reason', 'unknown')}")
            return 1
    return 0


def cmd_install_guide(args: argparse.Namespace) -> int:
    repo = paths.repo_root()
    win_repo = str(repo)
    if args.target in ("windows", "all"):
        print("=== Windows Task Scheduler (24/7 Autostart on Logon) ===")
        print(
            'schtasks /Create /TN "MarzneshinAutonomousLoop" /SC ONLOGON /RL HIGHEST /F '
            f'/TR "cmd.exe /c cd /d \\"{win_repo}\\" && python3 scripts\\autonomous_cli.py watch '
            '--interval 600 --notify --auto-reconcile --notify-digest"'
        )
        print('To start immediately: schtasks /Run /TN "MarzneshinAutonomousLoop"')
        print('To stop/remove:       schtasks /Delete /TN "MarzneshinAutonomousLoop" /F')
        print()
    if args.target in ("wsl", "all"):
        print("=== WSL / Linux systemd User Service (~/.config/systemd/user/marzneshin-autonomous.service) ===")
        print(
            "[Unit]\n"
            "Description=Marzneshin ADR-035 24/7 Autonomous Self-Healing & Intel Loop\n"
            "After=network-online.target\n\n"
            "[Service]\n"
            "Type=simple\n"
            "WorkingDirectory=/mnt/c/Ubuntu/home/asus/code/marzneshin-agent-os\n"
            "ExecStart=/usr/bin/python3 scripts/autonomous_cli.py watch --interval 600 --notify --auto-reconcile --notify-digest\n"
            "Restart=on-failure\n"
            "RestartSec=30\n\n"
            "[Install]\n"
            "WantedBy=default.target\n\n"
            "Enable: systemctl --user daemon-reload && systemctl --user enable --now marzneshin-autonomous.service"
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Marzneshin Unified 24/7 Autonomous Loop CLI (ADR-035)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_c = sub.add_parser("cycle", help="Run one closed-loop self-healing + recon + evolution cycle")
    p_c.add_argument("--channels", help="Comma-separated harvest channels")
    p_c.add_argument("--skip-harvest", action="store_true", help="Reuse today's digest without network fetch")
    p_c.add_argument("--notify", action="store_true", help="Send redacted OOB alerts on scars/proposals/halts")
    p_c.add_argument("--auto-reconcile", action="store_true", help="Run fail-closed K1/K2/K5 heartbeat pacemaker before cycle")
    p_c.add_argument("--notify-digest", action="store_true", help="Send once-per-day anti-spam verified digest summary")
    p_c.add_argument("--dry-run", action="store_true")
    p_c.add_argument("--json", action="store_true")
    p_c.set_defaults(func=cmd_cycle)

    p_s = sub.add_parser("status", help="Show unified status across all ADR-035 subsystems")
    p_s.add_argument("--json", action="store_true")
    p_s.set_defaults(func=cmd_status)

    p_w = sub.add_parser("watch", help="Run continuous 24/7 closed-loop daemon")
    p_w.add_argument("--interval", type=int, default=600, help="Cycle interval in seconds (default 600s < 15m killswitch freshness)")
    p_w.add_argument("--skip-harvest", action="store_true")
    p_w.add_argument("--notify", action="store_true", help="Send redacted OOB alerts + daily digest")
    p_w.add_argument("--auto-reconcile", dest="auto_reconcile", action="store_true", default=True, help="Keep K1/K2/K5 heartbeat fresh fail-closed (default: on)")
    p_w.add_argument("--no-auto-reconcile", dest="auto_reconcile", action="store_false", help="Disable local K1/K2/K5 pacemaker")
    p_w.add_argument("--notify-digest", dest="notify_digest", action="store_true", default=None, help="Enable once-per-day Telegram digest summary")
    p_w.add_argument("--no-notify-digest", dest="notify_digest", action="store_false", help="Disable daily Telegram digest summary")
    p_w.add_argument("--dry-run", action="store_true")
    p_w.add_argument("--max-cycles", type=int, default=0)
    p_w.set_defaults(func=cmd_watch)

    p_d = sub.add_parser("notify-digest", help="Push verified daily tech-intel digest + pending L1 proposals to Telegram")
    p_d.add_argument("--date", help="Digest date YYYY-MM-DD (defaults to today or latest available)")
    p_d.add_argument("--force", action="store_true", help="Bypass anti-spam deduplication and resend")
    p_d.add_argument("--top", type=int, default=5, help="Number of top verified items to include")
    p_d.add_argument("--dry-run", action="store_true")
    p_d.add_argument("--json", action="store_true")
    p_d.set_defaults(func=cmd_notify_digest)

    p_i = sub.add_parser("install-guide", help="Print copy-paste OS autostart commands (Windows Task Scheduler / WSL systemd)")
    p_i.add_argument("--target", choices=["windows", "wsl", "all"], default="all")
    p_i.set_defaults(func=cmd_install_guide)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

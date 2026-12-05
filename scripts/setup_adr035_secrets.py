#!/usr/bin/env python3
"""setup_adr035_secrets.py — Zero-Leak Interactive Setup for ADR-035 Secrets.

Securely prompts via getpass (never echoes secrets, never writes to chat/git),
stores values in gitignored `.env`, optionally pushes them to GitHub Actions
Secrets via `gh secret set` (piped over stdin), and runs live readiness checks.

    python3 scripts/setup_adr035_secrets.py [--sync-github] [--test]
"""

from __future__ import annotations

import argparse
import getpass
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib import env_loader  # noqa: E402

PROMPTS = [
    ("GEMINI_API_KEY", "Gemini API Key (Google AI Studio — for Google Search Grounding)", True),
    ("TELEGRAM_BOT_TOKEN", "Telegram Bot Token (optional — for OOB alerts)", True),
    ("TELEGRAM_CHAT_ID", "Telegram Chat ID (optional — paired with Bot Token)", False),
    ("MARZ_OOB_WEBHOOK_URL", "OOB Webhook URL for Slack/Moxt/Discord (optional)", True),
]


def _detect_origin_repo() -> str:
    """Detect owner/repo from git `origin` remote so `gh secret set` works with multiple remotes."""
    try:
        proc = subprocess.run(
            ["git", "remote", "get-url", "origin"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        url = proc.stdout.strip()
    except Exception:
        return ""
    if not url:
        return ""
    if url.endswith(".git"):
        url = url[:-4]
    if "github.com/" in url:
        return url.split("github.com/", 1)[1].strip("/")
    if "github.com:" in url:
        return url.split("github.com:", 1)[1].strip("/")
    return ""


def sync_to_github_secrets(updates: dict[str, str], *, repo: str = "") -> list[tuple[str, bool, str]]:
    """Push updated keys to GitHub Actions Secrets via `gh secret set` over stdin."""
    gh = shutil.which("gh")
    if not gh:
        return [("*", False, "gh CLI not found in PATH")]
    target_repo = repo.strip() or _detect_origin_repo()
    results: list[tuple[str, bool, str]] = []
    for key, val in updates.items():
        cmd = [gh, "secret", "set", key]
        if target_repo:
            cmd.extend(["-R", target_repo])
        proc = subprocess.run(
            cmd,
            input=val,
            text=True,
            capture_output=True,
            timeout=20,
        )
        ok = proc.returncode == 0
        detail = f"synced ({target_repo or 'default'})" if ok else (proc.stderr.strip() or proc.stdout.strip() or f"exit {proc.returncode}")[:120]
        results.append((key, ok, detail))
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Zero-leak interactive setup for ADR-035 secrets")
    parser.add_argument("--sync-github", action="store_true", help="Also push entered secrets to GitHub Actions via gh CLI")
    parser.add_argument("--sync-from-dotenv", action="store_true", help="Push existing ADR-035 keys from .env to GitHub Secrets without prompting")
    parser.add_argument("--repo", default="", help="GitHub owner/repo for gh secret set (defaults to git origin)")
    parser.add_argument("--test", action="store_true", help="Run live OOB & Grounding checks after saving")
    args = parser.parse_args(argv)

    if args.sync_from_dotenv:
        loaded = env_loader.parse_dotenv()
        to_sync = {k: loaded[k] for k, _, _ in PROMPTS if loaded.get(k, "").strip()}
        if not to_sync:
            print("No ADR-035 keys found in .env to sync.")
            return 1
        print(f"Syncing {len(to_sync)} key(s) from .env to GitHub Actions Secrets...")
        all_ok = True
        for k, ok, detail in sync_to_github_secrets(to_sync, repo=args.repo):
            print(f"  [{'OK' if ok else 'FAIL'}] {k}: {detail}")
            if not ok:
                all_ok = False
        return 0 if all_ok else 1

    print("Marzneshin ADR-035 Secret Setup (gitignored .env — press Enter to skip any key)")
    print("-" * 72)
    current = env_loader.secret_status()
    updates: dict[str, str] = {}
    for key, label, secret in PROMPTS:
        state = "already SET" if current[key]["configured"] else "MISSING"
        prompt_text = f"{key} [{state}] — {label}: "
        val = (getpass.getpass(prompt_text) if secret else input(prompt_text)).strip()
        if val:
            updates[key] = val

    if updates:
        out_path = env_loader.upsert_dotenv(updates)
        print(f"\nSaved {len(updates)} key(s) securely to {out_path} (gitignored).")
        if args.sync_github:
            print("Syncing to GitHub Actions Secrets via `gh secret set`...")
            for k, ok, detail in sync_to_github_secrets(updates, repo=args.repo):
                print(f"  [{'OK' if ok else 'FAIL'}] {k}: {detail}")
    else:
        print("\nNo new keys entered; .env unchanged.")

    if args.test:
        print("\nRunning readiness & live verification...")
        subprocess.run([sys.executable, str(Path(__file__).resolve().parent / "oob_cli.py"), "status"], check=False)
        if env_loader.get_env("GEMINI_API_KEY"):
            subprocess.run([sys.executable, str(Path(__file__).resolve().parent / "oob_cli.py"), "test-grounding"], check=False)
        if env_loader.get_env("TELEGRAM_BOT_TOKEN") or env_loader.get_env("MARZ_OOB_WEBHOOK_URL"):
            subprocess.run([sys.executable, str(Path(__file__).resolve().parent / "oob_cli.py"), "test"], check=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

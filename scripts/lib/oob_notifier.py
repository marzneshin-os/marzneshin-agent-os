"""Out-of-Band (OOB) Notification Adapter (ADR-035 Phase 3, resolves blocker O4).

Python stdlib-only. Every outbound payload is redacted via lib.redact (I6) and
logged to state/intel/notifications.ndjson for auditability.

Supported channels (configured purely via environment variables — zero secrets in repo):
  - Telegram Bot API: TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID
  - Generic Webhook (Moxt / Slack / Discord): MARZ_OOB_WEBHOOK_URL
  - Always-on local SSoT audit log: state/intel/notifications.ndjson
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any, Callable

from . import clock, env_loader, paths, redact
from .atomic import append_ndjson

HttpSender = Callable[[str, dict[str, Any], float], tuple[int, str]]


def _default_post_json(url: str, payload: dict[str, Any], timeout_s: float = 8.0) -> tuple[int, str]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json", "User-Agent": "Marzneshin-OOB/1.0"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            return int(resp.getcode()), resp.read().decode("utf-8", errors="replace")[:300]
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read().decode("utf-8", errors="replace")[:300]
    except Exception as exc:
        return 0, str(exc)[:200]


def notify(
    *,
    title: str,
    body: str,
    severity: str = "INFO",
    link: str = "",
    dry_run: bool = False,
    max_body_chars: int = 3500,
    disable_web_page_preview: bool = True,
    sender: HttpSender = _default_post_json,
) -> dict[str, Any]:
    """Send a redacted OOB alert to configured external channels + local audit log."""
    body_limit = max(200, min(int(max_body_chars), 3600))
    safe_title = redact.redact_text(title)[:180]
    safe_body = redact.redact_text(body)[:body_limit]
    safe_link = redact.redact_text(link)[:300]
    formatted = f"[{severity.upper()}] {safe_title}\n{safe_body}"
    if safe_link:
        formatted += f"\nLink: {safe_link}"

    delivered: list[dict[str, Any]] = []
    world = paths.current_world()

    # Never perform external network delivery during simulation or dry-run.
    if not dry_run and world == "prod":
        tg_token = env_loader.get_env("TELEGRAM_BOT_TOKEN")
        tg_chat = env_loader.get_env("TELEGRAM_CHAT_ID")
        if tg_token and tg_chat:
            tg_url = f"https://api.telegram.org/bot{tg_token}/sendMessage"
            code, detail = sender(
                tg_url,
                {
                    "chat_id": tg_chat,
                    "text": formatted,
                    "disable_web_page_preview": disable_web_page_preview,
                },
                8.0,
            )
            delivered.append({"channel": "telegram", "ok": 200 <= code < 300, "status": code, "detail": redact.redact_text(detail)})

        webhook_url = env_loader.get_env("MARZ_OOB_WEBHOOK_URL")
        if webhook_url:
            code, detail = sender(
                webhook_url,
                {"text": formatted, "title": safe_title, "severity": severity.upper(), "link": safe_link},
                8.0,
            )
            delivered.append({"channel": "webhook", "ok": 200 <= code < 300, "status": code, "detail": redact.redact_text(detail)})

    record = {
        "ts": clock.iso(),
        "world": world,
        "dry_run": dry_run,
        "severity": severity.upper(),
        "title": safe_title,
        "body": safe_body,
        "link": safe_link,
        "channels_attempted": delivered,
    }
    if not dry_run:
        append_ndjson(paths.state_dir() / "intel" / "notifications.ndjson", record)
    return record

"""Out-of-Band (OOB) Notification Adapter (ADR-035 Phase 3, resolves blocker O4).

Python stdlib-only. Every outbound payload is redacted via lib.redact (I6) and
logged to state/intel/notifications.ndjson for auditability.

Supported channels (configured purely via environment variables — zero secrets in repo):
  - Telegram Bot API: TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID
  - Generic Webhook (Moxt / Slack / Discord): MARZ_OOB_WEBHOOK_URL
  - Always-on local SSoT audit log: state/intel/notifications.ndjson
"""

from __future__ import annotations

import hashlib
import json
import os
import urllib.error
import urllib.request
from typing import Any, Callable

from . import clock, env_loader, paths, redact
from .atomic import append_ndjson

HttpSender = Callable[[str, dict[str, Any], float], tuple[int, str]]
RawHttpSender = Callable[[str, bytes, dict[str, str], float], tuple[int, str]]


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


def _default_post_raw(
    url: str,
    data: bytes,
    headers: dict[str, str],
    timeout_s: float = 12.0,
) -> tuple[int, str]:
    req_headers = {"User-Agent": "Marzneshin-OOB/1.0"}
    req_headers.update(headers)
    req = urllib.request.Request(url, data=data, headers=req_headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            return int(resp.getcode()), resp.read().decode("utf-8", errors="replace")[:300]
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read().decode("utf-8", errors="replace")[:300]
    except Exception as exc:
        return 0, str(exc)[:200]


def build_multipart_form_data(
    fields: dict[str, str],
    files: list[tuple[str, str, bytes, str]],
    *,
    boundary: str | None = None,
) -> tuple[bytes, str]:
    """Build RFC 2046 multipart/form-data body using Python stdlib only."""
    b = boundary or ("----MarzneshinBoundary" + hashlib.sha256(clock.iso().encode("utf-8")).hexdigest()[:16])
    crlf = b"\r\n"
    chunks: list[bytes] = []

    for name, value in fields.items():
        safe_name = str(name).replace('"', "_")
        chunks.append(f"--{b}".encode("ascii") + crlf)
        chunks.append(f'Content-Disposition: form-data; name="{safe_name}"'.encode("utf-8") + crlf + crlf)
        chunks.append(str(value).encode("utf-8") + crlf)

    for field_name, filename, content_bytes, content_type in files:
        safe_field = str(field_name).replace('"', "_")
        safe_file = str(filename).replace('"', "_").replace("\r", "").replace("\n", "")
        chunks.append(f"--{b}".encode("ascii") + crlf)
        chunks.append(
            f'Content-Disposition: form-data; name="{safe_field}"; filename="{safe_file}"'.encode("utf-8") + crlf
        )
        chunks.append(f"Content-Type: {content_type}".encode("ascii") + crlf + crlf)
        chunks.append(content_bytes + crlf)

    chunks.append(f"--{b}--".encode("ascii") + crlf)
    return b"".join(chunks), f"multipart/form-data; boundary={b}"


def send_document(
    *,
    filename: str,
    content: str | bytes,
    caption: str = "",
    severity: str = "INFO",
    content_type: str = "text/markdown; charset=utf-8",
    dry_run: bool = False,
    max_caption_chars: int = 950,
    doc_sender: RawHttpSender = _default_post_raw,
) -> dict[str, Any]:
    """Send a redacted document attachment via Telegram Bot API sendDocument (stdlib multipart/form-data)."""
    safe_filename = redact.redact_text(filename).replace("/", "_").replace("\\", "_").strip()[:120] or "brief.md"
    cap_limit = max(100, min(int(max_caption_chars), 1000))
    safe_caption = redact.redact_text(caption)[:cap_limit]

    if isinstance(content, bytes):
        raw_text = content.decode("utf-8", errors="replace")
    else:
        raw_text = str(content)
    safe_bytes = redact.redact_text(raw_text).encode("utf-8")

    delivered: list[dict[str, Any]] = []
    world = paths.current_world()

    if not dry_run and world == "prod":
        tg_token = env_loader.get_env("TELEGRAM_BOT_TOKEN")
        tg_chat = env_loader.get_env("TELEGRAM_CHAT_ID")
        if tg_token and tg_chat:
            tg_url = f"https://api.telegram.org/bot{tg_token}/sendDocument"
            fields: dict[str, str] = {"chat_id": tg_chat}
            if safe_caption:
                fields["caption"] = safe_caption
            body_bytes, header_ct = build_multipart_form_data(
                fields,
                [("document", safe_filename, safe_bytes, content_type)],
            )
            code, detail = doc_sender(tg_url, body_bytes, {"Content-Type": header_ct}, 12.0)
            delivered.append({
                "channel": "telegram_document",
                "ok": 200 <= code < 300,
                "status": code,
                "detail": redact.redact_text(detail),
            })

    record = {
        "ts": clock.iso(),
        "type": "document",
        "world": world,
        "dry_run": dry_run,
        "severity": severity.upper(),
        "filename": safe_filename,
        "caption": safe_caption,
        "bytes_len": len(safe_bytes),
        "channels_attempted": delivered,
    }
    if not dry_run:
        append_ndjson(paths.state_dir() / "intel" / "notifications.ndjson", record)
    return record

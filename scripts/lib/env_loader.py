"""Secret-Safe .env Loader & Status Inspector (ADR-035, Iron Rule 4 / I6).

Python stdlib-only. Resolves configuration from process environment first, then
falls back to the gitignored `.env` file at `paths.repo_root() / ".env"`.

Never logs, prints, or returns raw secret values from status helpers.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Iterable

from . import paths

ADR035_SECRET_KEYS = (
    "GEMINI_API_KEY",
    "GITHUB_TOKEN",
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_CHAT_ID",
    "MARZ_OOB_WEBHOOK_URL",
    "GOOGLE_CLOUD_PROJECT",
    "VERTEX_AGENT_ENGINE_ID",
)


def dotenv_path(repo_root: Path | None = None) -> Path:
    return (repo_root or paths.repo_root()) / ".env"


def parse_dotenv(path: Path | None = None) -> dict[str, str]:
    """Parse KEY=VALUE pairs from a .env file without mutating os.environ."""
    target = path or dotenv_path()
    if not target.is_file():
        return {}
    out: dict[str, str] = {}
    try:
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return {}
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        if key:
            out[key] = val
    return out


def get_env(name: str, default: str = "", *, repo_root: Path | None = None) -> str:
    """Resolve `name` preferring project `.env` over stale host os.environ.

    In CI/GitHub Actions (where `.env` does not exist), seamlessly falls back
    to `os.environ`. Locally, project `.env` wins so newly configured keys
    override stale global/user environment variables.
    """
    loaded = parse_dotenv(dotenv_path(repo_root))
    file_val = loaded.get(name, "").strip()
    if file_val:
        return file_val
    env_val = os.environ.get(name, "").strip()
    return env_val or default


def secret_status(
    names: Iterable[str] = ADR035_SECRET_KEYS,
    *,
    repo_root: Path | None = None,
) -> dict[str, dict[str, object]]:
    """Return configured/missing status for each key without exposing any value."""
    target = dotenv_path(repo_root)
    loaded = parse_dotenv(target)
    result: dict[str, dict[str, object]] = {}
    for name in names:
        in_file = bool(loaded.get(name, "").strip())
        in_env = bool(os.environ.get(name, "").strip())
        source = "dotenv" if in_file else ("env" if in_env else "missing")
        result[name] = {"configured": in_file or in_env, "source": source}
    return result


def upsert_dotenv(updates: dict[str, str], *, repo_root: Path | None = None) -> Path:
    """Update or append keys in repo `.env` while preserving unrelated lines."""
    target = dotenv_path(repo_root)
    clean_updates = {k.strip(): v.strip() for k, v in updates.items() if k.strip() and v.strip()}
    existing_lines = (
        target.read_text(encoding="utf-8", errors="replace").splitlines()
        if target.is_file()
        else ["# Local secrets for Marzneshin Agent OS (gitignored — NEVER commit)"]
    )
    seen: set[str] = set()
    new_lines: list[str] = []
    for line in existing_lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            k = stripped.split("=", 1)[0].strip()
            if k.startswith("export "):
                k = k[7:].strip()
            if k in clean_updates:
                new_lines.append(f'{k}="{clean_updates[k]}"')
                seen.add(k)
                continue
        new_lines.append(line)

    for k, v in clean_updates.items():
        if k not in seen:
            new_lines.append(f'{k}="{v}"')

    target.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    return target

"""Conversation-scoped session lookup shared by Gravitas runtime hooks.

Antigravity hooks may include ``conversationId``.  The runtime hashes that value
for its on-disk directory name so concurrent conversations cannot select the
newest unrelated session and the raw host identifier is not written to disk.
"""
from __future__ import annotations

import hashlib
from datetime import date
from pathlib import Path


_PLUGIN_DIR = Path(__file__).resolve().parent.parent


def _is_inside(path: Path, parent: Path) -> bool:
    try:
        path.resolve(strict=False).relative_to(parent.resolve(strict=False))
        return True
    except ValueError:
        return False


def _default_repo_root() -> Path:
    """Resolve the repository root without ever anchoring inside the plugin dir."""
    if (
        len(_PLUGIN_DIR.parents) >= 3
        and _PLUGIN_DIR.parent.name == "plugins"
        and _PLUGIN_DIR.parent.parent.name == ".agents"
    ):
        return _PLUGIN_DIR.parent.parent.parent

    cwd = Path.cwd().resolve()
    if not _is_inside(cwd, _PLUGIN_DIR):
        return cwd
    for ancestor in _PLUGIN_DIR.parents:
        if (ancestor / ".git").exists():
            return ancestor
    return _PLUGIN_DIR.parent


SESSION_ROOT = _default_repo_root() / ".gravitas" / "sessions"


def _payload_workspace_root(payload: object) -> Path | None:
    """Extract the first valid workspace root directory from a hook payload."""
    if not isinstance(payload, dict):
        return None
    raw_roots = (
        payload.get("workspaceRoots")
        or payload.get("workspace_roots")
        or payload.get("workspacePaths")
        or payload.get("workspace_paths")
    )
    if not isinstance(raw_roots, (list, tuple)):
        return None
    for item in raw_roots:
        if not isinstance(item, str) or not item.strip():
            continue
        candidate = Path(item).resolve(strict=False)
        if candidate.is_dir() and not _is_inside(candidate, _PLUGIN_DIR):
            return candidate
    return None


def workspace_root_for_payload(payload: object) -> Path:
    """Return the anchored workspace root for a payload, falling back to repo root."""
    return _payload_workspace_root(payload) or _default_repo_root()


def session_root_for_payload(payload: object) -> Path:
    """Return <workspace_root>/.gravitas/sessions anchored to payload or repo root."""
    root = _payload_workspace_root(payload)
    if root is not None:
        return root / ".gravitas" / "sessions"
    return SESSION_ROOT


def conversation_key(payload: object) -> str | None:
    """Return a stable, filesystem-safe key for an official host conversation ID."""
    if not isinstance(payload, dict):
        return None
    raw = payload.get("conversationId") or payload.get("conversation_id")
    if not isinstance(raw, str) or not raw:
        return None
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]
    return f"conversation-{digest}"


def session_dir_for_payload(payload: object, *, create: bool = False) -> Path | None:
    """Resolve a conversation-scoped session, falling back only for legacy input.

    A payload that carries a conversation ID never falls back to another session.
    This is the isolation property required for concurrent conversations.
    """
    session_root = session_root_for_payload(payload)
    key = conversation_key(payload)
    if key:
        candidate = session_root / key
        if create:
            candidate.mkdir(parents=True, exist_ok=True)
        return candidate if candidate.is_dir() else None

    if not session_root.exists():
        if not create:
            return None
        key = f"legacy-{date.today().isoformat()}"
        candidate = session_root / key
        candidate.mkdir(parents=True, exist_ok=True)
        return candidate

    sessions = sorted(
        (path for path in session_root.iterdir() if path.is_dir()),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    if sessions:
        return sessions[0]
    if create:
        candidate = session_root / f"legacy-{date.today().isoformat()}"
        candidate.mkdir(parents=True, exist_ok=True)
        return candidate
    return None

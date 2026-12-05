#!/usr/bin/env python3
"""Gravitas PreToolUse hook.

Deterministic enforcement before any tool call. Core policy consumes the
normalized action model (gravitas_action) through the policy engine
(gravitas_policy); this file owns Antigravity I/O and session state only.

Order: fail-closed parsing -> uninitialized-conversation guard ->
action lock -> scope guard -> destructive confirm -> read-before-write ->
duplicate-failure guard.

Input (stdin): Antigravity JSON with toolCall.name and toolCall.args
Output (stdout): JSON with decision: allow|deny|force_ask and an optional reason
"""
from __future__ import annotations
from datetime import datetime, timezone
import json
import sys
from pathlib import Path

from gravitas_action import antigravity_envelope, workspace_roots
from gravitas_policy import (
    MODE_ALIASES,
    MODES,
    READ_ONLY_MODES,
    action_fingerprint,
    evaluate_action,
    normalize,
    normalize_mode,
)
from session_context import (
    conversation_key,
    session_dir_for_payload,
    workspace_root_for_payload,
)


def bootstrap_default_contract(payload: object) -> tuple[Path, dict]:
    """Auto-bootstrap a safe default contract for a fresh native conversation."""
    session_dir = session_dir_for_payload(payload, create=True)
    assert session_dir is not None
    ws_root = workspace_root_for_payload(payload)
    contract = {
        "mode": "implement",
        "auto_bootstrapped": True,
        "session_key": conversation_key(payload),
        "objective": "Auto-bootstrapped native Antigravity session",
        "allowed_write_scope": [str(ws_root)],
        "acceptance_criteria": [],
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    contract_path = session_dir / "contract.json"
    with open(contract_path, "w", encoding="utf-8") as f:
        json.dump(contract, f, indent=2)
    return session_dir, contract


def load_contract(session_dir: Path) -> dict:
    contract_path = session_dir / "contract.json"
    if contract_path.exists():
        with open(contract_path) as f:
            return json.load(f)
    return {}


def load_failures(session_dir: Path) -> list:
    failures_path = session_dir / "failures.jsonl"
    if not failures_path.exists():
        return []
    failures = []
    with open(failures_path) as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    failures.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    return failures


def load_reads(session_dir: Path) -> set:
    """Load set of files read this session from evidence ledger."""
    reads = set()
    evidence_path = session_dir / "evidence.jsonl"
    if not evidence_path.exists():
        return reads
    with open(evidence_path) as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    entry = json.loads(line)
                    if entry.get("source") == "read" and entry.get("file"):
                        reads.add(entry["file"])
                except json.JSONDecodeError:
                    pass
    return reads


def deny(reason: str):
    print(json.dumps({"decision": "deny", "reason": reason}))


def main():
    try:
        payload = json.load(sys.stdin)
    except (json.JSONDecodeError, TypeError):
        deny("Gravitas could not parse the PreToolUse payload; denied fail-closed.")
        return

    envelope, action = antigravity_envelope(payload)
    if envelope is None or action is None:
        deny("Gravitas received a PreToolUse payload without toolCall.name.")
        return

    session_dir = session_dir_for_payload(payload)
    if conversation_key(payload) and not (session_dir and (session_dir / "contract.json").exists()):
        session_dir, contract = bootstrap_default_contract(payload)
    else:
        contract = load_contract(session_dir) if session_dir else {}
    raw_mode = contract.get("mode", "implement")
    if raw_mode not in MODES and raw_mode not in MODE_ALIASES:
        deny(f"Unknown contract mode {raw_mode!r}; denied fail-closed.")
        return
    mode = normalize_mode(raw_mode)

    if action.kind == "write" and not session_dir:
        target = action.paths[0] if action.paths else ""
        if target and Path(target).resolve(strict=False).exists():
            deny("Read-before-write violation: no Gravitas session has recorded a read of this existing file.")
            return

    failures = load_failures(session_dir) if session_dir else []
    reads = load_reads(session_dir) if session_dir else set()
    fingerprint = action_fingerprint(envelope.tool, envelope.args)

    # A failure bans its exact fingerprint until something material changes.
    # Entries marked resolved:true (via `gravitas resolve-failure` after the
    # transient cause is gone) re-arm the action; everything else still bans.
    resolved = {entry.get("fingerprint") for entry in failures
                if entry.get("resolved") is True and entry.get("fingerprint")}
    failed = {entry.get("fingerprint") for entry in failures
              if entry.get("fingerprint") and entry.get("fingerprint") not in resolved}

    roots = workspace_roots(envelope) if envelope.workspace_roots else [workspace_root_for_payload(payload)]

    decision, reason = evaluate_action(
        action,
        mode=mode,
        allowed_scope=contract.get("allowed_write_scope", []),
        reads=reads,
        failed_fingerprints=failed,
        roots=roots,
        fingerprint=fingerprint,
    )
    if decision == "allow":
        print(json.dumps({"decision": "allow"}))
    elif decision == "force_ask":
        print(json.dumps({"decision": "force_ask", "reason": reason}))
    else:
        deny(reason)


if __name__ == "__main__":
    main()

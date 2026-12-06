#!/usr/bin/env python3
"""Unified Autonomous Self-Healing & Evolution MCP Server (ADR-035).

Zero-dependency Python stdlib JSON-RPC 2.0 stdio MCP server exposing:
  - evolution_status          : Live unified telemetry (Healer, Recon, Budget, Killswitch, ADK)
  - run_closed_loop_cycle     : Trigger one fail-closed closed-loop cycle (defaults to dry_run=True)
  - verify_expert_candidate   : Multi-signal credibility verifier for external tech experts
  - list_scars_and_proposals  : Bounded, redacted list of recent Scars and L1 Evolution Proposals
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))
if str(WORKSPACE_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT / "scripts"))

from lib import autonomous_daemon, harness_audit, intel_trust, quota_planes, redact  # noqa: E402

TOOLS_SPEC = [
    {
        "name": "evolution_status",
        "description": "Return unified status across Self-Healer, Recon Trust Graph, Evolution Budget, Killswitch, and Vertex ADK.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "run_closed_loop_cycle",
        "description": "Execute one fail-closed ADR-035 closed-loop cycle (Self-Heal -> Recon -> L1 Evolution Plan). Defaults to dry_run=true.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "dry_run": {"type": "boolean", "default": True},
                "run_harvest": {"type": "boolean", "default": False},
                "notify_oob": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "verify_expert_candidate",
        "description": "Score an external tech expert candidate using multi-signal verifiable track-record proofs.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string"},
                "github": {"type": "string"},
                "blog_url": {"type": "string"},
                "orcid": {"type": "string"},
                "github_stars": {"type": "integer", "default": 0},
                "years_active": {"type": "integer", "default": 0},
                "peer_papers": {"type": "integer", "default": 0},
                "verified_org": {"type": "boolean", "default": False},
            },
            "required": ["id"],
        },
    },
    {
        "name": "list_scars_and_proposals",
        "description": "List recent deterministic regression Scars and pending L1 Evolution Proposals (redacted).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "default": 10},
            },
        },
    },
    {
        "name": "run_harness_audit",
        "description": "Audit hooks, agent cards, daemons, and worktree hygiene for legacy/unsafe harness patterns (evo-5516be88f9).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "strict": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "tri_plane_handoff",
        "description": "Generate a deterministic anti-drift 3-plane quota handoff anchor (.context.md + sha256) for an L1 proposal (ADR-035 D35.7).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "proposal_id": {"type": "string"},
                "dry_run": {"type": "boolean", "default": True},
            },
            "required": ["proposal_id"],
        },
    },
]


def execute_tool(name: str, args: dict[str, Any]) -> str:
    if name == "evolution_status":
        res = autonomous_daemon.get_unified_status()
    elif name == "run_closed_loop_cycle":
        res = autonomous_daemon.run_closed_loop_cycle(
            dry_run=bool(args.get("dry_run", True)),
            run_harvest=bool(args.get("run_harvest", False)),
            notify_oob=bool(args.get("notify_oob", False)),
        )
    elif name == "verify_expert_candidate":
        candidate = {
            "id": str(args.get("id", "unknown")),
            "verifiable_links": {
                "github": str(args.get("github", "")),
                "blog_url": str(args.get("blog_url", "")),
                "orcid": str(args.get("orcid", "")),
            },
            "github_stars": int(args.get("github_stars", 0) or 0),
            "years_active": int(args.get("years_active", 0) or 0),
            "peer_papers": int(args.get("peer_papers", 0) or 0),
            "verified_org": bool(args.get("verified_org", False)),
        }
        res = intel_trust.verify_expert_candidate(candidate).to_dict()
    elif name == "list_scars_and_proposals":
        limit = max(1, min(int(args.get("limit", 10) or 10), 50))
        res = autonomous_daemon.list_scars_and_proposals(limit=limit)
    elif name == "run_harness_audit":
        res = harness_audit.run_harness_audit(strict=bool(args.get("strict", False))).to_dict()
    elif name == "tri_plane_handoff":
        raw_pid = args.get("proposal_id")
        if not isinstance(raw_pid, str) or not raw_pid.strip():
            raise ValueError("proposal_id must be a non-empty string")
        dry_run = args.get("dry_run", True) is not False
        res = quota_planes.build_tri_plane_handoff(
            raw_pid.strip(),
            dry_run=dry_run,
        )
    else:
        raise ValueError(f"unknown tool: {name!r}")

    return redact.redact_text(json.dumps(res, indent=2, ensure_ascii=False))


def handle_rpc_request(req: dict[str, Any]) -> dict[str, Any] | None:
    """Process one JSON-RPC 2.0 request dict (in-process testable)."""
    method = req.get("method", "")
    req_id = req.get("id")

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"experimental": {}, "tools": {"listChanged": False}},
                "serverInfo": {"name": "marzneshin-evolution-mcp", "version": "1.0.0"},
            },
        }
    if method == "notifications/initialized":
        return None
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS_SPEC}}
    if method == "tools/call":
        params = req.get("params") or {}
        tool_name = str(params.get("name", ""))
        args = params.get("arguments") or {}
        try:
            text = execute_tool(tool_name, args)
            return {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": text}]}}
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": f"Error: {redact.redact_text(str(exc))}"}], "isError": True},
            }
    if req_id is not None:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method {method!r} not found"}}
    return None


def run_stdio() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        resp = handle_rpc_request(req)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    run_stdio()

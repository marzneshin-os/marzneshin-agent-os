#!/usr/bin/env python3
"""MCPHub Centralized Health & Diagnostics Engine for MCP Servers (Khairallah Stack Tool #22).

Inspects, monitors, and tests all Model Context Protocol (MCP) servers registered in .mcp.json.
Provides single-dashboard observability for Antigravity IDE and Claude Code.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))
if str(WORKSPACE_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT / "scripts"))

from lib import clock, redact
from lib.paths import repo_root

MCP_CONFIG_PATH = repo_root() / ".mcp.json"

_MCP_INIT_PAYLOAD = json.dumps({
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2024-11-05",
        "capabilities": {},
        "clientInfo": {"name": "marzneshin-mcphub", "version": "2.0"},
    },
}) + "\n"


def load_mcp_servers() -> Dict[str, Dict[str, Any]]:
    if not MCP_CONFIG_PATH.exists():
        return {}
    try:
        with open(MCP_CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data.get("mcpServers", {})
    except Exception:
        return {}


def _live_probe_http(url: str, timeout_s: float = 2.0) -> tuple[bool, str]:
    """Perform a real HTTP reachability probe against an MCP SSE/HTTP server."""
    try:
        req = urllib.request.Request(url, method="GET", headers={"User-Agent": "Marzneshin-MCPHub/2.0"})
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            return True, f"HTTP {resp.getcode()} ({url})"
    except urllib.error.HTTPError as exc:
        # 400/404/405/406 on root GET of an SSE endpoint still confirms live listener.
        if exc.code in (200, 204, 400, 404, 405, 406):
            return True, f"HTTP {exc.code} listener active ({url})"
        return False, f"HTTP {exc.code} ({url})"
    except Exception as exc:
        return False, redact.redact_text(f"unreachable: {exc}")[:120]


def _live_probe_stdio(cmd: str, args: List[str], timeout_s: float = 2.5) -> tuple[bool, str, Optional[int]]:
    """Spawn a local stdio MCP server and verify JSON-RPC initialize handshake."""
    executable = sys.executable if cmd == "python3" else (shutil.which(cmd) or cmd)
    argv = [executable, *args]
    proc = None
    try:
        proc = subprocess.Popen(
            argv,
            cwd=str(repo_root()),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        out, err = proc.communicate(input=_MCP_INIT_PAYLOAD, timeout=timeout_s)
        for line in (out or "").splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                msg = json.loads(line)
                if msg.get("id") == 1 and "result" in msg:
                    srv_info = msg["result"].get("serverInfo", {})
                    sname = srv_info.get("name", "mcp")
                    return True, f"JSON-RPC initialize OK ({sname})", None
            except json.JSONDecodeError:
                continue
        err_hint = redact.redact_text((err or out or "no JSON-RPC response").strip())[:100]
        return False, f"handshake failed: {err_hint}", None
    except subprocess.TimeoutExpired:
        if proc:
            proc.kill()
        return False, f"handshake timeout ({timeout_s}s)", None
    except Exception as exc:
        return False, redact.redact_text(f"spawn error: {exc}")[:100], None
    finally:
        if proc and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=1)
            except Exception:
                proc.kill()


def probe_server(name: str, config: Dict[str, Any], *, live: bool = False, timeout_s: float = 2.5) -> Dict[str, Any]:
    """Test server availability and measure latency.

    When live=True (ADR-035), executes real HTTP reachability or stdio JSON-RPC
    `initialize` handshakes instead of static file-existence checks.
    """
    t0 = time.monotonic()
    status = "UNKNOWN"
    details = ""
    healthy = False

    if "url" in config:
        url = config["url"]
        if live:
            ok, msg = _live_probe_http(url, timeout_s=timeout_s)
            status = "HEALTHY (Live HTTP/SSE)" if ok else "UNHEALTHY (HTTP/SSE)"
            details = msg
            healthy = ok
        else:
            status = "CONFIGURED (HTTP/SSE)"
            details = f"Target URL: {url}"
            healthy = True
    elif "command" in config:
        cmd = config["command"]
        args = config.get("args", [])

        if cmd == "python3":
            target_script = args[0] if args else ""
            script_path = repo_root() / target_script
            if not script_path.exists():
                status = "MISSING_SCRIPT"
                details = f"Script not found at {script_path}"
                healthy = False
            elif live:
                ok, msg, _ = _live_probe_stdio(cmd, args, timeout_s=timeout_s)
                status = "HEALTHY (Live Stdio)" if ok else "UNHEALTHY (Stdio)"
                details = msg
                healthy = ok
            else:
                status = "ONLINE (Stdlib Python)"
                details = f"Script: {target_script}"
                healthy = True
        elif cmd in ("npx", "npm"):
            resolved = shutil.which(cmd)
            if live and not resolved:
                status = "OFFLINE (Binary Missing)"
                details = f"Executable not found: {cmd}"
                healthy = False
            else:
                status = "CONFIGURED (Node/NPX)"
                details = f"Package: {' '.join(args)}"
                healthy = bool(resolved) if live else True
        else:
            resolved = shutil.which(cmd) or Path(cmd).exists()
            if resolved:
                status = "ONLINE (Executable)"
                details = f"Binary: {cmd}"
                healthy = True
            else:
                status = "OFFLINE (Binary Missing)"
                details = f"Executable not found: {cmd}"
                healthy = False

    elapsed_ms = round((time.monotonic() - t0) * 1000, 2)
    return {
        "name": name,
        "status": status,
        "healthy": healthy,
        "live_probed": live,
        "details": details,
        "latency_ms": elapsed_ms,
        "command": config.get("command", config.get("url", "n/a")),
        "description": config.get("description", "No description"),
    }


def cmd_list(args: argparse.Namespace) -> int:
    servers = load_mcp_servers()
    print(f"MCPHub — Registered MCP Servers ({len(servers)} total)")
    print("=" * 80)
    for name, cfg in servers.items():
        cmd = cfg.get("command") or cfg.get("url", "n/a")
        args_str = " ".join(cfg.get("args", []))
        desc = cfg.get("description", "")
        print(f"• {name:<24} | {cmd} {args_str}")
        if desc:
            print(f"  └─ {desc}")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    servers = load_mcp_servers()
    live = bool(getattr(args, "live", False))
    timeout_s = float(getattr(args, "timeout", 2.5))
    results = [probe_server(name, cfg, live=live, timeout_s=timeout_s) for name, cfg in servers.items()]
    healthy_count = sum(1 for r in results if r["healthy"])

    if args.json:
        print(json.dumps({
            "timestamp": clock.iso(),
            "live": live,
            "total": len(servers),
            "healthy": healthy_count,
            "servers": results,
        }, indent=2))
        return 0 if (not live or healthy_count == len(results)) else 1

    mode_label = "LIVE HANDSHAKE" if live else "STATIC CONFIG"
    print(f"MCPHub Status & Health Diagnostic Matrix [{mode_label}] ({healthy_count}/{len(results)} healthy)")
    print("=" * 85)
    print(f"{'Server Name':<24} | {'Status':<25} | {'Latency':<8} | {'Type / Details'}")
    print("-" * 85)
    for r in results:
        lat = f"{r['latency_ms']}ms"
        print(f"{r['name']:<24} | {r['status']:<25} | {lat:<8} | {r['details']}")
    print("=" * 85)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="MCPHub Centralized Health & Diagnostics Engine")
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    p_list = subparsers.add_parser("list", help="List all registered MCP servers")
    p_list.set_defaults(func=cmd_list)

    p_status = subparsers.add_parser("status", help="Probe and display health matrix")
    p_status.add_argument("--json", action="store_true", help="Output as JSON")
    p_status.add_argument("--live", action="store_true", help="Run live JSON-RPC / HTTP reachability handshakes")
    p_status.add_argument("--timeout", type=float, default=2.5, help="Per-server live probe timeout in seconds")
    p_status.set_defaults(func=cmd_status)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
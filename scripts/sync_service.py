#!/usr/bin/env python3
"""Cross-platform OS background service manager for Marzneshin Sync Fabric v2.

Supports:
- Windows: Task Scheduler (`schtasks`) running at user logon in background.
- Linux / WSL: systemd user unit (`~/.config/systemd/user/marzneshin-sync.service`).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
TASK_NAME = "MarzneshinSyncFabric"
SYSTEMD_UNIT_NAME = "marzneshin-sync.service"
PID_FILE = PROJECT_ROOT / "state" / "sync_fabric.pid"


def windows_startup_vbs_path() -> Path:
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / f"{TASK_NAME}.vbs"


def render_windows_startup_vbs(
    python_exe: str,
    project_root: Path,
    remote: str = "origin",
    base: str = "main",
    mode: str = "pr",
    interval: int = 45,
    debounce: int = 8,
) -> str:
    script = project_root / "scripts" / "sync_fabric.py"
    cmd = (
        f'""{python_exe}"" ""{script}"" watch '
        f"--remote {remote} --base {base} --mode {mode} --interval {interval} --debounce {debounce}"
    )
    return (
        'Set WshShell = CreateObject("WScript.Shell")\n'
        f'WshShell.CurrentDirectory = "{project_root}"\n'
        f'WshShell.Run "{cmd}", 0, False\n'
    )


def _is_pid_running(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        res = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
            capture_output=True,
            text=True,
            shell=False,
            timeout=15,
        )
        return str(pid) in res.stdout
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def read_pid(pid_file: Path = PID_FILE) -> int | None:
    if not pid_file.exists():
        return None
    try:
        return int(pid_file.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def _is_windows() -> bool:
    return os.name == "nt"


def _windows_path_to_wsl(project_root: Path) -> str | None:
    """Convert a Windows path (e.g. C:\\repo) to its WSL mount path (/mnt/c/repo)."""
    raw = str(project_root)
    match = re.match(r"^([A-Za-z]):[\\/](.*)$", raw)
    if match:
        drive = match.group(1).lower()
        rest = match.group(2).replace("\\", "/").rstrip("/")
        return f"/mnt/{drive}/{rest}" if rest else f"/mnt/{drive}"
    if raw.startswith("/"):
        return raw.rstrip("/") or "/"
    return None


def _parse_wsl_unit_probe(stdout: str, wsl_repo_path: str | None) -> dict:
    """Parse output of the WSL systemd probe for marzneshin-sync.service."""
    unit_part, sep_active, rest = stdout.partition("__WSL_ACTIVE__")
    active_part, _, enabled_part = rest.partition("__WSL_ENABLED__") if sep_active else ("", "", "")

    unit_text = unit_part.strip()
    active_state = active_part.strip().splitlines()[0].strip() if active_part.strip() else ""
    enabled_state = enabled_part.strip().splitlines()[0].strip() if enabled_part.strip() else ""

    configured = bool(unit_text)
    active = active_state == "active"
    enabled = enabled_state == "enabled"

    working_dir = None
    exec_start = None
    for line in unit_text.splitlines():
        stripped = line.strip()
        if stripped.startswith("WorkingDirectory="):
            working_dir = stripped.split("=", 1)[1].strip().strip('"')
        elif stripped.startswith("ExecStart="):
            exec_start = stripped.split("=", 1)[1].strip()

    same_repo = False
    if configured and wsl_repo_path:
        norm_target = wsl_repo_path.rstrip("/").lower()
        if working_dir and working_dir.rstrip("/").lower() == norm_target:
            same_repo = True
        elif exec_start and norm_target in exec_start.replace("\\", "/").lower():
            same_repo = True

    conflict = bool(same_repo and (active or enabled or configured))
    return {
        "available": True,
        "configured": configured,
        "active": active,
        "enabled": enabled,
        "same_repo": same_repo,
        "conflict": conflict,
        "wsl_repo_path": wsl_repo_path,
        "working_directory": working_dir,
        "unit_name": SYSTEMD_UNIT_NAME,
        "state": active_state or ("configured" if configured else "not_found"),
    }


def detect_wsl_systemd_service(project_root: Path = PROJECT_ROOT) -> dict:
    """Detect whether WSL systemd already manages marzneshin-sync.service for this repo."""
    wsl_repo_path = _windows_path_to_wsl(project_root)
    if not _is_windows():
        return {
            "available": False,
            "configured": False,
            "active": False,
            "enabled": False,
            "same_repo": False,
            "conflict": False,
            "wsl_repo_path": wsl_repo_path,
            "unit_name": SYSTEMD_UNIT_NAME,
            "state": "non_windows_host",
        }
    wsl_exe = shutil.which("wsl.exe") or shutil.which("wsl")
    if not wsl_exe:
        return {
            "available": False,
            "configured": False,
            "active": False,
            "enabled": False,
            "same_repo": False,
            "conflict": False,
            "wsl_repo_path": wsl_repo_path,
            "unit_name": SYSTEMD_UNIT_NAME,
            "state": "wsl_not_installed",
        }
    probe_cmd = (
        f"systemctl --user cat {SYSTEMD_UNIT_NAME} 2>/dev/null || "
        f"systemctl cat {SYSTEMD_UNIT_NAME} 2>/dev/null || true; "
        "echo '__WSL_ACTIVE__'; "
        f"systemctl --user is-active {SYSTEMD_UNIT_NAME} 2>/dev/null || "
        f"systemctl is-active {SYSTEMD_UNIT_NAME} 2>/dev/null || true; "
        "echo '__WSL_ENABLED__'; "
        f"systemctl --user is-enabled {SYSTEMD_UNIT_NAME} 2>/dev/null || "
        f"systemctl is-enabled {SYSTEMD_UNIT_NAME} 2>/dev/null || true"
    )
    try:
        res = subprocess.run(
            [wsl_exe, "bash", "-c", probe_cmd],
            capture_output=True,
            text=True,
            shell=False,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {
            "available": False,
            "configured": False,
            "active": False,
            "enabled": False,
            "same_repo": False,
            "conflict": False,
            "wsl_repo_path": wsl_repo_path,
            "unit_name": SYSTEMD_UNIT_NAME,
            "state": f"probe_error:{exc.__class__.__name__}",
        }
    return _parse_wsl_unit_probe(res.stdout, wsl_repo_path)


def _wsl_conflict_response(wsl_info: dict) -> dict:
    return {
        "platform": "windows",
        "action": "blocked_by_wsl_systemd",
        "blocked": True,
        "reason": (
            f"WSL systemd unit '{SYSTEMD_UNIT_NAME}' is already configured for "
            f"{wsl_info.get('wsl_repo_path')} (state={wsl_info.get('state')}). "
            "Running a Windows sync_fabric daemon concurrently causes lock contention "
            "and Windows/WSL CRLF/LF churn. Use WSL systemd as the single daemon."
        ),
        "wsl_service": wsl_info,
    }


def start_background_daemon(
    remote: str = "origin",
    base: str = "main",
    mode: str = "pr",
    interval: int = 45,
    debounce: int = 8,
    pid_file: Path = PID_FILE,
    force: bool = False,
) -> dict:
    if _is_windows() and not force:
        wsl_info = detect_wsl_systemd_service(PROJECT_ROOT)
        if wsl_info.get("conflict"):
            return _wsl_conflict_response(wsl_info)

    existing = read_pid(pid_file)
    if existing and _is_pid_running(existing):
        return {"action": "already_running", "pid": existing}

    script = PROJECT_ROOT / "scripts" / "sync_fabric.py"
    argv = [
        sys.executable,
        str(script),
        "watch",
        "--remote", remote,
        "--base", base,
        "--mode", mode,
        "--interval", str(interval),
        "--debounce", str(debounce),
    ]
    kwargs: dict = {
        "cwd": str(PROJECT_ROOT),
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "shell": False,
    }
    if os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
        kwargs["creationflags"] = creationflags
    else:
        kwargs["start_new_session"] = True

    proc = subprocess.Popen(argv, **kwargs)
    pid_file.parent.mkdir(parents=True, exist_ok=True)
    pid_file.write_text(str(proc.pid) + "\n", encoding="utf-8")
    return {"action": "started", "pid": proc.pid}


def stop_background_daemon(pid_file: Path = PID_FILE) -> dict:
    pid = read_pid(pid_file)
    if not pid:
        return {"action": "not_running"}
    if _is_pid_running(pid):
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, text=True, shell=False, timeout=15)
        else:
            try:
                os.kill(pid, 15)
            except OSError:
                pass
    try:
        pid_file.unlink(missing_ok=True)
    except OSError:
        pass
    return {"action": "stopped", "pid": pid}


def render_systemd_unit(
    python_exe: str,
    project_root: Path,
    remote: str = "origin",
    base: str = "main",
    mode: str = "pr",
    interval: int = 45,
    debounce: int = 8,
) -> str:
    script = project_root / "scripts" / "sync_fabric.py"
    return (
        "[Unit]\n"
        "Description=Marzneshin Sync Fabric v2 (Zero-Touch Bidirectional Git Sync)\n"
        "After=network-online.target\n\n"
        "[Service]\n"
        "Type=simple\n"
        f"WorkingDirectory={project_root}\n"
        f'ExecStart="{python_exe}" "{script}" watch --remote {remote} --base {base} --mode {mode} --interval {interval} --debounce {debounce}\n'
        "Restart=on-failure\n"
        "RestartSec=15\n\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )


def windows_schtasks_create_cmd(
    python_exe: str,
    project_root: Path,
    remote: str = "origin",
    base: str = "main",
    mode: str = "pr",
    interval: int = 45,
    debounce: int = 8,
) -> list[str]:
    script = project_root / "scripts" / "sync_fabric.py"
    tr = (
        f'"{python_exe}" "{script}" watch '
        f"--remote {remote} --base {base} --mode {mode} --interval {interval} --debounce {debounce}"
    )
    return [
        "schtasks",
        "/Create",
        "/F",
        "/SC",
        "ONLOGON",
        "/TN",
        TASK_NAME,
        "/TR",
        tr,
    ]


def install_service(
    remote: str = "origin",
    base: str = "main",
    mode: str = "pr",
    interval: int = 45,
    debounce: int = 8,
    dry_run: bool = False,
    windows: bool | None = None,
    force: bool = False,
) -> dict:
    is_win = (os.name == "nt") if windows is None else windows
    python_exe = sys.executable

    if is_win:
        cmd = windows_schtasks_create_cmd(
            python_exe, PROJECT_ROOT, remote=remote, base=base, mode=mode, interval=interval, debounce=debounce
        )
        vbs_path = windows_startup_vbs_path()
        wsl_info = detect_wsl_systemd_service(PROJECT_ROOT) if _is_windows() else None
        if dry_run:
            result = {
                "platform": "windows",
                "action": "dry_run_install",
                "command": cmd,
                "fallback_startup_vbs": str(vbs_path),
            }
            if wsl_info is not None:
                result["wsl_service"] = wsl_info
            return result
        if wsl_info and wsl_info.get("conflict") and not force:
            return _wsl_conflict_response(wsl_info)
        res = subprocess.run(cmd, capture_output=True, text=True, shell=False, timeout=30)
        if res.returncode == 0:
            daemon_res = start_background_daemon(
                remote=remote, base=base, mode=mode, interval=interval, debounce=debounce, force=force
            )
            return {
                "platform": "windows",
                "method": "schtasks",
                "action": "installed",
                "task_name": TASK_NAME,
                "daemon": daemon_res,
            }
        vbs_path.parent.mkdir(parents=True, exist_ok=True)
        vbs_content = render_windows_startup_vbs(
            python_exe, PROJECT_ROOT, remote=remote, base=base, mode=mode, interval=interval, debounce=debounce
        )
        vbs_path.write_text(vbs_content, encoding="utf-8")
        daemon_res = start_background_daemon(
            remote=remote, base=base, mode=mode, interval=interval, debounce=debounce, force=force
        )
        return {
            "platform": "windows",
            "method": "startup_vbs",
            "action": "installed",
            "startup_vbs": str(vbs_path),
            "schtasks_note": res.stderr.strip(),
            "daemon": daemon_res,
        }

    unit_dir = Path.home() / ".config" / "systemd" / "user"
    unit_path = unit_dir / SYSTEMD_UNIT_NAME
    unit_content = render_systemd_unit(
        python_exe, PROJECT_ROOT, remote=remote, base=base, mode=mode, interval=interval, debounce=debounce
    )
    if dry_run:
        return {
            "platform": "linux",
            "action": "dry_run_install",
            "unit_path": str(unit_path),
            "unit_content": unit_content,
        }
    unit_dir.mkdir(parents=True, exist_ok=True)
    unit_path.write_text(unit_content, encoding="utf-8")
    subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True, text=True, shell=False, timeout=30)
    res = subprocess.run(
        ["systemctl", "--user", "enable", "--now", SYSTEMD_UNIT_NAME],
        capture_output=True,
        text=True,
        shell=False,
        timeout=30,
    )
    return {
        "platform": "linux",
        "action": "installed" if res.returncode == 0 else "unit_written_systemd_inactive",
        "unit_path": str(unit_path),
        "returncode": res.returncode,
        "stderr": res.stderr.strip(),
    }


def uninstall_service(dry_run: bool = False, windows: bool | None = None) -> dict:
    is_win = (os.name == "nt") if windows is None else windows
    if is_win:
        cmd = ["schtasks", "/Delete", "/F", "/TN", TASK_NAME]
        vbs_path = windows_startup_vbs_path()
        if dry_run:
            return {
                "platform": "windows",
                "action": "dry_run_uninstall",
                "command": cmd,
                "fallback_startup_vbs": str(vbs_path),
            }
        stop_res = stop_background_daemon()
        subprocess.run(cmd, capture_output=True, text=True, shell=False, timeout=30)
        vbs_removed = False
        if vbs_path.exists():
            vbs_path.unlink()
            vbs_removed = True
        return {
            "platform": "windows",
            "action": "uninstalled",
            "startup_vbs_removed": vbs_removed,
            "daemon": stop_res,
        }

    unit_path = Path.home() / ".config" / "systemd" / "user" / SYSTEMD_UNIT_NAME
    if dry_run:
        return {"platform": "linux", "action": "dry_run_uninstall", "unit_path": str(unit_path)}
    subprocess.run(["systemctl", "--user", "disable", "--now", SYSTEMD_UNIT_NAME], capture_output=True, text=True, shell=False, timeout=30)
    if unit_path.exists():
        unit_path.unlink()
    subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True, text=True, shell=False, timeout=30)
    return {"platform": "linux", "action": "uninstalled", "unit_path": str(unit_path)}


def service_status(windows: bool | None = None) -> dict:
    is_win = (os.name == "nt") if windows is None else windows
    if is_win:
        res = subprocess.run(
            ["schtasks", "/Query", "/TN", TASK_NAME, "/FO", "LIST"],
            capture_output=True,
            text=True,
            shell=False,
            timeout=30,
        )
        vbs_path = windows_startup_vbs_path()
        pid = read_pid()
        running = bool(pid and _is_pid_running(pid))
        res_dict = {
            "platform": "windows",
            "installed": res.returncode == 0 or vbs_path.exists(),
            "schtasks_registered": res.returncode == 0,
            "startup_vbs_installed": vbs_path.exists(),
            "startup_vbs_path": str(vbs_path),
            "daemon_running": running,
            "daemon_pid": pid if running else None,
        }
        if _is_windows():
            res_dict["wsl_service"] = detect_wsl_systemd_service(PROJECT_ROOT)
        return res_dict
    unit_path = Path.home() / ".config" / "systemd" / "user" / SYSTEMD_UNIT_NAME
    res = subprocess.run(
        ["systemctl", "--user", "is-active", SYSTEMD_UNIT_NAME],
        capture_output=True,
        text=True,
        shell=False,
        timeout=30,
    )
    return {
        "platform": "linux",
        "installed": unit_path.exists(),
        "active": res.returncode == 0,
        "state": res.stdout.strip() or res.stderr.strip(),
        "unit_path": str(unit_path),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Manage Marzneshin Sync Fabric v2 OS background service")
    sub = parser.add_subparsers(dest="command", required=True)

    p_inst = sub.add_parser("install", help="Install and enable OS background sync service")
    p_inst.add_argument("--remote", default="origin")
    p_inst.add_argument("--base", default="main")
    p_inst.add_argument("--mode", choices=["pr", "push-only"], default="pr")
    p_inst.add_argument("--interval", type=int, default=45)
    p_inst.add_argument("--debounce", type=int, default=8)
    p_inst.add_argument("--dry-run", action="store_true")
    p_inst.add_argument("--force", action="store_true", help="Override WSL single-daemon guard on Windows")

    p_uninst = sub.add_parser("uninstall", help="Remove OS background sync service")
    p_uninst.add_argument("--dry-run", action="store_true")

    sub.add_parser("status", help="Show OS background service status")
    p_start = sub.add_parser("start", help="Start detached background sync daemon")
    p_start.add_argument("--force", action="store_true", help="Override WSL single-daemon guard on Windows")
    sub.add_parser("stop", help="Stop detached background sync daemon")

    args = parser.parse_args(argv)
    if args.command == "install":
        res = install_service(
            remote=args.remote,
            base=args.base,
            mode=args.mode,
            interval=args.interval,
            debounce=args.debounce,
            dry_run=args.dry_run,
            force=args.force,
        )
    elif args.command == "uninstall":
        res = uninstall_service(dry_run=args.dry_run)
    elif args.command == "start":
        res = start_background_daemon(force=args.force)
    elif args.command == "stop":
        res = stop_background_daemon()
    else:
        res = service_status()

    print(json.dumps(res, indent=2))
    return 1 if res.get("blocked") else 0


if __name__ == "__main__":
    sys.exit(main())

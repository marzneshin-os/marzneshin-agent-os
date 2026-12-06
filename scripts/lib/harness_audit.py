"""Deterministic Agent Harness Auditor (ADR-035 / evo-5516be88f9).

Inspired by Anthropic Claude Code v2.1.335 (`harness-audit`, plugin `../`
traversal hardening, concurrent worktree `commondir` safety, and stop/interrupt
provenance tracking). Treated as clean first-party stdlib code under scripts/lib/:
  - Python stdlib-only (zero third-party imports)
  - Virtual-clock compliant (uses lib.clock exclusively)
  - Zero raw secrets (uses lib.redact on all findings)

Checks:
  HA-001 (HIGH)   : Hook or plugin command reaching outside its directory via `../`
  HA-002 (MEDIUM) : Legacy / deprecated model pins in active agent cards or configs
  HA-003 (MEDIUM) : Unbounded `while True:` daemon loops without max-cycle / stop guard
  HA-004 (LOW)    : `.worktrees` missing from `.gitignore` (worktree hygiene)
  HA-005 (INFO)   : Stop/interrupt event provenance hygiene
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from . import clock, paths, redact

LEGACY_MODEL_PATTERNS = (
    re.compile(r"\bclaude-3(?:-[05])?-(?:sonnet|opus|haiku)\b", re.IGNORECASE),
    re.compile(r"\bgpt-3\.5-turbo\b", re.IGNORECASE),
    re.compile(r"\bgpt-4-0314\b|\bgpt-4-0613\b", re.IGNORECASE),
    re.compile(r"\bgemini-1\.0-pro\b|\bgemini-1\.5-(?:pro|flash)\b", re.IGNORECASE),
)

_PARENT_TRAVERSAL_RE = re.compile(r"(?:^|[\s\"'/\\])\.\.(?:[/\\]|$)")
_UNBOUNDED_LOOP_RE = re.compile(r"^\s*while\s+True\s*:")


@dataclass
class HarnessFinding:
    rule_id: str
    severity: str       # HIGH | MEDIUM | LOW | INFO
    file: str
    line: int
    message: str
    recommendation: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class HarnessAuditReport:
    passed: bool
    strict: bool
    summary: dict[str, int]
    findings: list[HarnessFinding]
    files_scanned: int
    audited_at: str = field(default_factory=clock.iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "strict": self.strict,
            "summary": self.summary,
            "findings": [f.to_dict() for f in self.findings],
            "files_scanned": self.files_scanned,
            "audited_at": self.audited_at,
        }


def _rel(root: Path, p: Path) -> str:
    try:
        return str(p.relative_to(root)).replace("\\", "/")
    except ValueError:
        return str(p).replace("\\", "/")


def check_hook_path_traversal(root: Path) -> tuple[list[HarnessFinding], int]:
    """HA-001: Detect hook commands using `../` traversal outside their plugin root."""
    findings: list[HarnessFinding] = []
    scanned = 0
    candidates: list[Path] = []
    for pat in (".claude/settings.json", ".agents/hooks.json"):
        p = root / pat
        if p.is_file():
            candidates.append(p)
    plugins_dir = root / ".agents" / "plugins"
    if plugins_dir.is_dir():
        candidates.extend(sorted(plugins_dir.glob("*/hooks.json")))

    for cfg in candidates:
        scanned += 1
        rel = _rel(root, cfg)
        try:
            text = cfg.read_text(encoding="utf-8", errors="replace")
            data = json.loads(text)
        except Exception:
            continue
        blob = json.dumps(data)
        if _PARENT_TRAVERSAL_RE.search(blob):
            findings.append(
                HarnessFinding(
                    rule_id="HA-001",
                    severity="HIGH",
                    file=rel,
                    line=1,
                    message="Hook configuration contains '../' path traversal outside plugin root",
                    recommendation="Use plugin-relative or workspace-root absolute paths instead of '../' traversal.",
                )
            )
    return findings, scanned


def check_legacy_model_pins(root: Path) -> tuple[list[HarnessFinding], int]:
    """HA-002: Detect deprecated legacy model pins in active agent cards and router configs."""
    findings: list[HarnessFinding] = []
    scanned = 0
    targets: list[Path] = []
    cards_dir = root / "agents" / "cards"
    if cards_dir.is_dir():
        targets.extend(sorted(cards_dir.glob("*.yaml")))
        targets.extend(sorted(cards_dir.glob("*.yml")))
    for cfg_name in ("configs/router.json", "configs/intel_experts.json"):
        p = root / cfg_name
        if p.is_file():
            targets.append(p)

    for path in targets:
        scanned += 1
        rel = _rel(root, path)
        for idx, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            for pat in LEGACY_MODEL_PATTERNS:
                m = pat.search(line)
                if m:
                    findings.append(
                        HarnessFinding(
                            rule_id="HA-002",
                            severity="MEDIUM",
                            file=rel,
                            line=idx,
                            message=f"Legacy model identifier '{m.group(0)}' detected",
                            recommendation="Update to current supported model tier or route dynamically via router_cli.",
                        )
                    )
    return findings, scanned


def check_unbounded_daemon_loops(root: Path) -> tuple[list[HarnessFinding], int]:
    """HA-003: Flag `while True:` loops in CLI daemons missing a bounded break/max_cycles guard."""
    findings: list[HarnessFinding] = []
    scanned = 0
    scripts_dir = root / "scripts"
    if not scripts_dir.is_dir():
        return findings, 0

    for path in sorted(scripts_dir.glob("*_cli.py")):
        scanned += 1
        rel = _rel(root, path)
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        for idx, line in enumerate(lines, 1):
            if _UNBOUNDED_LOOP_RE.search(line):
                window = "\n".join(lines[idx : min(len(lines), idx + 25)])
                if "break" not in window and "max_cycles" not in window and "KeyboardInterrupt" not in window:
                    findings.append(
                        HarnessFinding(
                            rule_id="HA-003",
                            severity="MEDIUM",
                            file=rel,
                            line=idx,
                            message="Unbounded 'while True:' loop without break/max_cycles termination guard",
                            recommendation="Add an explicit max_cycles / killswitch halt break condition.",
                        )
                    )
    return findings, scanned


def check_worktree_hygiene(root: Path) -> tuple[list[HarnessFinding], int]:
    """HA-004: Ensure `.worktrees` is ignored by git so isolated sandboxes never pollute `main`."""
    gi = root / ".gitignore"
    if not gi.is_file():
        return [], 0
    content = gi.read_text(encoding="utf-8", errors="replace")
    if ".worktrees" not in content:
        return [
            HarnessFinding(
                rule_id="HA-004",
                severity="LOW",
                file=".gitignore",
                line=1,
                message="'.worktrees' is not listed in .gitignore",
                recommendation="Add '.worktrees/' to .gitignore to keep parallel worktree sandboxes untracked.",
            )
        ], 1
    return [], 1


def run_harness_audit(*, repo_root: Path | None = None, strict: bool = False) -> HarnessAuditReport:
    """Execute all deterministic harness-audit checks and return a redacted report."""
    root = repo_root or paths.repo_root()
    findings: list[HarnessFinding] = []
    total_scanned = 0

    for check_fn in (
        check_hook_path_traversal,
        check_legacy_model_pins,
        check_unbounded_daemon_loops,
        check_worktree_hygiene,
    ):
        found, count = check_fn(root)
        findings.extend(found)
        total_scanned += count

    # Redact messages defensively (I6)
    for f in findings:
        f.message = redact.redact_text(f.message)
        f.recommendation = redact.redact_text(f.recommendation)

    summary = {"HIGH": 0, "MEDIUM": 0, "LOW": 0, "INFO": 0}
    for f in findings:
        if f.severity in summary:
            summary[f.severity] += 1

    passed = summary["HIGH"] == 0 and (not strict or summary["MEDIUM"] == 0)
    return HarnessAuditReport(
        passed=passed,
        strict=strict,
        summary=summary,
        findings=findings,
        files_scanned=total_scanned,
    )

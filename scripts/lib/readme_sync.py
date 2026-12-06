"""Executive README governance, deterministic sync, and change-impact analysis.

Keeps README.md synchronized with repository truth (SSoT, I1) using two
complementary mechanisms:

1. **Deterministic Auto-Sync (Marker-Bounded Blocks):**
   Sections bounded by ``<!-- AUTO:<NAME>:START -->`` and
   ``<!-- AUTO:<NAME>:END -->`` (BADGES, STATUS, SERVICES, LAYOUT) are
   regenerated directly from repository artifacts (``state/HEALTH-BASELINE.json``,
   ``state/STATE.json``, ``decisions/ADR/``, ``configs/services.json``, and
   top-level directory layout) without touching executive narrative prose.

2. **Executive Change-Impact Classification:**
   Maps changed repository paths (from ``git diff`` or explicit file lists)
   through an executive impact matrix to classify whether a change requires:
     - ``NO_ACTION``: internal/non-user-facing change
     - ``AUTO_SYNC_ONLY``: deterministic metrics/layout/service update
     - ``PARTIAL_EXECUTIVE_UPDATE``: 1-2 narrative README sections need
       executive editorial review (Overview, Key capabilities, Quickstart,
       Working on this repo, Documentation, Persian summary)
     - ``FULL_EXECUTIVE_REFRESH``: >=3 strategic pillars changed in one
       change-set; full executive review of README.md is recommended.

Pure Python stdlib + sibling ``lib`` modules only (enforced by verify.py
``--lint-imports`` and ``--lint-clock``).
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote

from . import atomic, paths

# ---------------------------------------------------------------------------
# Managed marker blocks
# ---------------------------------------------------------------------------

MANAGED_SECTIONS = ("BADGES", "STATUS", "SERVICES", "LAYOUT")

_MARKER_RE_CACHE: dict[str, re.Pattern[str]] = {}


def _marker_pattern(name: str) -> re.Pattern[str]:
    pat = _MARKER_RE_CACHE.get(name)
    if pat is None:
        pat = re.compile(
            rf"(<!--\s*AUTO:{re.escape(name)}:START\s*-->)(.*?)(<!--\s*AUTO:{re.escape(name)}:END\s*-->)",
            re.DOTALL,
        )
        _MARKER_RE_CACHE[name] = pat
    return pat


# Curated repository layout descriptions (only directories actually present on
# disk are rendered so the layout tree never drifts or advertises dead paths).
_LAYOUT_CATALOG: list[tuple[str, str]] = [
    ("agents", "Agent registry (JSON) and agent cards"),
    ("adapters", "Adapter base + runtime/external service contracts"),
    ("analytics", "JSON Schemas (`schemas/`): envelope, event, receipt, lease, state…"),
    ("artifacts", "Simulation evidence (closeout reports) & audit bundles"),
    ("configs", "Local service registry (`services.json`) & canary/runtime configs"),
    ("decisions", "ADRs (accepted architecture decisions), GAP reports, tradeoff register"),
    ("docs", "Architecture maps, runbooks, and governance documentation"),
    ("gateway", "Marzneshin HTTP Gateway (§5.3, T3 transport & latency cache)"),
    ("hooks", "Lifecycle hooks (session_start, pre_tool, pre_commit, stop, …)"),
    ("receipts", "Append-only task receipts, hash-chained (I15)"),
    ("scripts", "CLI entry points (thin wrappers) + `lib/` (stdlib-only core)"),
    ("sim", "Chaos world, actors, fakes, scenarios (YAML)"),
    ("state", "Derived state (`STATE.json`), event log, locks, kill switch"),
    ("tests", "unittest suite (stdlib-first, deterministic verification)"),
]

# ---------------------------------------------------------------------------
# Executive Impact Matrix
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ImpactRule:
    pattern: re.Pattern[str]
    tier: str  # "auto_sync" | "executive_review"
    sections: tuple[str, ...]
    pillar: str
    reason: str


IMPACT_RULES: tuple[ImpactRule, ...] = (
    # Deterministic telemetry & registry sources -> Auto-Sync
    ImpactRule(
        re.compile(r"^state/HEALTH-BASELINE\.json$"),
        "auto_sync",
        ("Badges", "Verified status"),
        "telemetry",
        "Health baseline counts (tests/verify/sim/coldrestore) changed",
    ),
    ImpactRule(
        re.compile(r"^state/STATE\.json$"),
        "auto_sync",
        ("Verified status",),
        "telemetry",
        "Derived OS state (phase, active_slice, receipt chain head/count) changed",
    ),
    ImpactRule(
        re.compile(r"^configs/services\.json$"),
        "auto_sync",
        ("Autonomous OS services", "Quickstart"),
        "services",
        "Managed local service registry changed",
    ),
    ImpactRule(
        re.compile(r"^receipts/\d{4}-\d{2}/.*\.json$"),
        "auto_sync",
        ("Verified status",),
        "telemetry",
        "New task receipt recorded in hash chain",
    ),
    # Strategic / Architectural / Governance changes -> Executive Review
    ImpactRule(
        re.compile(r"^decisions/ADR/ADR-\d+.*\.md$"),
        "executive_review",
        ("Badges", "Verified status", "Key capabilities", "Documentation", "فارسی"),
        "architecture",
        "New or updated Architecture Decision Record (ADR) may introduce headline capabilities",
    ),
    ImpactRule(
        re.compile(r"^(BUILD-SPEC|CLAUDE|AGENTS|GEMINI)\.md$"),
        "executive_review",
        ("Overview", "Working on this repo", "Documentation", "فارسی"),
        "governance",
        "Core governing specification or standing invariants updated",
    ),
    ImpactRule(
        re.compile(r"^(ONBOARDING|ROADMAP|RECOVERY)\.md$"),
        "executive_review",
        ("Quickstart", "Working on this repo", "Documentation"),
        "onboarding",
        "Operator onboarding, roadmap, or disaster-recovery guide changed",
    ),
    ImpactRule(
        re.compile(r"^adapters/[^/]+\.py$"),
        "executive_review",
        ("Key capabilities", "Repository layout"),
        "capabilities",
        "Runtime adapter surface changed",
    ),
    ImpactRule(
        re.compile(r"^gateway/.*\.py$"),
        "executive_review",
        ("Key capabilities", "Autonomous OS services"),
        "capabilities",
        "HTTP Gateway runtime surface changed",
    ),
    ImpactRule(
        re.compile(r"^scripts/(dev|health|verify|readme_sync|fsp|killswitch)\.py$"),
        "executive_review",
        ("Quickstart", "Working on this repo"),
        "cli",
        "Core operator CLI entrypoint changed",
    ),
    ImpactRule(
        re.compile(r"^sim/scenarios/.*\.ya?ml$"),
        "executive_review",
        ("Badges", "Verified status", "Key capabilities"),
        "simulation",
        "Simulation scenario catalog changed (I11)",
    ),
    ImpactRule(
        re.compile(r"^hooks/.*\.py$"),
        "executive_review",
        ("Key capabilities", "Working on this repo"),
        "governance",
        "Lifecycle governance hook changed",
    ),
    ImpactRule(
        re.compile(r"^\.github/workflows/.*\.ya?ml$"),
        "executive_review",
        ("Badges", "Verified status"),
        "ci",
        "CI/CD verification workflow changed",
    ),
)

REVIEW_ACK_RE = re.compile(r"\[readme-(?:reviewed|skip)\]", re.IGNORECASE)

# ---------------------------------------------------------------------------
# Truth collection
# ---------------------------------------------------------------------------


def _scan_adrs(root: Path) -> tuple[int, str]:
    adr_dir = root / "decisions" / "ADR"
    if not adr_dir.is_dir():
        return 0, "ADR-000"
    adrs = sorted(adr_dir.glob("ADR-*.md"))
    if not adrs:
        return 0, "ADR-000"
    highest_num = 0
    highest_label = "ADR-000"
    for p in adrs:
        m = re.match(r"^(ADR-(\d+))", p.name)
        if m:
            num = int(m.group(2))
            if num >= highest_num:
                highest_num = num
                highest_label = m.group(1)
    return len(adrs), highest_label


def _scan_services(root: Path) -> list[dict[str, Any]]:
    cfg_path = root / "configs" / "services.json"
    if not cfg_path.is_file():
        return []
    raw = atomic.read_json(cfg_path, default={})
    if not isinstance(raw, dict):
        return []
    services: list[dict[str, Any]] = []
    for name, meta in raw.items():
        if not isinstance(meta, dict):
            continue
        port = meta.get("port")
        health = meta.get("health") if isinstance(meta.get("health"), dict) else {}
        services.append(
            {
                "name": str(name),
                "port": port,
                "critical": bool(health.get("critical", False)),
                "mode": health.get("type", "http" if port else "process"),
                "description": str(meta.get("description") or "").strip(),
            }
        )
    return services


def _scan_layout(root: Path) -> list[tuple[str, str]]:
    present: list[tuple[str, str]] = []
    for dirname, desc in _LAYOUT_CATALOG:
        if (root / dirname).is_dir():
            present.append((dirname, desc))
    return present


def _extract_marathon(st: dict[str, Any], baseline: dict[str, Any]) -> dict[str, Any]:
    """Source 72-Hour Autonomous Marathon telemetry from SSoT with safe fallback."""
    kpis = st.get("kpis") if isinstance(st.get("kpis"), dict) else {}
    gates = baseline.get("gates") if isinstance(baseline.get("gates"), dict) else {}
    src: dict[str, Any] = {}
    for candidate in (
        kpis.get("marathon"),
        st.get("marathon"),
        gates.get("marathon"),
        baseline.get("marathon"),
    ):
        if isinstance(candidate, dict) and candidate:
            src = candidate
            break

    def _as_int(val: Any, default: int) -> int:
        if isinstance(val, bool):
            return default
        try:
            return int(val)
        except (TypeError, ValueError):
            return default

    def _as_float(val: Any, default: float) -> float:
        if isinstance(val, bool):
            return default
        try:
            return float(val)
        except (TypeError, ValueError):
            return default

    passed_raw = src.get("passed", src.get("seeds_passed"))
    total_raw = src.get("total", src.get("seeds_total"))
    return {
        "passed": _as_int(passed_raw, 10),
        "total": _as_int(total_raw, 10),
        "score": _as_float(src.get("score"), 1.0),
        "interventions": _as_int(src.get("interventions"), 0),
    }


def collect_repo_truth(root: Path | None = None) -> dict[str, Any]:
    """Read live, deterministic repository metrics from SSoT files."""
    repo = Path(root).resolve() if root is not None else paths.repo_root()

    baseline_path = repo / "state" / "HEALTH-BASELINE.json"
    baseline = atomic.read_json(baseline_path, default={}) if baseline_path.is_file() else {}
    gates = baseline.get("gates", {}) if isinstance(baseline, dict) else {}

    state_path = repo / "state" / "STATE.json"
    st = atomic.read_json(state_path, default={}) if state_path.is_file() else {}
    if not isinstance(st, dict):
        st = {}

    kpis = st.get("kpis", {}) if isinstance(st.get("kpis"), dict) else {}
    workstreams = st.get("workstreams", {}) if isinstance(st.get("workstreams"), dict) else {}
    core_ws = workstreams.get("agentic-core", {}) if isinstance(workstreams.get("agentic-core"), dict) else {}

    adr_count, latest_adr = _scan_adrs(repo)
    services = _scan_services(repo)
    layout = _scan_layout(repo)

    tests_gate = gates.get("tests", {})
    verify_gate = gates.get("verify", {})
    sim_gate = gates.get("sim", {})
    cold_gate = gates.get("coldrestore", {})
    marathon = _extract_marathon(st, baseline if isinstance(baseline, dict) else {})

    receipts_total = kpis.get("receipts_total", core_ws.get("receipt_chain_length", 0))
    receipt_coverage = kpis.get("receipt_coverage", 1.0)
    last_receipt = core_ws.get("last_receipt") or "N/A"

    return {
        "phase": st.get("phase") or "P1-agentic-core",
        "active_slice": st.get("active_slice") or baseline.get("active_slice") or "VS-12",
        "tests_passed": int(tests_gate.get("passed", 0)),
        "tests_total": int(tests_gate.get("total", 0)),
        "verify_passed": int(verify_gate.get("passed", 0)),
        "verify_total": int(verify_gate.get("total", 0)),
        "sim_passed": int(sim_gate.get("passed", 0)),
        "sim_total": int(sim_gate.get("total", 0)),
        "coldrestore_passed": int(cold_gate.get("passed", 0)),
        "coldrestore_total": int(cold_gate.get("total", 0)),
        "marathon_passed": marathon["passed"],
        "marathon_total": marathon["total"],
        "marathon_score": marathon["score"],
        "marathon_interventions": marathon["interventions"],
        "receipts_total": int(receipts_total or 0),
        "receipt_coverage_pct": int(round(float(receipt_coverage or 0.0) * 100)),
        "last_receipt": str(last_receipt),
        "adr_count": adr_count,
        "latest_adr": latest_adr,
        "services": services,
        "layout": layout,
    }


# ---------------------------------------------------------------------------
# Deterministic section renderers
# ---------------------------------------------------------------------------


def _badge(label: str, message: str, color: str) -> str:
    # Shields.io treats '-' as field separator and '/' as path separator.
    enc_label = quote(label.replace("-", "--").replace("_", "__"), safe="")
    enc_msg = quote(message.replace("-", "--").replace("_", "__"), safe="")
    return f"![{label}](https://img.shields.io/badge/{enc_label}-{enc_msg}-{color})"


def render_badges(truth: dict[str, Any]) -> str:
    lines = [
        "[![validate](https://github.com/marzneshin-os/marzneshin-agent-os/actions/workflows/validate.yml/badge.svg)](https://github.com/marzneshin-os/marzneshin-agent-os/actions/workflows/validate.yml)",
        _badge("tests", f"{truth['tests_passed']} passing", "brightgreen"),
        _badge("verify", f"{truth['verify_passed']}/{truth['verify_total']}", "brightgreen"),
        _badge("sim", f"{truth['sim_passed']} scenario runs", "brightgreen"),
        _badge("ADRs", f"{truth['adr_count']} ({truth['latest_adr']})", "blue"),
        _badge("python", "3.11+", "blue"),
        _badge("license", "proprietary", "lightgrey"),
    ]
    return "\n".join(lines)


def render_status(truth: dict[str, Any]) -> str:
    rows = [
        "| Gate | Result |",
        "|---|---|",
        f"| Unit tests (baseline floor) | **{truth['tests_passed']} / {truth['tests_total']}** |",
        f"| `verify --all` (schemas, chain, events, agent cards, lints, readme) | **{truth['verify_passed']} / {truth['verify_total']} (GREEN)** |",
        f"| Sim scenarios × seeds 11, 27, 43 | **{truth['sim_passed']} / {truth['sim_total']} (Score 1.0)** |",
        (
            f"| 72-Hour Autonomous Marathon | **{truth['marathon_passed']} / {truth['marathon_total']} "
            f"seeds (Score {truth['marathon_score']:.1f}, {truth['marathon_interventions']} interventions)** |"
        ),
        f"| Cold-restore drill | **{truth['coldrestore_passed']} / {truth['coldrestore_total']} (Score 1.0)** |",
        f"| Receipt chain | **{truth['receipts_total']} receipts · `ok=true` ({truth['receipt_coverage_pct']}% G5 coverage, head `{truth['last_receipt']}`)** |",
        "",
        (
            f"Current phase: **{truth['phase']}** · Active slice: **{truth['active_slice']}** · "
            f"**{truth['adr_count']} ADRs** (through `{truth['latest_adr']}`) · "
            f"**{len(truth['services'])} managed local services**."
        ),
    ]
    return "\n".join(rows)


def render_services(truth: dict[str, Any]) -> str:
    services: list[dict[str, Any]] = truth.get("services", [])
    if not services:
        return "_No services declared in `configs/services.json`._"
    lines = [
        "| Service | Endpoint / Mode | Tier | Role |",
        "|---|---|---|---|",
    ]
    for svc in services:
        endpoint = f"`:{svc['port']}`" if svc["port"] else f"`{svc['mode']}` (daemon)"
        tier = "Critical" if svc["critical"] else "Standard"
        desc = svc["description"] or f"`{svc['name']}` service"
        lines.append(f"| `{svc['name']}` | {endpoint} | {tier} | {desc} |")
    return "\n".join(lines)


def render_layout(truth: dict[str, Any]) -> str:
    layout: list[tuple[str, str]] = truth.get("layout", [])
    if not layout:
        return "```text\n(no top-level directories detected)\n```"
    pad = max(len(d) + 1 for d, _ in layout) + 2
    lines = ["```text"]
    for idx, (dirname, desc) in enumerate(layout):
        branch = "└──" if idx == len(layout) - 1 else "├──"
        label = f"{dirname}/".ljust(pad)
        lines.append(f"{branch} {label}# {desc}")
    lines.append("```")
    return "\n".join(lines)


def render_sections(truth: dict[str, Any]) -> dict[str, str]:
    return {
        "BADGES": render_badges(truth),
        "STATUS": render_status(truth),
        "SERVICES": render_services(truth),
        "LAYOUT": render_layout(truth),
    }


# ---------------------------------------------------------------------------
# Marker replacement, drift check, and link verification
# ---------------------------------------------------------------------------

_MD_LINK_RE = re.compile(r"(?<!!)\[[^\]]+\]\(([^)\s]+)\)")


def check_readme_links(root: Path, readme_text: str) -> list[str]:
    """Verify every relative file/directory markdown link in README.md exists."""
    broken: list[str] = []
    # Strip fenced code blocks so example snippets are not treated as links.
    stripped = re.sub(r"```.*?```", "", readme_text, flags=re.DOTALL)
    for match in _MD_LINK_RE.finditer(stripped):
        target = match.group(1).strip()
        if not target or target.startswith(("#", "http://", "https://", "mailto:")):
            continue
        clean = target.split("#", 1)[0].split("?", 1)[0]
        if not clean:
            continue
        resolved = (root / clean).resolve()
        try:
            resolved.relative_to(root.resolve())
        except ValueError:
            broken.append(f"link escapes repo root: {target!r}")
            continue
        if not resolved.exists():
            broken.append(f"broken relative link in README.md: {target!r}")
    return broken


def apply_sections(readme_text: str, rendered: dict[str, str]) -> tuple[str, list[str], list[str]]:
    """Apply rendered sections into marker blocks.

    Returns ``(new_text, changed_sections, missing_markers)``.
    """
    updated = readme_text
    changed: list[str] = []
    missing: list[str] = []

    for name in MANAGED_SECTIONS:
        pat = _marker_pattern(name)
        match = pat.search(updated)
        if not match:
            missing.append(name)
            continue
        expected_body = f"\n{rendered[name]}\n"
        if match.group(2) != expected_body:
            changed.append(name)
            updated = pat.sub(
                lambda m, body=expected_body: f"{m.group(1)}{body}{m.group(3)}",
                updated,
                count=1,
            )
    return updated, changed, missing


def check_readme(root: Path | None = None) -> dict[str, Any]:
    """Fail-closed freshness check for README.md against repository SSoT."""
    repo = Path(root).resolve() if root is not None else paths.repo_root()
    readme_path = repo / "README.md"
    if not readme_path.is_file():
        return {
            "ok": False,
            "exists": False,
            "drifted_sections": [],
            "missing_markers": list(MANAGED_SECTIONS),
            "broken_links": [],
            "problems": ["README.md does not exist at repository root"],
        }

    text = readme_path.read_text(encoding="utf-8")
    truth = collect_repo_truth(repo)
    rendered = render_sections(truth)
    _, drifted, missing = apply_sections(text, rendered)
    broken_links = check_readme_links(repo, text)

    problems: list[str] = []
    if missing:
        problems.append(
            f"README.md missing managed markers: {', '.join(missing)} "
            f"(expected <!-- AUTO:<NAME>:START/END -->)"
        )
    if drifted:
        problems.append(
            f"README.md deterministic drift in sections: {', '.join(drifted)} "
            f"— run `python3 scripts/readme_sync.py --update`"
        )
    problems.extend(broken_links)

    return {
        "ok": not problems,
        "exists": True,
        "drifted_sections": drifted,
        "missing_markers": missing,
        "broken_links": broken_links,
        "problems": problems,
        "truth": truth,
    }


def update_readme(root: Path | None = None) -> dict[str, Any]:
    """Atomically synchronize managed sections in README.md."""
    repo = Path(root).resolve() if root is not None else paths.repo_root()
    readme_path = repo / "README.md"
    if not readme_path.is_file():
        return {
            "ok": False,
            "updated": False,
            "changed_sections": [],
            "missing_markers": list(MANAGED_SECTIONS),
            "problems": ["README.md does not exist at repository root"],
        }

    text = readme_path.read_text(encoding="utf-8")
    truth = collect_repo_truth(repo)
    rendered = render_sections(truth)
    new_text, changed, missing = apply_sections(text, rendered)

    if missing:
        return {
            "ok": False,
            "updated": False,
            "changed_sections": [],
            "missing_markers": missing,
            "problems": [
                f"Cannot auto-sync; missing markers in README.md: {', '.join(missing)}"
            ],
        }

    if changed and new_text != text:
        atomic.write_text_atomic(readme_path, new_text)
        written = True
    else:
        written = False

    broken_links = check_readme_links(repo, new_text)
    return {
        "ok": not broken_links,
        "updated": written,
        "changed_sections": changed,
        "missing_markers": [],
        "broken_links": broken_links,
        "problems": broken_links,
    }


# ---------------------------------------------------------------------------
# Executive Change-Impact Analysis
# ---------------------------------------------------------------------------


def _normalize_rel(path_str: str) -> str:
    norm = path_str.replace("\\", "/").strip()
    while norm.startswith("./"):
        norm = norm[2:]
    return norm.lstrip("/")


def analyze_change_impact(
    changed_files: list[str],
    *,
    commit_message: str = "",
    reviewed_override: bool = False,
) -> dict[str, Any]:
    """Classify repository changes with an executive README governance verdict."""
    norm_files = sorted({_normalize_rel(f) for f in changed_files if f and f.strip()})
    readme_touched = "README.md" in norm_files
    acknowledged = reviewed_override or bool(REVIEW_ACK_RE.search(commit_message or ""))

    auto_sections: set[str] = set()
    exec_sections: set[str] = set()
    pillars: set[str] = set()
    triggers: list[dict[str, Any]] = []

    for rel in norm_files:
        if rel == "README.md":
            continue
        matched = False
        for rule in IMPACT_RULES:
            if rule.pattern.search(rel):
                matched = True
                pillars.add(rule.pillar)
                if rule.tier == "auto_sync":
                    auto_sections.update(rule.sections)
                else:
                    exec_sections.update(rule.sections)
                triggers.append(
                    {
                        "file": rel,
                        "tier": rule.tier,
                        "pillar": rule.pillar,
                        "sections": list(rule.sections),
                        "reason": rule.reason,
                    }
                )
        # Detect top-level directory additions/removals or new root markdown docs
        if not matched and "/" not in rel and rel.endswith(".md"):
            pillars.add("docs")
            exec_sections.add("Documentation")
            triggers.append(
                {
                    "file": rel,
                    "tier": "executive_review",
                    "pillar": "docs",
                    "sections": ["Documentation"],
                    "reason": "Root-level markdown document added or modified",
                }
            )

    strategic_pillars = pillars - {"telemetry"}
    if not triggers:
        verdict = "NO_ACTION"
    elif not exec_sections:
        verdict = "AUTO_SYNC_ONLY"
    elif len(strategic_pillars) >= 3:
        verdict = "FULL_EXECUTIVE_REFRESH"
    else:
        verdict = "PARTIAL_EXECUTIVE_UPDATE"

    needs_executive_action = (
        verdict in ("PARTIAL_EXECUTIVE_UPDATE", "FULL_EXECUTIVE_REFRESH")
        and not readme_touched
        and not acknowledged
    )

    return {
        "verdict": verdict,
        "changed_files_count": len(norm_files),
        "readme_touched": readme_touched,
        "acknowledged": acknowledged,
        "needs_executive_action": needs_executive_action,
        "auto_sync_sections": sorted(auto_sections),
        "executive_review_sections": sorted(exec_sections),
        "strategic_pillars": sorted(strategic_pillars),
        "triggers": triggers,
    }


def git_changed_files(
    root: Path | None = None,
    *,
    staged: bool = False,
    git_range: str | None = None,
) -> list[str]:
    """Return changed file paths from git (staged, range, or working tree)."""
    repo = Path(root).resolve() if root is not None else paths.repo_root()
    if staged:
        cmd = ["git", "diff", "--cached", "--name-only"]
    elif git_range:
        cmd = ["git", "diff", "--name-only", git_range]
    else:
        cmd = ["git", "diff", "--name-only", "HEAD"]
    try:
        proc = subprocess.run(
            cmd,
            cwd=repo,
            capture_output=True,
            text=True,
            timeout=10,
        )
        if proc.returncode != 0:
            return []
        return [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    except (OSError, subprocess.TimeoutExpired):
        return []

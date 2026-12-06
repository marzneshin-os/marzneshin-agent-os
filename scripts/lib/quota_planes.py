"""3-Plane Quota Multiplication, Anti-Drift Context Anchor & Cross-Plane Review (ADR-035 D35.7).

Python stdlib-only shared logic under scripts/lib/:
  - Virtual-clock compliant (lib.clock exclusively; zero wall-clock calls)
  - Zero raw secrets (lib.redact applied to every persisted/returned text field)
  - Strict I16 taint isolation (external proposal payloads wrapped with policy.wrap_untrusted)
  - Zero Antigravity IDE quota burn by default (default_runner='api_worker'; 'agy' is explicit opt-in)
  - Deterministic ($0 LLM tokens) anti-drift handoff anchor (.context.md + Git HEAD + sha256)
"""

from __future__ import annotations

import hashlib
import re
import subprocess
from pathlib import Path
from typing import Any

from . import clock, env_loader, paths, policy, redact
from .atomic import CorruptState, read_json, write_text_atomic

_PROPOSAL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SHA256_RE = re.compile(r"^sha256:[0-9a-f]{64}$")

PLANE_GEMINI_APP = "gemini_app"
PLANE_AI_STUDIO = "ai_studio"
PLANE_LOCAL_EXEC = "local_exec"
PLANE_ANTIGRAVITY_OPT_IN = "antigravity"

VALID_PLANES: tuple[str, ...] = (
    PLANE_GEMINI_APP,
    PLANE_AI_STUDIO,
    PLANE_LOCAL_EXEC,
    PLANE_ANTIGRAVITY_OPT_IN,
)

SUPPORTED_RUNNERS: tuple[str, ...] = ("api_worker", "ccr", "vertex_adk", "agy")

KV_CACHE_BREAKPOINT = "<!-- MARZNESHIN_KV_CACHE_BREAKPOINT_V1 -->"

STAGE_ROUTING: dict[str, dict[str, Any]] = {
    "research_and_architecture": {
        "plane": PLANE_GEMINI_APP,
        "purpose": "Research, brainstorming, and architecture design on independent Gemini App quota ($0 API/IDE).",
        "ide_quota_impact": "zero",
    },
    "logic_and_base_code": {
        "plane": PLANE_AI_STUDIO,
        "purpose": "Logic refinement and base code synthesis using Google AI Studio large context window.",
        "ide_quota_impact": "zero",
    },
    "local_edit_and_verify": {
        "plane": PLANE_LOCAL_EXEC,
        "purpose": "Isolated Git worktree edits, terminal verification (health.py/verify.py/sim/), and bugfixes.",
        "default_runner": "api_worker",
        "opt_in_runner": PLANE_ANTIGRAVITY_OPT_IN,
        "ide_quota_impact": "zero_by_default",
    },
    "cross_plane_review": {
        "plane": "distinct_from_implementer",
        "purpose": "Adversarial cross-review between two independent quota planes with verified context_hash.",
        "ide_quota_impact": "zero",
    },
}


def _proposals_dir() -> Path:
    return paths.state_dir() / "intel" / "proposals"


def _handoffs_dir() -> Path:
    return paths.state_dir() / "intel" / "handoffs"


def _resolve_default_runner() -> str:
    raw = (env_loader.get_env("EVOLUTION_RUNNER") or "api_worker").strip().lower()
    return raw if raw in SUPPORTED_RUNNERS else "api_worker"


def _safe_git_head() -> str:
    """Safely read short Git HEAD hash; returns 'unknown' in isolated/non-git environments."""
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(paths.repo_root()),
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        head = (proc.stdout or "").strip()
        return head if proc.returncode == 0 and head else "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def _context_pack_prefix_hash() -> str:
    """Hash static prefix of CONTEXT-PACK.md above the KV-cache breakpoint for drift detection."""
    cp = paths.repo_root() / "CONTEXT-PACK.md"
    if not cp.is_file():
        return "sha256:absent"
    try:
        text = cp.read_text(encoding="utf-8")
    except OSError:
        return "sha256:unreadable"
    static_prefix = text.split(KV_CACHE_BREAKPOINT, 1)[0]
    digest = hashlib.sha256(static_prefix.encode("utf-8")).hexdigest()[:16]
    return f"sha256:{digest}"


def _compute_context_hash(core: dict[str, Any]) -> str:
    """Deterministic SHA-256 over canonical handoff anchor fields."""
    raw = "|".join(f"{k}={core[k]}" for k in sorted(core)).encode("utf-8")
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def _validate_proposal_id(proposal_id: Any) -> str | None:
    """Validate proposal_id as a safe single-segment filename (prevents path traversal)."""
    if not isinstance(proposal_id, str):
        return None
    pid = proposal_id.strip()
    if not pid or ".." in pid or not _PROPOSAL_ID_RE.match(pid):
        return None
    return pid


def build_tri_plane_handoff(
    proposal_id: str,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Generate a deterministic anti-drift 3-plane handoff anchor for an L1 proposal.

    Writes atomically to state/intel/handoffs/{proposal_id}.context.md unless dry_run=True.
    All text fields are redacted (I6) and untrusted external metadata is fenced with
    policy.wrap_untrusted() (I16).
    """
    pid = _validate_proposal_id(proposal_id)
    if pid is None:
        return {
            "ok": False,
            "error": "invalid proposal_id: must match [A-Za-z0-9][A-Za-z0-9._-]{0,127} without '..'",
        }

    pdir = _proposals_dir().resolve()
    prop_path = (pdir / f"{pid}.json").resolve()
    if prop_path.parent != pdir:
        return {"ok": False, "error": "invalid proposal_id: path escapes proposals directory"}

    try:
        proposal = read_json(prop_path, default=None)
    except CorruptState as exc:
        return {
            "ok": False,
            "proposal_id": pid,
            "error": redact.redact_text(f"corrupt proposal JSON for {pid!r}: {exc}"),
        }
    if not isinstance(proposal, dict):
        return {"ok": False, "proposal_id": pid, "error": f"proposal {pid!r} not found"}

    git_head = _safe_git_head()
    prefix_hash = _context_pack_prefix_hash()
    default_runner = _resolve_default_runner()

    safe_title = redact.redact_text(str(proposal.get("title", "Untitled Proposal")))[:160]
    safe_expert = redact.redact_text(str(proposal.get("expert_id", "unknown")))[:80]
    safe_channel = redact.redact_text(str(proposal.get("source_channel", "web")))[:40]
    safe_source_id = redact.redact_text(str(proposal.get("source_item_id", "unknown")))[:80]
    safe_branch = redact.redact_text(str(proposal.get("branch_name", f"evo/{pid}")))[:80]
    safe_worktree_cmd = redact.redact_text(
        str(proposal.get("worktree_command", f"python3 scripts/worktree_cli.py create {safe_branch}"))
    )
    safe_runner_cmd = redact.redact_text(str(proposal.get("headless_agent_command", "")))
    raw_rollback = proposal.get("rollback")
    if isinstance(raw_rollback, dict):
        rollback_method = str(raw_rollback.get("method", ""))
    elif isinstance(raw_rollback, str):
        rollback_method = raw_rollback
    else:
        rollback_method = ""
    safe_rollback = redact.redact_text(rollback_method)
    safe_policy_reason = redact.redact_text(str(proposal.get("policy_reason", "L1 require_approval")))[:200]
    safe_relevance = redact.redact_text(str(proposal.get("relevance_score", 0.0)))[:24]
    safe_autonomy = redact.redact_text(str(proposal.get("autonomy_granted", 1)))[:16]
    safe_policy_decision = redact.redact_text(str(proposal.get("policy_decision", "require_approval")))[:60]
    runner_backend = redact.redact_text(str(proposal.get("runner_backend", default_runner)))[:40]

    context_hash = _compute_context_hash({
        "proposal_id": pid,
        "source_item_id": safe_source_id,
        "branch_name": safe_branch,
        "git_head": git_head,
        "context_pack_prefix_hash": prefix_hash,
        "runner_backend": runner_backend,
        "title": safe_title,
    })

    untrusted_summary = "\n".join([
        f"Title: {safe_title}",
        f"Source Item: {safe_source_id}",
        f"Expert: {safe_expert} ({safe_channel})",
        f"Relevance Score: {safe_relevance}",
        f"Policy Reason: {safe_policy_reason}",
    ])
    fenced_external = policy.wrap_untrusted(untrusted_summary, source=f"proposal:{pid}")

    md = redact.redact_text("\n".join([
        f"# Tri-Plane Anti-Drift Context Anchor — `{pid}`",
        "",
        "> **Protocol:** ADR-035 D35.7 (3-Plane Quota Multiplication + Anti-Drift Anchor + Cross-Plane Review)",
        "> **Trust Boundary (`I16`):** External proposal metadata is `Trust.UNTRUSTED` — autonomy hard-capped at `L1` (`REQUIRE_APPROVAL`).",
        f"> **Quota Guard:** Default background runner is `{default_runner}` (zero Antigravity IDE quota unless opted into `agy`).",
        "",
        "## 1. Immutable Context Anchor",
        f"- **Proposal ID:** `{pid}`",
        f"- **Git HEAD:** `{git_head}`",
        f"- **CONTEXT-PACK Prefix Hash:** `{prefix_hash}`",
        f"- **Context Anchor Hash (`context_hash`):** `{context_hash}`",
        f"- **Branch:** `{safe_branch}` | **Runner Backend:** `{runner_backend}`",
        f"- **Autonomy Cap:** `L{safe_autonomy}` (`{safe_policy_decision}`)",
        "",
        "## 2. Quarantined Proposal Data (`Trust.UNTRUSTED` — `I16`)",
        fenced_external,
        "",
        "## 3. Three Independent Quota Planes",
        f"1. **Plane 1 (`{PLANE_GEMINI_APP}`):** Research, brainstorming, and architecture framing ($0 API/IDE quota).",
        f"2. **Plane 2 (`{PLANE_AI_STUDIO}`):** Refine logic and draft base implementation using large context window.",
        f"3. **Plane 3 (`{PLANE_LOCAL_EXEC}`):** Execute surgical edits in isolated Git worktree and verify locally:",
        f"   - Create worktree: `{safe_worktree_cmd}`",
        f"   - Runner command: `{safe_runner_cmd}`",
        "   - Gates: `python3 scripts/health.py` & `python3 scripts/verify.py --all`",
        "",
        "## 4. Cross-Plane Adversarial Review Gate",
        "- Reviewer plane MUST differ from implementer plane (`implementer_plane != reviewer_plane`).",
        f"- Reviewer MUST confirm `context_hash` remains `{context_hash}` (zero context drift).",
        "- Final merge to `main` requires human Owner L1 approval with pinned hash.",
        "",
        "## 5. Tested Rollback (`I7`)",
        f"```bash\n{safe_rollback}\n```",
        "",
    ]))

    hdir = _handoffs_dir().resolve()
    out_path = (hdir / f"{pid}.context.md").resolve()
    if out_path.parent != hdir:
        return {"ok": False, "error": "invalid proposal_id: output path escapes handoffs directory"}

    if not dry_run:
        write_text_atomic(out_path, md)

    return {
        "ok": True,
        "proposal_id": pid,
        "git_head": git_head,
        "context_pack_prefix_hash": prefix_hash,
        "context_hash": context_hash,
        "default_runner": default_runner,
        "planes": list(VALID_PLANES),
        "stage_routing": STAGE_ROUTING,
        "dry_run": dry_run,
        "path": str(out_path),
        "generated_at": clock.iso(),
        "markdown": md,
    }


def evaluate_cross_plane_review(
    *,
    implementer_plane: str,
    reviewer_plane: str,
    context_hash_before: str,
    context_hash_after: str,
    reviewer_approved: bool,
) -> dict[str, Any]:
    """Deterministic ($0) validation of Cross-Plane Adversarial Review and Anti-Drift hash."""
    imp = implementer_plane.strip().lower() if isinstance(implementer_plane, str) else ""
    rev = reviewer_plane.strip().lower() if isinstance(reviewer_plane, str) else ""
    h_before = context_hash_before.strip() if isinstance(context_hash_before, str) else ""
    h_after = context_hash_after.strip() if isinstance(context_hash_after, str) else ""

    reasons: list[str] = []
    valid_planes = (imp in VALID_PLANES) and (rev in VALID_PLANES)
    if imp not in VALID_PLANES:
        reasons.append(f"invalid implementer_plane {implementer_plane!r}; expected one of {VALID_PLANES}")
    if rev not in VALID_PLANES:
        reasons.append(f"invalid reviewer_plane {reviewer_plane!r}; expected one of {VALID_PLANES}")

    distinct_planes = valid_planes and (imp != rev)
    if valid_planes and imp == rev:
        reasons.append(f"cross-plane violation: implementer_plane == reviewer_plane ({imp!r})")

    hashes_valid = bool(_SHA256_RE.match(h_before)) and bool(_SHA256_RE.match(h_after))
    hash_matched = hashes_valid and (h_before == h_after)
    if not hashes_valid:
        reasons.append("context_hash_before and context_hash_after must be valid 'sha256:<64-hex>' digests")
    elif h_before != h_after:
        reasons.append(f"context drift detected: context_hash changed ({h_before[:19]}... != {h_after[:19]}...)")

    approved = reviewer_approved is True
    if not approved:
        reasons.append("cross-plane reviewer has not approved")

    return {
        "passed": not reasons,
        "reasons": reasons,
        "implementer_plane": imp,
        "reviewer_plane": rev,
        "context_drift_detected": not hash_matched,
        "checks": {
            "valid_planes": valid_planes,
            "distinct_planes": distinct_planes,
            "context_hash_matched": hash_matched,
            "reviewer_approved": approved,
        },
        "evaluated_at": clock.iso(),
    }


def get_quota_plane_status() -> dict[str, Any]:
    """Return deterministic telemetry for active quota planes and anti-drift handoffs."""
    hdir = _handoffs_dir()
    handoffs_count = len(list(hdir.glob("*.context.md"))) if hdir.exists() else 0
    default_runner = _resolve_default_runner()
    return {
        "timestamp": clock.iso(),
        "planes": list(VALID_PLANES),
        "default_runner": default_runner,
        "antigravity_ide_quota_protected": default_runner != "agy",
        "handoffs_on_disk": handoffs_count,
        "stage_routing": STAGE_ROUTING,
    }

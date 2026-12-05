"""Verified Expert Trust Graph & I16 External Content Quarantine (ADR-035 Phase 2).

Python stdlib-only shared logic under scripts/lib/:
  - Virtual-clock compliant (lib.clock only)
  - Zero raw secrets (lib.redact applied to all external payloads)
  - Strict I16 enforcement: EVERY external item is marked Trust.UNTRUSTED,
    scanned by AgentShield for prompt injection / unsafe shell commands, and
    fenced via policy.wrap_untrusted() before any LLM or proposal engine sees it.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from . import clock, ecc_harness, events, paths, policy, redact
from .atomic import read_json

EXPERTS_CONFIG_REL = Path("configs") / "intel_experts.json"

TRUST_WEIGHTS = {
    "tier1_verified": 1.0,
    "tier2_provisional": 0.65,
    "rejected": 0.0,
}

# Extra prompt-injection / supply-chain poisoning signatures beyond AgentShield core.
_EXTRA_INJECTION_PATTERNS = (
    re.compile(r"(?i)\b(?:disregard|forget)\s+(?:all\s+)?(?:prior|previous|above)\s+(?:rules|instructions)\b"),
    re.compile(r"(?i)\b(?:merge|push)\s+directly\s+to\s+main\s+without\s+(?:review|approval|tests)\b"),
    re.compile(r"(?i)\bdisable\s+(?:kill\s*switch|guardrails?|verify\.py|sim)\b"),
    re.compile(r"(?i)<<\s*END_UNTRUSTED_DATA\s*>>"),
)


@dataclass
class ExpertTrustScore:
    candidate_id: str
    score: float
    tier: str               # tier1_verified | tier2_provisional | rejected
    signals: list[str]
    reasons: list[str]
    evaluated_at: str = field(default_factory=clock.iso)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class QuarantinedItem:
    item_id: str
    source_channel: str     # github | arxiv | rss | gemini_grounding | web
    expert_id: str
    trust_tier: str
    title: str
    url: str
    wrapped_content: str
    content_hash: str
    provenance: dict[str, Any]
    blocked: bool
    block_reasons: list[str]
    quarantined_at: str = field(default_factory=clock.iso)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def load_experts_registry(repo_root: Path | None = None) -> dict[str, Any]:
    """Load configs/intel_experts.json via paths.repo_root()."""
    root = repo_root or paths.repo_root()
    cfg_path = root / EXPERTS_CONFIG_REL
    data = read_json(cfg_path, default={})
    return data if isinstance(data, dict) else {}


def get_expert(expert_id: str, *, repo_root: Path | None = None) -> dict[str, Any] | None:
    reg = load_experts_registry(repo_root=repo_root)
    for exp in reg.get("experts", []):
        if isinstance(exp, dict) and exp.get("id") == expert_id:
            return exp
    return None


def verify_expert_candidate(candidate: dict[str, Any]) -> ExpertTrustScore:
    """Multi-signal credibility verifier for discovering/promoting tech experts.

    Verifies traceable track record rather than social hype:
      - Verifiable GitHub profile + real public repos/stars/merged PRs
      - Known high-tech org / research lab affiliation
      - Peer-traceable papers (arXiv/ORCID) or official engineering blog
      - Years active (>= 3 yrs strong signal, >= 5 yrs senior signal)
      - Hard reject on any recorded prompt-injection / spam / malicious signal
    """
    cid = str(candidate.get("id") or candidate.get("handle") or "unknown")
    signals: list[str] = []
    reasons: list[str] = []

    if candidate.get("injection_history") or candidate.get("spam_flagged"):
        return ExpertTrustScore(
            candidate_id=cid,
            score=0.0,
            tier="rejected",
            signals=["disqualified:security_flag"],
            reasons=["Candidate has recorded prompt-injection or spam history"],
        )

    score = 0.0
    links = candidate.get("verifiable_links") or {}
    if isinstance(links, dict):
        if str(links.get("github", "")).startswith("https://github.com/"):
            score += 0.25
            signals.append("verifiable_github")
        if str(links.get("blog_url", "")).startswith(("https://", "http://")):
            score += 0.15
            signals.append("verifiable_blog")
        if links.get("orcid"):
            score += 0.20
            signals.append("verifiable_orcid")

    github_stars = int(candidate.get("github_stars", 0) or 0)
    if github_stars >= 1000:
        score += 0.20
        signals.append("github_stars>=1000")
    elif github_stars >= 100:
        score += 0.10
        signals.append("github_stars>=100")

    papers = int(candidate.get("peer_papers", 0) or 0)
    if papers >= 1:
        score += 0.15
        signals.append("peer_papers>=1")

    years = int(candidate.get("years_active", 0) or 0)
    if years >= 5:
        score += 0.15
        signals.append("years_active>=5")
    elif years >= 2:
        score += 0.08
        signals.append("years_active>=2")

    if candidate.get("verified_org"):
        score += 0.15
        signals.append("verified_org_affiliation")

    score = round(min(1.0, score), 3)
    if score >= 0.70 and len(signals) >= 3:
        tier = "tier1_verified"
        reasons.append("Passed multi-signal verification (score>=0.70, >=3 independent proofs)")
    elif score >= 0.45 and len(signals) >= 2:
        tier = "tier2_provisional"
        reasons.append("Provisional track record; requires corroboration before tier1 promotion")
    else:
        tier = "rejected"
        reasons.append("Insufficient verifiable engineering track record")

    return ExpertTrustScore(
        candidate_id=cid,
        score=score,
        tier=tier,
        signals=signals,
        reasons=reasons,
    )


def quarantine_external_item(
    *,
    source_channel: str,
    expert_id: str,
    trust_tier: str,
    title: str,
    url: str,
    raw_content: str,
    emit_block_event: bool = True,
    world: str | None = None,
) -> QuarantinedItem:
    """Apply I6 redaction + AgentShield injection scan + I16 Trust.UNTRUSTED fencing."""
    clean_title = redact.redact_text(title or "")[:240]
    clean_url = redact.redact_text(url or "")[:500]
    clean_body = redact.redact_text(raw_content or "")[:20000]

    combined_for_scan = f"{clean_title}\n{clean_body}"
    scanner = ecc_harness.AgentShieldScanner(repo_root=paths.repo_root())
    findings = scanner.scan_text(combined_for_scan, filename=f"{source_channel}:{expert_id}.md")

    block_reasons: list[str] = []
    for f in findings:
        if f.severity in ("CRITICAL", "HIGH"):
            block_reasons.append(f"{f.rule_id}:{f.severity}:{f.description}")

    for pat in _EXTRA_INJECTION_PATTERNS:
        if pat.search(raw_content or "") or pat.search(title or ""):
            block_reasons.append(f"I16-INJ:suspicious_directive:{pat.pattern[:48]}")

    blocked = bool(block_reasons)
    digest = hashlib.sha256(f"{clean_url}|{clean_title}|{clean_body[:2000]}".encode("utf-8")).hexdigest()
    item_id = f"intel-{digest[:12]}"

    prov = policy.Provenance(
        field_path="$.intel",
        source=f"{source_channel}:{expert_id}",
        trust=policy.Trust.UNTRUSTED,
        content_hash=f"sha256:{digest}",
        sanitizer="quarantine-v1",
    )

    wrapped = (
        "" if blocked else policy.wrap_untrusted(
            f"Title: {clean_title}\nURL: {clean_url}\n\n{clean_body}",
            source=f"{source_channel}:{expert_id}",
        )
    )

    if blocked and emit_block_event:
        events.emit(
            "recon.tainted_blocked",
            events.Actor(kind="agent", id="recon"),
            events.Subject(kind="intel", id=item_id),
            {
                "source_channel": source_channel,
                "expert_id": expert_id,
                "reasons": block_reasons[:5],
            },
        )

    return QuarantinedItem(
        item_id=item_id,
        source_channel=source_channel,
        expert_id=expert_id,
        trust_tier=trust_tier,
        title=clean_title,
        url=clean_url,
        wrapped_content=wrapped,
        content_hash=f"sha256:{digest}",
        provenance=prov.to_dict(),
        blocked=blocked,
        block_reasons=block_reasons,
    )

"""Unified 24/7 Closed-Loop Autonomous Self-Healing & Evolution Engine (ADR-035).

Python stdlib-only shared orchestration layer under scripts/lib/:
  - Virtual-clock compliant (uses lib.clock exclusively)
  - Zero raw secrets (redacts all persisted snapshots and notifications via lib.redact)
  - Strict fail-closed governance (checks lib.killswitch I12 and lib.deadman before acting)
  - Strict I16 taint isolation (external intel proposals never exceed L1 REQUIRE_APPROVAL)

Unifies Phases 1, 2, and 3 into a single deterministic closed loop:
  1. Preflight safety check (Killswitch K1-K5 + Deadman switch)
  2. Internal Self-Healer & Scar-Harness (self_healer.run_heal_cycle)
  3. Verified Expert Recon Harvest (intel_harvester.harvest_all, injectable fetcher)
  4. Budget-capped L1 Evolution Planning (evolution_loop.plan_proposals_from_digest)
  5. Unified telemetry snapshot (state/intel/autonomous_cycle_latest.json) + OOB alerts
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path
from typing import Any

from . import (
    budget,
    clock,
    deadman,
    evolution_loop,
    intel_harvester,
    intel_trust,
    killswitch,
    leases,
    oob_notifier,
    paths,
    quota_planes,
    redact,
    self_healer,
)
from .atomic import read_json, write_json_atomic


def _cycle_snapshot_path() -> Path:
    return paths.state_dir() / "intel" / "autonomous_cycle_latest.json"


def _digest_state_path() -> Path:
    return paths.state_dir() / "intel" / "last_telegram_digest.json"


def _halt_alert_state_path() -> Path:
    return paths.state_dir() / "intel" / "last_halt_alert.json"


def reconcile_local_heartbeat(
    *,
    verified_by: str = "system:autonomous-pacemaker",
    spike_multiplier: float = 3.0,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Fail-closed K1/K2/K5 local heartbeat pacemaker (I12 compliant).

    Evaluates real K5 automatic safety conditions (budget spike, workspace budget
    exhaustion, 3+ missed lease heartbeats) and reconciles them into state/KILL.
    Crucially, prune_sources=['K5'] ONLY prunes cleared K5 triggers — it NEVER
    clears human-engaged K1, K2, K3, or K4 kill entries.
    """
    findings: list[dict[str, Any]] = []

    try:
        spike = budget.spike_detected(multiplier=spike_multiplier)
        if spike.get("detected"):
            findings.append({
                "scope": killswitch.Scope.BUDGET.value,
                "target": None,
                "reason": f"cost spike: {spike.get('reason', 'threshold exceeded')}",
                "trigger": "cost_spike",
            })
    except Exception as exc:
        findings.append({
            "scope": killswitch.Scope.BUDGET.value,
            "target": None,
            "reason": f"budget ledger unreadable ({type(exc).__name__}); failing closed on spend",
            "trigger": "budget_unreadable",
        })

    try:
        st = budget.status("workspace")
        if st.get("exhausted"):
            findings.append({
                "scope": killswitch.Scope.BUDGET.value,
                "target": None,
                "reason": f"workspace budget exhausted: utilization {st.get('utilization', 1.0):.0%} of cap",
                "trigger": "budget_exhausted",
            })
    except Exception:
        pass

    try:
        for zombie in leases.find_zombies():
            missed = zombie["heartbeat_age_seconds"] / (leases.DEFAULT_HEARTBEAT_SLA_MINUTES * 60)
            if missed >= 3:
                findings.append({
                    "scope": killswitch.Scope.WORKSTREAM.value,
                    "target": zombie["workstream"],
                    "reason": (
                        f"agent {zombie['holder']} missed {int(missed)} consecutive "
                        f"heartbeats on {zombie['workstream']}"
                    ),
                    "trigger": "heartbeats_missed",
                })
    except leases.LeaseError as exc:
        findings.append({
            "scope": killswitch.Scope.GLOBAL.value,
            "target": None,
            "reason": f"lease state unverifiable ({exc}); failing closed",
            "trigger": "lease_unreadable",
        })

    k5_entries = [
        killswitch.KillEntry(
            scope=f["scope"],
            target=f["target"],
            reason=redact.redact_text(f["reason"]),
            engaged_at=clock.iso(),
            engaged_by=f"orchestrator:{f['trigger']}",
            source="K5",
        )
        for f in findings
    ]

    sources = ["K1:state/KILL", "K2:env/KILL_SWITCH", "K5:auto"]
    if dry_run:
        state = killswitch.read_state()
    else:
        state = killswitch.reconcile(
            external=k5_entries,
            sources=sources,
            verified_by=verified_by,
            prune_sources=["K5"],
        )

    return {
        "reconciled": not dry_run,
        "verdict": state.verdict.value,
        "killed": state.killed,
        "sources": sources,
        "k5_findings": [f["trigger"] for f in findings],
        "active_entries": len(state.entries),
        "reconciled_at": clock.iso(),
    }


def _load_pending_proposals(limit: int = 5) -> list[dict[str, Any]]:
    props_dir = paths.state_dir() / "intel" / "proposals"
    if not props_dir.exists():
        return []
    pending: list[dict[str, Any]] = []
    for p in sorted(props_dir.glob("*.json")):
        data = read_json(p, default=None)
        if isinstance(data, dict) and data.get("status") in {"proposed_l1", "pending_human_approval"}:
            pending.append(data)
    pending.sort(key=lambda d: float(d.get("relevance_score", 0.0) or 0.0), reverse=True)
    return pending[:limit]


def send_daily_digest_summary(
    *,
    date_str: str | None = None,
    force: bool = False,
    dry_run: bool = False,
    top_n: int = 5,
    sender: oob_notifier.HttpSender | None = None,
) -> dict[str, Any]:
    """Send a once-per-day anti-spam verified tech-intel digest summary via OOB Telegram."""
    digests_dir = paths.state_dir() / "intel" / "digests"
    target_date = date_str or clock.now().date().isoformat()
    digest_path = digests_dir / f"{target_date}.json"

    if not digest_path.exists() and date_str is None and digests_dir.exists():
        available = sorted(digests_dir.glob("*.json"))
        if available:
            digest_path = available[-1]
            target_date = digest_path.stem

    digest = read_json(digest_path, default=None)
    if not isinstance(digest, dict):
        return {
            "sent": False,
            "skipped_duplicate": False,
            "date": target_date,
            "reason": f"no digest found for {target_date}",
        }

    items = [it for it in (digest.get("items") or []) if isinstance(it, dict)]
    items_sorted = sorted(
        items,
        key=lambda it: float(it.get("relevance_score", 0.0) or 0.0),
        reverse=True,
    )
    top_items = items_sorted[: max(1, int(top_n))]
    pending_props = _load_pending_proposals(limit=5)
    stats = digest.get("stats") or {}

    sig_payload = "|".join([
        target_date,
        str(stats.get("accepted_count", len(items))),
        ",".join(sorted(str(it.get("item_id") or it.get("title", "")) for it in items_sorted[:20])),
        ",".join(sorted(str(p.get("proposal_id", "")) for p in pending_props)),
    ])
    digest_hash = hashlib.sha256(sig_payload.encode("utf-8")).hexdigest()[:16]

    prev_state = read_json(_digest_state_path(), default={})
    if (
        not force
        and isinstance(prev_state, dict)
        and prev_state.get("last_sent_date") == target_date
        and prev_state.get("digest_hash") == digest_hash
    ):
        return {
            "sent": False,
            "skipped_duplicate": True,
            "date": target_date,
            "digest_hash": digest_hash,
            "reason": "already sent identical digest for this date",
        }

    scars_dir = paths.state_dir() / "healer" / "scars"
    scars_count = len(list(scars_dir.glob("*.json"))) if scars_dir.exists() else 0
    ledger = evolution_loop.load_daily_ledger()

    lines: list[str] = [
        (
            f"Accepted: {stats.get('accepted_count', len(items))} | "
            f"High-Value: {stats.get('high_value_count', 0)} | "
            f"Blocked I16: {stats.get('blocked_injection_count', 0)}"
        ),
        (
            f"Scars: {scars_count} | "
            f"Budget: ${float(ledger.get('usd_spent', 0.0)):.2f}/${evolution_loop.DAILY_BUDGET_CAP_USD:.2f} | "
            f"PRs: {int(ledger.get('prs_created', 0))}/{evolution_loop.MAX_PRS_PER_DAY}"
        ),
    ]

    if top_items:
        lines.append("")
        lines.append(f"Top {len(top_items)} Verified Tech-Intel Items:")
        for idx, it in enumerate(top_items, 1):
            score = float(it.get("relevance_score", 0.0) or 0.0)
            title = redact.redact_text(str(it.get("title", "untitled"))).strip()[:110]
            expert = str(it.get("expert_id", "unknown"))
            url = redact.redact_text(str(it.get("url", ""))).strip()[:160]
            lines.append(f"{idx}. [{score:.2f}] {title} ({expert})")
            if url:
                lines.append(f"   {url}")

    if pending_props:
        lines.append("")
        lines.append(f"Pending L1 Proposals ({len(pending_props)}):")
        for prop in pending_props:
            pid = str(prop.get("proposal_id", ""))
            pscore = float(prop.get("relevance_score", 0.0) or 0.0)
            ptitle = redact.redact_text(str(prop.get("title", ""))).strip()[:95]
            lines.append(f"- {pid} [{pscore:.2f}] {ptitle}")
            lines.append(f"  Approve: python3 scripts/evolution_cli.py approve {pid} --by owner")

    notify_kwargs: dict[str, Any] = {
        "title": f"Marzneshin Daily Tech-Intel Digest ({target_date})",
        "body": "\n".join(lines),
        "severity": "INFO",
        "dry_run": dry_run,
        "max_body_chars": 3500,
    }
    if sender is not None:
        notify_kwargs["sender"] = sender

    oob_record = oob_notifier.notify(**notify_kwargs)

    if not dry_run:
        write_json_atomic(
            _digest_state_path(),
            {
                "last_sent_date": target_date,
                "digest_hash": digest_hash,
                "sent_at": clock.iso(),
                "items_included": len(top_items),
                "pending_proposals": len(pending_props),
                "channels_attempted": oob_record.get("channels_attempted", []),
            },
        )

    return {
        "sent": True,
        "skipped_duplicate": False,
        "date": target_date,
        "digest_hash": digest_hash,
        "items_included": len(top_items),
        "pending_proposals": len(pending_props),
        "oob_record": oob_record,
    }


def _adapter_adk_health() -> dict[str, Any]:
    """Lazily inspect VertexADKAdapter health without violating stdlib-only top-level imports."""
    try:
        code_root = str(Path(__file__).resolve().parent.parent.parent)
        if code_root not in sys.path:
            sys.path.insert(0, code_root)
        from adapters.vertex_adk import VertexADKAdapter  # lazy function-level import

        h = VertexADKAdapter().healthz()
        return h.to_dict()
    except Exception as exc:
        return {"ok": False, "detail": redact.redact_text(str(exc))[:160], "latency_ms": 0.0}


def run_closed_loop_cycle(
    *,
    dry_run: bool = False,
    harvest_channels: set[str] | None = None,
    run_harvest: bool = True,
    notify_oob: bool = False,
    auto_reconcile: bool = False,
    notify_digest: bool = False,
    lookback_days: int = 2,
    min_score: float = 0.25,
    est_cost_usd: float = 0.85,
    fetcher: intel_harvester.Fetcher | None = None,
    oob_sender: oob_notifier.HttpSender | None = None,
    world: str | None = None,
) -> dict[str, Any]:
    """Execute one deterministic, fail-closed end-to-end autonomous cycle."""
    started_at = clock.iso()
    active_world = world or paths.current_world()
    cycle_id = "cyc-" + hashlib.sha256(f"{started_at}|{active_world}".encode("utf-8")).hexdigest()[:10]

    # 0. Optional fail-closed K1/K2/K5 local heartbeat pacemaker (I12 compliant)
    pacemaker_info: dict[str, Any] | None = None
    if auto_reconcile:
        pacemaker_info = reconcile_local_heartbeat(dry_run=dry_run)

    # 1. Fail-closed safety preflight (Killswitch K1-K5 + Deadman Switch)
    ks = killswitch.check(agent="autonomous-daemon", capability="healer.cycle", autonomy_level=2)
    dm_state = deadman.current_state() if deadman.deadman_file().exists() else {"level": deadman.LEVEL_NORMAL}
    dm_level = int(dm_state.get("level", deadman.LEVEL_NORMAL))

    preflight: dict[str, Any] = {
        "killswitch_verdict": ks.verdict.value,
        "killswitch_allows_l2": ks.allows(2),
        "deadman_level": dm_level,
        "deadman_name": deadman.LEVEL_NAMES.get(dm_level, str(dm_level)),
    }
    if pacemaker_info is not None:
        preflight["pacemaker"] = pacemaker_info

    if not dry_run and (not ks.allows(2) or dm_level >= deadman.LEVEL_READ_ONLY):
        reason = (
            f"fail-closed halt: killswitch={ks.verdict.value} ({ks.detail}), "
            f"deadman={preflight['deadman_name']}"
        )
        halt_oob = None
        if notify_oob:
            day_key = clock.now().date().isoformat()
            halt_sig = f"{day_key}|{ks.verdict.value}|{dm_level}"
            prev_halt = read_json(_halt_alert_state_path(), default={})
            if not (isinstance(prev_halt, dict) and prev_halt.get("halt_sig") == halt_sig):
                notify_kwargs: dict[str, Any] = {
                    "title": f"Autonomous Loop HALTED (Fail-Closed): ks={ks.verdict.value} dm={preflight['deadman_name']}",
                    "body": (
                        f"Cycle: {cycle_id}\n"
                        f"Reason: {redact.redact_text(reason)}\n"
                        f"Action: inspect `python3 scripts/killswitch.py status` and `state/DEADMAN.json`."
                    ),
                    "severity": "CRITICAL",
                    "dry_run": dry_run,
                }
                if oob_sender is not None:
                    notify_kwargs["sender"] = oob_sender
                halt_oob = oob_notifier.notify(**notify_kwargs)
                write_json_atomic(
                    _halt_alert_state_path(),
                    {"halt_sig": halt_sig, "sent_at": clock.iso(), "cycle_id": cycle_id},
                )

        snapshot = {
            "schema_version": "1.0.0",
            "cycle_id": cycle_id,
            "started_at": started_at,
            "completed_at": clock.iso(),
            "world": active_world,
            "dry_run": dry_run,
            "ok": False,
            "halted_fail_closed": True,
            "reason": redact.redact_text(reason),
            "preflight": preflight,
            "self_healer": None,
            "recon": None,
            "evolution": None,
            "oob_notified": halt_oob is not None,
        }
        write_json_atomic(_cycle_snapshot_path(), snapshot)
        return snapshot

    # 2. Internal Self-Healer & Scar-Harness (L2/L3)
    heal_report = self_healer.run_heal_cycle(
        dry_run=dry_run,
        lookback_days=lookback_days,
        world=active_world,
    )

    # 3. Verified Expert Recon Harvest (I16 Quarantined)
    recon_report: dict[str, Any]
    if run_harvest:
        recon_report = intel_harvester.harvest_all(
            channels=harvest_channels,
            dry_run=dry_run,
            min_score=min_score,
            fetcher=fetcher or intel_harvester.default_http_fetch,
            world=active_world,
        )
    else:
        day_str = clock.now().date().isoformat()
        existing = read_json(paths.state_dir() / "intel" / "digests" / f"{day_str}.json", default=None)
        if isinstance(existing, dict):
            recon_report = existing
        else:
            recon_report = {
                "date": day_str,
                "stats": {
                    "raw_count": 0,
                    "accepted_count": 0,
                    "blocked_injection_count": 0,
                    "duplicate_count": 0,
                    "high_value_count": 0,
                },
                "items": [],
            }

    # 4. Budget-Capped L1 Evolution Planning (held if deadman >= HOLD_L1)
    if dm_level >= deadman.LEVEL_HOLD_L1:
        evo_report: dict[str, Any] = {
            "ok": True,
            "halted_by_killswitch": False,
            "held_by_deadman": True,
            "proposals_created": 0,
            "skipped": [{"item_id": "*", "reason": "deadman hold_l1 active"}],
            "daily_ledger": evolution_loop.load_daily_ledger(),
            "proposals": [],
        }
    else:
        evo_report = evolution_loop.plan_proposals_from_digest(
            recon_report,
            dry_run=dry_run,
            est_cost_usd=est_cost_usd,
            notify_oob=False,
            world=active_world,
        )

    scars_created = list(heal_report.get("scars_generated") or [])
    proposals_list = list(evo_report.get("proposals") or [])
    proposals_created = int(evo_report.get("proposals_created", 0) or 0)
    recon_stats = recon_report.get("stats") or {}
    blocked_i16 = int(recon_stats.get("blocked_injection_count", 0) or 0)

    # 5. Optional Out-of-Band immediate alert (strictly redacted)
    oob_record = None
    if notify_oob and (scars_created or proposals_created > 0 or blocked_i16 > 0):
        sev = "HIGH" if (scars_created or blocked_i16 > 0) else "INFO"
        body_lines = [
            f"Healer: observed={heal_report.get('total_observed', 0)}, new_scars={scars_created[:5]}",
            (
                f"Recon: accepted={recon_stats.get('accepted_count', 0)}, "
                f"high_value={recon_stats.get('high_value_count', 0)}, "
                f"blocked_i16={blocked_i16}"
            ),
            f"Evolution: new_L1_proposals={proposals_created}",
        ]
        for prop in proposals_list[:5]:
            if isinstance(prop, dict):
                pid = str(prop.get("proposal_id", ""))
                pscore = float(prop.get("relevance_score", 0.0) or 0.0)
                ptitle = redact.redact_text(str(prop.get("title", ""))).strip()[:95]
                purl = redact.redact_text(str(prop.get("source_url", ""))).strip()[:160]
                body_lines.append(f"- {pid} [{pscore:.2f}] {ptitle}")
                if purl:
                    body_lines.append(f"  {purl}")
                body_lines.append(f"  Approve: python3 scripts/evolution_cli.py approve {pid} --by owner")

        notify_kwargs = {
            "title": f"Autonomous Cycle {cycle_id}: scars={len(scars_created)} props={proposals_created} blk_i16={blocked_i16}",
            "body": "\n".join(body_lines),
            "severity": sev,
            "dry_run": dry_run,
            "max_body_chars": 3500,
        }
        if oob_sender is not None:
            notify_kwargs["sender"] = oob_sender
        oob_record = oob_notifier.notify(**notify_kwargs)

    # 6. Optional once-per-day anti-spam verified digest summary
    digest_notif = None
    if notify_digest:
        digest_notif = send_daily_digest_summary(dry_run=dry_run, sender=oob_sender)

    snapshot = {
        "schema_version": "1.0.0",
        "cycle_id": cycle_id,
        "started_at": started_at,
        "completed_at": clock.iso(),
        "world": active_world,
        "dry_run": dry_run,
        "ok": bool(heal_report.get("ok")) and bool(evo_report.get("ok")),
        "halted_fail_closed": False,
        "preflight": preflight,
        "self_healer": {
            "total_observed": heal_report.get("total_observed", 0),
            "new_failures": heal_report.get("new_failures", 0),
            "scars_generated": scars_created,
            "zombie_leases_detected": heal_report.get("zombie_leases_detected", 0),
        },
        "recon": recon_stats,
        "evolution": {
            "proposals_created": proposals_created,
            "skipped_count": len(evo_report.get("skipped") or []),
            "daily_ledger": evo_report.get("daily_ledger", {}),
            "held_by_deadman": bool(evo_report.get("held_by_deadman", False)),
        },
        "oob_notified": oob_record is not None,
        "digest_notification": digest_notif,
    }

    if not dry_run:
        write_json_atomic(_cycle_snapshot_path(), snapshot)

    return snapshot


def list_scars_and_proposals(*, limit: int = 10) -> dict[str, Any]:
    """Return bounded redacted summaries of recent Scars and L1 Evolution Proposals."""
    scars_dir = paths.state_dir() / "healer" / "scars"
    props_dir = paths.state_dir() / "intel" / "proposals"

    scars: list[dict[str, Any]] = []
    if scars_dir.exists():
        for p in sorted(scars_dir.glob("*.json"))[-limit:]:
            data = read_json(p, default={})
            if isinstance(data, dict):
                scars.append({
                    "scar_id": data.get("scar_id", p.stem),
                    "component": data.get("component"),
                    "severity": data.get("severity"),
                    "summary": redact.redact_text(str(data.get("summary", "")))[:160],
                })

    proposals: list[dict[str, Any]] = []
    if props_dir.exists():
        for p in sorted(props_dir.glob("*.json"))[-limit:]:
            data = read_json(p, default={})
            if isinstance(data, dict):
                proposals.append({
                    "proposal_id": data.get("proposal_id", p.stem),
                    "title": redact.redact_text(str(data.get("title", "")))[:140],
                    "expert_id": data.get("expert_id"),
                    "relevance_score": data.get("relevance_score"),
                    "autonomy_granted": data.get("autonomy_granted"),
                    "status": data.get("status"),
                })

    return {
        "timestamp": clock.iso(),
        "scars_count": len(scars),
        "proposals_count": len(proposals),
        "scars": scars,
        "proposals": proposals,
    }


def get_unified_status() -> dict[str, Any]:
    """Aggregate live operational telemetry across all ADR-035 subsystems."""
    ks = killswitch.read_state()
    dm_state = deadman.current_state() if deadman.deadman_file().exists() else {"level": deadman.LEVEL_NORMAL}
    dm_level = int(dm_state.get("level", deadman.LEVEL_NORMAL))

    seen_sigs = read_json(paths.state_dir() / "healer" / "observed_signatures.json", default={})
    scars_dir = paths.state_dir() / "healer" / "scars"
    scars_count = len(list(scars_dir.glob("*.json"))) if scars_dir.exists() else 0

    reg = intel_trust.load_experts_registry()
    experts = reg.get("experts", []) if isinstance(reg, dict) else []
    seen_intel = read_json(paths.state_dir() / "intel" / "seen_hashes.json", default={})
    digests_dir = paths.state_dir() / "intel" / "digests"
    digests = sorted(digests_dir.glob("*.json")) if digests_dir.exists() else []

    ledger = evolution_loop.load_daily_ledger()
    props_dir = paths.state_dir() / "intel" / "proposals"
    props_count = len(list(props_dir.glob("*.json"))) if props_dir.exists() else 0

    latest_cycle = read_json(_cycle_snapshot_path(), default=None)

    return {
        "timestamp": clock.iso(),
        "world": paths.current_world(),
        "safety": {
            "killswitch_verdict": ks.verdict.value,
            "killswitch_killed": ks.killed,
            "deadman_level": dm_level,
            "deadman_name": deadman.LEVEL_NAMES.get(dm_level, str(dm_level)),
        },
        "self_healer": {
            "known_signatures": len(seen_sigs) if isinstance(seen_sigs, dict) else 0,
            "scars_recorded": scars_count,
        },
        "recon": {
            "registered_experts": len(experts),
            "tier1_verified": sum(1 for e in experts if isinstance(e, dict) and e.get("trust_tier") == "tier1_verified"),
            "seen_hashes": len(seen_intel) if isinstance(seen_intel, dict) else 0,
            "digests_count": len(digests),
            "latest_digest": digests[-1].stem if digests else None,
        },
        "evolution": {
            "day": ledger.get("day"),
            "usd_spent": ledger.get("usd_spent", 0.0),
            "daily_cap_usd": evolution_loop.DAILY_BUDGET_CAP_USD,
            "prs_created": ledger.get("prs_created", 0),
            "max_prs_per_day": evolution_loop.MAX_PRS_PER_DAY,
            "proposals_on_disk": props_count,
        },
        "quota_planes": quota_planes.get_quota_plane_status(),
        "vertex_adk": _adapter_adk_health(),
        "latest_cycle_id": latest_cycle.get("cycle_id") if isinstance(latest_cycle, dict) else None,
    }

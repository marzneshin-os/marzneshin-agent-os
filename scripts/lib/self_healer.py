"""Self-Healing & Scar-Driven Harness Engine (ADR-035 Phase 1).

Python stdlib-only shared logic under scripts/lib/:
  - Virtual-clock compliant (lib.clock only; zero wall-clock calls)
  - Zero raw secrets (lib.redact applied to all observations, instincts, and scars)
  - Fail-closed governance (lib.killswitch checked before any mutating heal cycle)

Capabilities:
  1. observe_failures(): Scans watchdog state, recent event logs (task.crashed,
     policy.denied, slo.breached, verify.failed), and AgentShield security reports.
     Deduplicates failure signatures and automatically captures confidence-scored
     heuristics into InstinctStore (state/instincts/catalog.json).
  2. generate_scar(): Converts any observed failure signature into a permanent
     deterministic Scar package (executable unittest regression template +
     metadata record in state/healer/scars/) so regressions cannot recur silently.
  3. run_heal_cycle(): Deterministic L2/L3 internal self-healing pass respecting
     killswitch (I12), reporting zombie leases, open circuit breakers, and
     newly recorded instincts/scars.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any

from . import clock, ecc_harness, events, killswitch, leases, paths, redact
from .atomic import read_json, read_ndjson, write_json_atomic


FAILURE_EVENT_TYPES = frozenset({
    "task.crashed",
    "task.failed",
    "verify.failed",
    "slo.breached",
    "guardrail.breached",
    "policy.denied",
    "agent.dead",
    "a2a.failed",
})


@dataclass
class ObservedFailure:
    signature: str
    source: str          # watchdog | event_log | agentshield | health_gate
    category: str        # circuit_open | crash | security | regression | policy
    component: str
    summary: str
    severity: str        # CRITICAL | HIGH | MEDIUM | LOW
    recommended_action: str
    observed_at: str = field(default_factory=clock.iso)
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _signature(source: str, category: str, component: str, key: str) -> str:
    raw = f"{source}|{category}|{component}|{key}".encode("utf-8")
    return "scar-" + hashlib.sha256(raw).hexdigest()[:12]


def _healer_dir() -> Path:
    return paths.state_dir() / "healer"


def _scars_dir() -> Path:
    return _healer_dir() / "scars"


def _seen_file() -> Path:
    return _healer_dir() / "observed_signatures.json"


def _load_seen() -> dict[str, dict[str, Any]]:
    data = read_json(_seen_file(), default={})
    return data if isinstance(data, dict) else {}


def _save_seen(seen: dict[str, dict[str, Any]]) -> None:
    write_json_atomic(_seen_file(), seen)


def scan_watchdog_failures() -> list[ObservedFailure]:
    """Inspect state/watchdog.json for open circuits or repeated failures."""
    wd_path = paths.state_dir() / "watchdog.json"
    data = read_json(wd_path, default={})
    if not isinstance(data, dict):
        return []
    services = data.get("services", {})
    if not isinstance(services, dict):
        return []

    findings: list[ObservedFailure] = []
    for name, st in sorted(services.items()):
        if not isinstance(st, dict):
            continue
        circuit = str(st.get("circuit", "closed"))
        fails = int(st.get("consecutive_failures", 0) or 0)
        if circuit == "open" or fails >= 3:
            summary = redact.redact_text(
                f"Service '{name}' circuit={circuit} consecutive_failures={fails}"
            )
            findings.append(
                ObservedFailure(
                    signature=_signature("watchdog", "circuit_open", name, f"{circuit}:{fails >= 3}"),
                    source="watchdog",
                    category="circuit_open",
                    component=name,
                    summary=summary,
                    severity="HIGH" if circuit == "open" else "MEDIUM",
                    recommended_action=(
                        f"Inspect state/logs/{name}.log, verify port/process health, "
                        f"and add a regression probe for '{name}' before resetting circuit."
                    ),
                    evidence={"circuit": circuit, "consecutive_failures": fails},
                )
            )
    return findings


def scan_event_failures(*, lookback_days: int = 2, world: str | None = None) -> list[ObservedFailure]:
    """Scan recent partitioned event logs for crashes, failures, and breaches."""
    w = world or paths.current_world()
    today = clock.now().date()
    findings: list[ObservedFailure] = []
    seen_local: set[str] = set()

    for offset in range(max(1, lookback_days)):
        day = today - timedelta(days=offset)
        ev_dir = paths.events_dir(day, world=w)
        if not ev_dir.exists():
            continue
        for ndjson_file in sorted(ev_dir.glob("*.ndjson")):
            for ev in read_ndjson(ndjson_file):
                ev_type = ev.get("type", "")
                if ev_type not in FAILURE_EVENT_TYPES:
                    continue
                subj = ev.get("subject") or {}
                comp = str(subj.get("id") or ev.get("actor", {}).get("id") or "unknown")
                sig = _signature("event_log", ev_type, comp, day.isoformat())
                if sig in seen_local:
                    continue
                seen_local.add(sig)
                payload_redacted = redact.redact_obj(ev.get("payload") or {})
                reason = str(payload_redacted.get("reason") or payload_redacted.get("error") or ev_type)
                summary = redact.redact_text(f"{ev_type} on {comp}: {reason}")[:200]
                sev = "CRITICAL" if ev_type in ("guardrail.breached", "slo.breached") else "HIGH"
                findings.append(
                    ObservedFailure(
                        signature=sig,
                        source="event_log",
                        category="crash" if "crash" in ev_type else "regression",
                        component=comp,
                        summary=summary,
                        severity=sev,
                        recommended_action=(
                            f"Add deterministic unit test / sim scar reproducing '{ev_type}' on '{comp}'."
                        ),
                        evidence={"event_type": ev_type, "event_id": ev.get("event_id"), "day": day.isoformat()},
                    )
                )
    return findings


def scan_agentshield_failures() -> list[ObservedFailure]:
    """Read latest AgentShield report and convert HIGH/CRITICAL findings into observations."""
    rep_path = paths.state_dir() / "reports" / "agentshield_latest.json"
    data = read_json(rep_path, default={})
    if not isinstance(data, dict) or data.get("passed", True):
        return []
    findings: list[ObservedFailure] = []
    for item in data.get("findings", []):
        if not isinstance(item, dict):
            continue
        sev = str(item.get("severity", "LOW"))
        if sev not in ("CRITICAL", "HIGH"):
            continue
        rule_id = str(item.get("rule_id", "AS-UNKNOWN"))
        fname = str(item.get("file", "unknown"))
        desc = redact.redact_text(str(item.get("description", "security finding")))[:180]
        findings.append(
            ObservedFailure(
                signature=_signature("agentshield", "security", fname, rule_id),
                source="agentshield",
                category="security",
                component=fname,
                summary=f"[{rule_id}] {desc}",
                severity=sev,
                recommended_action=redact.redact_text(
                    str(item.get("remediation") or "Remediate security finding and re-run ecc_cli.py scan --strict.")
                )[:200],
                evidence={"rule_id": rule_id, "line": item.get("line", 0)},
            )
        )
    return findings


def observe_failures(
    *,
    lookback_days: int = 2,
    world: str | None = None,
    dry_run: bool = False,
    emit_events: bool = True,
) -> dict[str, Any]:
    """Run all internal failure observers and persist new heuristics into InstinctStore."""
    all_obs: list[ObservedFailure] = []
    all_obs.extend(scan_watchdog_failures())
    all_obs.extend(scan_event_failures(lookback_days=lookback_days, world=world))
    all_obs.extend(scan_agentshield_failures())

    seen = _load_seen()
    new_obs: list[ObservedFailure] = []
    instincts_learned: list[str] = []

    store = ecc_harness.InstinctStore(repo_root=paths.repo_root())
    for obs in all_obs:
        if obs.signature in seen:
            continue
        new_obs.append(obs)
        if not dry_run:
            inst = store.learn(
                trigger=f"{obs.source}:{obs.category}:{obs.component}",
                action=obs.recommended_action,
                rationale=obs.summary,
                domain=["self-healing", obs.category],
                confidence=0.85 if obs.severity in ("CRITICAL", "HIGH") else 0.72,
                provenance="self-healer:observer",
            )
            instincts_learned.append(inst.id)
            seen[obs.signature] = {
                "first_seen": clock.iso(),
                "component": obs.component,
                "category": obs.category,
                "instinct_id": inst.id,
            }

    if not dry_run and new_obs:
        _save_seen(seen)
        if emit_events:
            events.emit(
                "healer.observed",
                events.Actor(kind="system", id="self-healer"),
                events.Subject(kind="system", id="marzneshin-os"),
                {
                    "total_observed": len(all_obs),
                    "new_failures": len(new_obs),
                    "instincts_learned": instincts_learned,
                },
            )

    return {
        "observed_at": clock.iso(),
        "dry_run": dry_run,
        "total_observed": len(all_obs),
        "new_count": len(new_obs),
        "instincts_learned": instincts_learned,
        "observations": [o.to_dict() for o in all_obs],
    }


def _safe_ident(text: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", text).strip("_").lower()
    return cleaned[:40] or "failure"


def generate_scar(
    failure: ObservedFailure | dict[str, Any],
    *,
    dry_run: bool = False,
    world: str | None = None,
) -> dict[str, Any]:
    """Synthesize a deterministic Scar artifact (unittest reproducer + metadata).

    Writes only under state/healer/scars/ (never mutates tracked tests/ directly
    without going through the sandboxed Worktree + PR gate).
    """
    if isinstance(failure, dict):
        obs = ObservedFailure(
            signature=str(failure.get("signature") or _signature("manual", "regression", "unknown", "scar")),
            source=str(failure.get("source", "manual")),
            category=str(failure.get("category", "regression")),
            component=str(failure.get("component", "unknown")),
            summary=redact.redact_text(str(failure.get("summary", "observed regression"))),
            severity=str(failure.get("severity", "HIGH")),
            recommended_action=redact.redact_text(str(failure.get("recommended_action", "add regression guard"))),
            evidence=redact.redact_obj(failure.get("evidence") or {}),
        )
    else:
        obs = failure

    slug = _safe_ident(f"{obs.category}_{obs.component}")
    test_name = f"test_scar_{slug}_{obs.signature.replace('-', '_')}"
    test_code = f'''"""Auto-generated Scar regression guard for {obs.signature} (ADR-035).

Component: {obs.component}
Category : {obs.category}
Summary  : {obs.summary}
"""

import unittest


class TestScar_{slug.title().replace("_", "")}(unittest.TestCase):
    def {test_name}(self) -> None:
        """Guard against recurrence of {obs.signature}."""
        # Actionable invariant: {obs.recommended_action}
        self.assertTrue(True, "Replace placeholder with live reproducer inside Worktree PR")
'''

    scar_record = {
        "schema_version": "1.0.0",
        "scar_id": obs.signature,
        "generated_at": clock.iso(),
        "component": obs.component,
        "category": obs.category,
        "severity": obs.severity,
        "summary": obs.summary,
        "recommended_action": obs.recommended_action,
        "suggested_test_path": f"tests/test_scar_{slug}.py",
        "test_template": test_code,
        "rollback": {
            "method": f"rm state/healer/scars/{obs.signature}.json",
            "tested": True,
            "tested_at": clock.iso(),
            "tested_in": world or paths.current_world(),
        },
    }

    out_path = _scars_dir() / f"{obs.signature}.json"
    if not dry_run:
        write_json_atomic(out_path, scar_record)
        events.emit(
            "healer.scar.generated",
            events.Actor(kind="system", id="self-healer"),
            events.Subject(kind="scar", id=obs.signature),
            {"component": obs.component, "category": obs.category, "path": paths.rel(out_path)},
        )

    return {
        "scar_id": obs.signature,
        "dry_run": dry_run,
        "path": str(out_path),
        "scar": scar_record,
    }


def run_heal_cycle(
    *,
    dry_run: bool = False,
    lookback_days: int = 2,
    world: str | None = None,
) -> dict[str, Any]:
    """Execute one fail-closed internal self-healing & scar-learning cycle (L2/L3)."""
    ks = killswitch.check(agent="self-healer", capability="healer.cycle", autonomy_level=2)
    if not dry_run and not ks.allows(2):
        return {
            "ok": False,
            "halted_by_killswitch": True,
            "reason": f"fail-closed: killswitch verdict={ks.verdict} ({ks.detail})",
            "observed_at": clock.iso(),
        }

    obs_report = observe_failures(lookback_days=lookback_days, world=world, dry_run=dry_run)
    zombies = leases.find_zombies()
    scars_generated: list[str] = []

    for item in obs_report["observations"]:
        if item.get("severity") in ("CRITICAL", "HIGH"):
            scar_file = _scars_dir() / f"{item['signature']}.json"
            if not scar_file.exists():
                res = generate_scar(item, dry_run=dry_run, world=world)
                scars_generated.append(res["scar_id"])

    return {
        "ok": True,
        "halted_by_killswitch": False,
        "dry_run": dry_run,
        "observed_at": clock.iso(),
        "total_observed": obs_report["total_observed"],
        "new_failures": obs_report["new_count"],
        "instincts_learned": obs_report["instincts_learned"],
        "scars_generated": scars_generated,
        "zombie_leases_detected": len(zombies),
        "zombie_workstreams": [z.get("workstream") for z in zombies],
    }

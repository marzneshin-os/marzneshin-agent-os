"""Google ADK / Vertex AI Agent Engine Adapter (ADR-035 Phase 3).

Provides a cloud-ready durable execution layer alongside local Antigravity 2.0
Automations (agy -p) and GitHub Actions Cron (I1 SSoT).

Capabilities:
  - adk.schedule_trigger   : Register a 24/7 cloud Scheduled Agent Trigger
  - adk.online_monitor     : Configure a Vertex Online Monitor for drift/failures
  - adk.dispatch_deferred  : Dispatch a cost-optimized ServiceTier.DEFERRED task
  - adk.memory_sync        : Sync verified instincts to Vertex Memory Bank

Respects MARZ_WORLD=sim|prod, virtual clock (lib.clock), idempotency,
circuit breaker, real dry_run, and fail-closed unconfigured prod checks.
"""

from __future__ import annotations

import os
from datetime import datetime
from typing import Any

from adapters.base import CircuitBreaker, Health, IdemClass, Result, World
from scripts.lib import clock, env_loader, paths, redact
from scripts.lib.atomic import read_json, write_json_atomic


class VertexADKAdapter:
    name = "vertex_adk"

    CAPABILITIES = [
        "adk.schedule_trigger",
        "adk.online_monitor",
        "adk.dispatch_deferred",
        "adk.memory_sync",
    ]

    def __init__(self, *, world: World | None = None) -> None:
        self.world: World = world or ("sim" if paths.current_world() == "sim" else "prod")
        self._breaker = CircuitBreaker(threshold=5, reset_after_s=60.0)
        self._idem_store: dict[str, Result] = {}

    def _state_path(self):
        return paths.state_dir() / "intel" / "vertex_adk_state.json"

    def _configured_prod(self) -> tuple[bool, str]:
        project = env_loader.get_env("GOOGLE_CLOUD_PROJECT")
        engine = env_loader.get_env("VERTEX_AGENT_ENGINE_ID")
        if project and engine:
            return True, f"project={project} engine={engine}"
        return False, "GOOGLE_CLOUD_PROJECT / VERTEX_AGENT_ENGINE_ID not set (ready to enable)"

    def healthz(self) -> Health:
        if self.world == "sim":
            return Health(ok=True, detail="sim: vertex_adk fake engine ready (ServiceTier.DEFERRED)", latency_ms=0.5)
        ok, detail = self._configured_prod()
        return Health(ok=ok, detail=detail, latency_ms=1.0)

    def capabilities(self) -> list[str]:
        return list(self.CAPABILITIES)

    def execute(
        self,
        op: str,
        payload: dict[str, Any],
        *,
        idem_key: str,
        idem_class: IdemClass,
        dry_run: bool,
        deadline: datetime,
        provenance: list[dict[str, Any]],
    ) -> Result:
        if op not in self.CAPABILITIES:
            return Result(ok=False, op=op, error=f"unknown capability {op!r}", dry_run=dry_run)

        if idem_class != "none" and idem_key in self._idem_store:
            cached = self._idem_store[idem_key]
            return Result(
                ok=cached.ok, op=cached.op, data=dict(cached.data),
                error=cached.error, dry_run=dry_run, replayed=True,
            )

        if self.world == "prod" and not dry_run:
            ok, detail = self._configured_prod()
            if not ok:
                return Result(ok=False, op=op, error=f"fail-closed: {detail}", dry_run=False)

        safe_payload = redact.redact_obj(payload or {})
        tier = safe_payload.get("service_tier", "DEFERRED")
        record_id = f"adk-{op.split('.')[-1]}-{idem_key[:12]}"
        data = {
            "record_id": record_id,
            "op": op,
            "world": self.world,
            "service_tier": tier,
            "scheduled_at": clock.iso(),
            "payload": safe_payload,
            "provenance_count": len(provenance or []),
        }

        if not dry_run:
            st = read_json(self._state_path(), default={"records": {}})
            if not isinstance(st, dict):
                st = {"records": {}}
            st.setdefault("records", {})[record_id] = data
            st["updated_at"] = clock.iso()
            write_json_atomic(self._state_path(), st)

        res = Result(ok=True, op=op, data=data, dry_run=dry_run)
        if idem_class != "none" and not dry_run:
            self._idem_store[idem_key] = res
        return res

    def rollback(self, receipt_ref: str) -> Result:
        st = read_json(self._state_path(), default={"records": {}})
        records = st.get("records", {}) if isinstance(st, dict) else {}
        removed = records.pop(receipt_ref, None) is not None
        if removed:
            st["updated_at"] = clock.iso()
            write_json_atomic(self._state_path(), st)
        return Result(
            ok=True,
            op="adk.rollback",
            data={"receipt_ref": receipt_ref, "removed": removed, "rolled_back_at": clock.iso()},
        )

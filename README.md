<div align="center">

# Marzneshin Autonomous OS

**A governance & operations framework for autonomous AI agents — everything fail-closed by design.**

<!-- AUTO:BADGES:START -->
[![validate](https://github.com/marzneshin-os/marzneshin-agent-os/actions/workflows/validate.yml/badge.svg)](https://github.com/marzneshin-os/marzneshin-agent-os/actions/workflows/validate.yml)
![tests](https://img.shields.io/badge/tests-428%20passing-brightgreen)
![verify](https://img.shields.io/badge/verify-6%2F6-brightgreen)
![sim](https://img.shields.io/badge/sim-51%20scenario%20runs-brightgreen)
![ADRs](https://img.shields.io/badge/ADRs-32%20%28ADR--035%29-blue)
![python](https://img.shields.io/badge/python-3.11%2B-blue)
![license](https://img.shields.io/badge/license-proprietary-lightgrey)
<!-- AUTO:BADGES:END -->

</div>

---

## Overview

Marzneshin Autonomous OS is an event-sourced control plane for running multi-agent work safely. Every action an agent takes is leased, logged, receipted, and reversible — and every safety control **fails closed**: an unreadable control is treated as engaged, never as clear.

The repository is the single source of truth (I1). All machine state (`state/STATE.json`) is *derived* from an append-only event log and can be regenerated at any time, and this `README.md` itself is continuously governed against repository truth via `scripts/readme_sync.py`.

## Key capabilities

- **🛑 Five-path kill switch** — `state/KILL` file, `KILL_SWITCH` env, Moxt control, CLI, and automatic triggers. Human disable only, always with an ADR.
- **🧾 Cryptographic receipt chain** — every task emits exactly one receipt, hash-linked to its predecessor (I15). Tampering breaks the chain; `verify.py --chain` proves integrity.
- **📜 Event-sourced state** — no hand-edited state; `compact.py` rebuilds `STATE.json` from the event log.
- **🔀 A2A envelope bus & HTTP Gateway (§5.3/§5.5)** — idempotent delivery (scoped TTL), transport-agnostic envelopes, hysteresis fallback (3 consecutive T2 failures degrade to T1, 5 consecutive successes restore), plus T3 HTTP Gateway.
- **⏱️ Fencing-token leases** — one writer per path (I17), 90-minute TTL, zombie leases reaped automatically.
- **🧪 Sim-first delivery (I11)** — no code or config reaches production without green simulation evidence: chaos scenarios for node outage, payment-provider down, prompt injection, lease expiry, member removal, and more.
- **🗝️ Encrypted recovery escrow (§11.2)** — AES-256-CBC/PBKDF2 bundle with per-file SHA-256 manifest; drift is treated as failure, and no passphrase means *zero files written*.
- **🔄 Cold-restore drills** — a fresh-clone restore exercise scoring 1.0, runnable as a gate.
- **🛡️ 24/7 Self-Healing, Recon Intel & Executive README Governance (ADR-035)** — autonomous scar-harness observer, verified tech-intel harvesting (I16), GRAVITAS contract enforcement, and automated `README.md` drift/impact governance (`verify.py --readme`, `pre_commit.py`, and CI sync).

## Verified status

<!-- AUTO:STATUS:START -->
| Gate | Result |
|---|---|
| Unit tests (baseline floor) | **428 / 428** |
| `verify --all` (schemas, chain, events, agent cards, lints, readme) | **6 / 6 (GREEN)** |
| Sim scenarios × seeds 11, 27, 43 | **51 / 51 (Score 1.0)** |
| 72-Hour Autonomous Marathon | **10 / 10 seeds (Score 1.0, 0 interventions)** |
| Cold-restore drill | **1 / 1 (Score 1.0)** |
| Receipt chain | **34 receipts · `ok=true` (100% G5 coverage, head `T-0031`)** |

Current phase: **P1-agentic-core** · Active slice: **VS-12** · **32 ADRs** (through `ADR-035`) · **17 managed local services**.
<!-- AUTO:STATUS:END -->

## Autonomous OS services

Managed via `python3 scripts/dev.py status|start` from `configs/services.json`:

<!-- AUTO:SERVICES:START -->
| Service | Endpoint / Mode | Tier | Role |
|---|---|---|---|
| `agentmemory` | `:3111` | Critical | `agentmemory` service |
| `ccr` | `:3456` | Critical | Claude Code Router — multi-model gateway (API on 3456, Web UI on 3458) |
| `omniroute` | `:8080` | Standard | `omniroute` service |
| `langgraph` | `:8005` | Standard | LangGraph Multi-Agent MCP Server (SSE on 8005 or stdio) |
| `freellmapi` | `:3001` | Critical | `freellmapi` service |
| `headroom` | `:8787` | Standard | Headroom context compression proxy on port 8787 |
| `codeburn` | `:4790` | Standard | CodeBurn web dashboard on port 4790 |
| `graphify` | `process` (daemon) | Standard | Graphify auto-sync file watcher |
| `memory_sync` | `process` (daemon) | Standard | Continuous autonomous event log sync to AgentMemory |
| `kimi_k3` | `:8085` | Standard | Kimi K3 / Local LLM OpenAI-compatible server on port 8085 |
| `relevance_bridge` | `:8086` | Critical | Relevance AI OpenAI-compatible Bridge on port 8086 |
| `claude_mem` | `:37700` | Standard | Claude-Mem / Grok-Mem persistent memory worker on port 37700 |
| `gateway` | `:8000` | Standard | Marzneshin HTTP Gateway §5.3 (T3 Transport & Latency Cache) |
| `self_healer` | `process` (daemon) | Standard | ADR-035 24/7 Self-Healer & Scar-Harness Observer Daemon |
| `recon_loop` | `process` (daemon) | Standard | ADR-035 24/7 Verified Expert Tech-Intel Harvester Daemon (I16) |
| `autonomous_loop` | `process` (daemon) | Standard | ADR-035 Unified 24/7 Autonomous Self-Healing, Verified Recon & Telegram Digest Daemon |
| `sync_fabric` | `process` (daemon) | Standard | Marzneshin Sync Fabric v3 — Zero-Touch Bidirectional Git & README Auto-Sync Daemon |
<!-- AUTO:SERVICES:END -->

## Repository layout

<!-- AUTO:LAYOUT:START -->
```text
├── agents/     # Agent registry (JSON) and agent cards
├── adapters/   # Adapter base + runtime/external service contracts
├── analytics/  # JSON Schemas (`schemas/`): envelope, event, receipt, lease, state…
├── artifacts/  # Simulation evidence (closeout reports) & audit bundles
├── configs/    # Local service registry (`services.json`) & canary/runtime configs
├── decisions/  # ADRs (accepted architecture decisions), GAP reports, tradeoff register
├── docs/       # Architecture maps, runbooks, and governance documentation
├── gateway/    # Marzneshin HTTP Gateway (§5.3, T3 transport & latency cache)
├── hooks/      # Lifecycle hooks (session_start, pre_tool, pre_commit, stop, …)
├── receipts/   # Append-only task receipts, hash-chained (I15)
├── scripts/    # CLI entry points (thin wrappers) + `lib/` (stdlib-only core)
├── sim/        # Chaos world, actors, fakes, scenarios (YAML)
├── state/      # Derived state (`STATE.json`), event log, locks, kill switch
└── tests/      # unittest suite (stdlib-first, deterministic verification)
```
<!-- AUTO:LAYOUT:END -->

## Quickstart

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install pyyaml jsonschema        # strict validation only; core lib is stdlib-only

# Inspect or launch the unified local service ecosystem
python3 scripts/dev.py status
python3 scripts/dev.py start

# Run the token-frugal baseline health gate (tests + verify + sim)
python3 scripts/health.py

# Executive README governance: check drift, auto-sync managed sections, or audit impact
python3 scripts/readme_sync.py --check
python3 scripts/readme_sync.py --update
python3 scripts/readme_sync.py --impact --staged
```

Exit codes for `health.py`: `0` green · `1` failure or regression against `state/HEALTH-BASELINE.json` · `2` gate could not run (fail-closed).

## Working on this repo

Every session follows the nine-step FSP protocol (BUILD-SPEC §0):

`SYNC → GAP SCAN → CLAIM → PLAN → SIM → EXECUTE → VERIFY → EMIT → HANDOFF`

New session? **Read [`ONBOARDING.md`](ONBOARDING.md) first** — it is the complete cold-start protocol. The iron rules:

1. No config reaches users without QA.
2. No campaign without a hypothesis and a stop condition.
3. No session ends without a HANDOFF.
4. No secret enters the repo — not in code, events, receipts, or logs.
5. No decision without an owner, evidence, and a rollback.
6. "I don't know" equals "stop" — an unreadable safety control is engaged, not clear.

### Executive README Governance

Whenever repository changes land:
- **Deterministic sections** (`BADGES`, `STATUS`, `SERVICES`, `LAYOUT`) are auto-synced from repo SSoT via `python3 scripts/readme_sync.py --update` and gated by `scripts/verify.py --readme`, `hooks/pre_commit.py`, and `.github/workflows/readme-sync.yml`.
- **Strategic/architectural changes** (ADRs, specs, adapters, gateway, hooks, CLI, sim scenarios) are classified by `scripts/readme_sync.py --impact` into `NO_ACTION`, `AUTO_SYNC_ONLY`, `PARTIAL_EXECUTIVE_UPDATE`, or `FULL_EXECUTIVE_REFRESH`. When executive review confirms no narrative edit is needed, acknowledge via `[readme-reviewed]` in the commit message or `MARZ_README_REVIEWED=1`.

## Documentation

| Document | Purpose |
|---|---|
| [`ONBOARDING.md`](ONBOARDING.md) | Cold-start protocol — read first |
| [`BUILD-SPEC.md`](BUILD-SPEC.md) | Governing spec (§0 session protocol · §16 scenarios · §17 DoD) |
| [`CLAUDE.md`](CLAUDE.md) | Standing invariants (I1…I17) and daily commands |
| [`AGENTS.md`](AGENTS.md) | Autonomous dispatch matrix & local service operations |
| [`ROADMAP.md`](ROADMAP.md) | System Thinking Map & Architecture Diagram (نقشه تفکر سیستمی) |
| [`RECOVERY.md`](RECOVERY.md) | Disaster recovery & escrow bundle usage |
| [`decisions/ADR/`](decisions/ADR/) | Architecture Decision Records (accepted, not up for debate) |
| [`state/HANDOFF.md`](state/HANDOFF.md) | Last session state + exact next step |
| [`CONTEXT-PACK.md`](CONTEXT-PACK.md) | Compressed session snapshot (machine-generated) |

---

## فارسی

**سیستم‌عامل خودگردان مرزنشین** — چارچوب حاکمیت و عملیات برای عامل‌های هوش مصنوعی با طراحی fail-closed: kill switch پنج‌مسیره، زنجیرهٔ رسید رمزنگاری‌شده (I15)، state رویدادمحور، گذرگاه A2A با idempotency و fallback هیسترزیس، تحویل sim-first (I11)، خودترمیمی ۲۴/۷ و حاکمیت خودکار به‌روزرسانی `README.md` (`scripts/readme_sync.py`). راهنمای کامل شروع در [`ONBOARDING.md`](ONBOARDING.md) (فارسی) است.

---

<div align="center">
<sub>Private repository · All rights reserved · Receipts don't lie.</sub>
</div>

# CONVERGENCE MASTER PROMPT: MARZNESHIN AGENT OS — COMPLETE 0-TO-100 IMPLEMENTATION BLUEPRINT

**Target Environment:** Antigravity IDE (Native Agentic Execution Mode)
**Enforcement Mode:** STRICT DETERMINISTIC EXECUTION (`strict-compliance.md` + `gravitas-invariants.md`)

---

## 0. CRITICAL IMMUTABILITY & GOVERNANCE INVARIANTS
1. **Master Prompts Immutability Guard:** NEVER modify, overwrite, or reformat `MASTER_PROMPT.md` (1082 lines) or `.agents/master_prompt.md` (1075 lines). Both are locked by the repository's Two-Key Pre-Commit Gate. Read them as canonical references alongside this `CONVERGENCE_PROMPT.md` and `PRD.md`.
2. **Two-Key Pre-Commit Gate (7/7 Checks):** Every completed sprint must maintain 7/7 passing checks on the repository gate:
   - `STATE.json exists and valid`
   - `Kill switch == running`
   - `npm test passes` (Exit code 0)
   - `npm run build passes` (Exit code 0)
   - `No orphaned leases`
   - `HANDOFF.md exists with required sections`
   - `Master prompts immutability guard`
3. **Mandatory Rules (`.agents/rules/`):** Operate strictly under `argon-deep-reasoning.md`, `gravitas-invariants.md`, `marzneshin-code-invariants.md`, `laya-typed-decisions.md`, `prefix-caching.md`, `karpathy-guidelines.md`, `strict-compliance.md`, and `superpowers.md`.

---

## STAGE 1: PRE-FLIGHT DIAGNOSTICS & GRAVITAS SESSION INITIALIZATION
1. Run workspace health and Gravitas diagnostics:
   - `python .agents/plugins/gravitas-antigravity/skills/gravitas/scripts/doctor.py`
   - `python .agents/plugins/gravitas-antigravity/skills/gravitas/scripts/detect_project.py`
   - `python .agents/plugins/gravitas-antigravity/scripts/init_session.py`
2. Initialize MemWal and CK checkpoint hooks:
   - `node .agents/plugins/memwal/scripts/on_session_start.mjs`
   - `node .agents/skills/ck/hooks/session-start.mjs`
3. Inspect `SESSION_FAILURES.md` and `.agents/plugins/gravitas-antigravity/skills/gravitas/SESSION_FAILURES.md` to prevent historical regressions.

---

## STAGE 2: TEST SUITE & CONFIGURATION RECONCILIATION ACROSS CONVERGED BRANCHES
1. Diagnose and fix the failing test in `npm test` (specifically around line 333 involving `hookType: "prompt_submit"` and `plugin/scripts/*.mjs` synchronization).
2. Run `npm run build` and `npm test` until 100% of test suites pass with Exit Code 0.
3. Audit `.mcp.json`, `.env.example`, `.codex/config.toml`, `.agents/plugins.json`, `.agents/hooks.json`, and `.agents/mcp_config.json`. Execute `.agents/skills/config-gc/SKILL.md` to remove duplicate or orphaned entries while staying within the 20,000-token customization budget.

---

## STAGE 3: CORE ENGINE 1 — AGENTMEMORY STORAGE, HYBRID SEARCH & ADBC (`memory-architect`)
1. Audit and verify the SQLite + WAL persistence layer, FTS5 BM25 + dense vector hybrid search (`__mocks__/@huggingface/transformers.ts`), and content-hash deduplication (`content-hash-cache-pattern`).
2. Verify all 17 operational memory skills (`remember`, `recall`, `recap`, `forget`, `lesson`, `handoff`, `session-history`, `commit-context`, `commit-history`, `memory-discipline`, `project-status`, `standup`, `onboarding`, `explain`, `retro`, `review`, `debug`).
3. Verify `.kilo/skills/adbc/` and `.agents/skills/clickhouse-io/SKILL.md` analytical profiles.

---

## STAGE 4: CORE ENGINE 2 — REST API & CLI IMPLEMENTATION (`api-endpoint-builder`)
1. Verify all REST endpoints defined in `.agents/skills/agentmemory-rest-api/REFERENCE.md` (CRUD, `/memories/search`, `/sessions`, `/handoffs`, `/lessons`, `/checkpoints`, `/health`, `/metrics`) with strict schema validation (`laya-typed-decisions.md`).
2. Verify all CLI subcommands (`remember`, `recall`, `recap`, `forget`, `lesson`, `handoff`, `status`, `serve`, `mcp`, `doctor`).

---

## STAGE 5: CORE ENGINE 3 — MCP SERVER & AGENTROUTER UNIFIED MESH (`mcp-tool-builder`)
1. Validate all AgentMemory MCP tools in `.agents/skills/agentmemory-mcp-tools/REFERENCE.md`.
2. Wire `.mcp.json` and `.agents/mcp_config.json` with `.agents/skills/claudex-route/SKILL.md` and `.agents/plugins/gravitas-antigravity/skills/gravitas/references/model-routing.md` for 3-Tier routing (Tier-1 Deep Reasoning, Tier-2 Core SWE, Tier-3 FreeLLM Pool) with prefix caching enabled.

---

## STAGE 6: CORE ENGINE 4 — UNIFIED LIFECYCLE HOOK PIPELINE (`hook-specialist`)
Reconcile `plugin/scripts/*.mjs`, `.agents/hooks.json`, `.agents/plugins/gravitas-antigravity/hooks.json`, `.agents/plugins/memwal/hooks/hooks.json`, `.agents/plugins/hookify/hooks/hooks.json`, and `.agents/plugins/security-guidance/hooks/hooks.json` across all lifecycle events:
- `SessionStart`: `init_session.py` -> `on_session_start.mjs` -> `session-start.mjs`
- `UserPromptSubmit`: `prompt-submit.mjs` -> `on_user_prompt.mjs` -> `userpromptsubmit.py`
- `PreToolUse`: `pre_tool.py` -> `security_reminder_hook.py` -> `pretooluse.py`
- `PostToolUse`: `post_tool.py` -> `on_post_tool.mjs` -> `observe.sh` -> `posttooluse.py`
- `Stop`: `stop_gate.py` -> `stop-hook.sh` -> `stop.py`

---

## STAGE 7: MULTI-TIER AGENT ORCHESTRATION & SUBAGENT PROTOCOLS
Validate `.agents/skills/unified-orchestration-hub/SKILL.md`, `.agents/skills/marzneshin-orchestration/`, `.agents/skills/multi-agent-orchestration/`, and `.agents/plugins/gravitas-antigravity/agents/` (`impact-auditor.md`, `investigator.md`, `verifier.md`) alongside `gan-planner.md` -> `argon-critic.md` -> `gan-evaluator.md`.

---

## STAGE 8: AUTONOMOUS LOOPS, CONTINUOUS LEARNING V2 & CK CHECKPOINTING
1. Verify `.agents/skills/continuous-learning-v2/` by running `python -m unittest .agents/skills/continuous-learning-v2/scripts/test_parse_instinct.py` and testing `instinct-cli.py`.
2. Verify `.agents/skills/claudex-loop/scripts/runner.py` and `.agents/plugins/ralph-loop/scripts/setup-ralph-loop.sh`.
3. Verify `.agents/skills/ck/commands/` (`init.mjs`, `save.mjs`, `resume.mjs`, `list.mjs`, `info.mjs`, `migrate.mjs`, `forget.mjs`).

---

## STAGE 9: SECURITY AUDIT, ADVERSARIAL CRITIQUE & FULL TEST SUITE
1. Run `npm run build` and `npm test` and confirm 100% pass rate.
2. Run `.agents/plugins/claude-security/workflows/scan.js` and `python .agents/plugins/claude-security/scripts/secret.py`.
3. Perform hostile code review using `.agents/agents/argon-critic.md` and `.agents/agents/silent-failure-hunter.md`.

---

## STAGE 10: GRAVITAS STOP-GATE, EVIDENCE LEDGER & FINAL HANDOFF
1. Run `python .agents/plugins/gravitas-antigravity/scripts/impact_graph.py`, `repro_runner.py`, and `validator_runner.py`.
2. Record all verification outputs via `python .agents/plugins/gravitas-antigravity/scripts/ledger_add.py` and `gravitas_evidence.py`.
3. Execute `python .agents/plugins/gravitas-antigravity/scripts/gravitas_verify.py` and `python .agents/plugins/gravitas-antigravity/scripts/stop_gate.py`.
4. Update `HANDOFF.md`, `STATE.json`, and `CHANGELOG.md` (without touching `MASTER_PROMPT.md` or `.agents/master_prompt.md`), save a final checkpoint via `node .agents/skills/ck/commands/save.mjs`, and verify 7/7 checks pass on git commit.
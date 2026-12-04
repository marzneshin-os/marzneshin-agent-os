# Comprehensive Product Requirements Document (PRD): Marzneshin Agent OS

## 1. Executive Vision & Scope
**Marzneshin Agent OS** is an enterprise-grade, cybernetic, multi-agent operating system and persistent cognitive memory engine engineered for **Antigravity IDE**, **Gemini Native**, **Claude Code**, **Cursor**, **Codex**, and **Kilo**.
This release unifies all 5 repository branches (`ddd5cac9149e5160eff07ca56e4a7f89c9e921c0`, `agentic-core`, `feat/agentrouter-unified-mesh`, and the two `dependabot` branches) into a single, zero-regression production architecture while strictly preserving the repository's **Two-Key Pre-Commit Gate** and **Master Prompts Immutability Guard** (`MASTER_PROMPT.md` at 1082 lines and `.agents/master_prompt.md` at 1075 lines).

## 2. Core Architectural Pillars & Functional Requirements

### Pillar 1: Unified Multi-Tier Orchestration
* **FR-1.1 (Three-Tier Orchestration):** Unify `.agents/skills/unified-orchestration-hub/`, `.agents/skills/marzneshin-orchestration/`, and `.agents/skills/multi-agent-orchestration/`:
  * **Marzneshin Domain Squad:** `orchestrator.md`, `config-engineer.md`, `infra-sre.md`, `analytics-engineer.md`, `security-compliance.md`, `adversarial-reviewer.md`, `handoff-guardian.md`, `qa-gate.md`.
  * **Core Engineering Squad:** `api-endpoint-builder`, `mcp-tool-builder`, `memory-architect`, `hook-specialist`, `consistency-guardian`, `test-engineer`, `documentation-writer`.
  * **Specialist ECC Fleet (`.agents/agents/`):** 80+ domain reviewers and resolvers including `argon-critic.md`, `chief-of-staff.md`, `deep-coder.md`, `deep-investigator.md`, `gan-planner.md`, `gan-generator.md`, `gan-evaluator.md`, `silent-failure-hunter.md`, and `spec-miner.md`.
* **FR-1.2 (Superpowers & Native IDE Tooling):** Full integration of `.agents/plugins/superpowers/` utilizing native tool bindings (`antigravity-tools.md`, `gemini-tools.md`, `subagent-driven-development`, `dispatching-parallel-agents`, `using-git-worktrees`).

### Pillar 2: AgentRouter Unified Mesh & Context Optimization
* **FR-2.1 (Unified Mesh Routing):** Incorporate `feat/agentrouter-unified-mesh` configurations (`.mcp.json`, `.env.example`) with `.agents/skills/claudex-route/` and `.agents/plugins/gravitas-antigravity/skills/gravitas/references/model-routing.md`.
* **FR-2.2 (Dynamic Model Tiering & FreeLLM Pool):** Route high-stakes architecture and critique to Tier-1 reasoning models (`Claude Opus` / `Argon 4 High` / `Gemini Pro` under `argon-deep-reasoning.md`), while offloading routine exploration via `freellm-pool.md` and `aws-bedrock-credits.md`.
* **FR-2.3 (Prefix Caching & Context Budget):** Enforce `.agents/rules/prefix-caching.md`, `content-hash-cache-pattern`, and `context-budget` so active customizations stay under the 20,000-token threshold.

### Pillar 3: Gravitas-Antigravity Evidence & Verification Engine
* **FR-3.1 (Deterministic Lifecycle Gates):** Wire `.agents/plugins/gravitas-antigravity/scripts/` into the active execution lifecycle:
  * **Session Initialization:** `init_session.py`, `resume_session.py`, `session_context.py`, `detect_project.py`, `doctor.py`.
  * **Tool Interception:** `pre_tool.py` and `post_tool.py` / `post_invocation.py`.
  * **Evidence & Impact Tracking:** `evidence_chain.py`, `gravitas_evidence.py`, `ledger_add.py`, `impact_graph.py`.
  * **Completion Gate:** `stop_gate.py`, `gravitas_verify.py`, `validator_runner.py`, and `repro_runner.py`.
* **FR-3.2 (Anti-Rationalization & Adversarial Critique):** Enforce `anti-rationalization.md` and `adversarial-critique.md` reviewed by `argon-critic.md`.

### Pillar 4: Persistent Cognitive Memory (`AgentMemory`, `MemWal`, `CK`, `ADBC`)
* **FR-4.1 (Hybrid Memory Engine):** Maintain the TypeScript/Node.js core memory engine (`agentmemory-architecture`, `agentmemory-mcp-tools`, `agentmemory-rest-api`, `agentmemory-hooks`, `agentmemory-config`) with local embeddings (`__mocks__/@huggingface/transformers.ts`).
* **FR-4.2 (Cognitive Operations):** Support `remember`, `recall`, `recap`, `forget`, `lesson`, `handoff`, `session-history`, `commit-context`, `commit-history`, and `memory-discipline`.
* **FR-4.3 (Checkpointing & WAL):** Integrate `.agents/skills/ck/commands/` (`save.mjs`, `resume.mjs`, `migrate.mjs`, `info.mjs`, `list.mjs`, `forget.mjs`) and `.agents/plugins/memwal/`.
* **FR-4.4 (ADBC Connectivity):** Support `.kilo/skills/adbc/` across DuckDB, PostgreSQL, SQLite, MySQL, ClickHouse (`clickhouse-io`), and Snowflake.

### Pillar 5: Autonomous Loops & Continuous Learning v2
* **FR-5.1 (Self-Evolving Instincts):** Integrate `.agents/skills/continuous-learning-v2/` (`observe.sh`, `observer-loop.sh`, `instinct-cli.py`, `test_parse_instinct.py`).
* **FR-5.2 (Bounded Autonomous Execution):** Support `claudex-loop` (`runner.py`), `ralph-loop`, and `canary-watch` circuit breakers.

## 3. Non-Functional Requirements & Release Gates
* **NFR-1 (Two-Key Pre-Commit Gate 7/7 Pass):** Every commit must pass all 7 checks in the Autonomous Two-Key Pre-Commit Gate (`STATE.json`, `Kill switch == running`, `npm test`, `npm run build`, `No orphaned leases`, `HANDOFF.md`, and `Master prompts immutability guard`).
* **NFR-2 (Security & SARIF Auditing):** Zero leaked secrets (`secret.py`) and clean vulnerability scans via `.agents/plugins/claude-security/`.
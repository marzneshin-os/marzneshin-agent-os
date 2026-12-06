# نقشه تفکر جامع سیستمی (Systems Thinking Map) — خودترمیمی و خودبهبودی ۲۴/۷ (`ADR-035`)

> **چارچوب تحلیلی:** System Dynamics (Forrester / Donella Meadows) + قراردادهای اجرایی `BUILD-SPEC.md` v2.0 (`I1`–`I18`) + پشته بومی **Google/Gemini** (معادل مهندسی OpenAI Dots)
> **مرز سیستم (System Boundary):** منابع دانش متخصصان بیرونی (`Trust.UNTRUSTED`) ⇄ لایه قرنطینه و گراف اعتماد `I16` ⇄ هسته حلقه بسته محلی (`autonomous_daemon.py`) ⇄ شبیه‌ساز `sim/` و گیت دوکلیدی ⇄ کلود ۲۴/۷ (`GitHub Actions SSoT` + `Vertex AI / Google ADK`) ⇄ تایید یک‌کلیکی موبایل/دسکتاپ (`Remote Control PWA` / `GitHub PR`)

---

## ۱) موجودی‌ها و جریان‌ها (Stock & Flow Model)

در تفکر سیستمی، پایداری یک زیرساخت خودبهبودشونده به توازن میان **نرخ ورود دانش/تغییر** و **ظرفیت راستی‌آزمایی و مهار ریسک** وابسته است:

| موجودی (Stock) | نرخ ورود (Inflow) | نرخ خروج (Outflow) | مکانیزم تنظیمی (Regulator) |
|---|---|---|---|
| **$S_{\text{intel}}$ دانش تاییدشده بیرونی** | جمع‌آوری ۴-کاناله (`GitHub`, `arXiv`, `RSS`, `Gemini Search Grounding`) | ضدتکرار SHA-256 و فیلتر امتیاز `Score < 0.75` | `intel_trust.py` (`AgentShield` + `I16` + گراف اعتماد) |
| **$S_{\text{scars}}$ زخم‌ها و غرایز داخلی** | خطاهای `watchdog.json`، `task.crashed`، نقض `AgentShield` | تبدیل به تست رگرسیون دائمی در `tests/` و `sim/` | `self_healer.py` + `InstinctStore` (`catalog.json`) |
| **$S_{\text{evo}}$ پیشنهادهای `L1` آماده ادغام** | `plan_proposals_from_digest()` برای `Score ≥ 0.75` | تایید/رد پین‌شده با `sha256` (`approve` / `reject`) | سقف سخت بودجه (\$5/روز، ۳ PR/روز، \$2/PR) + `I16` |
| **$S_{\text{code}}$ کد و زیرساخت تولیدی (`main`)** | فقط PRهایی که ۶ گیت تحویل را سبز رد کنند | Rollback فوری در صورت رگرسیون یا افت SLO | `sim/` (۵۷ سناریو) + `health.py` + Two-Key + `I7` |
| **$S_{\text{budget}}$ بودجه و سهمیه مدل** | بازنشانی روزانه سقف (\$5/روز + استخر رایگان `FreeLLMAPI`) | مصرف لایه غربالگری و کدنویسی ایزوله | توقف خودکار در ۸۰٪ (`K5`) + جداسازی `Quota Plane` |

---

## ۲) حلقه‌های علیّتی (Causal Loop Diagrams — `R1`, `R2`, `B1`, `B2`)

رفتار کل سیستم توسط **دو حلقه تقویت‌کننده (Reinforcing)** برای رشد و تاب‌آوری و **دو حلقه تعادل‌بخش (Balancing)** برای تضمین «صفر Side-Effect روی `main`» کنترل می‌شود:

```mermaid
flowchart TD
    subgraph R1["R1: Reinforcing Verified Self-Improvement Loop"]
        A["Verified Experts: GitHub, arXiv, RSS, Gemini Grounding"] --> B["Tier-1 Quarantine (I6 Redact + AgentShield + I16 Untrusted)"]
        B --> C["Deterministic Dedup & Relevance Scoring ($0)"]
        C -->|"Score >= 0.75"| D["Isolated Worktree Sandbox + api_worker / agy -p"]
        D --> E["6-Gate Gauntlet: sim/ + health + verify + Two-Key + Rollback"]
        E -->|"1-Click L1 Owner Merge"| F["Stronger Marzneshin Infrastructure"]
        F -->|"Better Telemetry & Domain Signals"| A
    end

    subgraph R2["R2: Reinforcing Scar-Driven Resilience Loop"]
        G["Watchdog Open-Circuit / Crash / Security Finding"] --> H["self_healer.observe_failures() -> InstinctStore"]
        H --> I["generate_scar() -> Permanent Unittest + sim/ Scenario"]
        I --> J["Higher Regression Floor (HEALTH-BASELINE.json)"]
        J -->|"Prevents Recurrence"| G
    end

    subgraph B1["B1: Balancing Safety, Taint & Fail-Closed Barrier"]
        K["Untrusted External Content or Prompt Injection"] --> L["policy.evaluate() Hard Cap L1 + AgentShield Block"]
        L --> M["recon.tainted_blocked Event + Zero Prod Mutation"]
        N["Killswitch K1-K5 / Deadman Switch (>72h / >14d)"] --> O["Immediate Fail-Closed Halt (>L4 Blocked)"]
    end

    subgraph B2["B2: Balancing Cost & Quota Plane Guardrail"]
        P["24/7 Automation Load"] --> Q["Daily Spend & PR Counter (evolution_ledger.json)"]
        Q -->|">= 80% of $5/day or 3 PRs/day"| R["Auto-Throttle + Fallback to FreeLLMAPI / Kimi K3"]
        R -->|"Protects IDE Quota & Budget"| P
    end
```

---

## ۳) توپولوژی سه‌لایه ۲۴/۷ بومی Google/Gemini + جداسازی سهمیه (Quota Planes)

```mermaid
flowchart TD
    subgraph L1["Layer 1: Local Always-On Control Plane (WSL + Antigravity 2.0)"]
        AD["scripts/autonomous_cli.py watch (Closed-Loop Engine)"]
        WD["scripts/watchdog.py (30s Circuit Breaker Supervisor)"]
        MCP["scripts/mcp_evolution.py (Stdlib JSON-RPC MCP Server)"]
        WT["Isolated Git Worktree + EVOL_RUNNER=api_worker / agy -p"]
        AD --> WT
        WD --> AD
        MCP --> AD
    end

    subgraph L2["Layer 2: Cloud SSoT & Free 24/7 Cron (GitHub Actions — I1)"]
        GH1["recon-intel.yml (Every 6h — Verified Digest)"]
        GH2["sim-nightly.yml (Daily — 5-Seed Sim + K1-K5 Drill)"]
        GH3["security.yml (PR + Nightly — AgentShield Strict)"]
        GH4["experiment.yml (Every 30m — SRM & Healer Observe)"]
        GH5["heartbeat.yml (Every 15m — Killswitch, Reaper, Compact)"]
    end

    subgraph L3["Layer 3: Enterprise Cloud & Remote Control (Google Native)"]
        GEM["Gemini API + Google Search Grounding (Tier-2 Cited Intel)"]
        VDK["adapters/vertex_adk.py (Vertex AI Agent Engine, ServiceTier.DEFERRED)"]
        PWA["Antigravity Remote Control PWA (Pinned sha256 L1 Approve/Reject)"]
        OOB["scripts/lib/oob_notifier.py (Redacted Telegram / Moxt / Slack)"]
    end

    subgraph QP["D35.7: 3-Plane Quota Multiplication & Anti-Drift Anchor"]
        QP1["Plane 1: gemini_app (Research & Architecture, $0 API/IDE)"]
        QP2["Plane 2: ai_studio (Logic & Base Code, Large Context)"]
        QP3["Plane 3: local_exec (Worktree + health/verify/sim, default api_worker)"]
        QCR["Cross-Plane Review Gate (implementer_plane != reviewer_plane & context_hash)"]
        QP1 --> QP2 --> QP3 --> QCR
    end

    L1 <-->|"GitHub SSoT (I1)"| L2
    L1 <-->|"Failover: FreeLLMAPI :3001 / Kimi K3 :8085"| L3
    L1 <-->|"Anti-Drift Anchor (.context.md + sha256)"| QP
    L2 -->|"Redacted Alerts & Digests"| OOB
    L1 -->|"Mobile Brief (.mobile.md + pin_hash)"| PWA
```

---

## ۴) ماشین حالت حلقه بسته (`autonomous_daemon.py`) و ماتریس حالت‌های شکست

```mermaid
stateDiagram-v2
    [*] --> Preflight: "Cycle Trigger (Cron / Watch / MCP)"
    Preflight --> HaltedFailClosed: "Killswitch Engaged/Unknown OR Deadman READ_ONLY"
    Preflight --> SelfHeal: "Safety Controls Fresh & Running"
    SelfHeal --> ReconHarvest: "Scars & Instincts Recorded (L2/L3)"
    ReconHarvest --> Quarantine: "GitHub / arXiv / RSS / Gemini Grounding"
    Quarantine --> BlockedTaint: "AgentShield CRITICAL/HIGH or I16 Injection"
    BlockedTaint --> TelemetryPersist: "Emit recon.tainted_blocked"
    Quarantine --> EvolutionPlan: "Clean Items Wrapped as Trust.UNTRUSTED"
    EvolutionPlan --> BudgetThrottled: "Spend >= 80% ($4/$5) OR PRs >= 3/day OR Deadman HOLD_L1"
    EvolutionPlan --> ReadyForL1Approval: "Score >= 0.75 & Policy == L1 REQUIRE_APPROVAL"
    BudgetThrottled --> TelemetryPersist
    ReadyForL1Approval --> TelemetryPersist: "Persist Proposal + Mobile Brief + OOB Notify"
    TelemetryPersist --> [*]
    HaltedFailClosed --> [*]
```

### ماتریس مهار حالت‌های شکست (Zero Side-Effect Failure Matrix)

| سناریوی شکست / حمله | حسگر تشخیص | واکنش قطعی سیستم (Fail-Closed) | اینواریانت محافظ |
|---|---|---|---|
| **تزریق پرامپت در پست X یا ریپو** | `intel_trust.quarantine_external_item()` + `AgentShield` | مسدودسازی کامل، ثبت `recon.tainted_blocked`، عدم ورود به Digest و Proposal | `I16` |
| **تلاش برای Merge خودکار منبع بیرونی** | `policy.evaluate()` با `Trust.UNTRUSTED` | سقف اجباری `L1` (`REQUIRE_APPROVAL`)؛ بدون امضای مالک هرگز به `main` نمی‌رود | `I16`, `I10` |
| **جهش هزینه یا لوپ بی‌نهایت PR** | `evolution_loop.check_budget_allowance()` | توقف سخت در ۸۰٪ سقف \$5/روز یا ۳ PR/روز یا \$2/PR | `CLAUDE.md §9` |
| **قطع شبکه یا خواندن‌ناپذیر شدن Killswitch** | `killswitch.check()` + freshness > 15m | وضعیت `UNKNOWN` = توقف فوری تمام عملیات `> L4` | `I12` |
| **غیبت طولانی مالک (>72h / >14d)** | `deadman.compute_level()` | >72h: تعلیق `L1` (`hold_l1`)؛ >14d: حالت `read_only` | `BUILD-SPEC §11.2` |
| **رگرسیون تست یا خرابی `sim/`** | `health.py` + `verify.py --all` + `HEALTH-BASELINE.json` | رد قطعی گیت تحویل؛ Worktree دور ریخته می‌شود و `main` دست‌نخورده می‌ماند | `I11`, `I7` |
| **تایید خودکار توسط همان ایجنت نویسنده** | `evaluate_delivery_gates()` (`author != reviewer`) | رد قطعی نقض تفکیک وظایف (Separation of Duties) | Two-Key (`I13`) |

---

## ۵) نقاط اهرمی دانلا مدوز (Donella Meadows Leverage Points)

1. **قوانین غیرقابل‌دورزدن سیستم (Level 5):** `verify.py --all` (۷ گیت)، `policy.py` (`Trust.UNTRUSTED -> L1`) و هوک‌های `GRAVITAS` مانع از ورود کد ناامن به `main` می‌شوند.
2. **جریان اطلاعات شفاف (Level 6):** هر چرخه یک Snapshot قطعی در `state/intel/autonomous_cycle_latest.json`، رسید زنجیره‌ای SHA-256 (`I15`) و کارت موبایل پین‌شده (`pin_hash`) تولید می‌کند.
3. **حلقه‌های تعادل‌بخش سخت‌افزاری/قطعی (Level 8):** Circuit Breaker در `watchdog.py`، سقف روزانه در `evolution_ledger.json` و کلید توقف ۵-مسیره (`K1`–`K5`).
4. **حلقه‌های تقویت‌کننده کنترل‌شده (Level 7):** Scar-Driven Self-Harness هر خطای واقعی را به یک تست دائمی تبدیل می‌کند؛ بنابراین هر خطا زیرساخت را برای همیشه قوی‌تر می‌کند.

---

## ۶) راهنمای عملیاتی ۲۴/۷ (Production Operator Runbook)

```bash
# ۱) اجرای یک چرخه کامل حلقه بسته (خودترمیمی + رصد + برنامه‌ریزی L1) به‌صورت Dry-Run
python3 scripts/autonomous_cli.py cycle --dry-run --json

# ۲) مشاهده وضعیت یکپارچه کل سیستم (Healer + Recon + Evolution Budget + Killswitch + ADK)
python3 scripts/autonomous_cli.py status

# ۳) اجرای ۲۴/۷ دیمون‌های پس‌زمینه (WSL + Watchdog)
python3 scripts/dev.py start --only self_healer recon_loop

# ۴) تایید یا رد پین‌شده یک پیشنهاد L1 (دسکتاپ یا موبایل PWA) و لنگر ۳-صفحه‌ای (D35.7)
python3 scripts/evolution_cli.py mobile-brief --all
python3 scripts/evolution_cli.py tri-plane-handoff --all
python3 scripts/evolution_cli.py quota-planes --json
python3 scripts/evolution_cli.py approve <proposal_id> --by human:owner --pin <sha256>

# ۵) تست زنده سرور MCP یکپارچه (برای Antigravity IDE / Claude Code)
python3 scripts/mcp_evolution.py
```

**متغیرهای محیطی اختیاری (فقط در `.env` یا GitHub Secrets — هرگز در کد):**
- `GEMINI_API_KEY`: فعال‌سازی جستجوی زنده با استناد **Gemini Search Grounding**.
- `GITHUB_TOKEN`: افزایش سقف نرخ API گیت‌هاب برای رصد Releaseها.
- `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID` یا `MARZ_OOB_WEBHOOK_URL`: فعال‌سازی اعلان فوری خارج از باند (`O4`).
- `GOOGLE_CLOUD_PROJECT` + `VERTEX_AGENT_ENGINE_ID`: فعال‌سازی لایه کلود **Vertex AI Agent Engine / Google ADK**.

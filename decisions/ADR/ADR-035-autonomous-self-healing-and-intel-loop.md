# ADR-035: سیستم خودترمیمی و خودبهبودی ۲۴/۷ با گراف اعتماد متخصصان و پشته بومی Google/Gemini

- **Status:** Accepted
- **Date:** 2026-12-05
- **Authors:** antigravity-neon-architect, Owner (`/grill-me` 7-step design contract)
- **Supersedes / Extends:** `BUILD-SPEC.md §8, §10.2, §15.2, §16` · `ADR-021` · `ADR-032` · `ADR-033` · `ADR-034`
- **Tradeoff Register:** `T25`, `T26`

---

## ۱) مسئله و هدف (Context & Objective)

زیرساخت `marzneshin-agent-os` پیش‌تر دارای ناظر سرویس محلی (`scripts/watchdog.py`)، گیت‌های تایید (`verify.py`, `health.py`, `sim/` 51 سناریو) و حاکمیت fail-closed (`I1`–`I18`) بود، اما فاقد دو حلقه حیاتی ۲۴/۷ بود:

1. **موتور رصد دانش متخصصان بیرونی (`Tier 1 Recon`):** پایش خودکار منابع فنی معتبر (GitHub Releases/Repos، مقالات arXiv/HuggingFace، وبلاگ‌های مهندسی RSS/Atom و X/Twitter) با **احراز اعتبار قابل راستی‌آزمایی** و قرنطینه کامل در برابر Prompt Injection (`I16`).
2. **موتور خودترمیمی کدی و خودارتقایی ۲۴/۷ (معادل مهندسی OpenAI Dots روی پشته Google/Gemini):** تبدیل خودکار خطاهای داخلی (Scar-Driven Self-Harness) و یافته‌های بیرونی امتیازبالا به پچ‌های ایزوله‌شده در Git Worktree، عبور از گیت کامل `sim/` + `health.py` + `AgentShield` + بازبین دوکلیدی خصمانه (`adversarial-reviewer`) و تحویل PR آماده Merge یک‌کلیکی با Rollback آزموده‌شده و **صفر Side-Effect روی شاخه اصلی (`main`)**.

---

## ۲) تصمیم‌های معماری مصوب (`/grill-me` قرارداد ۷-مرحله‌ای)

### D35.1 — مرز خودمختاری و تضمین صفر Side-Effect (`I11`, `I16`)
- **منابع بیرونی (External Intel):** تمامی محتوای دریافتی از وب، X، GitHub و مقالات ذاتاً `Trust.UNTRUSTED` برچسب‌گذاری شده، با `lib.redact` پالایش، توسط `AgentShield` اسکن و با `policy.wrap_untrusted()` قرنطینه می‌شوند. سقف اختیار برای هر تغییر کدی مشتق از منبع بیرونی `L1` (PR آماده Merge یک‌کلیکی توسط مالک) است — هم‌راستا با الگوی **Read-by-Default + Auto-Review** در OpenAI Dots و قانون `I16`.
- **خودترمیمی داخلی (`L2/L3`):** بازیابی سرویس‌ها (`watchdog.py`)، پروب زنده MCPHub، پاکسازی leaseهای زامبی، ثبت غرایز در `InstinctStore` و تولید تست رگرسیون/سناریوی `sim/` (Scar) به‌صورت خودکار انجام می‌شود.

### D35.2 — گراف اعتماد دو-لایه متخصصان (Hybrid Trust Graph)
- **لایه ۱ (Seed Registry نسخه‌دار):** فایل `configs/intel_experts.json` با اعتبارسنجی شِمای رسمی Draft 2020-12 (`analytics/schemas/intel-experts.schema.json`) شامل متخصصان و سازمان‌های تراز اول با لینک قابل راستی‌آزمایی به GitHub، وبلاگ رسمی/ORCID و سال‌های فعالیت.
- **لایه ۲ (Dynamic Multi-Signal Promotion):** منابع جدید کشف‌شده فقط در صورت کسب امتیاز اعتماد چندسیگنالی (سابقه GitHub، سازمان تاییدشده، ارجاع علمی/مقاله، عدم وجود سیگنال Injection) به وضعیت `verified` ارتقا می‌یابند.

### D35.3 — توپولوژی سه‌لایه ۲۴/۷ بومی Google/Gemini + GitHub SSoT
1. **لایه محلی (Antigravity 2.0 Native):** اجرای زمان‌بندی‌شده محلی با Headless CLI (`agy -p`)، `/schedule`، سرویس‌های `services.json` (`self_healer` و `recon_loop`) و ایزوله‌سازی کامل کدنویسی در Git Worktree (`worktree_cli.py`).
2. **لایه کلود رایگان و SSoT (`I1`):** ورک‌فلوهای زمان‌بندی‌شده GitHub Actions شامل `recon-intel.yml`، `sim-nightly.yml`، `security.yml` و `experiment.yml`.
3. **لایه کلود سازمانی آماده فعال‌سازی (Google ADK / Vertex AI Agent Engine):** آداپتور استاندارد `adapters/vertex_adk.py` با پشتیبانی `ServiceTier.DEFERRED`، `ScheduledAgentTrigger`، `OnlineMonitor` و حالت `MARZ_WORLD=sim|prod`.

### D35.4 — مسیریابی سه‌طبقه هزینه و سقف سخت بودجه (`CLAUDE.md §9`)
- **Tier 1 ($0 — Deterministic):** جمع‌آوری API/RSS، ضدتکرار SHA-256/BM25، احراز اعتماد، اسکن `AgentShield`، `verify.py` و `sim.py`.
- **Tier 2 (Low-Cost / Free Failover):** رصد و امتیازدهی با **Gemini Flash + Google Search Grounding** و Failover خودکار به `FreeLLMAPI (:3001)` و `Kimi K3 (:8085)`.
- **Tier 3 (Frontier + Two-Key):** فقط برای پیشنهادهای با `score >= 0.75`؛ سقف سخت **\$5.00/روز**، **حداکثر ۳ PR در روز** و **\$2.00 به ازای هر PR**؛ توقف خودکار در ۸۰٪ بودجه (`K5`).

### D35.5 — تحویل SSoT و اعلان خارج از باند (`O4`)
- تحویل پایه: GitHub PR (با گواهی تست و Rollback) + خلاصه روزانه در `state/intel/digests/`.
- اعلان فوری اختیاری: `scripts/lib/oob_notifier.py` با پشتیبانی Telegram / Moxt / Slack Webhook از طریق متغیر محیطی و ردکت اجباری (`lib/redact.py`).

---

## ۳) نقشه پیاده‌سازی و قابلیت بازگشت (Rollback Plan — `I7`)

| فاز | ماژول‌های کلیدی | روش Rollback آزموده‌شده |
|---|---|---|
| فاز ۱ | `scripts/lib/self_healer.py`, `scripts/self_healer_cli.py`, `scripts/mcphub_cli.py`, `tests/test_gateway.py` (T-0032), `.github/workflows/{sim-nightly,security,experiment}.yml` | `git revert` کامیت فاز ۱ + غیرفعال‌سازی ورک‌فلوها؛ صفر تغییر در اسکیمای eventهای موجود |
| فاز ۲ | `agents/cards/recon.yaml`, `configs/intel_experts.json`, `analytics/schemas/intel-experts.schema.json`, `scripts/lib/intel_{trust,harvester}.py`, `scripts/recon_cli.py`, `.github/workflows/recon-intel.yml` | حذف/غیرفعال‌سازی `recon-intel.yml` و `recon` از `services.json`؛ هیچ نوشتنی روی `main` بدون تایید `L1` ندارد |
| فاز ۳ | `scripts/lib/evolution_loop.py`, `scripts/evolution_cli.py`, `adapters/vertex_adk.py`, `scripts/lib/oob_notifier.py`, `sim/scenarios/{self_healer_scar,recon_untrusted_intel}.yaml` | غیرفعال‌سازی `evolution_loop` یا فعال‌سازی `state/KILL` (K1) که فوری همه عملیات >L4 را متوقف می‌کند |

---

## ۴) معیارهای پذیرش (Verification Gate)
1. عبور کامل `python3 scripts/verify.py --all` (۶/۶ گیت شامل `--lint-imports` stdlib-only، `--lint-clock` ساعت مجازی، `--agent-cards` و `--schemas`).
2. عبور کامل `python3 scripts/health.py` شامل تست‌های واحد (ایزوله بدون آلودگی `state/KILL`) و تمام سناریوهای `sim/` از جمله سناریوهای جدید `self_healer_scar` و `recon_untrusted_intel`.
3. تایید عملی `rollback.tested=true` در محیط شبیه‌سازی (`MARZ_WORLD=sim`).

---

## ۵) الحاقیه `D35.6` — جداسازی سهمیه مدل (Package A) و یکپارچه‌سازی Antigravity 2.0 Remote Control PWA

### الف) جداسازی کامل سهمیه مدل (Zero Antigravity IDE Quota Burn)
- **مدل تحلیلگر/جستجوگر (`RECON_GEMINI_MODEL`):** در `scripts/lib/intel_harvester.py` اولویت مدل روی `RECON_GEMINI_MODEL` (روی کلید مستقل `GEMINI_API_KEY`، کاملاً جدا از سهمیه OAuth اپلیکیشن Antigravity IDE) قرار گرفت.
- **پل رسمی Gemini App Desktop:** دستور `python3 scripts/recon_cli.py export-brief` برای موارد امتیازبالا فایل مارک‌داون قرنطینه‌شده (`<<UNTRUSTED_DATA`) در `state/intel/briefs/` تولید می‌کند تا بدون نقض ToS و بدون مصرف سهمیه API یا IDE، در **Gemini App Desktop (Gemini 4 Neon)** تحلیل شوند.
- **جداسازی Runner خودارتقایی (`EVOLUTION_RUNNER`):** پیش‌فرض در `scripts/lib/evolution_loop.py` روی `api_worker` (استفاده از `freellm-coding` / `RECON_GEMINI_MODEL`) تنظیم شد (`ccr` و `vertex_adk` و `agy` اختیاری) و پورت `omniroute` در `configs/router.json` با `services.json` (`127.0.0.1:8080`) هم‌تراز گردید.

### ب) یکپارچه‌سازی Google Antigravity 2.0 Remote Control PWA (مرجع: `8QGW7ePYepE`)
1. **کارت تاییدیه موبایل‌پسند (`mobile-brief`):** دستور `python3 scripts/evolution_cli.py mobile-brief --all` برای هر پیشنهاد `L1` یک Artifact خوانا (`state/intel/proposals/{id}.mobile.md`) با **پین رمزنگاری‌شده `sha256`**، چک‌لیست ۶-گیت، و دستور Rollback تولید می‌کند تا روی گوشی (PWA `antigravity.google.com`) بررسی شود.
2. **تایید/رد پین‌شده (`approve` / `reject`):** دستورات `evolution_cli.py approve/reject` با بررسی fail-closed کلید توقف (`K1-K5`) و تطابق دقیق `pin_hash` رویداد `approval.granted` یا `decision.declined` ثبت می‌کنند.
3. **چک‌لیست راه‌اندازی ایمن (`evolution_cli.py remote-control-check`):**
   - فعال‌سازی در دسکتاپ: `Settings -> Application -> Enable Remote Control` (یا `agy --remote-control`).
   - نصب PWA روی موبایل: باز کردن `https://antigravity.google.com` ← `Add to Home Screen` ← فعال‌سازی Push Notifications.
   - **قانون ایمنی (`I12`/`I16`):** سطح مجوز Remote Control باید همواره روی **`Default / Request Review`** باشد و هرگز روی `Turbo / Always Proceed` قرار نگیرد.

---

## ۶) الحاقیه `D35.7` — الگوی ۳-صفحه‌ای جداسازی سهمیه، لنگر کانتکست ضد-انحراف و Cross-Plane Review (مرجع بیرونی `Trust.UNTRUSTED`: `@DjowDj0w`)

### الف) جداسازی کامل ۳ صفحه سهمیه (`scripts/lib/quota_planes.py`)
1. **صفحه ۱ (`gemini_app`):** پژوهش، طوفان فکری و طراحی معماری با سهمیه مستقل اپلیکیشن Gemini (`$0` هزینه API و صفر مصرف سهمیه Antigravity IDE).
2. **صفحه ۲ (`ai_studio`):** پالایش منطق و تولید پایه کد با پنجره کانتکست بزرگ Google AI Studio / Gemini API.
3. **صفحه ۳ (`local_exec`):** ویرایش جراحی‌شده در Git Worktree ایزوله، اجرای تست‌های `health.py` / `verify.py --all` / `sim/` و رفع باگ. پیش‌فرض `EVOLUTION_RUNNER` همچنان روی `api_worker` (`freellm-coding` / `:3001`) باقی می‌ماند تا **سهمیه Antigravity IDE مصرف نشود** (`antigravity`/`agy` فقط به‌صورت opt-in صریح).

### ب) لنگر کانتکست ضد-انحراف (Anti-Drift Shared Context Anchor)
- تابع `build_tri_plane_handoff(proposal_id)` (قابل اجرا با `python3 scripts/evolution_cli.py tri-plane-handoff` و ابزار MCP `tri_plane_handoff`) یک فایل لنگر اتمیک در `state/intel/handoffs/{proposal_id}.context.md` با `Git HEAD`، هش پیشوند ثابت `CONTEXT-PACK.md` و `context_hash` قطعی (`sha256:...`) می‌سازد.
- تمامی فیلدهای متنی از `lib.redact` عبور کرده (`I6`) و بدنه پیشنهاد بیرونی با `policy.wrap_untrusted()` قرنطینه می‌شود (`I16`؛ سقف اختیار همچنان `L1`).

### ج) بازبینی متقاطع بین صفحه‌ها (Cross-Plane Adversarial Review)
- تابع `evaluate_cross_plane_review()` و پارامترهای اختیاری سازگار با عقب `implementer_plane`/`reviewer_plane` در `evaluate_delivery_gates()` تضمین می‌کنند که:
  1. صفحه پیاده‌ساز و صفحه بازبین هر دو معتبر و **متمایز** باشند (`implementer_plane != reviewer_plane`).
  2. `context_hash` پیش و پس از انتقال بین صفحه‌ها دقیقاً برابر باشد (صفر Context Drift).
  3. تاییدیه بازبین صادر شده باشد؛ در غیر این صورت گیت تحویل به‌صورت **Fail-Closed (`I12`)** رد می‌شود.

### د) طرح بازگشت آزموده‌شده (Tested Rollback — `I7`)
- **روش Rollback:** حذف/غیرفعال‌سازی `scripts/lib/quota_planes.py` و بازگردانی تغییرات سازگار با عقب در `evolution_loop.py`، `autonomous_daemon.py`، `evolution_cli.py` و `mcp_evolution.py` با `git revert`؛ صفر تغییر شکست‌زا در اسکیمای eventها یا قراردادهای موجود.
- **شواهد آزمون (`rollback.tested=true`):** آزموده‌شده در `tests/test_adr035_autonomous_loop.py` (محیط ایزوله `MARZNESHIN_OPS_ROOT` + `VirtualClock`) و سناریوی `sim/scenarios/tri_plane_quota_handoff.yaml` (`I11`).

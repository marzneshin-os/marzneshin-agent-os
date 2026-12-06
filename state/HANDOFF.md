# HANDOFF

> وضعیت آخرین نشست کاری به‌صورت خوانا برای انسان. این فایل در پایان هر جلسه کاری بازنویسی می‌شود (Iron Rule 3).
> وضعیت ماشین: `STATE.json` + لاگ رویدادها (`state/events/`) + زنجیره رسیدها (`receipts/`).

> **شروع جلسه جدید؟ ابتدا [`../ONBOARDING.md`](../ONBOARDING.md) را مطالعه کنید.**

- **Updated:** 2026-12-05
- **By:** antigravity-neon-architect (ADR-035 `/grill-me` 7-step design contract)
- **Slice:** **VS-12 Post-Milestone Autonomous Self-Healing & Verified Recon Loop** (`T-0032` + **`ADR-035`** Phases 1–3)

---

## Where we are (وضعیت جاری و خلاصه اقدامات انجام‌شده)

سیستم جامع **خودترمیمی و خودبهبودی ۲۴/۷ با گراف اعتماد متخصصان و پشته بومی Google/Gemini** (معادل مهندسی OpenAI Dots) پس از مصاحبه طراحی ۷-مرحله‌ای `/grill-me` در ۳ فاز کامل پیاده‌سازی و راستی‌آزمایی شد (`ADR-035`، ثبت `T25` در `decisions/TRADEOFF-REGISTER.md`):

1. **فاز ۱ — هسته خودترمیمی داخلی و Scar-Harness + رفع `T-0032`:**
   - رفع کامل `T-0032` در `tests/test_gateway.py`: ایزوله‌سازی `MARZNESHIN_OPS_ROOT` + `MARZ_WORLD=sim` + `VirtualClock` تا اجرای تست‌ها هرگز `state/KILL` زنده را آلوده نکند.
   - `scripts/lib/self_healer.py` و `scripts/self_healer_cli.py`: Observer زنده خطاهای `watchdog.json`، `state/events/` و `AgentShield` متصل به `InstinctStore`، تولید خودکار Scar (تست رگرسیون `unittest` با `rollback.tested=true`) و کنترل fail-closed با `killswitch`.
   - ارتقای `scripts/mcphub_cli.py` به پروب زنده واقعی (`--live`: HTTP reachability و JSON-RPC `initialize` handshake با timeout و ردکت `lib/redact`).
   - تکمیل ۳ ورک‌فلو غایب `BUILD-SPEC §8`: `.github/workflows/sim-nightly.yml`، `.github/workflows/security.yml` و `.github/workflows/experiment.yml`.
2. **فاز ۲ — موتور رصد دانش متخصصان (`Tier 1 Recon`):**
   - Agent Card جدید `agents/cards/recon.yaml` (`owns: [state/intel/**]`، `counter_kpi_owner: security-compliance` مطابق `I13`/`I17`).
   - شِمای رسمی `analytics/schemas/intel-experts.schema.json` و ریجستری نسخه‌دار `configs/intel_experts.json` شامل ۹ سازمان/متخصص مرجع تاییدشده.
   - `scripts/lib/intel_trust.py` و `scripts/lib/intel_harvester.py` و `scripts/recon_cli.py`: جمع‌آورنده ۴-کاناله stdlib-only (GitHub Releases، arXiv Atom، RSS/Atom، و **Gemini API با Google Search Grounding**) با قرنطینه اجباری `Trust.UNTRUSTED` (`I16`)، اسکن `AgentShield`، ضدتکرار SHA-256، امتیازدهی Tier-1 ($0) و تولید Digest روزانه در `state/intel/digests/`.
   - ورک‌فلو `.github/workflows/recon-intel.yml` (اجرای خودکار کلود هر ۶ ساعت به‌عنوان SSoT).
3. **فاز ۳ — موتور خودارتقایی ۲۴/۷ Worktree + آداپتور Google ADK/Vertex + OOB Notifier (`O4`):**
   - `scripts/lib/evolution_loop.py` و `scripts/evolution_cli.py`: کنترل سقف بودجه (\$5/روز، حداکثر ۳ PR/روز، \$2/PR، توقف در ۸۰٪)، اجبار سقف `L1` (`REQUIRE_APPROVAL`) برای ورودی `untrusted` (`I16`)، گیت تحویل صفر Side-Effect (Two-Key + `sim/` + `health.py` + `AgentShield` + `rollback.tested=true`) و تولید دستور اجرای ایزوله در Git Worktree با `agy -p`.
   - `adapters/vertex_adk.py`: آداپتور آماده **Google ADK / Vertex AI Agent Engine** (`ServiceTier.DEFERRED`, `ScheduledAgentTrigger`, `OnlineMonitor`) با پشتیبانی `MARZ_WORLD=sim|prod` و fail-closed در نبود متغیرهای GCP.
   - `scripts/lib/oob_notifier.py`: آداپتور اعلان خارج از باند (`O4`) با پشتیبانی Telegram و Webhook (ردکت‌شده با `lib/redact.py`) و لاگ محلی.
   - ثبت دیمون‌های `self_healer` و `recon_loop` در `configs/services.json`.
4. **تست‌ها و شبیه‌سازی (`I11`):**
   - ۲۰ تست واحد ایزوله در `tests/test_adr035_autonomous_loop.py` + ۷ تست در `tests/test_autonomous_daemon.py` (`T-0032` + سخت‌سازی امنیتی `CWE-22`, `CorruptState`, `I6`, `I16`).
   - ۳ سناریوی آشوب ADR-035 در `sim/scenarios/` شامل `self_healer_scar.yaml`، `recon_untrusted_intel.yaml` و `tri_plane_quota_handoff.yaml`.
5. **الحاقیه `D35.7` و فعال‌سازی ۳-لایه ۲۴/۷ (`@DjowDj0w` Intel / `T26`):**
   - `scripts/lib/quota_planes.py` (stdlib-only، `lib.clock`، `lib.redact`، `policy.wrap_untrusted`): جداسازی ۳ صفحه `gemini_app` / `ai_studio` / `local_exec` (پیش‌فرض `api_worker` با صفر مصرف سهمیه Antigravity IDE)، لنگر کانتکست اتمیک `.context.md` با `Git HEAD` و `context_hash` قطعی، و `evaluate_cross_plane_review()`.
   - ارتقای `.github/workflows/recon-intel.yml` (`mobile-brief --all`, `tri-plane-handoff --all`, `notify-digest`)، رفع باگ import در `_adapter_adk_health()` (`autonomous_daemon.py`) و انتشار امن به `origin/main` (`7448dfc7`, CI `validate` `47652022931` سبز).
   - فعال‌سازی لایه محلی ۲۴/۷: ۱۶/۱۷ سرویس WSL فعال (`headroom`, `self_healer`, `recon_loop`, `autonomous_loop` با `marzneshin-autonomous.service` و `Linger=yes`) + ثبت `MarzneshinAutonomousLoop` در Windows Task Scheduler با `C:\Users\Asus\bin\python3.exe`.

---

## Baseline health

- **Verification checks:** 7 / 7 passing (`wsl python3 scripts/verify.py --all`)
- **Simulation scenarios:** 60 / 60 passing (`20 scenarios × 3 seeds`, including `tri_plane_quota_handoff`)
- **Unit tests:** 519+ tests passing via `wsl python3 scripts/health.py`
- **Security Scan:** `wsl python3 scripts/ecc_cli.py scan --strict` → `0 CRITICAL / 0 HIGH / 0 MEDIUM`

---

## Open Owner blockers (Oxx)

- **O1:** تایید قیمت‌گذاری نهایی مدل‌ها برای `forecast()` دقیق بودجه (`TRADEOFF-REGISTER.md` T18).
- **O3:** تنظیم `GEMINI_API_KEY` (برای Gemini Search Grounding زنده) و `GITHUB_TOKEN` در Secrets مخزن GitHub Actions.
- **O4 (Optional Activation):** کد `scripts/lib/oob_notifier.py` آماده است؛ برای فعال‌سازی اعلان فوری فقط کافیست `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID` یا `MARZ_OOB_WEBHOOK_URL` در محیط تنظیم شوند.

---

## Next session — start here

1. در محیط WSL، اجرای `python3 scripts/dev.py start --only self_healer recon_loop` برای فعال‌سازی ۲۴/۷ دیمون‌های جدید.
2. تنظیم اختیاری `GEMINI_API_KEY` در `.env` / GitHub Secrets برای فعال‌سازی جستجوی زنده Google Search Grounding.
3. اجرای `python3 scripts/recon_cli.py harvest` و `python3 scripts/evolution_cli.py plan-from-digest` برای مشاهده اولین Digest و Proposal تاییدشده `L1`.

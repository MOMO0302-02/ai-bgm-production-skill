# 🎵 ai-bgm-production-skill

Provider-agnostic e-commerce short-form **BGM sourcing, anti-repeat scheduling & stratified audio QA** skill.

**English** | [简体中文](README_CN.md)

![Version](https://img.shields.io/badge/version-v0.1.1--beta-orange)
![Stage](https://img.shields.io/badge/stage-Beta-yellow)
![Evals](https://img.shields.io/badge/evals-7%20scenarios%20%7C%2024%20triggers-brightgreen)
![SKILL.md](https://img.shields.io/badge/SKILL.md-45%20lines-informational)
![Dependencies](https://img.shields.io/badge/deps-Python%20stdlib%20core-blue)

---

A standalone, provider-agnostic skill repository dedicated to **short-form e-commerce background music curation, licensing guardrails, multi-account anti-repeat allocation, hook alignment, vocal-aware ducking, and 3-stage audio QA**. The distributable skill lives in [skill/ai-bgm-production/](skill/ai-bgm-production/) for use with Magpie, Antigravity, Claude Code, Codex, Cursor, and OpenCode.

> **Beta Status (`v0.1.1-beta`)**: Pre-GA public Beta. Release history is recorded in [CHANGELOG.md](CHANGELOG.md).

## Four-Way Skill Boundary

| Deliverable / Task | Owner Skill |
| :--- | :--- |
| BGM sourcing, 3-tier catalog audit, rights gating, anti-repeat cooldown ledger, hook detection, vocal ducking, stratified audio QA | **`ai-bgm-production`** |
| Visual video storyboarding, keyframes (`K01..Kn`), silent dynamic PDP (`silent_pdp`), pure ASMR/Foley-only clips, music-free VO/caption edits | `ai-video-production` |
| Standalone static product image packs (main photos, PDP galleries, carousels, posters) | `ai-image-production` |
| Private API crawlers, internal portals, account sync hooks, internal warehouses | Your private ops skill |

Shared cross-skill policies (market holiday cutoffs, legal disclosures, video packaging and post-cut V2A ordering) are referenced cleanly by skill name and section pointer — never duplicated.

## Core Capabilities (`v0.1.1-beta`)

- **Blind-Slimmed Docs (`-51.9%`) & Clean Script Comments (`v0.1.1-beta`)**: Trimmed core Markdown (`40,724 B -> 19,574 B`, `SKILL.md` `45L / 2,501C`) verified via 18-trial cross-model blind benchmark with zero regression and `-27.3%` token savings; removed `62` non-exempt inline comments from `scripts/bgm_kit.py` (`docs/ADR_SCRIPTS.md`, `docs/COMMENT_CLEANUP_TODOS.md`, **23/23** strict tests passing).

- **3-Tier Sourcing & Rights Gating** ([trending-sourcing-and-licensing.md](skill/ai-bgm-production/references/trending-sourcing-and-licensing.md)): Separates popularity from commercial rights across Tier 1 live trending (single `168h` freshness window from tz-aware `collected_at`; cache reads never refresh freshness), Tier 2 owned commercial instrumentals, and Tier 3 audited royalty-free / `CC0-1.0` backup pools (preserving exact per-track `license_name`). Allows `organic_direct_mix` for `organic_trending` with mandatory risk metadata, `clean_mix_path`, and unreserved advisory `standby_commercial_track_id`, while hard-blocking `organic_trending` and `license_unknown` from `spark_ads` / `paid_ads`.
- **Multi-Market Curation & Seasonal Quarantine** ([genre-mood-and-localization.md](skill/ai-bgm-production/references/genre-mood-and-localization.md)): Regional tempo/genre guidance across North America, UK/ANZ, Western Europe, LATAM/Brazil, Southeast Asia, East Asia, and MENA; explicit track `role` taxonomy (`bgm_instrumental`, `bgm_with_vocals`, `ambient_bed`, `sfx_bed`, `hero_hook` — never inferred from filename digits); default holiday exclusion (`is_holiday=true`); and provider-agnostic AI instrumental briefs with upfront paid approval.
- **Anti-Repeat Cooldown, Lifecycle & Atomic Concurrency** ([anti-repeat-and-cooldown.md](skill/ai-bgm-production/references/anti-repeat-and-cooldown.md)): Triple identity dedup (`track_id`, `sha256`, `reuse_family_id`), canonical account ID normalization, permanent same-account no-repeat, strict `336h` (14-day) cross-account cooldown, seedable `random.Random(seed)` weighted dispersion, `reserved -> committed -> published | released` lifecycle (no blind 72h auto-expiry of committed/published records), fail-closed `os.link` locking on Windows `OpenProcess` permission errors, and all-or-nothing `allocate-batch` rollback with `request_id` idempotency.
- **Hook Detection, Vocal Ducking & 3-Stage Stratified QA** ([chorus-cut-ducking-and-qa.md](skill/ai-bgm-production/references/chorus-cut-ducking-and-qa.md)): RMS energy + onset-contrast candidate `hook_start_sec` + `confidence` (`high|medium|low`), strict `OFFSET_OUT_OF_RANGE` bounds checking (zero silent `0.0s` fallback or unrequested looping), vocal-track ducking (`-8 to -10 dB` + `300Hz–3kHz` EQ) vs instrumental (`-5.5 to -6.0 dB` at `20ms` RMS `0.65 / 0.14`), and distinct Raw-Asset, Final-Mix WAV, and Post-AAC MP4 QA (`[-16, -14] LUFS`, `<= -2.0 dBTP`, `mono_fold_loss_db`, per-channel RMS, stereo mono-copy guard, locked analysis SR, and dedicated `45ms` short-beep detection).
- **Zero-Mandatory-Dep CLI & Contracts** ([scripts/bgm_kit.py](skill/ai-bgm-production/scripts/bgm_kit.py) · [catalog-and-ledger-schemas.md](skill/ai-bgm-production/references/catalog-and-ledger-schemas.md)): Python stdlib core with optional lazy PyAV/NumPy and FFmpeg fallback (`env | audit-catalog | pick | allocate-batch | detect-hook | mix-check | scaffold`).

## Repository Layout

```text
ai-bgm-production-skill/
├── skill/ai-bgm-production/             # Sole distributable package (9 files)
│   ├── SKILL.md                         # 45-line lean router & hard guardrails
│   ├── references/                      # 5 on-demand domain playbooks
│   ├── scripts/bgm_kit.py               # env | audit-catalog | pick | allocate-batch | detect-hook | mix-check | scaffold
│   └── assets/templates/                # bgm_catalog.template.json & bgm_allocation.template.json
├── evals/
│   ├── evals.json                       # 7 end-to-end BGM & audio QA scenarios
│   └── trigger_suite.json               # 24 sanitized 4-way array-route cases
├── tools/                               # Validator, strict synthetic test suite, release builder
├── .github/workflows/release.yml        # Automated GitHub Release workflow
├── CHANGELOG.md                         # Bilingual English + 简体中文 changelog
└── README.md / README_CN.md
```

## Quick Verification & Build

```powershell
python -B -X utf8 tools/validate_skill.py
python -B -X utf8 tools/test_bgm_skill.py --strict
python -B -X utf8 tools/build_release.py --version 0.1.1-beta
```

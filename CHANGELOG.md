# Changelog

All notable changes to `ai-bgm-production-skill` are documented in this file.

> **Public Beta (`v0.x-beta`)**: Pre-1.0 releases use the `v0.x-beta` series (`1.0.0` is reserved for GA).

## [0.1.1-beta] - 2026-12-24
### English
- **Empirical Blind-Benchmarked Slimming (`-51.9%` core Markdown)**: Trimmed Class 1/2 code-restating prose across `SKILL.md` and `references/` (`40,724 B -> 19,574 B`, `SKILL.md` `45L / 2,501C`) verified via 18-trial cross-model blind benchmark with zero quality regression and `-27.3%` input token savings.
- **Comment Pruning**: Removed `62` non-exempt inline comments from `scripts/bgm_kit.py` (`62 -> 0`, `-67` lines, AST-identical), migrating design decisions to [docs/ADR_SCRIPTS.md](docs/ADR_SCRIPTS.md) and workaround TODOs to [docs/COMMENT_CLEANUP_TODOS.md](docs/COMMENT_CLEANUP_TODOS.md).
- **Verification**: `tools/validate_skill.py --check-overlap` `0 errors`, `tools/test_bgm_skill.py --strict` **23/23 passed (double-build deterministic)**.

### 简体中文
- **盲测实证瘦身（核心 Markdown `-51.9%`）**：移除 `SKILL.md` 与 `references/` 中复述代码的赘述（`40,724 B → 19,574 B`，`SKILL.md` `45L / 2,501C`），经 18 次隔离盲测与跨模型盲评验证零质量退化且输入 token 省 `27.3%`。
- **脚本注释清理**：清理 `scripts/bgm_kit.py` 中 `62` 条非豁免注释（`62 → 0`，`-67` 行，AST 完全一致），关键决策与待办分别迁至 [docs/ADR_SCRIPTS.md](docs/ADR_SCRIPTS.md) 与 [docs/COMMENT_CLEANUP_TODOS.md](docs/COMMENT_CLEANUP_TODOS.md)。
- **验证结果**：`tools/validate_skill.py --check-overlap` **`0 errors`**，`tools/test_bgm_skill.py --strict` **`23/23` 全过（双构建确定性一致）**。

## [0.1.0-beta] - 2026-12-22
### English
- **Initial Standalone Release (`ai-bgm-production`)**:
  - Added lean `skill/ai-bgm-production/SKILL.md` (`<=80L / <=4,000C`, `metadata.version: 0.1.0-beta`, `metadata.stage: beta`) with explicit 4-way routing boundaries excluding `silent_pdp`, pure ASMR/Foley-only clips, music-free voiceover edits, static product image suites (`ai-image-production`), visual video generation (`ai-video-production`), and private ops tooling.
  - Added 5 concise on-demand playbooks under `skill/ai-bgm-production/references/`:
    - [trending-sourcing-and-licensing.md](skill/ai-bgm-production/references/trending-sourcing-and-licensing.md): 3-tier sourcing pyramid, single `168h` freshness window from tz-aware `collected_at`, `organic_direct_mix` metadata rules vs `spark_ads`/`paid_ads` hard blocks, and 5-step compliant paid-ads re-mix workflow.
    - [genre-mood-and-localization.md](skill/ai-bgm-production/references/genre-mood-and-localization.md): multi-market genre/BPM curation, explicit track `role` taxonomy (never inferred from filename digits), seasonal/holiday quarantine, and provider-agnostic AI instrumental briefs with upfront paid approval.
    - [anti-repeat-and-cooldown.md](skill/ai-bgm-production/references/anti-repeat-and-cooldown.md): triple identity dedup (`track_id`, `sha256`, `reuse_family_id`), canonical account ID normalization, permanent same-account no-repeat, strict `336h` cross-account cooldown, seedable `random.Random(seed)` dispersion, `reserved -> committed -> published | released` lifecycle, fail-closed `os.link` locking on Windows permission errors, and atomic `allocate-batch` rollback + `request_id` idempotency.
    - [chorus-cut-ducking-and-qa.md](skill/ai-bgm-production/references/chorus-cut-ducking-and-qa.md): RMS energy + onset-contrast hook candidate detection (`high|medium|low` confidence), strict `OFFSET_OUT_OF_RANGE` bounds checking, vocal-aware ducking (`-8 to -10 dB` + `300Hz–3kHz` EQ vs `-5.5 to -6.0 dB` at `20ms` RMS `0.65 / 0.14`), and 3-stage stratified QA (Raw-Asset, Final-Mix WAV, and Post-AAC MP4 re-verification including `mono_fold_loss_db`, per-channel RMS, stereo mono-copy guard, locked analysis SR, and dedicated `45ms` short-beep detection).
    - [catalog-and-ledger-schemas.md](skill/ai-bgm-production/references/catalog-and-ledger-schemas.md): JSON contracts, `scripts/bgm_kit.py` CLI commands, and standardized error codes.
  - Added synthetic templates (`bgm_catalog.template.json`, `bgm_allocation.template.json`), zero-mandatory-dep `scripts/bgm_kit.py`, 7-scenario `evals/evals.json`, 24-case 4-way array-route `evals/trigger_suite.json`, plus `tools/` validator, strict test suite, and deterministic release builder.

### 简体中文
- **首个独立 Beta 版本（`ai-bgm-production`）**：
  - 建立精简主控 [skill/ai-bgm-production/SKILL.md](skill/ai-bgm-production/SKILL.md)（严格 `<=80` 行 / `<=4,000` 字符，`metadata.version: 0.1.0-beta`、`metadata.stage: beta`），明确四方路由边界，精准排除 `silent_pdp`、纯 ASMR/纯拟音、无乐口播、纯静图套图（`ai-image-production`）、纯视觉视频制作（`ai-video-production`）与私域运维工具。
  - 新增 5 份按需加载专业参考卡：
    - [trending-sourcing-and-licensing.md](skill/ai-bgm-production/references/trending-sourcing-and-licensing.md)：三级曲源路由、基于带时区 `collected_at` 的单一 `168h` 保鲜窗、`organic_direct_mix` 风控留痕 vs `spark_ads`/`paid_ads` 硬阻断，以及 5 步合规转投重混流程。
    - [genre-mood-and-localization.md](skill/ai-bgm-production/references/genre-mood-and-localization.md)：多市场曲风情绪匹配、显式 `role` 角色声明（禁按文件名数字推测）、节日曲隔离与供应商无关 AI 纯器乐付费审批简报。
    - [anti-repeat-and-cooldown.md](skill/ai-bgm-production/references/anti-repeat-and-cooldown.md)：三重音频去重（`track_id`/`sha256`/`reuse_family_id`）、账号 ID 规范化、同号永久禁重、跨号 `336h` 冷却、`random.Random(seed)` 可复现离散、`reserved -> committed -> published | released` 生命周期、Windows 权限异常 Fail-Closed `os.link` 原子锁及单锁事务 `allocate-batch` 全回滚与 `request_id` 幂等。
    - [chorus-cut-ducking-and-qa.md](skill/ai-bgm-production/references/chorus-cut-ducking-and-qa.md)：能量曲线 + 起始对比度候选副歌定位（`high|medium|low` 置信度）、`OFFSET_OUT_OF_RANGE` 越界拦截、带人声 vs 纯器乐分级闪避与人声口袋 EQ、以及“原曲入库 / 母带终混 / AAC MP4 封装后复验”三段分层 QA（含 `mono_fold_loss_db`、分声道 RMS、单声道拷贝、锁定分析采样率与 `45ms` 短蜂鸣检测）。
    - [catalog-and-ledger-schemas.md](skill/ai-bgm-production/references/catalog-and-ledger-schemas.md)：标准目录/台账 JSON 契约、`scripts/bgm_kit.py` 子命令与错误码速查。
  - 配套交付合成数据模板（`bgm_catalog.template.json`、`bgm_allocation.template.json`）、零强制依赖 `scripts/bgm_kit.py`、7 场景 `evals/evals.json`、24 题四向数组路由 `evals/trigger_suite.json` 及 `tools/` 校验、严测与确定性打包工具链。

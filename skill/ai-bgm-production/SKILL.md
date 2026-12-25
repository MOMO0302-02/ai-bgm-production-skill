---
name: ai-bgm-production
description: >-
  Provider-agnostic e-commerce short-form BGM sourcing, licensing, anti-repeat
  allocation, hook detection, vocal ducking, and stratified audio QA covering
  3-tier music catalogs (live trending, owned commercial instrumentals, audited
  royalty-free/CC0), organic direct-mix risk tagging vs paid/Spark Ads hard
  blocks, per-account no-repeat and 14-day cross-account cooldowns, seasonal
  quarantine, and EBU R128 mastering. Do NOT use for silent dynamic PDP videos
  (silent_pdp), pure ASMR or Foley/SFX-only clips, voiceover-only edits without
  music, standalone static product image suites (use ai-image-production),
  visual video storyboarding/keyframing/motion generation (use
  ai-video-production), or private ops crawlers, portals, and internal
  warehouses (use your private ops skill).
metadata:
  version: 0.1.1-beta
  stage: beta
---

# Universal AI E-Commerce BGM Production System (Beta)

> **边界与裁决**：`用户本轮要求 > 项目规约 > 私域运维技能 > 本通用默认`。仅处理含配乐内容的选曲、版权分级、防撞调度、副歌切点、闪避混音与音频 QA；`silent_pdp`、纯 ASMR/拟音、无乐口播及视觉剪辑归 **`ai-video-production`**；纯静图归 **`ai-image-production`**。

## 一、按需加载参考卡

| 需求场景 | 参考文件 |
| :--- | :--- |
| 三级曲库路由、`168h` 保鲜窗、自然流直混风控与投流硬阻断 | [references/trending-sourcing-and-licensing.md](./references/trending-sourcing-and-licensing.md) |
| 多市场曲风情绪、显式 `role` 分类、AI 纯器乐简报与节日曲隔离 | [references/genre-mood-and-localization.md](./references/genre-mood-and-localization.md) |
| 同号永久禁重、跨号 `336h` 冷却、可复现抽样、生命周期与并发锁 | [references/anti-repeat-and-cooldown.md](./references/anti-repeat-and-cooldown.md) |
| 副歌候选检测、分级闪避、Room Tone 与三段分层音频 QA | [references/chorus-cut-ducking-and-qa.md](./references/chorus-cut-ducking-and-qa.md) |
| 目录/台账语义契约与错误码处置 | [references/catalog-and-ledger-schemas.md](./references/catalog-and-ledger-schemas.md) |

**模板与工具**：[bgm_catalog.template.json](./assets/templates/bgm_catalog.template.json) · [bgm_allocation.template.json](./assets/templates/bgm_allocation.template.json) · [scripts/bgm_kit.py](./scripts/bgm_kit.py)

## 二、跨技能短指针

- **市场截单与法定披露**：见 `ai-video-production` `references/localization-cn-and-global.md` §§一/二。
- **视频封装、音画同步与终剪后 V2A 顺序**：见 `ai-video-production` `references/qa-and-postprod.md` §§一/三。

## 三、核心判断底线

1. **热度≠商用权**：自然流直混 `organic_trending` 必落风控元数据与 `clean_mix_path`；`spark_ads`/`paid_ads` 硬拦热曲与未知授权，转投须走完整 5 步重混（无“秒换”）。
2. **零硬编码与冷却隔离**：禁写死曲名或静默越界回退；守同号永久禁重、跨号 `336h` 冷却、节日曲与负相高损轨隔离，及显式 `role` 声明。
3. **付费先批 + 分层听检**：付费生曲/购曲先获预算批准，密钥与签名链接零落盘；原曲、母带 WAV 与编码后 MP4 分段验测，低置信切点、纯音与短蜂鸣须人工听检。

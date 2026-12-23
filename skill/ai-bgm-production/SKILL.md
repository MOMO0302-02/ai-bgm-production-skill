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
  version: 0.1.0-beta
  stage: beta
---

# Universal AI E-Commerce BGM Production System (Beta)

一套**供应商无关**的电商短视频配乐选曲、版权分级、防撞调度、副歌卡点、闪避混音与分层声学 QA 手册，专注解决热歌合规、多账号撞曲、相位抵消与响度返工。

> **路由边界与冲突裁决**：`用户本轮要求 > 项目规约 > 私域运维技能 > 本通用默认`。仅处理**含配乐内容的选曲、授权判定、防撞台账、起点定位、人声闪避与音频 QA**；静音商详（`silent_pdp`）、纯 ASMR/拟音、无乐口播及视觉分镜/首帧/字幕归 **`ai-video-production`**；纯静态商品图归 **`ai-image-production`**；有声带货成片实行 **`ai-video-production` + `ai-bgm-production`** 协同。

## 一、按需加载参考卡

| 需求场景 | 参考文件 |
| :--- | :--- |
| 三级曲库路由、`168h` 保鲜窗、自然流直混风险标注与投流硬阻断 | [references/trending-sourcing-and-licensing.md](./references/trending-sourcing-and-licensing.md) |
| 多市场曲风情绪、显式 `role` 分类、AI 纯器乐简报与节日曲隔离 | [references/genre-mood-and-localization.md](./references/genre-mood-and-localization.md) |
| 同号永久禁重、跨号 `336h` 冷却、可复现离散抽样、台账生命周期与原子锁 | [references/anti-repeat-and-cooldown.md](./references/anti-repeat-and-cooldown.md) |
| 能量曲线副歌候选检测、人声/器乐分级闪避、Room Tone 与三段分层音频 QA | [references/chorus-cut-ducking-and-qa.md](./references/chorus-cut-ducking-and-qa.md) |
| 目录/台账 JSON 契约、`bgm_kit.py` 子命令与标准错误码 | [references/catalog-and-ledger-schemas.md](./references/catalog-and-ledger-schemas.md) |

**模板与工具**：[bgm_catalog.template.json](./assets/templates/bgm_catalog.template.json) · [bgm_allocation.template.json](./assets/templates/bgm_allocation.template.json) · [scripts/bgm_kit.py](./scripts/bgm_kit.py)（`env | audit-catalog | pick | allocate-batch | detect-hook | mix-check | scaffold`）

## 二、跨技能短指针（只引用，不拷贝）

- **市场节点截单与法定披露**：见 `ai-video-production` 的 `references/localization-cn-and-global.md` §§一/二。
- **视频整片封装、音画同步与先剪后配 V2A 顺序**：见 `ai-video-production` 的 `references/qa-and-postprod.md` §§一/三。

## 三、5 条配乐硬底线 & 3 步执行流

1. **版权分离 + 投流硬闸**：热度不等于商用权；`organic_direct_mix` 允许直混 `organic_trending` 但须落盘 `license_class`、`mute_risk_level`、`spark_ads_eligible: false`、`clean_mix_path` 及可选未占位备选商用 ID；`spark_ads`/`paid_ads` 硬拦 `organic_trending` 与 `license_unknown`（转投付费须另行预约商用曲、基于 `clean_mix.wav` 重混、重跑 QA、出新版本并核验广告授权）。
2. **禁硬编码 + 严守冷却与隔离**：禁止脚本/清单写死曲名，禁止越界静默回退 `0.0s` 或私自循环（报 `OFFSET_OUT_OF_RANGE`）；按规范化账号 ID 永久禁重，跨号严守 `336h` 冷却，默认排除节日曲与负相关高损轨，使用可复现 `random.Random(seed)` 离散选曲并维护 `reserved -> committed -> published | released` 生命周期。
3. **付费先批 + 零明文凭据**：调用付费生曲或付费曲库接口前先报预算获批；密钥与签名链接禁入代码、日志与模板。
4. **分层声学 QA + 显式角色**：严格区分原曲入库 QA、母带终混 QA 与编码后 MP4 复验（目标 `[-16, -14] LUFS`、`<= -2.0 dBTP`）；必检 `mono_fold_loss_db`（`>3.0 dB` 复核、`>4.0 dB` 阻断）、分声道 RMS、单声道拷贝、锁采样率纯音筛查与 `45ms` 短蜂鸣检测；角色须显式声明，禁按文件名数字推测。
5. **3 步直出**：① 跑 `bgm_kit.py env` 与 `audit-catalog` 清理陈旧/负相/未知授权曲 → ② 按市场、用途与周期跑 `pick` 或单锁事务 `allocate-batch` 锁定预约 → ③ 跑 `detect-hook` 定候选起点（低置信度人工听检），按人声/器乐分级闪避混音并保留 `clean_mix.wav`，跑 `mix-check` 与 MP4 复验后回写元数据。

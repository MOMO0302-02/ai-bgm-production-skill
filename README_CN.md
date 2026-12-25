# 🎵 ai-bgm-production-skill

供应商无关的电商短视频**配乐选曲、防撞调度与分层音频 QA** 技能仓库。

[English](README.md) | **简体中文**

![Version](https://img.shields.io/badge/version-v0.1.1--beta-orange)
![Stage](https://img.shields.io/badge/stage-Beta-yellow)
![Evals](https://img.shields.io/badge/evals-7%20scenarios%20%7C%2024%20triggers-brightgreen)
![SKILL.md](https://img.shields.io/badge/SKILL.md-45%20lines-informational)
![Dependencies](https://img.shields.io/badge/deps-Python%20stdlib%20core-blue)

---

一个专注**电商短视频配乐选曲、授权风控、多账号防撞冷却、副歌起点检测、人声分级闪避与三段分层音频 QA** 的独立公域 Skill 仓库。唯一可分发包位于 [skill/ai-bgm-production/](skill/ai-bgm-production/)，可直接安装至 Claude Code、Antigravity、Codex、Cursor、OpenCode 与 Magpie。

> **Beta 公测版（`v0.1.1-beta`）**：当前处于公开测试阶段（正式版再切 `v1.0.0`），中英文更新记录见 [CHANGELOG.md](CHANGELOG.md)。

## 四方职责边界

| 交付内容 / 任务类型 | 归属 Skill |
| :--- | :--- |
| 配乐选曲、三级曲库审计、版权门禁、跨号冷却台账、副歌起点检测、人声闪避与三段音频 QA | **`ai-bgm-production`** |
| 视频分镜、首帧（`K01..Kn`）、静音动态商详（`silent_pdp`）、纯 ASMR/拟音、无乐口播与字幕 | `ai-video-production` |
| 独立纯静态电商商品图套图（白底/场景主图、静态商详、图文轮播与活动海报） | `ai-image-production` |
| 私有平台采集适配器、内部运营后台、账号同步钩子与内部成品仓 | 对应私域运维 Skill |

跨技能共用口径（市场节点截单、法定披露、整片视频封装与先剪后配 V2A 顺序）一律按技能名与章节短指针引用，绝不重复拷贝。

## 核心能力（`v0.1.1-beta`）

- **盲测瘦身 51.9% 与脚本清注释（`v0.1.1-beta`）**：精简核心 Markdown（`40,724 B → 19,574 B`，`SKILL.md` `45` 行 / `2,501` 字符），经 18 次隔离盲测与跨模型盲评验证零质量退化且输入 token 省 `27.3%`；清理 `scripts/bgm_kit.py` `62` 条非豁免注释（迁至 `docs/ADR_SCRIPTS.md` 与 `docs/COMMENT_CLEANUP_TODOS.md`，**`23/23`** 严格测试全过）。

- **三级曲源路由与授权硬闸**（[trending-sourcing-and-licensing.md](skill/ai-bgm-production/references/trending-sourcing-and-licensing.md)）：将热度与商业授权严格分离，覆盖 Tier 1 平台热歌（基于带时区 `collected_at` 的单一 `168h` 保鲜窗，缓存读不刷新保鲜）、Tier 2 自有商用纯器乐与 Tier 3 声学复检免版税/`CC0-1.0` 备用池（精确区分每曲真实 `license_name`）。支持 `organic_direct_mix` 直混 `organic_trending`（必写风险元数据、`clean_mix_path` 与不占名额的参考 `standby_commercial_track_id`），同时在 `spark_ads` / `paid_ads` 下硬阻断 `organic_trending` 与 `license_unknown`。
- **多市场曲风适配与季节隔离**（[genre-mood-and-localization.md](skill/ai-bgm-production/references/genre-mood-and-localization.md)）：覆盖北美、英联邦、西欧、拉美/巴西、东南亚、东亚与中东曲风/BPM 建议；强制显式声明音轨 `role`（`bgm_instrumental`、`bgm_with_vocals`、`ambient_bed`、`sfx_bed`、`hero_hook`，禁按文件名数字推断）；默认隔离 `is_holiday=true` 节日曲；提供供应商无关 AI 纯器乐付费审批简报。
- **防撞冷却、台账生命周期与原子并发锁**（[anti-repeat-and-cooldown.md](skill/ai-bgm-production/references/anti-repeat-and-cooldown.md)）：`track_id` + `sha256` + `reuse_family_id` 三重去重、账号 ID 规范化、同号永久禁重、跨号 `336h`（14 天）硬冷却、可复现 `random.Random(seed)` 反频次加权离散、`reserved -> committed -> published | released` 生命周期（禁对已提交/已发布曲目做 72h 盲目过期）、Windows `OpenProcess` 权限报错 Fail-Closed `os.link` 排他锁，以及全回滚 + `request_id` 幂等单锁批量分配。
- **副歌候选检测、分级闪避与三段音频 QA**（[chorus-cut-ducking-and-qa.md](skill/ai-bgm-production/references/chorus-cut-ducking-and-qa.md)）：RMS 能量曲线与 onset 对比度定位候选 `hook_start_sec` 与 `confidence`（`high|medium|low`）、严格越界报 `OFFSET_OUT_OF_RANGE`（禁静默回退 `0.0s` 或私自循环）、带人声 `-8~-10 dB` + `300Hz–3kHz` 口袋 EQ vs 纯器乐 `-5.5~-6.0 dB`（`20ms` RMS，`0.65 / 0.14`），以及“原曲入库 / 母带终混 WAV / 编码后 AAC MP4 复验”三段分层 QA（`[-16, -14] LUFS`、`<= -2.0 dBTP`、`mono_fold_loss_db`、分声道 RMS、单声道拷贝检测、锁定分析采样率与 `45ms` 短事件蜂鸣检测）。
- **零强制依赖 CLI 与标准契约**（[scripts/bgm_kit.py](skill/ai-bgm-production/scripts/bgm_kit.py) · [catalog-and-ledger-schemas.md](skill/ai-bgm-production/references/catalog-and-ledger-schemas.md)）：Python 标准库内核（按需懒加载 PyAV/NumPy，缺失平滑回退 FFmpeg 管道），提供 `env | audit-catalog | pick | allocate-batch | detect-hook | mix-check | scaffold` 七大子命令。

## 仓库目录

```text
ai-bgm-production-skill/
├── skill/ai-bgm-production/             # 唯一可分发真源（9 个文件）
│   ├── SKILL.md                         # 45 行精简主控与路由底线
│   ├── references/                      # 5 份按需加载领域参考卡
│   ├── scripts/bgm_kit.py               # env | audit-catalog | pick | allocate-batch | detect-hook | mix-check | scaffold
│   └── assets/templates/                # bgm_catalog.template.json 与 bgm_allocation.template.json
├── evals/
│   ├── evals.json                       # 7 个端到端配乐与音频 QA 评估场景
│   └── trigger_suite.json               # 24 题脱敏四向数组路由测试集
├── tools/                               # 校验器、合成严测与确定性构建脚本
├── .github/workflows/release.yml        # 自动打包发版 CI 配置
├── CHANGELOG.md                         # 双语更新日志
└── README.md / README_CN.md
```

## 快速校验与打包

```powershell
python -B -X utf8 tools/validate_skill.py
python -B -X utf8 tools/test_bgm_skill.py --strict
python -B -X utf8 tools/build_release.py --version 0.1.1-beta
```

# ai-bgm-production-skill 仓库维护规约（AGENTS.md）

## 一、定位与分发边界

- **仓库使命**：独立维护供应商无关的电商短视频配乐、授权风控、防撞调度与分层音频 QA 技能 —— **`ai-bgm-production`**。
- **纯净分发真源**：
  - `skill/ai-bgm-production/` 是唯一打包分发目录，仅包含 `SKILL.md`、`references/`、`assets/templates/` 与 `scripts/bgm_kit.py`。
  - `evals/`、`tools/`、`dist/`、`.github/`、`.local-blocklist.txt` 与仓根文档（`AGENTS.md`、`README.md`、`README_CN.md`、`CHANGELOG.md`）必须留在 `skill/ai-bgm-production/` 外部。
- **四方职责边界**：
  - 有声内容配乐选曲、三维身份去重、冷却台账、副歌起点检测、人声闪避与三段音频 QA 归 **`ai-bgm-production`**；
  - 静音动态商详（`silent_pdp`）、纯 ASMR/纯拟音、无乐口播以及视频分镜/首帧/动效/字幕归 **`ai-video-production`**；
  - 纯静态电商商品图（白底主图、场景图、静图商详、纯图文轮播、活动海报）归 **`ai-image-production`**；
  - 私有数据抓取适配器、内部运营台账、账号接口与成品仓归对应私域运维技能；
  - 跨技能共用规范（如市场节点截单、整片封装顺序）仅写短指针按技能名与章节引用，禁止整段复制。

## 二、维护硬底线

1. **零私域泄露与零明文凭据**：仓库全部公开文件严禁出现私域实体名、真实账号编号、真实内部曲目名、宿主机绝对路径或明文密钥；凭据统一走环境变量，示例一律使用合成 ID（如 `ACC_A`、`bgm_demo_01`）。
2. **精简入口 `SKILL.md`**：严格控制在 **`<= 80` 行且 `<= 4,000` 字符**，`metadata.version` 与 `metadata.stage` 保持同步，frontmatter `description` 必须写明适用场景与明确排除边界。
3. **跨技能零重复**：与同行公域技能之间不得存在 `>= 80` 字符的连续原文重复。
4. **改动必过校验与严测**：
   ```powershell
   python -B -X utf8 tools/validate_skill.py
   python -B -X utf8 tools/test_bgm_skill.py --strict
   ```
5. **统一发版脚本打包**：严禁手工打包，统一运行：
   ```powershell
   python -B -X utf8 tools/build_release.py --version 0.1.0-beta
   ```

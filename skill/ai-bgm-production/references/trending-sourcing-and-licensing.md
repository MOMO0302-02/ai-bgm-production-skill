# 三级曲源路由、保鲜窗与版权分级规范

## 一、三级曲库路由与降级链

| 层级 | 来源与默认授权 | 保鲜与入库门禁 | 定位 |
| :--- | :--- | :--- | :--- |
| **Tier 1** | 社媒实时热榜/同赛道爆款；热度与权利分离，仅上游明示商用才归 `commercial_cleared`，其余归 `organic_trending` 或 `license_unknown` | 单一保鲜窗 **`168h`（7 天）**按带时区 `collected_at` 计算；**缓存读取永不刷新保鲜时间** | 自然流首选热度抓手；商用热曲亦可服务投流 |
| **Tier 2** | 自有/买断商用 AI 纯器乐或版权母库；`commercial_cleared`（须留商用凭据） | 默认排除节日曲；负相关且单声道损耗 `>3.0–4.0 dB` 的二次母带衍生轨默认隔离 `quarantined`；`reuse_family_id` 仅作同源提示 | 付费投流 / Spark Ads 主力及 Tier 1 降级池 |
| **Tier 3** | 经声学复检的免版税/公域备用库；**按单曲精确标注 `license_name`（严禁把 Stock Music Free License 统称为 `CC0-1.0`！）** | 排除节日曲与负相关高损轨；复算纯音 `>=0.55` 标 `review_required`（即便上游标已检） | 矩阵分散补位与零成本商用兜底 |
| **按需补录** | 付费 AI 生曲或第三方商用单曲（须含商业同步与广告权） | 付费前报预算封顶获批；入库前过解码与声学体检 | 仅当 Tier 1–3 无合格非冷却曲时启用 |

- **自动降级**：按 `usage_context` 与市场情绪优先选合格层级，Tier 1 空/过期/冷却/非商用时记录降级原因并顺延 Tier 2 → Tier 3。
- **许可名保真**：若渠道要求严格公域免署名，须按 `license_name == "CC0-1.0"` 精确筛选，绝不与一般免费商用许可混标。

## 二、版权分级与投放模式硬闸

- **`commercial_cleared`**（`spark_ads_eligible: true`）：核实具备商业音画同步与广告授权，允许 `organic_direct_mix`、`spark_ads`、`paid_ads`。
- **`organic_trending`**（`spark_ads_eligible: false`）：**仅允许 `organic_direct_mix`**，必落盘 `license_class`、`mute_risk_level`、`spark_ads_eligible: false`、`clean_mix_path` 及可选非锁定 `standby_commercial_track_id`（不占台账名额）；**`spark_ads`/`paid_ads` 硬阻断（`PAID_ADS_LICENSE_BLOCKED`）**。
- **`license_unknown`**（`spark_ads_eligible: false`）：条款缺失、冲突或地区不明，强制 `review_required`，**严禁自动进入自然流选中或任何付费投放**。
- **静音风险判断（`mute_risk_level`）**：`low`（无冲突商用曲）、`medium`（自然流纯器乐/轻人声热段）、`high`（高辨识度大厂主唱原曲或高维权曲，自然流亦建议优先避开）。

## 三、自然流转付费广告 / 静音替换 5 步重制

**严禁承诺“10 秒原地秒换”**，也禁对已混入旧乐的 `.mp4` 二次叠音或盲去人声。必须执行 5 步：
1. 在 `spark_ads`/`paid_ads` 下正式预约 `commercial_cleared` 曲目（可优先核验 `standby_commercial_track_id` 是否仍活跃且未冷却）。
2. 基于当时留存的无 BGM 分轨 **`clean_mix_path`** 重新定位切点、闪避并两遍 EBU R128 混音。
3. 重跑 `mix-check` 并对新封装 AAC `.mp4` 复测响度、真峰值与单声道兼容。
4. 非破坏性升版输出新版本文件并更新台账状态。
5. 核验广告投放后台商用音频与广告授权通过后再开启消耗。

## 四、上游曲源适配器安全抓取 5 准则

1. 凭据仅走环境变量，日志/输出/目录严禁出现签名下载 URL、Token 或鉴权头。
2. 强制支持 `--dry-run` 与 `--max-calls` 上限防误烧额度。
3. 缓存跳过（如 72h）不得篡改 `collected_at`，超 `168h` 的 Tier 1 自动标 `expired`。
4. 下载前校验文件头魔数并完整解码（拦截网页错误页伪装音频）。
5. 支持脱敏离线快照导入以便零费用单测与审计。

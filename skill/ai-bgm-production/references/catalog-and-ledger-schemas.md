# 目录、台账 JSON 契约与 `bgm_kit.py` CLI 规范

> 本参考卡定义公域标准 JSON 数据契约、可执行工具 `scripts/bgm_kit.py` 的全部子命令，以及统一错误码表。所有示例均采用合成 ID 与相对路径。

## 一、曲库目录契约（`bgm_catalog.template.json`）

顶层字段：
- `schema_version` (`str`)：契约版本号（当前 `"1.0"`）。
- `freshness_window_hours` (`int`)：Tier 1 热门音频保鲜窗，默认固定 **`168`**（7 天）。
- `tracks` (`list[object]`)：曲目元数据数组。

单曲 `tracks[]` 字段定义：

| 字段 | 类型 | 枚举 / 约束说明 |
| :--- | :--- | :--- |
| `track_id` | `str` | 唯一曲目 ID（如 `bgm_demo_01`） |
| `title` | `str` | 曲目标题 |
| `tier` | `int` | `1`（热门趋势）\| `2`（自有商用/AI）\| `3`（免版税/CC0 备用） |
| `license_class` | `str` | `commercial_cleared` \| `organic_trending` \| `license_unknown` |
| `license_name` | `str` | 精确原始许可名（如 `CC0-1.0`、`Commercial AI Buyout`、`Stock Music Free License`、`Platform Organic Trending`，严禁混标） |
| `collected_at` | `str` | 带时区 ISO-8601 采集时间（如 `2026-12-21T12:00:00+00:00`），缓存读取不刷新 |
| `duration_sec` | `float` | 音频总时长（秒），须 `> 0` |
| `sha256` | `str` | 64 位小写十六进制文件哈希 |
| `reuse_family_id` | `str` | 参考家族标识（关联母带衍生/同源版本，用于同号与冷却去重提示） |
| `role` | `str` | 显式角色：`bgm_instrumental` \| `bgm_with_vocals` \| `ambient_bed` \| `sfx_bed` \| `hero_hook`（禁按文件名数字推断） |
| `has_vocals` | `bool` | 是否含演唱或人声片段 |
| `is_holiday` | `bool` | 是否属于节日/特定季节曲目 |
| `status` | `str` | `active` \| `quarantined` \| `review_required` \| `excluded_holiday` \| `expired` |
| `mood_tags` | `list[str]` | 风格/情绪/市场标签列表 |
| `mute_risk_level` | `str` | `low` \| `medium` \| `high` |
| `spark_ads_eligible` | `bool` | 仅 `commercial_cleared` 为 `true`；`organic_trending` 与 `license_unknown` 必为 `false` |
| `standby_commercial_track_id` | `str \| null` | 可选参考商用备选 ID（不预先锁定台账名额） |
| `qa_metrics` | `object` | 包含 `analysis_sr`（锁定分析采样率）、`lr_correlation`、`mono_fold_loss_db`、`pure_tone_ratio`、`short_beep_detected` |

## 二、分配与冷却台账契约（`bgm_allocation.template.json`）

顶层字段：
- `schema_version` (`str`)：当前 `"1.0"`。
- `cross_account_cooldown_hours` (`int`)：跨账号默认冷却时长，固定 **`336`**（14 天）。
- `history_records` (`list[object]`)：历史已归档/兼容记录数组（保留旧版数组结构以保证 100% 向前兼容）。
- `reservations` (`list[object]`)：当前预约与生命周期记录数组。

单条 `reservations[]` 字段定义：

| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `reservation_id` | `str` | 唯一预约编号（如 `res_demo_001`） |
| `request_id` | `str` | 幂等请求标识；相同 `request_id` 重试返回已有记录不重复扣占 |
| `account_id` | `str` | 规范化账号 ID（如 `ACC_A`；检索前先做规范化） |
| `track_id` | `str` | 选中的目录曲目 ID |
| `sha256` | `str` | 对应音频文件哈希 |
| `reuse_family_id` | `str` | 对应家族去重标识 |
| `status` | `str` | 生命周期：`reserved` \| `committed` \| `published` \| `released` |
| `usage_context` | `str` | 投放形态：`organic_direct_mix` \| `spark_ads` \| `paid_ads` |
| `license_class` | `str` | 锁定时的版权分级 |
| `mute_risk_level` | `str` | 静音风险等级（`low` \| `medium` \| `high`） |
| `spark_ads_eligible` | `bool` | 是否具备付费/Spark Ads 资格 |
| `clean_mix_path` | `str \| null` | 无 BGM 分轨母带相对路径（自然流直混必留） |
| `standby_commercial_track_id` | `str \| null` | 参考商用替补 ID（不占位） |
| `offset_sec` | `float` | 原曲切入起点（秒），严禁越界 |
| `target_duration_sec` | `float` | 目标裁切时长（秒） |
| `created_at` | `str` | 带时区 ISO-8601 创建时间 |
| `updated_at` | `str` | 带时区 ISO-8601 最近更新时间 |
| `seed` | `int` | 选曲使用的 `random.Random(seed)` 种子（可复现审计） |

## 三、`scripts/bgm_kit.py` 子命令速查

`scripts/bgm_kit.py` 采用 Python 标准库实现（**零强制第三方依赖**），在存在 `av`（PyAV）+ `numpy` 时优先高速解码，缺失时自动平滑降级至 FFmpeg 管道或 WAV 标准库解析。

| 子命令 | 核心用途 |
| :--- | :--- |
| `env` | 探测当前运行环境（Python 版本、可选 PyAV / NumPy / FFmpeg 可用性） |
| `audit-catalog` | 校验目录 JSON 契约、Tier 1 `168h` 保鲜过期、`license_unknown` 标记、节日曲隔离及音频 `qa_metrics` 异常（负相高损、单声道拷贝、纯音复核、短蜂鸣） |
| `pick` | 为单个账号在原子锁保护下执行硬过滤（同号永久禁重 + 跨号 `336h` 冷却 + 版权门禁）与可复现 `random.Random(seed)` 选曲并写入预约 |
| `allocate-batch` | 单锁事务一次性为多个账号分配唯一曲目，支持 `request_id` 幂等重试与候选不足全量回滚 |
| `detect-hook` | 基于 RMS 能量曲线与 onset 对比度定位候选 `hook_start_sec` 与 `confidence`（`high|medium|low`），严格校核时间轴边界 |
| `mix-check` | 对混音或音频文件执行分层声学检测（分声道 RMS、`mono_fold_loss_db`、立体声相关度、锁定采样率纯音筛查、`45ms` 短蜂鸣、LUFS/True Peak 门槛） |
| `scaffold` | 快速生成标准 `bgm_catalog.json` 与 `bgm_allocation.json` 工作骨架（支持安全防覆盖） |

## 四、标准错误码速查

| 错误码 | 触发场景与处置建议 |
| :--- | :--- |
| `OFFSET_OUT_OF_RANGE` | `offset_sec < 0` 或 `offset_sec + target_duration_sec > duration_sec`；禁止静默回退 `0.0s` 或私自循环，须调整起点或换更长曲目 |
| `PAID_ADS_LICENSE_BLOCKED` | 在 `spark_ads` / `paid_ads` 下试图选用 `organic_trending` 或 `license_unknown`；须改选 `commercial_cleared` |
| `INSUFFICIENT_UNIQUE_TRACKS` | 过滤后可用唯一曲目少于请求数量；`allocate-batch` 自动全量回滚，须补充新曲或释放未发布废弃预约 |
| `LOCK_BUSY_OR_PERMISSION_DENIED` | 锁已被占用或 Windows `OpenProcess` 权限受限（Fail-Closed 视作存活）；等待退避后重试，禁强删锁文件 |
| `STALE_TRENDING_EXPIRED` | Tier 1 热门音频距 `collected_at` 超过 `168h`；刷新上游趋势快照或顺延降级至 Tier 2/3 |
| `MONO_FOLD_LOSS_BLOCKED` | 单声道合并能量损耗 `> 4.0 dB`（负相位抵消）；自动隔离 `quarantined` 不可混音 |
| `STEREO_MONO_COPY_FAIL` | 左右声道相关度 `> 0.9995`（伪立体声单声道拷贝）；拦截入库或交付 |
| `SHORT_BEEP_DETECTED` | 独立短窗检测命中约 `45ms` 合成蜂鸣/脉冲异常；阻断直出并转人工听检 |

# 目录、台账语义契约与错误码处置

> 字段结构以模板 [bgm_catalog.template.json](../assets/templates/bgm_catalog.template.json) 与 [bgm_allocation.template.json](../assets/templates/bgm_allocation.template.json) 为真源，CLI 参数以 `python -X utf8 scripts/bgm_kit.py --help` 为准（标准库零强制依赖，存在 PyAV/NumPy 时高速解码，否则降级 FFmpeg/WAV）。

## 一、关键语义不变量（模板未展开的约束）

- **时间与窗口**：`freshness_window_hours` 默认 **`168`**（7 天），`cross_account_cooldown_hours` 默认 **`336`**（14 天）；`collected_at`/`created_at`/`updated_at` 须为带时区 ISO-8601，缓存读取绝不刷新 `collected_at`。
- **版权与角色保真**：`license_name` 须保留原始精确许可名（`CC0-1.0` 与免费商用曲库许可严禁混标）；仅 `license_class == "commercial_cleared"` 可设 `spark_ads_eligible: true`；`standby_commercial_track_id` 仅作参考提示不占位；`role` 显式声明（`bgm_instrumental`/`bgm_with_vocals`/`ambient_bed`/`sfx_bed`/`hero_hook`），禁按文件名数字推测。
- **台账兼容性**：顶层保留 `history_records[]` 与 `reservations[]` 双数组；`organic_direct_mix` 预约必留 `clean_mix_path`；记录可复现 `seed` 与幂等 `request_id`。

## 二、标准错误码与处置动作

| 错误码 | 触发原因与处置 |
| :--- | :--- |
| `OFFSET_OUT_OF_RANGE` | 起点或裁切窗越界；调整 `offset_sec` 或换更长曲目，禁静默回退 `0.0s` 或私自循环 |
| `PAID_ADS_LICENSE_BLOCKED` | `spark_ads`/`paid_ads` 误选 `organic_trending`/`license_unknown`；改选 `commercial_cleared` |
| `INSUFFICIENT_UNIQUE_TRACKS` | 合格唯一曲不足（`allocate-batch` 全量回滚）；扩库或释放未发布废弃预约 |
| `LOCK_BUSY_OR_PERMISSION_DENIED` | 锁被占用或 Windows 进程权限受限（Fail-Closed）；退避重试，禁强删锁 |
| `STALE_TRENDING_EXPIRED` | Tier 1 超过 `168h`；刷新趋势快照或降级 Tier 2/3 |
| `MONO_FOLD_LOSS_BLOCKED` | 单声道合并损耗 `>4.0 dB`（负相位）；隔离 `quarantined` 不可混音 |
| `STEREO_MONO_COPY_FAIL` | 左右声道相关度 `>0.9995`（单声道拷贝伪立体声）；拦截入库或交付 |
| `SHORT_BEEP_DETECTED` | 短窗命中约 `45ms` 合成蜂鸣/脉冲；阻断直出并转人工听检 |

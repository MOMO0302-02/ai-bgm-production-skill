# 防撞曲调度、冷却期、生命周期与并发锁规范

> 账号规范化、三重身份过滤与 `os.link` 排他锁由 `scripts/bgm_kit.py` 执行；本卡保留业务禁令、优先级判断与语义边界。

## 一、四项零容忍禁令

1. **禁硬编码曲名或默认兜底曲**：脚本、提示词与配置中严禁写死曲名；全部走目录过滤与台账预约。
2. **禁绕过跨号冷却**：不设默认放宽跨号 `336h`（14 天）冷却的后门。
3. **禁越界静默回退或私自循环**：`offset_sec < 0` 或 `offset_sec + target_duration_sec > duration_sec` 时硬抛 `OFFSET_OUT_OF_RANGE`，严禁静默回退 `0.0s` 或私自拼接循环。
4. **禁超时自动释放已交付记录**：`committed` 与 `published` 永不自动过期，防止账号选回已发配乐。

## 二、身份去重与硬过滤顺序

- **三重音频身份**：同时校验 `track_id`、`sha256`、`reuse_family_id`（`reuse_family_id` 仅作同源变体去重提示，不假设不同母带变体逐字节相同）。读取缺失 `track_id` 的历史记录须按哈希/文件名回填并输出审计告警，不得静默忽略。
- **账号规范化**：去空白与前导 `#`、纯数字去补零（`#007 == 007 == 7`）、字母统一大小写，防止格式差异绕过永久禁重。
- **硬过滤（绝不降级为软权重）**：① `status == "active"`（剔除 `quarantined`/`excluded_holiday`/`expired`/`review_required`）→ ② 默认剔除 `is_holiday == true` → ③ Tier 1 校验带时区 UTC `now - collected_at <= 168h` → ④ `spark_ads`/`paid_ads` 仅放行 `commercial_cleared` 且 `spark_ads_eligible == true`（`license_unknown` 永不自动商用）→ ⑤ 时长与偏移合法 → ⑥ 同号永久排除已用三重身份 → ⑦ 跨号 `336h` 冷却排除。

## 三、抽样、生命周期与并发语义

- **打破马太效应**：优先从最高可用层级（Tier 1 → Tier 2 → Tier 3）筛选候选，再按历史全局使用次数反比加权，使用可复现 **`random.Random(seed)`** 抽样（禁 `SystemRandom`）并将实际 `seed` 写入预约记录。
- **生命周期**：`reserved`（立即生效禁重与 `336h` 冷却）→ `committed`（过 `mix-check` 入交付队列，永不过期）→ `published`（已发布留档，永不过期）；仅未发布弃片/返修换曲可流转 `released` 退出占用。
- **并发与事务边界**：Windows 进程探测遇权限不足（Access Denied）必须 **Fail-Closed 视作存活进程**，绝不盲删锁文件，超时返回 `LOCK_BUSY_OR_PERMISSION_DENIED`；`allocate-batch` 单锁全有或全无回滚（不足返回 `INSUFFICIENT_UNIQUE_TRACKS`），相同 `request_id` 幂等返回既有预约（重放时核对参数与授权有效性）。

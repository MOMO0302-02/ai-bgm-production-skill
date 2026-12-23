# 防撞曲调度、冷却期、生命周期与并发锁规范

> 本参考卡定义多账号零撞曲的硬过滤规则、账号与音频三重身份标识、可复现加权离散抽样、台账生命周期状态机，以及高并发安全锁与批量事务契约。

## 一、四项零容忍禁令

1. **禁止硬编码曲名或默认兜底曲**：脚本、提示词、流水线配置中严禁写死特定曲目文件名或窄白名单默认曲；所有选曲必须走目录过滤与台账预约流程。
2. **禁止默认绕过跨号冷却**：不提供默认放宽跨号冷却的“突发配额”后门；跨号 `336h`（14 天）冷却为默认硬规则。
3. **禁止越界静默回退或私自循环**：当 `offset_sec < 0` 或 `offset_sec + target_duration_sec > duration_sec` 时，**严禁静默回退到 `0.0s` 或未经请求自动拼接循环**，必须硬抛出 `OFFSET_OUT_OF_RANGE`。
4. **禁止对已交付/已发布曲目做盲目超时释放**：严禁在 72 小时后自动清空 `committed` 或 `published` 状态记录，否则会导致账号重复选回已发配乐。

## 二、三重音频身份与账号规范化

### 2.1 三重音频身份去重
单一文件名不足以防止撞曲（同一首音乐可能存在重命名拷贝或二次母带变体）。防撞判断必须同时核对三个标识：
- `track_id`：目录内唯一主标识。
- `sha256`：原始音频文件的完整内容摘要，拦截同名不同文件或改名同内容重复。
- `reuse_family_id`：关联同源衍生关系（例如原版纯音乐与经二次母带处理的版本）的**参考家族提示**；同账号或同一跨号冷却窗内命中同一 `reuse_family_id` 一律视为撞曲排除，但工程上不把不同变体假设为逐字节相同的音频。

> 历史记录兼容：读取旧版 `history_records` 若发现缺失 `track_id` 仅留存文件名或哈希，应通过目录映射回填校验，并向审计报告输出告警，不得静默忽略。

### 2.2 账号 ID 规范化（Canonical Account ID）
在写入和检索台账前，所有账号标识必须做统一规范化处理，防止同一账号因前缀或补零差异绕过永久禁重：
- 去除首尾空白与前导 `#`；
- 纯数字账号统一规范化（例如 `#007`、`007`、`7` 映射为同一规范值）；
- 字母数字代号统一大小写与分隔符（例如 `ACC_A` 与 `acc_a` 视作同一账号）。

## 三、硬过滤与冷却执行顺序

每次调用 `pick` 或 `allocate-batch` 时，按以下顺序执行硬过滤（任一不满足直接淘汰，**绝不降级为软排序权重**）：

1. **目录状态门禁**：仅保留 `status == "active"`（自动剔除 `quarantined`、`excluded_holiday`、`expired`；`review_required` 默认剔除，除非人工复核并改回 `active`）。
2. **季节隔离**：除非调用方显式允许节日曲，硬过滤 `is_holiday == true`。
3. **Tier 1 保鲜窗**：对 `tier == 1` 曲目，用**带时区 UTC 时间戳**校验 `now - collected_at <= 168h`；缺时间戳、无时区（naive timestamp）或超时一律淘汰。
4. **版权与用途门禁**：当 `usage_context` 为 `spark_ads` 或 `paid_ads` 时，硬性要求 `license_class == "commercial_cleared"` 且 `spark_ads_eligible == true`；`license_unknown` 任何时候不得自动放行至商用投放。
5. **时长与偏移充足性**：校验 `duration_sec >= target_duration_sec`（若指定 `offset_sec`，须满足 `offset_sec >= 0` 且 `offset_sec + target_duration_sec <= duration_sec`，否则直接报错 `OFFSET_OUT_OF_RANGE`）。
6. **同号永久禁重**：检索 `history_records` 与非 `released` 状态的 `reservations`，凡当前规范化 `account_id` 曾使用过的 `track_id`、`sha256` 或 `reuse_family_id` **永久排除**。
7. **跨号 `336h`（14 天）冷却**：检索其他任意账号在过去 `336h` 内（按带时区 `created_at` / `updated_at` 计算）处于 `reserved`、`committed` 或 `published` 状态的记录，命中同 `track_id`、`sha256` 或 `reuse_family_id` 一律排除。

## 四、可复现加权离散抽样（打破马太效应）

传统确定性排序（如固定按 BPM 差 + 字母序取第一名）会导致全库前几首曲目被反复抽中、尾部曲目长期闲置。必须采用**可复现受控随机离散**：

1. **分层与适配打分**：在通过全部硬过滤的候选集中，先按可用层级偏好（Tier 1 优先于 Tier 2 优先于 Tier 3，或在付费模式下 Tier 1 商用 → Tier 2 → Tier 3）与情绪/标签匹配度形成优质候选带。
2. **反频次加权**：对候选带内每首曲目按历史全局使用次数 `use_count` 赋反比权重（例如 `weight = 1.0 / ((1 + use_count) ** 2)`），把冷门合格曲目优先推向前台。
3. **可复现随机引擎**：统一使用标准库 **`random.Random(seed)`** 执行加权抽样（**不使用**不可复现的 `SystemRandom`），并将本次实际使用的 `seed` 写入预约记录，保证审计与单测可 100% 复现选曲结果。

## 五、台账生命周期与兼容性

为保持与既有台账脚本 100% 兼容，顶层固定保留 `history_records[]` 与 `reservations[]` 两个数组。每条预约遵循严格状态机：

```text
reserved ──► committed ──► published
   │
   └────────► released   (仅限未提交前的弃片/打回释放)
```

- `reserved`：选曲锁定时创建，立即生效同号禁重与跨号 `336h` 冷却保护。
- `committed`：成片混音完成、通过 `mix-check` 并进入交付队列后流转，**永不自动过期**。
- `published`：成片实际发布后流转，纳入账号长期历史资产保护，**永不自动过期**。
- `released`：仅在未发布/返修换曲或任务取消时显式释放，释放后退出跨号冷却与同号占用。

## 六、并发安全锁与批量全原子事务

1. **原子排他锁协议**：
   - 写台账前创建同目录唯一临时文件（写入 PID、时间戳与随机 `token`）→ `fsync` → 通过 **`os.link`** 原子硬链接至锁文件路径。
   - 解锁前必须核验锁文件中的 `token` 归属当前持有者，避免误删他人新建锁。
2. **Windows 进程探测 Fail-Closed 铁律**：
   - 检查陈旧锁对应 PID 是否存活时，若 Windows `OpenProcess` 返回权限不足（Access Denied / Permission Error），**必须按存活进程处理（Fail-Closed）**——绝不能把权限报错当成死进程，也严禁在竞态下盲目 `unlink` 锁文件。
   - 若锁超时无法获取，干净返回 `LOCK_BUSY_OR_PERMISSION_DENIED` 由上层退避重试。
3. **原子落盘**：台账更新始终写入同目录临时文件 → `fsync` → `os.replace` 整体替换，绝不就地截断覆写。
4. **单锁事务批量分配（`allocate-batch`）**：
   - 一次持锁周期内为整批多个账号/任务完成分配；
   - **全有或全无回滚（All-or-Nothing）**：若批次需要 `N` 首唯一曲目而可用池不足，整个批次失败回滚，返回 `INSUFFICIENT_UNIQUE_TRACKS`，不留半成品脏预约；
   - **请求幂等（`request_id`）**：携带相同 `request_id` 重试时，直接返回既有预约记录，绝不重复扣占曲库名额。

# 持久化与恢复 re-anchor PoC

结论分两层：**状态模型 PoC PASS；真实 host backup/restore/RTO 演练 BLOCKED。**

## 状态模型 PoC

`poc_contracts.py` 在自动清理的临时 SQLite 目录里复现：

1. 激活 `N-1`，形成 current header 和 managed asset；创建临时数据库备份。
2. 激活 `N`，source receipt chain 前移到 `N`。
3. 模拟宿主机用备份替换数据库，live current 恢复为 `N-1`。
4. 用 handoff + backup receipt + restore result + live smoke 形成 `restored receipt`。
5. source 只在 `from_receipt_id` 命中当前链头且恢复目标属于该医院历史验证状态时 re-anchor 到 `N-1`。
6. 下一 release 的 base 是 `N-1`；重放旧 `N`、错误 `from_receipt_id`、stale row version 全部拒绝。

全部断言通过。PoC 只修改现有 header，并只新增两张 normalized 表，不需要通用状态平台。

## 冻结的最小持久化合同

现有 `skill_asset_imports` header 增加：

- `target_environment_key`
- `base_desired_state_hash`
- `desired_state_hash`
- `is_current`
- `row_version`
- 状态/summary/receipt snapshot 继续由 header 拥有

新增 `content_deployment_items`：

- identity：`import_id, asset_type, asset_key`（unique）
- desired item：`content_hash, required`
- execution：`status, error_code, error_detail`
- ownership/recovery：`job_generation, job_id, lease_until, attempt_count, row_version`
- evidence：`target_refs_json, proof_refs_json, created_at, updated_at`

新增 `content_managed_assets`：

- identity：`target_environment_key, asset_type, asset_key`（unique）
- current target：`current_content_hash, target_refs_json, lifecycle_state`
- provenance：`managed_release_id, managed_release_hash, last_import_id`
- concurrency：`row_version, created_at, updated_at`

为什么两张表都必要：items 记录一次 deployment 的逐项执行、租约和错误；managed assets 记录跨 deployment 的当前 ownership、drift 和安全移除引用。把二者压回 header JSON 会失去逐项 CAS、唯一约束和可恢复 job ownership。

## 真实恢复边界

只读检查确认：

- `scripts/backup.sh` / `scripts/restore.sh` 均通过 `bash -n`。
- `restore.sh` 会停止 compose、重建 PostgreSQL、恢复 storage/Redis/Qdrant 并重启服务；不能由将被停止且数据库会被替换的 backend job 拥有。
- backend 容器没有宿主机 backup 目录合同。
- 当前 `restore.sh` 不输出 content release 所需的 machine-readable restore result；按计划只补这一份 host evidence，不新建恢复服务。

本机不能安全进行真实演练：canonical 本地开发栈和已有 prod compose 都包含非一次性数据，现有 acceptance harness 也明确要求 dedicated validation machine。未执行任何 `compose down`、数据库 drop/recreate 或 restore。

## Phase -1 退出所缺证据

需要一套可销毁、与目标院内部署同构的验证环境，实演并记录：

- pre-activation backup 实际字节数与耗时；
- activation 故障 → handoff → host restore；
- DB/files/Qdrant/Redis 恢复结果；
- 重启后的 live current pointer 与 managed refs 对账；
- 原 Skill/Workflow/两类 KB smoke；
- restored receipt、source re-anchor、下一版 base preflight；
- 实测维护窗口、RPO、RTO 和最低可用磁盘。

在这些数值产生前，Phase -1 不得标记 READY，也不得进入 Phase 0。

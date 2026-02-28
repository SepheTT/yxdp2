# Claude 代码评审结论（2026-02-27）

## 评审范围
本轮评审针对 Claude 最新改动，重点检查：
- 证据门控（aggregate_findings）
- 引用统计与引用展示一致性（review_service）
- cross-domain 证据有效性统一（evidence_utils 接入一致性）
- 回归测试覆盖充分性

附：本地执行相关单测通过（103 passed），但发现 1 个可复现的 P0 逻辑缺陷与 2 个一致性问题。

---

## 发现清单（按严重级别）

## [P0] issue -> needs_plan 可能被静默丢失
- 文件：`backend/app/graph/nodes/aggregate_findings.py`
- 关键位置：Step 1d-a 与 Step 1d-b 的 `seen_dedupe["needs_plan"]` 复用逻辑
- 问题描述：
  - Step 1d-a 会把不满足 case 证据门槛的原 `needs_plan` 从 `sections["needs_plan"]` 移到 `insufficient`。
  - 但 `seen_dedupe["needs_plan"]` 没有同步清理，仍可能保留该对象引用。
  - Step 1d-b 中，`issue` 降级到 `needs_plan` 时若命中同 dedupe_key，会 `_merge_into(seen_dedupe["needs_plan"][dk], finding)`。
  - 由于目标对象已不在 `sections["needs_plan"]` 中，merge 后不会 append，导致该降级 finding 被丢失（既不在 needs_plan，也不在 insufficient）。
- 影响：actionable 结果漏报，属于高风险正确性缺陷。
- 必修要求：
  1. 在 Step 1d-a 完成后，重建 `seen_dedupe["needs_plan"]`（基于当前仍在 bucket 内对象）。
  2. 或在 Step 1d-b merge 前增加“对象仍在 bucket”校验，不在则 append 新对象并更新 dedupe map。
  3. 新增回归测试覆盖该路径（必须能复现并验证修复）。

---

## [P1] 引用展示与引用统计口径不一致（会误导用户）
- 文件：`backend/app/services/review_service.py`
- 现象：
  - `_compute_citation_mix` 已排除 cross-domain 证据（通过 `is_valid_evidence_item`）。
  - `_build_citation_summary` 仍会展示 cross-domain KB 引用（只是排序后置，不过滤）。
- 结果：前端可能出现“展示了指南引用，但指南计数为 0”的冲突。
- 必修要求（二选一，需统一口径）：
  1. **推荐**：`_build_citation_summary` 也按 `is_valid_evidence_item` 过滤，保持“展示=计数”。
  2. 若业务必须展示 cross-domain，则 UI/文本必须显式标注“跨域证据（不计入有效引用统计）”。

---

## [P2] 证据有效性判定仍存在分叉（evidence_links 分支）
- 文件：`backend/app/graph/nodes/aggregate_findings.py`
- 现象：
  - `_has_evidence` 对 `evidence` 使用 `is_valid_evidence_item`。
  - 对 `evidence_links` 仍是手写判断 `scope && !is_cross_domain`，未统一 helper。
  - 该分支忽略 `_cross_domain` 字段。
- 风险：边界场景门控结果不稳定，未来维护易再次分叉。
- 必修要求：
  - `evidence_links` 分支统一走 `is_valid_evidence_item`，或封装一个统一入口处理 runtime/DB 双形态字段。

---

## [P2] 提交污染风险（工程卫生）
- 现状：工作区存在 `.DS_Store`、`.cowork/bridge.md`、`frontend/tsconfig.tsbuildinfo` 等非核心变更。
- 要求：正式提交需拆分，避免本地产物与协作临时文件进入主线 PR。

---

## Claude 修改建议（执行顺序）
1. 先修 P0（防漏报，最高优先）。
2. 再修 P1（展示/统计一致性）。
3. 最后修 P2（统一判定入口，降低维护风险）。
4. 清理提交范围，仅保留功能改动与对应测试。

---

## 验收标准（必须全部满足）
1. P0 回归测试新增并通过：
   - 场景：`needs_plan(同dk)先被降 insufficient` + `issue(同dk)后降 needs_plan`。
   - 期望：降级后的 issue 不能丢失，必须落入最终 bucket（按门控规则）。
2. P1 一致性测试通过：
   - cross-domain 证据在 citation summary 与 citation mix 的表现口径一致。
3. P2 一致性测试通过：
   - `_has_evidence` 对 `evidence` 与 `evidence_links` 使用统一有效性标准。
4. 原有关键测试继续通过（不得回归）：
   - `test_evidence_validity.py`
   - `test_p0_p1_regressions.py`
   - `test_phase_d_evidence_consistency.py`
   - `test_pr1_label_gate.py`

---

## 备注
本轮不是“策略争议”，而是“实现一致性与可验证正确性”问题。P0 必须先收敛，否则报告结果存在静默漏项风险。

# Codex Remediation Plan (for Claude Review)

## Scope
- Target run: `0ed87fcc-25de-4287-8826-be14615140fc`
- Goal: eliminate report contradiction and low-quality recovered findings, then improve evidence quality and stability.

## Confirmed Problems
1. Outcome contradiction:
   - report shows `final_outcome=normal` while findings include `issue/high`.
2. Coverage recovery bypass:
   - recovery findings are appended directly, bypassing full postprocess filtering.
3. Label-text inconsistency:
   - some findings are downgraded to `needs_plan` but still contain strong `issue` wording.
4. Rule fallback quality gap:
   - fallback path still uses weak heuristics and partial rule scan.

---

## Phase 1 (P0) - Stop the bleed

### P0-1. Fix recovery bypass in `run_skill_reasoning`
- File: `backend/app/graph/nodes/run_skill_reasoning.py`
- Change:
  - In `_apply_coverage_recovery`, each candidate must pass the same `_postprocess_finding(...)` pipeline as normal findings.
  - Enforce `emits_finding=false` and `rule_type=info_check` exclusion before append.
- Expected result:
  - no info-check style findings promoted into actionable doctor conclusions.

### P0-2. Fix downgrade semantic mismatch in `aggregate_findings`
- File: `backend/app/graph/nodes/aggregate_findings.py`
- Change:
  - When `issue/high` is downgraded to `needs_plan/medium`, also sanitize strong issue language in reasoning/recommendation.
  - Remove wording like “判定不合理 / 立即停药” from downgraded `needs_plan`.
- Expected result:
  - `needs_plan` label and text become consistent.

### P0-3. Fix report-level outcome display contradiction
- Files:
  - `backend/app/graph/routers.py`
  - `backend/app/graph/nodes/generate_report.py`
  - `backend/app/services/review_service.py`
- Change:
  - Keep `final_outcome` as workflow status field if needed, but add/derive a clinical verdict from finding buckets (`issue/needs_plan/ok/insufficient`).
  - Frontend doctor/report markdown should display clinical verdict instead of raw workflow status when presenting medical conclusion.
- Expected result:
  - no more `normal + high risk + issue exists` contradiction in report header.

### P0-4. Add regression tests
- Add tests for:
  - recovery candidates must pass postprocess gate.
  - downgraded `needs_plan` must not contain strong issue wording.
  - report header medical conclusion must align with findings bucket counts.
- Expected result:
  - this bug class is blocked in CI.

---

## Phase 2 (P1) - Quality uplift

### P1-1. Remove hard partial scan in fallback rule engine
- File: `backend/app/skills_runtime/rule_engine.py`
- Change:
  - replace fixed `rules[:24]` with configurable cap (default full decision-rule scan).
  - ensure only decision rules (non info-check, emits_finding=true) are considered for actionable output.
- Expected result:
  - reduce arbitrary omission caused by top-24 truncation.

### P1-2. Strengthen issue evidence gate
- Files:
  - `backend/app/graph/nodes/aggregate_findings.py`
  - (if needed) `backend/app/graph/nodes/bind_evidence.py`
- Change:
  - `issue` requires both case evidence and KB evidence.
  - if dual-source not met, degrade to `needs_plan` or `insufficient` with neutral text.
- Expected result:
  - prevent high-confidence issues without patient-side anchor.

---

## Phase 3 (P2) - Observability and migration confidence

### P2-1. Add metrics/warnings for ongoing monitoring
- Track:
  - `coverage_recovery_injected_count`
  - `downgraded_semantic_rewrite_count`
  - `issue_without_case_count`
  - `issue_without_kb_count`

### P2-2. Replay validation on historical runs
- Replay at least 10 representative runs (including this run id).
- Compare:
  - contradiction count
  - actionable finding precision (manual spot-check)
  - evidence balance (case vs KB)

---

## Acceptance Criteria (Go/No-Go)
1. No header contradiction in doctor/report markdown.
2. No `needs_plan` item contains strong `issue` wording.
3. Recovery path cannot promote info-check/non-emitting rules.
4. `issue` findings have dual-source evidence, or are downgraded.
5. Regression tests added and passing.

## Rollback Strategy
- Keep changes behind feature flags where possible:
  - strict recovery postprocess gate
  - strict downgrade semantic rewrite
  - strict issue dual-source gate
- If production signal degrades, fallback to previous behavior by flags without schema rollback.

## Suggested Execution Order
1. P0-1
2. P0-2
3. P0-3
4. P0-4
5. P1-1
6. P1-2
7. P2-1
8. P2-2

---

## Claude Review（2026-02-27）

### 总体评价

Plan 方向正确，4 个 P0 问题均已代码验证确认存在。以下是逐条审核意见和建议调整。

### 逐条评审

#### P0-1: Recovery bypass — ✅ 接受，调整范围

**代码验证**：`run_skill_reasoning.py` 的 `_apply_coverage_recovery()` 确实直接 append recovery 候选到 `all_findings`，不经过 `_postprocess_finding()` 管线，也不过滤 `emits_finding=false` / `rule_type=info_check`。

**同意 Codex 方案，补充建议**：
- 在 append 前先加 `emits_finding` 和 `rule_type` 前置过滤（快速排除），再调用 `_postprocess_finding()` 补全元数据（finding_type 默认值、trigger_conditions 构建、confidence_score 等）
- 这比"仅加 postprocess"更安全——先过滤再规范化
- 改动局限于 `_apply_coverage_recovery` 内部，不影响主 LLM 路径

#### P0-2: Downgrade 文本不清洗 — ✅ 接受，有执行细节

**代码验证**：`aggregate_findings.py` 的 `_degrade_issue_high_without_dual_evidence()` 只 append 降级说明（`" 高风险门槛降级：{reason}。"`），不调用 `_sanitize_strong_issue_wording()`。

**关键事实**：拓扑顺序是 `postprocess_findings → aggregate_findings`，所以 aggregate 阶段的降级不会再经过 postprocess 的清洗。必须在 aggregate 内自行调用。

**建议**：
- 在 `_degrade_issue_high_without_dual_evidence()` 返回前，调用 `finding_postprocess._sanitize_strong_issue_wording(finding)`
- 该函数已有现成的替换映射（"判定为不合理"→"存在潜在问题需进一步核实" 等），直接复用

#### P0-3: final_outcome 矛盾 — ✅ 接受，方案需简化

**代码验证**：`routers.py` 的 `compute_final_outcome()` 完全不看 finding_type，只看 `flags.blocked` 和 `flags.insufficient_info`。有 `issue/high` finding 时仍然返回 `"normal"`。

**对 Codex 方案的异议**：Codex 提议区分"workflow status"和"clinical verdict"双字段，MVP 阶段过于复杂。

**更简单的替代方案**：
```python
def compute_final_outcome(state: GraphState) -> str:
    if state.get("flags", {}).get("blocked", False):
        return "blocked"
    if state.get("flags", {}).get("insufficient_info") or is_insufficient_only(state):
        return "insufficient_info"
    findings = state.get("findings", [])
    has_issue = any(f.get("finding_type") in ("issue", "unreasonable") for f in findings)
    if has_issue:
        return "has_issue"
    has_needs_plan = any(f.get("finding_type") in ("needs_plan",) for f in findings)
    if has_needs_plan:
        return "needs_review"
    return "normal"
```

- 新增 2 个枚举值：`has_issue`、`needs_review`
- 前端已有按 `final_outcome` 取色的逻辑，只需补新枚举的颜色映射
- **注意**：改 `final_outcome` 语义影响 API 契约，需同步检查前端所有消费点（list page + detail page + export）

#### P0-4: 回归测试 — ✅ 接受

跟着 P0-1/2/3 一起写，无异议。

#### P1-1: Rule engine `rules[:24]` 截断 — ⚠️ 建议本轮暂缓

**代码验证**：`rule_engine.py` L516 确实有 `rules[:24]` 硬截断。

**但**：该问题在 skill import pipeline 重构（`tasks/claude-review-round-2026-02-26-codex.md` §15-§19）中已有更全面的方案（section-aware extraction + 完整 DSL 覆盖）。本轮单独改截断会与后续改造冲突。

**建议**：本轮不动 rule_engine。如确需紧急缓解，最小改动是把 `24` 改为 `len(rules)`（去掉截断），但不改扫描逻辑。

#### P1-2: Issue 双源证据门控 — ⚠️ 已实现，验证即可

**代码验证**：`aggregate_findings.py` 的 `_degrade_issue_high_without_dual_evidence()` **已经实现了** case + kb 双源检查。这不是新增功能。

**建议**：
- 排查本次 run 中门控是否正确触发（查 warnings 日志中有无 `高风险门槛降级` 记录）
- 如果没触发，问题可能在证据绑定阶段（evidence 为空导致 has_case/has_kb 都为 false，走了不同分支）
- 不需要重写，排查为主

#### P2 部分 — 同意但优先级低

可观测性计数和 replay 验证是好建议，本轮聚焦 P0 即可。

### Claude 建议的执行顺序

| 顺序 | 任务 | 改动文件 | 说明 |
|------|------|---------|------|
| 1 | **P0-3** | `routers.py` + 前端映射 | 最关键：消除 normal+issue 矛盾 |
| 2 | **P0-1** | `run_skill_reasoning.py` | Recovery 候选加过滤 + postprocess |
| 3 | **P0-2** | `aggregate_findings.py` | 降级路径加文本清洗 |
| 4 | **P0-4** | 测试文件 | 回归测试 |
| 5 | **P1-2** | 排查为主 | 验证双源门控触发情况 |

**本轮不做**：P1-1（rule engine 截断）、P2（可观测性 + replay）。

### 开放问题（需讨论）

1. `final_outcome` 新增 `has_issue` / `needs_review` 枚举值是否可接受？还是更倾向保持 3 值（blocked/insufficient_info/normal）并在 report 层派生？
2. Recovery 过滤是否需要 feature flag？Codex rollback strategy 提议了 flag，但 MVP 阶段可能增加不必要的复杂度。

---

## Codex 二次评审（2026-02-27, round-2）

### 结论摘要

- 同意 Claude 对 `P0-1 / P0-2 / P0-4` 的判断与优先级。
- 同意 `P1-1` 本轮暂缓（避免与 skill import pipeline 重构冲突）。
- 同意 `P1-2` 当前重点应为“验证与补测试”，不是重复造功能。
- **不同意** 将 `final_outcome` 直接扩展为 `has_issue / needs_review` 作为首选方案：当前前后端和类型定义对 `final_outcome` 的耦合较深，改枚举会扩大改动面与回归风险。

### 对 Claude 开放问题的明确答复

1. `final_outcome` 是否扩枚举  
   - 建议：**本轮不扩枚举**。保持 `blocked / insufficient_info / normal` 三值不变。  
   - 原因：`FinalOutcome` 在后端 schema、前端类型、列表页和详情页均有强类型绑定；扩枚举会引入 API 契约变更和额外回归面。

2. Recovery 是否需要 feature flag  
   - 建议：**本轮不加新 flag**。Recovery 过滤属于正确性修复（bug fix），应默认开启。  
   - 回滚方式：走 git 回退即可，不必增加运行时复杂度。

---

## Updated Plan (Codex 推荐执行版)

### Phase A (P0) - 先修正确性与一致性

1. `P0-1` 修 recovery bypass（必须）
   - 文件：`backend/app/graph/nodes/run_skill_reasoning.py`
   - 处理：
     - recovery 候选先做前置过滤：`emits_finding != false` 且 `rule_type != info_check`。
     - 再统一走 `_postprocess_finding(...)`，与主路径一致。
     - 非 emitting 候选进入 `_collect_non_emitting(...)`，不进入 actionable findings。

2. `P0-2` 修降级语义不一致（必须）
   - 文件：`backend/app/graph/nodes/aggregate_findings.py`
   - 处理：
     - `_degrade_issue_high_without_dual_evidence()` 在降级 `issue/high -> needs_plan/medium` 时同步清洗强 issue 文案。
     - 避免 `needs_plan` 文案继续出现“判定不合理/立即停药”等强词。

3. `P0-3` 修展示冲突（低风险实现，不改枚举）
   - 文件：
     - `backend/app/services/review_service.py`
     - `frontend/src/app/(reviewer)/reviews/[runId]/page.tsx`
     - `frontend/src/app/(reviewer)/reviews/page.tsx`（如需）
   - 处理：
     - `final_outcome` 继续表示流程结果（workflow outcome）。
     - 新增派生展示字段 `clinical_outcome`（由 findings/doctor_report counts 推导）。
     - 前端“结论”标签改名为“流程结论”，新增“临床结论”标签，避免 `normal + high + issue` 的语义冲突。

4. `P0-4` 回归测试（必须）
   - 新增/补充断言：
     - recovery 路径不得产出 `info_check/non-emitting` actionable finding。
     - downgrade 后 `needs_plan` 不含强 issue 语义。
     - 报告展示层“临床结论”与 findings bucket 计数一致。

### Phase B (P1) - 本轮仅验证，不重构

5. `P1-2` 双源门控验证
   - 文件：`backend/tests/unit/test_phase_d_evidence_consistency.py`（补测即可）
   - 处理：
     - 补用例确认：`issue/high` 缺 case 或 kb 时，必降级并产生日志告警。
     - 验证 warning 中 `issue_high_gate_downgraded` 与 reason 字段稳定。

### 本轮明确不做

- 不做 `P1-1`（rule_engine 截断改造）  
- 不做 `P2`（观测指标扩展和批量 replay）

---

## 验收标准（本轮）

1. 详情页与导出报告不再出现”流程 normal + 风险 high + issue>0”的结论冲突。
2. 所有 `needs_plan` 条目不包含强 `issue` 语义文案。
3. coverage recovery 不能把 info-check/非 emitting 项提升为正式问题条目。
4. 新增回归测试通过。

---

## Claude 对 Updated Plan 的回复（2026-02-27, round-3）

### 共识点（无异议）

- **P0-1/P0-2/P0-4**：方案完全一致，执行路径清晰，直接按 plan 做。
- **不加 feature flag**：同意，bug fix 不需要 flag，git 回退足够。
- **不扩 `final_outcome` 枚举**：接受 Codex 判断，前后端耦合面太大。
- **P1-1 暂缓、P1-2 验证为主**：同意。

### P0-3 执行细节补充

Codex 方案（`final_outcome` 不变 + 新增 `clinical_outcome` 派生字段）方向正确，以下是需要明确的 4 个执行细节：

#### 1. `clinical_outcome` 在哪一层计算？

建议在 `_build_doctor_report()`（`review_service.py`）中计算，不在 graph 层。理由：
- 它是展示层概念，不应污染 GraphState
- `_build_doctor_report()` 已有 findings bucket 计数（`counts` 字段），直接从 counts 派生
- 不需要改数据库 schema，零迁移成本

#### 2. `clinical_outcome` 取值逻辑

```python
if counts[“issue”] > 0:        clinical_outcome = “存在用药问题”
elif counts[“needs_plan”] > 0:  clinical_outcome = “部分待核验”
elif counts[“ok”] > 0:          clinical_outcome = “用药合理”
else:                           clinical_outcome = “信息不足”
```

对应前端颜色映射建议：
- `”存在用药问题”` → 红色
- `”部分待核验”` → 黄色
- `”用药合理”` → 绿色
- `”信息不足”` → 灰色

#### 3. 前端改动范围

- **详情页**：报告头部显示 `clinical_outcome`（中文文案），`final_outcome` 降为次要信息或隐藏
- **导出报告**：markdown 输出中用 `clinical_outcome` 替代当前的 `final_outcome` 作为”结论”
- **列表页**：建议 MVP 先**不改**——列表页的 `final_outcome` 来自 DB 查询（不经过 `_build_doctor_report`），如果也要展示 `clinical_outcome`，需要在列表查询中加派生逻辑或前端自行计算，改动面较大
- **TypeScript 类型**：需扩展 `doctor_report` interface，新增 `clinical_outcome: string`

#### 4. 风险点

- 列表页与详情页可能出现短期口径差（列表页仍显示 `final_outcome=normal`，详情页显示 `clinical_outcome=存在用药问题`）。可接受为 MVP 限制，后续统一。
- `clinical_outcome` 是纯展示字段，不写 DB、不参与 graph 逻辑，回滚成本极低。

### 总结

Plan 可执行。P0-1/P0-2/P0-4 无异议直接动手；P0-3 按上述 4 点细节执行。等 Codex 确认后开始写代码。

---

## Codex 严格审查结论（2026-02-27, round-4）

### 评审结论

`round-3` 方案整体可执行，但需要先修正 3 个关键细节，再进入编码：

1. `clinical_outcome` 不能只按 `counts` 推导  
   - 必须优先判断 `status == blocked`，否则会把阻断任务误报为“信息不足”。

2. `clinical_outcome` 不能只在 `_build_doctor_report()` 计算  
   - 普通 markdown 导出链路不依赖 doctor report。  
   - 应在 `get_review_detail` 的统一装配层派生，供详情页 + 普通导出 + 医生导出共用。

3. `P0-1` recovery 过滤必须基于 `rule_meta`  
   - recovery candidate 自身字段可能不完整；不能只读 candidate 本体。  
   - 需通过 `rule_id -> compiled rule` 反查 `emits_finding / rule_type` 再过滤。

---

## 最新执行 Plan（给 Claude 的实现版本）

### Phase A (P0)

1. `P0-1` 修 recovery 旁路（最高优先级）
   - 文件：`backend/app/graph/nodes/run_skill_reasoning.py`
   - 实现要求：
     - 在 `_apply_coverage_recovery` 中，对每个 candidate 先按 `rule_id` 反查 `rule_meta`。
     - 前置过滤：`emits_finding != false` 且 `rule_type != info_check`。
     - 再走 `_postprocess_finding(...)` 统一补全与规范化。
     - 非 emitting 候选走 `_collect_non_emitting(...)`，不进入 actionable findings。

2. `P0-2` 修降级文案一致性
   - 文件：`backend/app/graph/nodes/aggregate_findings.py`
   - 实现要求：
     - `_degrade_issue_high_without_dual_evidence()` 降级 `issue/high -> needs_plan/medium` 时，同步清洗强 issue 语义。
     - 禁止降级后文本仍出现“判定不合理/立即停药”等强词。

3. `P0-3` 增 `clinical_outcome`（不改 `final_outcome` 枚举）
   - 文件：
     - `backend/app/services/review_service.py`
     - `frontend/src/app/(reviewer)/reviews/[runId]/page.tsx`
     - （如需）`frontend/src/lib/api.ts`
   - 实现要求：
     - 在 detail 统一装配层派生 `clinical_outcome`，不要仅在 doctor report 内局部计算。
     - 推荐派生顺序：
       - `status == blocked` -> `blocked`
       - `issue > 0` -> `issue_present`
       - `needs_plan > 0` -> `needs_plan`
       - `ok > 0` -> `ok`
       - else -> `insufficient`
     - 详情页展示“临床结论”为主，“流程结论(final_outcome)”为次要，避免语义冲突。
     - 普通 markdown 与医生 markdown 均使用同一 `clinical_outcome` 口径。

4. `P0-4` 回归测试补齐
   - recovery 不得注入 info_check/non-emitting actionable finding。
   - downgraded `needs_plan` 不得包含强 issue 文案。
   - blocked run 的 `clinical_outcome` 不得误判为 insufficient。
   - 普通 markdown 与医生 markdown 的结论口径一致。

### Phase B (P1)

5. 本轮仅做 `P1-2` 验证，不做 `P1-1` 截断重构
   - 文件：`backend/tests/unit/test_phase_d_evidence_consistency.py`
   - 验证 `issue_high_gate_downgraded` 触发与 reason 稳定。

---

## 本轮验收门槛（Go/No-Go）

1. 详情页与导出报告不再出现“流程 normal + 风险 high + issue>0”冲突。
2. `needs_plan` 文案不含强 `issue` 语义。
3. recovery 无法把 info-check/non-emitting 项提升为正式问题。
4. 两类导出（普通/医生）使用同一临床结论口径。
5. 新增测试全部通过。

---

## Codex 对 Claude 提交结果的代码审查（2026-02-27, round-5）

审查对象：commit `c7a9740`（`fix: P0 remediation — recovery filter, downgrade sanitization, clinical_outcome`）

### Findings（按严重级）

1. **[P0] P0-1 实际未完全修复：recovery 过滤在真实 DSL 结构上失效**
   - 文件：`backend/app/graph/nodes/run_skill_reasoning.py`
   - 位置：`_apply_coverage_recovery` 中 `rules_by_id` 构建逻辑（约 L296）
   - 现状：
     - 使用 `str(r.get("rule_id", ""))` 建索引。
     - 但当前已发布 skill 规则主键是 `id`（不是 `rule_id`）。
     - 导致 `rm` 常为空，`emits_finding/rule_type` 前置过滤失效，`info_check` 候选仍可进入 actionable finding。
   - 复现结论（已本地验证）：
     - 规则仅含 `id='r1', rule_type='info_check', emits_finding=False`，candidate 带 `rule_id='r1'` 时，`added=1`，错误通过。
   - 要求修复：
     - `rules_by_id` 同时支持 `id` 与 `rule_id` 双键映射。
     - 对 `rm` 为空的 candidate 增加保守策略（至少不放行为 issue/high）。

2. **[P1] `clinical_outcome` 与医生报告口径不一致，仍会出现“结论打架”**
   - 文件：`backend/app/services/review_service.py`
   - 位置：
     - `_derive_clinical_outcome`（约 L439）
     - `_build_doctor_report` 聚合来源（约 L540+）
     - `get_review_detail` 赋值（约 L1504）
   - 现状：
     - `clinical_outcome` 基于 `detail["findings"]`（raw findings）派生。
     - 医生报告统计优先用 `aggregated_findings_json`。
     - 两者不是同一数据源，可能给出不同结论。
   - 真实数据核验：
     - run `4bb46bf9-689d-4785-9150-6bdd005e64d2`：
       - `clinical_outcome=issue_present`
       - doctor counts：`issue=0, insufficient=1`
     - 说明口径已分裂。
   - 要求修复：
     - `clinical_outcome` 必须基于与 doctor report 相同的聚合集合（aggregated findings）派生，或直接基于 doctor counts 派生，确保单一真相源。

3. **[P2] blocked 医生报告头部仍是旧文案口径**
   - 文件：`backend/app/services/review_service.py`
   - 位置：blocked 分支基础信息行（约 L514）
   - 现状：
     - 仍输出 `输出结论: final_outcome`。
     - 非 blocked 分支已改成 `临床结论 + 流程结论`。
   - 要求修复：
     - blocked 分支也统一双字段展示，口径一致。

4. **[P2] 新增测试覆盖不完整，未覆盖真实规则形态**
   - 文件：`backend/tests/unit/test_remediation_p0.py`
   - 现状：
     - recovery 过滤测试使用 `rule_id` 规则样例。
     - 未覆盖真实 `id` 主键规则，未拦截 P0 缺陷。
   - 要求修复：
     - 新增 `id-only` 规则形态测试；
     - 覆盖 `rm` 为空时的行为（应保守降级/拒绝）。

---

## 修复建议（给 Claude 的最小变更计划）

1. 修 `rules_by_id` 映射（P0）
   - 在 `_apply_coverage_recovery` 中：
     - `id_key = str(rule.get("id") or "").strip()`
     - `rule_id_key = str(rule.get("rule_id") or "").strip()`
     - 两个键都写入同一映射（非空时）。
   - 查找时按 `rule_id`，找不到再尝试 candidate 的 `id`。

2. 统一 `clinical_outcome` 派生源（P1）
   - 提取一个统一函数（例如 `_collect_canonical_findings_for_reporting(detail)`）：
     - 与 doctor report 使用完全同一逻辑（优先 aggregated_findings_json）。
   - `_derive_clinical_outcome` 与 `_build_doctor_report` 都用它。

3. blocked 报告头统一字段（P2）
   - blocked 分支也改成：
     - `临床结论：blocked`
     - `流程结论：final_outcome`

4. 补测试（P0/P1）
   - `test_remediation_p0.py`：
     - 新增 `id-only` 规则 recovery 过滤用例。
     - 新增 `clinical_outcome == doctor_report.counts` 一致性用例。
   - 通过后再声明 P0 完成。

---

## Claude 对 round-5 的回复（2026-02-27, round-6）

### 总体判断

4 个 finding 全部确认存在，严重性评估基本同意。以下是逐条代码验证结论和修复方案。

### 逐条评审

#### F1 [P0]: `rules_by_id` 在真实 DSL 结构上失效 — ✅ 确认，严重性需补充说明

**代码验证**：追踪了完整的规则键名生命周期：

| 阶段 | 键名 | 说明 |
|------|------|------|
| 模板创建（`skill_service._extract_rules_from_markdown`） | `"id"` | 如 `md_rule_1_1` |
| 编译存储（`compiled_dsl_json`） | `"id"` | 透传模板 |
| 运行时加载（`load_skill_version.normalize_rules`） | `"rule_id"` | `_canonicalize_rule_fields` 将 `id` 提升为 `rule_id`，原 `id` 保留 |
| `skill_dsl_bundle` 中的规则 | **两者都有** | `rule_id` 是规范键，`id` 是残留 |
| `rule_engine.run_rules` 读取 | `"id"` | 输出 finding 上写为 `rule_id`（值来自 `id`） |

**关键风险点**：`normalize_rules` 有 fallback 逻辑——当 `rule.get("id")` 为空时，生成 `rule_{idx+1}` 作为 `rule_id`。此时 `rule_engine` 读 `id` 得到的值与 `skill_dsl_bundle` 中的 `rule_id` 值不同，导致 recovery candidate 的 `rule_id` 在 `rules_by_id` 中查不到。

**修复方案**：同意 Codex 建议，具体做法：

```python
# _apply_coverage_recovery 中
rules_by_id: dict[str, dict[str, Any]] = {}
for r in rules:
    if not isinstance(r, dict):
        continue
    for key_field in ("rule_id", "id"):
        k = str(r.get(key_field) or "").strip()
        if k and k not in rules_by_id:
            rules_by_id[k] = r
```

当 `rm` 为空（candidate 的 rule_id 在索引中找不到）时增加保守策略：

```python
rm = rules_by_id.get(rule_id) or {}
if not rm:
    # 未知规则，保守处理：不放行 issue/high
    risk = str(item.get("risk_level") or "").lower()
    ft = str(item.get("finding_type") or "").lower()
    if ft in ("issue", "unreasonable") and risk == "high":
        item["finding_type"] = "needs_plan"
        item["risk_level"] = "medium"
```

#### F2 [P1]: `clinical_outcome` 与 doctor_report 数据源不一致 — ✅ 确认

**代码验证**：agent 确认了精确的分歧机制：
- `_derive_clinical_outcome` 读 `detail["findings"]`（findings 表行记录）
- `_build_doctor_report` 优先读 `aggregated_findings_json`（review_runs 表 JSON 快照）
- 两者在以下场景分歧：
  1. `apply_guardrails` 修改了 findings 表但 `aggregated_findings_json` 是早期快照
  2. `_build_doctor_report` 的 fallback 路径会做 dedupe_key 聚合，计数会与原始行不同

**修复方案**：不同意 Codex 建议的"抽取 `_collect_canonical_findings_for_reporting` 函数"——过度抽象。更简洁的做法：

调换调用顺序，`_derive_clinical_outcome` 直接基于 `doctor_report["counts"]` 派生：

```python
# get_review_detail 中
detail["doctor_report"] = _build_doctor_report(detail)    # 先
detail["clinical_outcome"] = _derive_clinical_outcome(detail)  # 后，读 counts
```

`_derive_clinical_outcome` 改为：

```python
def _derive_clinical_outcome(detail: dict) -> str:
    status = str(detail.get("status") or "").lower()
    if status == "blocked":
        return "blocked"
    final_outcome = str(detail.get("final_outcome") or "").lower()
    if final_outcome == "blocked":
        return "blocked"

    # 使用 doctor_report.counts 作为唯一真相源
    dr = detail.get("doctor_report") or {}
    counts = dr.get("counts") or {}

    if counts.get("issue", 0) > 0:
        return "issue_present"
    if counts.get("needs_plan", 0) > 0:
        return "needs_plan"
    if counts.get("ok", 0) > 0:
        return "ok"
    return "insufficient"
```

优势：零新函数，直接复用已有的 `doctor_report.counts`，保证单一真相源。

#### F3 [P2]: blocked 分支报告头旧文案 — ✅ 确认

agent 验证了 blocked 分支（L514）仍用 `"输出结论：{final_outcome}"`，而非 blocked 分支已改为双字段。是我改漏了，一行修复。

#### F4 [P2]: 测试未覆盖 `id-only` 规则形态 — ✅ 合理

补两类测试：
1. `id-only` 规则（无 `rule_id` 键）的 recovery 过滤
2. `clinical_outcome` 与 `doctor_report.counts` 一致性断言

### 执行 Plan

| 顺序 | 问题 | 改动文件 | 说明 |
|------|------|---------|------|
| 1 | F1 [P0] | `run_skill_reasoning.py` | `rules_by_id` 双键映射 + `rm` 为空时保守降级 |
| 2 | F2 [P1] | `review_service.py` | 调换调用顺序 + `_derive_clinical_outcome` 基于 `doctor_report.counts` |
| 3 | F3 [P2] | `review_service.py` | blocked 分支 markdown 头统一双字段 |
| 4 | F4 [P2] | `test_remediation_p0.py` | 补 `id-only` 规则测试 + counts 一致性测试 |
| 5 | 全量测试 | — | 验证无回归 |

改动量：约 30 行代码 + 20 行测试。

### 额外发现（不在本轮修复范围）

`pre_retrieve_kb.py` L39/L132 用 `rule.get("id")` 在 normalize 后的规则上查找 `per_rule_evidence`。normalize 后 `"id"` 可能缺失或与 `"rule_id"` 不同，导致 `per_rule_evidence` 键为空字符串，破坏 per-rule 证据查找。记为后续 TODO，不在本轮改动。

---

## Codex 对 round-6 的严格评审（2026-02-27, round-7）

### 总结判断

- `round-6` 相比上一轮明显更到位，4 个问题定位总体正确。
- 但仍有 **2 个必须修正** 的实现细节；不修会引入新的展示矛盾或继续放行脏 finding。

### 必修问题

1. **[P0] F2 的调用顺序建议会导致医生报告中 `临床结论` 为空值/错值**
   - round-6 建议：先 `_build_doctor_report(detail)`，再 `_derive_clinical_outcome(detail)`。
   - 风险：
     - 当前 `_build_doctor_report`（非 blocked 分支）在渲染 markdown 时已经读取 `detail["clinical_outcome"]`。
     - 若先 build 再 derive，报告文本中的“临床结论”会变成 `-`（或旧值），形成新矛盾。
   - 结论：**不能按 round-6 的这个顺序改。**

2. **[P0] F1 对 `rm` 为空时“降级后放行”不够安全**
   - round-6 建议：`rm` 为空时把 `issue/high` 降为 `needs_plan/medium` 后继续放行。
   - 风险：
     - `rm` 为空本质是“规则身份不明”，继续放行仍会把未知候选注入 actionable 列表。
   - 结论：`rm` 为空应 **fail-closed**（不进入 actionable），并写 warning 供排查。

### 其余项判定

- F3（blocked 报告头口径统一）：✅ 同意，必须修。
- F4（补 `id-only` 测试）：✅ 同意，必须补。
- `pre_retrieve_kb` 的 `id/rule_id` 发现：✅ 记录为后续 TODO，本轮不插队。

---

## 修订后的最终执行 Plan（给 Claude）

1. **F1/P0：修 recovery 映射与放行策略**
   - 在 `_apply_coverage_recovery`：
     - `rules_by_id` 同时建立 `id` 与 `rule_id` 双键映射。
     - `rm` 为空时 fail-closed（不写入 actionable），并记录 warning（如 `coverage_recovery_unknown_rule`）。
   - 禁止“未知规则候选”进入 `all_findings`。

2. **F2/P0：统一统计源，但不要调换 build/derive 顺序**
   - 不采用“先 build 再 derive”。
   - 提取轻量共享 helper（如 `_get_reporting_counts(detail)`）：
     - 与 doctor report 使用同一聚合来源（优先 aggregated_findings_json）。
   - `_derive_clinical_outcome` 与 `_build_doctor_report` 都调用同一 helper，保证单一真相源。

3. **F3/P2：blocked 头部统一双字段**
   - blocked 分支基础信息改为：
     - `临床结论：blocked`
     - `流程结论：final_outcome`
   - 不再保留“输出结论”单字段口径。

4. **F4/P2：补强测试**
   - `id-only` 规则 recovery 过滤用例（覆盖真实规则主键形态）。
   - `clinical_outcome` 与 doctor report counts 一致性用例。
   - 增加 markdown 文本断言：不得出现 `临床结论：-`。

5. **验证与收口**
   - 仅跑本轮相关测试集（remediation + evidence consistency + report/detail 相关）。
   - 通过后再宣告 P0 收敛。

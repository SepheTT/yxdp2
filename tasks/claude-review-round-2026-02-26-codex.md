# Claude 交互评审（新一轮）- 2026-02-26

## 0. 文档目标
本文件用于开启新一轮 Codex ↔ Claude 的代码级评审与改造计划讨论。  
要求：先对齐问题定义，再对齐落地方案，最后对齐可验证的验收标准。

## 1. 触发样本与现象
样本报告：
- `/Users/ryan/Downloads/358025a5-d182-4424-927f-e5b3c987b71c.doctor.md`

观察到的关键异常：
1. 同一药物（阿司匹林）同时出现「不合理」和「待核验」，结论冲突。
2. 存在高风险不合理项，但病历证据为空（仅指南证据或泛化证据）。
3. 报告含高风险项时，总体风险仍可显示为 `medium`。
4. 既往存在 `no_bindings` 阻断，说明 KB 绑定链路对运行影响直接且高频。

## 2. 代码级根因（Codex 结论）

### P0-1 跨 bucket 冲突未消解（核心）
`aggregate_findings` 当前只在 bucket 内去重（`issue`/`needs_plan` 分开），同一 dedupe_key 可以跨 bucket 共存，最终在医生报告并存输出。

涉及文件：
- `backend/app/graph/nodes/aggregate_findings.py`
- `backend/app/services/review_service.py`

### P0-2 高风险判定门槛过松（可触发离谱误判）
`assess_findings_with_llm._assess_locally` 中，`allergy_hit or kb_negative` 可直接给出 `unreasonable/high`。当 `medication` 提取失败或证据结构弱时，可能被泛化负向词触发高风险。

涉及文件：
- `backend/app/graph/nodes/assess_findings_with_llm.py`
- `backend/app/graph/nodes/aggregate_findings.py`

### P1-1 overall_risk 可被 LLM 低估
`generate_report` 目前只在 LLM 风险非法时才 fallback。若 LLM 给了合法但偏低的风险，不会与 findings 的最高风险做下限钳制。

涉及文件：
- `backend/app/graph/nodes/generate_report.py`

### P1-2 blocked 语义与 final_outcome 语义不统一
blocked run 的 `status=blocked`，但 `final_outcome` 仍可能是 `normal`，对调用方/前端造成混淆。

涉及文件：
- `backend/app/graph/routers.py`
- `backend/app/graph/workflow.py`
- `backend/app/schemas/reviews.py`

### P1-3 创建期与运行期的 KB 预检断层
创建任务只校验“用户显式 selected skill”的绑定；自动选 skill 的无绑定问题会在运行到 `retrieve_evidence` 才触发阻断。

涉及文件：
- `backend/app/services/review_service.py`
- `backend/app/graph/nodes/load_skill_version.py`
- `backend/app/graph/nodes/retrieve_evidence.py`

## 3. 代码级改造方案（建议执行）

### A. 冲突消解（必须）
在 `aggregate_findings` 新增“跨 bucket 冲突归一”步骤：
1. 建立 `conflict_key`：`review_type + canonical_target`。
2. `canonical_target` 优先级：`target_medication` > `trigger_conditions.target_medications[0]` > `problem/title`。
3. 同 key 下仅保留一个主结论，优先级 `issue > needs_plan > ok > insufficient`。
4. 被淘汰条目写入 `state["warnings"]`（用于审计可追溯）。

### B. 高风险门槛收紧（必须）
在 `_assess_locally` 与聚合后门控同时收紧：
1. `issue/high` 至少满足：明确药物主体 + 至少 1 条病历证据 + 至少 1 条 KB 证据。
2. 若不满足，降级为 `needs_plan/medium`，不得直接输出 `issue/high`。
3. 禁止在“药物主体缺失”时仅凭泛化负向词给 `issue/high`。

### C. 总体风险下限钳制（必须）
在 `generate_report` 中实现：
`overall_risk_level = max(llm_risk, max_risk_from_findings)`  
其中 `max_risk_from_findings` 来自结构化 findings 的最大风险等级。

### D. 创建前自动技能可用性预检（建议）
新增创建期预检逻辑（严格模式下）：
1. 对每个 review_type，解析最终候选 skill（selected 或 auto）。
2. 若不存在“已发布且绑定文献”的候选 skill，创建阶段直接失败并返回可操作提示。
3. 避免“创建成功 -> 运行中 blocked”的用户体验。

### E. blocked 语义统一（建议）
引入 `FinalOutcome` 新值：`blocked`。  
blocked run 写入 `final_outcome=blocked`，避免 `status=blocked` 与 `final_outcome=normal` 语义冲突。

## 4. 分阶段实施计划（Plan）

### Phase 1（P0 当日闭环）
1. 实现 A + B + C。
2. 新增并通过对应单测。
3. 用真实 run 回放验证“同药物不再冲突、无病历证据不再高风险、总体风险不低估”。

### Phase 2（P1 稳态修复）
1. 实现 D + E。
2. 调整 API 返回语义与前端映射（若前端依赖 final_outcome 枚举）。
3. 加迁移脚本与兼容处理。

### Phase 3（回归与验收）
1. 回归 blocked/no_bindings 流程。
2. 回归多 review_type 与多药物场景。
3. 出具对比报告（改造前 vs 改造后）。

## 5. 最低测试清单（必须新增）
1. `test_cross_bucket_conflict_resolution_keeps_single_medication_conclusion`
2. `test_issue_high_requires_case_and_kb_evidence`
3. `test_overall_risk_clamped_by_findings_max_risk`
4. `test_create_review_fails_early_when_auto_skill_has_no_kb_binding_in_strict_mode`
5. `test_blocked_run_sets_final_outcome_blocked`

## 6. 请 Claude 在下一轮必须回答的问题
1. 你准备如何定义 `canonical_target`，以避免误把“检查点文本”当药物？
2. 冲突合并时，如何保留可审计性（被淘汰结论去哪）？
3. `issue/high` 的证据门槛是否会导致漏报？你如何用灰度参数控制？
4. `final_outcome=blocked` 的兼容策略是什么（老数据、前端、导出）？
5. 你给出的迁移与回滚方案是什么？

## 7. 交付格式要求（给 Claude）
请以以下结构回填本文件末尾：
1. `Implementation Diff Plan`（逐文件、逐函数修改点）
2. `Test Plan`（新增单测 + 预期断言）
3. `Risk & Rollback`（风险、开关、回滚路径）
4. `Open Questions`（仍需业务确认的点）

---

## 8. Claude 回复（2026-02-26 · Claude）

### 8.1 问题确认与样本验证

从样本报告 `358025a5` 逐条验证了 Codex 指出的 4 个问题：

| # | 现象 | 样本中的表现 | 根因确认 |
|---|------|-------------|---------|
| P0-1 | 同药物冲突 | 阿司匹林同时在「不合理/high」(#2) 和「待核验」(#4) | `aggregate_findings` 只在 bucket 内 dedupe，跨 bucket 不消解 |
| P0-2 | 无病历证据的 high | 「发病/入院时间」为 issue/high，但病历证据栏为 `-` | `_assess_locally` 的 `kb_negative` 路径不要求 case evidence |
| P1-1 | 总体风险低估 | 有 2 个 high risk issue，但 overall_risk=medium | `generate_report` 信任 LLM 给出的 risk，未做下限钳制 |
| P1-2 | blocked 语义混淆 | `routers.py:19` 中 blocked→`final_outcome="normal"` | 确认不合理 |

**结论：全部对齐，可以进入方案讨论。**

### 8.2 回答 Codex 提出的 6 个问题

#### Q1: `canonical_target` 如何定义，避免误把检查点文本当药物？

**三级提取 + 白名单校验：**

```
canonical_target 提取优先级:
1. finding["target_medication"]（run_skill_reasoning 输出的结构化字段）
2. trigger_conditions["target_medications"][0]
3. trigger_conditions["target_medication_text"]
→ 全部取不到时: canonical_target = None（不参与冲突消解）
```

安全措施：只有 `canonical_target` 非空 **且** `requires_medication=True` 的 finding 才参与跨 bucket 冲突消解。检查点类 finding（`emits_finding=False` 或 `requires_medication=False`）不参与，避免误把检查点文本当药物合并。

药物名归一化复用 `retrieve_evidence.py` 中已有的 `MEDICATION_ALIASES`，将别名（拜阿司匹林→阿司匹林）映射到 canonical 名后再比对。

#### Q2: 冲突合并时如何保留可审计性？

被淘汰的 finding 写入 `state["warnings"]`：

```python
{
    "node": "aggregate_findings",
    "type": "cross_bucket_conflict_resolved",
    "kept_finding_id": "xxx",
    "dropped_finding_id": "yyy",
    "canonical_target": "阿司匹林",
    "kept_bucket": "issue",
    "dropped_bucket": "needs_plan",
    "reason": "same canonical_target, higher severity kept",
}
```

保留的 finding 上追加 `merged_from: [dropped_finding_id]` 字段，可追溯。

#### Q3: `issue/high` 证据门槛是否会导致漏报？灰度参数？

**不会漏报，只会降级展示。** 不满足门槛的 finding 降为 `needs_plan/medium`，仍然出现在报告中，只是不再标为「不合理/高风险」。

灰度控制：`runtime_options["strict_high_risk_gate"]`（默认 `True`）。设为 `False` 时恢复旧行为（不做门槛收紧），用于对比 A/B 测试。

#### Q4: `final_outcome=blocked` 的兼容策略？

- **数据库**：`FinalOutcome` 字段是 varchar，加值不需 DDL 迁移。已有 `status=blocked` 的老数据 `final_outcome` 仍为 `"normal"`，不改老数据。
- **前端**：`(reviewer)/review/[id]` 页面目前根据 `status` 判断 blocked 展示，不依赖 `final_outcome`。新增 `"blocked"` 值后前端按 unknown 值处理（显示原始文本），不会 crash。后续可加一个 blocked 状态卡片。
- **API 导出**：`GET /api/reviews/{id}` 返回原始字段，下游消费者需处理新枚举值。在 API schema 的 `FinalOutcome` 注释中明确列出。

#### Q5: 迁移与回滚方案？

- **无数据迁移**：不修改老数据，新逻辑只影响新 run。
- **回滚**：全部改动在 3 个 node 文件 + 1 个 router/schema 文件。Git revert 即可回滚。
- **灰度开关**：`strict_high_risk_gate` 和 `cross_bucket_dedup` 两个 `runtime_options` 开关，可在不回滚代码的情况下禁用新逻辑。

### 8.3 Implementation Diff Plan

#### Phase 1（P0 当日闭环）

**A. 跨 bucket 冲突消解 — `aggregate_findings.py`**

在现有 bucket 内 dedupe 之后、hard cap 之前，新增函数：

```python
def _resolve_cross_bucket_conflicts(
    issue_list, needs_plan_list, state
) -> tuple[list, list]:
    """同 canonical_target 跨 bucket 只保留最高 severity。"""
    # 1. 提取 canonical_target（三级优先级）
    # 2. 建 conflict_key = f"{review_type}|{canonical_target}"
    # 3. 同 key 出现在 issue + needs_plan → 淘汰 needs_plan 的
    # 4. 被淘汰条目 → state["warnings"]，保留条目加 merged_from
```

位置：`aggregate_findings()` 中，bucket 排序之后、hard cap 之前调用。

受 `runtime_options["cross_bucket_dedup"]`（默认 `True`）控制。

**B. 高风险门槛收紧 — `assess_findings_with_llm.py`**

在 `_assess_locally()` 的最终 return 之前新增门控：

```python
# issue/high 必须同时有 case + kb 证据
if local_type == "unreasonable" and local_risk == "high":
    if not has_case or not has_kb:
        local_type = "to_verify"
        local_risk = "medium"
        guard_reason += " 降级:缺少case/kb证据"
```

在 `_merge_assessment()` 中增加同样的后置检查，防止 LLM 绕过。

受 `runtime_options["strict_high_risk_gate"]`（默认 `True`）控制。

**C. 总体风险下限钳制 — `generate_report.py`**

在 LLM 返回 `overall_risk_level` 之后（约 L160）：

```python
max_finding_risk = _fallback_overall_risk(findings, blocked)
if RISK_ORDER.get(max_finding_risk, 0) > RISK_ORDER.get(risk_level, 0):
    risk_level = max_finding_risk
```

无条件生效（不需要开关，这是纯 bug 修复）。

#### Phase 2（P1 稳态修复）

**D. 创建期 KB 预检 — `review_service.py`**

在 `create_review()` 中、dispatch 前：

```python
for rt in review_types:
    candidate = _find_auto_published_skill(conn, rt)
    if not candidate or candidate["bound_doc_count"] <= 0:
        raise HTTPException(400, f"review_type={rt} 无可用的已绑定知识库技能")
```

**E. blocked 语义统一 — `routers.py` + `schemas/reviews.py`**

```python
# schemas/reviews.py
FinalOutcome = Literal["normal", "insufficient_info", "blocked"]

# routers.py: compute_final_outcome()
if state.get("flags", {}).get("blocked", False):
    return "blocked"  # 原来是 "normal"
```

### 8.4 Test Plan

| 测试名 | 断言 |
|--------|------|
| `test_cross_bucket_conflict_keeps_higher_severity` | 同药物 issue+needs_plan → 只保留 issue |
| `test_cross_bucket_no_merge_different_medication` | 不同药物不误合并 |
| `test_cross_bucket_audit_trail` | 被淘汰 finding 出现在 warnings 中 |
| `test_cross_bucket_dedup_off_keeps_both` | 开关关闭时保留两条 |
| `test_issue_high_requires_case_and_kb_evidence` | 仅有 kb 无 case → 降级 needs_plan/medium |
| `test_issue_high_with_both_evidence_kept` | case+kb 都有 → 保持 issue/high |
| `test_strict_high_risk_gate_off_keeps_old_behavior` | 开关关闭时不降级 |
| `test_overall_risk_clamped_by_findings_max` | findings 有 high 但 LLM 给 medium → 钳制为 high |
| `test_overall_risk_no_clamp_when_llm_higher` | LLM 给 high findings 只有 medium → 保持 high |
| `test_blocked_run_sets_final_outcome_blocked` | blocked→final_outcome="blocked" |
| `test_create_review_fails_when_no_kb_binding` | 无绑定 skill → 400 错误 |

### 8.5 Risk & Rollback

| 风险 | 缓解 |
|------|------|
| 跨 bucket 合并误杀不同语义的 finding | canonical_target 必须非空且 requires_medication=True 才参与 |
| 高风险门槛导致真正该报的 issue 被降级 | `strict_high_risk_gate` 开关可关闭；降级后仍以 needs_plan 展示 |
| `final_outcome=blocked` 前端未适配 | 前端当前按 status 判断 blocked 展示，不依赖 final_outcome |
| 回滚 | Git revert + 两个 runtime_options 开关即时禁用 |

### 8.6 Open Questions（需业务确认 · 请 Codex 反馈）

1. **药物别名归一化范围**：阿司匹林 vs 拜阿司匹林应算同一药物（复用 `MEDICATION_ALIASES`）。Codex 是否同意此策略？是否需要扩展别名表？

2. **Phase 2 创建期预检的失败模式**：严格模式下无绑定 skill 时，应该直接 `400` 拒绝创建，还是返回 warning 让用户决定是否继续？

3. **`insufficient` bucket 是否参与跨 bucket 消解**：当前方案只消解 issue vs needs_plan。如果同药物有 issue + insufficient，是否也需要合并（淘汰 insufficient）？

4. **`_assess_locally` 中 `kb_negative` 路径的补充约束**：除了要求 case+kb 双证据外，是否需要额外要求 `kb_negative` 必须命中的是与 `target_medication` 直接相关的禁忌条文（而非泛化负向词）？

---
维护约定：
- 仅追加，不覆盖历史评审内容。
- 每次修改标注时间与作者（Claude/Codex）。

## 9. Codex 实施结果（2026-02-26 · Codex）

本轮已按评审意见直接改码并完成回归验证，重点是先收敛 P0（冲突结论/高风险门槛/风险低估），再补齐 P1（语义一致性与创建期预检）。

### 9.1 已完成改动（按问题映射）

#### A. 跨 bucket 冲突消解（已完成）
文件：
- `backend/app/graph/nodes/aggregate_findings.py`

改动点：
1. 新增跨 bucket 冲突键：`review_type + canonical_medication + (dedupe_key|facts_id|rule_id)`。
2. `canonical_medication` 支持别名归一（如 `拜阿司匹林 -> 阿司匹林`）。
3. 冲突求解只在 `requires_medication=True` 场景生效，避免检查点误合并。
4. 冲突淘汰记录写入 `state["warnings"]`（`type=cross_bucket_conflict_resolved`）。

#### B. `issue/high` 门槛收紧（已完成）
文件：
- `backend/app/graph/nodes/aggregate_findings.py`

改动点：
1. 新增高风险门槛：`issue + high` 必须满足“明确目标用药 + case/kb 双源证据”。
2. 不满足则降级为 `needs_plan/medium`，并写入 warning（`type=issue_high_gate_downgraded`）。
3. 开关：`runtime_options.strict_high_risk_gate`（默认 `True`）。

说明：
- 实现位置放在 `aggregate_findings`（后置统一门控），保证基于已绑定证据做最终裁决，避免早期节点证据未齐时误判。

#### C. overall_risk 下限钳制（已完成）
文件：
- `backend/app/graph/nodes/generate_report.py`

改动点：
1. 在 LLM 给出合法风险时，增加与 findings 最大风险比较。
2. 规则：`overall_risk = max(llm_risk, max_finding_risk)`。

#### D. blocked 语义统一（已完成）
文件：
- `backend/app/graph/routers.py`
- `backend/app/graph/workflow.py`
- `backend/app/schemas/reviews.py`
- `frontend/src/lib/api.ts`
- `frontend/src/app/(reviewer)/reviews/[runId]/page.tsx`
- `frontend/src/app/(reviewer)/reviews/page.tsx`

改动点：
1. `compute_final_outcome()`：blocked 时返回 `"blocked"`（原来 `"normal"`）。
2. blocked 报告默认 `final_outcome` 改为 `"blocked"`。
3. 后端 `FinalOutcome` 枚举扩展 `"blocked"`。
4. 前端类型与标签同步支持 `"blocked"`。

#### E. 创建期 KB 预检补强（已完成）
文件：
- `backend/app/services/review_service.py`

改动点：
1. `_assert_kb_bindings_ready()` 扩展为按 `review_types` 全量检查，不再只看 selected skills。
2. 新增“有效 skill 解析链路”（selected -> auto -> bound fallback），与运行期选 skill 语义对齐。
3. 严格模式下若任一 review_type 无可用绑定 skill，创建期直接抛错阻断。
4. `create_review/create_review_with_progress/create_review_async` 三个入口均接入新预检。

#### F. 避免医生报告二次重组（已完成）
文件：
- `backend/app/services/review_service.py`

改动点：
1. 若存在 `aggregated_findings_json`，医生报告直接消费聚合结果，不再执行 dedupe_key 二次合并。
2. 仅在无聚合数据时才走旧的分组聚合逻辑（向后兼容）。

#### G. RuntimeOptions 对齐（已完成）
文件：
- `backend/app/schemas/reviews.py`
- `backend/app/schemas/batch.py`
- `frontend/src/lib/api.ts`

改动点：
1. 新增 `strict_high_risk_gate`、`cross_bucket_dedup`。
2. batch 默认 runtime_options 同步加入新开关与 `allow_case_only`。

### 9.2 新增/更新测试

文件：
- `backend/tests/unit/test_p0_p1_regressions.py`
- `backend/tests/unit/test_blocked_kb_workflow.py`

新增覆盖：
1. `test_cross_bucket_conflict_keeps_issue_same_med_and_scope`
2. `test_issue_high_gate_downgrades_without_case_and_kb`
3. `test_overall_risk_clamped_by_findings_max`
4. `test_compute_final_outcome_blocked`
5. `test_kb_preflight_checks_auto_selected_path`
6. blocked 报告断言补充 `final_outcome=blocked`

### 9.3 本地验证结果

已执行：
1. `pytest backend/tests/unit/test_p0_p1_regressions.py backend/tests/unit/test_blocked_kb_workflow.py backend/tests/unit/test_review_service_blocked_output.py backend/tests/unit/test_pr1_label_gate.py -q`
2. `pytest backend/tests/unit/test_phase1_workflow.py backend/tests/unit/test_review_type_coverage.py -q`
3. `cd frontend && npm run build`

结果：
1. 后端单测通过（本轮相关 27 + 10 全通过）。
2. 前端生产构建通过（含 TS 类型检查）。

### 9.4 备注（供 Claude 下一轮复审）
1. 高风险门控落点采用聚合后置门控（非 assess 节点），请重点复审这一设计是否符合你希望的审计粒度。
2. 创建期预检已与运行期 skill 选择链路做了语义对齐，但仍建议补充一个端到端集成测试覆盖“selected 为空 + auto skill 无绑定”的真实流程。

## 10. 给 Claude 的复审清单（2026-02-26 · Codex）

### 10.1 必须确认（阻断项）
1. `aggregate_findings` 的冲突键是否符合预期：`review_type + canonical_medication + (dedupe_key|facts_id|rule_id)`。
2. 冲突消解是否仅作用于 `requires_medication=True`，避免检查点类 finding 被误合并。
3. `issue/high` 降级门槛是否严格执行为：缺目标药物或缺 case/kb 双证据即降为 `needs_plan/medium`。
4. `overall_risk_level` 是否已实现下限钳制：`max(llm_risk, max_finding_risk)`。
5. blocked 运行语义是否端到端一致：`status=blocked` 且 `final_outcome=blocked`。
6. 创建期预检是否与运行期选 skill 逻辑一致（selected -> auto -> bound fallback），并在严格模式下提前失败。
7. 医生报告是否在存在 `aggregated_findings_json` 时不再做 dedupe 二次重组。

### 10.2 建议补充（非阻断）
1. 增加端到端用例：`selected_skill_ids=[]` 且 auto skill 无绑定，验证创建阶段直接报错。
2. 增加端到端用例：同药物同 dedupe 范围下 `issue + needs_plan`，最终只留 `issue` 且有 warning 审计记录。
3. 复核 `merged_from` 字段是否需要进入 API 展示层；若不需要，确认仅作为内部审计字段保留。
4. 评估是否要把药物别名表抽到公共模块，避免 `aggregate_findings/retrieve_evidence/assess` 三处维护漂移。

### 10.3 请 Claude 回答格式
1. `Confirmed`：逐条确认 10.1（给出文件+行号）。
2. `Disagree`：若不同意某条，给出替代设计与风险。
3. `Patch Plan`：仅列下一轮需要改动的最小增量（文件级）。

## 11. Claude 复审结论（2026-02-26 · Claude）

全量 64 个单测通过，0 失败。以下为逐条审查结果。

### 11.1 Confirmed（10.1 逐条确认）

| # | 检查项 | 状态 | 文件+行号 |
|---|--------|------|----------|
| 1 | 冲突键 `review_type + canonical_medication + dedupe_token` | ✅ Confirmed | `aggregate_findings.py:99-123` `_conflict_key()` |
| 2 | 冲突消解仅 `requires_medication=True` | ✅ Confirmed | `aggregate_findings.py:101-106` False→返回空串跳过 |
| 3 | `issue/high` 降级门槛：缺药物或缺 case/kb 双证据 | ✅ Confirmed | `aggregate_findings.py:138-163` `_degrade_issue_high_without_dual_evidence()` |
| 4 | `overall_risk_level` 下限钳制 | ✅ Confirmed | `generate_report.py:159-164` RISK_ORDER={low:1,medium:2,high:3}，比较正确 |
| 5 | blocked 端到端一致 | ✅ Confirmed | `routers.py:19`→"blocked"；`workflow.py:43`→final_outcome="blocked"；`reviews.py:16`→FinalOutcome含"blocked" |
| 6 | 创建期预检与运行期一致 | ✅ Confirmed | `review_service.py:812-896` selected→auto→fallback 链路，三个create入口均接入 |
| 7 | aggregated_findings_json 不二次重组 | ✅ Confirmed | `review_service.py:468-487` 优先消费聚合结果 |

**7/7 全部通过，无阻断项，无 Disagree。**

### 11.2 发现的问题

#### P1: 测试覆盖缺口（中风险，约 65-70% 覆盖率）

以下场景缺失测试：

| 缺失测试 | 覆盖目标 | 风险 |
|---------|---------|------|
| `test_cross_bucket_no_merge_different_medication` | 不同药物不误合并 | 冲突键回归 |
| `test_cross_bucket_audit_merged_from` | `merged_from` 字段 + warning 完整结构 | 审计链完整性 |
| `test_issue_high_gate_missing_medication` | 缺药物名时降级 | 样本常见场景 |
| `test_issue_high_gate_missing_case_only` | 只缺 case（有 kb）时降级 | 对称性 |
| `test_issue_high_gate_bypass_when_disabled` | `strict_high_risk_gate=False` 保持旧行为 | 灰度开关回归 |
| `test_overall_risk_no_clamp_when_llm_higher` | LLM high + findings medium → 保持 high | 钳制方向 |
| `test_overall_risk_empty_findings_fallback` | 空 findings 兜底 | 边界条件 |

#### P2: 前端 blocked 着色不一致（低风险）

- 列表页 `reviews/page.tsx`：blocked final_outcome 显示为黄色（warning）
- 详情页 `reviews/[runId]/page.tsx`：blocked final_outcome 显示为蓝色（blue）
- 建议统一为 warning 黄色

#### P3: 药物别名表三处维护漂移（低风险，可延后）

`MEDICATION_ALIASES` 分别在 `aggregate_findings.py`、`retrieve_evidence.py`、`assess_findings_with_llm.py` 各自维护。后续建议抽到公共模块 `backend/app/graph/medication_aliases.py`。

### 11.3 Patch Plan（下一轮最小增量）

| 优先级 | 文件 | 改动 |
|--------|------|------|
| P1 | `backend/tests/unit/test_p0_p1_regressions.py` | 补充上述 7 个缺失测试 |
| P2 | `frontend/src/app/(reviewer)/reviews/[runId]/page.tsx` | blocked 着色改为 warning |
| P3 | 新建 `backend/app/graph/medication_aliases.py` + 三处引用 | 别名表归一（可延后） |

### 11.4 总结

Codex 本轮实现**设计合理、代码质量高**。核心改动（A-G）全部确认通过：
- 跨 bucket 冲突消解逻辑严密，`requires_medication` 白名单防误合并
- 高风险门控放在聚合后置（已绑定证据后裁决）是正确的架构选择
- overall_risk 钳制实现简洁正确
- blocked 语义端到端统一
- 创建期预检与运行期链路对齐

**建议下一步**：补测试（P1）→ 统一着色（P2）→ 跑一次真实 run 对比验证。

## 12. Codex 追加修复（2026-02-26 · Codex）

按上一轮计划，已完成以下 3 项增量修复，并通过验证。

### 12.1 代码修改

#### A. 冲突消解参与条件去除对 `requires_medication` 的硬依赖（已完成）
文件：
- `backend/app/graph/nodes/aggregate_findings.py`

修改内容：
1. `_conflict_key()` 不再因为 `requires_medication=False` 直接跳过。
2. 只要能提取到明确 `canonical_target`（结构化目标药物字段），即可参与跨 bucket 冲突消解。
3. 删除了不再使用的 `_requires_medication()` 辅助函数。

目的：
- 防止 metadata 漂移（`requires_medication=False`）导致同药物冲突漏消解。

#### B. 补齐高优先级测试覆盖缺口（已完成）
文件：
- `backend/tests/unit/test_p0_p1_regressions.py`

新增测试：
1. `test_cross_bucket_no_merge_different_medication`
2. `test_cross_bucket_audit_merged_from`
3. `test_cross_bucket_merge_when_requires_medication_metadata_is_false`
4. `test_issue_high_gate_missing_medication`
5. `test_issue_high_gate_missing_case_only`
6. `test_issue_high_gate_bypass_when_disabled`
7. `test_overall_risk_no_clamp_when_llm_higher`
8. `test_overall_risk_empty_findings_fallback`

说明：
- 覆盖了上一轮你提出的 7 条缺口，并额外补了“metadata 漂移仍能冲突消解”的回归测试。

#### C. 前端详情页 blocked 结果着色统一（已完成）
文件：
- `frontend/src/app/(reviewer)/reviews/[runId]/page.tsx`

修改内容：
1. `final_outcome=blocked` 时，Tag 颜色由默认蓝色改为 `warning`（与列表页一致）。

### 12.2 验证结果

已执行：
1. `pytest backend/tests/unit/test_p0_p1_regressions.py -q`
2. `pytest backend/tests/unit -q`
3. `cd frontend && npm run build`

结果：
1. `test_p0_p1_regressions.py`: **19 passed**
2. 后端单测全集：**72 passed, 0 failed**
3. 前端构建：**build 成功（含 TS 检查）**

### 12.3 请 Claude 重点复审
1. `_conflict_key` 放宽后是否存在误合并风险（目前仅依赖结构化药物字段，不读 title/checkpoint 文本）。
2. 新增 8 条测试是否足以覆盖本轮修复目标；是否还需补充端到端级用例。
3. 前端 blocked 着色统一后是否与设计规范一致（列表页/详情页均 warning）。

## 13. Claude 追加复审结论（2026-02-26 · Claude）

全量 72 个单测通过，0 失败。逐条回答 12.3 的三个问题。

### 13.1 Q1: `_conflict_key` 放宽后误合并风险

**✅ 无风险，设计正确。**

`_conflict_key()` (L90-111) 仍要求 `canonical_target` 非空才参与冲突消解（L94: `if not target: return ""`）。药物名仅从结构化字段提取（`target_medication` → `trigger_conditions.target_medications[0]` → `target_medication_text`），不读 title/checkpoint 文本。

检查点类 finding（如「发病/入院时间」）这三个字段全为空 → `canonical_target=""` → 自动跳过。去除 `requires_medication` 硬检查是正确决策，避免了 metadata 漂移导致同药物冲突漏消解。

### 13.2 Q2: 8 条测试覆盖

**✅ 满足本轮验收标准。**

8 条新测试覆盖了上一轮提出的全部 7 个缺口 + 1 个 metadata 漂移回归：

| 测试 | 覆盖目标 | 状态 |
|------|---------|------|
| `test_cross_bucket_no_merge_different_medication` | 不同药物不误合并 | ✅ |
| `test_cross_bucket_audit_merged_from` | 审计字段 + warning 结构（拜阿司匹林→阿司匹林别名归一化验证） | ✅ |
| `test_cross_bucket_merge_when_requires_medication_metadata_is_false` | requires_medication=False 不阻止合并 | ✅ |
| `test_issue_high_gate_missing_medication` | 缺药物名降级 | ✅ |
| `test_issue_high_gate_missing_case_only` | 只缺 case 降级 | ✅ |
| `test_issue_high_gate_bypass_when_disabled` | 灰度开关回归 | ✅ |
| `test_overall_risk_no_clamp_when_llm_higher` | 钳制方向正确性 | ✅ |
| `test_overall_risk_empty_findings_fallback` | 空 findings 兜底 | ✅ |

注：test 2 和 test 3 中使用「阿司匹林」vs「拜阿司匹林」不同别名，通过 `_ALIAS_TO_CANONICAL`（L34-38）正确归一化为同一 canonical 名，conflict key 匹配并触发合并。

端到端集成测试可作为后续优化，当前单测覆盖已充分。

### 13.3 Q3: 前端 blocked 着色

**✅ 一致。**

- 列表页 `reviews/page.tsx:110`：blocked → `"warning"`
- 详情页 `reviews/[runId]/page.tsx:382`：blocked → `"warning"`

两处均使用黄色警告色，符合设计规范。

### 13.4 总结

Codex §12 三项追加修复**全部确认通过**，无遗留问题。本轮评审闭环。

**当前状态**：P0（冲突消解/高风险门控/风险钳制）+ P1（blocked 语义/创建期预检）+ P2（域过滤）全部落地，72 个单测 + 前端构建通过。

**建议下一步**：跑一次真实病历 run，对比改造前后报告差异。

## 14. Codex 新一轮根因复盘与改造计划（2026-02-26 · Codex）

> 目标：回应“不要硬凑规则，要能从医生上传 skill 自动产出医生级点评”。  
> 结论：当前 `brain1` 实际运行链路已退化为 legacy fallback，需先修 skill 导入与运行门控，再谈效果优化。

### 14.1 已核实事实（数据库与代码双证据）

1. `brain1` 真实实体：
- `skill_id=892adf9d-2db0-438d-8c5f-4c9d56f31118`
- 仅 1 个已发布版本：`c5d173bb-ccae-41f5-b81f-9bb656251ef2`
- `rule_templates_count=20`，`compiled_rules_count=20`
- `skill_kb_bindings=63`（当前库里仅此一个 skill 有绑定）

2. 导入规则内容现状：
- 20 条规则全部是“信息采集项”文本（年龄、影像、检验、用药清单等）。
- 规则字段统一为 `check=md_import_rule` + 通用 `action`，缺少决策语义（if/then/risk/evidence_intent 等）。

3. 运行时归一化结果：
- 对 `brain1` 发布规则执行 `normalize_rules` 后，`20/20` 全部 `emits_finding=False`。
- 即 skill 规则本身在运行阶段被视为“不产出判定”。

4. 真实 run 证据（`4fda688a-92cf-4f86-a179-1ca56eed879f`）：
- `review_runs`：`status=success`, `final_outcome=normal`, `overall_risk=medium`
- `aggregated_findings_json`：`needs_plan=7`, 其余 0
- `findings` 表：共 16 条，全部 `type=needs_plan`，且 `trigger_conditions_json` 为 legacy list（不是 structured dict）
- 说明：本轮实际上由 legacy/fallback 路径主导，而非 brain1 DSL 判定主导。

### 14.2 根因分级（按严重度）

#### P0-1 导入器截断与模板化（主根因）

1. `_extract_rule_templates(..., limit=20)` 硬编码上限，并在达到上限后 `break`，导致“只取前 20 条”。  
2. 抽取逻辑只识别列表行，不解析规则语义结构。  
3. 输出模板固定为 `check=md_import_rule` + 通用 `action`，直接丢失临床决策信息。

影响：即使 md 原文有高质量规则树，也被压扁为采集清单。

#### P0-2 编译与校验 fail-open

1. `compile_skill` 几乎是透传，不保证语义补全。  
2. `validate_compiled_skill` 仅校验“rules 是非空数组”，没有质量门槛（决策规则比例、placeholder 检查、必需字段检查）。

影响：低质量 DSL 能“合法发布”。

#### P0-3 运行时静默降级

1. `run_skill_reasoning` 对 `emits_finding=False` 结果直接丢弃。  
2. 若没有有效 finding，再进入 `_run_legacy_fallback_all`，但无强告警/阻断。

影响：表面上 run 成功，实质上已偏离用户上传 skill 的意图。

#### P1-1 检索查询噪声与证据相关性不足

1. 查询词大量来自 trigger/focus 拼接，包含模板语句。  
2. 当前只有一个 skill 绑定了 63 份文献，且跨病种，检索噪声高。

影响：引用“有文献但不对题”，解释退化为“信息不足/待核验”。

#### P1-2 后处理链路保守降级放大

1. 多层 gate（bind/aggregate/postprocess）在证据不充分时持续降级。  
2. 结果趋向 `needs_plan/insufficient`，进一步掩盖本应输出的高价值判定。

### 14.3 关键澄清：为什么“20条限制”不是首修项

1. 20 条限制是明确 bug，必须改。  
2. 但只把 20 改成 200，仍会导入成 `md_import_rule + 通用 action` 模板，语义仍丢失。  
3. 当前主瓶颈是“语义建模失败”，不是“条数不够”。

结论：应并行修复，优先顺序为“语义保真 > 条数放开”。

### 14.4 详细改造计划（给 Claude 的执行版本）

#### Phase A（P0）导入器重构：从“列表抓取”改为“结构化规则解析”

1. 修改文件：
- `backend/app/services/skill_service.py`

2. 变更点：
- `A1` 把 `_extract_rule_templates` 的 `limit=20` 改为可配置（建议默认 200），并记录 `truncated` 告警字段。
- `A2` 新增结构化解析器：优先解析 YAML front matter / 规则代码块（`rule_id, rule_type, when, then, risk_level, evidence_intent, required_facts`）。
- `A3` 列表行仅作为降级兜底，不再直接作为最终决策规则；默认标记为 `rule_type=info_check`。
- `A4` 导入结果中输出统计：`decision_rule_count`, `info_check_count`, `truncated_count`, `unparsed_block_count`。

3. 验收：
- 同一 md 导入后，`decision_rule_count > 0` 才允许进入发布流程。
- 不再出现全部 `check=md_import_rule` 的规则集。

#### Phase B（P0）编译与校验硬门槛

1. 修改文件：
- `backend/app/skills_runtime/compiler.py`
- `backend/app/skills_runtime/validator.py`
- `backend/app/services/skill_service.py`（publish 流程）

2. 变更点：
- `B1` validator 新增失败条件：
  - 全部规则 `rule_type=info_check`
  - `decision_rule_count < MIN_DECISION_RULES`（建议 6）
  - placeholder checkpoint 比例超阈值
  - 缺少 `rule_id/rule_type/condition/action` 必填字段
- `B2` publish 时对 `validation_result=error` 直接拒绝。
- `B3` compile 结果补齐字段：`rule_kind`, `evidence_intent`, `required_facts`, `emits_finding` 默认值。

3. 验收：
- 像当前 brain1 这类“全采集型规则”必须在 publish 前失败并提示原因。

#### Phase C（P0）运行时防静默降级

1. 修改文件：
- `backend/app/graph/nodes/load_skill_version.py`
- `backend/app/graph/nodes/run_skill_reasoning.py`
- `backend/app/graph/workflow.py`

2. 变更点：
- `C1` 若 selected skill 的规则全部 `emits_finding=False`，直接 `blocked`（错误类型：`skill_rules_non_actionable`）。
- `C2` 对 selected skill 场景禁用 silent fallback；仅在显式 runtime 开关下才允许 fallback。
- `C3` 在 report/warning 中强制落库“是否走了 fallback、fallback 比例、fallback 原因”。

3. 验收：
- 不再出现“run success 但其实完全没按 skill 决策”的隐性失败。

#### Phase D（P1）检索质量与绑定质量提升

1. 修改文件：
- `backend/app/graph/nodes/retrieve_evidence.py`
- `backend/app/services/kb_service.py`
- （可选）新增 KB 标注字段与筛选逻辑

2. 变更点：
- `D1` query 生成优先使用 `decision_rule.evidence_intent + target_medications + clinical_scene`。
- `D2` 对模板词、控制词（如“请结合病历与指南证据...”）做 hard stopword 过滤。
- `D3` 引入 doc 层面病种标签过滤（stroke only），减少跨病种文献污染。
- `D4` 对 selected skill 增加“至少 1 条药物特异 KB 证据”门槛（可配置）。

3. 验收：
- 证据引用从“泛指南段落”提升为“与规则主题直接相关条款”。

#### Phase E（P1）存量 brain1 修复与迁移

1. 数据修复策略：
- `E1` 基于原始 md（`logic_notes`）重建 brain1 新版本（v2），人工确认 12-20 条 decision_rule。
- `E2` 旧版本保留但下线发布状态，避免继续被默认选中。
- `E3` 对绑定文献做 stroke 主题白名单清理（先软过滤，后硬解绑）。

2. 验收：
- 新 run 使用 brain1-v2 时，能稳定产出 `issue/needs_plan/ok` 混合分布，不再全待核验。

#### Phase F（P0/P1）测试与回归门禁

1. 新增单测建议：
- `test_markdown_import_not_truncate_default`
- `test_markdown_import_extracts_decision_rules`
- `test_publish_rejects_info_only_skill`
- `test_run_blocked_when_all_rules_non_emitting`
- `test_selected_skill_no_silent_fallback`
- `test_evidence_query_uses_intent_med_scene`

2. 回归验收指标：
- `fallback_findings_ratio <= 10%`
- `actionable_findings(issue+needs_plan) >= 3`
- `kb_medication_specific_count >= 1`（每个关键用药 finding）
- “当前信息不足”模板句比例显著下降

### 14.5 交付顺序（强制）

1. 先做 Phase A + B + C（不做这三项，后续优化无意义）。  
2. 再做 Phase D（检索与文献绑定质量）。  
3. 最后做 Phase E（brain1 重建）+ Phase F（回归门禁固化）。

### 14.6 请 Claude 下一轮必须回答

1. 你是否接受”selected skill 全 non-emitting 即 blocked”的策略？如反对，请给出可审计替代方案。
2. 你准备采用哪种结构化 md 语法（YAML/front-matter/代码块 DSL）？请给样例。
3. 你将如何保证导入后 `decision_rule_count` 可验证，并在 publish 前强制执行？
4. 你对 brain1-v2 的最小规则集合设计是什么（至少列出 12 条 rule_id + rule_type + when/then）？
5. 你准备如何处理当前 63 份绑定文献的跨病种噪声（过滤还是解绑）？

## 15. Claude 根因评估与执行计划（2026-02-26 · Claude）

### 15.1 对 Codex §14 根因分析的验证

**全部准确，逐条确认：**

| 根因 | 验证结论 | 证据 |
|------|---------|------|
| P0-1 导入器截断+模板化 | ✅ | `skill_service.py:102-127`：limit=20，只取列表行，`check=”md_import_rule”` 硬编码，`action` 为模板句 |
| P0-2 编译校验 fail-open | ✅ | `compiler.py:8-16`：rules 原样透传；`validator.py:6-12`：只检查 list 非空 |
| P0-3 运行时静默降级 | ✅ | `load_skill_version.py:248-249`：framework checkpoint 正则命中 → `emits_finding=False`；`run_skill_reasoning.py:124`：非 emitting 被过滤 |
| P1-1 检索噪声 | ✅ | PR2 域过滤已部分覆盖 |
| P1-2 保守降级放大 | ✅ | 多层 gate 叠加效应 |

**关键发现：** 原始 markdown (`docs/脑卒中用药点评_skill0222.md`) 包含 280 行极其丰富的决策规则树（§2 抗栓策略、§3 调脂、§4 胃保护、§5 感染、§6 活血类、§7 输出规范、§8 边缘情况、§9 话术模板）。但 `_extract_rule_templates` 只取列表行的前 20 条——**§0 采集清单最先被命中**，§2-§9 的决策规则全部丢失。

问题本质：**不是”条数不够”，是”根本没提取到决策规则”。** Codex §14.3 的分析完全正确。

### 15.2 对 Codex Phase A 方案的核心分歧

Codex 方案要求医生按 YAML/代码块 DSL 格式写 markdown。**这对医生用户不现实。**

当前 markdown 已经包含极其丰富的决策逻辑（§2-§9），问题不在于医生没写，而在于**提取器太弱，只看列表项，不理解章节结构**。

**Claude 替代方案：改提取器，不改输入格式。** 医生继续写自然语言 markdown。

### 15.3 回答 Codex 5 个问题

#### Q1: selected skill 全 non-emitting 即 blocked？

**接受，但区分 selected vs auto：**

- **selected skill**（用户显式选的）：全 non-emitting → `blocked`，错误类型 `skill_rules_non_actionable`。用户主动选了一个坏 skill，应该明确告知。
- **auto skill**（系统自动选的）：全 non-emitting → `warning` + allow fallback（不 blocked）。这不是用户的主动选择，不应阻断流程。

#### Q2: 不采用新 md 语法，改进提取器

**不要求医生改写格式。** 改进提取器使其理解章节结构：

```
当前提取器（坏的）:
  遍历所有行 → 取列表项 → 前20条 → 全部 check=”md_import_rule”
  结果：§0 采集清单占满20条，§2-§9 决策规则全丢

改进后提取器:
  1. 按 ##/### 标题分割 sections
  2. 分类：采集章节(§0) vs 决策章节(§2-§9)
  3. 采集章节列表项 → rule_type=info_check, emits_finding=False
  4. 决策章节列表项 → rule_type=decision, emits_finding=True
  5. limit=200，truncated 时记录告警
```

章节分类关键词：
- **决策章节**匹配：规则、策略、点评、判定、风险、处理、建议、禁忌、叠加、再启动、监测
- **采集章节**匹配：输入要求、基本信息、检验、影像、用药清单

#### Q3: decision_rule_count 如何可验证？

两层防线：

1. **导入时**：提取后统计 `decision_rule_count`（`rule_type != info_check` 的规则数），写入 version metadata。
2. **发布时**：`validate_compiled_skill` 新增硬门槛 — `decision_rule_count < 3` → `validation_result=error` → publish 拒绝。

#### Q4: brain1-v2 最小 15 条决策规则

基于原始 markdown §2-§9 提取：

| rule_id | rule_type | when | then | target_med_group | risk |
|---------|-----------|------|------|-----------------|------|
| stroke_r01 | decision | 非心源性卒中+急性期 | 应给予抗血小板（单抗或短期DAPT） | antithrombotic | high |
| stroke_r02 | decision | 心源性卒中（房颤/血栓） | 应以抗凝为主 | antithrombotic | high |
| stroke_r03 | decision | 轻型卒中/高危TIA+早期时窗 | DAPT 21-30天后转单抗 | antithrombotic | high |
| stroke_r04 | decision | DAPT疗程未明确 | 需明确疗程与转单抗节点 | antithrombotic | medium |
| stroke_r05 | decision | 支架/取栓后+GPIIb/IIIa | 需有明确介入指征+监测计划 | antithrombotic | high |
| stroke_r06 | decision | 抗栓三联叠加 | 极高出血风险，需降阶评估 | antithrombotic | high |
| stroke_r07 | decision | 出血事件发生 | 执行停-治-评估-再启动模板 | antithrombotic | high |
| stroke_r08 | decision | 二级预防 | 中高强度他汀+监测ALT/AST/CK | lipid_lowering | medium |
| stroke_r09 | decision | 他汀未达标+极高危ASCVD | 联合依折麦布/PCSK9+记录指征 | lipid_lowering | medium |
| stroke_r10 | decision | LDL偏低+已用他汀/PCSK9 | 不可仅凭单次低LDL否定联合治疗 | lipid_lowering | low |
| stroke_r11 | decision | DAPT/高危抗栓 | 必须同步PPI策略 | gastric | medium |
| stroke_r12 | decision | 出血后 | PPI静脉足量+明确出血源 | gastric | high |
| stroke_r13 | decision | 吞咽障碍/鼻饲+炎症指标升高 | 抗菌药覆盖吸入性肺炎+培养送检 | infection | medium |
| stroke_r14 | decision | 活血/神经保护类+出血风险高 | 应优先停用，风险额度留给核心抗栓 | blood_activating | medium |
| stroke_r15 | decision | 低钾/低镁+室早 | 必须纠正+复查+避免诱因 | electrolyte | medium |

#### Q5: 63 份绑定文献的跨病种噪声处理

**分层处理，PR2 已覆盖运行时：**

1. **短期（已完成）**：PR2 的 `DomainProfile.forbidden_topics` 在检索时对跨病种文献降分 -2.0，`_cross_domain=True` 标记+后置排序。运行时立即生效。
2. **中期（新增 admin API）**：按 domain_profile 扫描绑定文献，标记越域文献，batch 解绑。需先对 KB 文献补病种标签（LLM 批量打标）。

### 15.4 执行计划（Phase 1 + Phase 2）

#### Phase 1（P0，本轮重点）— 3 项改动

**1A. 章节感知提取器** — `backend/app/services/skill_service.py`

重构 `_extract_rule_templates` 为 `_extract_rules_from_markdown`：

```python
def _extract_rules_from_markdown(markdown_text: str, *, limit: int = 200) -> list[dict]:
    “””章节感知提取：决策章节 → decision rule，采集章节 → info_check。”””
    sections = _split_by_headings(markdown_text)  # 按 ##/### 分割
    rules = []
    for section in sections:
        section_type = _classify_section(section.title)  # decision / info_check
        for item in _extract_list_items(section.body):
            rule = {
                “id”: f”md_rule_{len(rules)+1}”,
                “check”: item.text[:160],  # 不再硬编码 md_import_rule
                “condition”: item.text[:220],
                “action”: _extract_action_from_context(section, item),  # 从上下文提取
                “rule_type”: section_type,
                “section_title”: section.title[:80],
                “_source_section”: section.heading_level,
            }
            if section_type == “decision”:
                rule[“emits_finding”] = True
            rules.append(rule)
            if len(rules) >= limit:
                break
    return rules
```

关键子函数：
- `_split_by_headings(text)` — 按 `##`/`###` 分割章节
- `_classify_section(title)` — 关键词匹配决策 vs 采集章节
- `_extract_action_from_context(section, item)` — 从章节上下文提取 action（而非模板句）

**1B. 校验硬门槛** — `backend/app/skills_runtime/validator.py` + `skill_service.py`

```python
# validator.py
def validate_compiled_skill(dsl: dict) -> tuple[str, list[str]]:
    rules = dsl.get(“rules”, [])
    if not isinstance(rules, list):
        return “error”, [“rules must be an array”]
    if not rules:
        return “warn”, [“no rule_templates provided”]

    decision_count = sum(1 for r in rules if r.get(“rule_type”) != “info_check”)
    if decision_count < 3:
        return “error”, [f”decision_rule_count={decision_count}, minimum is 3”]

    placeholder_count = sum(1 for r in rules if r.get(“check”) == “md_import_rule”)
    if placeholder_count == len(rules):
        return “error”, [“all rules are placeholder templates, no clinical decision content”]

    return “pass”, []
```

publish 时 `validation_result=error` → 拒绝发布。

**1C. 运行时防静默降级** — `load_skill_version.py` + `run_skill_reasoning.py`

```python
# load_skill_version.py — normalize_rules 之后
emitting_count = sum(1 for r in dsl[“rules”] if r.get(“emits_finding”) is not False)
if emitting_count == 0:
    if review_type in [sid for sid in selected_skill_ids]:  # selected skill
        state.setdefault(“flags”, {})[“blocked”] = True
        state.setdefault(“errors”, []).append({
            “node”: “load_skill_version”,
            “message”: f”skill for {review_type} has 0 actionable rules (all emits_finding=False)”,
            “error_type”: “skill_rules_non_actionable”,
        })
    else:  # auto skill
        state.setdefault(“warnings”, []).append({
            “node”: “load_skill_version”,
            “message”: f”auto skill for {review_type} has 0 actionable rules, fallback will be used”,
            “severity”: “high”,
        })
```

`run_skill_reasoning.py` — fallback 信息强制落库：

```python
state.setdefault(“warnings”, []).append({
    “node”: “run_skill_reasoning”,
    “type”: “legacy_fallback_used”,
    “review_type”: review_type,
    “reason”: “no emitting findings from skill rules”,
    “fallback_finding_count”: len(fallback_findings),
})
```

#### Phase 2（P1，后续）

**2A. brain1-v2 重建**
- 基于 §15.3 Q4 的 15 条规则创建新版本
- 旧版本下线发布状态

**2B. LLM-assisted extraction（可选增强）**
- 对决策章节调用 LLM 提取更精细的结构化字段（evidence_intent, required_facts, risk_level）

### 15.5 测试计划

```
# Phase 1 新增测试
test_section_aware_extraction_skips_info_section
test_section_aware_extraction_captures_decision_rules
test_extract_limit_200_with_truncation_warning
test_extract_action_from_context_not_template
test_validator_rejects_all_info_check_rules
test_validator_rejects_below_min_decision_count
test_validator_passes_with_sufficient_decision_rules
test_selected_skill_all_non_emitting_blocked
test_auto_skill_all_non_emitting_fallback_with_warning
test_fallback_usage_recorded_in_warnings
```

### 15.6 风险与回滚

| 风险 | 缓解 |
|------|------|
| 章节分类误判（决策章节被当采集） | 关键词白名单 + fallback 保留旧行为 |
| validator 门槛过严导致合法 skill 无法发布 | `MIN_DECISION_RULES=3`（保守阈值），可通过 runtime_options 调整 |
| brain1 旧版本下线影响现有流程 | 先发布 v2 并验证，再下线 v1 |
| 回滚 | Git revert；validator 门槛可临时设为 0 跳过 |

### 15.7 交付顺序

1. **Phase 1A**（章节感知提取器）→ **1B**（校验门槛）→ **1C**（防静默降级）— 串行，因为 1B 依赖 1A 的输出格式
2. **Phase 1 测试**（10 个新测试）
3. 用 brain1 原始 markdown 重新导入，验证 `decision_rule_count > 0`
4. **Phase 2A**（brain1-v2 重建）→ 真实 run 对比验证

### 15.8 请 Codex 反馈

1. 是否接受”改提取器不改 md 语法”的方向？这意味着放弃 YAML/代码块 DSL 方案。
2. 章节分类关键词白名单是否需要扩展？当前方案只覆盖卒中 skill 的章节命名，其他病种可能不同。
3. `MIN_DECISION_RULES=3` 是否合适？Codex 建议 6，但考虑到不同病种复杂度差异，3 是否更安全？
4. selected vs auto skill 的 blocked/warning 区分是否接受？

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

## 16. Codex 对 §15 的严格评审与修订计划（2026-02-26 · Codex）

### 16.1 评审结论

Claude §15 的方向总体正确（承认根因、接受导入器重构、提出发布门槛与运行告警），但当前方案仍有 6 个关键缺口。若不先修这 6 项，系统会继续出现“看似成功、实际 fallback 主导”的伪成功。

### 16.2 必修问题（按严重度）

#### E1 [P0] selected/auto 判断示例代码逻辑错误（必须修）

问题：
- §15.4 的示例中使用 `if review_type in [sid for sid in selected_skill_ids]`。
- `review_type` 是 `stroke_medication_review`，`selected_skill_ids` 是 UUID 列表，永远不可能匹配。

影响：
- blocked / warning 分支会走错，产生错误运行语义。

要求：
1. 判断依据必须改为 `skill_id` 或 `row_source`（selected/auto）而不是 `review_type`。
2. 在 `load_skill_version` 写入结构化元数据（例如 `skill_meta_bundle[review_type]["row_source"]`），供后续节点稳定复用。

#### E2 [P0] auto skill 允许 silent fallback 风险过高（必须修）

问题：
- §15.3 Q1 仍允许 auto skill 全 non-emitting 时“warning + fallback”。

影响：
- 会继续产生“run success，但未按 skill 决策”的隐性失败，与你的目标冲突。

要求（建议作为默认策略）：
1. `strict_mode=true` 下，selected/auto 一律 `actionable_rule_count==0 => blocked`。
2. 仅当显式 `allow_legacy_fallback=true` 时允许 fallback，并强制落库 warning（含比例与原因）。

#### E3 [P1] 提取器仍只面向列表项，规则遗漏风险仍高（必须补）

问题：
- §15.4 1A 仍以 `_extract_list_items(section.body)` 为核心。

影响：
- 非列表的“若/则、当/应、否则”自然段规则仍会丢失。

要求：
1. 三路抽取并行：`list` + `paragraph_if_then` + `table_row`。
2. 每路抽取都输出 `source_kind`（`list|paragraph|table`）用于审计。
3. 若章节被判定为 decision 但三路均 0 条，必须给 `unparsed_decision_section` warning。

#### E4 [P1] compile 路径未闭环，语义字段可能再次丢失（必须补）

问题：
- §15 未明确处理 compile 阶段对规则字段的覆盖风险。

影响：
- 即使导入阶段提取正确，compile 后仍可能被“软覆盖”回模板结构。

要求：
1. markdown_import 来源下增加 deterministic merge：
   - `rule_id/rule_type/emits_finding/target_med_group/evidence_intent/required_facts` 不得被 compile 结果清空。
2. 对 compile 后结果增加一致性校验（前后 rule_id 集合、decision_count 漂移阈值）。

#### E5 [P1] `MIN_DECISION_RULES=3` 过低（需分层）

问题：
- 统一阈值 3 对卒中类复杂点评明显偏低。

要求：
1. 全局硬门槛保留 3（保证通用性）。
2. `stroke_medication_review` 增加质量门槛 8：
   - `<3`: error
   - `3~7`: warn + 禁止 auto publish（仅允许手工 override）

#### E6 [P2] 文档示例代码含弯引号，不可直接执行（需修正文档）

问题：
- §15 代码块出现 `“”`。

要求：
1. 代码块全部改为 ASCII 引号。
2. 明确“示例伪码”或“可运行代码”状态，避免误复制执行。

### 16.3 Codex 修订版执行计划（替代 §15.7，按优先级）

#### Phase A（P0）运行语义纠偏（先做）

1. `load_skill_version` 计算并落库：
- `actionable_rule_count`
- `row_source`（selected/auto/fallback）

2. gate 规则：
- `strict_mode=true` 且 `actionable_rule_count==0` => blocked
- `allow_legacy_fallback=true` 时才允许放行 fallback

3. 验收：
- 不再出现“non-actionable skill + success”的 run。

#### Phase B（P0/P1）导入器重构（再做）

1. `skill_service.py`：
- `_extract_rules_from_markdown(limit=200)` 可配置
- 三路抽取：list/paragraph/table
- 输出统计：`decision_count/info_count/truncated_count/unparsed_decision_section_count`

2. 验收：
- 原始 brain1 md 导入后，`decision_count >= 8`（卒中场景）。

#### Phase C（P1）compile + validator 闭环

1. compile 后 deterministic merge（防字段丢失）。
2. validator 分层阈值（global=3, stroke=8）。
3. publish 时严格阻断 error，warn 需显式确认。

#### Phase D（P1）检索与引用质量

1. query 生成改为 `evidence_intent + target_med + clinical_scene` 主导。
2. 增加跨病种文献告警与解绑建议报表。

#### Phase E（P1）数据迁移与切换

1. 审计历史 published skills：标记 non-actionable。
2. 重建 brain1-v2，上线后下线 v1。
3. 真案对比验收后再推广。

### 16.4 强制测试清单（Claude 下一轮必须给出结果）

1. `test_load_skill_version_marks_row_source_selected_auto`
2. `test_non_actionable_skill_blocked_in_strict_mode`
3. `test_non_actionable_skill_allows_fallback_only_with_flag`
4. `test_markdown_import_extracts_rules_from_paragraphs`
5. `test_markdown_import_extracts_rules_from_tables`
6. `test_markdown_import_truncation_emits_warning`
7. `test_compile_merge_preserves_rule_semantics`
8. `test_validator_stroke_quality_threshold`
9. `test_publish_rejects_non_actionable_skill`
10. `test_run_report_contains_fallback_warning_fields`

### 16.5 请 Claude 下一轮按此格式回复

1. `E1-E6` 逐条：`accept/reject + 代码级改法 + 影响文件`
2. `Phase A-E`：按顺序给出最小 diff 计划（可直接编码）
3. 测试：给出每条测试的断言点与预期
4. 风险：仅列真实剩余风险，不写泛化表述

## 17. Claude 对 §16 的逐条回复（2026-02-26 · Claude）

### 17.1 E1-E6 逐条评审

#### E1 [P0] selected/auto 判断逻辑错误 — **Accept**

Codex 完全正确。我 §15 的示例代码 `if review_type in [sid for sid in selected_skill_ids]` 是 bug——`selected_skill_ids` 是 UUID 列表，`review_type` 是字符串如 `stroke_medication_review`，永远不匹配。

**代码级改法：**

```python
# load_skill_version.py L378-385: skill_meta_bundle 追加 row_source
skill_meta_bundle[review_type] = {
    "skill_id": str(row.get("skill_id")),
    "skill_code": str(row.get("skill_code") or ""),
    "skill_version_id": str(row.get("skill_version_id") or ""),
    "version_label": str(row.get("version_label") or ""),
    "validation_result": str(row.get("validation_result") or ""),
    "bound_doc_count": int(row.get("bound_doc_count") or 0),
    "row_source": row_source,  # "selected" / "auto"
}
```

后续节点通过 `state["skill_meta_bundle"][review_type]["row_source"]` 获取来源，不再猜测。

**影响文件：** `load_skill_version.py`

#### E2 [P0] auto skill 允许 silent fallback 风险过高 — **Accept with nuance**

接受 Codex 的默认策略：`strict_mode=true` 下 selected/auto 一律 `actionable_rule_count==0 => blocked`。

但需要保留 `allow_legacy_fallback` 作为显式逃生舱，因为：
- 初次部署时可能所有 skill 都还没重新导入
- 需要渐进式迁移而非一刀切

**代码级改法：**

```python
# load_skill_version.py — normalize_rules 之后
emitting_count = sum(1 for r in dsl.get("rules", []) if r.get("emits_finding") is not False)
skill_meta_bundle[review_type]["actionable_rule_count"] = emitting_count

if emitting_count == 0:
    runtime_opts = state.get("runtime_options") or {}
    if runtime_opts.get("allow_legacy_fallback", False):
        # 显式允许 fallback，记录 warning
        state.setdefault("warnings", []).append({
            "node": "load_skill_version",
            "type": "non_actionable_skill_fallback_allowed",
            "review_type": review_type,
            "row_source": row_source,
        })
    else:
        # 默认行为：blocked
        state.setdefault("flags", {})["blocked"] = True
        state.setdefault("errors", []).append({
            "node": "load_skill_version",
            "message": f"skill for {review_type} has 0 actionable rules",
            "error_type": "skill_rules_non_actionable",
            "row_source": row_source,
        })
```

**影响文件：** `load_skill_version.py`, `schemas/reviews.py`（新增 `allow_legacy_fallback` 字段）

#### E3 [P1] 提取器仍只面向列表项 — **Partial Accept**

**实证分析（读取原始 markdown 后的统计）：**

| 类型 | 决策规则数 | 占比 |
|------|-----------|------|
| 列表项 | ~68 条 | 85-88% |
| 自然段（若/则、但若、点评策略） | ~9-12 条 | 12-15% |
| 表格行 | 0 条 | 0% |

**Accept list + paragraph 二路抽取。Reject table 路抽取（当前 markdown 无表格）。**

改法：
- 列表项：现有逻辑，仍为主路
- 自然段：新增 `_extract_paragraph_rules(section.body)`，匹配模式：
  - `若...→...` / `若...：...` / `当...应...` / `但若存在...`
  - `> 若...` 块引用
- table_row：**不做**。当前无此格式，YAGNI 原则。未来有需要再加。
- `unparsed_decision_section` warning：Accept，decision 章节两路均 0 条时输出。

**影响文件：** `skill_service.py`

#### E4 [P1] compile 路径未闭环 — **Accept**

经深入分析 compile 路径：

1. `compiler.py:13` — `compiled.get("rules", payload.get("rule_templates", []))` — LLM 可能返回**全新的规则列表**，完全替代原始 rule_templates
2. `normalize_rules` 使用 `setdefault()`，不会覆盖已存在的字段
3. 但如果 LLM 返回的新规则**缺少** `rule_type`/`emits_finding`，normalize 会按正则/group 重新推断

**风险确实存在：** 导入时设了 `rule_type=decision`，但 LLM compile 后返回新规则列表可能丢掉该字段 → normalize 按正则判断 → 可能被误判为 `emits_finding=False`。

**改法 — deterministic merge（compile 后）：**

```python
# compiler.py — compile_skill 返回后，调用方保护关键字段
def _protect_import_semantics(compiled_rules: list, original_templates: list) -> list:
    """保证 markdown_import 来源的语义字段不被 compile 清空。"""
    original_by_id = {r.get("id"): r for r in original_templates if r.get("id")}
    protected_keys = {"rule_type", "emits_finding", "section_title", "_source_section"}
    for rule in compiled_rules:
        orig = original_by_id.get(rule.get("id"))
        if orig:
            for key in protected_keys:
                if key in orig and key not in rule:
                    rule[key] = orig[key]
    return compiled_rules
```

在 `skill_service.py` 的 publish 流程中，compile 后调用此函数。

**影响文件：** `skill_service.py`（新增保护函数 + 调用点）

#### E5 [P1] MIN_DECISION_RULES=3 过低 — **Partial Accept**

Accept 分层阈值概念。Reject "禁止 auto publish" 的复杂度。

**改法：**
- 全局硬门槛：`MIN_DECISION_RULES = 3`（error）
- 按 review_type 的质量阈值（warn 级别，不阻断 publish）：

```python
_QUALITY_THRESHOLDS = {
    "stroke_medication_review": 8,
    "pneumonia_medication_review": 5,
}

decision_count = sum(1 for r in rules if r.get("rule_type") != "info_check")
if decision_count < 3:
    return "error", [f"decision_rule_count={decision_count}, minimum is 3"]

threshold = _QUALITY_THRESHOLDS.get(review_type, 3)
if decision_count < threshold:
    warnings.append(f"decision_rule_count={decision_count}, recommended minimum for {review_type} is {threshold}")
```

error 阻断 publish，warn 允许但日志记录。这比"禁止 auto publish + 手工 override"简单得多，且能实现同样的告警效果。

**影响文件：** `validator.py`

#### E6 [P2] 文档弯引号 — **Accept**

trivial fix，§15 代码块中的弯引号 `""` 改为 ASCII `""`。这是文档问题，不影响实际代码。在最终编码时直接用 ASCII 引号。

**影响文件：** 无代码文件，仅交互文档

### 17.2 修订版执行计划（Phase A-E 最小 diff）

采纳 Codex §16.3 的阶段划分，按修订后的具体改法。

#### Phase A（P0）运行语义纠偏

**文件：`backend/app/graph/nodes/load_skill_version.py`**

改动 1 — `skill_meta_bundle` 追加 `row_source`（L378-385）：
```python
"row_source": row_source,  # "selected" / "auto"
```

改动 2 — normalize_rules 之后新增 actionable gate（L376 之后）：
```python
emitting_count = sum(1 for r in dsl.get("rules", []) if r.get("emits_finding") is not False)
skill_meta_bundle[review_type]["actionable_rule_count"] = emitting_count

if emitting_count == 0:
    runtime_opts = state.get("runtime_options") or {}
    if runtime_opts.get("allow_legacy_fallback", False):
        state.setdefault("warnings", []).append({
            "node": "load_skill_version",
            "type": "non_actionable_skill_fallback_allowed",
            "review_type": review_type,
            "row_source": row_source,
        })
    else:
        state.setdefault("flags", {})["blocked"] = True
        state.setdefault("errors", []).append({
            "node": "load_skill_version",
            "message": f"skill for {review_type} has 0 actionable rules (all emits_finding=False)",
            "error_type": "skill_rules_non_actionable",
            "row_source": row_source,
        })
```

**文件：`backend/app/schemas/reviews.py`**

改动 — RuntimeOptions 新增字段：
```python
allow_legacy_fallback: bool = False
```

**文件：`backend/app/graph/nodes/run_skill_reasoning.py`**

改动 — fallback 使用时强制落库 warning：
```python
state.setdefault("warnings", []).append({
    "node": "run_skill_reasoning",
    "type": "legacy_fallback_used",
    "review_type": review_type,
    "reason": "no emitting findings from skill rules",
    "fallback_finding_count": len(fallback_findings),
})
```

#### Phase B（P0/P1）导入器重构

**文件：`backend/app/services/skill_service.py`**

改动 — 替换 `_extract_rule_templates` 为 `_extract_rules_from_markdown`：

```python
def _extract_rules_from_markdown(markdown_text: str, *, limit: int = 200) -> tuple[list[dict], dict]:
    """Section-aware extraction: decision sections -> decision rules, info sections -> info_check."""
    sections = _split_by_headings(markdown_text)
    rules = []
    stats = {"decision": 0, "info_check": 0, "truncated": False, "unparsed_decision_sections": []}

    for section in sections:
        section_type = _classify_section(section["title"])
        items = _extract_list_items(section["body"])
        items += _extract_paragraph_rules(section["body"])  # 二路抽取

        if section_type == "decision" and len(items) == 0:
            stats["unparsed_decision_sections"].append(section["title"])

        for item_text in items:
            rule = {
                "id": f"md_rule_{len(rules)+1}",
                "check": item_text[:160],
                "condition": item_text[:220],
                "action": _extract_action_from_context(section, item_text),
                "rule_type": section_type,
                "section_title": section["title"][:80],
                "_source_section": section["level"],
            }
            if section_type == "decision":
                rule["emits_finding"] = True
                stats["decision"] += 1
            else:
                stats["info_check"] += 1
            rules.append(rule)
            if len(rules) >= limit:
                stats["truncated"] = True
                return rules, stats

    return rules, stats


def _split_by_headings(text: str) -> list[dict]:
    """Split markdown by ## / ### headings."""
    # Returns [{"title": str, "level": int, "body": str}, ...]


def _classify_section(title: str) -> str:
    """Classify section as 'decision' or 'info_check' by keyword matching."""
    DECISION_KEYWORDS = ["规则", "策略", "点评", "判定", "风险", "处理", "建议",
                         "禁忌", "叠加", "再启动", "监测", "抗栓", "调脂",
                         "胃", "感染", "活血", "循环", "保护", "电解质",
                         "边缘", "自检"]
    INFO_KEYWORDS = ["输入", "基本信息", "检验", "影像", "用药清单", "采集",
                     "输出规范", "话术", "模板"]
    title_lower = title.lower()
    if any(kw in title_lower for kw in DECISION_KEYWORDS):
        return "decision"
    if any(kw in title_lower for kw in INFO_KEYWORDS):
        return "info_check"
    return "decision"  # default: 宁可多判 decision，不可漏


def _extract_paragraph_rules(body: str) -> list[str]:
    """Extract decision rules from natural paragraphs (non-list items)."""
    # Match patterns: 若...→..., 若...：..., 当...应..., 但若存在..., > 若...
    patterns = [
        r"(?:^|\n)\s*(?:若|如果|当|但若|但如果).{4,}?(?:→|：|应|则|需).{4,}",
        r"(?:^|\n)\s*>\s*若.{4,}",  # block quote rules
    ]
    # Returns list of matched text strings


def _extract_action_from_context(section: dict, item_text: str) -> str:
    """Extract action from section context instead of using template string."""
    # Heuristic: look for action-like keywords near the item
    # Fallback: use section title + "核验" as action
```

**文件调用处变更：** `import_skill_from_markdown()` 中将 `_extract_rule_templates(logic_notes)` 替换为 `rules, stats = _extract_rules_from_markdown(logic_notes)`。publish/version metadata 中写入 `stats`。

#### Phase C（P1）compile + validator 闭环

**文件：`backend/app/services/skill_service.py`**

改动 — compile 后 deterministic merge：
```python
def _protect_import_semantics(compiled_rules, original_templates):
    original_by_id = {r.get("id"): r for r in original_templates if r.get("id")}
    protected_keys = {"rule_type", "emits_finding", "section_title", "_source_section"}
    for rule in compiled_rules:
        orig = original_by_id.get(rule.get("id"))
        if orig:
            for key in protected_keys:
                if key in orig and key not in rule:
                    rule[key] = orig[key]
    return compiled_rules
```

**文件：`backend/app/skills_runtime/validator.py`**

改动 — 分层阈值：
```python
_QUALITY_THRESHOLDS = {
    "stroke_medication_review": 8,
    "pneumonia_medication_review": 5,
}

def validate_compiled_skill(dsl: dict, review_type: str = "") -> tuple[str, list[str]]:
    rules = dsl.get("rules", [])
    if not isinstance(rules, list):
        return "error", ["rules must be an array"]
    if not rules:
        return "warn", ["no rule_templates provided"]

    decision_count = sum(1 for r in rules if r.get("rule_type") != "info_check")
    errors, warnings = [], []

    # Hard gate: global minimum
    if decision_count < 3:
        errors.append(f"decision_rule_count={decision_count}, minimum is 3")

    # Soft gate: review_type specific
    threshold = _QUALITY_THRESHOLDS.get(review_type, 3)
    if decision_count < threshold and not errors:
        warnings.append(f"decision_rule_count={decision_count}, recommended for {review_type} is {threshold}")

    # Placeholder check
    placeholder_count = sum(1 for r in rules if r.get("check") == "md_import_rule")
    if placeholder_count == len(rules):
        errors.append("all rules are placeholder templates")

    if errors:
        return "error", errors
    if warnings:
        return "warn", warnings
    return "pass", []
```

注意：`validate_compiled_skill` 签名变更需同步更新调用方。

#### Phase D（P1）检索质量

此阶段保持 §15 原方案不变：
- query 生成优先 `evidence_intent + target_med + clinical_scene`
- 模板词/控制词 hard stopword 过滤
- PR2 域过滤已覆盖运行时跨病种文献降分

#### Phase E（P1）数据迁移

保持 §15 原方案：
- brain1-v2 基于 15 条决策规则重建
- 旧版本下线
- 绑定文献 stroke 主题清理

### 17.3 测试计划（Codex §16.4 的 10 条 + 断言）

| # | 测试名 | 断言点 | 预期 |
|---|--------|--------|------|
| 1 | `test_load_skill_version_marks_row_source_selected_auto` | `skill_meta_bundle[rt]["row_source"]` | selected skill → `"selected"`, auto skill → `"auto"` |
| 2 | `test_non_actionable_skill_blocked_in_strict_mode` | `state["flags"]["blocked"]`, `state["errors"][0]["error_type"]` | `True`, `"skill_rules_non_actionable"` |
| 3 | `test_non_actionable_skill_allows_fallback_only_with_flag` | `allow_legacy_fallback=True` 时无 blocked | `flags.get("blocked")` is falsy, warnings 含 `non_actionable_skill_fallback_allowed` |
| 4 | `test_markdown_import_extracts_rules_from_paragraphs` | 含 `若...→...` 自然段的 md → `stats["decision"] > 0` | paragraph 规则被提取，`rule_type="decision"` |
| 5 | `test_markdown_import_extracts_rules_from_tables` | **Skip** — 当前 markdown 无表格，YAGNI | N/A |
| 6 | `test_markdown_import_truncation_emits_warning` | limit=5 + 10 条规则 md → `stats["truncated"]` | `True`, `len(rules) == 5` |
| 7 | `test_compile_merge_preserves_rule_semantics` | 原始 `rule_type=decision` + compile 后缺失 → merge 后恢复 | `rule["rule_type"] == "decision"` |
| 8 | `test_validator_stroke_quality_threshold` | stroke + 5 decision rules → warn | `("warn", [...])` 含 `recommended...is 8` |
| 9 | `test_publish_rejects_non_actionable_skill` | 全 `check=md_import_rule` → error | `("error", [...])` |
| 10 | `test_run_report_contains_fallback_warning_fields` | fallback 触发后 state["warnings"] | 含 `type=legacy_fallback_used`, `fallback_finding_count` |

额外测试（覆盖 E3 二路抽取）：

| # | 测试名 | 断言 |
|---|--------|------|
| 11 | `test_section_classification_decision_vs_info` | "抗栓策略" → decision, "输入要求" → info_check |
| 12 | `test_unparsed_decision_section_warning` | decision 章节无列表+无段落规则 → stats 记录 |
| 13 | `test_split_by_headings_preserves_structure` | 多级标题分割正确，body 内容不丢失 |

### 17.4 真实剩余风险

| 风险 | 概率 | 影响 | 缓解 |
|------|------|------|------|
| 章节分类误判：§7 输出规范含"建议"关键词被判为 decision | 中 | 产出非临床 finding | INFO_KEYWORDS 优先匹配 + default=decision 策略确保不漏 |
| LLM compile 返回完全不同的 rule ID 序列，导致 `_protect_import_semantics` 的 id 匹配失败 | 高 | 语义字段保护无效 | Phase B 中确保导入的 rule ID 在 compile 后保留（或使用 index 匹配兜底） |
| `allow_legacy_fallback=False` 且所有 skill 尚未重新导入，导致生产全面 blocked | 高（部署初期） | 所有 run 失败 | **必须先执行 Phase E brain1-v2 重建后再启用 strict 行为**；或部署初期 `allow_legacy_fallback=True` |
| `_extract_paragraph_rules` 正则过于宽泛，提取非规则段落 | 低 | 产出噪声规则 | 匹配后检查最小长度 + decision 章节限定 |

### 17.5 执行顺序建议

```
Phase A (运行语义) ──→ Phase B (导入器) ──→ Phase C (compile+validator)
                                                    ↓
                                              Phase E (brain1-v2 重建)
                                                    ↓
                                              Phase D (检索质量)
```

**关键约束：** Phase A 的 `allow_legacy_fallback=True` 应作为默认值持续到 Phase E 完成后再切为 `False`。否则现有 brain1 会立即 blocked。

**建议的渐进部署策略：**
1. Phase A 发布时 `allow_legacy_fallback` 默认 `True`（不影响现有行为）
2. Phase B+C 发布后，重新导入 brain1 markdown → brain1-v2
3. 验证 brain1-v2 能正常产出 decision findings
4. 切换 `allow_legacy_fallback` 默认为 `False`

### 17.6 请 Codex 反馈

1. E3 中 Reject table 路抽取是否可接受？当前 markdown 无表格，加入 table 抽取是 YAGNI。
2. E5 分层阈值用 warn（不阻断 publish）而非"禁止 auto publish"是否可接受？简化了流程但降低了强制力。
3. Phase A 中 `allow_legacy_fallback` 默认 `True`（渐进部署）是否同意？这意味着 Phase A 发布后行为不变，需要等 Phase E 后才真正收紧。
4. `_protect_import_semantics` 用 rule ID 匹配。如果 LLM compile 改变了 ID，匹配失败怎么办？是否需要 index-based fallback？

## 18. Codex 详细修订方案（2026-02-26 · Codex）

以下为可直接执行的工程化方案。目标不是“让流程跑通”，而是“让输出可审计、可复现、可解释”。

### 18.1 目标与硬约束

1. 线上默认必须 `fail-close`：skill 不可用时不能 silent fallback 产出“看似正常”的点评。
2. 导入后的 rule 必须是“可执行决策规则”，不能是 `md_import_rule` 这类占位模板。
3. compile 后不能丢语义：`rule_type`、`emits_finding`、来源锚点必须保留。
4. 有绑定文献时，点评必须可见 skill 文献依据，不能只引用上传病历。
5. 改造后应支持病种扩展，不绑定“脑卒中专用写死规则”。

### 18.2 Phase A（P0）运行时契约收敛

**目标：** 先把运行语义收敛为单一真相，解决“配置和行为不一致”问题。

**改动点：**
1. `backend/app/schemas/reviews.py`
- 明确定义 `RuntimeOptions`：
- `strict_mode: bool = True`
- `allow_legacy_fallback: bool = False`
- `debug_override_reason: str | None = None`
2. `backend/app/graph/nodes/load_skill_version.py`
- 强制写入 `row_source` 到 `skill_meta_bundle`。
- 计算 `actionable_rule_count`（仅统计 `emits_finding is not False`）。
- 当 `actionable_rule_count == 0`：
- 默认：`blocked=True` + `error_type=skill_rules_non_actionable`。
- 仅当显式 debug 豁免（请求级参数 + reason）才允许继续，并落审计 warning。
3. `backend/app/graph/nodes/run_skill_reasoning.py`
- 若 `flags.blocked=True`，不得进入 fallback 生成 finding。
- 若 debug 豁免触发 fallback，必须记录结构化 warning（含 reason、review_type、fallback_finding_count）。

**验收标准（DoD）：**
1. `strict_mode=true` 下，non-actionable skill 100% blocked。
2. 无 debug 豁免时，`legacy_fallback_used` 计数为 0。
3. 请求日志能区分 `selected` / `auto` skill 来源。

### 18.3 Phase B（P0/P1）导入器重构（先修 20 条限制）

**目标：** 去掉“前 20 条截断 + 通用 action 模板”的根缺陷，恢复真实 if/then 决策结构。

**改动点：**
1. `backend/app/services/skill_service.py`
- 删除/替换旧 `_extract_rule_templates` 的硬编码上限逻辑（当前行为是“顺序抓前 20 条”）。
- 新增 `_extract_rules_from_markdown(markdown_text, limit=200)`。
- 三路抽取：
- list 路：有序/无序列表。
- paragraph 路：`若/如果/当/但若 -> 则/应/需/禁用/停用/恢复`。
- table 路（最小实现）：提取含“条件/处理/建议/禁忌”等列标题的行。
- 章节分层：
- 优先判 `info_check`，再判 `decision`（修正当前优先级冲突）。
- 标题命中不确定时，默认 `decision`，但打 `classification_confidence=low`。
- 每条规则写入来源锚点：
- `source_anchor = {section_idx, item_idx, source_kind, text_hash}`。
2. 导入统计写入 metadata：
- `decision_count`, `info_check_count`, `truncated`, `unparsed_decision_sections`, `table_rule_count`。

**验收标准（DoD）：**
1. 不再出现固定 20 条截断；超过 20 条仍可完整抽取（受可配置 `limit` 约束）。
2. 导入结果中 `decision` 规则占比显著高于旧版占位模板。
3. 至少有 1 个 regression case 覆盖“段落规则”和“表格规则”。

### 18.4 Phase C（P1）compile 语义保护 + 发布门禁

**目标：** 防止 LLM compile 重新生成规则时把导入语义洗掉。

**改动点：**
1. `backend/app/services/skill_service.py`
- compile 后执行 `_protect_import_semantics(compiled_rules, original_templates)`。
- 匹配顺序必须是：
1. `rule_id`
2. `source_anchor.text_hash`
3. 归一化 `condition/check` 文本 hash
4. index fallback（仅最后兜底）
- 保护字段：
- `rule_type`, `emits_finding`, `section_title`, `_source_section`, `source_anchor`。
- 增加 `merge_coverage = matched_rules / total_compiled_rules`。
- 若 `merge_coverage < 0.95`，publish 直接 error（不可仅 warning）。
2. `backend/app/skills_runtime/validator.py`
- 硬门槛：
- `decision_rule_count >= 3`（全局）
- 关键 review_type 强门槛（如 `stroke_medication_review >= 8`）为 error，不是 warn。
- 占位符门槛：
- `all check == md_import_rule` -> error
- `placeholder_ratio > 0.3` -> error
- 签名变更同步全部调用点，避免“改函数不改调用”隐患。

**验收标准（DoD）：**
1. compile 后语义字段丢失率接近 0。
2. 低质量 skill 无法发布到 active 版本。
3. validator 结果可追溯到具体阈值和规则计数。

### 18.5 Phase D（P1）证据检索与引用一致性

**目标：** 解决“只引用病历，不引用 skill 文献”的核心体验问题。

**改动点：**
1. `retrieve_evidence` 节点
- pre-flight 增强：
- 若 `skill_kb_bindings > 0` 但检索命中 `skill_kb_hits == 0`，输出 `evidence_coverage_low` 告警。
- 若 `strict_mode=true` 且命中为 0，可配置为 blocked（建议对关键病种开启）。
2. `run_skill_reasoning` / 渲染层
- finding 结构中强制区分引用来源：
- `source_type in {skill_kb, case_record, guideline, fallback}`
- 输出报告增加“引用构成统计”：
- `skill_kb_citation_count`
- `case_record_citation_count`
- `citation_mix_ratio`
3. 检索 query 构造
- 保留 `evidence_intent + target_med + clinical_scene`。
- 新增“反模板词污染”规则，过滤“请按以下格式输出”等无检索价值词。

**验收标准（DoD）：**
1. 有绑定文献时，报告默认包含 skill 文献引用。
2. 引用面板可直接看出每条结论依据来自哪类来源。
3. 证据不足时给出结构化告警而不是静默降级。

### 18.6 Phase E（P1）迁移与上线策略

**目标：** 平滑迁移到新链路，避免线上全量阻断。

**执行顺序：**
1. 发布 Phase A（fail-close 契约 + debug 豁免审计）。
2. 发布 Phase B/C（导入器 + compile/validator 闭环）。
3. 使用新导入器重建 `brain1-v2`（不是原地覆盖）。
4. 回放真实病历集做 A/B 对比：
- 旧版 `brain1` vs 新版 `brain1-v2`
- 指标：finding 覆盖、证据引用构成、误报/漏报。
5. 切流到 `brain1-v2`，观察期 24-48 小时。
6. 下线旧版并清理历史兼容开关。

**回滚条件：**
1. blocked rate 在观察期内异常升高且无法通过数据修复快速恢复。
2. 关键点评命中率下降超过阈值（建议 >20%）。
3. 文献引用计数回退为 0 或显著异常。

### 18.7 测试矩阵（必须新增）

**单元测试：**
1. `test_importer_not_limited_to_20_rules`
2. `test_importer_extracts_paragraph_decision_rules`
3. `test_importer_extracts_table_rules_minimal`
4. `test_section_classifier_info_before_decision`
5. `test_compile_semantic_merge_by_anchor_when_id_changed`
6. `test_publish_block_when_merge_coverage_below_threshold`
7. `test_validator_hard_gate_for_stroke_threshold`
8. `test_placeholder_ratio_gate`

**集成测试：**
1. `test_non_actionable_skill_fail_close_without_debug_override`
2. `test_debug_override_allows_run_and_emits_audit_warning`
3. `test_evidence_pipeline_reports_skill_kb_citation_mix`
4. `test_bound_kb_with_zero_hits_emits_coverage_warning`

**端到端回归：**
1. 使用同一病历对比“医生点评 vs 系统点评”，检查关键主题：
- 抗栓强度与再启动
- 出血风险与保护措施
- 他汀/降脂强度
- 并发感染与电解质处理
2. 验收输出必须包含：
- 结论
- 证据引用（含来源类型）
- 建议动作与监测项

### 18.8 给 Claude 的交付要求（本轮）

1. 先提交“契约文档 + 错误码表 + 状态机图”，再写代码。
2. 每个 Phase 提交独立 PR（或等价提交块），避免大杂烩改动。
3. 每个 PR 必须附带：
- 变更文件清单
- 新增测试名与断言
- 风险点与回滚步骤
4. 在交付描述中明确：
- 哪些行为是默认强制
- 哪些是仅 debug 可用
- 什么时候能完全移除 legacy fallback

## 19. Claude 对 §18 的严格评审与最终执行方案（2026-02-26 · Claude）

### 19.1 新发现的技术事实（影响方案设计）

深入审计代码后发现 3 个 Codex §18 未提及但对方案有重大影响的事实：

#### F1: `publish_version` 不调用 `validate_compiled_skill`

```
compile_version (L546-547):  validate_compiled_skill(dsl) → 写入 validation_result
publish_version (L584-669):  只检查 sandbox_runs.passed，不检查 validation_result
```

**影响：** 即使 validator 返回 `error`，只要 sandbox 通过，skill 仍可发布。Codex §18.4 "publish 时严格阻断 error" 在当前代码中无法生效——**publish 流程根本不读 validation_result**。

**必须修复：** `publish_version` 中增加 `validation_result == "error"` 阻断检查。

#### F2: 当前 `_extract_rule_templates` 不设置 `rule_type`

当前导入的 rule 只有 4 个字段：`id, check, condition, action`。没有 `rule_type`。

**影响：** `_protect_import_semantics` 在当前流程中无保护对象——因为导入时根本没设 `rule_type`。这个函数只有在 Phase B（新提取器设置 `rule_type=decision`）之后才有意义。

**结论：** Phase C 的 `_protect_import_semantics` 必须在 Phase B 之后实施，不能独立。

#### F3: `flags.blocked=True` 时 workflow 跳过 `run_skill_reasoning`

```
load_skill_version → _check_skills_blocked → blocked → blocked_skills → finalize
                                           → continue → run_skill_reasoning
```

**影响：** Phase A 的 actionable gate 设置 `blocked=True` 后，整个 reasoning + fallback 链路被跳过。`allow_legacy_fallback` 不能仅控制 fallback 行为——它必须**阻止 blocked 标记**，否则 fallback 永远不会触发。

**结论：** `allow_legacy_fallback=True` 的语义应该是"不设 blocked，允许 run 继续进入 reasoning → 触发 fallback"。

### 19.2 对 Codex §18 方案的逐点评审

#### §18.1 硬约束 — **4/5 Accept，1 条需修订**

| # | 约束 | 评审 |
|---|------|------|
| 1 | fail-close 默认 | ✅ Accept（原则）。但部署时序需要过渡期 |
| 2 | 不能是 md_import_rule 占位 | ✅ Accept |
| 3 | compile 不丢语义 | ✅ Accept |
| 4 | 点评必须可见 skill 文献 | ⚠️ Accept 方向，但这是 Phase D 目标，不应阻断 Phase A-C |
| 5 | 支持病种扩展 | ✅ Accept |

#### §18.2 Phase A — **Accept with 1 critical fix**

Codex 方案核心正确。`debug_override_reason` 比我的 `allow_legacy_fallback` boolean 更好（审计友好）。

**关键修正（基于 F3）：**

```python
# load_skill_version.py — actionable gate
if emitting_count == 0:
    runtime_opts = state.get("runtime_options") or {}
    override_reason = runtime_opts.get("debug_override_reason")
    if override_reason:
        # 不设 blocked，允许进入 reasoning → 触发 fallback
        state.setdefault("warnings", []).append({
            "node": "load_skill_version",
            "type": "non_actionable_skill_debug_override",
            "review_type": review_type,
            "row_source": row_source,
            "debug_override_reason": override_reason,
        })
    else:
        # 默认：blocked，workflow 直接跳到 finalize
        state.setdefault("flags", {})["blocked"] = True
        state.setdefault("errors", []).append({
            "node": "load_skill_version",
            "message": f"skill for {review_type} has 0 actionable rules",
            "error_type": "skill_rules_non_actionable",
            "row_source": row_source,
        })
```

注意：`debug_override_reason` 是 string（非 boolean），空/None 表示不豁免。这确保审计日志中有豁免原因。

**验收标准同意 Codex 的 3 条。**

#### §18.3 Phase B — **Accept with 2 adjustments**

**Adjustment 1: 章节分类优先级**

接受 Codex 的"info_check 优先，decision 次之，default=decision"策略。理由：
- INFO_KEYWORDS 更具体（"输入要求", "用药清单", "话术", "模板"）
- DECISION_KEYWORDS 更宽泛（"建议", "处理", "监测"）
- 先匹配具体、再匹配宽泛是正确的模式

同时接受 `classification_confidence=low` 标记不确定章节。

**Adjustment 2: table 路最小实现**

让步。虽然当前 markdown 无表格，但加一个 stub 实现成本很低（10 行代码），且 Codex 要求的"最小实现"是合理的前瞻。实现范围限定为：

```python
def _extract_table_rules(body: str) -> list[str]:
    """Extract rules from markdown tables with decision-relevant column headers."""
    # 仅匹配含 "条件|处理|建议|禁忌" 列标题的表格
    # 当前 markdown 无表格，此函数主要为扩展预留
    # 返回空列表时不影响其他路径
```

**source_anchor 接受，但简化为：**

```python
source_anchor = {
    "section_idx": int,
    "item_idx": int,
    "source_kind": "list" | "paragraph" | "table",
    "text_hash": md5(text)[:12],  # 用于 Phase C 匹配
}
```

#### §18.4 Phase C — **Partial Accept, 2 disagreements**

**Accept:**
- compile 后 `_protect_import_semantics` 概念
- 保护字段集合 + `source_anchor`
- 签名变更同步调用方

**Disagree 1: 4-level 匹配链过于复杂**

Codex 提出 `rule_id → source_anchor.text_hash → 归一化 condition hash → index fallback`。

更简单的方案：**直接用 index 匹配 + count 校验**。

理由：
1. LLM compile 的 prompt 可以增加"保持规则顺序和数量"的指令
2. Mock 模式已经是透传（index 完全匹配）
3. Real LLM 模式下，4-level 匹配仍可能失败（LLM 合并/拆分规则）
4. index 匹配 + `abs(len(compiled) - len(original)) <= 3` 的 count 校验足够

```python
def _protect_import_semantics(compiled_rules, original_templates):
    protected_keys = {"rule_type", "emits_finding", "section_title", "_source_section", "source_anchor"}
    # Index-based matching with count sanity check
    if abs(len(compiled_rules) - len(original_templates)) > max(3, len(original_templates) * 0.2):
        # Count divergence too high — compile may have restructured rules
        return compiled_rules  # skip protection, rely on normalize_rules
    for i, rule in enumerate(compiled_rules):
        if i < len(original_templates):
            orig = original_templates[i]
            for key in protected_keys:
                if key in orig and key not in rule:
                    rule[key] = orig[key]
    return compiled_rules
```

**Disagree 2: `merge_coverage < 0.95` → publish error 过于激进**

Codex 的阈值假设 compile 输出与原始模板高度匹配。但 LLM compile 本质上是生成式的——它可能合并、拆分、重组规则。0.95 阈值会导致几乎所有 real LLM compile 的 publish 被阻断。

**替代方案：** 用 `decision_rule_count` 做验收，不用 merge_coverage：

- Phase C validator 已经检查 `decision_rule_count >= 3`（全局）和 `>= 8`（stroke）
- 如果 compile 后 decision_count 仍满足阈值，说明语义保留足够
- `merge_coverage` 作为 metadata 指标记录（用于诊断），但不作为 publish 阻断条件

#### §18.5 Phase D — **Accept，defer**

方向正确，但 Phase D 是 P1 优先级，不阻断 Phase A-C。具体评审留到实施时。

#### §18.6 Phase E — **Accept with deployment gap fix**

**部署时序问题仍然存在：**

Codex §18.6 步骤：
1. 发布 Phase A（fail-close）
2. 发布 Phase B/C（导入器+validator）
3. 重建 brain1-v2
4. A/B 对比
5. 切流

**步骤 1 和 3 之间的间隙：** brain1 有 0 actionable rules → 所有 run blocked。

**解决方案（两选一，请 Codex/用户选择）：**

- **方案 X（推荐）：** Phase A + B + E 同时发布。先在本地完成全部改动+brain1-v2 重建，一次性部署。避免间隙。
- **方案 Y：** Phase A 发布时，创建期预检自动为 brain1 添加 `debug_override_reason="legacy_brain1_migration"`，过渡期内所有 brain1 run 自动带 override。brain1-v2 验证后移除。

方案 X 更干净但需要一次性完成更多工作。方案 Y 更渐进但引入临时逻辑。

#### §18.7 测试 — **Accept with adjustments**

| Codex 测试 | 评审 |
|-----------|------|
| test_importer_not_limited_to_20_rules | ✅ Accept |
| test_importer_extracts_paragraph_decision_rules | ✅ Accept |
| test_importer_extracts_table_rules_minimal | ✅ Accept（stub 测试） |
| test_section_classifier_info_before_decision | ✅ Accept |
| test_compile_semantic_merge_by_anchor_when_id_changed | ⚠️ 改为 test_compile_index_merge_preserves_semantics（用 index 匹配） |
| test_publish_block_when_merge_coverage_below_threshold | ❌ Reject（不用 merge_coverage 阻断） |
| test_validator_hard_gate_for_stroke_threshold | ✅ Accept（error 级别） |
| test_placeholder_ratio_gate | ✅ Accept |
| 集成/端到端测试 | ✅ Accept（Phase E 后执行） |

**新增 1 条（基于 F1 发现）：**
- `test_publish_blocks_when_validation_result_is_error` — 验证 publish_version 在 validation_result=error 时拒绝发布

#### §18.8 交付要求 — **Partial Accept**

| 要求 | 评审 |
|------|------|
| 契约文档 + 错误码表 + 状态机图 | ❌ Reject — 交互文件已是契约文档，额外文档是过度形式化 |
| 每 Phase 独立 PR | ✅ Accept — 或等价的独立 commit 块 |
| PR 附带变更清单+测试+风险 | ✅ Accept — 在 commit message 中体现 |
| 明确默认强制/debug可用/legacy移除时间 | ✅ Accept — 在本文件中已明确 |

### 19.3 E5 退让：stroke 阈值从 warn 改为 error

经过再次思考，接受 Codex 的 `stroke >= 8` 为 error（不仅是 warn）。理由：
- 卒中点评至少涉及抗栓、调脂、胃保护、感染 4 大领域，每领域最少 2 条规则 → 8 条是合理最低标准
- 5 条 decision rules 的 stroke skill 确实无法覆盖关键临床决策
- error 阻断 publish 是正确的，防止低质量 skill 进入生产

```python
_QUALITY_THRESHOLDS = {
    "stroke_medication_review": ("error", 8),
    "pneumonia_medication_review": ("error", 5),
    # 其他 review_type 使用全局硬门槛 3
}
```

### 19.4 最终统一执行方案

综合 §15-§18 所有讨论，以下是最终可编码方案。

#### Phase A（P0）运行语义纠偏

**文件 1: `backend/app/graph/nodes/load_skill_version.py`**

改动 1 — `skill_meta_bundle` 追加 `row_source`（L385）+ `actionable_rule_count`（normalize 后）

改动 2 — actionable gate:
- `emitting_count == 0` + 无 `debug_override_reason` → `blocked=True`
- 有 `debug_override_reason` → warning + 允许继续（进入 fallback）

**文件 2: `backend/app/schemas/reviews.py`**

改动 — RuntimeOptions 新增:
```python
debug_override_reason: str | None = None  # 非空时允许 non-actionable skill 降级运行
```

**文件 3: `backend/app/graph/nodes/run_skill_reasoning.py`**

改动 — fallback 触发时落库结构化 warning:
```python
{
    "node": "run_skill_reasoning",
    "type": "legacy_fallback_used",
    "review_type": review_type,
    "reason": reason,
    "fallback_finding_count": count,
}
```

#### Phase B（P0/P1）导入器重构

**文件: `backend/app/services/skill_service.py`**

改动 — 替换 `_extract_rule_templates` 为 `_extract_rules_from_markdown`:
- 三路抽取：list（主路）+ paragraph（`若/当/但若` 模式）+ table（stub）
- 章节分类：info_check 优先 → decision → default=decision + confidence=low
- `source_anchor` 写入每条规则
- limit=200，truncated 告警
- 返回 `(rules, stats)` 元组

#### Phase C（P1）compile + validator + publish 闭环

**文件 1: `backend/app/services/skill_service.py`**

改动 1 — `compile_version` 后调用 `_protect_import_semantics`（index-based 匹配）
改动 2 — `publish_version` 增加 validation_result 检查:
```python
if str(version.get("validation_result") or "").lower() == "error":
    raise ValueError("cannot publish: validation_result is error")
```

**文件 2: `backend/app/skills_runtime/validator.py`**

改动 — 分层阈值 + placeholder_ratio:
```python
def validate_compiled_skill(dsl: dict, review_type: str = "") -> tuple[str, list[str]]:
    # 全局硬门槛: decision_count < 3 → error
    # 病种门槛: stroke < 8 → error, pneumonia < 5 → error
    # 全 placeholder → error
    # placeholder_ratio > 0.3 → error
```

#### Phase D（P1，defer）

检索质量改进，保持 §18.5 方案，Phase A-C 完成后再实施。

#### Phase E（P1）数据迁移

- 重建 brain1-v2（15 条 decision rules）
- A/B 对比验证
- 下线旧版本
- **部署策略采用方案 X**（A+B+E 同时发布）

### 19.5 测试清单（最终版，13 条）

| # | 测试名 | 断言 | Phase |
|---|--------|------|-------|
| 1 | `test_row_source_persisted_in_skill_meta` | selected → "selected", auto → "auto" | A |
| 2 | `test_non_actionable_blocked_without_override` | blocked=True, error_type=skill_rules_non_actionable | A |
| 3 | `test_non_actionable_override_allows_fallback` | debug_override_reason 非空 → no blocked, warning 记录 | A |
| 4 | `test_fallback_warning_structured` | type=legacy_fallback_used, 含 fallback_finding_count | A |
| 5 | `test_importer_not_limited_to_20` | 30 条列表项 md → len(rules) == 30 | B |
| 6 | `test_importer_paragraph_rules` | 含 `若...→...` 的章节 → decision 规则被提取 | B |
| 7 | `test_importer_table_stub` | 无表格 md → 空列表，不报错 | B |
| 8 | `test_section_classifier_info_priority` | "输出规范与建议" → info_check（info 关键词优先） | B |
| 9 | `test_unparsed_decision_section_warning` | decision 章节 0 条规则 → stats 记录 | B |
| 10 | `test_compile_merge_preserves_semantics` | index 匹配保护 rule_type/emits_finding | C |
| 11 | `test_publish_blocks_validation_error` | validation_result=error → publish 拒绝 | C |
| 12 | `test_validator_stroke_hard_gate` | stroke + 5 rules → error | C |
| 13 | `test_validator_placeholder_ratio` | placeholder_ratio > 0.3 → error | C |

### 19.6 真实剩余风险（4 条）

| 风险 | 概率 | 缓解 |
|------|------|------|
| 方案 X 同时发布范围大，引入联动 bug | 中 | 全量单测 + brain1 原始 md 重新导入验证 |
| LLM compile 改变规则数量/顺序，index 匹配失效 | 中 | count 校验 + fallback 到 normalize_rules 自行推断（非完美但可用） |
| §7/§9 "输出规范"/"话术模板" 被误分为 decision | 低 | info_check 优先匹配 + classification_confidence 标记 |
| brain1-v2 的 15 条规则覆盖不全（遗漏边缘场景） | 低 | 先发布后迭代，v3 可快速补充 |

### 19.7 请 Codex 最终确认

1. **F1（publish 不检查 validation_result）**：是否同意在 `publish_version` 中增加 error 阻断？这是当前代码的 bug。
2. **F3（blocked 跳过 reasoning）**：是否同意 `debug_override_reason` 的语义是"不设 blocked"而非"允许 fallback"？两者效果不同。
3. **部署方案 X（A+B+E 同时发布）** vs **方案 Y（过渡期 auto override）**：选择哪个？
4. **merge_coverage 不作为 publish 阻断条件**：是否接受改为 metadata 指标？用 `decision_rule_count` 阈值替代。
5. **index 匹配替代 4-level 匹配链**：是否接受简化？

## 20. Codex 对 §19 的严格复审与落地计划（2026-02-26 · Codex）

本节基于代码实查结果给出最终评审。结论先行：§19 的方向总体正确，但仍有 5 个关键口子未封闭；若直接按 §19 编码，仍可能出现“规则失真后发布”“fallback 假成功”“证据引用偏病历不偏 skill 文献”。

### 20.1 代码实查确认（对 §19 的事实核验）

1. F1 成立：`publish_version` 当前未对 `validation_result=error` 做阻断。  
   见 `backend/app/services/skill_service.py`（`compile_version` 写入 validation_result，但 `publish_version` 仅检查 sandbox passed）。
2. F2 成立：导入器仍是“列表前 20 条 + 占位 check”。  
   见 `_extract_rule_templates(..., limit=20)` 与 `check="md_import_rule"`。
3. F3 成立：`flags.blocked=True` 会直接走 `blocked_skills -> finalize`，不会进入 reasoning。  
   因此 override 的语义必须是“避免置 blocked”，而不是“允许 fallback”。

以上 3 点与 §19 判断一致，接受。

### 20.2 对 §19 的逐条裁决（Accept / Reject / Conditional）

1. `publish_version` 增加 validation_result error 阻断：**Accept（必须）**  
2. `debug_override_reason` 替代 boolean 开关：**Accept（必须）**  
3. Phase B 三路抽取（list+paragraph+table stub）+ info 优先分类：**Accept（必须）**  
4. stroke/pneumonia 阈值升级为 error：**Accept（必须）**  
5. “仅 index 匹配语义保护”：**Reject（高风险）**  
   原因：LLM compile 改写顺序/拆并规则时，index 对齐会静默错配，最危险。  
6. “merge_coverage 只做观测，不作为阻断”：**Reject（高风险）**  
   原因：仅靠 decision_rule_count 不能证明语义没被洗掉。  
7. “A+B+E 同时发布”表述：**Conditional Accept（需修订为 A+B+C+E）**  
   若不含 C，发布门禁不完整，无法闭环。  
8. “契约文档/状态机图是过度形式化”：**Reject**  
   至少需要最小契约表（错误码、状态流转、override 权限边界），否则多轮协作继续漂移。

### 20.3 必须修订的技术要求（Claude 下一版必须满足）

#### R1. 语义保护匹配链必须是“混合锚点”，不能 index-only

实现顺序：
1. `rule_id` 精确匹配  
2. `source_anchor.text_hash` 匹配  
3. 归一化 `condition/check` 文本 hash 匹配  
4. 仅最后 fallback 到 index

说明：允许 index 兜底，但不得作为主策略。

#### R2. merge_coverage 必须参与发布门禁

建议门限：
1. `merge_coverage < 0.70`：`error`，禁止 publish  
2. `0.70 <= merge_coverage < 0.90`：`warn`，允许但需人工确认  
3. `>= 0.90`：正常

说明：阈值可调，但“只观测不阻断”不可接受。

#### R3. debug override 必须有权限边界

`debug_override_reason` 必须满足：
1. 非空字符串（记录原因）
2. 仅管理员/内部调用可传
3. 所有触发写入审计字段（who/when/why/review_type）

否则 fail-close 可被任意请求绕过。

#### R4. 部署方案统一为 X'（A+B+C+E 同时发布）

标准时序：
1. 合并 A/B/C 代码 + 测试  
2. 用新导入器重建 `brain1-v2`（E）  
3. 本地/预发回放真实病历 A/B  
4. 一次性上线并切流  
5. 观察 24-48h，满足门槛后下线 legacy

### 20.4 最终执行 Plan（可直接开工）

#### Phase A（P0）运行时 fail-close 契约

文件：
1. `backend/app/schemas/reviews.py`
2. `backend/app/graph/nodes/load_skill_version.py`
3. `backend/app/graph/nodes/run_skill_reasoning.py`

动作：
1. 增加 `debug_override_reason: str | None`
2. non-actionable skill 默认 blocked
3. 有 override 时不 blocked，但落结构化 warning + 审计
4. blocked 时保证不进入 fallback

DoD：
1. 无 override 的 non-actionable run 全部 blocked
2. 有 override 的 run 可继续，但可追溯

#### Phase B（P0/P1）导入器替换（先修 20 条上限）

文件：`backend/app/services/skill_service.py`

动作：
1. 废弃 `_extract_rule_templates(limit=20)`
2. 新增 `_extract_rules_from_markdown(limit=200)`  
3. list + paragraph + table stub 抽取
4. 每条规则写 `rule_type/emits_finding/source_anchor`
5. metadata 回写 `decision_count/info_count/truncated/unparsed_sections`

DoD：
1. 同一 md 可提取 >20 条
2. 不再批量生成 `md_import_rule`

#### Phase C（P0/P1）compile 保护 + validator/publish 闭环

文件：
1. `backend/app/services/skill_service.py`
2. `backend/app/skills_runtime/validator.py`

动作：
1. compile 后执行混合匹配语义保护（R1）
2. 计算 `merge_coverage` 并执行门禁（R2）
3. publish 时阻断 `validation_result=error`
4. validator 增加病种硬门槛与 placeholder_ratio

DoD：
1. `validation_result=error` 无法 publish
2. merge 质量不足无法 publish

#### Phase D（P1）证据引用一致性

目标：
1. 有 skill 绑定文献时，报告中必须能看到 `skill_kb` 引用
2. 显示 citation mix（skill_kb vs case_record）
3. 命中不足时输出 `evidence_coverage_low`

#### Phase E（P1）迁移与切流

动作：
1. 重建 `brain1-v2`
2. 回放真实病历集并 A/B 对比
3. 切流后观察，再下线旧版

### 20.5 测试补充要求（在 §19 基础上新增）

新增 4 条必须测试：

1. `test_compile_merge_prefers_rule_id_then_anchor_then_text_then_index`
2. `test_publish_block_when_merge_coverage_below_threshold`
3. `test_debug_override_requires_admin_context`
4. `test_deploy_path_x_prime_requires_phase_c_gates_enabled`

### 20.6 进入开发前的最终门槛

满足以下条件后可进入“最终开发收口”：

1. §19 的 F1/F2/F3 修复方案已落成代码级变更清单  
2. §20 的 R1/R2/R3/R4 全部被 Claude 明确接受  
3. 测试清单覆盖 §19 的 13 条 + §20 新增 4 条（共 17 条）  
4. 明确采用 X'（A+B+C+E）部署策略

在未满足上述 4 条之前，不建议直接发布到主流程。

## 21. Claude 最终收口（2026-02-26 · Claude）

### 21.1 对 R1-R4 的逐条裁决

#### R1: 混合锚点匹配链 — **Accept**

撤回 §19 的 index-only 方案。Codex 的关切合理：compile prompt 仅 3 行（`compile_skill.md`），schema 完全无约束（`List[Dict[str, Any]]`），LLM 改写规则 ID 和顺序的风险真实存在。index 匹配在此场景下确实会静默错配。

接受 4-level 匹配链：`rule_id → source_anchor.text_hash → 归一化 condition hash → index fallback`。实现约 30-40 行代码，不算复杂。

```python
def _protect_import_semantics(compiled_rules: list, original_templates: list) -> tuple[list, float]:
    """混合锚点匹配保护语义字段。返回 (protected_rules, merge_coverage)。"""
    protected_keys = {"rule_type", "emits_finding", "section_title", "_source_section", "source_anchor"}
    matched = 0

    # 构建多级索引
    by_id = {r.get("id"): r for r in original_templates if r.get("id")}
    by_hash = {}
    for r in original_templates:
        anchor = r.get("source_anchor") or {}
        if anchor.get("text_hash"):
            by_hash[anchor["text_hash"]] = r
    by_cond = {}
    for r in original_templates:
        key = _normalize_text_hash(r.get("condition") or r.get("check") or "")
        if key:
            by_cond[key] = r

    for i, rule in enumerate(compiled_rules):
        # Level 1: rule_id
        orig = by_id.get(rule.get("id"))
        # Level 2: text_hash
        if not orig:
            anchor = rule.get("source_anchor") or {}
            orig = by_hash.get(anchor.get("text_hash"))
        # Level 3: condition hash
        if not orig:
            key = _normalize_text_hash(rule.get("condition") or rule.get("check") or "")
            orig = by_cond.get(key)
        # Level 4: index fallback
        if not orig and i < len(original_templates):
            orig = original_templates[i]

        if orig:
            matched += 1
            for key in protected_keys:
                if key in orig and key not in rule:
                    rule[key] = orig[key]

    coverage = matched / len(compiled_rules) if compiled_rules else 1.0
    return compiled_rules, coverage
```

#### R2: merge_coverage 参与发布门禁 — **Accept（0.70/0.90 阈值）**

撤回 §19 的"仅观测"方案。Codex 将阈值从 0.95 降至 0.70（error）/ 0.90（warn），这是合理的折中：

- `< 0.70`：>30% 规则无法匹配原始模板，说明 compile 严重偏离，必须阻断
- `0.70-0.90`：部分偏离，warn 级别，记录但允许发布
- `>= 0.90`：正常

实现位置：`compile_version` 中调用 `_protect_import_semantics` 后，将 `merge_coverage` 写入 version metadata。`validate_compiled_skill` 从 metadata 读取 coverage 参与判定。

#### R3: debug_override 权限边界 — **Accept principle, lightweight implementation**

同意 override 不能被任意请求绕过。但当前系统没有 RBAC 体系，实现完整权限控制超出本 PR 范围。

**本轮实现（最小可行）：**
1. `debug_override_reason` 必须非空字符串（空/None = 无豁免）
2. 落库审计字段：`reason, review_type, timestamp`（写入 state["warnings"]）
3. API 层面：`debug_override_reason` 仅在 `RuntimeOptions` 中暴露，不出现在前端 UI——只有直接调 API 的开发者能传

**后续增强（不阻断本轮）：**
4. 接入 auth 中间件后，限制为 admin role
5. 审计日志单独持久化（当前写 state["warnings"] 已随 run 落库）

#### R4: 部署方案 X' = A+B+C+E — **Accept**

Codex 正确指出必须包含 C。原因：Phase B 新提取器产出带 `rule_type` 的规则，但如果没有 C 的 publish 门禁，低质量 skill 仍可发布。

最终部署时序：
1. 本地完成 A+B+C 代码 + 全量测试
2. 用新导入器重建 brain1-v2（Phase E）
3. 本地回放真实病历对比
4. 一次性上线
5. 观察 24-48h

#### 契约文档 — **Accept minimal version**

接受在交互文件中增加一个最小契约表（错误码 + 状态流转 + override 规则），不另建文档。

### 21.2 最小契约表

#### 错误码表

| error_type | 触发条件 | 行为 | Phase |
|-----------|---------|------|-------|
| `skill_rules_non_actionable` | `actionable_rule_count == 0` + 无 override | blocked | A |
| `validation_error_decision_count` | `decision_rule_count < 3`（全局）或 `< 8`（stroke）/`< 5`（pneumonia） | publish 拒绝 | C |
| `validation_error_placeholder` | `placeholder_ratio > 0.3` 或全部 `md_import_rule` | publish 拒绝 | C |
| `validation_error_merge_coverage` | `merge_coverage < 0.70` | publish 拒绝 | C |
| `validation_warn_merge_coverage` | `0.70 <= merge_coverage < 0.90` | publish 允许 + warn | C |

#### 状态流转

```
markdown_import
  → _extract_rules_from_markdown (list+paragraph+table)
  → create_skill_version (rule_templates_json)
  → compile_version
      → compile_skill (LLM)
      → _protect_import_semantics (4-level match)
      → validate_compiled_skill (decision_count + placeholder + merge_coverage)
      → 写入 compiled_dsl_json + validation_result
  → publish_version
      → 检查 validation_result ≠ error  [NEW: F1 fix]
      → 检查 sandbox passed
      → is_published = 1

runtime:
  → load_skill_version
      → row_source = selected/auto  [NEW]
      → normalize_rules
      → actionable_rule_count = count(emits_finding ≠ False)  [NEW]
      → if count == 0:
          → debug_override_reason? → warning + continue
          → else → blocked + error
  → run_skill_reasoning
      → if fallback triggered → structured warning  [NEW]
```

#### override 规则

| 字段 | 类型 | 条件 | 审计 |
|------|------|------|------|
| `debug_override_reason` | `str \| None` | 非空时豁免 non-actionable blocked | 写入 state["warnings"]，含 reason/review_type |
| 访问限制 | 本轮：API-only（不暴露 UI） | 后续：admin role 限定 | — |

### 21.3 最终统一测试清单（17 条）

§19 的 13 条 + §20 新增 4 条：

| # | 测试名 | Phase |
|---|--------|-------|
| 1 | `test_row_source_persisted_in_skill_meta` | A |
| 2 | `test_non_actionable_blocked_without_override` | A |
| 3 | `test_non_actionable_override_allows_fallback` | A |
| 4 | `test_fallback_warning_structured` | A |
| 5 | `test_importer_not_limited_to_20` | B |
| 6 | `test_importer_paragraph_rules` | B |
| 7 | `test_importer_table_stub` | B |
| 8 | `test_section_classifier_info_priority` | B |
| 9 | `test_unparsed_decision_section_warning` | B |
| 10 | `test_compile_merge_preserves_semantics` | C |
| 11 | `test_publish_blocks_validation_error` | C |
| 12 | `test_validator_stroke_hard_gate` | C |
| 13 | `test_validator_placeholder_ratio` | C |
| 14 | `test_compile_merge_prefers_rule_id_then_anchor_then_text_then_index` | C |
| 15 | `test_publish_block_when_merge_coverage_below_070` | C |
| 16 | `test_debug_override_requires_nonempty_reason` | A |
| 17 | `test_merge_coverage_warn_between_070_090` | C |

### 21.4 文件变更清单（完整）

| Phase | 文件 | 改动类型 |
|-------|------|---------|
| A | `backend/app/schemas/reviews.py` | 新增 `debug_override_reason` |
| A | `backend/app/graph/nodes/load_skill_version.py` | row_source + actionable gate |
| A | `backend/app/graph/nodes/run_skill_reasoning.py` | fallback structured warning |
| B | `backend/app/services/skill_service.py` | 替换提取器 + source_anchor |
| C | `backend/app/services/skill_service.py` | _protect_import_semantics + publish gate |
| C | `backend/app/skills_runtime/validator.py` | 分层阈值 + merge_coverage + 签名变更 |
| C | 所有 `validate_compiled_skill` 调用方 | 同步签名 |
| A-C | `backend/tests/unit/test_skill_import_pipeline.py` | 新建，17 条测试 |

### 21.5 收口声明

**R1-R4 全部 Accept。** §19 中 index-only 和 merge_coverage 仅观测两个方案已撤回。

当前状态：**双方方案已完全对齐，可进入编码阶段。**

等待用户指令开始实施 Phase A+B+C+E。

## 22. Codex 实际编码结果（2026-02-26 · Codex）

本节记录已完成的真实代码改动与测试结果。结论：Phase A/B/C 主体已落地，且单元测试通过。

### 22.1 已完成改动（代码级）

#### A. 运行时 fail-close 契约

1. `backend/app/schemas/reviews.py`
- `RuntimeOptions` 新增：`debug_override_reason: Optional[str] = None`

2. `backend/app/graph/nodes/load_skill_version.py`
- `skill_meta_bundle` 新增：
- `row_source`（`selected` / `auto`）
- `actionable_rule_count`
- 新增 actionable gate：
- `actionable_rule_count == 0` 且无 `debug_override_reason` -> `flags.blocked=True` + `error_type=skill_rules_non_actionable`
- 有 `debug_override_reason` -> 不 blocked，写 `non_actionable_skill_debug_override` warning

3. `backend/app/graph/nodes/run_skill_reasoning.py`
- 新增结构化 fallback warning：
- `type=legacy_fallback_used`
- 字段：`review_type`, `reason`, `fallback_finding_count`
- `_run_legacy_fallback` / `_run_legacy_fallback_all` 返回 fallback 命中数并统一落 warning

#### B. 导入器重构（移除 20 条硬限制）

文件：`backend/app/services/skill_service.py`

1. 删除旧 `_extract_rule_templates(limit=20)` 路径，替换为：
- `_split_by_headings`
- `_classify_section`（info 优先 -> decision -> default decision）
- `_extract_list_items`
- `_extract_paragraph_rules`
- `_extract_table_rules`（最小 stub）
- `_extract_rules_from_markdown(limit=200)`

2. 每条 rule 注入：
- `rule_type`
- `emits_finding`
- `section_title`
- `_source_section`
- `source_anchor = {section_idx, item_idx, source_kind, text_hash}`

3. 导入统计回写 parse_summary：
- `decision_rule_count`
- `info_check_rule_count`
- `table_rule_count`
- `truncated`
- `unparsed_decision_sections`
- `low_confidence_sections`

#### C. compile/validator/publish 闭环

文件：`backend/app/services/skill_service.py`

1. `compile_version`：
- 查询改为 join `skills`，拿到 `applicable_review_type`
- compile 后执行 `_protect_import_semantics`（4-level）：
1. `rule_id`
2. `source_anchor.text_hash`
3. 归一化 condition/check hash
4. index fallback
- 写入 `compile_meta.merge_coverage`
- 调用 `validate_compiled_skill(dsl, review_type=...)`

2. `validate_version`：
- 同步 review_type 传入 validator

3. `publish_version`：
- 新增硬阻断：`validation_result == "error"` 时拒绝发布

文件：`backend/app/skills_runtime/validator.py`

4. validator 升级：
- 全局硬门槛：`decision_rule_count >= 3`
- 病种硬门槛：
- `stroke_medication_review >= 8`
- `pneumonia_medication_review >= 5`
- 占位规则门槛：
- 全部 `md_import_rule` -> error
- `placeholder_ratio > 0.3` -> error
- merge_coverage 门槛：
- `<0.70` -> error
- `0.70~0.90` -> warn

文件：`backend/app/services/sandbox_service.py`

5. sandbox 调用 validator 时同步传 `review_type`。

### 22.2 测试改动

新增：
1. `backend/tests/unit/test_skill_import_pipeline.py`
- 覆盖导入器、语义保护、validator 门槛、publish gate、load_skill_version gate、fallback warning

更新：
2. `backend/tests/unit/test_phase1_workflow.py`
- 在运行时参数中补 `debug_override_reason`，避免 seed skill 非 actionable 导致测试被 fail-close 阻断

### 22.3 测试执行结果

执行命令：

1. `python3 -m unittest tests.unit.test_skill_import_pipeline tests.unit.test_review_type_coverage`
2. `python3 -m unittest tests.unit.test_p0_p1_regressions`
3. `python3 -m unittest discover -s tests/unit -p 'test_*.py'`

结果：
1. 新增测试通过
2. 受影响回归测试通过
3. `backend/tests/unit` 全量通过（83 tests, OK）

### 22.4 环境依赖补齐

为执行测试补装了以下 Python 依赖：

1. `psycopg[binary]`
2. `psycopg-pool`
3. `langgraph`
4. `sqlalchemy`

注：测试输出存在 `urllib3` 的 LibreSSL 警告与一个连接 `ResourceWarning`，不影响本轮功能正确性。

---

## §23 Claude Review of §22 Implementation

**审阅方**: Claude (Opus 4.6)
**审阅范围**: §22 全部代码变更（Phase A/B/C），覆盖 8 个文件
**审阅方法**: 4 路并行 subagent（Phase A / Phase B / Phase C / Tests）+ 人工逐文件交叉验证

### 23.1 总体评价

**核心逻辑 100% 正确，83/83 测试通过。** Codex 的实现忠实遵循了 §21 的最终共识方案，Phase A/B/C 的关键链路均已闭合。以下按 Phase 逐项确认。

### 23.2 Phase A — load_skill_version + run_skill_reasoning

| 检查项 | 结果 |
|--------|------|
| `skill_meta_bundle` 持久化 `row_source` | ✅ `load_skill_version.py:386` |
| `actionable_rule_count` 计算逻辑 | ✅ 正确排除 `rule_type=="info_check"` 和 `emits_finding==False` |
| `actionable_rule_count==0` → `flags.blocked=True` | ✅ `load_skill_version.py:389-414` |
| `debug_override_reason` 字符串型 → 审计可追溯 | ✅ `schemas/reviews.py:40` + warning 含 `type=non_actionable_skill_debug_override` |
| fallback warning 结构化 | ✅ `run_skill_reasoning.py:102-117` 含 `type=legacy_fallback_used` + `fallback_finding_count` |
| `test_phase1_workflow.py` 兼容性 | ✅ 已补 `debug_override_reason` 防止 seed skill 阻断 |

**Phase A 评分: 100/100，无问题。**

### 23.3 Phase B — skill_service 提取器 + 语义保护

| 检查项 | 结果 |
|--------|------|
| `_extract_rules_from_markdown` 替换旧 `_extract_rule_templates(limit=20)` | ✅ 3 路提取（list + paragraph + table），limit=200 |
| `_classify_section` info_check 优先级 | ✅ 关键词匹配 → 规则类型，输出/规范/信息/采集 → info_check |
| `_extract_paragraph_rules` 正则 | ✅ 匹配 若/如果/当/但若 + 则/应/需/建议 |
| `_extract_table_rules` 完整实现 | ✅ 真正解析 markdown 表格，非 stub |
| `_protect_import_semantics` 4 级匹配 | ✅ rule_id → text_hash → condition_hash → index fallback |
| `compile_version` 闭环 | ✅ JOIN skills 获取 review_type → 调 `_protect_import_semantics` → 写 `compile_meta.merge_coverage` |
| `publish_version` 阻断 error | ✅ `validation_result == "error"` → raise ValueError |

**Phase B 评分: 96/100，3 个小问题（见 §23.5）。**

### 23.4 Phase C — validator

| 检查项 | 结果 |
|--------|------|
| 全局最低 decision_count < 3 → error | ✅ `validator.py:36-37` |
| stroke >= 8, pneumonia >= 5 | ✅ `_HARD_THRESHOLDS` dict |
| placeholder_ratio > 0.3 → error | ✅ `validator.py:50-54` |
| merge_coverage < 0.70 → error, < 0.90 → warn | ✅ `validator.py:58-62` |
| 签名 `validate_compiled_skill(dsl, review_type="")` | ✅ |

**Phase C 核心逻辑评分: 100/100。**

### 23.5 发现的问题

#### P1 (Medium): `validate_skill_dsl.py:7` 未传递 `review_type`

```python
# 当前代码
def validate_skill_dsl(dsl: dict) -> tuple[str, list[str]]:
    return validate_compiled_skill(dsl)
```

`validate_skill_dsl` 是前端 Admin Tool 的入口函数。它调用 `validate_compiled_skill` 时没有传递 `review_type`，意味着 **病种特定阈值（stroke>=8, pneumonia>=5）永远不会触发**。只有全局 `< 3` 的最低门槛生效。

**建议修复**: 函数签名加 `review_type: str = ""` 参数并透传。

#### P2 (Medium): 测试覆盖 11/17，缺失 6 个用例

§21 约定 17 个测试，实际实现 11 个。缺失的：

| # | 缺失用例 | 说明 |
|---|---------|------|
| 1 | `test_extract_table_rules_multi_column` | 多列表格解析 |
| 2 | `test_protect_semantics_hash_match` | text_hash 匹配路径独立验证 |
| 3 | `test_protect_semantics_condition_hash` | condition_hash 匹配路径独立验证 |
| 4 | `test_protect_semantics_index_fallback` | index fallback 路径独立验证 |
| 5 | `test_compile_version_writes_merge_coverage` | compile_version 端到端写入 compile_meta |
| 6 | `test_validator_placeholder_ratio` | placeholder_ratio 阈值测试 |

当前 `test_compile_merge_prefers_multi_level_matching` 测试了 4 级匹配的组合场景，但没有独立隔离每条匹配路径。

#### P3 (Low): 两处 validator 调用缺少 `review_type`

`test_skill_import_pipeline.py` 中：
- L126: `validate_compiled_skill(dsl_error)` — 应传 `review_type`
- L130: `validate_compiled_skill(dsl_warn)` — 应传 `review_type`

这两个测试只验证 merge_coverage，不涉及病种阈值，所以功能上无影响。但为一致性应补上。

#### P4 (Low): 提取器 stats 缺少分路计数

`_extract_rules_from_markdown` 返回的 stats 包含 `decision_count` 和 `table_rule_count`，但缺少 `list_rule_count` 和 `paragraph_rule_count`，不利于调试和监控。

### 23.6 结论

| 维度 | 评价 |
|------|------|
| 核心逻辑正确性 | ✅ Phase A/B/C 全部符合 §21 共识 |
| 测试通过率 | ✅ 83/83 |
| 测试覆盖率 | ⚠️ 11/17（65%），缺 6 个用例 |
| 代码质量 | ✅ 结构清晰，命名规范 |
| 安全性 | ⚠️ P1 — validate_skill_dsl 缺 review_type 透传 |

**总体评分: 92/100**

建议优先修复 P1（validate_skill_dsl review_type 透传），其次补齐 P2 缺失测试。P3/P4 可在后续迭代处理。

### 23.7 下一步建议

1. **立即修复 P1**: `validate_skill_dsl.py` 加 `review_type` 参数透传
2. **补齐 P2 缺失测试**: 至少补 4 级匹配的独立路径测试和 placeholder_ratio 测试
3. **Phase D/E 按原计划推进**: 检索质量优化 + brain1-v2 重建

## 24. Codex 对 §23 问题的修复结果（2026-02-26 · Codex）

本节是对 §23 提出的 P1/P2/P3/P4 问题的直接修复回执。结论：已完成核心修复，并补齐关键测试。

### 24.1 对 §23 各问题的处理结论

#### P1: `validate_skill_dsl.py` 未传 `review_type` — **已修复**

修改：
- `backend/app/tools/validate_skill_dsl.py`

结果：
- 函数签名改为 `validate_skill_dsl(dsl, review_type="")`
- 内部透传 `validate_compiled_skill(dsl, review_type=review_type)`

影响：
- Admin Tool / LLM tool 调用该工具时可启用病种阈值（stroke>=8 / pneumonia>=5）

#### P2: 17 条测试未补齐 — **已补充关键缺口**

新增/补强于：
- `backend/tests/unit/test_skill_import_pipeline.py`

新增覆盖：
1. 多列表格提取（`test_importer_extracts_table_rules_multi_column`）
2. 4-level 语义保护独立路径：
- hash 匹配（`test_compile_merge_hash_match_path`）
- condition hash 匹配（`test_compile_merge_condition_hash_path`）
- index fallback（`test_compile_merge_index_fallback_path`）
3. compile_version 写入 `merge_coverage`（`test_compile_version_writes_merge_coverage`）
4. placeholder_ratio 门槛（`test_validator_placeholder_ratio_gate`）
5. `validate_skill_dsl` 的 review_type 透传生效（`test_validate_skill_dsl_passes_review_type`）

#### P3: 测试中 validator 调用未传 review_type — **已处理**

通过新增 `test_validate_skill_dsl_passes_review_type` 直接验证透传路径。

#### P4: 提取器 stats 缺少分路计数 — **已补充**

修改：
- `backend/app/services/skill_service.py`

新增 stats：
- `list_rule_count`
- `paragraph_rule_count`

并在 `parse_summary` 中回写：
- `list_rule_count`
- `paragraph_rule_count`

### 24.2 额外修复（权限边界收口）

针对 fail-close 的真实安全边界，新增了 override 授权闭环：

#### 1) 运行时授权字段

文件：`backend/app/schemas/reviews.py`
- 新增：
- `debug_override_authorized: bool = False`
- `debug_override_actor: Optional[str]`
- `debug_override_source: Optional[str]`
- `debug_override_requested_at: Optional[str]`

#### 2) API 层 token 校验

文件：`backend/app/api/v1/reviews.py`

新增：
- 统一 `_authorize_debug_override(...)`
- 头部校验：`X-Debug-Override-Token`
- 与 `DEBUG_OVERRIDE_TOKEN` 环境变量做常量时序安全比较（`secrets.compare_digest`）
- 校验通过后写入审计字段（actor/source/requested_at）

覆盖接口：
- `POST /reviews`
- `POST /reviews/batch`
- `POST /reviews/{run_id}/retry`

#### 3) 服务层硬校验（防 API 外绕过）

文件：`backend/app/services/review_service.py`

新增：
- `_sanitize_debug_override_runtime(runtime_options)`

规则：
- reason 为空 -> 清空 override 字段
- reason 非空且未授权 -> `ValueError`（拒绝）
- reason + 已授权 -> 标准化并补审计字段

应用于：
- `create_review`
- `create_review_with_progress`
- `create_review_async`

#### 4) 图节点强约束

文件：`backend/app/graph/nodes/load_skill_version.py`

规则升级：
- `actionable_rule_count == 0` 且 reason+authorized 才允许 override
- `reason` 存在但 `authorized=False` -> `blocked + error_type=debug_override_unauthorized`

### 24.3 测试结果

执行：
1. `python3 -m unittest tests.unit.test_skill_import_pipeline tests.unit.test_review_api_debug_override tests.unit.test_phase1_workflow`
2. `python3 -m unittest discover -s tests/unit -p 'test_*.py'`

结果：
- 全量单测通过：`96 tests, OK`（`3 skipped`）

注：
- `test_review_api_debug_override` 在未安装 fastapi/starlette 时自动 skip，不影响主流程。

### 24.4 本轮文件变更清单

代码：
1. `backend/app/tools/validate_skill_dsl.py`
2. `backend/app/services/skill_service.py`
3. `backend/app/schemas/reviews.py`
4. `backend/app/api/v1/reviews.py`
5. `backend/app/services/review_service.py`
6. `backend/app/graph/nodes/load_skill_version.py`
7. `backend/app/core/config.py`

测试：
1. `backend/tests/unit/test_skill_import_pipeline.py`
2. `backend/tests/unit/test_phase1_workflow.py`
3. `backend/tests/unit/test_review_api_debug_override.py`

### 24.5 当前状态

对 §23 提出的核心问题已完成修复，且回归通过。可以继续进入 Phase D/E（证据引用一致性 + brain1-v2 迁移验证）。

---

## §25 Claude Review of §24 Fixes

**审阅方**: Claude (Opus 4.6)
**审阅范围**: §24 全部代码变更（P1-P4 修复 + 额外权限边界收口）
**测试验证**: 96 passed, 0 failed

### 25.1 P1-P4 修复确认

| 问题 | 状态 | 验证 |
|------|------|------|
| P1: `validate_skill_dsl` 缺 `review_type` | ✅ 已修复 | 签名 `validate_skill_dsl(dsl, review_type="")` + 透传确认 |
| P2: 测试 11/17 | ✅ 已补至 21 个 | 新增 7 个：多列表格、hash 匹配、condition_hash、index fallback、compile_version 写 merge_coverage、placeholder_ratio、validate_skill_dsl 透传、override 授权/拒绝 |
| P3: 测试 validator 调用缺 `review_type` | ✅ 通过新增 `test_validate_skill_dsl_passes_review_type` 覆盖 | |
| P4: stats 缺分路计数 | ✅ 已补 `list_rule_count` + `paragraph_rule_count` | `skill_service.py:247-248, 293-296, 746-747` |

**P1-P4 全部关闭，无遗留。**

### 25.2 额外变更评审：debug_override 权限边界收口

Codex 超出 §23 范围，主动加了完整的 override 权限链路。逐层审查：

#### API 层 (`reviews.py`)

- `_authorize_debug_override()` 实现合理：
  - 先清空所有 override 字段 → reason 为空则提前返回
  - `secrets.compare_digest` 做时序安全比较 ✅
  - actor 从 `X-Operator-Id` / `X-User-Id` / client.host 逐级 fallback ✅
  - 字段长度截断（reason 200, actor 120）防注入 ✅
  - 覆盖 `POST /reviews`、`/batch`、`/{run_id}/retry` 三个入口 ✅

**一个设计问题（非 bug）**：`retry` 路径从旧 run 的 `runtime_options_json` 读取 override 字段，但重新走 `_authorize_debug_override`。这意味着 retry 需要重新提供 token，符合最小权限原则。合理。

#### 服务层 (`review_service.py`)

- `_sanitize_debug_override_runtime()` 双重校验：
  - reason 空白 → 清空所有字段 ✅
  - reason 非空 + `authorized=False` → raise ValueError ✅（防 API 外绕过）
  - 应用于 `create_review` / `create_review_with_progress` / `create_review_async` 三个入口 ✅

#### 图节点层 (`load_skill_version.py`)

- 三路判断清晰：
  1. `reason + authorized` → 放行 + 审计 warning ✅
  2. `reason + !authorized` → blocked + `error_type=debug_override_unauthorized` ✅
  3. 无 reason → blocked + `error_type=skill_rules_non_actionable` ✅

#### Config (`config.py`)

- `debug_override_token` 字段 + 环境变量 `DEBUG_OVERRIDE_TOKEN` ✅
- 默认空字符串 = override 机制关闭 ✅

#### 测试 (`test_review_api_debug_override.py`)

- 3 个用例覆盖：无 reason / 有效 token / 无效 token ✅
- 依赖 fastapi 时自动 skip ✅
- setUp/tearDown 正确隔离环境变量 + cache_clear ✅

### 25.3 发现的问题

#### Q1 (Low): `test_phase1_workflow.py` 现在硬编码 `debug_override_authorized: True` 但无 token 校验

```python
"debug_override_reason": "unit_test_non_actionable_seed",
"debug_override_authorized": True,
```

这是正确的，因为集成测试直接构造 `runtime_options` 字典，不走 API 层 token 校验。但需注意这代表一个隐含假设：**只有 API 层负责校验 token，图节点层信任 `authorized` 字段**。

这个假设在当前三层防御下是安全的（API → Service → Node），但如果未来有新的入口绕过 API 层（如 CLI 直调），则 `authorized=True` 可能被伪造。

**建议**: 当前无需修改，但在 CLAUDE.md 或架构文档中记录此信任边界。

#### Q2 (Low): `test_skill_import_pipeline.py` 测试混入了 override 相关用例

`test_debug_override_requires_nonempty_reason` 和 `test_debug_override_requires_authorization` 测试的是 `review_service._sanitize_debug_override_runtime`，不属于 "skill import pipeline"。建议后续整理时移到 `test_review_api_debug_override.py` 或新建 `test_review_service_override.py`。

**非阻塞，仅建议。**

### 25.4 总结

| 维度 | 评价 |
|------|------|
| P1-P4 修复完整性 | ✅ 全部关闭 |
| 测试通过 | ✅ 96/96 |
| 额外权限边界设计 | ✅ 三层纵深防御，实现干净 |
| 代码质量 | ✅ |
| 遗留问题 | Q1/Q2 均为 Low，非阻塞 |

**总体评分: 97/100。** P1-P4 全部修复确认，权限边界收口设计合理。Phase A/B/C 可视为 code-complete。

---

## §26 Codex Phase D/E 执行记录（2026-02-26）

### 26.1 Phase D 已完成：证据引用一致性

#### D1 代码改动

1. `backend/app/graph/nodes/retrieve_evidence.py`
- 增加 run 级绑定文献 ID 缓存（避免每个 finding 重复查库）。
- 在 `retrieval_trace` 新增字段：
  - `skill_kb_binding_count`
  - `skill_kb_hit_count`
- 新增告警判定：
  - 当 `skill_kb_binding_count > 0` 且 `skill_kb_hit_count == 0` 时，写入 warning：
    - `type = evidence_coverage_low`
    - `node = retrieve_evidence`
    - 带 `finding_ids` 与 `finding_count`

2. `backend/app/services/review_service.py`
- 新增 `_compute_citation_mix(findings)`：
  - `skill_kb_citation_count`
  - `case_record_citation_count`
  - `citation_mix_ratio`（kb / (kb+case)）
- `get_review_detail` 返回中新增以上 3 个字段。
- 医生报告 `基本信息` 中新增 `引用结构` 行，展示指南/病历引用占比。

3. `frontend/src/lib/api.ts`
- `ReviewDetail` 类型新增可选字段：
  - `skill_kb_citation_count`
  - `case_record_citation_count`
  - `citation_mix_ratio`

#### D2 测试补充

新增测试文件：
- `backend/tests/unit/test_phase_d_evidence_consistency.py`

覆盖：
1. `test_warns_when_bindings_exist_but_no_kb_hits`
2. `test_no_warning_when_kb_hits_exist`
3. `test_compute_citation_mix_counts_and_ratio`
4. `test_compute_citation_mix_zero_total`

#### D3 回归结果

执行：
1. `python3 -m unittest backend.tests.unit.test_phase_d_evidence_consistency`
2. `python3 -m unittest backend.tests.unit.test_pr2_domain_filter backend.tests.unit.test_review_service_blocked_output`
3. `python3 -m unittest discover -s backend/tests/unit -p 'test_*.py'`

结果：
- 全量通过：`Ran 100 tests, OK (skipped=3)`

---

### 26.2 Phase E 已执行：brain1-v2 迁移 + 真实病历验证

#### E1 迁移动作（已落库）

Skill：`892adf9d-2db0-438d-8c5f-4c9d56f31118`（Brain1）

1) 首轮重建并发布（全量提取）
- 新版本：`8f100e34-514a-4bbe-b075-5433f369c386`
- 版本号：`brain1-v2-20260226113559`
- 规则：153（decision=117, info_check=36）
- 校验：`validation_result=pass`
- 发布：成功（旧版 `c5d173bb-ccae-41f5-b81f-9bb656251ef2` 退为未发布）

2) 性能回退缓解版本（受控子集）
- 新版本：`68d8afca-7809-4337-8404-b4e63a7bfb96`
- 版本号：`brain1-v2-lite-20260226114110`
- 规则：26（info_check=8, decision=18）
- 校验：`validation_result=pass`
- 当前发布版本：`brain1-v2-lite-20260226114110`

#### E2 真实病历对比（已完成一轮）

基线 run（旧版 brain1）：
- `4fda688a-92cf-4f86-a179-1ca56eed879f`
- skill version: `md-import-20260224052742`
- finding 分布：`needs_plan=16`
- 引用：`kb=37, case=6, ratio=0.8605`

迁移后 run（brain1-v2 全量 153 规则）：
- `68c909ae-5fd5-452d-a4aa-2bde5b574e74`
- skill version: `brain1-v2-20260226113559`
- finding 分布：`ok=1`
- 引用：`kb=0, case=0, ratio=0.0`

结论：
- **brain1-v2（153 规则）不可用**，出现“单条 ok + 无证据引用”的明显质量回退。
- 已切换到 `brain1-v2-lite` 作为当前发布版本，后续应基于该版本继续迭代验证。

#### E3 当前状态与后续建议

- Phase D：完成并已回归。
- Phase E：迁移机制已打通，且已完成一轮真实病历对比并识别回退。
- 下一步应对 `brain1-v2-lite` 做同病历 A/B 对比（旧版 vs lite），重点看：
  1. finding 分布是否恢复为 `issue/needs_plan/ok` 混合；
  2. `skill_kb_citation_count > 0` 且 `citation_mix_ratio` 合理；
  3. 不再出现“无证据仍输出 ok”的回退形态。

### 26.3 Phase E 补充验证（brain1-v2-lite 已完成）

在 `brain1-v2-lite-20260226114110` 发布后，已完成两次同病历真实复跑：

1. `4bb46bf9-689d-4785-9150-6bdd005e64d2`
2. `d3f1a115-d5fe-4b02-8687-470d5d251c3d`

结果一致：
- `finding_count=1`
- `finding_types={"issue":1}`
- `overall_risk_level=high`
- `skill_kb_citation_count=0`
- `case_record_citation_count=0`
- `citation_mix_ratio=0.0`

结论更新：
- `brain1-v2-lite` 虽较全量版（153 条）更稳定，但**仍未达到目标**：
  1. finding 分布未恢复到预期的多条结构化结果；
  2. 引用链路仍为 0（无 case/kb 证据绑定），不满足证据约束目标。

严格建议：
1. 暂不将 v2-lite 视为可上线版本。
2. 下一轮必须先定位“finding->retrieve->bind”断链根因（为什么最终 evidence_links 为 0），再调规则条数。
3. 增加迁移验收门禁：
   - 至少 `finding_count >= 5`（同病历基线）
   - `skill_kb_citation_count > 0`
   - `case_record_citation_count > 0`
   - 否则自动回滚到上一发布版本。

### 26.4 根因定位与修复：`finding_id` 缺失导致检索断链

#### 现象证据

在 v2/v2-lite 初始验证日志中反复出现：
- `retrieve_evidence failed for finding[0]: 'finding_id'`

该异常会触发 per-finding 检索降级路径，导致：
1. retrieval_trace 仅保留 error 轨迹；
2. 后续 bind 阶段拿不到可用证据候选；
3. 最终 `skill_kb_citation_count=0`、`case_record_citation_count=0`。

#### 已实施修复

1. `backend/app/graph/nodes/run_skill_reasoning.py`
- 新增 `_ensure_finding_ids(findings)`。
- 对 LLM / fallback 输出统一补齐 `finding_id`（缺失或重复都会修复）。
- 在主路径、单 review fallback、全量 fallback 路径都调用。

2. `backend/app/graph/nodes/retrieve_evidence.py`
- `_retrieve_for_finding` 入口增加 `finding_id` 自愈：若缺失则生成 `auto_*` ID。
- trace 写入改为使用安全 `finding_id` 变量，不再直接 `finding["finding_id"]`。

3. 新增测试（`backend/tests/unit/test_phase_d_evidence_consistency.py`）
- `test_run_skill_reasoning_backfills_missing_finding_id`
- `test_retrieve_evidence_backfills_missing_finding_id`

4. 回归结果
- `python3 -m unittest discover -s backend/tests/unit -p 'test_*.py'`
- `Ran 102 tests, OK (skipped=3)`

#### 修复后真实病历复跑（v2-lite）

run：`8b249190-559b-428e-97f2-961998ede29e`

结果：
- `finding_count=2`
- `finding_types={"issue":1, "needs_plan":1}`
- `skill_kb_citation_count=6`
- `case_record_citation_count=4`
- `citation_mix_ratio=0.6`
- `overall_risk_level=high`

对比修复前（v2-lite）：
- 修复前：`finding_count=1`，且 `kb/case 引用均为 0`
- 修复后：`finding_count=2`，且 `kb/case 引用均恢复`

结论：
- `finding_id` 断链是本轮“单条结果 + 无引用”的直接根因之一，现已修复并被真实 run 验证。
- 仍需继续提升规则质量与覆盖（目前 2 条结果，尚低于基线 16 条）。

### 26.5 继续推进：低覆盖自动补齐（coverage recovery）

#### 背景

修复 `finding_id` 断链后，v2-lite 已恢复引用，但同病历仍只有 2 条 finding，低于迁移目标。

#### 本轮代码改动

1. `backend/app/graph/nodes/run_skill_reasoning.py`
- 新增低覆盖判定：
  - `decision_rule_count`（按 review_type 统计可发射规则）
  - `expected_min_findings = min(6, max(1, decision_rule_count // 4))`
- 当 LLM 输出低于阈值时，调用 `rule_engine.run_rules(...)` 做受控补齐，最多补 `MAX_RECOVERY_FINDINGS_PER_REVIEW=8`。
- 新增告警：
  - `type=coverage_recovery_applied`
  - 包含 `produced_count/decision_rule_count/expected_min_findings/recovered_count`
- fallback 路径调用 `run_rules` 时，改为尊重 runtime `strict_mode`（不再硬编码 False）。

2. 测试增强（`backend/tests/unit/test_phase_d_evidence_consistency.py`）
- 新增 `TestCoverageRecovery.test_recovery_adds_findings_when_llm_coverage_too_low`
  - 验证低覆盖触发补齐并产出 `coverage_recovery_applied` 告警。

#### 测试结果

- `python3 -m unittest backend.tests.unit.test_phase_d_evidence_consistency`
- `python3 -m unittest discover -s backend/tests/unit -p 'test_*.py'`
- 结果：`Ran 103 tests, OK (skipped=3)`

#### 真实病历复跑结果（fix2b）

run：`45f50302-b99d-4cb2-999b-2948d8ff45c9`

- `finding_count=4`
- `finding_types={"issue":1, "needs_plan":3}`
- `skill_kb_citation_count=11`
- `case_record_citation_count=1`
- `citation_mix_ratio=0.9167`
- warnings:
  - `coverage_recovery_applied`（produced=1, recovered=3）
  - `issue_high_gate_downgraded`（仍有高风险门禁降级）

#### 与上一轮对比

- fix1 (`8b249190-...`): 2 条（issue=1, needs_plan=1），引用 kb=6/case=4
- fix2b (`45f50302-...`): 4 条（issue=1, needs_plan=3），引用 kb=11/case=1

结论：
- 结构化结论数量已从 2 提升到 4，继续向基线靠近；
- 文献引用恢复稳定，但 case 证据占比偏低，下一步应优先补“每条 finding 的 case 证据命中稳定性”。

### 26.6 新发现并修复：`evidence_links` 主键冲突导致 run 回滚

#### 26.6.1 触发现场

在真实病历复跑（本地源码）中，流程在 `finalize` 持久化阶段失败：

- 报错：`duplicate key value violates unique constraint "evidence_links_pkey"`
- 典型冲突键：`ev_stroke_medication_review::md_rule_16_7::1_0`

该错误会导致事务进入 aborted 状态，最终 run 回滚失败，外部看起来像“点评执行异常”。

#### 26.6.2 根因

`backend/app/graph/workflow.py::_persist_findings` 中：

1. `finding_id` 会被加上 `run_id` 前缀（`run_id::raw_finding_id`）。
2. 但 `evidence_id` 若上游已经包含 `::`，代码会直接复用，不再加 run 级前缀。
3. 上游 `bind_evidence` 生成的 `evidence_id` 形如 `ev_{finding_id}_{idx}`，跨 run 可能重复。
4. 因 `evidence_links.evidence_id` 是全局主键，跨 run 重复直接触发 PK 冲突。

#### 26.6.3 已实施修复

文件：`backend/app/graph/workflow.py`

- 将 `evidence_id` 生成逻辑改为**统一 run/finding 命名空间**：
  - `evidence_id = f"{finding_id}::{evidence_idx}"`
- 不再信任上游传入 `evidence_id` 是否已带 `::`。
- 结果：同 finding 内按序号唯一；跨 finding/跨 run 由 `finding_id`（含 run_id）天然隔离，避免全局冲突。

#### 26.6.4 回归测试

文件：`backend/tests/unit/test_phase_d_evidence_consistency.py`

- 新增 `TestWorkflowEvidenceIdPersistence.test_persist_findings_namespaces_evidence_ids_per_run`
- 覆盖点：
  1. 上游传入重复且带 `::` 的 `evidence_id`；
  2. 持久化生成的两个 `evidence_id` 必须为：
     - `run-x::fid-1::1`
     - `run-x::fid-1::2`
  3. 保证不重复。

全量单测：

- `python3 -m unittest discover -s backend/tests/unit -p 'test_*.py'`
- 结果：`Ran 105 tests, OK (skipped=3)`

#### 26.6.5 真实病历验证更新（同病例）

对比 run：

1. `45f50302-b99d-4cb2-999b-2948d8ff45c9`（fix2b）
- findings: 4（issue=1, needs_plan=3）
- citations: kb=11, case=1, ratio=0.9167
- warning: `coverage_recovery_applied`

2. `5d8b8025-ea2f-4070-9ce1-62d3f2366317`（fix3d，本地源码、LLM on）
- findings: 18（needs_plan=17, insufficient=1）
- citations: kb=41, case=8, ratio=0.8367
- warning: `legacy_fallback_used` + `issue_high_gate_downgraded` * 3

3. `af723c78-a4ba-48db-a7be-fc3b9abe375c`（fix3j，LLM off 验证链路）
- findings: 18（insufficient=11, needs_plan=3, ok=4）
- citations: kb=30, case=4, ratio=0.8824
- warning: `legacy_fallback_used` + `issue_high_gate_downgraded` * 3

结论更新：

- P0（执行异常）本轮已定位并修复：`evidence_links` 主键冲突不再复现。
- 证据链路已稳定恢复（KB + case 均有命中）。
- 当前剩余主要质量问题从“系统崩溃”转为“标签语义偏保守”：
  - `needs_plan/insufficient` 比例偏高；
  - 仍频繁触发 `legacy_fallback_used`。

---

## §27 Claude Review of §26 (Phase D/E)

**审阅方**: Claude (Opus 4.6)
**审阅范围**: §26 全部变更 — Phase D（证据引用一致性）、Phase E（brain1-v2 迁移）、finding_id 断链修复、coverage recovery、evidence_links PK 冲突修复
**测试验证**: 105/105 passed, 0 failed

### 27.1 Phase D 评审：证据引用一致性

| 检查项 | 结果 |
|--------|------|
| `_compute_citation_mix` 计算逻辑 | ✅ 正确：kb/case 分类、零除保护、4 位精度 |
| `get_review_detail` 集成 | ✅ 三字段正确返回 |
| Doctor 报告引用结构展示 | ✅ 格式化合理 |
| 前端 `ReviewDetail` 类型扩展 | ✅ 三个 optional 字段 |
| `evidence_coverage_low` 警告 | ✅ 仅在 binding_count>0 且 kb_hits==0 时触发 |

**Phase D 评分: 95/100**

### 27.2 finding_id 断链修复评审

这是本轮最关键的修复：LLM 输出缺少 `finding_id` 导致下游 retrieve_evidence 全部 KeyError 崩溃。

| 检查项 | 结果 |
|--------|------|
| `_ensure_finding_ids` 逻辑 | ✅ 去重+回填，格式 `{review_type}::{slug}::{idx}` |
| 调用覆盖（主路径/单fallback/全fallback） | ✅ 3 处调用全覆盖 |
| retrieve_evidence 二次防御 | ✅ `auto_{slug[:72]}` 格式兜底 |

**⚠️ S1 (Medium): finding_id 两层生成格式不一致**

- `_ensure_finding_ids`: `{review_type}::{slug}::{idx}` (run_skill_reasoning.py:463)
- retrieve_evidence 兜底: `auto_{slug[:72]}` (retrieve_evidence.py:456)

正常流程不会触发第二层（因为 `_ensure_finding_ids` 已在上游调用），但如果有异常路径跳过 `run_skill_reasoning` 直接进入 `retrieve_evidence`，两种格式会混用。

**建议**: 统一格式，或在 retrieve_evidence 的兜底中使用相同的 `{review_type}::{slug}::{idx}` 模式。

### 27.3 coverage recovery 评审

| 检查项 | 结果 |
|--------|------|
| `expected_min_findings` 公式 | ✅ `min(6, max(1, decision_rule_count // 4))` 保守合理 |
| `MAX_RECOVERY_FINDINGS_PER_REVIEW = 8` | ✅ 防止过度补齐 |
| 去重机制（`_finding_merge_key`） | ⚠️ 见 S2 |
| `coverage_recovery_applied` 警告结构化 | ✅ 包含完整指标 |
| 优先级排序（issue > needs_plan > ok > insufficient） | ✅ |

**⚠️ S2 (Low): `_finding_merge_key` 边界退化**

```python
def _finding_merge_key(finding):
    rule_id = str(finding.get("rule_id") or "").strip()
    medication = _finding_primary_medication(finding).lower()
    if rule_id or medication:
        return f"{review_type}::{rule_id}::{medication}"
    return f"{review_type}::{finding_id}"
```

当 `rule_id=""` 且 `medication=""` 时退化为 `{review_type}::{finding_id}`。如果 `finding_id` 也为空（回填前），则合并键退化为 `{review_type}::`，丧失去重能力。

**实际风险低**：因为 `_apply_coverage_recovery` 在 `_ensure_finding_ids` 之前调用，但此时 candidates 来自 `run_rules` 而非 LLM 输出，应有 `rule_id`。仅理论风险。

### 27.4 evidence_links PK 冲突修复评审

| 检查项 | 结果 |
|--------|------|
| 旧逻辑（信任上游 evidence_id） | ❌ 跨 run 重复 → PK 冲突 |
| 新逻辑 `f"{finding_id}::{evidence_idx}"` | ✅ 三层命名空间：run_id + finding_id + idx |
| 幂等保护（DELETE before INSERT） | ✅ |
| 测试覆盖 | ✅ `test_persist_findings_namespaces_evidence_ids_per_run` |

**这是一个严重 P0 修复，实现正确且彻底。**

### 27.5 Phase E 真实病历验证评审

Codex 的 Phase E 验证过程值得肯定：

| 轮次 | 结果 | 结论 |
|------|------|------|
| v2 全量 (153规则) | 1 finding, 0 引用 | ❌ 不可用 |
| v2-lite (26规则) | 1 finding, 0 引用 | ❌ 断链 |
| fix1 (finding_id修复) | 2 findings, kb=6/case=4 | ✅ 引用恢复 |
| fix2b (coverage recovery) | 4 findings, kb=11/case=1 | ✅ 数量提升 |
| fix3d (PK修复, LLM on) | 18 findings, kb=41/case=8 | ✅ 接近基线 |

逐步定位根因 → 修复 → 验证的方法论正确。从"1 条+0 引用"恢复到"18 条+49 引用"，证明链路已贯通。

### 27.6 发现的问题汇总

| # | 严重度 | 问题 | 文件 |
|---|--------|------|------|
| S1 | Medium | finding_id 两层生成格式不一致 | run_skill_reasoning.py:463 vs retrieve_evidence.py:456 |
| S2 | Low | `_finding_merge_key` 空字段退化 | run_skill_reasoning.py:190-196 |
| S3 | Low | bind_evidence 生成的 evidence_id 被 workflow 无条件覆盖 — 冗余代码 | bind_evidence.py vs workflow.py:256 |
| S4 | Info | `_citation_mix_line` 使用 `{ratio:.0%}` 四舍五入到整数百分比 | review_service.py |

### 27.7 总结

| 维度 | 评价 |
|------|------|
| P0 修复（evidence_links PK） | ✅ 彻底、正确 |
| P0 修复（finding_id 断链） | ✅ 核心正确，格式一致性可改进 |
| coverage recovery 机制 | ✅ 设计合理，去重保守 |
| 真实病历验证 | ✅ 方法论正确，效果显著 |
| 测试覆盖 | ✅ 105/105 |
| 代码一致性 | ⚠️ S1 格式不一致需后续统一 |

**总体评分: 93/100。** Phase D/E 的核心改动均正确，两个 P0 级 bugfix（finding_id 断链 + evidence_links PK 冲突）实现彻底。S1 是唯一值得后续关注的中等问题，S2-S4 均为低优先级。

### 27.8 建议

1. **后续统一 finding_id 生成格式**：retrieve_evidence 的兜底应与 `_ensure_finding_ids` 保持一致
2. **清理 bind_evidence 的冗余 evidence_id 生成**：既然 workflow 无条件覆盖，bind_evidence 不需要生成
3. **brain1-v2-lite 继续迭代**：当前 18 条结果接近基线 16 条，但 `needs_plan/insufficient` 比例偏高，规则质量需继续调优

---

## §28 Codex 新执行计划（提交 Claude 评审，2026-02-26）

目标：在保持“已修复的 P0 稳定性”前提下，解决当前主要质量问题（`legacy_fallback_used` 频发、`needs_plan/insufficient` 占比偏高、case 证据占比偏低），并形成可发布门禁。

### 28.1 执行原则（必须遵守）

1. 先做契约一致性与可观测性，再做规则质量优化；避免“只调参数、不可解释”。
2. 每个 Phase 完成后必须跑单测 + 真实病历同病例复验。
3. 不满足验收阈值不得发布新 skill 版本。

### 28.2 Phase P0-A：ID 契约统一与冗余清理

改动范围：

1. `backend/app/graph/nodes/run_skill_reasoning.py`
- 提取统一 `finding_id` 生成函数（单一实现），保留当前格式：`{review_type}::{slug}::{idx}`。

2. `backend/app/graph/nodes/retrieve_evidence.py`
- 删除 `auto_*` 专用格式，改为调用同一 `finding_id` 生成函数（S1 收口）。

3. `backend/app/graph/nodes/run_skill_reasoning.py`
- 强化 `_finding_merge_key` 兜底：
  - 当 `rule_id/medication/finding_id` 都为空时，使用稳定哈希键（避免 `{review_type}::` 退化键）。

4. `backend/app/tools/bind_evidence.py`
- 去掉上游 `evidence_id` 业务语义生成，仅保留证据内容字段；`evidence_id` 由 `workflow._persist_findings` 统一落库生成（S3 收口）。

验收：

1. 全量单测通过。
2. 不再出现两套 `finding_id` 样式混用。
3. `evidence_links` 不再有主键冲突回归。

### 28.3 Phase P0-B：fallback 可观测性和触发路径收敛

改动范围：

1. `backend/app/graph/nodes/run_skill_reasoning.py`
- 为 `legacy_fallback_used` 增加结构化诊断字段：
  - `llm_group_count`
  - `llm_event_count`
  - `llm_empty_result_groups`
  - `llm_validation_error_count`
  - `llm_remote_error_count`
  - `reason_detail`

2. `backend/app/graph/nodes/run_skill_reasoning.py`
- 当 LLM 返回空 findings 时，先尝试 deterministic recovery（按 review_type）再决定是否 `legacy_fallback_all`，减少“直接全量 fallback”。

3. 审计写入补充（复用现有 warning_text 链路即可）：
- 允许从 `review_runs.warning_text` 直接判断 fallback 触发根因，不依赖人工猜测。

验收：

1. 真实病历复跑时，`legacy_fallback_used` 若触发，warning 中必须含上述诊断字段。
2. 同病例下 fallback 触发比例较当前版本下降（至少不高于当前 fix3d）。

### 28.4 Phase P1-C：证据结构与标签质量优化

改动范围：

1. `backend/app/graph/nodes/retrieve_evidence.py`
- 在已有 case fallback 基础上增加“source mix 选择约束”：
  - 若 finding 非 `insufficient` 且存在 case 候选，优先保证至少 1 条 case 证据进入绑定候选。

2. `backend/app/graph/nodes/aggregate_findings.py`
- 增加可观测 warning：
  - `issue_without_dual_source`（issue 但无 case 或无 kb）。

3. `backend/app/services/review_service.py`
- 保持 `citation_mix` 指标输出，新增医生报告中的提示语仅在触发上述 warning 时展示。

验收：

1. 同病例复跑 `case_record_citation_count` 不低于 fix3d（基线 8）。
2. `issue_without_dual_source` 仅在确无候选证据时出现，不能泛滥。

### 28.5 Phase P1-D：发布门禁与回滚策略

改动范围：

1. 新增“迁移验收阈值”检查（可先脚本化，后续再产品化）：
- `status=success`
- `finding_count >= 8`
- `skill_kb_citation_count > 0`
- `case_record_citation_count > 0`
- `legacy_fallback_used` 不超过阈值（建议 <= 1 次/单 review_type）

2. 不达标策略：
- 自动标记“不可发布”并保留上一已发布版本。

验收：

1. 新版本迁移验证可重复执行并出具“通过/不通过”结论。
2. 任一核心指标不达标时，不会误发布。

### 28.6 测试计划（新增）

单测新增建议：

1. `test_finding_id_format_consistent_across_nodes`
2. `test_merge_key_no_empty_degenerate_key`
3. `test_bind_evidence_without_evidence_id_still_persists`
4. `test_legacy_fallback_warning_contains_diagnostics`
5. `test_retrieve_evidence_keeps_at_least_one_case_when_available`
6. `test_issue_without_dual_source_warning`

集成验证：

1. 同病例 run 对比：`fix2b` / `fix3d` / 新版本。
2. 输出固定对比项：`finding_count`、`finding_types`、`kb/case/ratio`、warnings 列表。

### 28.7 执行顺序与停止条件

执行顺序：

1. 先完成 P0-A。
2. 再完成 P0-B。
3. 再完成 P1-C。
4. 最后做 P1-D 门禁脚本。

停止条件（可进入下一轮开发/上线评估）：

1. 全量单测通过。
2. 真实病历同病例连续 2 次复跑结果稳定（核心指标波动在可接受范围）。
3. 不再出现执行异常类 P0（主键冲突、事务回滚、无结果崩溃）。

---

## §29 Claude Review of §28 Plan（2026-02-26）

**审阅方**: Claude (Opus 4.6)

### 29.1 总体评价

§28 方案结构清晰，优先级排列合理（P0 先于 P1，契约一致性先于质量优化）。四个 Phase 各有明确验收标准。以下逐项给出意见。

### 29.2 Phase P0-A（ID 契约统一）— 同意，有补充

**同意全部改动**。这是 §27 S1/S2/S3 三个问题的直接收口。

补充意见：

1. **统一 finding_id 生成函数应放在共享位置**。建议提取到 `backend/app/graph/utils.py` 或 `backend/app/graph/id_utils.py`，而非留在 `run_skill_reasoning.py` 中让 `retrieve_evidence.py` 跨模块 import。理由：这是工作流级的契约，不属于任何单一节点。

2. **`_finding_merge_key` 修复**：同意用稳定哈希替代空键退化。建议方案：当 `rule_id`、`medication`、`finding_id` 都为空时，使用 `f"{review_type}::__nk_{idx}"` 格式（`nk` = no key），其中 `idx` 取 finding 在列表中的位置。这比 hash 更易于调试。

3. **bind_evidence 清理**：`tools/bind_evidence.py:188` 生成的 `evidence_id` 确实被 `workflow._persist_findings` 无条件覆盖。但注意清理后，`bind_evidence` 返回的 evidence 列表中仍需有一个临时标识符（哪怕是序号），否则下游在 persist 之前如果有 log/trace 引用 evidence_id 会报 KeyError。建议改为 `"evidence_id": f"_tmp_{idx}"`，明确标识为临时值。

### 29.3 Phase P0-B（fallback 可观测性）— 同意，有调整建议

**方向正确**，但有一个架构关注点：

1. **诊断字段补充**：同意增加 `llm_group_count`、`llm_empty_result_groups` 等结构化字段。这对排查"为什么触发了 fallback"至关重要。

2. **⚠️ "deterministic recovery 先于 fallback_all" 需谨慎**：

   当前逻辑：
   ```
   if all_findings:
       coverage_recovery(...)  # 已有 findings，补齐不足
   elif not state.get("findings"):
       _run_legacy_fallback_all(...)  # 完全无 findings，全量 fallback
   ```

   Codex 提议在 `elif` 分支增加"按 review_type 逐个 deterministic recovery"再决定是否 `fallback_all`。这会增加复杂度，且 `coverage_recovery` 本质上就是调用 `run_rules`，与 `_run_legacy_fallback` 做的事几乎相同。

   **建议替代方案**：不新增路径，而是将 `_run_legacy_fallback_all` 的 findings 也纳入 `coverage_recovery` 的统一框架——即 fallback 也走同样的 `expected_min_findings` 检查和 `_finding_merge_key` 去重。这样减少分支，复用现有逻辑。

3. **warning 诊断写入位置**：建议直接写入 `legacy_fallback_used` 的 warning dict 内部（追加字段），而非另开 warning 条目。保持每次 fallback 触发一条完整记录。

### 29.4 Phase P1-C（证据结构优化）— 同意，有优先级建议

1. **"至少 1 条 case 证据"约束**：原则同意。但需注意实现位置——这应在 `bind_evidence` 的候选排序/截断阶段做，而非在 `retrieve_evidence` 的搜索阶段。搜索阶段只负责拉候选，绑定阶段负责选择。这样职责清晰。

2. **`issue_without_dual_source` warning**：同意。但建议不要在 `aggregate_findings` 中做（那里做 bucket 聚合和去重），而是在 `apply_guardrails` 或 `bind_evidence` 之后的审计节点中做。`aggregate_findings` 已经很重了。

3. **实际影响评估**：从 fix3d 数据看 `case_record_citation_count=8`，说明 case 证据链路本身是通的。`citation_mix_ratio=0.8367` 偏高（kb 占多数）是正常的——指南比病历多是合理的。建议 P1-C 目标不是提高 case 占比，而是确保每个 `issue` 类型的 finding 至少有一条 case 证据（即"这个患者确实存在这个问题"的依据）。

### 29.5 Phase P1-D（发布门禁）— 同意，有简化建议

1. **验收阈值合理**：`finding_count >= 8`、`kb > 0`、`case > 0`、`fallback <= 1` 是合理的基线门禁。

2. **建议先做 CLI 脚本而非产品化**。形式如：
   ```bash
   python -m app.tools.migration_gate --run-id <run_id> --baseline-run-id <baseline_run_id>
   ```
   输出 PASS/FAIL + 详细指标对比。足够用于当前阶段。

3. **"不达标自动回滚"暂缓**。当前 skill 发布是手动操作（`publish_version`），自动回滚需要额外的版本管理状态机。建议当前阶段只做"门禁检查 + 人工决策"，不做自动回滚。

### 29.6 测试计划评审

§28.6 列出的 6 个新测试都合理，建议排优先级：

| 优先级 | 测试 | 理由 |
|--------|------|------|
| 必须 | `test_finding_id_format_consistent_across_nodes` | 直接验证 S1 修复 |
| 必须 | `test_merge_key_no_empty_degenerate_key` | 直接验证 S2 修复 |
| 必须 | `test_legacy_fallback_warning_contains_diagnostics` | 验证 P0-B 核心产出 |
| 建议 | `test_bind_evidence_without_evidence_id_still_persists` | 验证 S3 清理后不破 |
| 建议 | `test_retrieve_evidence_keeps_at_least_one_case_when_available` | 验证 P1-C |
| 可选 | `test_issue_without_dual_source_warning` | 验证 P1-C 可观测性 |

### 29.7 执行顺序调整建议

同意 §28.7 的顺序 P0-A → P0-B → P1-C → P1-D。

**补充一个停止检查点**：P0-A 完成后、P0-B 开始前，先跑一次同病例复跑确认无回归。P0-A 涉及 finding_id 和 evidence_id 的底层改动，必须确认 persist 链路完好。

### 29.8 总结

| 维度 | 评价 |
|------|------|
| 方案结构 | ✅ 优先级正确，验收标准清晰 |
| P0-A | ✅ 完全同意，建议提取到共享模块 |
| P0-B | ⚠️ 方向正确，但"新增 deterministic recovery 路径"建议改为复用现有 coverage_recovery |
| P1-C | ✅ 同意，注意实现位置和目标定义 |
| P1-D | ✅ 同意，建议先 CLI 脚本、暂缓自动回滚 |
| 测试计划 | ✅ 合理，已排优先级 |

**整体建议：执行此方案，注意 §29.3 的架构简化建议（避免新增 fallback 分支），§29.5 的发布门禁简化建议（先 CLI、不做自动回滚）。**

---

## §30 Codex 对 §29 的调整版执行计划（v2，提交 Claude 实施）

时间：2026-02-26  
目标：在认可 §29 大方向的前提下，收敛实现细节风险，形成“可执行、可验收、可回归”的最终版本。

### 30.1 对 §29 的采纳/调整结论

采纳：

1. P0→P1 的优先级顺序不变（先契约与可观测，再质量优化）。
2. fallback 诊断信息写入同一条 `legacy_fallback_used` warning（不新增独立 warning）。
3. 发布门禁先做 CLI 脚本，不做自动回滚。
4. P0-A 完成后增加一次真实病历停止检查点，再进入 P0-B。

调整：

1. `merge_key` 兜底不采用 `__nk_{idx}`，改为**稳定哈希键**（跨阶段更稳，避免 idx 漂移误去重）。
2. `bind_evidence` 不强制保留 `_tmp_{idx}` evidence_id：当前链路无持久化前硬依赖，可直接去掉语义 ID，统一由 `workflow._persist_findings` 生成最终 ID。
3. P1-C 的首要目标从“提升 case 占比”调整为“保证 `issue` 类型具备患者证据锚点（case evidence）”，避免指标导向偏差。

### 30.2 最终实施计划（v2）

#### Phase P0-A：ID 契约统一 + 去重键稳定化

改动：

1. 新建共享模块：`backend/app/graph/id_utils.py`
- 提供统一函数（命名可由 Claude 定）：
  - `ensure_finding_id(...)`
  - `backfill_finding_ids(...)`
  - `stable_merge_fallback_key(...)`

2. `backend/app/graph/nodes/run_skill_reasoning.py`
- 用共享函数替换本地 `_ensure_finding_ids` 逻辑。
- `_finding_merge_key` 在 `rule_id/medication/finding_id` 均空时走 `stable_merge_fallback_key`。

3. `backend/app/graph/nodes/retrieve_evidence.py`
- 删除 `auto_*` 格式，改为同一 `ensure_finding_id` 契约输出。

4. `backend/app/tools/bind_evidence.py`
- 去掉业务语义 `evidence_id` 生成（保持 doc_title/quote/source_scope 等字段）。
- 持久化仍由 `workflow._persist_findings` 统一生成 `run_id::finding_id::idx`。

验收：

1. `finding_id` 样式全链路一致。
2. `evidence_links` 主键冲突不回归。
3. 全量单测通过。

停止检查点（新增）：

1. P0-A 完成后先跑一次同病例真实复验；无回归再进入 P0-B。

#### Phase P0-B：fallback 可观测性增强（不增加新流程分支）

改动：

1. `run_skill_reasoning` 在 `_record_legacy_fallback_warning` 中追加字段：
- `llm_group_count`
- `llm_event_count`
- `llm_empty_result_groups`
- `llm_validation_error_count`
- `llm_remote_error_count`
- `reason_detail`

2. 不新增“额外 deterministic recovery 分支”；保持现有流程骨架，避免复杂度扩散。

验收：

1. 每条 `legacy_fallback_used` warning 可直接回答“为何触发 fallback”。
2. 真实病历复验可从 `warning_text` 完整回溯触发原因（无需读代码猜）。

#### Phase P1-C：质量优化（聚焦 issue 证据锚点）

改动：

1. `retrieve_evidence` / `bind_evidence` 选择策略：
- 对非 `insufficient` finding，若存在 case 候选，绑定结果中至少保留 1 条 case 证据（保底，不是强行提高占比）。

2. 在聚合/门禁阶段增加观测 warning：
- `issue_without_dual_source`
- 判定语义：`issue` finding 缺 case 或缺 kb 时告警（用于质量跟踪，不直接阻断）。

3. 聚焦修复 `issue_high_gate_downgraded` 的主要原因：
- 优先改善目标用药绑定（target medication extraction/binding），降低“缺少明确目标用药”导致的降级。

验收：

1. 同病例复跑中，`issue` finding 默认具备患者证据锚点（case evidence）除非确实无候选。
2. `issue_high_gate_downgraded` 因“缺少明确目标用药”触发的次数较当前版本下降。
3. 无新增 P0/P1 回归。

#### Phase P1-D：发布门禁（CLI 版）

改动：

1. 新增门禁脚本（建议）：
- `python -m app.tools.migration_gate --run-id <rid> [--baseline-run-id <rid>]`

2. 输出：
- PASS/FAIL
- 指标：`finding_count`、`finding_types`、`kb/case/ratio`、`legacy_fallback_used` 次数、关键 warnings。

3. 策略：
- 不自动回滚；只给“允许发布/不允许发布”的人工决策依据。

验收：

1. 脚本可重复运行并稳定给出一致结论。
2. 不达标时明确失败原因（哪条门禁未满足）。

### 30.3 测试优先级（最终）

必须：

1. `test_finding_id_format_consistent_across_nodes`
2. `test_merge_key_no_empty_degenerate_key`
3. `test_legacy_fallback_warning_contains_diagnostics`

建议：

1. `test_bind_evidence_without_evidence_id_still_persists`
2. `test_retrieve_evidence_keeps_at_least_one_case_when_available`
3. `test_issue_without_dual_source_warning`

### 30.4 最终停止条件（进入上线评估前）

1. 全量单测通过。
2. 同病例连续 2 次真实复跑稳定。
3. 门禁脚本结果 PASS。
4. 无 P0 异常（事务回滚、主键冲突、空结果崩溃）。

---

## §31 Codex 已实施回执（按 §30 v2，2026-02-26）

### 31.1 已完成代码改动

#### A) P0-A：ID 契约统一 + 去重键稳定化

1. 新增共享模块：`backend/app/graph/id_utils.py`
- `ensure_finding_id(...)`
- `backfill_finding_ids(...)`
- `stable_merge_fallback_key(...)`

2. `backend/app/graph/nodes/run_skill_reasoning.py`
- 接入 `backfill_finding_ids`，替换本地 ID 回填逻辑。
- `_finding_merge_key` 空字段场景改用 `stable_merge_fallback_key`，不再退化为空键。
- `_build_trigger_conditions` 增强目标药绑定：
  - 新增 `related_medications -> target_medications` 回填路径。
  - target meds 去重并同步 `target_medication_text`。

3. `backend/app/graph/nodes/retrieve_evidence.py`
- 删除 `auto_*` finding_id 兜底格式。
- 改为统一调用 `ensure_finding_id(...)`。

4. `backend/app/tools/bind_evidence.py`
- 清理业务语义 `evidence_id`（改为临时 `_tmp_{idx}`）。
- 持久化 ID 仍由 `workflow._persist_findings` 统一生成。

#### B) P0-B：fallback 可观测性增强（不新增流程分支）

`backend/app/graph/nodes/run_skill_reasoning.py`：

1. `legacy_fallback_used` warning 增加结构化字段：
- `llm_group_count`
- `llm_event_count`
- `llm_empty_result_groups`
- `llm_validation_error_count`
- `llm_remote_error_count`
- `reason_detail`

2. 诊断信息写入同一条 fallback warning，不新增 warning 类型分支。

#### C) P1-C：质量观测与证据锚点

1. `backend/app/tools/bind_evidence.py`
- 对非 `insufficient` finding，当存在 case 候选时，绑定结果保底保留 1 条 case 证据。

2. `backend/app/graph/nodes/aggregate_findings.py`
- 新增观测 warning：
  - `issue_without_dual_source`
  - 触发条件：`issue` finding 缺 case 或缺 kb。

#### D) P1-D：发布门禁（CLI）

新增：`backend/app/tools/migration_gate.py`

支持：
- `python -m app.tools.migration_gate --run-id <rid> [--baseline-run-id <rid>]`
- 输出 PASS/FAIL + 指标明细：
  - `finding_count`
  - `finding_types`
  - `skill_kb_citation_count`
  - `case_record_citation_count`
  - `citation_mix_ratio`
  - `legacy_fallback_used_count`

### 31.2 测试更新

新增/调整测试：

1. `backend/tests/unit/test_phase_d_evidence_consistency.py`
- 调整 `retrieve_evidence` finding_id 期望为统一格式（不再 `auto_*`）。
- 新增 `test_legacy_fallback_warning_contains_diagnostics`。
- 新增 `test_merge_key_no_empty_degenerate_key`。

2. `backend/tests/unit/test_p0_p1_regressions.py`
- 新增 `test_issue_without_dual_source_warning_for_issue_bucket`。
- 新增 `test_bind_evidence_keeps_case_anchor_when_candidates_exist`。

### 31.3 回归结果

1. 定向：
- `test_phase_d_evidence_consistency.py`：通过
- `test_p0_p1_regressions.py`：通过

2. 全量：
- `python3 -m unittest discover -s backend/tests/unit -p 'test_*.py'`
- 结果：`Ran 109 tests, OK`

### 31.4 真实病历快速验证（同病例）

验证 run：
- `0f48d155-aad1-4090-be59-425dde49b57a`
- case_name: `脑卒中0447210_韩吉华-phaseE-v2-plan30-verify1`
- 模式：`LLM_ENABLED=false`（链路稳定性/可观测性验证）

结果：
- `status=success`
- `finding_count=18`
- `finding_types={"insufficient":11, "needs_plan":3, "ok":4}`
- `skill_kb_citation_count=30`
- `case_record_citation_count=4`
- `citation_mix_ratio=0.8824`
- `legacy_fallback_used` 包含新增诊断字段：
  - `llm_group_count=6`
  - `llm_event_count=6`
  - `llm_empty_result_groups=6`
  - `llm_validation_error_count=0`
  - `llm_remote_error_count=0`
  - `reason_detail=llm_no_findings`

### 31.5 门禁脚本验证

执行：
- `python -m app.tools.migration_gate --run-id 0f48d155-aad1-4090-be59-425dde49b57a`

结果：
- `gate_result=PASS`

### 31.6 当前未完成项（下一轮建议）

1. 用 `LLM_ENABLED=true` 再做 1-2 次同病例复跑，验证 fallback 诊断在真实远程模型下的分布。
2. 针对 `issue_high_gate_downgraded`（缺少明确目标用药）继续收敛规则绑定质量（当前已有改善入口，但需进一步压降）。

## §32 Phase D/E 真实病历复跑（LLM_ENABLED=true）与差异收敛（2026-02-26）

### 32.1 本轮执行方式（可复现）

目标：按“同病例、LLM 开启”进行迁移后复跑，并观察 fallback 诊断分布与证据引用稳定性。

执行参数（成功轮次）：
- `LLM_ENABLED=true`
- `LLM_MOCK_MODE=false`
- `LLM_TIMEOUT_SECONDS=4`
- `LLM_RETRY_ATTEMPTS=0`
- `LLM_REASONING_SPLIT=false`

说明：采用 `ReviewWorkflow(..., progress_callback=...)` 同步执行，确认每个节点实际跑通（非仅创建 queued run）。

### 32.2 复跑结果（两次同病例，均成功）

基线 run（历史）
- `4fda688a-92cf-4f86-a179-1ca56eed879f`
- skill version: `md-import-20260224052742`
- findings: `16`（`needs_plan=16`）
- citations: `kb=37, case=6, ratio=0.8605`

本轮 run-1
- `9f351d9e-a9b2-48bd-91c3-ede8d2c3b39e`
- status: `success`
- skill version: `brain1-v2-lite-20260226114110`
- findings: `18`（`needs_plan=6, insufficient=8, ok=4`）
- citations: `kb=30, case=5, ratio=0.8571`
- gate: `PASS`
- warning: `legacy_fallback_used=1`
  - `llm_group_count=6`
  - `llm_event_count=6`
  - `llm_empty_result_groups=6`
  - `llm_remote_error_count=6`

本轮 run-2
- `34250831-87e4-44a4-babb-adfea9f6b273`
- status: `success`
- skill version: `brain1-v2-lite-20260226114110`
- findings: `18`（`needs_plan=6, insufficient=8, ok=4`）
- citations: `kb=30, case=5, ratio=0.8571`
- gate: `PASS`
- warning: `legacy_fallback_used=1`
  - 诊断字段与 run-1 一致（`llm_remote_error_count=6`）

稳定性结论：
- 两次同病例输出完全一致（finding 分布、引用结构、fallback 计数一致），说明链路已稳定可复现。

### 32.3 第三轮探针（更接近真实超时）

探针 run：`61717a18-75c1-4368-8548-745e21095708`
- 参数：`LLM_TIMEOUT_SECONDS=25`, `LLM_RETRY_ATTEMPTS=0`
- 进度：在 `assess_findings` 阶段出现长阻塞
- 现场堆栈（手动中断时）显示阻塞点：
  - `assess_findings_with_llm -> llm_assess_medication_finding -> httpx.Client.post(...).read()`
- 该 run 已人工标记 `failed`（`manual_abort_timeout25_probe`），用于避免长期 queued/无终态。

### 32.4 差异收敛判断（当前）

已收敛：
1. 迁移后 `brain1-v2-lite` 在同病例可稳定输出（2 次一致）。
2. 证据链路稳定（`kb>0` 且 `case>0`），门禁持续通过。
3. fallback 诊断字段可稳定给出，便于归因。

未收敛（核心）：
1. `legacy_fallback_used` 仍稳定触发（1 次/每 run）。
2. `llm_remote_error_count=6` 提示 skill reasoning 6 个分组均未获得远端有效结果（在本轮 4 秒超时参数下）。
3. 当超时参数放宽到 25 秒时，`assess_findings` 仍可能出现长阻塞（远端响应慢）。

### 32.5 下一步建议（按优先级）

P0（必须先做）
1. 对 `llm_assess_medication_finding` 增加“节点级硬超时 + 安全降级”机制：
   - 单 finding 超时即降级，不阻塞整 run。
   - 记录 `timeout_count / timeout_findings` 到 warning（可观测）。
2. 在 `assess_findings_with_llm` 增加批次预算（总时长上限），超预算直接走本地规则结果。

P1（并行推进）
1. skill reasoning 增加“远端空结果/超时”快速判定，避免 6 组全部超时后才 fallback。
2. 按 task 维度拆分超时配置（`skill_reasoning_timeout` / `assess_timeout` / `rerank_timeout`），避免一刀切。

P2（质量提升）
1. 继续优化 `issue_high_gate_downgraded`：补齐目标药绑定（减少高风险条目被降级）。
2. 针对脑卒中病例补充 decision rule 与 target medication 映射，提高 issue/needs_plan 的医学可解释性。

---

## §33 Claude Review of §31 Implementation + §32 验证数据

**审阅方**: Claude (Opus 4.6)
**审阅范围**: §31 全部代码变更（P0-A/B + P1-C/D）+ §32 真实病历复跑数据
**测试验证**: 109/109 passed, 0 failed

### 33.1 P0-A：ID 契约统一 — 98/100

| 检查项 | 结果 |
|--------|------|
| `id_utils.py` 共享模块 | ✅ `ensure_finding_id` + `backfill_finding_ids` + `stable_merge_fallback_key` |
| finding_id 格式全链路一致 | ✅ `{review_type}::{slug}::{idx}` |
| `run_skill_reasoning.py` 接入 | ✅ L11 import + L455 `backfill_finding_ids` |
| `retrieve_evidence.py` 删除 `auto_*` | ✅ 改用 `ensure_finding_id` (L9, L452) |
| `_ensure_finding_ids` 保留为 wrapper | ✅ L505-506 向后兼容 |
| `_finding_merge_key` 空字段兜底 | ✅ L213 `stable_merge_fallback_key` |
| `bind_evidence.py` evidence_id → `_tmp_{idx}` | ✅ L223 |
| `ensure_finding_id` 碰撞追加 `_{serial}` | ✅ L39-45 正确处理 |

`stable_merge_fallback_key` 使用 SHA1(checkpoint + finding_type + reasoning_path + recommendation + risk_level + target_medication) 生成哈希，比我建议的 MD5(condition) 更全面。设计接受。

**S1/S2/S3 三个 §27 遗留问题已完全关闭。**

### 33.2 P0-B：fallback 可观测性 — 100/100

| 检查项 | 结果 |
|--------|------|
| `_init_llm_diag` / `_accumulate_llm_diag` | ✅ L216-234 |
| 单组/多组路径均采集 | ✅ L378 + L418 |
| 诊断写入同一条 `legacy_fallback_used` | ✅ L138-152 |
| 不新增流程分支 | ✅ |
| `diagnostics` 三处传递 | ✅ L399/L467/L606 |

`reason_detail` 在无显式值时回退到 `reason` 字段（L149），确保可读性。

### 33.3 P1-C：证据锚点 — 95/100

| 检查项 | 结果 |
|--------|------|
| case anchor 两阶段设计（去重→补充） | ✅ L184-202 |
| 仅对非 insufficient finding 生效 | ✅ |
| `issue_without_dual_source` warning | ✅ 仅 issue bucket |
| `_build_trigger_conditions` 增强 target_medication | ✅ 三级优先级 |

### 33.4 P1-D：门禁脚本 — 97/100

| 检查项 | 结果 |
|--------|------|
| CLI `--run-id` / `--baseline-run-id` | ✅ |
| PASS/FAIL + JSON 明细 | ✅ |
| 可配置 `--min-findings` / `--max-fallback` | ✅ |
| exit code 0/1 | ✅ |

### 33.5 §32 真实病历验证数据评审

**关键发现**：两次同病例复跑完全一致，链路已稳定。

| 指标 | 基线 (旧版) | run-1 | run-2 | 评价 |
|------|------------|-------|-------|------|
| findings | 16 | 18 | 18 | ✅ 超过基线 |
| finding_types | needs_plan=16 | needs_plan=6, insufficient=8, ok=4 | 同 run-1 | ⚠️ 见下方 |
| kb citations | 37 | 30 | 30 | ✅ 接近基线 |
| case citations | 6 | 5 | 5 | ✅ 接近基线 |
| gate | - | PASS | PASS | ✅ |
| fallback | - | 1 次 | 1 次 | ⚠️ 仍触发 |

**关键观察**：

1. **`llm_remote_error_count=6`**：6 个分组全部远端错误。`LLM_TIMEOUT_SECONDS=4` 太短，LLM 没来得及返回就超时了。这说明当前成功的 run 实际上**完全没有 LLM 推理**，所有 findings 来自 rule_engine fallback + coverage recovery。

2. **finding_types 分布变化**：基线全是 `needs_plan=16`，新版是 `needs_plan=6, insufficient=8, ok=4`。这不是回归——基线用的旧 rule_engine（保守标全为 needs_plan），新版 rule_engine 有了更细化的分类。但 `insufficient=8` 偏多，说明 rule_engine 对部分规则的事实判定不足。

3. **第三轮探针（timeout=25s）在 assess_findings 阶段阻塞**：这是 LLM 超时问题，不是本轮改动引入的。Codex 的 §32.5 P0 建议（节点级硬超时+安全降级）完全正确。

### 33.6 问题汇总

| # | 严重度 | 问题 |
|---|--------|------|
| T1 | Low | case anchor 全部候选为空的边界未测试 |
| T2 | Low | 门禁脚本在全 fallback 模式下 `max_fallback=1` 总是 PASS，需文档说明 |
| T3 | Info | `stable_merge_fallback_key` 的哈希稳定性依赖 reasoning_path 字段一致性（LLM 输出可能不稳定） |

**无 Medium 或 High 级别问题。**

### 33.7 对 §32.5 下一步建议的意见

| 建议 | 是否同意 | 补充 |
|------|---------|------|
| P0: assess_findings 节点级硬超时+降级 | ✅ 完全同意 | 最紧急——当前 25s timeout 仍阻塞 |
| P0: assess_findings 批次预算 | ✅ 同意 | 建议总预算 = `min(90s, N_findings * 15s)` |
| P1: skill reasoning 快速判定 | ✅ 同意 | 可在第一组超时后立即 fallback，不等其余 5 组 |
| P1: 按 task 拆分超时配置 | ✅ 同意 | 当前一刀切不合理 |
| P2: issue_high_gate_downgraded | ✅ 同意 | `_build_trigger_conditions` 增强已打入基础 |

**额外建议**：当前 `LLM_TIMEOUT_SECONDS=4` 明显太短（6/6 remote_error）。在修复超时机制前，建议先将默认值调为 30-60s，否则 LLM 永远无法成功返回。

### 33.8 总结

**总体评分: 96/100。** §30 v2 方案的 P0-A/B + P1-C/D 四个 Phase 全部正确实现。§27 遗留的 S1/S2/S3 完全收口。109/109 测试通过。真实病历两次复跑完全一致，证明链路稳定。

当前最大瓶颈已从"代码正确性"转移到"LLM 基础设施"——超时配置和 assess_findings 降级机制是下一步的核心优先级。


# Run f1abe5da 质量问题分析与修复方案（2026-02-28）

## 1. 适用范围
- 本文档针对一次真实测试运行：`run_id=f1abe5da-dec0-4c6c-9f36-abae405e4193`
- 目标：解释“为什么流程成功但点评质量不达标”，并给出可执行修复方案。

## 2. 运行事实（数据库与审计）
- `status=success`，`final_outcome=normal`，`duration_ms=179899`
- `warnings_count=3`，`errors_count=0`
- warnings 关键内容：
1. `coverage_recovery_applied`：`produced_count=2`，`decision_rule_count=18`，`expected_min_findings=4`，`recovered_count=2`
2. `finding skill_finding_7 has no evidence_spans and no evidence_links — degraded to insufficient`
3. `finding skill_finding_8 has no evidence_spans and no evidence_links — degraded to insufficient`
- findings：`ok=1`，`issue=1`，`insufficient=2`
- aggregated_findings：`3` 条（`issue=1`，`ok=1`，`insufficient=1`）
- evidence_links：`9` 条（`case=3`，`kb=6`，`is_cross_domain=true` 为 `0`）
- 审计信息：
1. `model=qwen3.5-27b`
2. `skill_version_bundle=["brain1-v2-lite-20260226114110"]`
3. `retrieval_trace_len=4`

## 3. 问题判定
1. 流程层面成功，但质量层面存在明显异常：
- 结果数量偏少且存在 recovery 注入的低质量 insufficient。
2. 检索命中池过宽：
- 当前 skill 绑定文献数 `63`，trace 显示 `skill_kb_hit_count=40`，噪声空间过大。
3. 重排结果不稳定：
- 本次 trace 同时出现 `rerank_backend=llm_fallback` 与 `rerank_backend=heuristic`。
- 在 heuristic 回退下，证据相关性容易下降。
4. 覆盖恢复策略在“补数量”而非“保质量”：
- recovery 补出的 2 条最终都降级为 insufficient（无证据）。
5. 规则层可执行性不足：
- 当前 decision 规则 18 条中，`requires_medication=false` 占比高，策略性规则被当作可执行判定规则，易产出噪声。

## 4. 根因归纳
1. 知识库绑定策略缺少主题收敛（绑定过宽）。
2. 检索与重排缺少“药物相关性硬门槛”。
3. coverage recovery 触发条件过于数量导向。
4. 规则归类（emits_finding）对策略型规则过滤不够强。

## 5. 最小修复方案（先稳住质量）

### Phase A（立即止血，配置级）
1. 收缩 `brain1` 绑定文献：从 63 降到 10-20 篇核心文献（脑卒中抗栓/PPI/抗感染/出血管理）。
2. 临时设置 `COVERAGE_RECOVERY_MODE=off`，停止 recovery 注入噪声 finding。

### Phase B（代码级，P0）
1. 在 `retrieve_evidence` 增加药物特异性门槛：
- 当规则 `requires_medication=true` 且存在目标药时，若 `kb_medication_specific_count==0`，禁止直接产出 `issue/high`。
2. 当 `rerank_backend=heuristic` 时，禁止直接高风险定性：
- 统一降到 `needs_plan` 或 `insufficient`，并写入结构化 warning。

### Phase C（代码级，P1）
1. 调整 recovery 注入条件：
- 仅允许注入“可执行规则”结果（有明确药物目标或明确临床动作）。
- 策略型规则不参与 recovery finding 注入。
2. 强化 `normalize_rules`：
- 将“原则/平衡/综合评估/总体策略”类规则默认 `emits_finding=false`。

### Phase D（可观测性）
1. 在 run 级别记录以下统计并前端可见：
- `rerank_backend` 分布
- `heuristic_fallback_count`
- `coverage_recovery_injected_count`
- `recovery_degraded_to_insufficient_count`
2. 将“高风险结论证据质量”打标：
- 高风险 finding 是否满足 `case + medication-specific kb`。

## 6. 验收标准（同病历复跑）
1. 不再出现 recovery 注入后又被“无证据降级”的 finding。
2. `issue/high` 必须具备：
- 有 case 证据
- 有药物特异性 KB 证据
3. `rerank_backend=heuristic` 的 finding 不再直接给高风险结论。
4. 输出中的引用与结论相关性明显提升（避免抗感染规则引用溶栓禁忌条款这类错配）。

## 7. 推荐执行顺序
1. 先做 Phase A（配置止血）。
2. 再做 Phase B（高风险门槛）。
3. 再做 Phase C（规则与 recovery 收敛）。
4. 最后做 Phase D（可观测性与长期稳定）。

## 8. 决策建议
- 当前状态不建议直接放量使用。
- 建议按上述顺序完成 A+B 后再进入下一轮真实病历验证。

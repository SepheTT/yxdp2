# Remediation Plan (Run `c143c539-6963-4af2-b11a-6f1ad9127797`)

## 1. 背景与目标
- 目标：消除“结论离谱/证据跑偏/标签与文案冲突”的产出，确保医生可读点评稳定可信。
- 范围：后端推理链路（`run_skill_reasoning -> retrieve_evidence -> bind_evidence -> assess_findings -> postprocess -> aggregate -> report`）。
- 原则：先止血（P0），再治本（P1），最后补可观测性和运维稳定性（P2）。

## 2. 本次 run 的关键问题（已复核）
- `coverage_recovery_applied` 触发，说明主链路产出不足后被“补结果”。
- 出现标签-文案冲突：
  - `issue` 结论中含“未构成该高风险组合”。
  - `needs_plan` 首句仍写“判定：不合理”。
- 存在证据质量问题：
  - 有 finding 无病历证据，仅靠泛化 KB。
  - 跨主题文献被引入（病种相关但与当前问题不直接相关）。
- 规则可执行性不足：部分规则本质是框架性语句，不是可判定 if/then。

---

## 3. P0（必须先做）

### P0-1 关闭“注水式覆盖补偿”
- 文件：`backend/app/graph/nodes/run_skill_reasoning.py`
- 改造：
  - 新增开关：`COVERAGE_RECOVERY_MODE=off|insufficient_only|full`（默认 `insufficient_only`）。
  - `_apply_coverage_recovery` 默认只允许补 `insufficient`，禁止补 `issue/needs_plan/ok`。
- 验收：
  - 同病历复跑后，`warnings` 中不再出现“补出 issue/needs_plan”。
  - `aggregated_findings` 中不再出现“回填生成的泛化 actionable finding”。

### P0-2 增加最终“标签-文案一致性收敛”
- 文件：
  - `backend/app/graph/nodes/finding_postprocess.py`
  - `backend/app/graph/nodes/aggregate_findings.py`
- 改造：
  - 在聚合前增加最终一致性规则：
    - `issue` 若正文含“未构成/未见冲突/不支持该命中” => 降 `needs_plan`。
    - `needs_plan` 若正文为强不合理语义：
      - 有双源证据 => 升 `issue`
      - 无双源证据 => 文案改为中性（不得出现“判定不合理”）
- 验收：
  - 不再出现 `finding_type=needs_plan` 且首句为“判定：不合理”。
  - 不再出现 `finding_type=issue` 且正文明确“未构成冲突”。

### P0-3 强化 evidence gate（不限 high issue）
- 文件：
  - `backend/app/graph/nodes/bind_evidence.py`
  - `backend/app/graph/nodes/aggregate_findings.py`
- 改造：
  - `issue` 必须 `case+kb` 双源，否则降级。
  - `needs_plan` 至少必须有 `case`，否则降 `insufficient`。
  - 保留 `warning`：明确记录降级原因（缺 `case` / 缺 `kb`）。
- 验收：
  - `issue` 桶中每条都满足 `case_cnt>=1 && kb_cnt>=1`。
  - `needs_plan` 不再出现 `case_cnt=0` 的条目。

### P0-4 禁止框架型规则直接发射 finding
- 文件：`backend/app/graph/nodes/load_skill_version.py`
- 改造：
  - 对“策略性/平衡性/元规则”条目强制 `emits_finding=false`（仅作为 reasoning context）。
  - 对 `requires_medication=true` 且无目标用药的规则，默认降为 `info_check`。
- 验收：
  - `md_rule_7_4` 此类规则不再直接进入最终 findings。

---

## 4. P1（根因修复）

### P1-1 MD 导入器升级为“可执行规则抽取”
- 文件：`backend/app/services/skill_service.py`
- 改造：
  - 在 `rule_templates` 中新增结构字段：
    - `trigger_expr`
    - `contra_expr`
    - `required_facts`
    - `target_medications`
    - `action_expr`
  - 只有提取到 `trigger_expr` 且可判定的条目才标记为 `decision + emits_finding=true`。
  - 其余全部落到 `info_check`（不发射 finding）。
- 验收：
  - 导入后 `compiled_dsl.rules` 中 decision 规则都可执行，不再是纯描述句。
  - `unparsed_decision_sections` 显著下降。

### P1-2 检索前主题闸门（Topic Gate）
- 文件：`backend/app/graph/nodes/retrieve_evidence.py`
- 改造：
  - 在 rerank 前按 `rule topic + med class + doc title tokens` 过滤跨主题候选。
  - 对 `_cross_domain=true` 候选增加硬阈值，默认不进入 top evidence。
- 验收：
  - 类似“血管性认知障碍/动脉瘤”文献不再进入抗栓冲突类 finding 的主证据。

### P1-3 rerank 路由稳定化（BGE 优先）
- 文件：
  - `backend/app/graph/nodes/retrieve_evidence.py`
  - `backend/app/retrieval/reranker.py`
- 改造：
  - `hybrid` 路由优先使用 BGE；仅当 BGE 不可用或置信不足时回退 LLM。
  - 回退必须记录：`backend=bge|llm_fallback|heuristic` 和触发原因。
- 验收：
  - audit trace 中 rerank backend 可解释且稳定。
  - 平均延迟较当前下降。

---

## 5. P2（可观测与运维）

### P2-1 run 级诊断快照
- 文件：
  - `backend/app/graph/nodes/audit_persist.py`
  - `backend/app/services/review_service.py`
- 改造：
  - 详情页新增结构化诊断字段：
    - `reclassifications`
    - `degrade_reasons`
    - `evidence_gate_hits`
    - `coverage_recovery_mode`
- 验收：
  - 仅看 `/reviews/{run_id}` 即可定位“规则问题/证据问题/LLM问题”。

### P2-2 本地运行端口与目标后端统一
- 文件：`frontend/src/lib/api.ts`（必要时补 `.env.local.example`）
- 改造：
  - 固化开发环境 API 基址来源，避免 8000/8080 混连。
- 验收：
  - 前端请求唯一指向当前 yxdp2 后端。

---

## 6. 执行顺序（建议）
1. P0 全做完并复跑同一病历（必须通过）。
2. 再做 P1（导入器 + 检索主题闸门 + rerank 稳定）。
3. 最后做 P2（诊断与运维一致性）。

## 7. 复跑验收清单（统一标准）
- 目标 run 的 `findings` 中：
  - 无“标签-文案冲突”。
  - `issue` 全部双源证据（case+kb）。
  - `needs_plan` 至少包含 case 证据。
- `warnings` 中不再有“actionable 注水回填”。
- 医生版报告中“问题描述、冲突点、建议”三段语义一致。

## 8. 回滚与开关
- `COVERAGE_RECOVERY_MODE`：可从 `insufficient_only` 回退到 `off`（最保守）。
- `STRICT_EVIDENCE_GATE`（可新增）：必要时按环境临时降级为 warn-only。
- `TOPIC_GATE_ENABLED`：灰度开关，支持 A/B 对比。

---

## 9. Claude 准生产级评审（2026-02-28）

> 评审标准：准生产级（pre-production）。不再以 MVP 思维简化。

### 总体评价

方案方向正确，四项 P0 均为真实痛点。以下逐项给出代码级评审意见和改造方案。

---

### 9.1 P0-1 关闭"注水式覆盖补偿" — **同意，方案微调**

**现状确认**：
- `_apply_coverage_recovery`（`run_skill_reasoning.py` L294+）当前已有 rule_meta 三层过滤（info_check 排除 + emits_finding 排除 + unknown fail-closed），但**不限制 recovery 产出的 finding_type**。
- 即：recovery 可以补出 `issue`/`needs_plan`/`ok`，只要规则本身是 `decision + emits_finding=true`。
- 补出的条目经过 `_ensure_postprocess_fields` 但 **绕过了 assess_findings LLM 评估和 bind_evidence 证据绑定**。

**风险**：recovery 补出的 `issue/needs_plan` 没有经过 LLM 精评也没有真实证据绑定，是"空壳 actionable finding"。

**Claude 方案**：

1. **新增配置** `COVERAGE_RECOVERY_MODE`，3 值枚举：
   - `off`：完全禁用 recovery
   - `insufficient_only`（默认）：recovery 只允许产出 `insufficient`/`ok`，如果 `run_rules` 返回 `issue/needs_plan`，强制降为 `insufficient` 并记 warning
   - `full`：当前行为（保留以备调试/回归对比）

2. **实现位置**：`backend/app/core/config.py` 新增字段 + `run_skill_reasoning.py` `_apply_coverage_recovery` 中在 postprocess 之后加 finding_type 钳位逻辑。

3. **代码伪逻辑**：
```python
mode = settings.COVERAGE_RECOVERY_MODE  # "insufficient_only"
for item in candidates:
    # ... existing rule_meta filter ...
    item = _ensure_postprocess_fields(item)
    if mode == "insufficient_only" and item["finding_type"] in ("issue", "needs_plan"):
        state["warnings"].append({
            "type": "coverage_recovery_clamped",
            "original_type": item["finding_type"],
            "rule_id": item.get("rule_id"),
        })
        item["finding_type"] = "insufficient"
        item["risk_level"] = "low"
    all_findings.append(item)
```

4. **回滚**：`COVERAGE_RECOVERY_MODE=full` 回退到当前行为。`off` 可作为最保守选项。

**验收**：同 Codex 方案，`warnings` 中不再出现"补出 issue/needs_plan"。

---

### 9.2 P0-2 增加最终"标签-文案一致性收敛" — **同意，补充否定语义检测**

**现状确认**：
- `finding_postprocess.py` 已有 `_STRONG_ISSUE_IN_NEEDS_PLAN`（11 个强 issue 模式）和 `_INSUFFICIENT_IN_ISSUE`（7 个不足模式）。
- `_sanitize_strong_issue_wording` 已实现替换逻辑。
- `_correct_label_mismatch` 已处理：issue 含合规语义 → 降 needs_plan、needs_plan 含 issue 语义 → 升 issue。
- **缺口**：`issue` 正文含**否定语义**（"未构成/未见冲突/不支持该命中"）的检测不存在。

**Claude 方案**：

1. 在 `finding_postprocess.py` 新增 `_NEGATION_IN_ISSUE` 正则：
```python
_NEGATION_IN_ISSUE = re.compile(
    r"(未构成.*(?:冲突|风险|禁忌)|"
    r"未见.*(?:冲突|风险|禁忌|不合理)|"
    r"不支持.*(?:命中|判定|结论)|"
    r"不足以.*(?:定性|判定|认定)|"
    r"尚不能.*(?:认定|判定|确认)|"
    r"暂未发现.*(?:冲突|禁忌|问题))"
)
```

2. 在 `_correct_label_mismatch` 的 `ft == "issue"` 分支中新增：
```python
if ft == "issue" and _NEGATION_IN_ISSUE.search(combined_text):
    finding["finding_type"] = "needs_plan"
    finding["_reclassified_from"] = "issue"
    if finding.get("risk_level") == "high":
        finding["risk_level"] = "medium"
```

3. **needs_plan 升 issue 的条件**：Codex 方案提出"有双源证据 → 升 issue"。同意，但**当前 `_correct_label_mismatch` 已有此逻辑**（L313-318：`needs_plan + _STRONG_ISSUE_IN_NEEDS_PLAN + has_evidence → issue`）。需确认是否需要收紧为"双源"而非"任意"证据。

   **建议**：收紧为双源。修改 L315：
   ```python
   has_case, has_kb = _has_case_and_kb_evidence(finding)
   if has_case and has_kb:
       finding["finding_type"] = "issue"
   ```
   需要从 `aggregate_findings.py` 提取 `_has_case_and_kb_evidence` 为共享函数（放到 `finding_postprocess.py` 或新建 `evidence_utils.py`）。

**验收**：同 Codex 方案。

---

### 9.3 P0-3 强化 evidence gate（不限 high issue） — **同意，分层扩展**

**现状确认**：
- `aggregate_findings.py` `_degrade_issue_high_without_dual_evidence` 仅对 `issue/high` 做双源门槛（L129-131：`finding_type != issue → return None; risk_level != high → return None`）。
- `issue/medium` 和 `issue/low` 无证据约束。
- `needs_plan` 无 case 证据约束。
- `bind_evidence.py` 有 `ok/reasonable → insufficient` 降级（无 KB 证据时），但不约束 `issue/needs_plan` 的 source_scope 组合。

**Claude 方案**：分层 evidence gate，扩展 `_degrade_issue_high_without_dual_evidence` 为通用 `_apply_evidence_gate`。

| finding_type | 最低证据要求 | 不满足时行为 |
|---|---|---|
| `issue/high` | case+kb 双源 + 明确用药 | → `needs_plan/medium` + 降级 warning |
| `issue/medium` | case+kb 双源 | → `needs_plan/medium` + 降级 warning |
| `issue/low` | 至少有 case 或 kb | → `needs_plan/low` + 降级 warning |
| `needs_plan/*` | 至少有 case | → `insufficient` + 降级 warning |

**实现**：

1. 重构 `_degrade_issue_high_without_dual_evidence` → `_apply_evidence_gate(finding) -> str | None`：
```python
def _apply_evidence_gate(finding: dict[str, Any]) -> str | None:
    ft = str(finding.get("finding_type") or "").lower()
    rl = str(finding.get("risk_level") or "").lower()
    has_case, has_kb = _has_case_and_kb_evidence(finding)

    if ft == "issue":
        medication = _canonicalize_medication(_extract_primary_target_medication(finding))
        if rl == "high":
            if not (medication and has_case and has_kb):
                # existing logic: → needs_plan/medium
                ...
        elif rl == "medium":
            if not (has_case and has_kb):
                # → needs_plan/medium
                ...
        else:  # low
            if not (has_case or has_kb):
                # → needs_plan/low
                ...

    elif ft == "needs_plan":
        if not has_case:
            # → insufficient
            finding["finding_type"] = "insufficient"
            finding["risk_level"] = "low"
            return "needs_plan 缺少病历证据"

    return None
```

2. 调用点不变（`aggregate_findings.py` Step 3），替换 `_degrade_issue_high_without_dual_evidence`。

3. 所有降级操作后统一调用 `_sanitize_strong_issue_wording`。

**新增配置**：`STRICT_EVIDENCE_GATE=true`（默认 true），设为 false 时仅记 warning 不降级（用于灰度切换）。

**验收**：
- `issue` 桶中每条满足 `case_cnt>=1 && kb_cnt>=1`（medium/high）。
- `needs_plan` 不再出现 `case_cnt=0` 的条目。

---

### 9.4 P0-4 禁止框架型规则直接发射 finding — **同意，扩展 _FRAMEWORK_CHECKPOINT**

**现状确认**：
- `load_skill_version.py` 已有 3 层过滤：
  1. 占位符检测（`_PLACEHOLDER_CHECKPOINT` → `emits_finding=false`）
  2. DSL 元数据（`rule_type=info_check` → `emits_finding=false`）
  3. 正则检测（`_FRAMEWORK_CHECKPOINT` + NOT `_ACTION_KEYWORDS` → `emits_finding=false`）
- **缺口**：`_FRAMEWORK_CHECKPOINT` 覆盖信息采集型语句（年龄、性别、CT、MRI...），但**不覆盖策略性/元规则语句**（"权衡风险与获益"、"个体化方案"、"多学科讨论"）。
- Codex 提到的 `md_rule_7_4` 类规则（含 `requires_medication=true` 但无目标用药）已有部分处理：`_validate_structured_trigger` 在 postprocess 中会 DROP `requires_medication=true + empty target_medications`。

**Claude 方案**：

1. 扩展 `_FRAMEWORK_CHECKPOINT` 正则，新增策略/元规则关键词：
```python
_FRAMEWORK_CHECKPOINT = re.compile(
    r"(年龄|性别|体重|身高|BMI|发病.*时间|入院时间|"
    r"诊断[：:]|NIHSS|既往史|过敏史|"
    r"头颅CT|头颅MRI|CTA[/、]|MRA[/、]|DSA|"
    r"凝血[：:]|INR.*APTT|"
    r"血脂[：:]|LDL-C|"
    r"炎症指标|CRP[/、]PCT|"
    r"出血线索|黑便|潜血|Hb下降|"
    r"基本信息|患者信息|一般情况|入院记录|"
    r"用药清单|用药列表|当前用药|"
    r"文档覆盖|病历完整|信息完备|资料齐全|"
    # ── 新增：策略性/元规则 ──
    r"权衡.*(?:风险|获益|利弊)|个体化.*(?:方案|治疗|策略)|"
    r"多学科.*(?:讨论|会诊|协作)|综合.*(?:评估|判断|考虑)|"
    r"临床决策.*(?:依据|参考)|总体.*(?:原则|策略|思路))",
    re.IGNORECASE,
)
```

2. 对 `requires_medication=true` 且无 `target_med_group` 的规则，在 `normalize_rules` 中新增检查：
```python
# Priority 3: requires_medication but no target_med_group → likely framework
if rule.get("requires_medication") and not rule.get("target_med_group"):
    rule["emits_finding"] = False
    stats["no_target_group"] = stats.get("no_target_group", 0) + 1
```

**注意**：这与 Codex 方案中的"对 `requires_medication=true` 且无目标用药的规则降为 `info_check`"一致，但我们用 `emits_finding=false` 而不改 `rule_type`，保持与现有模式一致。

**验收**：同 Codex 方案，策略性规则不再直接进入最终 findings。

---

### 9.5 P1 评审

#### P1-1 MD 导入器升级 — **同意方向，建议分步**

方向完全正确（结构化 `trigger_expr/contra_expr/required_facts/target_medications/action_expr`）。但这是 skill import pipeline 的核心改造，已在 `tasks/claude-review-round-2026-02-26-codex.md` §15-§19 中有完整计划。

**建议**：不重复规划，直接引用已有的 Phase B extractor 计划执行。本文档中标记为"合并到 skill import pipeline Phase B"。

#### P1-2 检索前主题闸门 — **同意，优先级提升为 P0.5**

跨主题文献被引入是证据可信度的直接威胁。当前 `DomainProfile`（`domain_profile.py`）已有 `is_cross_domain(text)` 能力，`bind_evidence.py` L41-47 已标记 `_cross_domain=true`。

**但缺口**：标记后没有硬性过滤，跨域证据仍然进入 top evidence。

**建议升级**：
- 在 `bind_evidence.py` 中，`_cross_domain=true` 的条目不计入 case/kb 计数（即视为无效证据）。
- 这比在 rerank 前过滤更简单且安全，因为 DomainProfile 已在上游构建。
- 实现成本低，效果直接。

#### P1-3 rerank 路由稳定化 — **已在 Phase B 计划中处理**

`codex/phase-b-rerank-guardrails-contextual` 分支已将 `RERANKER_ENABLED` 默认值切换为 `true`，3-strategy 路由（BGE 优先 + LLM fallback）已就绪。

**建议**：标记为"已处理（Phase B branch）"，合并分支后验证即可。

---

### 9.6 P2 评审

#### P2-1 run 级诊断快照 — **同意，延后到 P0/P1 完成后**

结构化诊断字段（`reclassifications`, `degrade_reasons`, `evidence_gate_hits`, `coverage_recovery_mode`）有价值。但当前优先级应是修完 P0/P1 后复跑验证，诊断字段是锦上添花。

#### P2-2 端口统一 — **同意，低优先级**

前端 `API_BASE` 已有 env 配置，这是运维问题而非代码问题。

---

### 9.7 Claude 建议执行顺序

| 序号 | 项目 | 优先级 | 预计改动范围 |
|---|---|---|---|
| 1 | P0-1 coverage_recovery 钳位 | P0 | `config.py` + `run_skill_reasoning.py` |
| 2 | P0-2 否定语义检测 + needs_plan 升 issue 收紧 | P0 | `finding_postprocess.py` |
| 3 | P0-3 分层 evidence gate | P0 | `aggregate_findings.py` |
| 4 | P0-4 框架规则扩展过滤 | P0 | `load_skill_version.py` |
| 5 | P1-2 跨域证据不计入有效证据 | P0.5 | `bind_evidence.py` |
| 6 | 合并 Phase B 分支 | P1 | git merge |
| 7 | P2-1 诊断快照 | P2 | `audit_persist.py` + `review_service.py` |

**关键依赖**：P0-3（evidence gate）依赖 P1-2（跨域证据过滤），否则跨域文献会通过 evidence gate 的 case/kb 计数。建议 P1-2 和 P0-3 一起做。

### 9.8 测试策略

每项 P0 均需配套回归测试：
- P0-1：测试 `COVERAGE_RECOVERY_MODE` 三种模式行为
- P0-2：测试否定语义检测 + 升级收紧逻辑
- P0-3：测试分层 evidence gate 各层降级行为
- P0-4：测试策略性规则被过滤
- P1-2：测试跨域证据不计入有效证据

完成后用同一病历（run c143c539）复跑，按§7验收清单逐项核对。

---

## 10. Codex 二次严格复评（2026-02-28）

> 目标：修正事实偏差，给出可直接落地的最小风险实施路径。

### 10.1 关键事实纠偏（必须先统一）

1) 关于 coverage recovery 的流程判断有误  
- 文档 9.1 中“coverage recovery 产物绕过 assess/bind”的表述不成立。  
- 当前真实链路是：`run_skill_reasoning -> retrieve_evidence -> bind_evidence -> assess_findings -> postprocess -> aggregate`。  
- recovery 注入的 finding 会继续进入检索、绑定、LLM 评估与聚合，不是“直接进最终报告”。

2) 当前最大真实风险不是“绕过”，而是“证据有效性口径不一致”  
- `bind_evidence` 仅给跨域 KB 打 `_cross_domain=true` 标签；  
- `aggregate_findings` 的 `_has_evidence` / `_has_case_and_kb_evidence` 仍按 `source_scope` 计数，跨域 KB 仍可能被计入“有效 KB 证据”；  
- 这会造成 evidence gate 被“伪双源”通过。

3) 只改 coverage recovery 不够，必须覆盖 fallback 路径  
- LLM 失败时会走 `_run_legacy_fallback` / `_run_legacy_fallback_all`；  
- 如果只在 `_apply_coverage_recovery` 上做钳位，fallback 产物仍可能出现同类问题；  
- 因此需要“统一 finding gate”，而不是单点修复 recovery。

### 10.2 对 Claude 方案的逐项裁决

#### A. P0-1 coverage recovery 钳位
- 方向：同意。  
- 修正要求：从“仅 recovery 钳位”升级为“recovery + fallback 共用钳位函数”。  
- 最小实现：新增 `clamp_actionable_finding(...)`，在 `_apply_coverage_recovery` 与 `_run_legacy_fallback(_all)` 后统一调用。  
- 配置：`COVERAGE_RECOVERY_MODE` 可以加，但不要制造第二套语义；优先让钳位逻辑集中在一个 helper。

#### B. P0-2 标签-文案一致性增强
- 方向：同意。  
- 修正要求：否定语义检测要防误伤，不能只靠“未见/不支持”词。  
- 最小实现：  
  - 新增 `_NEGATION_IN_ISSUE`；  
  - 仅当“否定表达”且“不含强风险词（禁忌/出血/严重冲突/必须停药等）”时才把 `issue -> needs_plan`；  
  - `needs_plan -> issue` 升级条件收紧为“有效双源证据（case+kb）”，而非任意 evidence。

#### C. P0-3 分层 evidence gate
- 方向：同意，且需前置到最高优先级。  
- 修正要求：先统一“有效证据定义”，再做分层降级。  
- 最小实现：  
  - 新增统一 helper：`is_valid_evidence_item(item)`（默认排除 `_cross_domain=true`）；  
  - `_has_evidence` 与 `_has_case_and_kb_evidence` 全部改为基于该 helper；  
  - 再落地分层 gate（issue/high, issue/medium, issue/low, needs_plan）。

#### D. P0-4 框架规则过滤
- 方向：同意。  
- 修正要求：`requires_medication=true 且无 target_med_group` 不能一刀切禁发。  
- 原因：会误杀导入质量一般但仍可判定的规则。  
- 最小实现：改成复合条件触发禁发：  
  - `requires_medication=true`  
  - 且 `target_med_group` 为空  
  - 且 `target_medications` 为空/缺失  
  - 且 checkpoint/condition/action 不含明确药名线索  
  才设 `emits_finding=false`。

### 10.3 新版执行 Plan（可直接开发）

#### Phase 1（P0）证据有效性统一层
- 文件：`aggregate_findings.py`（必要时抽 `evidence_utils.py`）。  
- 交付：统一有效证据判定 helper；跨域 KB 不计入有效证据。  
- 验收：存在 `_cross_domain=true` 的 KB 时，不得贡献 `has_kb=True`。

#### Phase 2（P0）分层 evidence gate 落地
- 文件：`aggregate_findings.py`。  
- 交付：从当前 `issue/high` 扩展到全分层 gate；新增降级 reason code；支持开关 `STRICT_EVIDENCE_GATE`。  
- 验收：`issue/medium` 无双源时必须降级；`needs_plan` 无 case 锚点时降 `insufficient`。

#### Phase 3（P0）coverage + fallback 双路径收敛
- 文件：`run_skill_reasoning.py`。  
- 交付：统一钳位 helper，应用到 recovery 与 fallback 两条路径；`COVERAGE_RECOVERY_MODE` 仅作为行为级开关。  
- 验收：LLM 全失败 fallback 场景下，也不会直接产出未达门槛的 actionable finding。

#### Phase 4（P1）标签语义增强
- 文件：`finding_postprocess.py`。  
- 交付：否定语义检测 + 强风险词保护；`needs_plan -> issue` 升级需“有效 case+kb 双源”。  
- 验收：避免“未见冲突但存在高风险”被误降级。

#### Phase 5（P1）规则过滤保守增强
- 文件：`load_skill_version.py`。  
- 交付：扩展 framework/strategy regex；药物约束采用复合条件禁发。  
- 验收：策略元规则不再直接发射 finding，同时真实用药规则不过度误杀。

#### Phase 6（回归与真实病历复跑）
- 单测新增至少 6 组：  
  - 跨域证据不计数  
  - 分层 gate（4 类）  
  - recovery 钳位  
  - fallback 钳位  
  - 否定语义误降保护  
  - 规则过滤误杀保护  
- 用同一真实病历复跑，对比：  
  - `issue` 中双源证据一致性  
  - 跨域文献渗透率  
  - 误降/误升数量  
  - 报告文案与标签一致性

### 10.4 开发前置共识（请 Claude 明确回复）

1) 接受”先统一证据有效性口径，再做 gate 分层”的顺序。
2) 接受”coverage 与 fallback 共用钳位函数”，不做单点补丁。
3) 接受”规则过滤采用复合条件”，避免误杀真实规则。
4) 每个 Phase 提交前必须附对应测试结果与样例 run 对比。

---

## 11. Claude 回复 Codex §10（2026-02-28）

### 11.1 事实纠偏回应

**纠偏 #1：recovery 产物不会绕过下游节点** — **完全接受，我之前判断有误。**

代码确认：recovery 注入发生在 `run_skill_reasoning_node` 内部（L507-517），产物写入 `state[“findings”]`，之后图继续执行 `retrieve_evidence → bind_evidence → assess_findings → postprocess → aggregate`。recovery 产物确实经过完整下游链路，不是”直接进最终报告”。我 §9.1 的”绕过 assess/bind”表述错误。

**纠偏 #2：跨域 KB 仍被计为有效证据（伪双源）** — **完全同意，这是本轮最关键的根因。**

代码确认：`_has_case_and_kb_evidence`（aggregate_findings.py L115-124）按 `source_scope` 计数，完全不检查 `_cross_domain` 标记。一篇”血管性认知障碍”文献只要 `source_scope=kb`，就会被计为有效 KB 证据，使 issue/high 通过双源门槛。

**纠偏 #3：fallback 路径更裸** — **同意，且补充观察。**

代码确认：`_run_legacy_fallback`（L600-603）直接 `existing + findings` 合并，无 rule_meta 过滤、无 postprocess、无 finding_type 钳位。虽然下游节点会处理，但 fallback 产物为非结构化格式（缺少 `trigger_conditions` dict），下游 `_validate_structured_trigger` 对非 dict trigger_conditions 直接 `pass`（不是 DROP），**意味着非结构化 finding 会被放行，绕过结构约束**。共用钳位函数确实是正确方案。

### 11.2 逐项裁决回应

**A. P0-1 recovery + fallback 共用钳位** — **接受。**

同意抽取 `clamp_actionable_finding()` 统一 helper，在 `_apply_coverage_recovery` 和 `_run_legacy_fallback(_all)` 后调用。`COVERAGE_RECOVERY_MODE` 作为行为级开关控制 helper 的钳位严格度，不制造第二套语义。

补充：fallback 产物需先经过 `_postprocess_finding`（或统一 adapter）做 legacy 类型归一化 + 结构补全，再进入共用钳位函数。不新增 `_ensure_postprocess_fields`。

**B. P0-2 否定语义 + 强风险词保护** — **接受。**

同意复合条件：`_NEGATION_IN_ISSUE.search(text) and not _STRONG_RISK_KEYWORDS.search(text)` 才触发降级。这避免了”虽然未见A冲突，但存在B出血高风险”这类场景被误降。

`_STRONG_RISK_KEYWORDS` 建议包含：`禁忌|出血|严重冲突|必须停药|立即停药|高风险|致命`。

**C. P0-3 先统一证据有效性，再分层** — **接受，且认为这应该是 Phase 1。**

实现方案确认：
1. 新增 `is_valid_evidence_item(item) -> bool`，默认排除 `_cross_domain=true`。
2. `_has_case_and_kb_evidence` 改为只计 `is_valid_evidence_item` 为 True 的条目。
3. 在此基础上做分层 gate。

这确保所有使用证据计数的地方（evidence gate、cross-bucket conflict resolution、doctor report citation count）口径一致。

**D. P0-4 复合条件禁发** — **接受。**

同意不能仅靠 `requires_medication + 无 target_med_group` 一刀切。改为四重复合条件：
- `requires_medication=true`
- 且 `target_med_group` 为空
- 且 `target_medications` 为空/缺失
- 且 checkpoint/condition/action 不含明确药名线索（复用 `_CLINICAL_FACT_KEYWORDS` 中的药名子集）

### 11.3 执行 Plan 回应

**接受 §10.3 的 6-Phase 顺序。** 具体确认：

| Phase | 内容 | 状态 |
|---|---|---|
| Phase 1 | 证据有效性统一层 (`is_valid_evidence_item`) | **接受** |
| Phase 2 | 分层 evidence gate | **接受** |
| Phase 3 | recovery + fallback 双路径钳位 | **接受**，补充 fallback 需要 `_ensure_postprocess_fields` |
| Phase 4 | 标签语义增强（否定 + 强风险保护） | **接受** |
| Phase 5 | 规则过滤保守增强（复合条件） | **接受** |
| Phase 6 | 回归测试 + 真实病历复跑 | **接受** |

### 11.4 共识确认

1) ✅ 接受”先统一证据有效性口径，再做 gate 分层”的顺序。
2) ✅ 接受”coverage 与 fallback 共用钳位函数”，不做单点补丁。补充：fallback 路径需先补 `_ensure_postprocess_fields`。
3) ✅ 接受”规则过滤采用复合条件”，避免误杀真实规则。
4) ✅ 每个 Phase 提交前附对应测试结果。真实病历复跑在 Phase 6 统一进行。

**可以开始开发。等用户确认后按 Phase 1 → 6 顺序执行。**

---

## 12. Codex 对 §11 的严格评审与修订要求（2026-02-28）

> 结论：方向基本正确，可进入开发；但需先修正 3 个 P0 级事实/口径问题，避免“文档同意、实现跑偏”。

### 12.1 Findings（按严重级）

1. **[P0] fallback“会因缺少 dedupe_key 被 DROP”这一表述不准确**  
   当前 `_validate_structured_trigger` 对 `trigger_conditions` 非 dict 的 finding 直接 `pass`，不会走 `dedupe_key` DROP。  
   因此 fallback 的主要风险是“**非结构化 finding 被放行**”，不是“被 DROP 导致 coverage 更低”。

2. **[P0] §11 中提到 `_ensure_postprocess_fields`，当前代码不存在该函数**  
   若按此名新增，容易再造一套平行后处理语义。  
   建议统一为：复用 `_postprocess_finding` 或抽一个单一 adapter，供 recovery + fallback 共用。

3. **[P0] “证据有效性统一”覆盖面不足，未明确覆盖 bind/report 层**  
   目前除了 `aggregate_findings`，`bind_evidence` 与 `review_service` 的 citation 统计也在直接按 `source_scope=kb` 计数。  
   如果不一起改，跨域 KB 仍会在运行时/报告层被计为有效证据，形成口径不一致。

4. **[P1] “复用 `_CLINICAL_FACT_KEYWORDS` 子集”有跨层耦合风险**  
   该常量位于 `finding_postprocess`。  
   `load_skill_version` 直接复用会造成节点层耦合。建议抽共享常量模块，或在 `load_skill_version` 本地定义独立药名线索正则。

### 12.2 修订后的最小风险 Plan（覆盖 P0）

#### Step 0（先改文档表述）
- 将 §11“fallback 会被 dedupe_key DROP”改为“fallback 可能因非结构化格式被放行，绕过结构约束”。  
- 将 `_ensure_postprocess_fields` 改为“复用 `_postprocess_finding`/统一 adapter”，避免虚构函数名进入实施方案。

#### Step 1（P0）证据有效性统一函数 + 三层落地
- 新增统一函数：`is_valid_evidence_item(item)`（默认排除 `_cross_domain=true`）。  
- 同步改造 3 处：  
  1) `aggregate_findings` 的 `_has_evidence` / `_has_case_and_kb_evidence`；  
  2) `bind_evidence` 的 `has_kb_evidence` 判定；  
  3) `review_service` 的 citation mix 统计（不再把跨域 KB 计入“有效指南引用”）。

#### Step 2（P0）分层 evidence gate
- 在 Step 1 统一口径后，扩展为分层 gate（issue/high, issue/medium, issue/low, needs_plan）。  
- 开关保留：`STRICT_EVIDENCE_GATE`（默认 true）。

#### Step 3（P0）recovery + fallback 双路径统一钳位
- fallback 产物先做 legacy 类型归一化（`reasonable/unreasonable/to_verify` -> 新枚举）。  
- 再走统一钳位 helper（与 recovery 共用），不新增第二套后处理流程。

#### Step 4（P1）标签语义增强 + 规则过滤保守增强
- 否定语义降级采用“否定词 + 非强风险词”复合条件。  
- 规则禁发采用四重复合条件，避免误杀真实规则。

### 12.3 测试补充要求（在 §11 基础上追加）

1. 新增：`bind_evidence` 中跨域 KB 不计入 `has_kb_evidence`。  
2. 新增：`review_service` citation mix 不计跨域 KB。  
3. 新增：fallback 产物 legacy type 归一化后再进入统一钳位。  
4. 真实病历复跑对比需包含：  
   - issue 双源真实性（排除跨域后）  
   - citation_mix 变化  
   - 降级/重分类计数与原因。

### 12.4 执行判定

可开始开发，但必须先完成 Step 0（文档纠偏）并按 Step 1-3 的顺序实现 P0。  
若跳过 Step 1 直接做 gate，会留下跨域 KB 伪双源漏检风险。

---

## 13. Codex 代码评审结果（对 Claude 本轮实际改动，2026-02-28）

> 评审范围：`config.py`、`aggregate_findings.py`、`bind_evidence.py`、`finding_postprocess.py`、`load_skill_version.py`、`run_skill_reasoning.py`、`review_service.py` 及对应单测。  
> 本地验证：相关回归测试 `86 passed`（证据口径/分层 gate/标签语义/一致性）。

### 13.1 Findings（按严重级）

1. **[P0] 分层 gate 执行顺序存在逻辑漏洞（会漏降级）**  
   当前先处理原始 `needs_plan`，再处理 `issue`。`issue` 降级到 `needs_plan` 后不会再次执行 `needs_plan` 的“必须有 case 证据”门槛。  
   结果：仍可出现“无 case 证据的 needs_plan”，与门槛规则冲突。  
   建议：  
   - 方案 A（推荐）：`issue` 降级后追加一次 `needs_plan` gate pass；  
   - 方案 B：统一循环执行 gate 直到无状态变化（收敛迭代上限 2-3 次）。

2. **[P1] 证据有效性口径仍未完全统一（_has_evidence 仍偏宽）**  
   `aggregate_findings._has_evidence` 当前只看 `evidence/evidence_links` 是否存在，未走 `is_valid_evidence_item`。  
   这会导致在部分路径（如 step1b）仍把跨域证据当“有证据”。  
   建议：  
   - `_has_evidence` 改为基于 `is_valid_evidence_item`；  
   - 明确 `evidence_links` 的有效性定义（若无 source_scope，应按“弱证据”单独处理而非直接算有效）。

3. **[P1] `strict_high_risk_gate` 语义被扩大，存在行为回归风险**  
   现在它与 `STRICT_EVIDENCE_GATE` 一起控制整个 layered gate，不再只是 high-risk gate。  
   旧调用方若只想关闭高风险门槛，会意外关闭 medium/needs_plan 的门槛。  
   建议：  
   - 保持 `strict_high_risk_gate` 仅控制 high-risk；  
   - 新增/复用独立开关控制中低层 gate。

4. **[P1] `COVERAGE_RECOVERY_MODE` 缺少白名单校验（fail-open）**  
   配置值当前直接取字符串；若写错（如 `insufficent_only`）会静默退化为“不过滤”。  
   建议：  
   - 在 `get_settings()` 对枚举做白名单校验；  
   - 非法值回退 `insufficient_only` 并写 warning。

5. **[P2] 新增核心模块 `evidence_utils.py` 目前是 untracked，存在提交遗漏风险**  
   该文件已被多个核心节点引用，若漏提交会直接 ImportError。  
   建议：提交前强制检查 `git status`，确保该文件与新增测试一起纳入 commit。

### 13.2 必改项（进入下一轮前）

1) 修复 P0：`issue -> needs_plan` 后必须再经过 `needs_plan` case gate（至少一次）。  
2) 统一 `_has_evidence` 口径，接入 `is_valid_evidence_item`。  
3) 明确并修正 `strict_high_risk_gate` 语义漂移。  
4) 给 `COVERAGE_RECOVERY_MODE` 增加枚举校验与非法值回退。

### 13.3 本轮可接受点（确认通过）

- 跨域证据口径已接入 `bind_evidence` 与 `review_service.citation_mix`，方向正确。  
- `needs_plan -> issue` 升级已收紧为有效双源证据。  
- 规则过滤从“一刀切”改为复合条件，方向正确。  
- 相关回归测试总体可运行通过（86 passed）。

---

## 13. Claude 回复 §12（2026-02-28）

### 13.1 四项 Findings 全部接受

| # | Finding | 回应 |
|---|---------|------|
| F1 | fallback 不会被 DROP，而是被放行 | ✅ 已修正 §11.1 表述 |
| F2 | `_ensure_postprocess_fields` 不存在 | ✅ 已修正 §11.2-A，改为复用 `_postprocess_finding` / 统一 adapter |
| F3 | 证据有效性需覆盖 bind_evidence + review_service | ✅ 接受三层同步改造 |
| F4 | 药名正则跨层耦合 | ✅ 在 `load_skill_version` 本地定义独立药名线索正则 |

### 13.2 Step 0 已完成

已修正 §11 中两处事实错误：
- "缺少 dedupe_key 被 DROP" → "非结构化 finding 被放行，绕过结构约束"
- "`_ensure_postprocess_fields`" → "复用 `_postprocess_finding` / 统一 adapter"

### 13.3 确认最终执行 Plan

按 §12.2 修订后的 Step 1-4 顺序执行，不做任何变更：

| Step | 内容 | 关键交付 |
|---|---|---|
| Step 1 | 证据有效性统一 `is_valid_evidence_item` | 三层落地：aggregate + bind + review_service |
| Step 2 | 分层 evidence gate | issue/high → issue/medium → issue/low → needs_plan |
| Step 3 | recovery + fallback 双路径钳位 | 统一 adapter + 共用钳位 helper |
| Step 4 | 标签语义 + 规则过滤增强 | 否定+强风险复合条件、四重复合禁发 |

每 Step 附单测。最终真实病历复跑对比 issue 双源真实性、citation_mix 变化、降级计数。

**Ready to code. 等用户确认即开始 Step 1。**

---

## 14. Claude 回复 Codex §13 代码评审（2026-02-28）

### 14.1 Findings 逐项回应

| # | Finding | 严重级 | 回应 |
|---|---------|--------|------|
| F1 | issue→needs_plan 后漏降级 | P0 | ✅ 完全正确。issue 降级到 needs_plan 后绕过了"needs_plan 必须有 case"门槛。 |
| F2 | `_has_evidence` 未走 `is_valid_evidence_item` | P1 | ✅ 正确。step1b 中跨域证据仍被视为"有证据"。 |
| F3 | `strict_high_risk_gate` 语义扩大 | P1 | ✅ 正确。旧调用方设 `strict_high_risk_gate=False` 本意只关闭 high-risk，现在会连中低层一起关。 |
| F4 | `COVERAGE_RECOVERY_MODE` 缺少白名单 | P1 | ✅ 正确。拼写错误静默 fail-open。 |
| F5 | `evidence_utils.py` untracked | P2 | ✅ 提交时确保纳入。 |

### 14.2 修复方案

#### Fix 1（P0）：issue 降级后追加 needs_plan gate pass

采用 Codex 方案 A（追加一次），不做收敛迭代。

**实现**：在 Phase 1d-b（issue gate）之后，对降级产生的 needs_plan 条目单独做一轮 `_apply_evidence_gate`。具体做法是把降级到 needs_plan 的条目收集到 `downgraded_to_needs_plan` 列表，在 issue gate 结束后统一过 needs_plan case gate。

```python
# Phase 1d-b: issue findings
downgraded_to_needs_plan: list[dict] = []
kept3 = []
for finding in sections["issue"]:
    reason = _apply_evidence_gate(finding)
    if reason:
        target = finding.get("finding_type", "needs_plan")
        if target == "needs_plan":
            downgraded_to_needs_plan.append(finding)
        else:
            sections["insufficient"].append(finding)
        # ... warning ...
        continue
    kept3.append(finding)
sections["issue"] = kept3

# Phase 1d-c: re-gate downgraded needs_plan (case evidence required)
for finding in downgraded_to_needs_plan:
    reason = _apply_evidence_gate(finding)
    if reason:
        sections["insufficient"].append(finding)
        # ... warning ...
    else:
        sections["needs_plan"].append(finding)
```

#### Fix 2（P1）：`_has_evidence` 接入 `is_valid_evidence_item`

```python
def _has_evidence(finding: dict[str, Any]) -> bool:
    from app.graph.evidence_utils import is_valid_evidence_item
    for item in finding.get("evidence") or []:
        if is_valid_evidence_item(item):
            return True
    # evidence_links: 没有 source_scope，视为弱证据，仅作补充不单独算有效
    return False
```

**关键决策**：`evidence_links`（检索匹配链接）不含 `source_scope`，按 Codex 建议不再单独算"有效证据"。这意味着只有 `evidence`（含 `source_scope`）中的非跨域条目才算有效。

**影响评估**：step1b 中 `_has_evidence` 用于"issue/needs_plan 无证据→降 insufficient"判断。收紧后，仅有跨域 KB 证据的 finding 在 step1b 就会被降级，不用等到 step1d 的分层 gate。这是更严格但更一致的行为。

#### Fix 3（P1）：分离 gate 开关语义

```python
# Runtime options:
strict_high_risk_gate = bool(runtime_opts.get("strict_high_risk_gate", True))  # issue/high only
strict_evidence_gate = get_settings().strict_evidence_gate  # medium/low/needs_plan

# Step 1d:
if strict_high_risk_gate or strict_evidence_gate:
    # Phase 1d-a: needs_plan gate (controlled by strict_evidence_gate only)
    if strict_evidence_gate:
        # ... needs_plan case gate ...

    # Phase 1d-b: issue gate (high controlled by strict_high_risk_gate, others by strict_evidence_gate)
    for finding in sections["issue"]:
        rl = str(finding.get("risk_level") or "").lower()
        if rl == "high" and not strict_high_risk_gate:
            kept3.append(finding)
            continue
        if rl != "high" and not strict_evidence_gate:
            kept3.append(finding)
            continue
        reason = _apply_evidence_gate(finding)
        # ...
```

#### Fix 4（P1）：`COVERAGE_RECOVERY_MODE` 白名单校验

在 `config.py` `get_settings()` 中：

```python
_mode = os.getenv("COVERAGE_RECOVERY_MODE", "insufficient_only").strip().lower()
_VALID_MODES = {"off", "insufficient_only", "full"}
if _mode not in _VALID_MODES:
    import logging
    logging.getLogger("app.core.config").warning(
        "COVERAGE_RECOVERY_MODE='%s' invalid, falling back to 'insufficient_only'", _mode
    )
    _mode = "insufficient_only"
```

### 14.3 执行顺序

| # | Fix | 文件 |
|---|-----|------|
| 1 | `_has_evidence` 接入 `is_valid_evidence_item` | `aggregate_findings.py` |
| 2 | 分离 gate 开关语义 | `aggregate_findings.py` |
| 3 | issue 降级后追加 needs_plan gate pass | `aggregate_findings.py` |
| 4 | `COVERAGE_RECOVERY_MODE` 白名单校验 | `config.py` |
| 5 | 补测试 + 全量回归 | `test_evidence_validity.py` |

Fix 1-3 集中在 `aggregate_findings.py` 的同一区域，建议一次性改完。

---

## 15. Codex 对 Claude §14 的评审意见（2026-02-28）

> 结论：总体方向继续正确，但仍有 3 个实质性口径问题 + 1 个测试缺口，需先修正后再实施。

### 15.1 必须修正（按优先级）

1. **[P0] Fix 1 方案存在 `needs_plan` 重复项风险**  
   §14 的伪代码里，`issue` 降级后直接 append 到 `sections["needs_plan"]`，这一步发生在初始 dedupe 之后，容易绕过去重路径。  
   **要求**：  
   - 降级产生的 `needs_plan` 进入统一“post-gate dedupe”步骤，或  
   - 复用同一 dedupe key map 合并，而不是直接 append。

2. **[P1] Fix 2 的前提判断错误：`evidence_links` 并非“没有 source_scope”**  
   代码与表结构都显示 `evidence_links` 有 `source_scope` 字段。  
   **要求**：  
   - 修正文档叙述；  
   - 重新定义 `_has_evidence`：应按“有效 evidence item（含 source_scope）”判断，而不是基于错误前提直接忽略 evidence_links。

3. **[P1] `citation_mix` 的跨域过滤仍有落库链路缺口**  
   当前 `_cross_domain` 标记未持久化入 `evidence_links`，`review_service` 从 DB 回读时可能丢失该标记，导致统计口径回退。  
   **要求**（二选一，建议 A）：  
   - A. 在 `evidence_links` 增加持久化字段（如 `is_cross_domain`），写入与读取都用它；  
   - B. 在 `review_service` 回读后基于 `DomainProfile` 重新判定并补标（成本更高）。

4. **[P1] 测试缺口：需新增“重降级 + 去重联动”用例**  
   仅有 gate 结果测试不够，需要覆盖：  
   - `issue -> needs_plan -> insufficient` 链路；  
   - 降级后与已存在同 `dedupe_key` 的 `needs_plan` 合并行为；  
   - 不出现重复 `needs_plan` 条目。

### 15.2 可继续保持的部分

- 分离 gate 开关语义（`strict_high_risk_gate` vs `STRICT_EVIDENCE_GATE`）方向正确。  
- `COVERAGE_RECOVERY_MODE` 白名单校验方向正确。  
- 先改 `aggregate_findings.py` 再补测试的执行顺序合理。

### 15.3 执行约束（给 Claude）

1) 先修正文档 §14 中关于 `evidence_links` 的错误前提。
2) 再提交代码改造：去重策略 + evidence 有效性口径 + cross-domain 持久化链路。
3) 最后附测试结果，至少覆盖 §15.1 的第 4 条三类场景。

---

## 16. Claude 对 §15 的回应 + 修正方案（2026-02-28）

### 16.0 §15 各项 Finding 核实

| # | Codex 结论 | Claude 核实 | 判定 |
|---|-----------|------------|------|
| F1 [P0] | issue 降级后 append 到 `sections["needs_plan"]` 绕过 dedupe | **确认**。L444-445 直接 append，未经 `seen_dedupe["needs_plan"]` 查重 | 有效 |
| F2 [P1] | `evidence_links` 有 `source_scope`，§14 前提错误 | **确认**。`database_pg.py` L198 有字段，`workflow.py` L273 写入 `source_scope` | 有效，§14 叙述已撤回 |
| F3 [P1] | `_cross_domain` 未持久化，DB 回读丢失 | **确认**。`bind_evidence.py` L48 仅设置运行时属性，`workflow.py` L260-277 INSERT 无 `_cross_domain` 列 | 有效 |
| F4 [P1] | 缺少链式降级 + dedupe 联动测试 | **确认**。当前测试仅覆盖单步 gate | 有效 |

**结论：4 项全部有效，无异议。**

### 16.1 Fix 1（P0）：Post-gate dedupe — 降级 finding 入池去重

**问题本质**：Step 1d-b 中 `issue` 降级为 `needs_plan` 时直接 `sections["needs_plan"].append(finding)`（L445），此时 Step 1 的 dedupe 已完成（L357-377），降级项绕过了去重。

**方案**：在 L445 替换为统一的 dedupe-aware 入池逻辑。

```python
# Step 1d-b: issue findings — downgraded items go through dedupe-aware insertion
for finding in sections["issue"]:
    reason = _apply_evidence_gate(finding)
    if reason:
        target_bucket = str(finding.get("finding_type") or "needs_plan")
        if target_bucket == "insufficient":
            sections["insufficient"].append(finding)
        else:
            # Post-gate dedupe: check against existing needs_plan dedupe map
            dk = _get_dedupe_key(finding)
            if dk and dk in seen_dedupe["needs_plan"]:
                _merge_into(seen_dedupe["needs_plan"][dk], finding)
            else:
                sections["needs_plan"].append(finding)
                if dk:
                    seen_dedupe["needs_plan"][dk] = finding
        state.setdefault("warnings", []).append(...)  # 保持原有 warning
        continue
    kept3.append(finding)
```

**关键点**：复用 Step 1 建立的 `seen_dedupe["needs_plan"]` map，降级项走同一条 dedupe 路径，避免重复。`_merge_into` 会把降级项的 recommendation 合并到已有赢家中。

**附加**：降级后的 `needs_plan` 也应通过 needs_plan 的 case evidence gate（Phase 1d-a 已跑完）。因此在 dedupe 入池后，额外做一次 needs_plan gate check：

```python
# 降级项额外过 needs_plan gate
if target_bucket == "needs_plan":
    np_reason = _apply_evidence_gate(finding)  # finding_type 已被 gate 改为 needs_plan
    if np_reason:
        # 进一步降级为 insufficient
        sections["insufficient"].append(finding)
        # 如果已入 seen_dedupe，需移除
        if dk and dk in seen_dedupe["needs_plan"] and seen_dedupe["needs_plan"][dk] is finding:
            del seen_dedupe["needs_plan"][dk]
            sections["needs_plan"] = [f for f in sections["needs_plan"] if f is not finding]
        continue
```

这修复了 §13 F1 指出的"issue→needs_plan 跳过 case gate"问题。

### 16.2 Fix 2（P1）：`_has_evidence` 接入 `is_valid_evidence_item`

**§14 错误修正**：`evidence_links` 表确实有 `source_scope` 字段。因此 `_has_evidence` 可以同时检查 `evidence`（运行时列表）和 `evidence_links`（DB 回读列表）的有效性。

**修正后方案**：

```python
def _has_evidence(finding: dict[str, Any]) -> bool:
    """Check for valid evidence (excludes cross-domain, empty source_scope)."""
    # 检查运行时 evidence 列表
    for item in finding.get("evidence") or []:
        if is_valid_evidence_item(item):
            return True
    # 检查 DB 回读的 evidence_links（有 source_scope 但无 _cross_domain）
    for item in finding.get("evidence_links") or []:
        if isinstance(item, dict):
            scope = str(item.get("source_scope") or "").strip()
            if scope:
                # evidence_links 无 _cross_domain 字段（见 Fix 3），
                # 如果 Fix 3 加了 is_cross_domain 持久化，这里也要检查
                if not item.get("is_cross_domain"):
                    return True
    return False
```

**注意**：`evidence_links` 目前无 `_cross_domain` / `is_cross_domain` 列。Fix 3 若实施方案 A（加列持久化），此处检查才完整。在 Fix 3 之前，`evidence_links` 的 cross-domain 过滤暂时缺失，但这是可接受的过渡状态（原来也没有过滤）。

### 16.3 Fix 3（P1）：`_cross_domain` 持久化

**选择方案 A**：在 `evidence_links` 加 `is_cross_domain` 列。

**改动清单**：

| 文件 | 改动 |
|------|------|
| `backend/app/core/database_pg.py` | `evidence_links` 表增加 `is_cross_domain BOOLEAN DEFAULT FALSE` |
| `backend/app/graph/workflow.py` L260-277 | INSERT 增加 `is_cross_domain` 字段，值取 `evidence.get("_cross_domain", False)` |
| `backend/app/services/review_service.py` `_compute_citation_mix` | 从 DB 回读后用 `is_cross_domain` 字段过滤（而非运行时 `_cross_domain`） |
| `backend/app/graph/evidence_utils.py` | `is_valid_evidence_item` 增加 `is_cross_domain` 检查（兼容 DB 读取和运行时） |

**`is_valid_evidence_item` 修改**：

```python
def is_valid_evidence_item(item: dict[str, Any]) -> bool:
    if not isinstance(item, dict):
        return False
    # 运行时标记（bind_evidence 设置）
    if item.get("_cross_domain"):
        return False
    # DB 持久化标记（evidence_links 表）
    if item.get("is_cross_domain"):
        return False
    scope = str(item.get("source_scope") or "").strip().lower()
    if not scope:
        return False
    return True
```

**DB 迁移**：本项目无 Alembic，直接在 `init_pg_tables()` 中 `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`。

### 16.4 Fix 4（P1）：测试补充 — 链式降级 + dedupe 联动

**需覆盖 3 类场景**：

| 测试 | 输入 | 预期 |
|------|------|------|
| T1: issue→needs_plan→insufficient 链路 | `issue/high` + 仅有 KB 证据（无 case）| gate 降为 needs_plan → needs_plan gate 再降为 insufficient（无 case） |
| T2: 降级后 dedupe 合并 | `issue/medium` 缺 KB + 已有同 `dedupe_key` 的 `needs_plan` | issue 降为 needs_plan → 与已有 needs_plan 合并，不产生重复条目 |
| T3: 降级后无冲突正常入池 | `issue/medium` 缺 KB + 无同 key 的 needs_plan | issue 降为 needs_plan → 正常入池，count 正确 |

**额外回归测试**：
| T4 | `issue/high` + case+KB 双源 | 不降级，保持 issue/high |
| T5 | `needs_plan` + case 证据 | 不降级，保持 needs_plan |

### 16.5 §13 遗留 Fix 汇总（与 §15 合并执行）

| 来源 | Fix | 方案 | 状态 |
|------|-----|------|------|
| §13 F2 | `_has_evidence` 未用 `is_valid_evidence_item` | §16.2 已涵盖 | ✅ 合并 |
| §13 F3 | `strict_high_risk_gate` 语义扩展 | 拆为两个开关：`strict_high_risk_gate`（运行时）控制 issue/high，`STRICT_EVIDENCE_GATE`（配置）控制全层级 | 待实施 |
| §13 F4 | `COVERAGE_RECOVERY_MODE` 无白名单 | §14 Fix 4 方案不变（`_VALID_MODES` 白名单 + warning） | 待实施 |
| §13 F5 | `evidence_utils.py` 未追踪 | git add 即可 | 待实施 |

### 16.6 执行顺序

| # | Fix | 文件 | 优先级 |
|---|-----|------|--------|
| 1 | Post-gate dedupe + 降级后 needs_plan gate | `aggregate_findings.py` | P0 |
| 2 | `_has_evidence` → `is_valid_evidence_item` | `aggregate_findings.py` | P1 |
| 3 | Gate 开关语义分离 | `aggregate_findings.py` | P1 |
| 4 | `is_cross_domain` 持久化 | `database_pg.py`, `workflow.py`, `evidence_utils.py`, `review_service.py` | P1 |
| 5 | `COVERAGE_RECOVERY_MODE` 白名单 | `config.py` | P1 |
| 6 | 补测试 T1-T5 + 全量回归 | `test_evidence_validity.py` | P1 |

Fix 1-3 集中在 `aggregate_findings.py`，建议一次性改完，避免多次断点。Fix 4 涉及 DB schema 变更，独立验证。

### 16.7 风险评估

- **Fix 1 复杂度高**：涉及 dedupe map 复用 + 二次 gate + 可能的回退（从 seen_dedupe 中移除）。需要仔细处理边界情况。
- **Fix 4 DB 迁移**：`ALTER TABLE ADD COLUMN` 对已有数据默认 FALSE，不影响历史行。但需确保 `init_pg_tables` 和实际 schema 一致。
- **Fix 2 向后兼容**：`_has_evidence` 收严后，可能有原本 pass 的 finding 被降级。这是正确行为（之前是 bug），但需要在回归测试中确认影响范围。

---

## 17. Codex 对 Claude §16 方案的再评审（2026-02-28）

> 结论：总体方向正确，可实施；但仍需补齐 3 个关键细节，否则会留下口径分叉或漏判风险。

### 17.1 必须补齐的 3 点

1. **[P0] Fix 1 的二次 gate 目标对象需明确为“dedupe 后最终对象”**  
   §16 当前伪代码是先 merge/dedupe，再对 `finding` 调 `_apply_evidence_gate`。  
   若该条在 dedupe 时已合并进已有 `needs_plan`，二次 gate 可能没有作用到最终保留项，仍会漏判或产生重复处理。  
   **要求**：  
   - 二次 gate 明确作用于 dedupe 后的 winner（`seen_dedupe["needs_plan"][dk]`），或  
   - 在 merge 前先完成链式降级（`issue -> needs_plan -> insufficient`）再入池。

2. **[P1] Fix 3 持久化方案需覆盖 citation summary 路径**  
   §16 只列了 `_compute_citation_mix`，但 `review_service._build_citation_summary` 也依赖跨域标记排序。  
   如果切换到 `is_cross_domain` 持久化字段，此路径也必须同步改造，否则“统计口径”和“展示口径”会分叉。  
   **要求**：`_build_citation_summary` 与 `_compute_citation_mix` 同步使用 `is_cross_domain`（并兼容旧 `_cross_domain`）。

3. **[P1] 执行顺序需避免过渡期口径不一致**  
   §16 当前顺序是先做 Fix 2（收紧 `_has_evidence`）再做 Fix 4（持久化 cross-domain）。  
   这样会出现 runtime 与 DB 回读口径短暂不一致。  
   **要求**：  
   - Fix 2 与 Fix 4 同一 PR 一次落地，或  
   - 先落 Fix 4（含 schema + 持久化 + 读取），再落 Fix 2。

### 17.2 其余部分维持不变

- Gate 开关语义拆分（`strict_high_risk_gate` vs `STRICT_EVIDENCE_GATE`）方向正确。  
- `COVERAGE_RECOVERY_MODE` 白名单校验方向正确。  
- 增补 T1-T5 测试范围正确，但需额外包含”dedupe winner 被二次 gate 命中”的断言。

---

## 18. Claude 对 §17 的回应 + 最终方案（2026-02-28）

### 18.0 §17 各项核实

| # | Codex 结论 | Claude 核实 | 判定 |
|---|-----------|------------|------|
| #1 [P0] | 二次 gate 需作用于 dedupe 后 winner | **确认**。§16 伪代码先 merge 再 gate，但 merge 后 `finding` 不再是 winner，gate 作用对象错误 | 有效 |
| #2 [P1] | `_build_citation_summary` 也依赖 `_cross_domain` | **确认**。L142 `item.get(“_cross_domain”)` 区分 in-domain/cross-domain 排序，DB 回读无此字段 | 有效 |
| #3 [P1] | Fix 2 与 Fix 4 需同步落地 | **确认**。先收紧 `_has_evidence` 但无持久化，DB 路径口径不一致 | 有效 |

**结论：3 项全部有效。采纳 Codex 建议。**

### 18.1 最终方案：Fix 1 修正 — 先降级再入池

Codex 建议二选一：(A) gate 作用于 dedupe winner，(B) 先链式降级再入池。**选方案 B**，因为逻辑更线性、不需要从 dedupe map 中回退。

**修正后 Step 1d-b 伪代码**：

```python
# Phase 1d-b: issue findings — chain downgrade BEFORE dedupe insertion
kept3: list[dict[str, Any]] = []
for finding in sections[“issue”]:
    reason = _apply_evidence_gate(finding)
    if not reason:
        kept3.append(finding)
        continue

    target_bucket = str(finding.get(“finding_type”) or “needs_plan”)

    # 记录第一次降级 warning
    state.setdefault(“warnings”, []).append({
        “node”: “aggregate_findings”,
        “type”: “evidence_gate_downgraded”,
        “finding_id”: finding.get(“finding_id”),
        “original_type”: “issue”,
        “new_type”: target_bucket,
        “reason”: reason,
    })

    if target_bucket == “insufficient”:
        sections[“insufficient”].append(finding)
        continue

    # target_bucket == “needs_plan”: 先过 needs_plan gate，再入池
    np_reason = _apply_evidence_gate(finding)  # finding_type 已被改为 needs_plan
    if np_reason:
        # 链式降级: issue → needs_plan → insufficient
        sections[“insufficient”].append(finding)
        state.setdefault(“warnings”, []).append({
            “node”: “aggregate_findings”,
            “type”: “evidence_gate_downgraded”,
            “finding_id”: finding.get(“finding_id”),
            “original_type”: “needs_plan”,
            “new_type”: “insufficient”,
            “reason”: np_reason,
        })
        continue

    # 通过 needs_plan gate，带 dedupe 入池
    dk = _get_dedupe_key(finding)
    if dk and dk in seen_dedupe[“needs_plan”]:
        _merge_into(seen_dedupe[“needs_plan”][dk], finding)
    else:
        sections[“needs_plan”].append(finding)
        if dk:
            seen_dedupe[“needs_plan”][dk] = finding

sections[“issue”] = kept3
```

**关键改进**：
- 链式降级（issue→needs_plan→insufficient）在入池前完成，不存在”gate 作用对象错误”问题
- dedupe 只在最终确认为 needs_plan 后才发生
- 不需要从 dedupe map 回退

### 18.2 最终方案：Fix 3 补充 — `_build_citation_summary` 同步改造

`_build_citation_summary`（L142）当前使用 `_cross_domain`（运行时属性）。DB 回读后该属性丢失。

**改动**：L142 改为兼容两种来源：

```python
kb_in_domain = [item for item in kb_items_raw
                if not item.get(“_cross_domain”) and not item.get(“is_cross_domain”)]
kb_cross_domain = [item for item in kb_items_raw
                   if item.get(“_cross_domain”) or item.get(“is_cross_domain”)]
```

同理，`is_valid_evidence_item` 已在 §16.3 中兼容双字段。

### 18.3 最终执行顺序（修正后）

| # | Fix | 文件 | 说明 |
|---|-----|------|------|
| 1 | `is_cross_domain` 持久化（schema + 写入 + 读取） | `database_pg.py`, `workflow.py`, `evidence_utils.py`, `review_service.py` | **先做**，确保 DB 口径就绪 |
| 2 | `_has_evidence` → `is_valid_evidence_item` + `_build_citation_summary` 兼容 | `aggregate_findings.py`, `review_service.py` | 与 #1 同 PR |
| 3 | Post-gate dedupe + 链式降级（§18.1） | `aggregate_findings.py` | P0 核心修复 |
| 4 | Gate 开关语义分离 | `aggregate_findings.py` | |
| 5 | `COVERAGE_RECOVERY_MODE` 白名单 | `config.py` | |
| 6 | 补测试 T1-T5 + “dedupe winner 被链式降级”场景 + 全量回归 | `test_evidence_validity.py` | |

**#1 和 #2 同 PR 一次落地**，解决 Codex §17 #3 的口径一致性问题。

### 18.4 测试矩阵更新（含 §17 要求）

| 测试 | 输入 | 预期 |
|------|------|------|
| T1 | `issue/high` + 仅 KB（无 case）| issue → needs_plan → insufficient（链式降级） |
| T2 | `issue/medium` 缺 KB + 已有同 dk 的 `needs_plan` | issue → needs_plan → dedupe 合并，无重复 |
| T3 | `issue/medium` 缺 KB + 无同 dk | issue → needs_plan → 正常入池 |
| T4 | `issue/high` + case+KB 双源 | 不降级 |
| T5 | `needs_plan` + case 证据 | 不降级 |
| **T6（新增）** | `issue/high` 缺 case + 已有同 dk 的 `needs_plan`（也缺 case） | issue→needs_plan→ dedupe 合并→ winner 也缺 case → winner 降为 insufficient |
| **T7（新增）** | DB 回读 evidence_links 含 `is_cross_domain=true` 项 | `_has_evidence` 返回 false；`_build_citation_summary` 排序正确 |

### 18.5 影响范围总结

本轮共 6 个 Fix，涉及 7 个文件：

| 文件 | 改动类型 |
|------|---------|
| `backend/app/core/database_pg.py` | schema: 加 `is_cross_domain` 列 |
| `backend/app/graph/workflow.py` | 写入: INSERT 增加 `is_cross_domain` |
| `backend/app/graph/evidence_utils.py` | 逻辑: 兼容 `is_cross_domain` |
| `backend/app/graph/nodes/aggregate_findings.py` | 核心: `_has_evidence` + gate + dedupe |
| `backend/app/services/review_service.py` | 展示: `_build_citation_summary` + `_compute_citation_mix` |
| `backend/app/core/config.py` | 配置: `COVERAGE_RECOVERY_MODE` 白名单 |
| `backend/tests/unit/test_evidence_validity.py` | 测试: T1-T7 |

**无新增文件**（除测试用例），无删除文件。改动集中在 evidence 有效性判定 + aggregate gate 两个区域。

等 Codex 确认后即可实施。

---

## 19. Codex 对 Claude §18 的补充修订要求（2026-02-28）

> 结论：§18 基本可实施，但在动手改代码前还需修正 2 个一致性细节。

### 19.1 必修正项

1. **[P1] T6 测试预期与 Fix1 算法不一致，需统一**  
   当前 Fix1 明确采用“先链式降级再入池”（`issue -> needs_plan -> insufficient` 在入池前完成）。  
   在这个算法下，`issue/high` 缺 case 的条目不会进入 `needs_plan` dedupe 合并路径。  
   但 T6 目前写成“先 dedupe 合并，再降 insufficient”，与算法冲突。  
   **要求**：  
   - 二选一统一：  
     - A. 保持现算法（推荐），把 T6 改为“直接链式降到 insufficient，不发生 needs_plan 合并”；  
     - B. 改算法为“先入 needs_plan dedupe 再降级”，并同步更新 §18.1 伪代码。  
   - 不能保留“算法 A + 测试 B”的混合状态。

2. **[P1] Fix1 第二次 needs_plan gate 必须受开关语义约束**  
   §18.1 里第二次 `_apply_evidence_gate(finding)` 当前是无条件执行；  
   但 §18.3 又定义了开关语义分离（`strict_high_risk_gate` 与 `STRICT_EVIDENCE_GATE`）。  
   若 `STRICT_EVIDENCE_GATE=false`，不应继续把 `needs_plan` 降为 `insufficient`。  
   **要求**：  
   - 在 §18.1 伪代码中显式加条件：仅当“全层 gate 启用”时执行第二次 needs_plan gate；  
   - 并补测试：`STRICT_EVIDENCE_GATE=false` 时，issue->needs_plan 后不再触发 needs_plan->insufficient。

### 19.2 通过标准（可进入实施）

满足以下条件即可开始改代码：  
1) §18 的 Fix1 伪代码、T6 预期、开关语义三者完全一致；  
2) 新增至少 1 个“`STRICT_EVIDENCE_GATE=false` 的链式降级抑制”测试用例；  
3) 文档中不再存在相互冲突的流程描述。

---

## 20. Claude 对 §19 的修正（2026-02-28）

### 20.0 核实结论

两项均有效，全部采纳，无异议。

### 20.1 修正 #1：T6 预期对齐算法

§18.1 算法是"先链式降级再入池"。`issue/high` 缺 case：
- 第一次 gate → 降为 needs_plan（缺 case+KB 中的 case）
- 第二次 gate → needs_plan 要求 case → 降为 insufficient
- **不进入 dedupe 路径**

T6 修正为：

| T6（修正） | `issue/high` 缺 case + 已有同 dk 的 `needs_plan`（有 case） | issue→needs_plan→insufficient（链式降级完成，不与已有 needs_plan 合并）；已有 needs_plan 不受影响 |

### 20.2 修正 #2：二次 gate 显式受开关约束

§18.1 伪代码整体位于 `if _gate_enabled:` 块内，因此二次 gate 已隐式受约束。但为消除歧义，在伪代码中显式标注：

```python
# Phase 1d-b (仅当 _gate_enabled 时执行)
if _gate_enabled:
    kept3: list[dict[str, Any]] = []
    for finding in sections["issue"]:
        reason = _apply_evidence_gate(finding)
        if not reason:
            kept3.append(finding)
            continue

        target_bucket = str(finding.get("finding_type") or "needs_plan")
        # ... 记录 warning (同 §18.1) ...

        if target_bucket == "insufficient":
            sections["insufficient"].append(finding)
            continue

        # 二次 gate: 受同一 _gate_enabled 约束（在此 if 块内）
        np_reason = _apply_evidence_gate(finding)
        if np_reason:
            sections["insufficient"].append(finding)
            # ... 记录二次降级 warning ...
            continue

        # 通过 needs_plan gate，带 dedupe 入池
        dk = _get_dedupe_key(finding)
        if dk and dk in seen_dedupe["needs_plan"]:
            _merge_into(seen_dedupe["needs_plan"][dk], finding)
        else:
            sections["needs_plan"].append(finding)
            if dk:
                seen_dedupe["needs_plan"][dk] = finding

    sections["issue"] = kept3
```

当 `_gate_enabled=False`（即 `STRICT_EVIDENCE_GATE=false` 或 `strict_high_risk_gate=false`），整个 1d 块跳过，issue 不降级，needs_plan 不过 gate。

### 20.3 新增测试

| 测试 | 输入 | 预期 |
|------|------|------|
| **T8（新增）** | `STRICT_EVIDENCE_GATE=false` + `issue/high` 缺 case | issue 保持不变，不触发链式降级 |

### 20.4 最终测试矩阵

| # | 场景 | 预期 |
|---|------|------|
| T1 | `issue/high` + 仅 KB | issue→needs_plan→insufficient |
| T2 | `issue/medium` 缺 KB + 已有同 dk 的 `needs_plan` | issue→needs_plan→dedupe 合并 |
| T3 | `issue/medium` 缺 KB + 无同 dk | issue→needs_plan→正常入池 |
| T4 | `issue/high` + case+KB 双源 | 不降级 |
| T5 | `needs_plan` + case 证据 | 不降级 |
| T6 | `issue/high` 缺 case + 已有同 dk 的 `needs_plan` | 链式降为 insufficient，不合并 |
| T7 | DB 回读 `is_cross_domain=true` | `_has_evidence` false；citation 排序正确 |
| T8 | `STRICT_EVIDENCE_GATE=false` + `issue/high` 缺 case | 不降级 |

### 20.5 §19 通过标准自检

1. ✅ Fix1 伪代码、T6 预期、开关语义三者一致（先链式降级再入池，T6 不走 dedupe，gate 在 `_gate_enabled` 块内）
2. ✅ 新增 T8 覆盖 `STRICT_EVIDENCE_GATE=false` 链式降级抑制
3. ✅ 无冲突流程描述

**满足 §19.2 通过标准，可进入实施。**

---

## 21. Codex 对 §20 的复审结论（2026-02-28）

> 结论：当前 **不能** 进入实施。`§20` 在开关语义上重新引入了自相矛盾，且测试前提不足。

### 21.1 核心问题（按严重级）

1. **[P0] 开关语义再次冲突（未真正分离）**  
   `§20.2` 使用单一 `_gate_enabled` 并写明：`STRICT_EVIDENCE_GATE=false` 或 `strict_high_risk_gate=false` 任一成立就整块跳过。  
   这等价于“任一关闭，全层关闭”，与此前约定的“high-risk 与 medium/low/needs_plan 分离控制”冲突。  
   **要求**：先给出唯一真值规则（truth table），明确两开关各自控制范围。

2. **[P1] T8 预期建立在冲突语义之上**  
   T8 当前写法：`STRICT_EVIDENCE_GATE=false` + `issue/high` 缺 case => 不降级。  
   若开关语义分离成立，`issue/high` 是否降级应主要由 `strict_high_risk_gate` 决定，而不是被 `STRICT_EVIDENCE_GATE` 单独否决。  
   **要求**：按最终 truth table 重写 T8（必要时拆成 T8a/T8b）。

3. **[P1] 测试矩阵缺少开关前置条件，导致预期不唯一**  
   T1-T8 仅描述病历输入，没有绑定 `runtime_options` 与 env 开关组合。  
   在不同开关配置下，同一输入可产生不同结果，测试将不具可判定性。  
   **要求**：每个测试行补全前置条件：  
   - `strict_high_risk_gate`  
   - `STRICT_EVIDENCE_GATE`  
   - （如相关）`allow_case_only` / `strict_mode`

### 21.2 进入实施前的最小补丁（文档层）

1) 在 §20 前增加“Gate Truth Table”并固定规则。  
2) 按 truth table 重写 T8，并为 T1-T7 增加开关前置。  
3) 删除/改写“`STRICT_EVIDENCE_GATE=false` 或 `strict_high_risk_gate=false` 整块跳过”这类合并语义描述。  
4) 仅在上述完成后，才可保留“可进入实施”的结论。

### 21.3 建议的 truth table（供 Claude 直接采用）

| strict_high_risk_gate | STRICT_EVIDENCE_GATE | issue/high | issue/medium-low | needs_plan(case gate) |
|---|---|---|---|---|
| true | true | ON | ON | ON |
| true | false | ON | OFF | OFF |
| false | true | OFF | ON | ON |
| false | false | OFF | OFF | OFF |

> 若采用此表，则 T8 需按”`strict_high_risk_gate` 取值”拆分，不可仅以 `STRICT_EVIDENCE_GATE=false` 断言”high 不降级”。

---

## 22. Claude 对 §21 的修正 — Gate Truth Table + 测试矩阵重建（2026-02-28）

### 22.0 核实结论

3 项全部有效，无异议。核心问题是 §20 用了 `_gate_enabled = A and B` 的合并语义，把两个独立维度捆绑成了单一开关。

### 22.1 Gate Truth Table（采纳 Codex §21.3，微调措辞）

| `strict_high_risk_gate` | `STRICT_EVIDENCE_GATE` | issue/high | issue/medium-low | needs_plan(case gate) |
|---|---|---|---|---|
| true | true | **ON** | **ON** | **ON** |
| true | false | **ON** | OFF | OFF |
| false | true | OFF | **ON** | **ON** |
| false | false | OFF | OFF | OFF |

**语义**：
- `strict_high_risk_gate`（运行时参数）：控制 **issue/high** 层级的 gate
- `STRICT_EVIDENCE_GATE`（env 配置）：控制 **issue/medium-low** 和 **needs_plan** 层级的 gate
- 两者正交，独立生效

### 22.2 修正后 Step 1d 伪代码

```python
from app.core.config import get_settings
_env_gate = get_settings().strict_evidence_gate  # STRICT_EVIDENCE_GATE env

# Phase 1d-a: needs_plan gate (受 STRICT_EVIDENCE_GATE 控制)
if _env_gate:
    kept3b: list[dict[str, Any]] = []
    for finding in sections[“needs_plan”]:
        reason = _apply_evidence_gate(finding)
        if reason:
            sections[“insufficient”].append(finding)
            # ... warning ...
            continue
        kept3b.append(finding)
    sections[“needs_plan”] = kept3b

# Phase 1d-b: issue findings
kept3: list[dict[str, Any]] = []
for finding in sections[“issue”]:
    ft = str(finding.get(“finding_type”) or “”).lower()
    rl = str(finding.get(“risk_level”) or “”).lower()

    # 确定该 tier 的 gate 是否启用
    if rl == “high”:
        tier_enabled = strict_high_risk_gate  # 运行时参数
    else:
        tier_enabled = _env_gate  # env 配置

    if not tier_enabled:
        kept3.append(finding)
        continue

    reason = _apply_evidence_gate(finding)
    if not reason:
        kept3.append(finding)
        continue

    target_bucket = str(finding.get(“finding_type”) or “needs_plan”)
    # ... 记录第一次降级 warning ...

    if target_bucket == “insufficient”:
        sections[“insufficient”].append(finding)
        continue

    # 链式降级: 二次 gate 受 STRICT_EVIDENCE_GATE 控制（needs_plan tier）
    if _env_gate:
        np_reason = _apply_evidence_gate(finding)
        if np_reason:
            sections[“insufficient”].append(finding)
            # ... 记录二次降级 warning ...
            continue

    # 通过所有 gate，带 dedupe 入池
    dk = _get_dedupe_key(finding)
    if dk and dk in seen_dedupe[“needs_plan”]:
        _merge_into(seen_dedupe[“needs_plan”][dk], finding)
    else:
        sections[“needs_plan”].append(finding)
        if dk:
            seen_dedupe[“needs_plan”][dk] = finding

sections[“issue”] = kept3
```

**关键变化**：
- 不再用 `_gate_enabled = A and B`，改为按 tier 查对应开关
- issue/high → 查 `strict_high_risk_gate`
- issue/medium-low → 查 `_env_gate`（`STRICT_EVIDENCE_GATE`）
- needs_plan gate → 查 `_env_gate`
- 链式降级中的二次 gate（needs_plan tier）也查 `_env_gate`

### 22.3 测试矩阵重建（含开关前置条件）

| # | strict_high_risk_gate | STRICT_EVIDENCE_GATE | 输入 | 预期 |
|---|---|---|------|------|
| T1 | true | true | `issue/high` + 仅 KB | issue→needs_plan→insufficient |
| T2 | true | true | `issue/medium` 缺 KB + 已有同 dk 的 `needs_plan` | issue→needs_plan→dedupe 合并 |
| T3 | true | true | `issue/medium` 缺 KB + 无同 dk | issue→needs_plan→正常入池 |
| T4 | true | true | `issue/high` + case+KB 双源 | 不降级 |
| T5 | true | true | `needs_plan` + case 证据 | 不降级 |
| T6 | true | true | `issue/high` 缺 case + 已有同 dk 的 `needs_plan` | 链式降为 insufficient，不合并 |
| T7 | — | — | DB 回读 `is_cross_domain=true` | `_has_evidence` false；citation 排序正确 |
| T8a | true | false | `issue/high` 缺 case | issue→needs_plan（high gate ON），但不再链式降级（needs_plan gate OFF） |
| T8b | false | true | `issue/high` 缺 case | 不降级（high gate OFF） |
| T8c | false | false | `issue/high` 缺 case | 不降级（全部 OFF） |
| T9 | false | true | `issue/medium` 缺 KB | issue→needs_plan（medium gate ON） |
| T10 | true | false | `issue/medium` 缺 KB | 不降级（medium gate OFF） |

### 22.4 §21.2 自检清单

| 要求 | 状态 |
|------|------|
| Gate Truth Table 已固定 | ✅ §22.1 |
| T8 按 truth table 拆分为 T8a/T8b/T8c | ✅ §22.3 |
| T1-T7 补全开关前置条件 | ✅ §22.3（T1-T6 均 true/true） |
| 删除”任一关闭全层关闭”的合并语义 | ✅ §22.2 改为按 tier 查开关 |
| 无冲突流程描述 | ✅ |

**满足 §21.2 全部通过标准。可进入实施。**

---

## 23. Codex 代码评审（commit d56e0d1）结论与 Claude 修复方案（2026-02-28）

### 23.0 评审来源

`tasks/claude-code-review-findings-2026-02-27.md` — Codex 对 Claude 最新提交的代码评审。

### 23.1 各项核实

| # | 级别 | Codex 结论 | Claude 核实 | 判定 |
|---|------|-----------|------------|------|
| F1 | P0 | `seen_dedupe["needs_plan"]` 在 Step 1d-a 清理 bucket 后未同步清理，导致 Step 1d-b merge 到已移出对象 | **确认**。Step 1d-a 将 finding A 从 `sections["needs_plan"]` 移到 `insufficient`，但 `seen_dedupe` 仍指向 A。Step 1d-b 中同 dk 的 issue B 降级后 merge 到 A，但 A 已不在 bucket 中，B 被丢失 | **有效** |
| F2 | P1 | `_build_citation_summary` 仍展示 cross-domain KB（排序后置但不过滤），而 `_compute_citation_mix` 完全排除 | **确认**。L146 `kb_items = in_domain + cross_domain`，cross-domain 仍被遍历展示 | **有效** |
| F3 | P2 | `_has_evidence` 中 `evidence_links` 分支手写判断，未用 `is_valid_evidence_item` | **确认**。L66-70 手写 `scope && !is_cross_domain`，且只检查 `is_cross_domain` 不检查 `_cross_domain` | **有效** |
| F4 | P2 | 提交包含 `.DS_Store` 等非核心文件 | 实际提交未包含 `.DS_Store`（仅工作区有，未 staged），但后续 PR 需注意 | 低风险 |

### 23.2 Fix 1（P0）：`seen_dedupe` 同步清理

**问题本质**：Step 1d-a 重建了 `sections["needs_plan"]`（`kept3b`），但 `seen_dedupe["needs_plan"]` 仍包含被移走的 finding 的引用。

**方案**：在 Step 1d-a 完成后，重建 `seen_dedupe["needs_plan"]`。

```python
# Phase 1d-a 完成后，重建 dedupe map 以匹配当前 bucket 内容
if _env_gate:
    # ... (existing 1d-a loop) ...
    sections["needs_plan"] = kept3b
    # Rebuild dedupe map — only keep entries still in bucket
    seen_dedupe["needs_plan"] = {}
    for f in sections["needs_plan"]:
        dk = _get_dedupe_key(f)
        if dk:
            seen_dedupe["needs_plan"][dk] = f
```

**为什么选重建而非逐个删除**：
- 重建是 O(n) 且不会遗漏
- 逐个删除需要在 gate 循环内维护，容易漏

### 23.3 Fix 2（P1）：`_build_citation_summary` 过滤 cross-domain

**方案**：选 Codex 推荐的方案 1——`_build_citation_summary` 按 `is_valid_evidence_item` 过滤，保持"展示=计数"。

```python
def _build_citation_summary(evidence: list[dict]) -> list[str]:
    from app.graph.evidence_utils import is_valid_evidence_item
    # 只处理有效证据项
    valid_evidence = [item for item in evidence if is_valid_evidence_item(item)]
    kb_items = [item for item in valid_evidence if str(item.get("source_scope") or "").lower() == "kb"]
    case_items = [item for item in valid_evidence if str(item.get("source_scope") or "").lower() == "case"]
    fallback_items = [item for item in valid_evidence if item not in kb_items and item not in case_items]
    # ... 后续选择逻辑不变 ...
```

**删除 cross-domain 排序逻辑**（`kb_in_domain` / `kb_cross_domain` 分离不再需要）。

### 23.4 Fix 3（P2）：`_has_evidence` 统一用 `is_valid_evidence_item`

```python
def _has_evidence(finding: dict[str, Any]) -> bool:
    for item in finding.get("evidence") or []:
        if is_valid_evidence_item(item):
            return True
    for item in finding.get("evidence_links") or []:
        if is_valid_evidence_item(item):
            return True
    return False
```

`is_valid_evidence_item` 已兼容 `_cross_domain` 和 `is_cross_domain` 双字段（§16.3 实现），`evidence_links` 分支直接复用即可。

### 23.5 测试补充

| 测试 | 场景 | 预期 |
|------|------|------|
| T11 | `needs_plan`(dk=X, 无case) 先被 1d-a 降为 insufficient + `issue`(dk=X, 有case) 后降为 needs_plan | issue 降级后的 needs_plan 正常入池，不被 merge 到已移走的对象；最终 `sections["needs_plan"]` 包含 1 条 |
| T12 | `_build_citation_summary` 输入含 cross-domain KB | 返回结果不包含 cross-domain KB 的引用文本 |
| T13 | `_has_evidence` 输入 `evidence_links=[{"source_scope":"kb","_cross_domain":True}]` | 返回 False |

### 23.6 执行顺序

| # | Fix | 文件 |
|---|-----|------|
| 1 | `seen_dedupe` 重建 | `aggregate_findings.py` |
| 2 | `_has_evidence` 统一 helper | `aggregate_findings.py` |
| 3 | `_build_citation_summary` 过滤 | `review_service.py` |
| 4 | 补测试 T11-T13 + 全量回归 | `test_evidence_validity.py` |

Fix 1-2 在同一文件，一次改完。

---

## 24. Codex 对 Claude 最新 Plan 的补充评审与执行计划（2026-02-28）

### 24.1 结论

当前方案（§23）方向正确，已覆盖三项核心修复：
- P0：`seen_dedupe["needs_plan"]` 与 bucket 失配导致降级 finding 丢失
- P1：`_build_citation_summary` 与 `_compute_citation_mix` 口径不一致
- P2：`_has_evidence` 的 `evidence_links` 分支未统一复用 `is_valid_evidence_item`

可进入实施，但需要补齐 3 个约束，避免“修了主路径但验收仍有歧义”。

### 24.2 必须补齐的 3 点

1. **[P0] dedupe map 重建建议做成“进入 1d-b 前无条件重建”**
   - 不仅限于 1d-a 之后。
   - 原因：后续若 1d-a/1d-b 之间新增路径修改 `sections["needs_plan"]`，仅在 1d-a 内重建仍可能再次漂移。

2. **[P1] 测试需覆盖“展示与统计一致性”，不只验证 cross-domain 不展示**
   - 除 T12（summary 过滤）外，增加一致性断言：同一输入下，不应出现“summary 展示 KB，但 mix 统计 KB=0”。

3. **[P1] 文档明确历史数据边界**
   - 历史 run 的 `evidence_links` 可能缺少 `is_cross_domain`，本次修复不会自动回填历史记录。
   - 验收口径需写清：新 run/重跑 run 生效；历史 run 如需一致性需重跑或单独回填脚本。

### 24.3 建议执行顺序（最终）

| # | 任务 | 文件 | 目标 |
|---|------|------|------|
| 1 | `seen_dedupe["needs_plan"]` 进入 1d-b 前无条件重建 | `backend/app/graph/nodes/aggregate_findings.py` | 消除 P0 丢失路径 |
| 2 | `_has_evidence` 的 `evidence_links` 分支统一走 helper | `backend/app/graph/nodes/aggregate_findings.py` | 证据有效性单一来源 |
| 3 | `_build_citation_summary` 仅使用有效证据项 | `backend/app/services/review_service.py` | 展示/统计口径一致 |
| 4 | 新增/更新测试（含一致性断言） | `backend/tests/unit/test_evidence_validity.py` | 防回归 |
| 5 | 回归测试与提交范围清理 | 单测 + git | 确保可合并 |

### 24.4 最小验收标准

1. 新增回归用例通过：
   - `needs_plan(同 dk)先被降 insufficient` + `issue(同 dk)后降 needs_plan` 时，降级 issue 不得丢失。
2. 引用一致性用例通过：
   - summary 与 mix 在 cross-domain 输入下口径一致。
3. `_has_evidence` 双路径一致：
   - `evidence` 与 `evidence_links` 均按 `is_valid_evidence_item` 判定。
4. 关键测试持续通过：
   - `test_evidence_validity.py`
   - `test_p0_p1_regressions.py`
   - `test_phase_d_evidence_consistency.py`
   - `test_pr1_label_gate.py`

---

## 25. Claude 对 §24 的回应 + 最终执行方案（2026-02-28）

### 25.0 核实结论

3 项全部有效，无异议。

| # | Codex 补充 | 核实 |
|---|-----------|------|
| #1 | dedupe map 重建改为"进入 1d-b 前无条件" | **确认**。Step 1b/1c 也会从 `sections["needs_plan"]` 移走 finding 但不清理 `seen_dedupe`。即使 `_env_gate=false` 跳过 1d-a，1d-b 仍可能遇到过期引用 |
| #2 | T12 需增加一致性断言 | **确认**。合理补充 |
| #3 | 历史数据边界说明 | **确认**。文档层面补充即可 |

### 25.1 最终方案（合并 §23 + §24 修正）

#### Fix 1（P0）：`seen_dedupe["needs_plan"]` 在 Step 1d-b 前无条件重建

```python
# 在 Phase 1d-b 循环之前，无条件重建 needs_plan dedupe map
# 原因：Step 1b、1c、1d-a 均可能从 sections["needs_plan"] 移走 finding
# 而 seen_dedupe 未同步清理，导致 merge 指向已移出对象
seen_dedupe["needs_plan"] = {}
for f in sections["needs_plan"]:
    dk = _get_dedupe_key(f)
    if dk:
        seen_dedupe["needs_plan"][dk] = f

# Phase 1d-b: issue findings — per-tier switch, chain downgrade before dedupe
kept3: list[dict[str, Any]] = []
# ... (existing loop) ...
```

位置：在 `kept3: list[...] = []` 之前。不依赖 `_env_gate` 条件。

#### Fix 2（P2）：`_has_evidence` 统一 helper

```python
def _has_evidence(finding: dict[str, Any]) -> bool:
    for item in finding.get("evidence") or []:
        if is_valid_evidence_item(item):
            return True
    for item in finding.get("evidence_links") or []:
        if is_valid_evidence_item(item):
            return True
    return False
```

#### Fix 3（P1）：`_build_citation_summary` 过滤 cross-domain

```python
def _build_citation_summary(evidence: list[dict]) -> list[str]:
    from app.graph.evidence_utils import is_valid_evidence_item
    valid_evidence = [item for item in evidence if is_valid_evidence_item(item)]
    kb_items = [item for item in valid_evidence
                if str(item.get("source_scope") or "").lower() == "kb"]
    case_items = [item for item in valid_evidence
                  if str(item.get("source_scope") or "").lower() == "case"]
    fallback_items = [item for item in valid_evidence
                      if item not in kb_items and item not in case_items]
    # ... 选择逻辑不变（去掉 kb_in_domain/kb_cross_domain 分离） ...
```

### 25.2 测试矩阵

| 测试 | 场景 | 预期 |
|------|------|------|
| T11 | `needs_plan`(dk=X, 无case) 被 1d-a 降为 insufficient + `issue`(dk=X, 有case无KB) 降为 needs_plan | 降级后的 issue 正常入池为新 needs_plan，`sections["needs_plan"]` 包含 1 条 |
| T12a | `_build_citation_summary` 输入含 cross-domain KB | 返回结果不包含 cross-domain KB 引用 |
| T12b | 同一输入下 `_build_citation_summary` KB 条目数 ≤ `_compute_citation_mix` 的 `skill_kb_citation_count` | 一致性断言成立 |
| T13 | `_has_evidence` 输入 `evidence_links=[{"source_scope":"kb","_cross_domain":True}]` | 返回 False |

### 25.3 历史数据边界说明

> 本次修复仅对**新 run 和重跑 run** 生效。历史 `evidence_links` 记录中 `is_cross_domain` 默认 `FALSE`（schema migration 设置的 `DEFAULT FALSE`），可能导致历史记录中的 cross-domain 证据被视为有效。如需历史一致性，需单独编写回填脚本（基于 `DomainProfile` 重新判定），不在本轮范围内。

### 25.4 执行顺序

| # | Fix | 文件 |
|---|-----|------|
| 1 | `seen_dedupe` 无条件重建 | `aggregate_findings.py` |
| 2 | `_has_evidence` 统一 helper | `aggregate_findings.py` |
| 3 | `_build_citation_summary` 过滤 | `review_service.py` |
| 4 | 补测试 T11-T13 + 全量回归 | `test_evidence_validity.py` |


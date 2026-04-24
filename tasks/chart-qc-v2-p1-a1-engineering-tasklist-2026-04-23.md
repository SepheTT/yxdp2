# Chart QC V2 P1-A1 工程任务单（guard 抽离）

> 生成日期：2026-04-23
> v3 修订：2026-04-24（codex 二审 2 条 P1 + bind_evidence 真实 branch 精度升级；见 §10）
> v4 修订：2026-04-24（codex 三审：d/e/g 切齐 action-based 协议，`_actions` 补 `SUPPRESS`；见 §10）
> v5 修订：2026-04-24（codex 四审：info_check 双口径删除；`CLAMP_RISK` → `SET_RISK_LEVEL`（解方向歧义）；`confidence_score` 字段名修正；见 §10）
> v6 修订：2026-04-24（codex 五审：补齐 `_correct_label_mismatch` L498-L506 + L509-L511 的 A 类抽离边界；`_actions` 补 `TAG_INSUFFICIENT_INDICATOR`；见 §10）
> v7 修订：2026-04-24（codex 六审：引入模块内私有 helper `_apply_rule_gate_verdict` 作为唯一派生字段写入点，解 "apply 路径 vs grep 验收" 冲突；见 §10）
> v8 修订：2026-04-24（codex 七审：helper 签名去 `state_warnings` 幽灵参数；P1-A1.d 验收跨 commit 收窄；测试命令补 `test_apply_rule_gate_verdict`；见 §10）
> v9 修订：2026-04-24（codex 八审：info_check hard gate 从 `check_rule_applicability` 拆出为独立 util `check_info_check_policy`，保 Step 5 → Step 6 真实顺序；见 §10）
> v10 修订：2026-04-24（codex 九审：摘要层同步——P1-A1.a 文件清单补 `_actions.py`；util 口径 5 → 6；依赖图 B/C 去 mutation；见 §10）
> v11 修订：2026-04-24（codex 十审：P1-A1.b 验收 5 → 8 路；P1-A1.a 验收 §3 引用改正为正文字段表；P1-A1.d 删除 `wording_payload` 残留开放口径；见 §10）
> v12 修订：2026-04-24（codex 十一审：`check_info_check_policy` 双口径删除，只留 4 分支精确判定；§0 硬规则 8 "finding-local only" 收窄作用域并给 `check_evidence_integrity` 显式例外；见 §10）
> v13 修订：2026-04-24（codex 十二审：`reclassified_from` 从 `DOWNGRADE_TO_NEEDS_PLAN` 的隐式副作用收口为显式 verdict 字段；P1-A1.a/§5/§9/依赖图里的 finding-local 旧残留同步收窄；P1-A1.e helper 验收 grep 改成能匹配字典赋值的真实模式；见 §10）
> v14 修订：2026-04-24（codex 开工阻塞修正：`_correct_label_mismatch` 拆成 `check_label_rewrite_policy` + `check_rule_applicability` 两段 phase util，避免前半段 label rewrite 与后半段 semantic gate 反复调用时来回改写；见 §10）
> v15 修订：2026-04-24（codex 开工阻塞修正：info_check 的 issue/insufficient 分支按真实旧代码保留 `_apply_insufficient_template` 写出的 `risk_level='low'`，不再额外携带 `target_risk_level='medium'`；见 §10）
> 范围：迁移稿 §2.7 + §4 步骤 3 完整交付 —— 把分散在 4 个活跃节点里的 guard 逻辑抽离到新包 `qc_verifier/`
> 前置：P0 已 merge（`main` 含 merge commit `70e9a5e`）；本任务单基于分支 `refactor/chart-qc-v2-p1` 派工
> 约束：**1:1 抽离 + flag 包裹**；**不做** `formal-vs-content-qc-execution §5.1` verifier 8 步语义重写（留给 P1-A2）

---

## 0. 硬规则（继承 P0 + P1-A1 专属）

1. 每个 `task_id` 独立 commit，禁止合并，禁止 `--no-verify`。
2. `涉及文件` / `需要新增的文件` 字段**仅**使用**绝对路径**，多 task 共享同一文件时必须在各 task 的"具体改动"里显式列出该 task 负责的代码片段。
3. 不修改 5 份架构文档（`tasks/*2026-04-22.md`）。
4. 不修改 `_call_llm_raw_messages` 的函数签名（P0-2 硬规则的延续）。
5. `CHART_QC_RULE_GATE_V2` 已在 P0-1.b 落地，**本任务单不新增 flag**；新增 flag 必须先 update 迁移稿 §5 flag 表。
6. legacy ID 规则不得动：`finding_id = f"{run_id}::{short_id}"` / `evidence_id = f"{finding_id}::{idx}"`。
7. 本任务单的"抽离"是**真抽离**：旧活跃节点内联代码必须被**删除**（或替换为 util 调用），不得在活跃节点内保留"静默 legacy 备份"。
8. **签名不扩散硬约束**（codex 一审新增；v12 收窄作用域）：
   - `postprocess_findings(findings)` 当前签名**不允许**被本任务单扩展（不加 `skill_meta_bundle` / `state` / `case_evidence_flags` 等参数）。
   - **作用域**：本条硬约束 **只**适用于 `finding_postprocess.py` 场景下调用的 util —— 即 `check_label_rewrite_policy` / `check_rule_applicability` / `check_info_check_policy` / `clamp_severity_confidence` / `is_finding_skippable_for_llm_assess` / `merge_risk`。这些 util 的输入必须限制在 **finding-local** 数据（即 finding dict 内部字段 + util 本身的入参常量 + `on_recovery` 等 mode 类入参）。
   - **显式例外**：`check_evidence_integrity` 服务的是 `bind_evidence_node`（LangGraph 节点，天然持有 state 上下文），其签名允许接收 `evidence_spans` / `evidence` / `runtime_options` / `kb_scope` / `kb_candidate_count` / `kb_available_doc_count` / `kb_selected_doc_count` / `has_kb_evidence` 这些调用方已在节点作用域内预计算的值——与本条硬约束不冲突（v11 以前的笼统表述"所有 guard util 的输入都限制在 finding-local"与 P1-A1.b 正文签名正面冲突，v12 修正）。
   - 若某条 `finding_postprocess` 场景的 guard 判定真的需要 finding-local 之外的上下文，**不得**在 P1-A1 内自行扩接口，须把该判定整体推迟到 P1-A2。
9. **依赖方向硬约束**（codex 一审新增；v4 协议收敛更新）：
   - `qc_verifier/` 包**不得 import** `app.graph.nodes.*`（避免 `rule_gate.py ↔ finding_postprocess.py` 循环依赖）。
   - 如果 util 需要触发"apply insufficient template"这类副作用，必须通过 `RuleGateVerdict.action` **discriminator 字段**（取值见 P1-A1.a `_actions` 枚举）+ 命名字段（`reason` / `cause` / `reasoning_path` / `warning` / `target_risk_level` / `confidence_floor` / `target_finding_type` / `reclassified_from` / `suppressed_reason`）精确表达。调用方（bind_evidence / finding_postprocess）按 `verdict.action` 做 switch/case 分发，调用本地 helper 执行副作用。**禁止**引入 `mutations: dict` 这类 opaque 字段；v2 临时方案已废弃。`risk_cap` 字段在 v5 被 `target_risk_level` 取代（解 clamp 方向歧义），历史名不再合法。
10. **ER-34 hook 挂接范围收缩**（本次 codex 审核新增）：
    - 仓库当前无 `state['chart_document_meta']` 字段、无 subtype 的集中 state 源（`build_document_sections` 只写 `document_sections_bundle`）。
    - P1-A1 阶段 `er34_gate` 仅交付 **函数 + 单测**，**hook 挂接**统一推迟到 P1-A2（等 `build_report_inputs` 节点或新 subtype state 字段落地后再接线）。活跃节点本阶段不被 ER-34 改动。

---

## 1. 开工前必读（按顺序）

1. `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/00_READ_FIRST_FOR_CODER_CLAUDE.md`（仓库最高优先级开发规范）
2. `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/tasks/chart-qc-v2-legacy-code-migration-2026-04-22.md` §1.2 + §2.7 + §4 步骤 3 + §8 步骤 3 Checklist
3. `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/tasks/formal-vs-content-qc-execution-2026-04-22.md` §5.1–§5.3（**verifier 8 步命名契约**；本任务单实装 util 时命名必须与目标态兼容）
4. P0 任务单格式参照：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/tasks/chart-qc-v2-p0-engineering-tasklist-2026-04-23.md`

---

## 2. 四个活跃节点 guard 分布清单（派工前已核对）

派工前已在 `backend/app/graph/nodes/` 四个节点里清点完毕。本节作为任务单里行号引用的**权威索引**，任何任务的"具体改动"字段引用这些行号时以本节为准。

| 文件 | 类别 | 行号范围 | 触发语义（**按真实代码，非简化版**） | 形式 |
|---|---|---|---|---|
| `bind_evidence.py` | D（evidence integrity） | L50-L51 | `finding_type == "insufficient_info"` → `continue`（跳过绑定） | inline |
| `bind_evidence.py` | D | L54-L56 | `_source_unit=True` → `continue`（platform reasoning_units 跳过） | inline |
| `bind_evidence.py` | D | L58-L72 | `len(evidence) == 0` 且**有** `evidence_spans` → 注解 `reasoning_path` 续写（**不改 finding_type**），`continue` | inline |
| `bind_evidence.py` | D | L73-L81 | `len(evidence) == 0` 且**无** `evidence_spans` → 调 `_apply_insufficient_template(..., cause='evidence_missing')` + append warning，`continue`（**唯一**调用 `_apply_insufficient_template` 的 branch） | inline |
| `bind_evidence.py` | D | L99-L106 | `not has_kb_evidence` + `kb_scope ∈ {none,''}` + `kb_candidate_count<=0` + `strict_mode` + `not allow_case_only` → **`finding["blocked"] = True` + `flags["blocked"] = True`**（**不**写 `status` / `blocked_reason`），`continue` | inline |
| `bind_evidence.py` | D | L107-L117 | `not has_kb_evidence` + `kb_scope ∈ {none,''}` + `kb_candidate_count<=0` + soft（`not strict_mode` 或 `allow_case_only`）→ 续写 `reasoning_path` + 仅当 `finding_type in ('reasonable','ok')` 才改 `finding_type='insufficient'` + `risk_level = finding.get('risk_level') or 'medium'`，`continue`。**不调** `_apply_insufficient_template` | inline |
| `bind_evidence.py` | D | L118-L125 | `not has_kb_evidence` + `kb_scope` 有值 + `kb_candidate_count>0`（但仍无合规 KB hit）→ **`finding["blocked"] = True` + `flags["blocked"] = True`** + append warning，`continue` | inline |
| `bind_evidence.py` | D | L127-L134 | `kb_available_doc_count >= 2` 且 `kb_selected_doc_count < 2` → 续写 `reasoning_path` + 仅当 `finding_type in ('reasonable','ok')` 才改 `finding_type='insufficient'` + 仅当 `risk_level=='low'` 才改 `risk_level='medium'`。**不调** `_apply_insufficient_template` | inline |
| `finding_postprocess.py` | A（applicability） | L346-L353 | `rule_type == 'info_check'` 禁 issue + high→medium（真实副作用：调 `_apply_insufficient_template` + 降 risk） | inline |
| `finding_postprocess.py` | A | L498-L503 | `_correct_label_mismatch` 前半段①：`ft=='issue'` + `not _NON_COMPLIANT_INDICATORS` + `_COMPLIANT_KEYWORDS` → `finding_type='needs_plan'` + **仅当 `risk_level=='high'`** 才 high→medium（**v5 新增，v1-v5 漏列；codex 五审发现**） | regex + inline |
| `finding_postprocess.py` | A | L504-L506 | `_correct_label_mismatch` 前半段②（elif）：`ft=='issue'` + `_NEEDS_PLAN_KEYWORDS` → `finding_type='needs_plan'`（**不动 risk**，真实代码此支纯 type 改写）（**v6 新增**） | regex + inline |
| `finding_postprocess.py` | A | L509-L511 | `_correct_label_mismatch` 中段：`ft=='needs_plan'` + `_INSUFFICIENT_INDICATORS` → `finding["_insufficient_indicator"] = True`（tag only，不改 finding_type/risk/confidence）（**v6 新增**） | regex + inline |
| `finding_postprocess.py` | A | L515-L524 | needs_plan + `_STRONG_ISSUE_IN_NEEDS_PLAN` + dual-source → upgrade to issue + 写 `_reclassified_from='needs_plan'`；非 dual-source → 调 `_sanitize_strong_issue_wording` | 调 `has_valid_case_and_kb` |
| `finding_postprocess.py` | A | L527-L531 | issue + `_INSUFFICIENT_IN_ISSUE` → downgrade to needs_plan + 写 `_reclassified_from='issue'` + **仅当 `risk_level=='high'`** 才 high→medium | regex + inline |
| `finding_postprocess.py` | A | L534-L539 | issue + `_NEGATION_IN_ISSUE` 且无 `_STRONG_RISK_KEYWORDS` → downgrade + 写 `_reclassified_from='issue'` + **仅当 `risk_level=='high'`** 才 high→medium | regex + inline |
| `finding_postprocess.py` | B（severity） | L481-L482 | `_recover_needs_plan_from_reasoning`：**仅当 `risk_level=='low'`** 才 low→medium（真实代码方向为 floor 抬升） | inline |
| `finding_postprocess.py` | C（confidence） | L483-L485 | `_recover_needs_plan_from_reasoning`：`confidence_score < 0.45 → 0.45`（真实字段名 `confidence_score`，非 `confidence`） | inline |
| `finding_postprocess.py` | D | L570-L605 | `_validate_structured_trigger`：no_target_meds / empty_title / empty_dedupe_key → DROP | inline |
| `assess_findings_with_llm.py` | A（整段临床启发式） | L638-L788（`_assess_locally`） | 过敏/出血/PCSK9/PPI 等 skill-specific clinical heuristics | **不抽离，保留原地** |
| `assess_findings_with_llm.py` | B | L820-L830（`_merge_assessment`） | local high-risk 不被 llm 降级 + 风险聚合取最大 | inline |
| `assess_findings_with_llm.py` | A | L869-L877 | finding_type==`insufficient_info` 跳过 + `_source_unit` 跳过（**两个独立 if 分支**） | inline |
| `retrieve_evidence.py` | A | L601-L610 | `retrieval_path == 'blocked'` → flags.blocked | inline（**本任务单不抽**） |
| `retrieve_evidence.py` | A | L612-L629 | KB 预检失败 + strict_mode → flags.blocked | 调 `check_kb_readiness`（**本任务单不抽**） |
| `retrieve_evidence.py` | A | L724-L732 | `finding_type in ('insufficient_info', 'insufficient')` 跳过证据检索 —— **注意与 `assess_findings` 的 skip 语义不同**（后者用 `insufficient_info` + `_source_unit`；两者**不可合并**） | inline（**本任务单不抽**，codex 审核后收敛） |
| `retrieve_evidence.py` | D | L325-L370 | `_ensure_source_coverage` 运行时召回控制 | **不抽离，保留原地**（见迁移稿 §2.9） |
| `retrieve_evidence.py` | D | L1062-L1086 | kb_scope > 0 但 kb_hits == 0 → warning | inline（**本任务单不抽**） |

**ER-34 重要事实**：四个活跃节点里**均未出现** `ER-34` / `er_34` / `document_subtype == 'pathology_report'` 的 hard gate。ER-34 在本阶段属于**新增 gate**（见 P1-A1.g），不是抽离。

**跨文件 import 事实**（本阶段保留，不清理）：
- `bind_evidence.py:7` 已 `from app.graph.nodes.finding_postprocess import _apply_insufficient_template`
- `finding_postprocess.py:518` 已 `from app.graph.evidence_utils import has_valid_case_and_kb`（本地 import，在 `_correct_label_mismatch` 内）
- `retrieve_evidence.py` 已 import `normalize_rule_ref` from `document_rule_citation_service`

---

## 3. Flag 清单

**本任务单不新增 flag**。既有 flag `CHART_QC_RULE_GATE_V2`（P0-1.b 已落地，默认 `false`）在 P1-A1 阶段的语义如下：

| Flag | P1-A1 阶段语义 |
|---|---|
| `CHART_QC_RULE_GATE_V2` | **占位契约**。P1-A1 交付时无论 `true` / `false`，5 种子 fixture A/B diff 应恒为 0——因为 `qc_verifier/rule_gate.py` 内部两路等价（同一份 legacy 语义）。flag 的实际分流意义留给 P1-A2（§5.1 8 步重写）。**P1-A1 阶段不得利用该 flag 在 util 内引入任何新语义分支**。 |

---

## 4. 子任务（P1-A1.a ~ P1-A1.h）

## P1-A1.a

| 字段 | 内容 |
|---|---|
| task_id | `P1-A1.a` |
| 任务名称 | `qc_verifier` 包骨架 + `RuleGateVerdict` dataclass |
| 背景 | 迁移稿步骤 3 的产物是新包 `qc_verifier/`。先把骨架和共用 dataclass 落地，后续子任务所有 util 共用同一 verdict 表达。 |
| 对应迁移稿/设计稿章节 | 迁移稿 §2.7 + §4 步骤 3；foundation §11.2；formal-vs-content §5.3 |
| flag 控制 | `N/A`（`CHART_QC_RULE_GATE_V2` 的行为由 P1-A1.b/d/f 落地时共同定义，本任务仅建骨架） |
| 依赖 | 无（P0 已 merge 即可开工） |
| 涉及文件 | 无 |
| 参考文档 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/tasks/chart-qc-v2-legacy-code-migration-2026-04-22.md`<br>`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/tasks/formal-vs-content-qc-execution-2026-04-22.md` |
| 需要新增的文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/qc_verifier/__init__.py`<br>`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/qc_verifier/_actions.py`（v10 补列；`RuleGateVerdict.action` 合法值唯一常量源）<br>`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/qc_verifier/rule_gate.py`<br>`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/qc_verifier/er34_gate.py`<br>`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/tests/unit/test_qc_verifier_skeleton.py` |
| 具体改动 | - 新建 `qc_verifier/__init__.py`（空文件或仅 re-export）。<br>- 新建 `qc_verifier/_actions.py`：把所有 `RuleGateVerdict.action` 合法值定义为模块级常量字符串（**discriminator 模式**，取代 opaque mutations dict）。P1-A1 阶段枚举：<br>&nbsp;&nbsp;- `PASS_THROUGH`（`'pass_through'`）—— util 不干预，调用方延用原 finding<br>&nbsp;&nbsp;- `SKIP_BINDING`（`'skip_binding'`）—— `continue` 当前循环<br>&nbsp;&nbsp;- `ANNOTATE_HAS_EVIDENCE_SPANS`（`'annotate_has_evidence_spans'`）—— 续写 `reasoning_path`，不改 finding_type<br>&nbsp;&nbsp;- `APPLY_INSUFFICIENT_TEMPLATE`（`'apply_insufficient_template'`）—— 调用方调 `_apply_insufficient_template(finding, reason, cause=cause)`<br>&nbsp;&nbsp;- `HARD_BLOCK`（`'hard_block'`）—— 调用方执行 `finding["blocked"]=True` + `flags["blocked"]=True`（**不写 status 字段**；与真实代码一致）<br>&nbsp;&nbsp;- `HARD_BLOCK_WITH_WARNING`（`'hard_block_with_warning'`）—— 同上 + append warning<br>&nbsp;&nbsp;- `SOFT_DEGRADE_NO_KB`（`'soft_degrade_no_kb'`）—— 续写 `reasoning_path` + 仅当 `finding_type in ('reasonable','ok')` 才改 `'insufficient'` + `risk_level = finding.get('risk_level') or 'medium'`<br>&nbsp;&nbsp;- `SOFT_DEGRADE_SOURCE_SINGLE`（`'soft_degrade_source_single'`）—— 续写 `reasoning_path` + 仅当 `finding_type in ('reasonable','ok')` 才改 `'insufficient'` + 仅当 `risk_level=='low'` 才改 `'medium'`<br>&nbsp;&nbsp;- `UPGRADE_TO_ISSUE` / `DOWNGRADE_TO_NEEDS_PLAN` / `SANITIZE_WORDING`（给 P1-A1.d/e 用）<br>&nbsp;&nbsp;- `SET_RISK_LEVEL`（`'set_risk_level'`，给 P1-A1.d/e 用；覆盖既往 v4 的 `CLAMP_RISK` —— clamp 语义无法表达 `low→medium` 和 `high→medium` 两个方向，统一改用"util 内判定 + 调用方无条件覆盖"）<br>&nbsp;&nbsp;- `CLAMP_CONFIDENCE_FLOOR`（给 P1-A1.d/e 用）<br>&nbsp;&nbsp;- `SUPPRESS`（`'suppress'`，给 P1-A1.g ER-34 不适用时用；调用方 hook 接入后执行 `finding["suppressed_reason"] = verdict.suppressed_reason` + 按后续 verifier 口径写 na/suppressed；P1-A1 阶段 hook 未挂，仅单测消费）<br>&nbsp;&nbsp;- `TAG_INSUFFICIENT_INDICATOR`（`'tag_insufficient_indicator'`，给 P1-A1.d/e 用；调用方执行 `finding["_insufficient_indicator"] = True`——真实代码 `finding_postprocess.py:L510-L511`，仅 tag，不改 finding_type/risk/confidence）<br>- 在 `qc_verifier/rule_gate.py` 新建 `@dataclass RuleGateVerdict`：<br>&nbsp;&nbsp;- `action: str`（判别式，值必须是 `_actions` 里的某一常量；默认 `PASS_THROUGH`）<br>&nbsp;&nbsp;- `cause: Optional[str]`（用于 `APPLY_INSUFFICIENT_TEMPLATE` 的 `cause` 参数等）<br>&nbsp;&nbsp;- `reason: Optional[str]`（用于 `APPLY_INSUFFICIENT_TEMPLATE` 的 `reason` 参数）<br>&nbsp;&nbsp;- `reasoning_path: Optional[str]`（annotate / soft_degrade 类 action 的续写全文，调用方写入 `finding["reasoning_path"]`）<br>&nbsp;&nbsp;- `warning: Optional[dict]`（`HARD_BLOCK_WITH_WARNING` 时的 warning payload）<br>&nbsp;&nbsp;- `target_risk_level: Optional[str]`（`SET_RISK_LEVEL` / `DOWNGRADE_*` 用；取值 `'low' / 'medium' / 'high'`；调用方**无条件**写入 `finding["risk_level"]`，判定条件在 util 内完成）<br>&nbsp;&nbsp;- `confidence_floor: Optional[float]`（`CLAMP_CONFIDENCE_FLOOR` 用；调用方**无条件**写入 `finding["confidence_score"]`——注意真实字段名是 `confidence_score`，不是 `confidence`；见 `finding_postprocess.py:484-485`）<br>&nbsp;&nbsp;- `target_finding_type: Optional[str]`（`UPGRADE_TO_ISSUE` 等用）<br>&nbsp;&nbsp;- `reclassified_from: Optional[str]`（给 P1-A1.d/e 用；只有真实语义需要保留来源标签的升级/降级分支才填写，例如 `needs_plan -> issue` 与 `issue -> needs_plan` 的后半段语义降级；**不得**把前半段纯 label rewrite 误写成 `_reclassified_from='issue'`）<br>&nbsp;&nbsp;- `suppressed_reason: Optional[str]`（给 er34_gate 用）<br>&nbsp;&nbsp;- **不引入** `mutations: dict` 这类 opaque 字段；所有副作用经 `action` + 命名字段精确传达。<br>- 在 `rule_gate.py` 占位**六个** util 签名（v9 从"五个"扩到六个：`check_rule_applicability` 拆出 `check_info_check_policy` 独立承接 info_check hard gate；先留 `raise NotImplementedError`）。**其中 5 个 `finding_postprocess` / `assess` 场景 util 只接受 finding-local 数据**；`check_evidence_integrity` 是 `bind_evidence_node` 的显式例外，可接收调用方已预计算的节点上下文参数（见 §0 硬规则 8）：<br>&nbsp;&nbsp;- `check_evidence_integrity(finding: dict, evidence_spans: list, evidence: list, runtime_options: dict, *, kb_scope: str, kb_candidate_count: int, kb_available_doc_count: int, kb_selected_doc_count: int, has_kb_evidence: bool) -> RuleGateVerdict`（调用方传入已预计算的 KB 特征，util 内不再重算——避免 util 依赖 evidence_item 的 schema）<br>&nbsp;&nbsp;- `check_rule_applicability(finding: dict) -> RuleGateVerdict`（**v9 缩 scope**：只覆盖 `_correct_label_mismatch` 内部 A 类 guard，即 L498-L506 / L509-L511 / L515-L524 / L527-L531 / L534-L539；**不再**覆盖 L346-L353 info_check hard gate——后者拆到 `check_info_check_policy`）<br>&nbsp;&nbsp;- `check_info_check_policy(finding: dict) -> RuleGateVerdict`（**v9 新增**；只覆盖 `postprocess_findings` Step 6 的 L346-L353 info_check hard gate；独立 util 确保真实执行顺序"先 `_correct_label_mismatch`、再 info_check"不被合并 util 打乱）<br>&nbsp;&nbsp;- `clamp_severity_confidence(finding: dict, *, on_recovery: str) -> RuleGateVerdict`<br>&nbsp;&nbsp;- `is_finding_skippable_for_llm_assess(finding: dict) -> bool`<br>&nbsp;&nbsp;- `merge_risk(current: str, local: str, llm: str, *, local_high_preserves_unreasonable: bool = True) -> str`<br>- 内部命名与 `formal-vs-content-qc-execution §5.3` 私有步骤名（`_quote_exact_match / _resolve_page_offset / _rule_applicability / _hard_gate / _negative_signal / _confidence_bucket / _dedup`）保持兼容以便 P1-A2 整合。<br>- 在 `qc_verifier/er34_gate.py` 占位 `check_er34_hard_gate(finding: dict, document_subtype: Optional[str]) -> RuleGateVerdict` 签名（`NotImplementedError`）。<br>- **依赖方向**：`qc_verifier/` 包内**不得** `from app.graph.nodes.*` import 任何符号（见 §0 硬规则 9）。<br>- 新增 `test_qc_verifier_skeleton.py`：断言 `RuleGateVerdict` 字段完整；断言 `_actions` 模块导出完整 action 常量集；断言 import `qc_verifier.rule_gate` 和 `qc_verifier.er34_gate` 不抛异常；断言占位函数存在但调用抛 `NotImplementedError`；断言 `qc_verifier/**` 源文件内不含 `from app.graph.nodes` 子串（grep-style 自检）。 |
| 不允许改动的范围 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/graph/nodes/*.py`（所有活跃节点本 commit 零 diff） |
| v14 覆盖说明 | 本任务上方如仍出现"六个 util"或"`check_rule_applicability` 覆盖 L498-L511"的旧口径，一律以 v14 为准：`rule_gate.py` 实际交付 **7 个 util**，新增 `check_label_rewrite_policy(finding) -> RuleGateVerdict`；`check_label_rewrite_policy` 只覆盖 `_correct_label_mismatch` 前半段 L498-L506 + L509-L511，`check_rule_applicability` 只覆盖后半段 L515-L539。 |
| 验收标准 | - 所有新模块可被 import，无语法错误。<br>- `RuleGateVerdict` 字段命名与**本节"具体改动"字段表**一致（权威字段清单：`action` / `cause` / `reason` / `reasoning_path` / `warning` / `target_risk_level` / `confidence_floor` / `target_finding_type` / `reclassified_from` / `suppressed_reason`；v11 修正：v7-v10 误引为"§3"，但 §3 是 flag 清单，不是 dataclass 契约源）。<br>- 占位函数签名确定不会在后续子任务里被破坏（参数名写死）。<br>- `test_qc_verifier_skeleton.py` 通过。 |
| 测试方式 | `cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend && source .venv/bin/activate && PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.unit.test_qc_verifier_skeleton -v` |
| 回滚方式 | `git revert <commit>` |

## P1-A1.b

| 字段 | 内容 |
|---|---|
| task_id | `P1-A1.b` |
| 任务名称 | `rule_gate.check_evidence_integrity` 实装（1:1 移植 bind_evidence D 类） |
| 背景 | `bind_evidence.py:L50-L135` 是整条 QC 链路里 D 类 guard 最密集的片段。先实装 util 再接线，保证移植过程 bit-equal。 |
| 对应迁移稿/设计稿章节 | 迁移稿 §2.7；§4 步骤 3 (b) |
| flag 控制 | `CHART_QC_RULE_GATE_V2`（本 util 内不消费此 flag；P1-A1 阶段两路等价） |
| 依赖 | `P1-A1.a` |
| 涉及文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/qc_verifier/rule_gate.py` |
| 参考文档 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/graph/nodes/bind_evidence.py`（仅读，**不改**；改动留给 P1-A1.c） |
| 需要新增的文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/tests/unit/test_qc_verifier_evidence_integrity.py` |
| 具体改动 | - 实装 `check_evidence_integrity(finding, evidence_spans, evidence, runtime_options, *, kb_scope, kb_candidate_count, kb_available_doc_count, kb_selected_doc_count, has_kb_evidence) -> RuleGateVerdict`。<br>- 把 `bind_evidence.py:L50-L134` 的 **8 个真实 branch**（§2 表格 D 类 8 条）**按原顺序、原条件、原副作用**映射为 `RuleGateVerdict.action` 值，**不改语义**。映射表（**严格对齐真实副作用**）：<br>&nbsp;&nbsp;- L50-L51 `finding_type == "insufficient_info"` → `action=SKIP_BINDING`<br>&nbsp;&nbsp;- L54-L56 `_source_unit` → `action=SKIP_BINDING`<br>&nbsp;&nbsp;- L58-L72 无 evidence + 有 evidence_spans → `action=ANNOTATE_HAS_EVIDENCE_SPANS, reasoning_path='<续写后的整段文本>'`（util 内构造完整 `reasoning_path` 续写结果；调用方直接赋值 `finding["reasoning_path"] = verdict.reasoning_path`）<br>&nbsp;&nbsp;- L73-L81 无 evidence + 无 evidence_spans → `action=APPLY_INSUFFICIENT_TEMPLATE, reason='无可验证证据（检索与病历均未命中）', cause='evidence_missing', warning={'node':'bind_evidence','message':'finding <id> has no evidence_spans and no evidence_links — degraded to insufficient'}`<br>&nbsp;&nbsp;- L99-L106 hard block（strict_mode + kb_scope empty）→ `action=HARD_BLOCK`（调用方执行 `finding["blocked"]=True` + `flags["blocked"]=True`；**不**写 `status` / `blocked_reason` 字段）<br>&nbsp;&nbsp;- L107-L117 soft degrade（kb_scope empty）→ `action=SOFT_DEGRADE_NO_KB, reasoning_path='<续写整段>'`（调用方按 §2 L107-L117 条件式 apply `finding_type='insufficient'` 和 `risk_level=...`）<br>&nbsp;&nbsp;- L118-L125 hard block with warning（kb_scope 有值但无合规 hit）→ `action=HARD_BLOCK_WITH_WARNING, warning={'node':'bind_evidence','message':'finding <id> missing kb evidence'}`<br>&nbsp;&nbsp;- L127-L134 source-single → `action=SOFT_DEGRADE_SOURCE_SINGLE, reasoning_path='<续写整段>'`（调用方按 L127-L134 条件式 apply `finding_type` 和 `risk_level`）<br>- **依赖方向严格单向**（§0 硬规则 9）：util 本身**不 import** `finding_postprocess._apply_insufficient_template`，也不 import 任何 `app.graph.nodes.*` 符号。`APPLY_INSUFFICIENT_TEMPLATE` 的执行由调用方（P1-A1.c 的 bind_evidence_node）做，util 只返回 `action + reason + cause + warning`。<br>- util **禁止**引入新的判定条件或调整阈值——只做判定抽离。<br>- 新单测 `test_qc_verifier_evidence_integrity.py` 覆盖 8 类路径：<br>&nbsp;&nbsp;- 每条至少 1 个 positive + 1 个 negative 断言。<br>&nbsp;&nbsp;- 断言 verdict 字段逐一匹配（`action` / `cause` / `reason` / `reasoning_path` / `warning`）。<br>&nbsp;&nbsp;- **`APPLY_INSUFFICIENT_TEMPLATE` 那条**额外断言：`verdict.action == 'apply_insufficient_template'`、`verdict.cause == 'evidence_missing'`、`verdict.reason == '无可验证证据（检索与病历均未命中）'`。**不得**断言 `finding_type == '...'`——finding_type 的变化由调用方 apply 时执行 `_apply_insufficient_template(finding, ...)` 产生，不在 util 输出内。 |
| 不允许改动的范围 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/graph/nodes/bind_evidence.py`（本 commit 零 diff；接线留给 P1-A1.c） |
| 验收标准 | - `check_evidence_integrity` 的 **8 类路径**单测全绿（v6 把 §2 guard 清单从 5 行扩到 8 行真实 branch 后，本节验收 v11 同步）。<br>- `git diff` 只影响 `rule_gate.py` + 新测试文件，**不**影响 `bind_evidence.py`。<br>- 覆盖率 100%（**8 分支 × 2 断言 ≥ 16 个断言**）；8 分支分别对应 §2 表格里 `bind_evidence.py` 的 8 个 D 类行（L50-L51 / L54-L56 / L58-L72 / L73-L81 / L99-L106 / L107-L117 / L118-L125 / L127-L134）。 |
| 测试方式 | `cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend && source .venv/bin/activate && PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.unit.test_qc_verifier_evidence_integrity -v` |
| 回滚方式 | `git revert <commit>` |

## P1-A1.c

| 字段 | 内容 |
|---|---|
| task_id | `P1-A1.c` |
| 任务名称 | `bind_evidence_node` 接线 `check_evidence_integrity`（内联删除） |
| 背景 | util 已就绪，把 `bind_evidence.py:L50-L135` 的内联判定替换成 util 调用，实现迁移稿 §8 步骤 3 验收"活跃节点 guard 类内联代码行数显著下降（git diff 可见）"。 |
| 对应迁移稿/设计稿章节 | 迁移稿 §2.7；§4 步骤 3 (c) |
| flag 控制 | `CHART_QC_RULE_GATE_V2`（本 commit 不引入 flag 分支；util 内两路等价） |
| 依赖 | `P1-A1.b` |
| 涉及文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/graph/nodes/bind_evidence.py` |
| 参考文档 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/qc_verifier/rule_gate.py` |
| 需要新增的文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/tests/unit/test_bind_evidence_after_extraction.py` |
| 具体改动 | - `bind_evidence_node`：先把预计算做好（`has_kb_evidence` / `trace_item` / `kb_scope` / `kb_candidate_count` / `kb_available_doc_count` / `kb_selected_doc_count`），然后**一次调用** `verdict = check_evidence_integrity(finding, evidence_spans, evidence, runtime_options, kb_scope=..., kb_candidate_count=..., kb_available_doc_count=..., kb_selected_doc_count=..., has_kb_evidence=...)`；接着按 `verdict.action` 做 **discriminator 分发**，**严格复刻原始副作用**。<br>- **副作用分发（精确到原代码行为）**：<br>&nbsp;&nbsp;- `PASS_THROUGH` → 不改 finding，继续正常路径（不 continue）<br>&nbsp;&nbsp;- `SKIP_BINDING` → `continue`<br>&nbsp;&nbsp;- `ANNOTATE_HAS_EVIDENCE_SPANS` → `finding["reasoning_path"] = verdict.reasoning_path`；`continue`<br>&nbsp;&nbsp;- `APPLY_INSUFFICIENT_TEMPLATE` → 调已 import 的 `_apply_insufficient_template(finding, verdict.reason, cause=verdict.cause)` + `state.setdefault("warnings", []).append(verdict.warning)`；`continue`<br>&nbsp;&nbsp;- `HARD_BLOCK` → **`finding["blocked"] = True`** + **`flags["blocked"] = True`**（**绝对不**写 `finding["status"]` 或 `finding["blocked_reason"]`——真实代码没有这些字段，改写会破坏现有 finalize / review_service 的 blocked 识别链）；`continue`<br>&nbsp;&nbsp;- `HARD_BLOCK_WITH_WARNING` → 同 `HARD_BLOCK` + `state.setdefault("warnings", []).append(verdict.warning)`；`continue`<br>&nbsp;&nbsp;- `SOFT_DEGRADE_NO_KB` → `finding["reasoning_path"] = verdict.reasoning_path` + **条件式** `if finding.get("finding_type") in ("reasonable", "ok"): finding["finding_type"] = "insufficient"` + `finding["risk_level"] = finding.get("risk_level") or "medium"`；`continue`<br>&nbsp;&nbsp;- `SOFT_DEGRADE_SOURCE_SINGLE` → `finding["reasoning_path"] = verdict.reasoning_path` + **条件式** `if finding.get("finding_type") in ("reasonable", "ok"): finding["finding_type"] = "insufficient"` + **条件式** `if str(finding.get("risk_level") or "").lower() == "low": finding["risk_level"] = "medium"`；`continue`<br>- 禁止在 `bind_evidence_node` 内保留任何 L50-L134 原始判定条件的"影子副本"；git diff 中必须看到大段删除。<br>- 保留的部分：`_doc_title_key` helper（L12-L19）+ L22-L48 的节点入口与 DomainProfile 装载 + L42-L48 `_cross_domain` 过滤 + `from app.graph.nodes.finding_postprocess import _apply_insufficient_template` 这条 import（**保留**，给 `APPLY_INSUFFICIENT_TEMPLATE` 分发使用）。<br>- 新测试 `test_bind_evidence_after_extraction.py`：构造 8 个输入（对应 8 种 action 分支），对比 `bind_evidence_node` 的 `finding` / `state['flags']` / `state['warnings']` 输出在抽离前后 bit-equal（推荐做法：在 `main` 分支先跑一遍 `bind_evidence_node` 产生 snapshot；P1-A1.c commit 跑后对比 snapshot）。<br>- **关键断言**（codex 二审发现的口径问题）：<br>&nbsp;&nbsp;- `HARD_BLOCK` / `HARD_BLOCK_WITH_WARNING` 分支：断言 `finding["blocked"] == True` + `state["flags"]["blocked"] == True`；**显式断言** `"status" not in finding` 或 `finding.get("status")` 未被改动（保证没把真实字段名写错）。<br>&nbsp;&nbsp;- `APPLY_INSUFFICIENT_TEMPLATE` 分支：apply 之后断言 `finding["finding_type"] == "insufficient"`（**注意**：真实 `_apply_insufficient_template:L231` 把 `finding_type` 设为 `"insufficient"`，**不是** `"insufficient_info"`；断言值必须是 `"insufficient"`）；同时断言 `finding["insufficient_cause"] == "evidence_missing"`（helper 在 L248 写入此字段）。<br>- 原有 `test_bind_evidence*` 测试（如存在）继续通过。 |
| 不允许改动的范围 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/qc_verifier/rule_gate.py`（本 commit 零 diff） |
| 验收标准 | - `bind_evidence.py` 的 `bind_evidence_node` 函数体行数**显著下降**（git diff 中 `-` 行数 >= 60）。<br>- 所有 existing `test_bind_evidence*` 单测通过。<br>- `test_bind_evidence_after_extraction.py` 通过（含 8 个 action 分支）。<br>- grep 确认 `bind_evidence.py` 中**不再**出现 `kb_scope in` / `kb_selected_doc_count < 2` / `strict_mode` 等 util 已接管的**判定条件**表达。<br>- grep 确认 `bind_evidence.py` 中**仍然**存在 `finding["blocked"] = True` + `flags["blocked"] = True`（副作用保留在调用方）；**不得**出现 `finding["status"] = "blocked"` 或 `finding["blocked_reason"]` 这类与真实代码不符的新字段。<br>- grep 确认断言里使用的是 `finding_type == "insufficient"`（非 `"insufficient_info"`）—— 匹配 `_apply_insufficient_template` 真实行为。 |
| 测试方式 | `cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend && source .venv/bin/activate && PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.unit.test_bind_evidence_after_extraction backend.tests.unit.test_qc_verifier_evidence_integrity -v` |
| 回滚方式 | `git revert <commit>` |

## P1-A1.d

| 字段 | 内容 |
|---|---|
| task_id | `P1-A1.d` |
| 任务名称 | `rule_gate.check_label_rewrite_policy` + `check_rule_applicability` + `clamp_severity_confidence` 实装（1:1 移植 finding_postprocess A/B/C 类） |
| 背景 | `finding_postprocess.py` 汇集 A 类 label 一致性门、B 类 severity 降级、C 类 confidence floor 三类 guard，且相互纠缠。实装三个 util 承接：`check_label_rewrite_policy` 只管 `_correct_label_mismatch` 前半段 label rewrite/tag，`check_rule_applicability` 只管后半段 semantic gate，避免同一 util 多次调用时前后段来回改写；**不改判定顺序和阈值**。 |
| 对应迁移稿/设计稿章节 | 迁移稿 §2.7；§4 步骤 3 (b) |
| flag 控制 | `CHART_QC_RULE_GATE_V2`（util 内不消费） |
| 依赖 | `P1-A1.a` |
| 涉及文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/qc_verifier/rule_gate.py` |
| 参考文档 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/graph/nodes/finding_postprocess.py`（仅读；改动留 P1-A1.e） |
| 需要新增的文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/tests/unit/test_qc_verifier_applicability.py`<br>`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/tests/unit/test_qc_verifier_severity_confidence.py`<br>`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/tests/unit/test_qc_verifier_info_check_policy.py`（v9 新增） |
| 具体改动 | - 实装 `check_rule_applicability(finding: dict) -> RuleGateVerdict`（**只吃 finding-local 数据**，见 §0 硬规则 8；**返回严格 action-based**，字段集与 P1-A1.a 的 dataclass 一致，**禁止**返回 `status` / `mutations` 等旧字段；**v9 缩 scope**：只覆盖 `_correct_label_mismatch` 内 A 类；L346-L353 info_check hard gate 拆到下方 `check_info_check_policy` util）：<br>&nbsp;&nbsp;- 覆盖 L498-L503（`_correct_label_mismatch` 前半段①：`ft=='issue'` + `not _NON_COMPLIANT_INDICATORS.search(combined_text)` + `_COMPLIANT_KEYWORDS.search(combined_text)`）→ util 内构造 `combined_text = f"{reasoning} {recommendation} {conclusion}"`（real code L493）、判定命中后再查 `finding.get("risk_level") == "high"`：<br>&nbsp;&nbsp;&nbsp;&nbsp;- 命中 risk 条件 → `action=DOWNGRADE_TO_NEEDS_PLAN`、`target_finding_type='needs_plan'`、`target_risk_level='medium'`、`cause='issue_compliant_semantics'`、`reclassified_from=None`<br>&nbsp;&nbsp;&nbsp;&nbsp;- 未命中 risk 条件 → `action=DOWNGRADE_TO_NEEDS_PLAN`、`target_finding_type='needs_plan'`、`target_risk_level=None`、`cause='issue_compliant_semantics'`、`reclassified_from=None`<br>&nbsp;&nbsp;- 覆盖 L504-L506（`_correct_label_mismatch` 前半段②，**elif 分支**：`ft=='issue'` + 前半段①**未**命中 + `_NEEDS_PLAN_KEYWORDS.search(combined_text)`）→ `action=DOWNGRADE_TO_NEEDS_PLAN`、`target_finding_type='needs_plan'`、`target_risk_level=None`（**真实代码此分支不动 risk**）、`cause='issue_needs_plan_semantics'`、`reclassified_from=None`。**注**：util 的判定顺序必须**严格对齐真实代码** —— 先判 L498-L503 的 `_COMPLIANT_KEYWORDS` 条件（含 `_NON_COMPLIANT_INDICATORS` 的否定），**仅在 L498-L503 未命中**时才进入 L504-L506 的 `_NEEDS_PLAN_KEYWORDS` 分支。util 不得把两条改成独立 if（会造成两条同时触发并多写入 `target_risk_level`，行为漂移）。<br>&nbsp;&nbsp;- 覆盖 L509-L511（`_correct_label_mismatch` 中段：`ft=='needs_plan'` + `_INSUFFICIENT_INDICATORS.search(combined_text)`）→ `action=TAG_INSUFFICIENT_INDICATOR`（仅 tag，`target_finding_type` / `target_risk_level` / `confidence_floor` / `reclassified_from` 全 `None`）。调用方对应 apply 是 `finding["_insufficient_indicator"] = True`。<br>&nbsp;&nbsp;- 覆盖 L515-L524（needs_plan + strong_issue_semantics + dual-source → upgrade 到 issue 或 sanitize wording）→ 两条分支两种 action：<br>&nbsp;&nbsp;&nbsp;&nbsp;- dual-source 成立 → `action=UPGRADE_TO_ISSUE`、`target_finding_type='issue'`、`reclassified_from='needs_plan'`<br>&nbsp;&nbsp;&nbsp;&nbsp;- dual-source 不成立 → `action=SANITIZE_WORDING`（真实代码此处只改 wording 不改 type；**util 不构造任何 payload**——调用方 apply 时直接调 `_sanitize_strong_issue_wording(finding)`，见 P1-A1.e 映射表；**不得**扩 `RuleGateVerdict` 加 `wording_payload` 等字段，v7-v10 残留的"可扩命名字段"口径在 v11 删除）<br>&nbsp;&nbsp;- 覆盖 L527-L531（issue + insufficient_semantics → downgrade to needs_plan；**仅当当前 `risk_level == 'high'`** 才 high→medium，否则不动 risk）→ util 内检测 `finding.get('risk_level') == 'high'`：<br>&nbsp;&nbsp;&nbsp;&nbsp;- 命中 → `action=DOWNGRADE_TO_NEEDS_PLAN`、`target_finding_type='needs_plan'`、`target_risk_level='medium'`、`cause='issue_insufficient_semantics'`、`reclassified_from='issue'`<br>&nbsp;&nbsp;&nbsp;&nbsp;- 未命中 → `action=DOWNGRADE_TO_NEEDS_PLAN`、`target_finding_type='needs_plan'`、`target_risk_level=None`、`cause='issue_insufficient_semantics'`、`reclassified_from='issue'`<br>&nbsp;&nbsp;- 覆盖 L534-L539（issue + negation 且无强风险关键词 → downgrade；**仅当当前 `risk_level == 'high'`** 才 high→medium）→ 同上模式，`cause='issue_negation_without_strong_risk'`、`reclassified_from='issue'`（保留 `_NEGATION_IN_ISSUE` / `_STRONG_RISK_KEYWORDS` regex 判定在 util 内执行）。<br>&nbsp;&nbsp;- `has_valid_case_and_kb` 本身只吃 `finding` 参数（见 `finding_postprocess.py:519`），所以 util 直接 `from app.graph.evidence_utils import has_valid_case_and_kb`（`evidence_utils` 模块 **不属于** `app.graph.nodes.*`，与 §0 硬规则 9 不冲突；开工前工程师须 grep 确认 `app.graph.evidence_utils` 不反向 import `qc_verifier.*`）。<br>&nbsp;&nbsp;- regex 常量**一并迁移**到 `qc_verifier/rule_gate.py`（或统一到 `qc_verifier/_regex.py`，由本任务决定但必须在 `qc_verifier/` 包内）：`_NEGATION_IN_ISSUE`（`finding_postprocess.py:L42`）/ `_STRONG_RISK_KEYWORDS`（L55）/ `_COMPLIANT_KEYWORDS`（L13）/ `_NEEDS_PLAN_KEYWORDS`（L75）/ `_NON_COMPLIANT_INDICATORS`（真实位置由工程师开工时 grep 确认，**本任务单核对记录为 `finding_postprocess.py` 顶部 regex 块内**，具体行号待实装时填入 commit message）/ `_INSUFFICIENT_INDICATORS`（L24）/ `_INSUFFICIENT_IN_ISSUE`（L36）/ `_STRONG_ISSUE_IN_NEEDS_PLAN`（L30）。<br>&nbsp;&nbsp;- 非命中上述任何 branch 时 → `action=PASS_THROUGH`。<br>- 实装 `check_info_check_policy(finding: dict) -> RuleGateVerdict`（**v9 新增**；**只吃 finding-local 数据**；**严格 action-based**；**独立 util**，不与 `check_rule_applicability` 合并——真实代码里 info_check hard gate 在 `postprocess_findings` Step 6 执行，晚于 Step 5 `_correct_label_mismatch`；合并会让 info_check 副作用被提前触发，打乱真实顺序）：<br>&nbsp;&nbsp;- 覆盖 `finding_postprocess.py:L346-L353`（真实 Step 6 代码：<br>&nbsp;&nbsp;&nbsp;&nbsp;`if rule_type == "info_check":`<br>&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;`if finding["finding_type"] == "issue": finding["finding_type"] = "insufficient"`<br>&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;`if finding["finding_type"] == "insufficient": _apply_insufficient_template(finding, "信息核查项不产出问题判定", cause="policy_blocked")`<br>&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;`if finding.get("risk_level") == "high": finding["risk_level"] = "medium"`<br>&nbsp;&nbsp;&nbsp;&nbsp;）→ util 内按真实代码 L346-L353 的**嵌套 if 顺序**返回 verdict（**v12 收敛：只保留下方 4 分支精确判定；v9-v11 草稿里的"任意原 finding_type → 统一 APPLY"旧口径废弃——与真实代码 L349 的 `if finding_type == 'insufficient'` 外层条件不符**）：<br>&nbsp;&nbsp;&nbsp;&nbsp;- `rule_type != 'info_check'` → `action=PASS_THROUGH`（非 info_check 不干预）<br>&nbsp;&nbsp;&nbsp;&nbsp;- `rule_type == 'info_check'` + `finding_type in ('issue', 'insufficient')` → `action=APPLY_INSUFFICIENT_TEMPLATE`、`reason='信息核查项不产出问题判定'`、`cause='policy_blocked'`、`target_risk_level = 'medium' if finding.get('risk_level') == 'high' else None`。**注**：真实代码 L347-L348 的 `if finding_type == 'issue': finding_type = 'insufficient'` 相当于预置把 issue 归一为 insufficient，然后 L349-L350 统一调 `_apply_insufficient_template`（该 helper 自身会写 `finding_type = 'insufficient'`，见 `finding_postprocess.py:L231`），效果等价于"issue/insufficient 都走 template"——util 合并表达无语义漂移。<br>&nbsp;&nbsp;&nbsp;&nbsp;- `rule_type == 'info_check'` + `finding_type not in ('issue', 'insufficient')`（如 `needs_plan` / `ok` / `reasonable`）+ `risk_level == 'high'` → `action=SET_RISK_LEVEL`、`target_risk_level='medium'`（只动 risk，**不**调 `_apply_insufficient_template`；对应真实代码 L349 的 `if finding_type == 'insufficient'` 条件未命中 → 跳过 template，但 L351 `if risk_level == 'high'` 仍执行）<br>&nbsp;&nbsp;&nbsp;&nbsp;- `rule_type == 'info_check'` + 其他（如 `needs_plan` / `ok` / `reasonable` + 非 high risk）→ `action=PASS_THROUGH`（真实代码两个 inner if 都未命中，finding 不变）<br>- 实装 `clamp_severity_confidence(finding: dict, *, on_recovery: str) -> RuleGateVerdict`（**只吃 finding-local 数据**；**严格 action-based**；**util 内完成全部判定**，调用方仅无条件写入）：<br>&nbsp;&nbsp;- 覆盖 L481-L482（`_recover_needs_plan_from_reasoning`：**仅当**当前 `risk_level == 'low'` 才 low→medium）→ util 先检测 `str(finding.get('risk_level') or '').lower() == 'low'`：<br>&nbsp;&nbsp;&nbsp;&nbsp;- 命中 → `action=SET_RISK_LEVEL`、`target_risk_level='medium'`<br>&nbsp;&nbsp;&nbsp;&nbsp;- 未命中 → `action=PASS_THROUGH`<br>&nbsp;&nbsp;- 覆盖 L502-L503 / L530-L531 / L538-L539（`_correct_label_mismatch` 三处：**仅当** `risk_level == 'high'` 才 high→medium）→ util 先检测 `finding.get('risk_level') == 'high'`：<br>&nbsp;&nbsp;&nbsp;&nbsp;- 命中 → `action=SET_RISK_LEVEL`、`target_risk_level='medium'`<br>&nbsp;&nbsp;&nbsp;&nbsp;- 未命中 → `action=PASS_THROUGH`<br>&nbsp;&nbsp;- 覆盖 L483-L485（`_recover_needs_plan_from_reasoning` 的 confidence floor：真实代码 `confidence = float(finding.get("confidence_score") or 0.0); if confidence < 0.45: finding["confidence_score"] = 0.45`；**注意真实字段名是 `confidence_score`，不是 `confidence`**）→ util 先检测 `float(finding.get('confidence_score') or 0.0) < 0.45`：<br>&nbsp;&nbsp;&nbsp;&nbsp;- 命中 → `action=CLAMP_CONFIDENCE_FLOOR`、`confidence_floor=0.45`<br>&nbsp;&nbsp;&nbsp;&nbsp;- 未命中 → `action=PASS_THROUGH`<br>&nbsp;&nbsp;- `on_recovery` 入参为**必填**，取值 `'needs_plan_recovery'` / `'issue_downgrade_insufficient'` / `'issue_downgrade_negation'`，util 据此选分支 —— **不同 on_recovery 走不同判定**（`needs_plan_recovery` 分支检 low→medium + confidence floor；`issue_downgrade_*` 分支只检 high→medium）。<br>&nbsp;&nbsp;- util 单次调用返回**单一** action；调用方如需同时 clamp risk 和 confidence，**调两次 util**（详见 P1-A1.e）。<br>- **不得**在签名里引入 `skill_meta_bundle` / `case_evidence_flags` / `state` 等非 finding-local 参数（§0 硬规则 8）。工程师在实装时若发现 L346-L353 / L515-L539 / L481-L485 某处判定真的依赖非 finding-local 数据，**停工并向任务单反馈**，不得擅自扩接口。<br>- 单测覆盖所有分支；每条至少一个 positive + 一个 negative 断言；断言 `verdict.action` 为预期常量 + `cause` / `target_finding_type` / `target_risk_level` / `confidence_floor` / `reasoning_path` / `reason` / `reclassified_from` 字段逐一匹配；**禁止**断言 `verdict.status` / `verdict.mutations` / `verdict.risk_cap`（dataclass 根本没这三个字段）。<br>- **边界断言**（codex 四审 #2 点名）：显式覆盖 `clamp_severity_confidence(finding={'risk_level':'low',...}, on_recovery='needs_plan_recovery') → action=SET_RISK_LEVEL, target_risk_level='medium'` 与 `(finding={'risk_level':'high',...}, on_recovery='issue_downgrade_insufficient') → action=SET_RISK_LEVEL, target_risk_level='medium'` 两条**方向相反**的真实恢复/降级场景，证明 util 能同时处理 `low→medium` 和 `high→medium` 两种**方向相反**的写入。 |
| 不允许改动的范围 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/graph/nodes/finding_postprocess.py`（本 commit 零 diff） |
| v14 覆盖说明 | P1-A1.d 实装时必须把 `_correct_label_mismatch` 拆成两段 phase util：`check_label_rewrite_policy` 返回 L498-L506 的 `DOWNGRADE_TO_NEEDS_PLAN` 或 L509-L511 的 `TAG_INSUFFICIENT_INDICATOR`；`check_rule_applicability` 只返回 L515-L539 的 `UPGRADE_TO_ISSUE` / `SANITIZE_WORDING` / `DOWNGRADE_TO_NEEDS_PLAN`。不得再让 `check_rule_applicability` 同时承接 L498-L511 和 L515-L539。 |
| v15 覆盖说明 | P1-A1.d / P1-A1.e 上方如仍出现“`info_check + issue/insufficient` 的 `APPLY_INSUFFICIENT_TEMPLATE` 携带 `target_risk_level='medium'`”或“template 后再按 high→medium 覆盖”的旧口径，一律废弃。真实旧代码先把 issue 归一为 insufficient，再调用 `_apply_insufficient_template`；该 helper 会把 `risk_level` 写成 `'low'`，随后原代码的 high→medium 条件已不再成立。因此 `check_info_check_policy` 对 `info_check + issue/insufficient` 只返回 `APPLY_INSUFFICIENT_TEMPLATE + reason/cause`，`target_risk_level` 必须为 `None`；只有 `info_check + 非 issue/insufficient + risk_level=='high'` 才返回 `SET_RISK_LEVEL(target_risk_level='medium')`。 |
| 验收标准 | - 两个 util 单测全绿。<br>- **regex 常量在 `qc_verifier/` 落地**（本 commit 内 `rule_gate.py` 或 `qc_verifier/_regex.py` 新增全部 8 个常量，源码等价于 `finding_postprocess.py` 原定义）。**旧定义暂不删除**——`finding_postprocess.py` 本 commit **零 diff**，两份定义临时**并存**是合法状态；清理（旧定义删除 + 调用方改 import）留给 P1-A1.e。（v8 修正：v7 验收误写为"只出现在 qc_verifier/ 包内"会跨两个 commit 制造假阴性，本版收窄为单 commit 可验状态。）<br>- 不引入新语义；util 内部的分支条件与 finding_postprocess.py 同行号代码逐字符对应。 |
| 测试方式 | `cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend && source .venv/bin/activate && PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.unit.test_qc_verifier_applicability backend.tests.unit.test_qc_verifier_severity_confidence backend.tests.unit.test_qc_verifier_info_check_policy -v` |
| 回滚方式 | `git revert <commit>` |

## P1-A1.e

| 字段 | 内容 |
|---|---|
| task_id | `P1-A1.e` |
| 任务名称 | `finding_postprocess.postprocess_findings` 接线 phase util（内联删除） |
| 背景 | util 就绪后删除内联逻辑，验收"git diff 可见"。注意：`_correct_label_mismatch` 和 `_recover_needs_plan_from_reasoning` 两个 helper 都要接线。 |
| 对应迁移稿/设计稿章节 | 迁移稿 §2.7；§4 步骤 3 (c) |
| flag 控制 | `CHART_QC_RULE_GATE_V2`（本 commit 不引入 flag 分支） |
| 依赖 | `P1-A1.d` |
| 涉及文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/graph/nodes/finding_postprocess.py` |
| 参考文档 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/qc_verifier/rule_gate.py` |
| 需要新增的文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/tests/unit/test_finding_postprocess_after_extraction.py`<br>`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/tests/unit/test_apply_rule_gate_verdict.py`（v7 新增；见验收标准） |
| 具体改动 | - **`postprocess_findings(findings)` 签名零改动**（§0 硬规则 8）。util 调用全部只传 `finding` 本身。<br>- **新建模块内私有 apply helper**（v7 引入，解 codex 六审发现的 "apply 路径 vs grep 验收" 冲突；v8 修正签名去 state 幽灵引用）：`_apply_rule_gate_verdict(finding: dict, verdict: RuleGateVerdict) -> None`，位于 `finding_postprocess.py` 顶部附近（private helper 区）。**签名严格保持两参**（`finding` + `verdict`），**不引入** `state` / `state_warnings` / 任何节点上下文——与 `postprocess_findings(findings)` 纯函数签名一致（§0 硬规则 8）。当前 `finding_postprocess.py` A/B/C 类 guard 的真实副作用里**没有** append warnings 的语义（warnings 只在 `bind_evidence_node` 有；该场景走 P1-A1.c 调用方直接 append，不经本 helper），所以无需 warnings 通道。该 helper 承担**全部** action → 副作用映射表的执行，是 `finding["_reclassified_from"]` / `finding["_insufficient_indicator"]` 等派生字段的**唯一写入点**；`postprocess_findings` / `_correct_label_mismatch` / `_recover_needs_plan_from_reasoning` 调用方只负责"调 util 拿 verdict → 调 `_apply_rule_gate_verdict` apply"，**不直接写**这些字段。<br>- `postprocess_findings`（**v9 修正**：info_check hard gate 必须保留在 Step 6 位置，由**独立 util** `check_info_check_policy` 驱动；**不得**通过 `check_rule_applicability` 提前触发——真实代码顺序是 Step 5 `_correct_label_mismatch` → Step 6 info_check）：<br>&nbsp;&nbsp;- Step 5 位置（`_correct_label_mismatch(finding)` 内）：调 `check_rule_applicability(finding)` + `_apply_rule_gate_verdict(finding, verdict)`——见下方 `_correct_label_mismatch` 细节。<br>&nbsp;&nbsp;- **Step 6 位置**（postprocess_findings 主循环内，在 Step 5 `_correct_label_mismatch(finding)` 调用**之后**）：L346-L353 的 info_check 判定替换为 `verdict = check_info_check_policy(finding)` + `_apply_rule_gate_verdict(finding, verdict)`。**不得**把此调用与 Step 5 的 `check_rule_applicability` 合并或提前。<br>- 副作用分发逻辑集中在 `_apply_rule_gate_verdict` 内，**不 leak** 到其他 helper 或 inline。<br>- **action → 副作用映射表**（`_apply_rule_gate_verdict` 内 switch/case；**判定已在 util 内完成，apply 段均为无条件原子写入**；**此表是 `_reclassified_from` / `_insufficient_indicator` 字段的唯一合法出现位置**）：<br>&nbsp;&nbsp;- `PASS_THROUGH` → 不改 finding，正常往下<br>&nbsp;&nbsp;- `APPLY_INSUFFICIENT_TEMPLATE` → `_apply_insufficient_template(finding, verdict.reason, cause=verdict.cause)`（**注意 finding_postprocess.py 里这个 helper 是本模块定义，不用 import**）+ 若 `verdict.target_risk_level` 非空则 `finding["risk_level"] = verdict.target_risk_level`（对应真实代码 L352 的 `finding["risk_level"] = "medium"`）<br>&nbsp;&nbsp;- `UPGRADE_TO_ISSUE` → `finding["finding_type"] = verdict.target_finding_type`（= `"issue"`）+ 若 `verdict.reclassified_from` 非空则 `finding["_reclassified_from"] = verdict.reclassified_from`（dual-source upgrade 场景传 `"needs_plan"`；其余场景传 `None`）<br>&nbsp;&nbsp;- `DOWNGRADE_TO_NEEDS_PLAN` → `finding["finding_type"] = verdict.target_finding_type`（= `"needs_plan"`）+ 若 `verdict.target_risk_level` 非空则 `finding["risk_level"] = verdict.target_risk_level`（util 已确保仅在命中 high→medium 条件时传入，调用方不再 if `high`）+ 若 `verdict.reclassified_from` 非空则 `finding["_reclassified_from"] = verdict.reclassified_from`（仅真实语义降级分支传 `"issue"`；L498-L506 前半段纯 label rewrite 明确传 `None`，**不得**平白写 `_reclassified_from`）<br>&nbsp;&nbsp;- `SANITIZE_WORDING` → 调原模块的 `_sanitize_strong_issue_wording(finding)`（保留原实现签名；真实代码 `_correct_label_mismatch:L524` 如此调用）<br>&nbsp;&nbsp;- `SET_RISK_LEVEL` → `finding["risk_level"] = verdict.target_risk_level`（**无条件覆盖**；util 已确保仅在命中 `low → medium` 或 `high → medium` 条件时才返回此 action）<br>&nbsp;&nbsp;- `CLAMP_CONFIDENCE_FLOOR` → `finding["confidence_score"] = verdict.confidence_floor`（**字段名是 `confidence_score`**，不是 `confidence`；无条件覆盖；util 已确保仅在 `< 0.45` 时才返回此 action）<br>&nbsp;&nbsp;- `TAG_INSUFFICIENT_INDICATOR` → `finding["_insufficient_indicator"] = True`（无条件；真实代码 `_correct_label_mismatch:L510-L511`；util 已确保仅在 `ft=='needs_plan'` + `_INSUFFICIENT_INDICATORS` 命中时返回此 action）<br>- `_recover_needs_plan_from_reasoning`：L481-L485 的 severity/confidence 调整替换为**按序调两次** util + helper apply：<br>&nbsp;&nbsp;- `verdict_risk = clamp_severity_confidence(finding, on_recovery='needs_plan_recovery')` + `_apply_rule_gate_verdict(finding, verdict_risk)`（命中 `SET_RISK_LEVEL` 写 risk_level）<br>&nbsp;&nbsp;- `verdict_conf = clamp_severity_confidence(finding, on_recovery='needs_plan_recovery')` + `_apply_rule_gate_verdict(finding, verdict_conf)`（命中 `CLAMP_CONFIDENCE_FLOOR` 写 confidence_score）<br>&nbsp;&nbsp;- **两次调用的真实效果等价于原 L481-L485 的两条顺序独立 if**：util 单次返回单一 action 的模型下，实现方式是 util 内**按 `on_recovery` 分别检查 risk 和 confidence**，命中哪条就返回对应 action。P1-A1.d 可选在 util 内部分支两次调用（例如 util 里写 `if on_recovery == 'needs_plan_recovery': if risk_low → return SET_RISK_LEVEL; if conf<0.45 → return CLAMP_CONFIDENCE_FLOOR; return PASS_THROUGH`）——此时两次调用中第二次会因为第一次已 apply 改变状态而**仅触发余下未完成的那一条**。**不得**把两条规则硬合并成单一复合 action——方向相反的 risk 改写无法融合。<br>- `_correct_label_mismatch`（**整函数的 A 类 guard 全部抽离**，覆盖 codex 五审发现的前半段边界缺口）：<br>&nbsp;&nbsp;- L498-L506 的两条 issue-downgrade 前半段替换为**单次** `verdict = check_rule_applicability(finding)` + `_apply_rule_gate_verdict(finding, verdict)`。**注**：util 内部已保留"L498-L503 先判，未命中才进 L504-L506"的顺序（真实代码 if/elif 语义）。<br>&nbsp;&nbsp;- L509-L511 的 `needs_plan` tag 段替换为 `verdict = check_rule_applicability(finding)` + `_apply_rule_gate_verdict(finding, verdict)`（`TAG_INSUFFICIENT_INDICATOR` 分支由 helper 内 apply 写 `_insufficient_indicator=True`）。当前核对 L509-L511 是**独立 if**，与前半段的 `ft=='issue'` block 互斥。<br>&nbsp;&nbsp;- L515-L524（dual-source upgrade）+ L527-L531（insufficient downgrade）+ L534-L539（negation downgrade）整段替换为 `verdict = check_rule_applicability(finding)` + `_apply_rule_gate_verdict(finding, verdict)`。<br>&nbsp;&nbsp;- **整函数说明**：真实代码 `_correct_label_mismatch` 按顺序跑多段 if（L498/L509/L515/L527/L534），每段独立判定；抽离后调用方需**按相同顺序多次调用** `check_rule_applicability(finding)` + `_apply_rule_gate_verdict(...)`，每次 apply 后再进入下一段（因为每段的输入 `finding.get("finding_type")` 会被前一段的 apply 修改）。util 的多次调用靠 `finding.get("finding_type")` 状态区分命中分支；不得用其他 keyword 参数扩签名。调用方**不得**直接写 `finding["_reclassified_from"]` / `finding["_insufficient_indicator"]`——全部走 `_apply_rule_gate_verdict`。<br>- 删除 `finding_postprocess.py` 里已迁到 `qc_verifier/` 的 regex 常量（**v6 完整清单**）：`_COMPLIANT_KEYWORDS:L13` / `_INSUFFICIENT_INDICATORS:L24` / `_STRONG_ISSUE_IN_NEEDS_PLAN:L30` / `_INSUFFICIENT_IN_ISSUE:L36` / `_NEGATION_IN_ISSUE:L42` / `_STRONG_RISK_KEYWORDS:L55` / `_NEEDS_PLAN_KEYWORDS:L75` / `_NON_COMPLIANT_INDICATORS`（行号工程师开工时 grep 确认）——若文件内其他 helper 仍在用，通过 `from app.qc_verifier.rule_gate import ...` 重新 import。<br>- 删除 L346-L353 / L481-L485 / L498-L506 / L509-L511 / L515-L539 的内联判定；git diff 中对应行全部走 `-` 号。<br>- 新测试 `test_finding_postprocess_after_extraction.py`：构造 5 种 fixture（对应五条判定路径）+ 对 `postprocess_findings` 输入输出做 bit-equal 快照（与 `main` 分支跑一次快照比对，或复用 P1-A1.d 单测的 finding dict）。断言 util 返回的 `verdict.action` 是预期常量；**禁止**断言 `verdict.status` / `verdict.mutations`（dataclass 无此字段）。<br>- 现有 `test_finding_postprocess*` 测试继续通过。 |
| 不允许改动的范围 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/qc_verifier/rule_gate.py`（本 commit 零 diff） |
| v14 覆盖说明 | `_correct_label_mismatch` 接线顺序必须是：先调用 `check_label_rewrite_policy` 并 apply（覆盖 L498-L506），如 apply 后/原本为 `needs_plan` 再调用一次 `check_label_rewrite_policy` 仅用于 L509-L511 tag；随后只调用一次 `check_rule_applicability` 覆盖 L515-L539。不得按旧描述反复调用同一个 `check_rule_applicability` 覆盖整函数。 |
| 验收标准 | - `finding_postprocess.py` git diff 中 `-` 行数 ≥ 90（v6 扩范围：info_check + `_correct_label_mismatch` **整函数 A 类** + severity clamp + confidence floor 合计）。<br>- **judgment grep 零命中**：`finding_postprocess.py` 不再出现以下内联**判定条件**（**v6 完整清单**）：`_COMPLIANT_KEYWORDS.search` / `_NEEDS_PLAN_KEYWORDS.search` / `_NON_COMPLIANT_INDICATORS.search` / `_INSUFFICIENT_INDICATORS.search` / `_STRONG_ISSUE_IN_NEEDS_PLAN.search` / `_INSUFFICIENT_IN_ISSUE.search` / `_NEGATION_IN_ISSUE.search` / `_STRONG_RISK_KEYWORDS.search` / `confidence_score < 0.45` / `rule_type == 'info_check'`。若其他 helper 仍需这些常量，走 `from app.qc_verifier.rule_gate import ...` 复用，**不得**在本文件重新定义。<br>- **apply 路径收敛 grep**（v7 收口；替代 v6 "零命中"，解 codex 六审发现的 apply-vs-grep 冲突；v13 修正为可匹配真实字典赋值的模式）：`rg -n 'finding\\[\"_insufficient_indicator\"\\]\\s*=\\s*True|finding\\[\"_reclassified_from\"\\]\\s*=' finding_postprocess.py` 的所有命中**必须落在** `_apply_rule_gate_verdict` 函数体的行号范围内（工程师在 commit message 里附上 `rg` 输出 + helper 函数起止行号做肉眼 cross-check）。具体断言：<br>&nbsp;&nbsp;- `finding_postprocess.py` 中 `finding["_insufficient_indicator"] = True` **仅一处**命中，且在 `_apply_rule_gate_verdict` 内<br>&nbsp;&nbsp;- `finding_postprocess.py` 中 `finding["_reclassified_from"] = ` 命中 ≤ 2 处（`UPGRADE_TO_ISSUE` / `DOWNGRADE_TO_NEEDS_PLAN` 各自按 `verdict.reclassified_from` 条件写入），全部在 `_apply_rule_gate_verdict` 内<br>&nbsp;&nbsp;- `_correct_label_mismatch` / `_recover_needs_plan_from_reasoning` / `postprocess_findings` 内 grep `_insufficient_indicator` / `_reclassified_from` **零命中**（这三个函数只调 `check_rule_applicability` / `clamp_severity_confidence` 拿 verdict，然后调 `_apply_rule_gate_verdict` apply；不直接写派生字段）<br>- existing test_finding_postprocess 回归全绿。<br>- **新增 apply helper 单测** `test_apply_rule_gate_verdict.py`（P1-A1.e 的 `需要新增的文件` 字段同步补入；见下）：构造各 action 分支的 synthetic verdict 喂给 `_apply_rule_gate_verdict`，断言 finding 字段变更正确；特别验证 `TAG_INSUFFICIENT_INDICATOR` 与 `UPGRADE_TO_ISSUE` / `DOWNGRADE_TO_NEEDS_PLAN` 的派生字段（`_insufficient_indicator` / `_reclassified_from`）只在该 helper 内被赋值，且仅当 verdict 显式给出 `reclassified_from` 时才写入。 |
| 测试方式 | `cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend && source .venv/bin/activate && PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.unit.test_finding_postprocess_after_extraction backend.tests.unit.test_apply_rule_gate_verdict -v` |
| 回滚方式 | `git revert <commit>` |

## P1-A1.f

| 字段 | 内容 |
|---|---|
| task_id | `P1-A1.f` |
| 任务名称 | `is_finding_skippable_for_llm_assess` + `merge_risk` 实装 + `assess_findings_with_llm` 接线 |
| 背景 | `assess_findings_with_llm.py:L820-L830` 的 risk 聚合 + `L869-L877` 的 insufficient_info/`_source_unit` skip 抽到 rule_gate。<br>**明确不合并**（codex 审核后收敛）：`retrieve_evidence.py:L724-L732` 的 skip 语义是 `finding_type in ('insufficient_info', 'insufficient')`——与 assess 侧的 `insufficient_info` + `_source_unit` **不同**；强行合并会让 retrieve_evidence 开始为 `_source_unit` finding 做检索或把 `insufficient` 当成 `_source_unit`——行为直接变。本任务只抽 assess 侧；retrieve 侧**保留原地不动**。<br>`_assess_locally`（L638-L788）是 skill-specific 临床启发式，**明确保留原地**。 |
| 对应迁移稿/设计稿章节 | 迁移稿 §2.7（替代栏"通用 applicability"）；§4 步骤 3 |
| flag 控制 | `CHART_QC_RULE_GATE_V2`（util 内不消费） |
| 依赖 | `P1-A1.a` |
| 涉及文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/qc_verifier/rule_gate.py`<br>`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/graph/nodes/assess_findings_with_llm.py` |
| 参考文档 | 无新增 |
| 需要新增的文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/tests/unit/test_qc_verifier_skippable_and_merge.py` |
| 具体改动 | - 实装 `is_finding_skippable_for_llm_assess(finding: dict) -> bool`：覆盖 `assess_findings_with_llm.py:L869-L877` 的两段 skip（`finding.get('finding_type') == 'insufficient_info'` **或** `finding.get('_source_unit')`，真实代码里是两个独立 if，不是 tuple 成员检查）。函数名显式限定 `_for_llm_assess` 以避免误用到 retrieve_evidence 等其他上下文。<br>- 实装 `merge_risk(current: str, local: str, llm: str, *, local_high_preserves_unreasonable: bool = True) -> str`：覆盖 `assess_findings_with_llm.py:L820-L830`（local high-risk unreasonable/to_verify 不被 llm reasonable 降级 + 风险聚合取最大）；保留 `_max_risk` 语义。<br>- `assess_findings_with_llm.py`：<br>&nbsp;&nbsp;- L869-L877 两段 `if` 替换为 `if is_finding_skippable_for_llm_assess(finding): continue`（原"先判 insufficient_info 再判 `_source_unit`"的两段合并为 util 内部逻辑，调用点由两个 if 变一个 if）。<br>&nbsp;&nbsp;- `_merge_assessment` 的 L820-L830 替换为 `merged_risk = merge_risk(current_risk, local_risk, llm_risk)`。<br>&nbsp;&nbsp;- **`_assess_locally`（L638-L788）零改动**，commit message 里明确注明"skill-specific clinical heuristics, retained in place by design, see P1-A1 task-list §2"。<br>- **`retrieve_evidence.py` 本任务零改动**（包括 L724-L732 skip）。commit message 里明确注明"retrieve_evidence 的 skip 语义（`insufficient_info`/`insufficient`）与 assess 侧（`insufficient_info`/`_source_unit`）不同，不合并；原地保留等待 P1-A2 或更晚在 §5.1 verifier 统一时再处理"。<br>- 新测试 `test_qc_verifier_skippable_and_merge.py`：<br>&nbsp;&nbsp;- `is_finding_skippable_for_llm_assess` 覆盖 4 路：`insufficient_info` → True；`_source_unit=True`（非 insufficient_info）→ True；两者都满足 → True；两者都不满足 → False。<br>&nbsp;&nbsp;- `merge_risk` 覆盖 4 路：local-high-preserves / 纯聚合取最大 / 所有 low / llm reasonable 企图压 local high。 |
| 不允许改动的范围 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/graph/nodes/assess_findings_with_llm.py` 内 `_assess_locally`（L638-L788）**零改动**；`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/graph/nodes/retrieve_evidence.py` **整文件**本任务零改动。 |
| 验收标准 | - util 单测全绿。<br>- `assess_findings_with_llm.py` 的 git diff 仅限于 skip 和 merge 两段替换；`_assess_locally` byte-wise 不变（`git diff -U0 | grep "^[-+]" | head` 手验）。<br>- `retrieve_evidence.py` git diff 本 commit 为空（`git diff --stat -- backend/app/graph/nodes/retrieve_evidence.py` 零命中）。<br>- grep 确认 `assess_findings_with_llm.py` 里不再出现 `finding.get("_source_unit")` 的内联 skip。 |
| 测试方式 | `cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend && source .venv/bin/activate && PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.unit.test_qc_verifier_skippable_and_merge -v` |
| 回滚方式 | `git revert <commit>` |

## P1-A1.g

| 字段 | 内容 |
|---|---|
| task_id | `P1-A1.g` |
| 任务名称 | `er34_gate.check_er34_hard_gate` 实装（**仅函数 + 单测，hook 挂接推迟到 P1-A2**） |
| 背景 | 迁移稿 §2.7 替代栏把 `er34_gate.py` 列为"subtype-specific hard gate 样板"。本任务单 §2 已确认：ER-34 在四个活跃节点里**均未出现**，属于**新增**能力而非抽离。<br>codex 审核确认当前仓库**无** `state['chart_document_meta']` 字段、`postprocess_findings(findings)` 拿不到 state、没有任何集中 subtype 字段供 hook 读取。本任务 scope **降级**为只交付 `er34_gate` 函数 + 单测；**hook 挂接统一推迟到 P1-A2**（等 `build_report_inputs` 节点或新 subtype state 字段落地后再接线）。见 §0 硬规则 10。 |
| 对应迁移稿/设计稿章节 | 迁移稿 §2.7；§8 步骤 3 Checklist（§8 的 pipeline 回归要求 **推迟到 P1-A2 hook 接线完成后** 再验）；formal-vs-content-qc-execution §5.1 step 5（hard_gate） |
| flag 控制 | `N/A` |
| 依赖 | `P1-A1.a` |
| 涉及文件 | 无 |
| 参考文档 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/tasks/formal-vs-content-qc-execution-2026-04-22.md` §5.1 Step 5<br>`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/tests/fixtures/chart_qc/*.json`（P0-3 seed fixture；本任务只用作 fixture 输入的形状参考，不跑 pipeline） |
| 需要新增的文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/tests/unit/test_qc_verifier_er34.py` |
| 具体改动 | - **改动范围仅限 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/qc_verifier/er34_gate.py`**（P1-A1.a 已创建空 stub）。**不碰**任何活跃节点文件。<br>- 实装 `check_er34_hard_gate(finding: dict, document_subtype: Optional[str]) -> RuleGateVerdict`（**严格 action-based，字段集与 P1-A1.a dataclass 一致**；**禁止**构造 `status=` / `mutations=` 这两个 kwargs——dataclass 根本没这两个字段）：<br>&nbsp;&nbsp;- 新建常量 `ER_34_RULE_CODES: frozenset[str] = frozenset({'ER-34'})`（P1-A1 占位；P1-A2 新 catalog 落地后根据 skill bundle 填充）。<br>&nbsp;&nbsp;- 若 `finding.get('rule_code')` 不在 `ER_34_RULE_CODES`：返回 `RuleGateVerdict(action=PASS_THROUGH)`（透传：util 不干预，调用方延用原 finding）。<br>&nbsp;&nbsp;- 若在 `ER_34_RULE_CODES` 且 `document_subtype == 'pathology_report'`：返回 `RuleGateVerdict(action=PASS_THROUGH, cause='er34_applicable')`（applicable：不干预 finding；`cause` 字段仅作为审计/观测标签）。<br>&nbsp;&nbsp;- 若在 `ER_34_RULE_CODES` 但 `document_subtype != 'pathology_report'`（含 `None`）：返回 `RuleGateVerdict(action=SUPPRESS, suppressed_reason='er34_subtype_not_applicable', cause='er34_hard_gate_fail')`。<br>- **apply 契约**（仅文档，hook 不接）：当 P1-A2 hook 挂接时，调用方按 `verdict.action` 分发：<br>&nbsp;&nbsp;- `PASS_THROUGH` → 不改 finding（含 applicable + 透传两种情形；可选把 `verdict.cause` 写入 `finding["verifier_tags"]` 之类审计字段，由 P1-A2 决定）<br>&nbsp;&nbsp;- `SUPPRESS` → 按 `formal-vs-content-qc-execution §5.2` verdict 映射表把 finding 标 `status='na', verifier_status='suppressed', suppressed_reason=verdict.suppressed_reason`（真实字段名由 P1-A2 hook 合同拍板）<br>- **不做 hook 挂接**。在 `er34_gate.py` 顶部加模块 docstring 明确："P1-A1 交付 check 函数；hook 挂接推迟到 P1-A2（依赖 `build_report_inputs` 节点 / subtype state 字段落地）；本函数当前**无任何 production 调用者**，仅单测消费"。<br>- 单测 `test_qc_verifier_er34.py`（**断言只能基于 action-based dataclass 的真实字段**，禁止断言 `verdict.status` / `verdict.mutations`）：<br>&nbsp;&nbsp;- 透传分支（3 例）：rule_code = `'NO-MATCH'` / `None` / `''` → `verdict.action == PASS_THROUGH`、`verdict.cause is None`、`verdict.suppressed_reason is None`。<br>&nbsp;&nbsp;- applicable 分支（1 例）：rule_code=`'ER-34'` + subtype=`'pathology_report'` → `verdict.action == PASS_THROUGH`、`verdict.cause == 'er34_applicable'`、`verdict.suppressed_reason is None`。<br>&nbsp;&nbsp;- suppressed 分支（5 例）：rule_code=`'ER-34'` + subtype ∈ `{'urinalysis', 'ct_chest', 'ecg', 'cbc', None}` → `verdict.action == SUPPRESS`、`verdict.suppressed_reason == 'er34_subtype_not_applicable'`、`verdict.cause == 'er34_hard_gate_fail'`。<br>- 迁移稿 §8 步骤 3 的"5 种子 fixture ER-34 只在真病理 fail"真实 pipeline 验收**不在本任务**；只在单测层用合成 finding dict 验证。 |
| 不允许改动的范围 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/graph/nodes/**` **整目录本 commit 零 diff**（含 `finding_postprocess.py`、`bind_evidence.py`、`assess_findings_with_llm.py`、`retrieve_evidence.py`）。<br>`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/graph/workflow.py` 零 diff。<br>`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/qc_verifier/rule_gate.py` 本 commit 零 diff。 |
| 验收标准 | - `er34_gate.py` 实装完成（函数体 + docstring）。<br>- 单测 9 例全绿（3 透传 + 1 applicable + 5 suppressed）。<br>- `grep -r "check_er34_hard_gate" backend/app/graph/` 零命中（确认 hook 未挂）。<br>- `backend/app/graph/` 目录 git diff 本 commit 为空。 |
| 测试方式 | `cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend && source .venv/bin/activate && PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.unit.test_qc_verifier_er34 -v` |
| 回滚方式 | `git revert <commit>` |

## P1-A1.h

| 字段 | 内容 |
|---|---|
| task_id | `P1-A1.h` |
| 任务名称 | micro regression A/B + CI non-blocking job |
| 背景 | 迁移稿 §8 步骤 3 Checklist 要求 "5 种子 fixture ER-34 只在真病理 fail"，以及 `CHART_QC_RULE_GATE_V2=false/true` 下 A/B 回归通过。P0-3.b 已建 `run_micro_regression.sh` 占位脚本；本任务扩展为真正的 A/B 守门。 |
| 对应迁移稿/设计稿章节 | 迁移稿 §8 步骤 3 Checklist；P0-3.c CI 模式 |
| flag 控制 | `CHART_QC_RULE_GATE_V2` 作为脚本输入 |
| 依赖 | `P1-A1.c`、`P1-A1.e`、`P1-A1.f`、`P1-A1.g`（四条接线 + gate 实装全部落地后才能 A/B） |
| 涉及文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/scripts/run_micro_regression.sh`<br>`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/.github/workflows/case-platform-v15-regression.yml` |
| 参考文档 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/tests/fixtures/chart_qc/*.json` |
| 需要新增的文件 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/tests/unit/test_chart_qc_rule_gate_ab_parity.py` |
| 具体改动 | - 扩展 `scripts/run_micro_regression.sh`：<br>&nbsp;&nbsp;- 接受 `--mode=ab` 参数（默认 `micro`）。<br>&nbsp;&nbsp;- `ab` 模式下：先以 `CHART_QC_RULE_GATE_V2=false` 跑 5 种子 fixture 的 unit 层路径，落 snapshot 到 `storage/qc_rule_gate_ab/false/<fixture>.json`；再以 `CHART_QC_RULE_GATE_V2=true` 跑同样路径，落 `storage/qc_rule_gate_ab/true/<fixture>.json`；最后 `diff -r` 两个目录；退出码非 0 即视为 A/B 失败。<br>&nbsp;&nbsp;- P1-A1 阶段两路等价，期望 diff 为空。<br>- 新建 `test_chart_qc_rule_gate_ab_parity.py`：unit 层跑 `CHART_QC_RULE_GATE_V2=false` 与 `=true` 下 `qc_verifier.rule_gate` 各 util 的 verdict 输出字典；断言 bit-equal。<br>- CI workflow 新增 `chart-qc-rule-gate-v2` job：<br>&nbsp;&nbsp;- 触发条件：push / pull_request。<br>&nbsp;&nbsp;- 步骤：`bash scripts/run_micro_regression.sh --mode=ab` + unit 测试。<br>&nbsp;&nbsp;- `continue-on-error: true`（non-blocking，同 P0-3.c 模式）。<br>&nbsp;&nbsp;- job 注释里说明："P1-A1 阶段 A/B 应恒等；P1-A2 实装 §5.1 8 步后该 job 会开始出现差异，届时转为 blocking"。<br>- **验收指标额外项**：脚本产物目录 `storage/qc_rule_gate_ab/` 加到 `.gitignore`。 |
| 不允许改动的范围 | `N/A` |
| 验收标准 | - `scripts/run_micro_regression.sh --mode=ab` 在本地跑过且 diff 为空。<br>- `test_chart_qc_rule_gate_ab_parity.py` 全绿。<br>- CI workflow yaml 里可见新 job 且挂 `continue-on-error: true`。<br>- `.gitignore` 含 `storage/qc_rule_gate_ab/`。 |
| 测试方式 | 主：`cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2 && bash scripts/run_micro_regression.sh --mode=ab`<br>辅：`cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend && source .venv/bin/activate && PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.unit.test_chart_qc_rule_gate_ab_parity -v` |
| 回滚方式 | `git revert <commit>` |

---

## 5. P1-A1 总验收

- [ ] 8 条 commit 全部落地（`P1-A1.a` → `P1-A1.h`），按 task_id 线性排列。
- [ ] `qc_verifier/` 包内至少 **4** 个模块（`__init__.py` / `_actions.py` / `rule_gate.py` / `er34_gate.py`），共 **7** 个 util（`check_evidence_integrity` / `check_label_rewrite_policy` / `check_rule_applicability` / `check_info_check_policy` / `clamp_severity_confidence` / `is_finding_skippable_for_llm_assess` / `merge_risk`）+ 1 个 hard gate 函数（`check_er34_hard_gate`，**未挂接**）。
- [ ] **3 个**活跃节点的 guard 类内联代码**行数显著下降**（bind_evidence ≥ 60 / finding_postprocess ≥ 70 / assess_findings_with_llm ≥ 10）；`retrieve_evidence.py` 本任务单**零改动**（codex 审核后收敛，等 P1-A2 统一处理）。
- [ ] 保留原地的 `_assess_locally`（assess_findings_with_llm.py:L638-L788）/ `_ensure_source_coverage`（retrieve_evidence.py:L325-L370）byte-wise 不变。
- [ ] **签名不扩散**：`postprocess_findings(findings)` 签名本任务单零改动（`git diff main..HEAD -- backend/app/graph/nodes/finding_postprocess.py | grep "^[-+]def postprocess_findings"` 零命中 `+def`）。除 `check_evidence_integrity` 这个 `bind_evidence_node` 场景的显式例外外，其余 rule_gate util 只吃 finding-local 参数。
- [ ] **依赖方向单向**：`grep -r "from app.graph.nodes" backend/app/qc_verifier/` 零命中；`qc_verifier/` 包内源文件 AST 层面无 `app.graph.nodes.*` import。
- [ ] **skip 语义不合并**：`retrieve_evidence.py` 本阶段零改动；`assess_findings_with_llm.py` 的 skip 通过 `is_finding_skippable_for_llm_assess` 承接原两段 if 的合并语义（`insufficient_info` OR `_source_unit`）。
- [ ] **ER-34 hook 未挂接**：`grep -r "check_er34_hard_gate" backend/app/graph/` 零命中；er34_gate 函数仅由单测消费。`backend/app/graph/` 目录在 P1-A1.g commit 里零 diff。
- [ ] 5 种子 fixture 在 `CHART_QC_RULE_GATE_V2=false` / `=true` 双路下 A/B diff 恒为空（P1-A1 契约：两路等价）。
- [ ] 未接线节点（`gate_rules.py` / `pre_retrieve_kb.py` / `strategy_review.py` / `structured_reasoning.py` / `run_rule_engine.py` / `audit_persist.py`）零改动（git diff 可见）。
- [ ] `_call_llm_raw_messages` 签名零改动。
- [ ] 新 flag = 0（本任务单不新增 flag，只复用 `CHART_QC_RULE_GATE_V2`）。

---

## 6. 依赖图

```mermaid
flowchart TD
  A["P1-A1.a 骨架 + RuleGateVerdict"]
  B["P1-A1.b check_evidence_integrity 实装（返回 action-based verdict）"]
  C["P1-A1.c bind_evidence 接线（按 verdict.action 分发副作用）"]
  D["P1-A1.d label rewrite + applicability + severity/confidence 实装（finding_postprocess-side finding-local only）"]
  E["P1-A1.e finding_postprocess 接线（postprocess_findings 签名不变）"]
  F["P1-A1.f is_finding_skippable_for_llm_assess + merge_risk + assess_findings 接线"]
  G["P1-A1.g er34_gate 实装（仅函数+单测，hook 延后）"]
  H["P1-A1.h micro regression A/B + CI"]

  A --> B
  A --> D
  A --> F
  A --> G
  B --> C
  D --> E
  C --> H
  E --> H
  F --> H
  G --> H
```

**说明**：P1-A1.g 与 P1-A1.e 在依赖图中**解耦**（原来 E→G，因为 ER-34 hook 推迟到 P1-A2，本阶段 er34_gate 不依赖 postprocess_findings 实现）。

---

## 7. 派工前评审 Checklist（工程师开工前必读）

1. **P0 merge 确认**：`git log main --oneline | grep "refactor/chart-qc-v2"` 必须命中 merge commit `70e9a5e`；`git log main --oneline | grep "P0-8.b"` 必须命中 `1666bfc`。
2. **分支基线**：在 `refactor/chart-qc-v2-p1` 上开工；若该分支不存在，`git checkout -b refactor/chart-qc-v2-p1 main` 后 `git push -u origin refactor/chart-qc-v2-p1`。
3. **任务单与迁移稿一致**：本文件每个任务的"对应迁移稿/设计稿章节"字段引用必须能在迁移稿里定位；发现不一致**不得**自行改动任务单，回到 `tasks/chart-qc-v2-legacy-code-migration-2026-04-22.md` 作为真相源。
4. **commit 格式**：沿用 P0 风格 `[P1-A1.a] <scope>: <summary>`。
5. **共享文件边界**：`rule_gate.py` 被 `P1-A1.a/b/d/f/g` 共 5 个 task 同时写入，每个 task 必须**只**添加本 task 字段里列出的 util，不能提前写其他任务的 util 实装（避免 P0 阶段 commit 11/12 的边界错配重现）。
6. **禁止**的行为清单（写进 codex 提示词）：
   - 在活跃节点内保留"静默 legacy 备份"
   - 改 `_call_llm_raw_messages` 签名
   - 新增 flag 而不更新迁移稿 §5 表
   - 挪动 `_assess_locally` / `_ensure_source_coverage`
   - 自行扩大 ER-34 scope（例如想在 bind_evidence 也挂 er34 hook）
   - 用 `--no-verify` 跳过 pre-commit
   - 把多个 task 的测试合并到一个测试文件

---

## 8. 预计工时（codex 审核后调整）

| 段 | 子任务 | 预估工时 | 审核后变化 |
|---|---|---|---|
| A 组：骨架 | P1-A1.a | 0.5h | 不变 |
| B 组：D 类抽离 | P1-A1.b + P1-A1.c | 3h + 1.5h = 4.5h | +0.5h（bind_evidence 需处理 action-based verdict 分发） |
| C 组：A/B/C 抽离 | P1-A1.d + P1-A1.e | 3h + 1h = 4h | 不变（`finding_postprocess` 侧 util 改为 finding-local only，`check_evidence_integrity` 维持节点上下文例外） |
| D 组：共享 util | P1-A1.f | 1.5h | -0.5h（retrieve_evidence 抽离移除） |
| E 组：ER-34 新增 | P1-A1.g | 1h | -1h（hook 挂接推迟 P1-A2） |
| F 组：回归 + CI | P1-A1.h | 2h | 不变 |
| **合计** |  | **~13.5h（≈ 1.5-2 天 codex 工作日）** |  |

---

## 9. 一句话决策

> **P1-A1 = 1:1 guard 抽离（`finding_postprocess` / assess 侧 finding-local only；`check_evidence_integrity` 为显式例外）+ ER-34 函数骨架 + A/B 回归脚手架**；
> **签名不扩散** `postprocess_findings(findings)` 保持纯函数；
> **依赖单向** `qc_verifier/` 不依赖 `app.graph.nodes.*`，副作用经 `RuleGateVerdict.action` discriminator + 命名字段回传调用方；
> **skip 语义不合并**，retrieve_evidence 本阶段零改动；
> **ER-34 hook 挂接推迟 P1-A2**，等 subtype state 源落地；
> **不碰保留项** `_assess_locally` / `_ensure_source_coverage`；
> **flag 占位等价**（`CHART_QC_RULE_GATE_V2` 两路 diff=0）；
> **8 条 commit 线性交付**。

---

## 10. codex 审核修订记录

### v15（2026-04-24）—— info_check template 后 risk 保真实旧行为

| # | codex 开工阻塞 | 本版修订 |
|---|---|---|
| 29（P1）| P1-A1.d 旧口径要求 `info_check + issue/insufficient` 返回 `APPLY_INSUFFICIENT_TEMPLATE` 时携带 `target_risk_level='medium'`；但真实旧代码会先把 issue 归一为 insufficient，再调用 `_apply_insufficient_template`，而该 helper 会把 `risk_level` 写成 `'low'`，随后 `if finding.get("risk_level") == "high"` 已不再成立。按旧口径实现会把旧行为从 low 改成 medium。 | 按人类选择的方案 A 保真实旧行为：`check_info_check_policy` 对 `info_check + issue/insufficient` 只返回 `APPLY_INSUFFICIENT_TEMPLATE + reason/cause`，`target_risk_level=None`；`_apply_rule_gate_verdict` 调 helper 后不额外覆盖 risk。只有 `info_check + 非 issue/insufficient + risk_level=='high'` 才返回 `SET_RISK_LEVEL(target_risk_level='medium')`。单测同步断言 issue/high 最终 risk 为 `'low'`。 |

### v14（2026-04-24）—— `_correct_label_mismatch` phase 拆分，避免同 util 多次调用回摆

| # | codex 开工阻塞 | 本版修订 |
|---|---|---|
| 28（P1）| `check_rule_applicability(finding)` 同时承接 `_correct_label_mismatch` 前半段 L498-L511 的 label rewrite/tag 与后半段 L515-L539 的 semantic gate；P1-A1.e 又要求同一 util 在 `_correct_label_mismatch` 内按顺序多次调用。真实代码里前半段可把 `issue` 改为 `needs_plan`，后半段又可能因 strong issue 文本把 `needs_plan` 改回 `issue` 或 sanitize；如果一个 util 同时覆盖两段，多次调用会出现前后段来回改写，工程师无法保证原顺序。 | 按人类选择的方案 1 拆为两段 phase util：新增 `check_label_rewrite_policy(finding)`，只覆盖 L498-L506 的 issue→needs_plan 纯 label rewrite 与 L509-L511 的 needs_plan insufficient tag；`check_rule_applicability(finding)` 缩为只覆盖 L515-L539 的 strong issue / insufficient / negation semantic gate。`_correct_label_mismatch` 接线顺序固定为：label rewrite apply → label tag apply → semantic gate apply → `_recover_needs_plan_from_reasoning`。总 util 数 6→7，§0 / P1-A1.a / P1-A1.d/e / §5 / §6 同步。 |

### v13（2026-04-24）—— `reclassified_from` 语义收口 + finding-local 残留同步 + helper grep 修正

| # | codex 十二审意见 | 本版修订 |
|---|---|---|
| 25（P1）| `DOWNGRADE_TO_NEEDS_PLAN` 同时承接 `_correct_label_mismatch` 前半段的纯 label rewrite 与后半段的真实语义 downgrade；但 P1-A1.e apply 映射把所有 `DOWNGRADE_TO_NEEDS_PLAN` 都无条件写成 `_reclassified_from='issue'`，会让前半段路径平白多出来源标签，偏离真实代码 | `RuleGateVerdict` 新增命名字段 `reclassified_from`；P1-A1.d 仅在真实需要保留来源标签的分支（`needs_plan -> issue`、后半段 `issue -> needs_plan`）填写该字段，前半段 compliant / needs-plan label rewrite 明确传 `None`；P1-A1.e helper 改为 `if verdict.reclassified_from is not None: finding["_reclassified_from"] = verdict.reclassified_from`，不再把 `_reclassified_from='issue'` 绑定到整个 `DOWNGRADE_TO_NEEDS_PLAN` action |
| 26（P1）| §0 已把 “finding-local only” 收窄并给 `check_evidence_integrity` 显式例外，但 P1-A1.a 正文、§5 总验收、§6 依赖图、§8 工时、§9 一句话决策仍残留“全部 util finding-local only”的旧口径 | 将上述摘要层文字统一改成“`finding_postprocess` / assess 侧 util finding-local only；`check_evidence_integrity` 为 `bind_evidence_node` 场景的显式例外”，避免工程师在 P1-A1.a / P1-A1.b / §5 总验收之间读到互相打架的要求 |
| 27（P2）| P1-A1.e 的 helper 验收 grep 仍用 `_insufficient_indicator\\s*=\\s*True|_reclassified_from\\s*=`，但真实实现是字典赋值 `finding["_insufficient_indicator"] = True` / `finding["_reclassified_from"] = ...`，当前正则实际匹配不到，容易出现假零命中 | grep 模式改成 `finding\\["_insufficient_indicator"\\]\\s*=\\s*True|finding\\["_reclassified_from"\\]\\s*=` 的字典赋值形式；同时收口 helper 实现约束为 `_reclassified_from` 统一只写一处赋值行，避免验收脚本漏验 |

### v2（2026-04-23）—— 对 v1 的 4 条 P1 意见修订

| # | codex 意见 | 本版修订 |
|---|---|---|
| 1 | `postprocess_findings` 签名扩参不可行 | util 全部改 finding-local only；§0 硬规则 8 明文禁止扩参 |
| 2 | `state['chart_document_meta']` 不存在 | ER-34 hook 挂接推迟到 P1-A2；P1-A1.g 仅交付函数 + 单测；§0 硬规则 10 明文说明 |
| 3 | `rule_gate ↔ finding_postprocess` 循环依赖 | util 通过 `RuleGateVerdict` 回传副作用指令，不反向 import；§0 硬规则 9 明文 |
| 4 | skip 语义不同强行合并会改行为 | 只抽 assess 侧；retrieve 侧原地不动；§2 表格更新；P1-A1.f 任务名改 `_for_llm_assess` |

### v12（2026-04-24）—— info_check 双口径 + finding-local 硬约束作用域冲突

| # | codex 十一审意见 | 本版修订 |
|---|---|---|
| 23（P1）| P1-A1.d 的 `check_info_check_policy` 描述**双口径**：前半段写"`rule_type == 'info_check'` 时（任意原 finding_type）→ 统一 `APPLY_INSUFFICIENT_TEMPLATE`"，紧接后半段的"更精确判定"又改成只有 `issue` / `insufficient` 才走 template、`ok` / `reasonable` / `needs_plan` 只可能 `SET_RISK_LEVEL` 或 `PASS_THROUGH`；两套规则不能同时成立 | 删除"任意原 finding_type → 统一 APPLY"旧口径；只保留 4 分支精确判定（`non-info_check → PASS_THROUGH` / `info_check + issue\|insufficient → APPLY_INSUFFICIENT_TEMPLATE` / `info_check + 其他 + high → SET_RISK_LEVEL` / `info_check + 其他 + 非 high → PASS_THROUGH`），每条 verdict 旁注真实代码 L347-L351 的嵌套 if 对应行 |
| 24（P1）| §0 硬规则 8 "所有 guard util 的输入必须限制在 finding-local 数据" 与 P1-A1.b 正文 `check_evidence_integrity(finding, evidence_spans, evidence, runtime_options, *, kb_scope, kb_candidate_count, kb_available_doc_count, kb_selected_doc_count, has_kb_evidence)` 签名**正面冲突**：严格遵守 §0 就不该实现 P1-A1.b；严格遵守 P1-A1.b 就违反 §0 | §0 硬规则 8 **收窄作用域**：显式限定"只适用于 `finding_postprocess.py` 场景下调用的 util"（即 `check_rule_applicability` / `check_info_check_policy` / `clamp_severity_confidence` / `is_finding_skippable_for_llm_assess` / `merge_risk`）；给 `check_evidence_integrity` 显式例外（服务 `bind_evidence_node`，天然持有 state 上下文，签名允许接收节点作用域内的预计算参数）。修订理由：`postprocess_findings(findings)` 是纯函数的特殊约束不等价于"全部 util 都不能吃节点上下文" |

### v11（2026-04-24）—— 验收口径 / 引用 / 残留开放口径三项对齐

| # | codex 十审意见 | 本版修订 |
|---|---|---|
| 20（P1）| P1-A1.b 正文已扩到 "8 个真实 branch"、单测说明"覆盖 8 类路径"，但验收仍写"5 类路径 / 5 分支 × 2 断言"；口径不一致会让执行人误以为少跑 3 条也算达标 | 验收改为"8 类路径 / 8 分支 × 2 断言 ≥ 16 个断言"，并列出对应 §2 表格里 `bind_evidence.py` 的 8 个 D 类行号做硬对应 |
| 21（P2）| P1-A1.a 验收要求 `RuleGateVerdict` 字段命名与"本文档 §3"一致，但 §3 实际是 flag 清单（见目录）；真正字段契约在 P1-A1.a 正文字段表；review 时找不到权威对照 | 验收改引用为"与**本节'具体改动'字段表**一致"，并把字段清单完整列出（`action` / `cause` / `reason` / `reasoning_path` / `warning` / `target_risk_level` / `confidence_floor` / `target_finding_type` / `suppressed_reason`）做自洽 |
| 22（P2）| P1-A1.d 的 `SANITIZE_WORDING` 仍写"具体 wording 载荷由 util 构造并放 `reasoning_path` 或新字段 `wording_payload`，如字段不够本 commit 内补进 `RuleGateVerdict` 命名字段即可"；但 P1-A1.e apply 映射已拍板 `SANITIZE_WORDING → 调 _sanitize_strong_issue_wording(finding)` 不消费 payload；残留开放口径会误导工程师扩 dataclass 或构造无用字段 | 删除 `wording_payload` / "本 commit 内补进 RuleGateVerdict 字段"等表述；明文："util 不构造 payload；调用方直接调 `_sanitize_strong_issue_wording(finding)`；**不得**扩 dataclass 加 `wording_payload`" |

### v10（2026-04-24）—— 摘要层对齐 v9 协议

| # | codex 九审意见 | 本版修订 |
|---|---|---|
| 17（P1）| P1-A1.a 正文要求新建 `qc_verifier/_actions.py` 作为 `RuleGateVerdict.action` 唯一常量源，但"需要新增的文件"表格**漏列**；任务单其他处把每个 task 的文件边界写得很硬，工程师严格按表 staged 会让 `_actions.py` 的 ownership 归属模糊，甚至被切到其他 commit | P1-A1.a "需要新增的文件"字段显式补入 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2/backend/app/qc_verifier/_actions.py`（v10 补列标注） |
| 18（P2）| v9 拆了 `check_info_check_policy` 后实际是 6 个 util；但 P1-A1.a 具体改动里仍写"占位五个 util 签名"、§5 总验收仍写"共 5 个 util"；数量口径未跟上 v9 拆分，容易在派工/commit 核对/reviewer 摘要里漏掉新 util | （1）P1-A1.a "占位五个 util 签名" → "占位**六个** util 签名"，附 v9 拆分说明。（2）§5 总验收"包内至少 3 个模块 / 共 5 个 util" → "至少 **4** 个模块（加 `_actions.py`）/ 共 **6** 个 util（加 `check_info_check_policy`）"。 |
| 19（P2）| 依赖图 §6 的 B/C 节点标题仍用 v2 协议的 "mutation 回传" / "读 mutation 调本地 helper"；正文和硬规则已收口到 action-based，摘要层落后会在口头同步/reviewer 转述时把团队拉回旧协议 | 依赖图 B/C 节点改为：<br>B = `P1-A1.b check_evidence_integrity 实装（返回 action-based verdict）`<br>C = `P1-A1.c bind_evidence 接线（按 verdict.action 分发副作用）` |

### v9（2026-04-24）—— info_check 拆独立 util 保执行顺序

| # | codex 八审意见 | 本版修订 |
|---|---|---|
| 16 | v8 把 `check_rule_applicability` 同时绑定到 L346-L353 info_check hard gate 和 `_correct_label_mismatch` 内 A 类；真实执行顺序是 **Step 5 `_correct_label_mismatch` → Step 6 info_check**，但 P1-A1.e 要求在 Step 5 内多次调 util；只要 `rule_type == 'info_check'`，Step 5 第一次调用就会命中 info_check 分支把 hard gate 提前执行，打乱原顺序。"纯 finding-local、无 phase 参数" + "多处复用同一 util" 二者不能共存 | （1）P1-A1.a 占位 util 列表**新增** `check_info_check_policy(finding) -> RuleGateVerdict`，独立于 `check_rule_applicability`。（2）P1-A1.d `check_rule_applicability` **缩 scope**：只覆盖 L498-L506 / L509-L511 / L515-L539（整个 `_correct_label_mismatch` 内部的 A 类），**不再**覆盖 L346-L353；`check_info_check_policy` 独立实装 L346-L353 的 info_check hard gate（内部精准复刻真实代码的嵌套 if：只有 `issue` / `insufficient` 走 template；其他 type + high risk 走 risk clamp；非 info_check 直接 `PASS_THROUGH`）。（3）P1-A1.e **Step 5 调 `check_rule_applicability`**（只覆盖 `_correct_label_mismatch`），**Step 6 调 `check_info_check_policy`**（覆盖 info_check hard gate）；两次调用位置与真实代码顺序严格对齐，**不得**合并或提前。（4）新单测 `test_qc_verifier_info_check_policy.py` 独立验证 info_check util 四分支（非 info_check / info_check + issue/insufficient / info_check + 其他 type + high risk / info_check + 其他 type + 非 high risk）。测试命令补入。 |

### v8（2026-04-24）—— state 幽灵引用、跨 commit 验收矛盾、漏跑 helper 单测

| # | codex 七审意见 | 本版修订 |
|---|---|---|
| 13（P1）| P1-A1.e 调用 `_apply_rule_gate_verdict(finding, verdict, state.setdefault("warnings", []) if state else None)` 但 `postprocess_findings(findings)` 是纯函数，拿不到 `state`；工程师按单照做会直接卡"state 从哪来" | helper 签名改为两参 `(finding, verdict) -> None`——`state_warnings` 幽灵参数删除。当前 finding_postprocess.py A/B/C 类 guard 真实副作用**不含** warnings append（warnings 语义只在 bind_evidence_node，走 P1-A1.c 节点内直写，不经本 helper）。三个主调函数的调用点统一为 `_apply_rule_gate_verdict(finding, verdict)` |
| 14（P2-1）| P1-A1.d 一边说"finding_postprocess.py 本 commit 零 diff，清理留给 P1-A1.e"，一边验收要求"regex 常量只出现在 `qc_verifier/` 包内"——本 commit 无法同时满足（旧定义还在原文件） | P1-A1.d 验收改为"regex 常量在 `qc_verifier/` **落地**；旧定义**暂不删**，两份**并存**合法；清理留 P1-A1.e"。单 commit 可验状态，跨 commit 约束拆到 P1-A1.e |
| 15（P2-2）| P1-A1.e 的"需要新增的文件"已把 `test_apply_rule_gate_verdict.py` 补入、验收也把它当 helper 覆盖面，但"测试方式"字段仅跑 `test_finding_postprocess_after_extraction`——helper 单测即便未写也不会在按单执行时暴露 | 测试命令扩为 `python3 -m unittest backend.tests.unit.test_finding_postprocess_after_extraction backend.tests.unit.test_apply_rule_gate_verdict -v`，helper 覆盖面强制进派工跑盘 |

### v7（2026-04-24）—— 引入模块内 `_apply_rule_gate_verdict` 解 apply 路径与 grep 验收冲突

| # | codex 六审意见 | 本版修订 |
|---|---|---|
| 12 | v6 的 P1-A1.e action → 副作用映射表要求在 `finding_postprocess.py` 里 apply `finding["_reclassified_from"] = ...` 和 `finding["_insufficient_indicator"] = True`，但同一节的验收又 grep "`_reclassified_from =` / `_insufficient_indicator = True` 在本文件零命中"；字面落地，工程师在本文件里写 apply 会踩 grep，不写又违背 action→副作用映射表 | （1）在 `finding_postprocess.py` 顶部 private helper 区**新建模块内私有 helper** `_apply_rule_gate_verdict(finding, verdict, state_warnings=None) -> None`，作为**全部** action → 副作用的唯一执行点。（2）`postprocess_findings` / `_correct_label_mismatch` / `_recover_needs_plan_from_reasoning` 的调用模式统一收敛为 `verdict = ...; _apply_rule_gate_verdict(finding, verdict)`，**不得**直接写派生字段。（3）验收从 "grep 零命中" 收窄为 "grep 命中**仅**落在 `_apply_rule_gate_verdict` 函数体行号范围内"（`_insufficient_indicator = True` 命中 = 1；`_reclassified_from = ` 命中 ≤ 2；三个主调函数内均零命中）。（4）新增单测 `test_apply_rule_gate_verdict.py` 独立验证 helper 每个 action 分支的 apply 行为。 |

### v6（2026-04-24）—— 补齐 `_correct_label_mismatch` 前半段 A 类抽离边界

| # | codex 五审意见 | 本版修订 |
|---|---|---|
| 11 | v5 的 §2 guard 清单和 P1-A1.d/e 只覆盖 `_correct_label_mismatch` **后半段**（L515-L539）和 L502-L503 risk 降级片段；**漏掉前半段** L498-L506 的两条真实 issue-downgrade 分支（`issue + _COMPLIANT_KEYWORDS` / `issue + _NEEDS_PLAN_KEYWORDS`）以及 L509-L511 的 `needs_plan + _INSUFFICIENT_INDICATORS` tag 语义。P1-A1 交付后 finding_postprocess.py 仍残留这三段内联 A 类 guard，违反"抽离 finding_postprocess A/B/C 类 guard"的任务目标 | （1）§2 guard 清单插入 3 条真实 branch（L498-L503 / L504-L506 / L509-L511），并把 L502-L503 的 risk 降级标为 L498-L503 的**嵌套副作用**（不再作为独立 B 行）。（2）P1-A1.a `_actions` 枚举补 `TAG_INSUFFICIENT_INDICATOR`。（3）P1-A1.d `check_rule_applicability` 具体改动补 3 条映射：L498-L503 → `DOWNGRADE_TO_NEEDS_PLAN`（条件式 `target_risk_level`）；L504-L506 → `DOWNGRADE_TO_NEEDS_PLAN`（`target_risk_level=None`，elif 顺序严格遵守）；L509-L511 → `TAG_INSUFFICIENT_INDICATOR`。（4）regex 迁移清单补 `_COMPLIANT_KEYWORDS` / `_NEEDS_PLAN_KEYWORDS` / `_NON_COMPLIANT_INDICATORS` / `_INSUFFICIENT_INDICATORS` / `_STRONG_ISSUE_IN_NEEDS_PLAN` / `_INSUFFICIENT_IN_ISSUE`（即 `_correct_label_mismatch` 依赖的全部 regex）。（5）P1-A1.e 接线扩到 L498-L506 和 L509-L511；删除清单补这两段；action → 副作用映射表补 `TAG_INSUFFICIENT_INDICATOR → finding["_insufficient_indicator"] = True`。（6）验收 grep 清单扩：`_COMPLIANT_KEYWORDS.search` / `_NEEDS_PLAN_KEYWORDS.search` / `_NON_COMPLIANT_INDICATORS.search` / `_INSUFFICIENT_INDICATORS.search` / `_STRONG_ISSUE_IN_NEEDS_PLAN.search` / `_INSUFFICIENT_IN_ISSUE.search` / `_insufficient_indicator = True` / `_reclassified_from = ...` 在 `finding_postprocess.py` 零命中；git diff `-` 行数下限从 70 提到 90 |

### v5（2026-04-24）—— info_check 双口径 + CLAMP_RISK 方向歧义 + 真实字段名修正

| # | codex 四审意见 / 自发现 | 本版修订 |
|---|---|---|
| 8 | P1-A1.d 的 info_check 分支**双口径**：前半句映射到 `DOWNGRADE_TO_NEEDS_PLAN, target_finding_type=None`，紧接的"语义注"又说应用 `APPLY_INSUFFICIENT_TEMPLATE`，工程师无从选择 | 删除前半句。info_check 分支**仅**返回 `action=APPLY_INSUFFICIENT_TEMPLATE, reason='信息核查项不产出问题判定', cause='policy_blocked', target_risk_level='medium'`，与真实代码 L346-L353 一一对应 |
| 9 | `CLAMP_RISK + risk_cap` 无法同时表达 L481 `low→medium`（floor 抬升）和 L502/L530/L538 `high→medium`（cap 降压）两个**方向相反**的写入；v4 的 apply 规则"仅当 current >= risk_cap 时写回"会让 L481 的 low 永远抬不起来 | 重命名为 `SET_RISK_LEVEL`；字段改为 `target_risk_level: Optional[str]`；**判定条件移到 util 内部**（util 先检查 `risk_level in ('low', 'high')` 并按 `on_recovery` 决定；命中才返回 `SET_RISK_LEVEL`）；apply 段变为**无条件覆盖** `finding["risk_level"] = verdict.target_risk_level`。单测新增"low→medium 与 high→medium **两个方向**都能工作"的边界断言 |
| 10（自发现） | v4 `CLAMP_CONFIDENCE_FLOOR` apply 写的是 `finding["confidence"]`，真实代码 L484-L485 的字段名是 `finding["confidence_score"]` | 全局把 apply 字段名改为 `finding["confidence_score"]`；util 内判定条件同样改为 `float(finding.get('confidence_score') or 0.0)` |
| 协议补完 | `RuleGateVerdict.risk_cap` 字段被 `target_risk_level` 取代 | 单测 + 验收 checklist 额外禁止 `verdict.risk_cap` 断言（dataclass 已无此字段） |
| v4 分发表小 bug | v4 `UPGRADE_TO_ISSUE` / `DOWNGRADE_TO_NEEDS_PLAN` 的 apply 漏写 `finding["_reclassified_from"]`（真实代码 L520/L530/L538 会写） | 在 action → 副作用映射表补 `_reclassified_from` 写入 |
| v4 `SANITIZE_WORDING` apply 粗糙 | v4 说"按 verdict 命名字段把 wording payload 写回 reasoning_path/recommendation"，真实代码是调 `_sanitize_strong_issue_wording(finding)` 这个本模块 helper | 直接规定 `SANITIZE_WORDING → 调 _sanitize_strong_issue_wording(finding)` |

### v4（2026-04-24）—— 协议统一：d/e/g 切齐 action-based

| # | codex 三审意见 | 本版修订 |
|---|---|---|
| 7 | v3 虽然在 P1-A1.a 把 `RuleGateVerdict` 切到 action-based，但 P1-A1.d "mutations 回传" / P1-A1.e "按 verdict.status/verdict.mutations apply" / P1-A1.g `RuleGateVerdict(status=None, mutations={...})` 全都仍用旧协议，会让工程师在接口层打架 | d/e/g 三节全部改写为 action-based：<br>• d：util 返回 `action ∈ {APPLY_INSUFFICIENT_TEMPLATE / UPGRADE_TO_ISSUE / DOWNGRADE_TO_NEEDS_PLAN / SANITIZE_WORDING / CLAMP_RISK / CLAMP_CONFIDENCE_FLOOR / PASS_THROUGH}`；单测断言 `verdict.action` 不断言 `status/mutations`<br>• e：在 `postprocess_findings` 引入统一的 `action → 副作用` 映射表；每个 action 精确对应一段 apply 代码<br>• g：`RuleGateVerdict(action=PASS_THROUGH, cause='er34_applicable')` / `RuleGateVerdict(action=SUPPRESS, suppressed_reason=...)`，零 `status` / 零 `mutations` 构造 |
| 协议补完 | v3 `_actions` 枚举里少 `SUPPRESS`（ER-34 需要） | P1-A1.a 枚举补 `SUPPRESS` |
| 硬约束补完 | d/e/g 单测可能被旧心智诱导断言 `verdict.status` / `verdict.mutations`，但 dataclass 无此字段，测试会 AttributeError | d/e/g 具体改动 + 验收 checklist 显式禁止断言 `verdict.status` / `verdict.mutations` |

### v3（2026-04-24）—— 对 v2 的 2 条 P1 意见修订 + 精度升级

| # | codex 意见 | 本版修订 |
|---|---|---|
| 5 | `bind_evidence` blocked 副作用的真实字段是 `finding["blocked"]=True` + `flags["blocked"]=True`，**不是** `status='blocked'` / `blocked_reason` | P1-A1.b/c 改写为：verdict 使用 `action=HARD_BLOCK` / `HARD_BLOCK_WITH_WARNING`；调用方 apply 严格复刻 `finding["blocked"]=True` + `flags["blocked"]=True` 真实写入；验收标准 grep 检查"不得出现 `finding["status"]='blocked'`" |
| 6 | `_apply_insufficient_template` 真实设 `finding_type='insufficient'`，**不是** `'insufficient_info'` | P1-A1.c 测试断言更正为 `finding_type == "insufficient"`；验收 grep 增加"不得出现 `insufficient_info` 断言误植" |
| 精度升级 A | v2 对 bind_evidence L50-L135 的"5 判定块"描述过于粗糙，真实有 **8 个 branch** | §2 表格扩写为 8 行真实 branch；L107-L117 soft degrade 明确**不调** `_apply_insufficient_template`；L127-L134 source-single 亦**不调** |
| 精度升级 B | v2 用 opaque `mutations: dict` 装副作用指令，调用方需猜 key 语义 | `RuleGateVerdict` 改为 **`action: str` discriminator** 模式；新建 `qc_verifier/_actions.py` 模块导出所有合法 action 常量；调用方 switch/case 分发，字段名静态可验 |
| 精度升级 C | `check_evidence_integrity` 签名若只吃 `evidence_spans + runtime_options + kb_available_doc_count`，util 内需重新计算 `has_kb_evidence` / `kb_scope` / `kb_candidate_count` / `kb_selected_doc_count`，依赖 evidence_item schema | 签名改为调用方**预计算**后把 KB 特征作为 keyword arg 传入；util 纯判定、零 evidence schema 依赖 |

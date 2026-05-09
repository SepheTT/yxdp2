# Contracts Implementation Order — 跨契约实施顺序

> 状态：**aligned-with-TermsLock-v1（第 21 轮 scope-map 收口，2026-05-09）**
> 日期：2026-05-09
> 来源：第 13 轮 codex review 缺失内容补充——"缺一份跨契约 implementation order"
> 依赖：所有 8 份契约 + `_TermsLock-v1.md`
>
> ⚠️ **第 16 轮 reviewer 锁定**：本文档**受 `_TermsLock-v1.md` 约束**。
> - **步骤数**：实际 9 步（Step 0' / 0.5 / 1 / 2 / 2.5 / 2.7 / 3 / 4 / 5）；遗留旧 Step 0 块和 MRS-0 引用 Step 0 必须按 9 步重写
> - **feature flag 四处显式落地**（TermsLock §7）：每个 flag 必须在 config.py 字段、config.py 构造、features.py、frontend api.ts 四处落地；§5 flag 列表必须同步触面
> - **double endpoint 同步**（TermsLock §8）：cell preview 触面 4 处 Literal 同步

---

## §0 Scope Map：9 Step 与 v3 Phase 的关系（开工前必须读）

**SSOT plan 路径**：`tasks/skill-platform-capability-ppi-creator-ui-plan-v3-2026-05-08.md`。同目录 v0/v1/v2 仅作历史版本；任何实施引用不得省略 `-v3-` 中缀。

本文档的 **9 Step 不是完整 v3 roadmap**。它是把 v3 中最容易返工的 **Phase C + Phase D** 拆成可落地、可验收、可回滚的执行契约，目标是把 PPI 表格批量点评做到 **Pilot 可发布**。

| v3 Phase | 是否由 9 Step 覆盖 | 对应 Step | 说明 |
|---|---:|---|---|
| Phase A concept consolidation memo | 基本已吸收 | 无独立 Step | 已通过 v3 plan + TermsLock + contracts 固化；不作为代码实施 Step |
| Phase B UI 信息架构 & 入口 | 部分覆盖 | Step 0' / Step 4 的局部 UI | 仅覆盖能力矩阵只读入口、cell preview、Pilot banner / 水印等 Pilot 必需 UI；任务型首页、字段 i18n、维护入口去重不在 9 Step 内 |
| Phase C Product Capability Registry + Creator 骨架 | 覆盖 | Step 0' | ProductRegistry V1、Creator stub、dry-run、runtime_adapter 注册 |
| Phase D 表格批量点评 | 覆盖 | Step 0.5 - Step 5 | LaunchInputValidator、LaunchContract、Snapshot、Workflow、Report、Evidence、PPI parser/engine、验收 |
| Phase E Skill Creator UX 完善 | 不覆盖 | Step 5 之后 | LLM intent、完整 Creator UX、5 个真实需求验收；依赖 Pilot 反馈 |
| Phase F PPI 0508 资产审计与重建 | 不覆盖 | Phase E 之后 | 用完整 Creator UX 重建/替换历史 PPI 0508 资产 |

**完成口径**：
- 9 Step 完成 + MRS-5/MRS-6 通过 = **PPI 表格批量点评 Pilot 可发布**。
- 9 Step 完成 **不等于完整 v3 完成**；完整 v3 还需要 Phase B 剩余 UI IA + Phase E + Phase F。
- 不做 MRS-5 只能叫内部 alpha，不能叫 Pilot。

**Pilot 发布硬门槛（MRS-5）**：
- cell preview endpoint + RBAC + audit 必须上线；
- UI 必须能从 finding 点击回 Excel cell preview；
- Pilot banner / 导出报告水印必须上线；
- 报告只有 cell evidence 但用户不能核验 = 假上线，禁止对外称 Pilot。

**Feature flag 口径**：
- Step 2.5（workflow topology stub）和 Step 2.7（report schema）没有独立 flag，这是有意取舍：它们作为 dormant infra 合入。
- 用户可触达入口统一由 `FEATURE_CLINICAL_TABLE_BATCH`（Step 4）打开；该 flag 关闭时，table batch UI 入口隐藏，误触发必须 fail-closed，不得 fallback 到旧 PDF/clinical_case 路径。
- 若实施中发现 Step 2.5 / 2.7 对现有路径产生运行时风险，必须回到 TermsLock 先增 flag，再改实现。

**PPI demo skill 生成口径**：
- Step 0' 只实现 Creator stub / dry-run / `create_skill_from_plan` 能力，可用测试 fixture 或未发布草稿验证写入链路；
- Step 0' **不创建真实可用的 `ppi_table_batch_v1` demo skill**，避免和 Step 4 双 bootstrap；
- Step 4 使用 Step 0' 已实现的 Creator 路径创建或升级真实 `ppi_table_batch_v1` vertical skill，并完成真实 Excel 端到端验收。

---

## §1 目的

三份契约各自定义清楚了，但实施时如果顺序错，会出现：
- 改了 EvidenceItem 但 SelectedSkillSnapshot 还没冻结 product_id → guardrail 不知道是不是 PPI
- 改了 LaunchContract 但 router 没切 → router 仍走旧 _resolve_runner_scope
- 改了 SelectedSkillSnapshot retry 但 LaunchContract 还没派生进去 → 新 run 缺 launch_contract

本文档定义**最小可运行 slice (MRS)** + **9 步实施顺序**（Step 0' / 0.5 / 1 / 2 / 2.5 / 2.7 / 3 / 4 / 5），每步都可独立验收，破坏性最小。

---

## §1.5 第 15 轮 reviewer 关键判断（重排顺序）

第 15 轮 review 指出三份运行时契约只是"PPI table-cell 运行时补丁包"，不是 Skill 平台能力重构。reviewer 推荐顺序：

> ProductRegistry/Creator skeleton → runtime_adapter/launch contract → workflow topology → table report schema → evidence/table_cell → PPI parser/engine

本节按此顺序重排。**Step 0' 从 runtime_adapter 注册升为 ProductRegistry/Creator skeleton + runtime_adapter 注册**——理由是 Creator skeleton 是平台抽象的根，先有它才有产品维度。

新增 4 份高层契约（见 `tasks/contracts/`）：
- `ClinicalTableBatchWorkflow.md` — graph 拓扑契约
- `TableBatchReportSchema.md` — 批量结果模型
- `ProductRegistryAndCreator.md` — 产品能力矩阵 + Creator V1 stub
- `ClinicalRuleAsset.md` — KB 指南 vs 规则资产边界

## §2 实施顺序（**9 步**，第 15 轮重排 + 第 18 轮 P0-6 修订）

### Step 0': ProductRegistry V1 + Creator skeleton + runtime_adapter 注册（**~1 周**，第 15 轮 P0-3 升级为 Step 0'）

**为什么放最前**：reviewer 第 15 轮判断——平台抽象的根。先有 ProductRegistry / Creator skeleton，PPI 才能作为 first consumer 跑过去；否则 PPI 是手工 vertical，不解决"下次创建 skill 仍搞不清平台能力"的根问题。

**子任务**（参 `ProductRegistryAndCreator.md` §4）：
- W1-W2 ProductRegistry V1 entries（9 个产品）
- W3-W4 SkillCreationPlan + dry_run_planner stub（无 LLM）
- W5 create_skill_from_plan
- W6 GET /api/v1/skill-platform/products + POST /api/v1/skill-platform/dry-run
- W7 frontend types + UI stub

**runtime_adapter 注册（含在 Step 0' 内）**：
- backend/app/schemas/skills.py:32 RuntimeAdapter Literal 加 clinical_table_batch
- backend/app/services/skill_service.py:55 ALLOWED_RUNTIME_ADAPTERS
- frontend/src/lib/api.ts RuntimeAdapter union
- launch_contract_service _resolve_runner_scope 加 clinical_table_batch → "case"

**Step 0' 出口**：
- `dry_run_skill_plan(intent="PPI 表格规则筛查", hint={"product_id": "clinical_table_batch_review"})` 返回有效 plan
- create_skill_from_plan 可在测试 fixture / 未发布草稿中写入 skill_versions，且含完整 authoring_bundle_json（三轴齐全）；**不发布真实 ppi_table_batch_v1 demo skill**
- GET /api/v1/skill-platform/products 返回 9 个 entry
- 系统识别 clinical_table_batch runtime_adapter

**风险**：Creator stub 是 V1（无 LLM），实施时如果想直接做 LLM 会膨胀；严格守住 V1 范围


**为什么必须先做**：契约多处假设 `clinical_table_batch` runtime_adapter 已存在，但实测后端 allowlist + Pydantic Literal + 前端类型 + publish gate 全部不识别 → 任何后续 Step 都会被这层卡住。

**子任务（一次闭合）**：

| # | 文件 | 改动 |
|---|---|---|
| 0.1 | `backend/app/schemas/skills.py:32` `RuntimeAdapter` Literal | 加 `"clinical_table_batch"` |
| 0.2 | `backend/app/services/skill_service.py:55` `ALLOWED_RUNTIME_ADAPTERS` | 加 `"clinical_table_batch"` |
| 0.3 | `backend/app/services/skill_service.py:142` 校验逻辑 | 自动通过（依赖 0.2）|
| 0.4 | `frontend/src/lib/api.ts` RuntimeAdapter union type | 加 `"clinical_table_batch"` |
| 0.5 | `backend/app/services/skill_normalizer/publish_gate.py` | NL gate 仍仅识 `clinical_case`；新 `validate_clinical_table_batch_publish` 仅识 `clinical_table_batch`；其他 raise（dispatch by runtime_adapter，第 11 轮 P1-E + 第 12 轮 P0-α）|
| 0.6 | Creator 可选项 / SkillCreationPlan schema | 列入 dropdown / Literal |
| 0.7 | `backend/app/services/launch_contract_service.py` `_resolve_runner_scope` | 已识别 clinical_case / clinical_event；加 `clinical_table_batch → "case"`（第 11 轮 §3.3）|

**Step 0' runtime_adapter 子集出口**：
- 新建 skill 时可选 `runtime_adapter="clinical_table_batch"`
- skill_service.create_skill / update_skill 接受新值
- 前端类型校验通过
- publish gate dispatch 正确（NL / table_batch / 其他 raise）
- Creator output 可用 clinical_table_batch；真实 PPI demo skill 落点仍在 Step 4

**风险**：低；纯枚举扩展。但 0.7 改 launch_contract_service `_resolve_runner_scope` 是 Step 1 W1 的依赖。

### Step 0.5: LaunchInputValidator + ClinicalRuleAsset 边界 + PPI yaml bootstrap（**~1 周**，第 19 轮 P0 收口）

**为什么前置**：文件类型 / 数量 / 大小校验必须在 graph 外 fail-fast；rule_assets 与 KB 文档绑定也必须在 publish gate 前讲清楚。否则 Step 1 LaunchContract v2 派生出来了也没有可信消费点。

**子任务**（参 `ClinicalRuleAsset.md` §6）：
- W0 新建 `backend/app/services/launch_input_validator.py`，实现 `validate_launch_input_files()`；接入 `/skill-runs`、`/reviews` 创建、retry 三处，case file upload 不接入（上传时无 skill 上下文）
- W1 launch_contract_service 加 needs_kb_docs / generates_rule_assets 派生
  - 仅派生 Step 0.5 publish gate 需要的 3 个字段；完整 v2 派生、router 切换、result_surface 留到 Step 1 W1-W5，不抢跑。
- W3 编写 PPI 五维 yaml + DDI yaml（5 个 yaml 文件）
- W4 bootstrap yaml → rule_assets 表

**Step 0.5 出口**：
- 上传 pdf 跑 table_batch skill → 422 invalid_file_type；上传 2 个 xlsx → 422 too_many_files；retry 旧 run 也重新校验原 file_ids
- rule_assets 表含 ≥5 条 PPI 规则（实测列：rule_id / capability_type / scope / severity / rule_card_json TEXT；TermsLock §3.1）
- 每条 rule 在 rule_asset_sources 表至少 1 条 kb_doc_id 指向已 bound KB doc（KB 绑定不在 rule_assets 自身列）
- PPI 7 个指南 KB 文档 bound to skill（沿用现有 KB binding 机制）
- launch_contract.needs_kb_docs / needs_rule_assets 派生正确

### Step 1: LaunchContract v2 派生 + router SSOT（**~1 周**）

**为什么先做**：是另两份契约的依赖（SelectedSkillSnapshot 嵌入 LaunchContract；EvidenceItem 通过 launch_contract.needs_kb_docs 决策 retrieve 路径）。

**子任务**：
- LaunchContract-v2.md W1-W5：launch_contract_service v2 派生 + validate_v2 + result_surface 加 table_batch_report
- LaunchContract-v2.md W10：skill_run_router_service 改读 _launch_contract（P0-2）
- LaunchContract-v2.md W11：skill_config_service deprecation shim（P1-8 M5）
- LaunchContract-v2.md W12：case_runner_resource_service 切换（P1-8 M6）

**Step 1 出口**：
- 现有所有 skill 调用 `infer_launch_contract` 返回 v2 字段（含 9 个新字段）
- router 路由决策走 _launch_contract.runner_scope（不漂移）
- 现有 chart_qc / NL skill 路径完全不破坏（retry / e2e 跑通）
- run_contract 与 launch_contract dual 期开始（M5 deprecation shim 启用）

**风险**：W10 router 改动是高风险——必须充分测试现有 chart_qc / 用药点评类 skill 的入口路由

### Step 2: SelectedSkillSnapshot v1 冻结 + retry 继承（**~1 周**）

**为什么第二**：依赖 Step 1 的 launch_contract（嵌入 authoring_bundle_snapshot.launch_contract）。

**子任务**：
- SelectedSkillSnapshot-v1.md W1：_resolve_selected_skill_snapshots 扩展 v1 字段（含调 infer_launch_contract）
- SelectedSkillSnapshot-v1.md W2：bootstrap demo skill 写 runtime_adapter + authoring_bundle_json
- SelectedSkillSnapshot-v1.md W6+W7：retry 继承契约（P0-1 必加）
- SelectedSkillSnapshot-v1.md W3：backfill v0→v1 脚本

**Step 2 出口**：
- 新建 run（非 retry）走 _resolve 写 v1 snapshot
- retry 复制原 snapshot（不重派生）→ publish 新版本后 retry 老 run 不漂移
- 历史 v0 run 走 backfill 升 v1 或 retry blocked
- preload_skill_config 节点（v3 plan §5.1 新建）能从 selected_skills_json 读 launch_contract

**风险**：retry 路径改动影响所有 review_run retry——必须覆盖 chart_qc / 用药点评 retry 实测

### Step 2.5: ClinicalTableBatchWorkflow 拓扑（**~1 周**，第 15 轮 P0-1）

**为什么先于 Evidence**：graph 拓扑是 evidence 流转的载体；先有拓扑才有 evidence 在哪些节点流过。

**子任务**（参 `ClinicalTableBatchWorkflow.md` §7）：
- W1 workflow.py 加 dispatch 第 4 路 + 新 conditional edges
- W2 GraphState 加 8 字段
- W3-W8 6 个新节点骨架（先 stub 不做实现，e2e 仅验证拓扑可达）
- W9-W11 现有节点 runtime_adapter 兼容修订

**Step 2.5 出口**：
- preload_skill_config → route_input_kind → parse_table（stub） → ... → run_prescription_review_engine（stub）→ retrieve_evidence → bind_evidence → ... → generate_table_batch_report（stub）→ finalize 全链路可达
- chart_qc / NL skill 路径完全不破坏（dispatch 不漂移）
- 真实 PPI Excel 不能跑通（节点是 stub）；但拓扑 e2e tests 全过

### Step 2.7: TableBatchReportSchema（**~3 天**，第 15 轮 P0-2）

**子任务**（参 `TableBatchReportSchema.md` §7）：
- W1 generate_table_batch_report 节点完整实现
- W2 review_runs.analysis_result_json 写入路径
- W4 PDF 导出格式
- W5 frontend RunReport 渲染

**Step 2.7 出口**：
- generate_table_batch_report 输出符合 schema 的 dict
- PDF / UI 渲染按 patient 分组
- V0 文案审查 grep CI 通过（不含禁止字眼）
- 容量约束生效（5000 行 / 500 患者 / 50MB / 60 秒上限）

### Step 3: EvidenceItem v2 / table_cell 5 层流转（**~1.5 周**）

**为什么第三**：依赖 Step 2 的 product_id / runtime_adapter（guardrail 按 runtime_adapter 分流）+ Step 1 的 launch_contract.needs_kb_docs（决定 retrieve 路径）。

**子任务**：
- EvidenceItem-v2-table_cell.md W1：DDL 加 provenance_json
- EvidenceItem-v2-table_cell.md W2：evidence_utils 把 table_cell 归 _CASE_SOURCE_KINDS（**关键 P0-3**）
- EvidenceItem-v2-table_cell.md W3-W4：tools/bind_evidence + _persist_findings 加 table_cell 路径
- EvidenceItem-v2-table_cell.md W5-W6：bind_evidence merge + retrieve_evidence append
- EvidenceItem-v2-table_cell.md W7：engine 输出 _evidence_candidates
- EvidenceItem-v2-table_cell.md W8a/W8b/W8c：guardrail 三处真实落点（P0-4）
- EvidenceItem-v2-table_cell.md W9-W10：preview endpoint + audit access_type

**Step 3 出口**：
- table_cell evidence 走完整 5 层流转
- guardrail 现有分层 gate 不削弱（chart_qc 路径完全不变）
- shared-safe 自动剔除 table_cell（PHI 不泄露），**双保险**（主防线 bind/persist 强写 source_scope="case" + 辅防线 shared-safe 改读 normalize）
- guardrail 写 finding["blocked"]=True（**第 14 轮 P0-3**：不写 status="blocked"，与 _persist_findings:624 持久化语义对齐）
- cell preview 通过现有 `/{run_id}/document-sources/{source_kind}/{source_id}/meta` endpoint 扩展；download 对 table_cell 禁止（不返回原 xlsx）
- audit 走现有 `record_review_document_access`（**第 14 轮 P1-9**：access_type Literal 加 table_cell_*，不走 operation_audit_log）
- synthetic/stub table batch e2e 跑通：finding 含 ≥1 table_cell + ≥1 kb_chunk；真实 PPI Excel 留到 Step 4

**风险**：W5-W6 是高风险（影响所有 finding 路径）——必须覆盖现有 chart_qc retry 实测；table_batch 分支必须旁路 `assess_findings_with_llm`

### Step 4: PPI parser/engine/preset 实现（**~3-4 周**）

**为什么最后**：前 7 步是平台能力 + 拓扑 + schema，PPI 是这些能力的第一个 producer/consumer。reviewer 第 15 轮 P1-7 强调："Step 3 仅验 infra stub，真实 Excel e2e 放到 Step 4"。

**子任务**：
- v3 plan Phase D-α 全集（去掉已在 Step 0'-3 完成的 stub）：
  - D.4 parsing/table_parser/ 模块（合并单元格还原 + 多行表头 + cell provenance）
  - D.5 6 类归一逻辑（drug_class / dose / frequency / route / duration / indication）
  - D.6 extract_table_facts 完整实现（替换 Step 2.5 stub）
  - D.7 ppi_prescription_facts_v1 preset
  - D.8 prescription_review_engine V0（替换 Step 2.5 stub；按 §ClinicalRuleAsset.md §4.3 emit finding 含双源 evidence）
  - D.9 ppi_table_batch_v1 demo skill JSON（**第 21 轮收口**：使用 Step 0' 已实现的 Creator 路径创建/升级真实 vertical skill，不手工 build；不得在 Step 0' 双 bootstrap）
- v3 plan Phase D-β publish 配置（沿用 Step 0.5 yaml + Step 1 publish gate）
- v3 plan Phase D-γ UI（cell preview / Pilot banner）+ V0 文案审查

**Step 4 出口**：
- 真实 PPI Excel 0508 端到端跑通
- 五维事实展示（不输出临床判断）
- Pilot banner / 报告水印 / V0 文案审查全过
- finding 双源 evidence（table_cell + kb_chunk）guardrail 全过
- 含 MRS-5 四条 Pilot 发布硬门槛（参 §3）：cell preview endpoint / UI 点击核验 / RBAC / table_cell_preview audit

### Step 5: 验收 + 临床合理性层占位（**~1.5 周**）

**子任务**：
- v3 plan §8.1 解析层 11 项金标集 + 真实 Excel 跑通
- v3 plan §8.2 临床合理性层占位 README
- 三份契约 land checklist 全过
- v3 plan 第 9-13 轮 land checklist 全过

**Step 5 出口**：
- 解析层全过 → Pilot 状态可发布
- 临床合理性层留空 → 待临床方加入升 supported
- MRS-5 四条 Pilot 发布硬门槛完成验收；否则只能标记内部 alpha，不得标记 Pilot

---

## §3 最小可运行 slice (MRS)（**第 14 轮 P0-4 修订：Pilot 发布门槛**）

**第 14 轮 P0-4 关键决策**：原 MRS 写"不含 cell preview"且声称"Pilot 可发布"——这是矛盾。临床药师无法核验处方原文证据 = 假上线。MRS 必须含 cell preview / RBAC / audit，否则**不叫 Pilot 可发布**，只叫"内部验收"。

如时间不允许 6 步全做，**最小可运行 slice** 顺序：

| MRS 优先级 | 子任务 | 累计估时 | 出口 |
|---|---|---|---|
| MRS-0 | Step 0' runtime_adapter 注册子集 | 0.5 周 | 系统识别新 runtime_adapter |
| MRS-0.5 | Step 0.5 LaunchInputValidator + rule asset bootstrap | +1 周 = 1.5 周 | 输入文件 fail-fast；PPI 规则资产与 KB 绑定可校验 |
| MRS-1 | Step 1（LaunchContract v2） | +1 周 = 2.5 周 | 现有 skill 不破坏；router 不漂移 |
| MRS-2 | Step 2 W1 + W6 + W7（基础冻结 + retry 继承）| +1 周 = 3.5 周 | retry 不漂移；snapshot 含完整三轴 |
| MRS-3 | Step 3 W1-W7（DDL + evidence_utils + persist + bind merge + retrieve append + engine）| +1.5 周 = 5 周 | provenance_json 落地；shared-safe 自动剔除 table_cell；synthetic finding 含双源 evidence |
| MRS-4 | Step 4 D.4 + D.5 + D.6 + D.7 + D.8 + D.9 | +3 周 = 8 周 | 真实 PPI Excel 端到端 graph 跑通；五维事实展示 |
| **MRS-5（Pilot 发布硬门槛）** | **Step 3 W9 + W10（cell preview endpoint + audit）+ Step 4 cell preview UI + Pilot banner / 报告水印** | **+1.5 周 = 9.5 周** | **临床药师可核验 cell evidence**；audit 完整链；Pilot 可对外发布 |
| MRS-6 | Step 5 验收 | +1.5 周 = 11 周 | §8.1 11 项金标全过；Pilot 正式可对外发布 |

**Pilot 发布硬门槛（第 14 轮 P0-4 必含）**：
- ✅ 报告含 cell evidence + KB rule reference
- ✅ UI 可点击 cell evidence 跳回原 Excel cell（preview API 上线）
- ✅ RBAC 限定 run owner / admin 才可看 cell preview
- ✅ audit 写入 table_cell_preview；preview 不再额外写 access_type=meta
- ❌ "报告有单元格证据，但用户不能核验" = 假上线 = **不允许 Pilot**

如果不做 MRS-5，对外只能叫"内部 alpha 验收"，不能叫 Pilot。

MRS 不含（仍推后）：Phase B 剩余 UI 信息架构（任务型首页 / 字段 i18n / 维护入口去重）、Phase E Creator 完善、Phase F PPI 0508 重建、临床合理性层金标集。

---

## §4 关键依赖链

```
LaunchContract v2 派生（Step 1）
  ├── 被嵌入 authoring_bundle_snapshot（Step 2 _resolve）
  ├── router 走 _launch_contract.runner_scope（Step 1 W10）
  └── needs_kb_docs 决定 retrieve 路径（Step 3 retrieve_evidence）

SelectedSkillSnapshot v1（Step 2）
  ├── 冻结 product_id / runtime_adapter（用于 §3 guardrail / §6.6 RBAC）
  ├── retry 继承 _inherited_selected_skills_snapshot（防漂移）
  └── 嵌入 launch_contract（来自 Step 1）

EvidenceItem v2（Step 3）
  ├── 通过 GraphState 读 runtime_adapter（Step 2 注入）
  ├── 通过 GraphState 读 launch_contract（Step 2 嵌入 + Step 3 preload）
  └── shared-safe 通过 evidence_utils source_scope 自动剔除（无依赖，独立生效）

PPI Vertical（Step 4）
  ├── 依赖 Step 1-3 全部到位
  └── 第一个 LaunchContract / Snapshot / EvidenceItem v2 consumer
```

---

## §5 部署 + 回滚策略

### 5.1 feature flag 包住每步

| flag | 包住范围 | 默认 |
|---|---|---|
| `FEATURE_PRODUCT_REGISTRY_V1` | Step 0' ProductRegistry / Creator stub / 三轴绑定（TermsLock §7） | Step 0' 上线后 enabled |
| `FEATURE_LAUNCH_INPUT_VALIDATOR` | Step 0.5 LaunchInputValidator service-layer 单一入口（TermsLock §13） | Step 0.5 上线后 enabled |
| `FEATURE_LAUNCH_CONTRACT_V2_INFER` | Step 1 W1-W5（contract v2 派生 + router 切换）| Step 1 上线后 enabled |
| `FEATURE_SELECTED_SKILL_SNAPSHOT_V1` | Step 2 W1（_resolve 写 v1 字段）| Step 2 上线后 enabled |
| `FEATURE_RETRY_INHERIT_SNAPSHOT` | Step 2 W6-W7（retry 继承）| Step 2 上线后 enabled（独立 flag 防回滚） |
| `FEATURE_EVIDENCE_ITEM_V2_TABLE_CELL` | Step 3 全部 | Step 3 上线后 enabled |
| `FEATURE_CLINICAL_TABLE_BATCH` | Step 4 PPI vertical | Step 4 上线后 enabled |
| `FEATURE_CLINICAL_TABLE_BATCH_LLM_DIMS` | Step 5 临床方 onboard 后 | **永久 False**（v3 plan §11 P1-vii）|

合计 **8 个 flag**（与 TermsLock §7 锁定数量对齐：原本第 17 轮 §7 锁定 7 flag；本轮加 LaunchInputValidator 后变 8。TermsLock §7 同步更新）；每个 flag 必须 4 处显式落地（config.py 字段声明 + 构造 / features.py payload / frontend api.ts FeatureFlags type；TermsLock §7.2）。

**Step 2.5 / Step 2.7 flag 取舍**：这两步没有专属 flag，作为 dormant infra 与 schema/report renderer 能力合入；真正用户入口由 Step 4 的 `FEATURE_CLINICAL_TABLE_BATCH` 控制。若任一 dormant 改动影响现有 chart_qc / NL / ordinary review 路径，必须停下补独立 flag，不得继续推进 Step 4。

### 5.2 dual-mode 期管理

- Step 1 deprecation shim：M5 skill_config_service 同时返回 run_contract + launch_contract，一个 release 周期后删 run_contract
- Step 2 v0/v1 dual：v0 run 强制 backfill 或 immutable；retry 前只读取 backfill 后的 frozen snapshot，不在 retry 过程中 lazy patch
- Step 3 evidence dual：现有 chart_qc / NL skill evidence 路径完全不变；PPI table batch 走新路径

### 5.3 回滚剧本

| 出错点 | 回滚 |
|---|---|
| Step 1 router 改坏 | 关 FEATURE_LAUNCH_CONTRACT_V2_INFER；router 走 v1 _resolve_runner_scope |
| Step 2 retry 改坏 | 关 FEATURE_RETRY_INHERIT_SNAPSHOT；临时禁用 review_run retry 或让 retry fail-closed，直到修复继承逻辑；不得回退到 live _resolve 重派生 |
| Step 3 evidence 改坏 | 关 FEATURE_EVIDENCE_ITEM_V2_TABLE_CELL；retrieve_evidence / bind_evidence 走 v1 覆盖路径 |
| Step 4 PPI 跑不通 | 关 FEATURE_CLINICAL_TABLE_BATCH；UI 入口隐藏；现有 review_runs 不影响 |

---

## §6 跨契约 reviewer 重点

每步 land 前必须做的 cross-contract review：

**Step 1 land 前**：
- LaunchContract v2 派生在所有现有 skill_versions 上是否生成有效 contract（不 raise）？
- router 切换后 chart_qc / 用药点评等路径 e2e retry 是否完全等同 v1？

**Step 2 land 前**：
- v1 snapshot 在所有现有 skill 上写入完整字段（不缺 product_id / runtime_adapter）？
- retry 老 v1 run 100 次：selected_skills_json 完全不变？
- v0 run retry 时 blocked + 正确 error 码？

**Step 3 land 前**：
- 所有 PHI 过滤器（grep `source_scope.*case`）自动剔除 table_cell（不需改任一过滤器代码）？
- 现有 chart_qc finding 数 / evidence 数 / downgrade reason 与 v1 完全一致？

**Step 4 land 前**：
- 真实 PPI 0508 Excel 端到端跑通（不是手控样本）？
- 五维事实展示文案 grep 不含临床判断字眼？

**Step 5 land 前**：
- §8 解析层 11 项金标集全过（产品负责人标）？
- §8 临床合理性层占位 README 显式留空？
- Pilot banner / 报告水印 / release notes 三处显式标记？

---

## §6.6 第 15 轮 codex review 重排汇总

第 15 轮判断：三份运行时契约只是"PPI table-cell 运行时补丁包"，不是 Skill 平台能力重构。reviewer 推荐补 4 份高层契约 + 重排顺序。

**新建 4 份高层契约**：
1. `ClinicalTableBatchWorkflow.md` — graph 拓扑契约（445 行）：dispatch 第 4 路 / 6 新节点 / GraphState 8 字段 / blocked 路径
2. `TableBatchReportSchema.md` — 批量结果模型（350 行）：3 层嵌套 schema / V0 文案规范 / 容量约束 / 持久化策略
3. `ProductRegistryAndCreator.md` — 产品能力矩阵（230 行）：9 个 V1 entry / Creator V1 stub（无 LLM）/ PPI 走 Creator 路径
4. `ClinicalRuleAsset.md` — KB 指南 vs 规则资产边界（260 行）：三层概念（KB Doc / Rule Asset / DSL Bundle）/ publish gate 双绑定校验

**Implementation Order 重排**（第 15 轮 P0 + P1-7）：

| 顺序 | 步骤 | 估时 |
|---|---|---|
| Step 0' | ProductRegistry V1 + Creator skeleton + runtime_adapter 注册 | ~1 周 |
| Step 0.5 | LaunchInputValidator + ClinicalRuleAsset 边界 + PPI yaml bootstrap | ~1 周 |
| Step 1 | LaunchContract v2 派生 + router SSOT | ~1 周 |
| Step 2 | SelectedSkillSnapshot v1 冻结 + retry 继承 | ~1 周 |
| Step 2.5 | ClinicalTableBatchWorkflow 拓扑（节点 stub）| ~1 周 |
| Step 2.7 | TableBatchReportSchema | ~3 天 |
| Step 3 | EvidenceItem v2 / table_cell 5 层流转 | ~1.5 周 |
| Step 4 | PPI parser/engine/preset 完整实现 | ~3-4 周 |
| Step 5 | 验收 + Pilot 发布门槛 | ~1.5 周 |

**总估时**：约 12.5-14.5 周（第 19 轮把 LaunchInputValidator 明确并入 Step 0.5，增加约 2-3 天；其余仍靠 Step 0' / 2.5 / 2.7 stub 路径控制范围）

**关键反转**：
- Step 0' 加 ProductRegistry / Creator skeleton — 之前所有轮都没把这个放最前
- Step 2.5 拓扑先于 EvidenceItem — 之前 Step 3 把 evidence 放在 PPI 之前
- Step 4 PPI 真实实施 — 不再混在 Step 3（reviewer P1-7 修正）

## §6.5 第 14 轮 codex review 修订汇总

第 14 轮 review 在第 13 轮基础上又抓出 12 项硬伤；本轮已逐条修订到三份契约 + Implementation-Order：

**P0（4 项）**：
1. **retry inherited snapshot 不走 RuntimeOptions**（SelectedSkillSnapshot v1 §4.4.1）：改为 retry tuple 独立返回值 + create_review_queued 显式 keyword argument，绕过 Pydantic schema
2. **Step 0 runtime_adapter 注册全链**（Implementation-Order §2 Step 0 新增）：allowlist + Literal + 前端类型 + publish gate + Creator 选项 + launch_contract_service 派生，2-3 天前置
3. **guardrail blocked 语义对齐**（EvidenceItem v2 §5.0 + §5.4）：写 finding["blocked"]=True（不是 status="blocked"）；G2 在 G3 之前的真实节点顺序
4. **MRS Pilot 发布硬门槛**（Implementation-Order §3）：MRS-5 必含 cell preview / RBAC / audit；不做就只叫"内部 alpha 验收"，不叫 Pilot

**P1（5 项）**：

5. **needs_rules 拆分全链同步**（LaunchContract v2 §2.2 / §3.7 / §4.1 / §5.3 / §6.1 + SelectedSkillSnapshot v1 §2.2 / §3.2）：删 4 处残留，统一 uses_legacy_rule_reasoner / needs_rule_assets
6. **table_cell source_kind 方案收口**（EvidenceItem v2 §2.2 / §4.6 / §6.2 / §7.1 W2）：仅"归 _CASE_SOURCE_KINDS"一个方案；不新建 _TABLE_CELL_SOURCE_KINDS
7. **shared-safe 加 fail-closed 双保险**（EvidenceItem v2 §5.7）：bind/persist 主防线强写 source_scope="case" + shared-safe 辅防线改读 normalize
8. **历史 backfill skill_version_id NULL 是主场景**（SelectedSkillSnapshot v1 §6.3）：非失败边界，按 skill_id 反查 latest 派生
9. **cell preview / audit 用现有 meta endpoint**（EvidenceItem v2 §6.6.1 / §6.6.2）：扩展 /{run_id}/document-sources/{source_kind}/{source_id}/meta（不新建 /source/）；download 对 table_cell 禁止；扩展 record_review_document_access access_type Literal（不走 operation_audit_log）

**P2（3 项）**：

10. _resolve_launch_contract → infer_launch_contract 全文清理（SelectedSkillSnapshot v1）
11. demo skill 数量"6 个"→"现有 3 个 JSON + bootstrap 硬编码"（LaunchContract v2 多处）
12. source_id 表格行裸 sheet_name → b64u 编码（EvidenceItem v2 §3.1）

## §7 不在范围

- Phase E Creator 完善（依赖 Step 4 完成后）
- Phase F PPI 0508 重建（依赖 Step 4 完成后）
- Phase B 剩余 UI 信息架构：任务型首页 / 字段 i18n / 维护入口去重（Step 0' 仅做能力矩阵只读入口；Step 4 仅做 Pilot 必需 UI）
- 第二个 vertical（抗凝表格批量）验证 - 留待 Step 5 后另起 task
- 临床方加入后五维金标集补齐 + LLM_DIMS flag 启用（Phase H）

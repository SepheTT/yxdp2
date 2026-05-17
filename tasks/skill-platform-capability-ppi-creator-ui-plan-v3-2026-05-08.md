# Skill 平台 product_type 收束与表格批量点评试点（v3）

> STATUS: partial predecessor / reference for `tasks/skill-platform-unified-entry-resource-readiness-plan-2026-05-11.md` v15.  
> Unified-entry v15 supersedes this document for entry/resource/readiness governance; keep v3 as PPI creator/productization history.

> 日期：2026-05-08
> 版本：v3（基于 v2 + 7 轮 codex review + Phase A0 PoC 5 份报告综合修订）
> 前置阅读（**强制**）：
> - `tasks/skill-platform-capability-matrix-as-of-2026-05-08.md`（事实矩阵 ground truth）
> - `tasks/poc-reports/poc-phase-a0-summary-2026-05-08.md`（PoC 综合报告，含 §0 全部 codex 修正）
> - `tasks/poc-reports/poc1-route-decision.md`（runtime_adapter 路由）
> - `tasks/poc-reports/poc2-cell-provenance.md`（真实 PPI Excel + 6 类归一字段）
> - `tasks/poc-reports/poc3-case-input-contract.md`（case scope 输入校验 5 处触面）
> - `tasks/poc-reports/poc5-privacy-audit-baseline.md`（隐私 / 审计基础设施）
> - `tasks/skill-platform-capability-ppi-creator-ui-plan-v2-2026-05-08.md`（v2 修订前版本）
> - `tasks/skill-platform-capability-ppi-creator-ui-plan-v0-2026-05-08.md`（原 plan）

范围：Skill 平台用户面收束 + 新 product_type 增量 + Creator 编译器化 + 表格批量点评 driving case
**不在范围**：病历审核 vertical 内部架构（chart-qc-v2 系列）

## §0 修订历史

### v0 → v1（自审）
删 v0 第三层概念、删 PPI 误读论据、加金标 + 真实 Excel + 量化阈值、7 Phase → 5 Phase。

### v1 → v2（基于 reviewer 评审）
P0 全收：Product Capability Registry / route_input_kind / clinical_table_batch_review 触面 / demo_skills 不当 SSOT；P1/P2 大部分收。

### v2 → v3（基于 PoC + 七轮 codex review 收敛）

| 修订源 | 内容 |
|---|---|
| **PoC-1**（route decision） | §5.1 路径 (c) GraphState 加 runtime_adapter；触面 4 项（含 retry/replay 兼容） |
| **PoC-2**（cell provenance） | §5.4 必须新建 `parsing/table_parser/`（v2 立场反转）；§5.6 PPI facts 字段 A 表格原列 + **B 6 类归一字段**；§5.8 V0 必须做合并单元格还原 + 多行表头识别 + 算法分层 |
| **PoC-3**（case input） | §5.2 触面 5 项（含 ingest_case REVIEW_TYPE_SET + parse_pdf xlsx）；积极发现：case_runner_resource_service 已解析 table_ids，可复用 |
| **PoC-5**（privacy audit） | §5.10 不复用 audit_service.py（仅查询），必须新建 operation_audit_log_service；arq 框架仅清理任务可复用 |
| **综合 §3** | 触面清单 17 → **26 项**（PoC 新增 9 项 = PoC-1 4 + PoC-3 5）；估时 13-15 周 → **15-18 周** |
| **七轮 codex review** | 文档一致性收敛（§0 / §1.1 / §3 / §3.3 / §6.3 / §8 等多处去除冲突）|
| **第 8 轮 codex review（设计层）** | §5.1 Graph 顺序矛盾 / §5.3 cell provenance 路径矛盾 / §5.9 evidence schema 缺口 / §7 NL publish gate 阻断 / 触面漏 6 项 / patient_facts dict→list 偷渡 / 金标集需临床方 |
| **第 8 轮收敛** | 触面 26 → **32 项**（preload_skill_config + ReviewType + api.ts + publish_gate + provenance_json + clinical-pending 占位）；估时 15-18 周 → **17-20 周**；金标集拆两层（§8 重写） |
| **第 9 轮收敛** | 触面 32 → **约 43 项**（输入模型 P0-A run-scoped + run_prescription_review_engine 接线 + bootstrap + capability_catalog 5 step + pipeline_contracts + skill_config_service 分支 + UnifiedSkillRunPage + data_table_service owner + facts_contract_validator anyOf + operation_audit_log 全套 + config/features/audit/library API + RunReportEvidence + PilotStatusBanner + worker.py 等）；估时 17-20 周 → **19-23 周**；产品输入模型确定为 run-scoped Excel upload |
| **第 10 轮收敛** | **平台抽象重置**：三轴分离（review_type / runtime_adapter / product_type），砍 ReviewType Literal 扩展和 frontend ReviewType type sync；P0-γ 证据绑定主链回接（run_prescription_review_engine → retrieve_evidence → bind_evidence → assess_findings）；P0-δ provenance_json 持久化路径对齐；P0-β V0 输出范围紧缩（不输出 LLM 临床建议，三 LLM 维度 disabled）；P1-A Creator 骨架前置到 Phase C；P1-D run preview 边界从 library.py 迁出到 runs.py；P1-E publish gate 不校验 input_files；触面 ~43 → **~46 项**（净 +3：D.20-D.26 加 7 - D.0 ReviewType 砍 2 - 复用 1）；估时 19-23 周 → **20-24 周** |
| **第 11 轮收敛** | **执行契约闭合 + 文档机械清理**：P0-i 全文清理 17 处 clinical_table_batch_review 残留（仅 product_id 语境保留）；P0-ii product_id SSOT 决策（写 authoring_bundle_json，不加 DDL 列）；P0-iii table_cell evidence merge 契约（bind_evidence 不 replace，按 source_kind 分流）；P0-iv preload snapshot 严格化（禁 fallback 到 live，历史 run 缺 snapshot blocked）；P1-v skill_dsl_bundle 取数路径修正（bundle[review_type].rules 不是 bundle.rules）；P1-vi launch_contract 复用现有基础设施（不新建 input_contract，5 字段扩展）；P1-vii LLM_DIMS flag 进 rollout 四层验收 + V0 文案统一"规则命中 / 需药师复核"；P1-viii 路径修正 /skill-runs/ 不是 /runs/；P2 Phase D 拆 4 子阶段（D-α/β/γ/δ）；触面 ~46 → **~48 项**（净 +2）；估时 20-24 周不变 |
| **第 12 轮收敛（v3 封顶为方向草案）** | **v3 状态从"实施 plan"转为"方向草案"，第 12 轮后冻结**。最小修复：P0-i preload snapshot 自相矛盾统一禁 fallback；P0-ii launch_contract 迁移完整闭合（demo JSON / publish gate / 前端 UnifiedSkillRunPage:375 / launch_contract_service:23 共 4 处）；P0-iii evidence model 触面补 2 项（tools/bind_evidence.py:105 + evidence_utils.py:11）；P1-4 graph 伪代码修正（review_type→review_types / strategy_review→generate_report）；P1-5 Phase D-α 起步前置 demo skill bootstrap + snapshot fixture；P1-6 V0 重命名 "PPI 表格规则筛查 Pilot / 药师复核工作台"；P2 路径修正（publish_gate 实际在 services/skill_normalizer/ / UnifiedSkillRunPage 在 skill-run/ 子目录）；§12/§13 残留删；触面 ~48 → **~50 项**；估时 20-24 周不变。**关键决策**：v3 不可作为执行基线，必须先抽出 3 份独立执行契约文档（SelectedSkillSnapshot v1 / LaunchContract v2 / EvidenceItem v2-table_cell）才可进 Phase D 实施 |

### v3 修订（第 8 轮 codex review 后，6 个设计决策已拍板）

1. **P0-1 Graph 顺序**：新增 `preload_skill_config` 节点在 ingest_case 之后，让 parse_table 能拿到 column_mapping / data_source（详见 §5.1 重写）
2. **P0-3 table_ids 路径**：parse_table **重新解析原始文件**（用 openpyxl 含 cell provenance），不复用 case_runner_resource_service 的扁平输出
3. **P0-4 evidence schema**：复用 `source_kind="table_cell"` + 加 1 列 `provenance_json TEXT` 装 row/sheet/col/raw_value/merged_from（详见 §5.9）
4. **P1-2 publish gate**：clinical_table_batch_review 走**新建独立 publish gate**，不动 publish_gate.py:111 NL gate（详见 §7）
5. **P1-3 patient_facts**：新增 GraphState 字段 `table_patient_facts: list[dict]`，旧 patient_facts dict 不动
6. **P1-4 金标集**：拆两层验收——解析层产品标 ≥80%（不阻塞），临床合理性层留空待临床方加入（详见 §8 重写）

### v3 不动的 v2 章节（PoC 未直接覆盖，待 v3 实施时独立审视）
- §3 与 chart-qc-v2 边界（§3.2 白名单已扩展为本轮新增触面）
- §4 Product Capability Registry schema
- §6 UI 收束三步
- §7 SkillCreationPlan 决策协议主体（§7.4 publish gate 部分已大改）
- §9 资产分类（含 replaced_by DDL）
- §11 Rollout & feature flags

### v3 大改章节（第 8 轮 codex 6 决策落地）
- §5.1 graph 顺序重写（P0-1 preload_skill_config）
- §5.2 触面清单 32 项（第 8 轮）→ 约 43 项（第 9 轮）→ 约 46 项（第 10 轮）→ **约 48 项（第 11 轮终版，加 launch_contract 扩展 + bind_evidence merge + LLM_DIMS 四层 - input_contract 假触面）**
- §5.4 写 state["table_patient_facts"]（P1-3）
- §5.9 evidence schema + provenance_json 列（P0-4）
- §7.4 新建独立 publish gate（P1-2）
- §8 验收策略拆两层：解析层（产品标，阻塞）+ 临床合理性层（待临床方，不阻塞）（P1-4）
- §10 Phase D 估时 9-11 周（第 8 轮）→ 11-13 周（第 9 轮）→ **12-14 周（第 10 轮终版）**；总估时 17-20 周 → 19-23 周 → **20-24 周（第 10 轮终版）**

### v3 第 12 轮修订（**封顶为方向草案 + 最小修复**）

> 第 12 轮 reviewer 关键判断：
> > "v3 已经可以作为方向草案，但还不应该进实现。真正的下一步不是继续扩 plan，而是先把三份执行契约钉死。"

**v3 状态变更**：从"演进中的实施 plan"转为 **方向草案（direction draft）**，第 12 轮后**冻结**，不再扩章节。

**v3 不可作为执行基线**——必须先抽出三份独立的执行契约文档：
1. **`tasks/contracts/SelectedSkillSnapshot-v1.md`**（待新建）：扩展 selected_skills_json schema 的 immutable fields，包括 product_id / runtime_adapter / authoring_bundle_snapshot；冻结规则；retry/replay 行为；历史 run 兼容策略
2. **`tasks/contracts/LaunchContract-v2.md`**（待新建）：在现有 launch_contract 基础上扩展 5 字段（accepted_file_types / runner_scope / result_surface / requires_upload / max_files_per_run）；launch_contract_service 派生逻辑；publish gate 校验项；migration plan from skill_config.run_contract 到 launch_contract（涉及 demo JSON / 前端 / 后端三层）
3. **`tasks/contracts/EvidenceItem-v2-table_cell.md`**（待新建）：source_kind=table_cell 的 evidence 完整 schema；retrieve_evidence / bind_evidence / evidence_utils / tools/bind_evidence 全链路 merge 契约（不 replace）；guardrail 强制条款；与现有 KB/CASE 的兼容性

只有这三份契约 v1/v2/v2 的 review 都过了，才进 Phase D 实施；否则继续扩 v3 章节没有意义。

**第 12 轮最小修复**（P0 契约矛盾 + P2 机械错，不加新方向）：

P0:
1. **P0-i preload snapshot 自相矛盾**：plan 一边说"只读 selected_skills_json"，另一边步骤又写"查 skills + skill_versions"+ 历史 fallback；统一为**仅 snapshot，禁所有 live 查询和 fallback**——已与 §5.13 / §5.15 决策一致，但 §5.1 实施步骤 4 + §10 D.1 需同步删除"历史 fallback"表述
2. **P0-ii launch_contract 迁移没闭合**：demo JSON 仍写 skill_config.run_contract / publish gate 仍校验 run_contract.supports_case_upload / 前端 UnifiedSkillRunPage.tsx:375 直接读 skillConfig.run_contract / launch_contract_service:23 不接受 table_batch_report——**全链 4 处迁移**必须 SelectedSkillSnapshot v1 + LaunchContract v2 同时定义后才动；v3 §5.16 / §5.11 demo / §7.4 publish gate 全部标"待 LaunchContract v2 收敛后再终稿"
3. **P0-iii evidence model 是小迁移不是改两节点**：retrieve_evidence.py:724/964 直接覆盖 _evidence_candidates / bind_evidence_node:34 pop 后 replace finding["evidence"] / **tools/bind_evidence.py:105 source 解析只识 kb/case** / **evidence_utils.py:11 evidence validity 只识 KB/CASE**——后两个触面 v3 §3.2 漏，必须补；这是 EvidenceItem v2 文档的范围

P1:
4. **graph 伪代码过时**：§5.1 / §5.6 伪代码读 `state.get("review_type")` 但实际 GraphState 是 `review_types: list[str]`（state.py:19）；§5.6 graph 接线说 `aggregate_findings → strategy_review` 但实际是 `aggregate_findings → generate_report`（workflow.py:413）——本轮直接修
5. **Phase D 拆分顺序仍不可执行**：D-α 出口"真实 Excel e2e 跑通"必须前提 demo skill bootstrap + selected_skills_json snapshot fixture，但这两项放在 D-β——**移到 D-α 起步**
6. **V0 产品命名需更克制**：V0 仍叫"PPI 处方批量点评"暗示完整临床判断；reviewer 建议改 **"PPI 表格规则筛查 Pilot / 药师复核工作台"**——本轮改文案

P2 机械错：
- 白名单错路径：`backend/app/graph/nodes/publish_gate.py` → 实际 `backend/app/services/skill_normalizer/publish_gate.py`
- 白名单错路径：`frontend/src/components/UnifiedSkillRunPage.tsx` → 实际 `frontend/src/components/skill-run/UnifiedSkillRunPage.tsx`
- §12 残留 input_contract 表述（P1-vi 已砍）
- §13 残留"按 review_type 分流" 与正文"按 runtime_adapter 分流"冲突
- demo JSON / facts contract 重复 key

### v3 第 11 轮修订（codex review，**执行契约闭合**——7 项硬伤修正）

第 10 轮把方向修对（三轴分离 / 证据链回接 / V0 不输出临床建议），但 reviewer 在 plan 落地维度找出 7 处"概念写对了，执行契约没闭合"硬伤。本轮**不加新方向**，只把已定方向的契约 nail down。

**7 项修正**（按 reviewer 推荐执行顺序）：

1. **P0-i clinical_table_batch_review 全文清理（17 处残留）**：plan 已说"clinical_table_batch_review 不能进 review_type，沿用 ppi_medication_review"，但 demo JSON `applicable_review_type: "clinical_table_batch_review"`（line 839）/ facts contract `applicable_method_type: "clinical_table_batch_review"`（line 555）/ Phase F 重建语 / Pilot banner 文案多处仍写。**只保留 product_id 语境**，review_type/method_type/applicable_*_type 全替换为 ppi_medication_review。当前代码 `ingest_case.py:11` REVIEW_TYPE_SET 已有 ppi_medication_review，没 clinical_table_batch_review

2. **P0-ii product_id 运行时 SSOT（最易返工硬伤）**：banner / publish / report 都按 product_id 判断，但 `skills` / `skill_versions` 表**无 product_id 字段**（database_pg.py 实测），`selected_skills_json` 也不冻结 product_id（review_service.py:1605）。**决策方案 C（推荐）**：product_id 写入 `skill_versions.authoring_bundle_json`，`selected_skills_json` 冻结时一并冻结 product_id + runtime_adapter；不加 DDL 列。bootstrap 写 demo skill 时同时写 authoring_bundle_json.product_id

3. **P0-iii table_cell evidence merge 契约**：bind_evidence.py:34 直接 `finding["evidence"] = bind_evidence(...)` 替换原 evidence。engine 放的 table_cell evidence 必须经此节点不丢失。**决策契约**：engine 写入 `finding["_evidence_candidates"]` 时混合 (table_cell + retrieve 后的 kb_chunk 占位)；bind_evidence 内部按 source_kind 分流——`table_cell` 直接 pass-through（已有 row/sheet/col/raw_value），`kb_chunk` 走原有 KB binding 逻辑；最终 finding["evidence"] = merge 后全集；**强制 guardrail 校验**非 insufficient finding 同时含 table_cell ≥1 + kb_chunk ≥1（缺一 → blocked）

4. **P0-iv preload snapshot 严格化（禁 fallback）**：plan 一边说"不读 live"（line 330）一边写"查 skills+skill_versions"（line 342）+ 历史 fallback。**决策**：`selected_skills_json` 扩展 schema 必须冻结 `authoring_bundle_snapshot`（含 column_mapping / parser_preset / launch_contract）；preload_skill_config **仅**从 snapshot 读，**禁** fallback 到 live skill_versions 或 latest 版本；历史 run 缺 snapshot → blocked，提示用户重新发起 run（不允许半路升级 schema）

5. **P1-v skill_dsl_bundle 取数路径**：plan 写 `skill_dsl_bundle.get("rules")` 但实际是 `skill_dsl_bundle[review_type] = dsl`（load_skill_version.py:810）。**决策**：run_prescription_review_engine 从 `skill_dsl_bundle.get(state["review_type"])`（PPI 走 `ppi_medication_review`，与轴 1 一致）取该 review_type 的 DSL 后再读 rules；多 skill 情况下按 `state["selected_skill_id"]` 选当前 skill 的 DSL

6. **P1-vi launch_contract 复用而非新建**：plan 借 `authoring_bundle_json` 暂存 input_contract（line 1343），但代码已有 `default_launch_contract_json` (skills:266) + `launch_contract_json` (skill_versions:355) + `launch_contract_service.py:50` 派生逻辑。**决策**：不新增 input_contract 概念；扩展 launch_contract 加 `accepted_file_types` / `runner_scope` / `result_surface` / `requires_upload` 字段；launch_contract_service 派生逻辑同步扩展；publish gate 校验改读 launch_contract（不读 run_contract.supports_case_upload 这个 plan 自造字段）

7. **P1-vii LLM_DIMS flag 进 rollout + V0 文案统一**：
   - `FEATURE_CLINICAL_TABLE_BATCH_LLM_DIMS` 加进 §11 flag list + `Settings` + `/features` API + 前端 gating + 报告 export check
   - V0 文案统一"**规则命中 / 需药师复核**"（不用"违例 / 与规则不符 / 不合理"等隐含判断字眼）
   - DDI YAML 的 `clinical_action` 字段在 V0 输出层**不渲染**（保留 yaml schema，输出层 gate by FEATURE_CLINICAL_TABLE_BATCH_LLM_DIMS=False 时仅展示 rule_id / source_doc_id / version，不展示 clinical_action / mechanism）

**P2 文档一致性**：§8 / §9.3 / Phase F 残留 review_type=clinical_table_batch_review 表述同步替换；state["files"] 多文件策略补；B 阶段对 C.1 product_registry API 契约依赖明示

**第 11 轮净影响**：
- 触面变化：触面 ~46 → ~48（加 launch_contract 扩展、authoring_bundle.product_id 写入、bind_evidence merge 路径精确化；减 input_contract 假触面）
- 估时：20-24 周不变（本轮不加新功能，仅契约闭合 + 文档清理）
- **本轮要求**：reviewer 提的 7 项必须都过完，否则进 Phase D 时会反复返工

### v3 第 10 轮修订（codex review，**平台抽象重置**——10 项决策 + 减 2 触面）

**核心拍板（三轴分离，本轮最重要）**：

> 之前 8 轮 / 9 轮一直在堆触面，**没回到平台抽象**。本轮必须钉死三条独立轴，把 review_type / runtime_adapter / product_type 解耦：
>
> - **轴 1 - business_type / review_type**：业务/点评类型，回答"做什么业务问题"。例：`ppi_medication_review`、`anticoagulation_review`、`chart_qc_case_review`
> - **轴 2 - input_shape / runtime_adapter**：输入形态，回答"数据怎么进来"。例：`clinical_case`（PDF + 结构化）、`clinical_table_batch`（xlsx/csv 批量）、`free_text`
> - **轴 3 - product_type / user_product**：UI 用户面，回答"用户看到什么产品入口"。例：`表格批量点评`（=ppi_medication_review × clinical_table_batch）、`病例审核`（=chart_qc_case_review × clinical_case）
>
> **三轴是独立的，不能塞同一字段**。"PPI 表格批量"是 `ppi_medication_review`（业务）× `clinical_table_batch`（输入）× `表格批量点评`（产品入口）三轴乘积。这意味着：
> 1. **ReviewType Literal 不加 `clinical_table_batch_review`**——它是 input_shape 不是 business_type，下一个"抗凝 Excel 点评"不应该再加 review_type
> 2. demo skill `applicable_review_type` 改为现有业务类型（如 `ppi_medication_review`），**不是**新建一个 `clinical_table_batch_review`
> 3. 第 8 轮加的"D.0 ReviewType Literal 扩展 + frontend api.ts ReviewType payload 类型同步"两项触面**移除**——这两项是基于轴混淆产生的伪触面

**被砍触面（减触面，不是加触面）**：
- ❌ `backend/app/schemas/reviews.py` ReviewType Literal 扩展 → 不需要
- ❌ `frontend/src/lib/api.ts` ReviewType payload 类型同步 → 不需要（业务类型字段不变）
- ✅ 仍保留 `frontend/src/lib/api.ts` 加 RuntimeAdapter Literal + SkillRunCreateRequest field（input_shape 字段确实新增）

10 项决策：

**P0**
1. **P0-α 三轴分离**：拒绝把 input_shape（clinical_table_batch）塞进 review_type（业务类型）；demo skill applicable_review_type 改为 `ppi_medication_review`（现有业务类型），新增 axis 走 runtime_adapter 字段（详见 §4 / §5.11 重写）
2. **P0-β V0 输出范围紧缩**：V0 不输出 LLM 临床建议 / 改进建议 / 不合理原因——只输出 raw breakdown（处方数 / 患者数 / 重复用药命中数 / 用法用量违例数 / DDI 命中数）+ deterministic 规则触发详情（带 cell anchor + KB rule reference）。**适应证 / 药物选择 / DDI 解释**这三个 LLM 维度 **disabled** 直到临床方签核（详见 §5.12 / §8 重写）。这与 §8.2 的"留空待临床方"原则一致——不留空就不是 Pilot
3. **P0-γ table_batch 必须接回 KB bind/guardrail 主链**：run_prescription_review_engine 输出后**必须**走 retrieve_evidence → bind_evidence → assess_findings，不能直接跳到 aggregate_findings；bind_evidence 扩展支持 `source_kind="table_cell"` + `source_kind="kb_chunk"` 双校验（详见 §5.6 重写）
4. **P0-δ provenance_json 持久化对齐**：`workflow.py:643 _persist_findings` INSERT INTO evidence_links 必须加 `provenance_json` 列；从 `evidence["provenance"]` json.dumps 写入。仅改 DDL 不够（§3.2 触面 + §5.9 实施细节）

**P1**
5. **P1-A Creator 前置**：Phase E 不再等 Phase D 完成；Phase C 末尾 land Creator 骨架（capability matrix + dry-run planner stub），Phase D 第一个 vertical（PPI）就是 Creator 第一个 consumer，不是写完 vertical 再倒回来补 Creator（§10 重写 Phase 排序）
6. **P1-B preload_skill_config 快照一致性**：preload 必须基于 `selected_skills_json` 中冻结的 `skill_version_id` 读 `authoring_bundle_json` snapshot，**不**从 live skills/skill_versions 表读；retry/replay 必须保证读同一份 snapshot（§5.1 强化）
7. **P1-C gated_rules 来源补**：实测当前 workflow.py 没有 `gate_rules` add_node 接线（gated_rules 在生产 graph 中是空的）。run_prescription_review_engine 不能 `state.get("gated_rules")`；要么先在 workflow 加 `gate_rules` node（与 chart_qc 路径共用），要么直接读 `state["skill_dsl_bundle"]` 中的 rules（§5.6 重写 + 选定方案见决策处）
8. **P1-D run-scoped table preview 边界**：从 `library.py`（skill data table 域）改放 `backend/app/api/v1/runs.py`（review_run artifact 域，PHI 受控）；library 域不动（§3.2 + §6.4 重写）
9. **P1-E publish gate 概念修正**：`validate_clinical_table_batch_publish` **不**校验 `input_files`（runtime 字段，publish 时不可知）；改校验：`runtime_adapter == clinical_table_batch` + `run_contract.supports_case_upload == true` + `accepts_file_types ⊇ {xlsx,xls,csv}` + `column_mapping bound` + `facts_contract_preset bound` + `report_template_preset bound`（§7.4 重写）

**P2**
10. **P2-A 文档一致性**：§4.3 capability_catalog v3 +3 → +5 step；§5.2 残留 table_ids 触面表述删除；pipeline_contracts.py 路径改为 `backend/app/skills_runtime/pipeline_contracts.py`（实测路径，不是 services/skill_normalizer/）

### v3 第 9 轮修订（codex review，13 项产品输入模型 + 运行时接线 + 安全边界）

**核心拍板（P0-A 输入模型）**：
> PPI 处方 Excel = **run-scoped 上传文件**，**不**绑定为 skill data_source（skill_data_tables）。每次运行都是受控临床数据，不写为 skill 资产。
> Skill 端只配 column_mapping / parser_preset（编辑期），运行时输入走 input_files 标准 case scope upload 路径，识别 xlsx 后由 parse_table 处理。

13 项落地决策：

**P0**
1. **P0-A 输入模型**：处方 Excel 走 run-scoped input_files（标准上传），**不**走 skill-bound data table；skill 端只保 parser/column_mapping 配置（详见 §5.4 / §5.11 demo 字段重写 / §6.1 UI 文案）
2. **P0-B run_contract 分流**：`skill_config_service.normalize_skill_config:100` 必须按 runtime_adapter 加分支——`clinical_table_batch` 时 needs_case=False / supports_case_upload=True / accepts_xlsx_only=True，不被 case scope 默认值覆盖（§5.2 触面 + 详见 §5.4）
3. **P0-C graph 执行入口**：新增 `run_prescription_review_engine` graph node，挂在 `derive_skill_views` 后按 runtime_adapter 分流（与 artifact / rules_only / platform_then_rules 并列第 4 条 dispatch）；输入 `state["table_patient_facts"]` 批量列表（§5.1 + §5.6 重写）

**P1**
4. **P1-A run-scoped table 安全**：v3 范围内**不**依赖 skill_data_tables 走 PPI 路径，但 `data_table_service.list_skill_data_tables:247` 仍补 owner_user_id 过滤——这是 P1 安全基线（避免现存表被跨用户列出）（§3.2 + §5.10 触面）
5. **P1-B bootstrap 触面**：`bootstrap.py:611 PLATFORM_DEMO_SKILL_FILES` 加 `ppi_table_batch_v1.json`；`_ensure_platform_demo_skill:696` 写 `runtime_adapter="clinical_table_batch"`（§3.2 + D.9）
6. **P1-C catalog vs internal node**：capability_catalog 仅录 5 个用户面 step（ingest_table / parse_table / extract_table_facts / run_prescription_review_engine / generate_table_report）；internal routing（preload_skill_config / route_input_kind / synth_clinical_facts_for_table）**不**入 catalog；`pipeline_contracts.py` 加白名单（§3.2 + §5.2）
7. **P1-D operation_audit_log 触面**：`database_pg.py` 增 operation_audit_log 表 DDL + 索引；arq cleanup job + 查询 API + RBAC 全部列入 §3.2 / §5.10
8. **P1-E feature flags 落地**：`backend/app/core/config.py` Settings 加 5 个字段，`backend/app/api/v1/features.py` 暴露，前端 gating 接入（§3.2 + §11）
9. **P1-F UI 跳回单元格触面**：run-scoped table preview API + cell preview endpoint + report evidence renderer（消费 source_kind=table_cell + provenance_json）（§3.2 + §5.9 + 新增 §6.4）
10. **P1-G facts contract anyOf**：`required_facts` 不接受 `medications.dose_or_frequency_or_route_at_least_one` 这类伪字段；扩 facts_contract schema 支持 `{anyOf: [...]}` 表达式或拆字段 + runtime 校验规则（§5.6 重写 + §3.2 facts_contract_validator）

**P2**
11. **P2-A**：§5.1 图说明删 `clinical_event` 分支表述（router 实际把 clinical_event 路由到 general，不走 case path）
12. **P2-B**：`replaced_by_skill_id String NULL` → `VARCHAR(64) NULL`，原生 PostgreSQL DDL；考虑 FK to skills(skill_id)（§9.2）
13. **P2-C**：临床合理性层 Pilot 状态必须在 UI / release note / 报告水印**显式标**"临床方未签核"——纯文档承诺不接受（§8.0 强化）

## §1 北极星目标（不变）

```
用户描述需求
  -> Skill Creator 识别 product_type
  -> 自动选模板、tools、KB 绑定、输出格式
  -> 用户确认或微调
  -> 生成可试跑、可发布的 skill 框架
  -> 缺能力时明确阻断或提示
```

**关键约束**：不暴露技术词汇 / 不让用户面对一堆相似入口 / 不让用户创建出"看似可用但跑不通"的 skill / **严禁手控样本**——验收必须用真实数据 + 量化阈值 + 非工程师标注金标集。

## §2 概念体系（沿用 v2，要点重述）

### 2.1 现有事实层（事实矩阵 §1-§8）

| 层 | 概念 | 物理形态 | 当前规模 |
|---|---|---|---|
| 用户面 | （v3 新引入 product_type，仅 i18n + registry）| - | 9 product（v3 范围 1 P0 新加） |
| 业务方法 | method_type | `registry.py:_REGISTRY_ENTRIES` | 12 entry（8 canonical + 4 domain_variant） |
| 运行能力 | runtime_adapter | `skills.py:32-42 Literal` | 9 enum 值（v3 第 10 个 = `clinical_table_batch`） |
| graph step | capability_catalog | `_CATALOG` 23 条 | v3 追加 ingest_table / parse_table / extract_table_facts |
| 资产 | demo_skills + presets | `chart_platform/{demo_skills/, presets/}` | v3 新增 1 demo + 1 facts preset + 1 report template |

### 2.2 product_type = 用户面 + 能力声明的轻量层（不替代 method_type）

详见 §4。

### 2.3 demo_skills 不是模板拷贝源（事实矩阵 §7）

bootstrap 直接写 DB 的真实 skill。Creator 模板拷贝必须新建 `demo_skill_template_service.py`（详见 §7.3）。

## §3 与 chart-qc-v2 的边界（沿用 v2 §3）

### 3.1 chart-qc-v2 = 病历审核 product_type 实现路径

`chart_qc_case_review` method_type → 落地为 chart-qc-v2 7 层架构。详见 `tasks/chart-qc-v2-foundation-redesign-2026-04-22.md`。

### 3.2 v3 修改范围（白名单，**第 9 轮 codex 后再扩展**）

```
backend/app/schemas/skills.py                                    # RuntimeAdapter Literal 加 clinical_table_batch（input_shape 轴）
# ❌ backend/app/schemas/reviews.py ReviewType Literal 扩展 → 第 10 轮 P0-α 砍：clinical_table_batch 是 input_shape 不是 business_type，review_type 用现有 ppi_medication_review
backend/app/graph/state.py                                       # GraphState 加 runtime_adapter / table_patient_facts / preloaded_skill_config / per_patient_summary 字段
backend/app/graph/workflow.py                                    # 新增 preload_skill_config / route_input_kind / parse_table / extract_table_facts / synth_clinical_facts_for_table / run_prescription_review_engine 节点接线
backend/app/graph/workflow.py:_persist_findings (~line 643)      # **第 10 轮 P0-δ**：INSERT INTO evidence_links 加 provenance_json 列；从 evidence["provenance"] json.dumps 写入；仅改 DDL 不够
backend/app/graph/nodes/preload_skill_config.py                  # 新建（在 ingest_case 之后、route_input_kind 之前预加载 skill 配置）
backend/app/graph/nodes/route_input_kind.py                      # 新建（按 runtime_adapter 分流）
backend/app/graph/nodes/parse_table.py                           # 新建（PoC-2，cell provenance）
backend/app/graph/nodes/extract_table_facts.py                   # 新建（写 state["table_patient_facts"]）
backend/app/graph/nodes/synth_clinical_facts_for_table.py        # 新建
backend/app/graph/nodes/run_prescription_review_engine.py        # 新建（第 9 轮 codex P0-C：消费 state["table_patient_facts"]，输出批量 findings）
backend/app/graph/nodes/bind_evidence.py                         # **第 10 轮 P0-γ**：扩展支持 source_kind="table_cell" + "kb_chunk" 双校验（非 insufficient finding 必须两者都有）；现 bind_evidence 仅按 KB chunk 校验
backend/app/graph/nodes/retrieve_evidence.py                     # **第 10 轮 P0-γ + 第 12 轮 P0-iii**：retrieve_evidence.py:724/964 当前直接覆盖 _evidence_candidates，必须改 append；table_batch path 走 batch retrieve（按 finding 类型/规则查 KB），不 hardcode chart_qc 路径
backend/app/graph/tools/bind_evidence.py                         # **第 12 轮 P0-iii 新增触面**：line 105 source 解析只识 kb/case，必须加 table_cell 解析（v3 §3.2 之前漏）
backend/app/graph/nodes/evidence_utils.py                        # **第 12 轮 P0-iii 新增触面**：line 11 evidence validity 只识 KB/CASE，必须加 TABLE_CELL（v3 §3.2 之前漏）
backend/app/graph/nodes/ingest_case.py                           # REVIEW_TYPE_SET + files 校验
backend/app/graph/nodes/parse_pdf.py                             # 识别 xlsx 跳过或抛 blocked
backend/app/services/skill_normalizer/publish_gate.py            # 新增独立 gate validate_clinical_table_batch_publish（第 8 轮 codex P1-2，不改 NL gate；**第 12 轮 P2 路径修正**：实际在 services/skill_normalizer/，不在 graph/nodes/）
backend/app/services/review_service.py                           # 4 处修订：创建 / _resolve_selected_skill_snapshots / _build_workflow_state / 路由
backend/app/services/skill_run_router_service.py                 # _validate_case_request / _build_case_review_request
backend/app/services/skill_normalizer/registry.py                # method_type 注册（仅追加）
backend/app/services/skill_normalizer/product_registry.py        # 新建 ProductCapabilityRegistry
backend/app/services/skill_normalizer/capability_catalog.py      # 录 5 个用户面 step（ingest_table / parse_table / extract_table_facts / run_prescription_review_engine / generate_table_report），internal routing 不入（第 9 轮 codex P1-C）
backend/app/skills_runtime/pipeline_contracts.py                 # 加 5 个 step 的 contract（第 9 轮 P1-C，**第 10 轮 P2-A 路径修正**：实测在 skills_runtime/，不是 services/skill_normalizer/）
backend/app/services/skill_config_service.py                     # normalize_skill_config 加 runtime_adapter=clinical_table_batch 分支（第 9 轮 codex P0-B）
backend/app/services/data_table_service.py                       # list_skill_data_tables 补 owner_user_id 过滤（第 9 轮 codex P1-A）
backend/app/services/facts_contract_validator.py                 # 扩 schema 支持 anyOf（第 9 轮 codex P1-G）
backend/app/services/bootstrap.py                                # PLATFORM_DEMO_SKILL_FILES 加 ppi_table_batch_v1.json + _ensure_platform_demo_skill 写 runtime_adapter（第 9 轮 codex P1-B）
backend/app/services/operation_audit_log_service.py              # 新建（PoC-5）
backend/app/services/privacy_desensitize.py                      # 新建（PoC-5）
backend/app/services/demo_skill_template_service.py              # 新建（v2 §7.3）
backend/app/core/database_pg.py                                  # evidence_links 加 provenance_json 列 + 新建 operation_audit_log 表（第 8 轮 P0-4 + 第 9 轮 P1-D）
backend/app/core/config.py                                       # Settings 加 5 个 feature 字段（第 9 轮 codex P1-E）
backend/app/api/v1/features.py                                   # 暴露 5 个新 flag 到 GET /api/v1/features（第 9 轮 codex P1-E）
backend/app/api/v1/skill_runs.py                                 # **第 11 轮 P1-viii 修正路径**：扩展现有 skill_runs.py（line 512 已有 document source meta/download）+ review_evidence_preview_service，加 /api/v1/skill-runs/{run_id}/table-preview + /cell-preview；不新建 /runs 域
backend/app/api/v1/audit.py                                      # operation_audit_log 查询 API + RBAC（第 9 轮 codex P1-D）
backend/app/worker.py                                            # 加 purge_operation_audit_log_retention_job（第 9 轮 codex P1-D）
backend/app/chart_platform/demo_skills/ppi_table_batch_v1.json   # 新建（needs_data_source=False / supports_case_upload=True / accepts_xlsx_only=True）
backend/app/chart_platform/presets/facts_contracts/ppi_prescription_facts_v1/manifest.json  # 新建
backend/app/chart_platform/presets/report_templates/ppi_table_batch_v1.json  # 新建
backend/app/parsing/table_parser/                                # 新建模块（PoC-2，6 个文件）
backend/app/skills_runtime/prescription_review_engine/           # 新建模块
backend/app/api/v1/skills_creator.py                             # 新增 LLM Creator endpoint
frontend/src/app/(admin)/skill-studio/                           # UI 收束三步
frontend/src/lib/i18n/skill_concepts.ts                          # 新建字段中文化
frontend/src/lib/api.ts                                          # **第 10 轮 P0-α 减触面**：删 ReviewType 扩展 + clinical_table_batch_review payload 类型；仅保留 RuntimeAdapter Literal + SkillRunCreateRequest 字段同步（input_shape 轴新增字段）
frontend/src/components/skill-run/UnifiedSkillRunPage.tsx        # case payload 校验加 runtime_adapter=clinical_table_batch 分支（第 9 轮 codex P0-B），跳过 case_id required（**第 12 轮 P2 路径修正**：实际在 components/skill-run/ 子目录，line 375 + 789）
frontend/src/components/RunReportEvidence.tsx                    # 新建/修订：消费 source_kind=table_cell + provenance_json，渲染 cell anchor 跳回（第 9 轮 codex P1-F）
frontend/src/components/PilotStatusBanner.tsx                    # 新建：在 review_runs 列表 / 详情头部展示 "Pilot - 临床方未签核" 标签（第 9 轮 codex P2-C）
tasks/golden-cases/ppi-table-batch-v1/desensitized/golden_set.json  # 新建（解析层金标集，§8.1）
tasks/golden-cases/ppi-table-batch-v1/clinical-pending/README.md  # 新建（临床合理性层占位，§8.2）
```

### 3.3 v3 不动范围（黑名单）

- `chart_platform/` 除 `demo_skills/` 与 `presets/` 之外的任何文件
- `qc_runtime/` / `qc_verifier/` / `qc_rules/` / `chart_studio/`
- `chart_qc_inpatient_v1` / `chart_qc_inpatient_v2` 等 preset 既有定义
- workflow.py 既有 chart_qc 分支逻辑（仅追加新分支，不改既有）
- ER-34 / pathology subtype / qc_finding canonical 等代码

### 3.4 与 chart-qc-v2 P1-A3 的非依赖关系

v3 不依赖 chart-qc-v2 P1-A3 完成。表格批量点评 evidence anchor 是 `source_row_idx + sheet_name + cell_coord`，与 chart_document_id 无关。

## §4 Product Capability Registry（沿用 v2 §4）

### 4.1 形态

物理形态：Python dataclass tuple，位置 `backend/app/services/skill_normalizer/product_registry.py`。

```python
@dataclass(frozen=True)
class ProductCapabilityEntry:
    product_id: str
    product_label_zh: str
    product_label_en: str
    short_description: str
    method_type: str
    runtime_adapter: str
    default_runner_scope: Literal["case", "general"]
    default_execution_profile: Literal["medical_strict", "general_flexible"]
    demo_skill_template_id: Optional[str]
    facts_contract_preset: Optional[str]
    section_schema_preset: Optional[str]
    report_template_preset: Optional[str]
    accepted_file_types: tuple[str, ...]
    needs_data_source: bool
    needs_kb: bool
    needs_rules: bool
    support_status: Literal["supported", "pilot", "planned", "missing"]
    verification_status: Literal["verified_real_data", "handcrafted_only", "unverified"]
    enabled_feature_flag: Optional[str]
    canonical_creation_url: str
    canonical_maintenance_url_template: str
    missing_capabilities: tuple[str, ...]
    registry_version: int = 1
    last_verified_at: Optional[date] = None
    owner: Optional[str] = None
```

注：v2 §4.5 + reviewer P2-2 要求 `registry_version` / `last_verified_at` / `owner` 字段已加。

### 4.2 V1 注册表（v3 范围内）

| product_id | label_zh | method_type | runtime_adapter | scope | profile | status | flag |
|---|---|---|---|---|---|---|---|
| chart_qc_case_review | 病历审核 | chart_qc_case_review | clinical_case | case | medical_strict | supported | - |
| medication_analysis_case_review | 用药点评 | medication_analysis_case_review | clinical_case | case | medical_strict | supported | - |
| **clinical_table_batch_review** | **表格批量点评** | **ppi_medication_review**（**第 10 轮 P0-α**：业务类型沿用现有 review_type，不新建） | clinical_table_batch | case | medical_strict | **pilot** | FEATURE_CLINICAL_TABLE_BATCH |
| insurance_appeal | 医保申诉 | insurance_appeal | clinical_case | case | medical_strict | pilot | - |
| followup_plan | 随访计划 | followup_plan | clinical_case | case | medical_strict | planned | - |
| insurance_audit | 医保审核 | insurance_audit | clinical_case | case | medical_strict | planned | - |
| clinical_pathway_review | 临床路径审查 | clinical_pathway_review | clinical_case | case | medical_strict | planned | - |
| custom_clinical_method | 自定义临床方法 | custom_clinical_method | clinical_case | case | medical_strict | planned | - |
| personalized_medication_plan | 个体化用药方案 | personalized_medication_plan | clinical_case | case | medical_strict | planned | - |

**第 10 轮 P0-α 三轴说明**：
- `product_id` (轴 3 用户产品)：`clinical_table_batch_review` — 是 UI 卡片 ID，不是 review_type
- `method_type/review_type` (轴 1 业务类型)：`ppi_medication_review` — 沿用现有 ReviewType 枚举值，**不新建**
- `runtime_adapter` (轴 2 输入形态)：`clinical_table_batch` — input_shape，新建枚举值
- 下一个"抗凝表格批量点评"：product_id=anticoagulation_table_batch_review，**review_type=anticoagulation_review**（需现有，否则单独新增），runtime_adapter=clinical_table_batch（**复用**，不新建第 3 个）

### 4.3 与 capability_catalog 职责分层

| 维度 | capability_catalog | product_registry |
|---|---|---|
| 粒度 | graph step | 用户面产品 |
| 数量 | 23 条（v3 +5 = 28，**第 10 轮 P2-A**：从 +3 改为 +5）| 9 条 |
| 用途 | publish gate / pipeline 校验 | UI 卡片 / Creator 推荐 / 缺口提示 |

新增表格批量点评 product_type 同时影响（**第 10 轮 P0-α 修正**：不是新 review_type）：
- product_registry：加 `clinical_table_batch_review`（产品 ID）entry，**对应业务 review_type=ppi_medication_review**（轴 1 沿用）+ runtime_adapter=clinical_table_batch（轴 2 新增）
- capability_catalog：加 5 个用户面 step（**第 9 轮 P1-C / 第 10 轮 P2-A 修正**）：
  - `ingest_table` / `parse_table` / `extract_table_facts` / `run_prescription_review_engine` / `generate_table_report`
  - internal routing（`preload_skill_config` / `route_input_kind` / `synth_clinical_facts_for_table`）**不**入 catalog

### 4.4 fail-closed 规则

- `missing_capabilities` 非空 → 不允许 published runnable skill
- `support_status: planned` → UI 显示但不可创建
- `support_status: missing` → UI 隐藏（除非 admin 模式）
- feature_flag 关闭 → blocked

## §5 表格批量点评能力（PPI driving case，方向 A，**v3 大改**）

### 5.1 LangGraph 入口分支：路径 (c) GraphState 加 runtime_adapter + preload_skill_config 节点（PoC-1 + 第 8 轮 codex P0-1）

事实约束（事实矩阵 §10 + PoC-1）：
- 现 graph 入口固定 `ingest_case → parse_pdf → chunk_and_index → extract_patient_facts → extract_clinical_facts_v1`
- `_select_skill_path` 在 `derive_skill_views` 之后，晚于 parse_pdf
- **GraphState 47 字段不含 runtime_adapter**（state.py:14-95）
- **load_skill_version 写入 skill_config_bundle / resolved_data_sources**（load_skill_version.py:827）—— 但 v3 之前把 parse_table 放在 load 之前，拿不到 column_mapping / data_source（**第 8 轮 codex P0-1 真硬伤**）

**修订方案（决策 P0-1：skill_config preload 前移）**：

新增轻量节点 `preload_skill_config` 在 `ingest_case` 之后、`route_input_kind` 之前，专门解析 `skill_id → skill_config + column_mapping + parser_preset 元信息`。这把 `load_skill_version` 的"配置部分"和"运行部分"拆开。

**第 10 轮 P1-B 快照一致性强化**：
- preload_skill_config 必须从 `selected_skills_json` 中冻结的 `skill_version_id` 读 `authoring_bundle_json` snapshot
- **不**直接查 live `skills` / `skill_versions` 表（会被并发的 publish/edit 污染）
- retry/replay 走同一份 selected_skills_json snapshot；snapshot 缺失或损坏 → blocked，不 fallback 到 live 表
- 这与 load_skill_version 现有 snapshot 读取路径保持同源（参照 review_service._resolve_selected_skill_snapshots）

**实施步骤**：

1. `state.py:25` 后追加 `runtime_adapter: str` 字段（PoC-1）
2. `review_service.py` / `skill_run_router_service.py` 创建 GraphState 时 set runtime_adapter
3. `review_service.py:1567-1615` `_resolve_selected_skill_snapshots` 冻结 runtime_adapter 到 `selected_skills_json`
4. `review_service.py:2437-2475` `_build_workflow_state` 重建时读 runtime_adapter（retry/replay）
5. **新建 `backend/app/graph/nodes/preload_skill_config.py`**：仅查 skills + skill_versions 拿 `skill_config / column_mapping / table_batch_options`，写入 `state["preloaded_skill_config"]`（**新增 GraphState 字段**）
6. `load_skill_version` 改造：`preloaded_skill_config` 已存在时跳过重复查询，仅做"运行部分"（rules / DSL bundle / extension_facts）

**配套实施约束**：
- `selected_skills_json` schema 字段定义补 runtime_adapter
- 历史数据兼容：已存在的 review_runs 行 selected_skills_json 缺 runtime_adapter 时 fallback 回查 `skill_versions.runtime_adapter`
- GraphState 新增字段 `preloaded_skill_config: dict` 与 `runtime_adapter: str` 一起注入

**conditional edge `route_input_kind(state)` 在 `preload_skill_config` 之后读 `state["runtime_adapter"]` 分支**（**第 9 轮 codex P2-A：删 clinical_event 分支表述**——router 实际把 clinical_event 路由到 general，不走 case path）：

```
ingest_case
  ↓ [_check_ingest_blocked]
  └─ continue ↓
preload_skill_config  ← 新增（取 skill_config + column_mapping + parser_preset 元信息）
  ↓
[route_input_kind]  ← 新增
  ├── runtime_adapter == "clinical_case" → parse_pdf → chunk_and_index → extract_patient_facts → extract_clinical_facts_v1 ↓
  └── runtime_adapter == "clinical_table_batch" → parse_table → extract_table_facts → synth_clinical_facts_for_table ↓
                                                                                                                      ↓
load_skill_version  ← 跳过 skill_config 重复查询（已 preload），仅处理 rules / DSL / extension_facts
  ↓ [_check_skills_blocked]
  ...（沿用现有节点直到 derive_skill_views）...
  ↓
derive_skill_views
  ↓ [_select_skill_path]  ← **第 9 轮 codex P0-C：4 路 dispatch（原 3 路 + 新增表格批量）**
  ├── artifact            → generate_artifact_from_blueprint → finalize
  ├── rules_only          → run_skill_reasoning（PDF case path）
  ├── platform_then_rules → run_reasoning_units（platform path）
  └── **table_batch       → run_prescription_review_engine ← 新增（消费 state["table_patient_facts"]，输出批量 findings）**
  ↓
aggregate_findings → generate_report → build_report_inputs → compile_chart_qc_report → finalize  # 第 12 轮 P1-4 修正：实际无 strategy_review 节点，aggregate_findings 直接 → generate_report（workflow.py:413）
```

`run_prescription_review_engine`（**第 9 轮 codex P0-C 决策**）：
- 触发条件：`runtime_adapter == "clinical_table_batch"` 且 `state["table_patient_facts"]` 非空
- 输入：`state["table_patient_facts"]: list[dict]`（每个 patient 一项）
- 内部：批量遍历每个 patient，调用 `prescription_review_engine.review_patient(patient_facts, rules)`，收集五维 findings
- 输出：写 `state["findings"]`（list，按 patient × dimension 聚合）+ `state["per_patient_summary"]`（dict）
- evidence: 每条 finding 必带 `source_kind="table_cell"` + `provenance_json` 引用 row/sheet/col/raw_value
- 不进入 `run_skill_reasoning` / `run_reasoning_units` 旧 dispatch 分支——这两条仍按单 patient 假设，不改

`synth_clinical_facts_for_table` 节点：把表格抽取的 patient facts 转成下游节点期望的 `clinical_decision_facts` 形态（仅为 aggregate_findings / generate_report 等共用节点准备，**第 12 轮 P1-4 修正**：strategy_review 节点不存在），不喂给 run_prescription_review_engine。

仅 chart_qc 用的节点（build_document_sections / populate_chart_assets / extract_chart_sections）对 `clinical_table_batch` runtime_adapter 提前 return state，不影响 graph 结构。

**P0-2 修正**：v3 之前误写 `state["data_source_scope"]`——实际是 `runtime_options["skill_run_context"]["data_source_scope"]`（skill_run_router_service.py:344）。`preload_skill_config` 必须从 runtime_options 读，不是从 state 顶层。

**第 9 轮 codex P0-A 输入模型修正**：
- `parse_table` 节点的输入文件来源 = `state["files"][0]`（标准 input_files 路径，**第 11 轮 P2 多文件**：V0 仅支持 max_files_per_run=1，由 launch_contract 校验；多文件支持留待 Phase H）
- **不**走 `runtime_options.data_source_scope.table_ids`（那个路径假设 skill-bound data table，PHI 处方表不应绑 skill）
- `preload_skill_config` 仅读 skill 端 column_mapping / parser_preset / patient_grouping_strategy，**不**读 skill_data_tables
- `parse_pdf.py:21-41` 当文件 mime 为 xlsx/xls/csv 时直接 return state（不抛 blocked，由 route_input_kind 已分流到 parse_table）

### 5.2 触面清单（**约 48 项**，第 11 轮 codex 后再调整）

PoC-1 + PoC-3 实测 + 二轮 codex 补漏 + 第 8 轮 codex 深扫 + 第 9 轮 codex review + 第 10 轮 codex 平台抽象重置后，v3 §5.2 触面清单从 v2 §3.2 的 17 项扩展到约 **46 项**（详见 §3.2 白名单完整列表）。

第 10 轮净变化：**+7 触面**（D.20-D.26：bind_evidence 扩展 / retrieve_evidence batch / _persist_findings provenance / engine 改读 skill_dsl_bundle / publish gate dispatch / runs.py 边界 / V0 输出范围）**-2 触面**（reviews.py ReviewType 扩展 + frontend api.ts ReviewType payload 类型；这两项基于轴混淆产生的伪触面，三轴分离后不需要）= 净 **+5**，加上 D.20 复用 D.10/D.17 部分工作量减 1，最终约 **+3 净增** = 46 项。

PoC 新增 15 项（拆分：PoC-1 4 项 + PoC-3 5 项 + 第 8 轮 6 项）：

| # | 文件 | 行号 | 改动 | 来源 |
|---|---|---|---|---|
| 1 | state.py | 25 | 追加 `runtime_adapter: str` 字段 + `preloaded_skill_config: dict` + `table_patient_facts: list[dict]` | PoC-1 + 第 8 轮 |
| 2 | review_service.py / skill_run_router_service.py | 创建 GraphState 处 | set runtime_adapter 到 GraphState（两文件同一动作） | PoC-1 |
| 3 | review_service.py | 1567-1615 | `_resolve_selected_skill_snapshots` 冻结 runtime_adapter | PoC-1 二轮 |
| 4 | review_service.py | 2437-2475 | `_build_workflow_state` 重建时读 runtime_adapter（retry/replay） | PoC-1 二轮 |
| 5 | skill_run_router_service.py | 304-314 | `_validate_case_request` 当 table_ids 非空时允许 `input_files==[]` | PoC-3 |
| 6 | ingest_case.py | 39-42 | files 校验加分支：`runtime_options["skill_run_context"]["data_source_scope"]["table_ids"]` 非空时允许 `state["files"]==[]` | PoC-3 + 第 8 轮 P0-2 修正 |
| 7 | skill_run_router_service.py | ~432 | `_build_case_review_request` 处理 table-only input | PoC-3 |
| 8 | ingest_case.py | 11-20 | ~~REVIEW_TYPE_SET 加 `clinical_table_batch_review`~~ → **第 11 轮 P0-i 砍**：实测 REVIEW_TYPE_SET 已含 ppi_medication_review，clinical_table_batch_review 不是 review_type；本项作废 | PoC-3 二轮 → 第 11 轮 P0-i 砍 |
| 9 | parse_pdf.py | 21-41 | 识别 xlsx 文件类型，跳过或抛 blocked | PoC-3 二轮 |
| 10 | **`backend/app/graph/nodes/preload_skill_config.py`** | 新建 | 在 ingest_case 后预解析 skill_config / column_mapping / data_source 元信息 | 第 8 轮 P0-1 |
| 11 | ~~`backend/app/schemas/reviews.py:10` ReviewType Literal 加 clinical_table_batch_review~~ | **第 10 轮 P0-α 砍**：clinical_table_batch 是 input_shape 不是 business_type | - | - |
| 12 | ~~`frontend/src/lib/api.ts:4` ReviewType union~~ | **第 10 轮 P0-α 砍** | - | - |
| 13 | ~~`frontend/src/lib/api.ts:1456 + :1463-1469` REVIEW_TYPE_OPTIONS~~ | **第 10 轮 P0-α 砍** | - | - |
| 14 | **`backend/app/services/skill_normalizer/publish_gate.py`** | 新增独立函数 | `validate_clinical_table_batch_publish()` 按 runtime_adapter dispatch（**第 10 轮 P1-E**：不校验 input_files，只校验 run_contract.supports_case_upload + accepts_file_types + parser_preset.column_mapping）| 第 8 轮 P1-2 + 第 10 轮 P1-E |
| 15 | **`backend/app/core/database_pg.py` evidence_links 表** | 加 `provenance_json TEXT` 列 | 装 row/sheet/col/raw_value/merged_from（cell evidence）| 第 8 轮 P0-4（决策） |
| 16 | **`backend/app/graph/workflow.py:_persist_findings (~643)`** | INSERT INTO evidence_links 加 `provenance_json` 列 + 从 `evidence["provenance"]` json.dumps 写入 | **第 10 轮 P0-δ**：仅改 DDL 不够，持久化路径必须对齐 | 第 10 轮 P0-δ |
| 17 | **`backend/app/graph/nodes/bind_evidence.py`** | 扩展支持 source_kind="table_cell" + "kb_chunk" 双校验 | **第 10 轮 P0-γ**：非 insufficient finding 必须两者都有 | 第 10 轮 P0-γ |
| 18 | **`backend/app/graph/nodes/retrieve_evidence.py`** | table_batch path 走 batch retrieve，不 hardcode chart_qc | 第 10 轮 P0-γ |

**第 10 轮 P0-γ 接线说明**：v3 之前 §5.6 写 `run_prescription_review_engine → aggregate_findings`，绕过证据绑定主链。修正为 `run_prescription_review_engine → retrieve_evidence → bind_evidence (扩展) → assess_findings → aggregate_findings`。

**第 10 轮 P2-A 残留清理**：原 §5.2 中"积极复用 case_runner_resource_service 解析 table_ids"在 P0-A 改为 run-scoped input_files 后**已不适用**——parse_table 直接从 state["files"][0] 读 xlsx，table_ids 路径 v3 不走。下一段表述删除。

### 5.3 parse_table 节点 + parsing/table_parser/ 模块（PoC-2，**必须新建**）

事实约束（PoC-2 §0 修正 1）：现有 `services/data_table_service.py:import_excel_as_table()` 用 `read_only=True + iter_rows(values_only=True)`，**无法获取 merged_cells / cell.coordinate / 单元格级 provenance**。真实 PPI Excel 患者维度数据 49.2% 在合并区里被读为 None——这是 PPI 0508 跑不出来的真因。

**v3 必须新建 `backend/app/parsing/table_parser/`**（v2 §5.2 立场反转）：

```
backend/app/parsing/table_parser/
├── __init__.py
├── excel_parser.py        # openpyxl 非 read_only 解析（不用 read_only + iter_rows）
├── header_detector.py     # 多行表头识别 + 算法分层（PoC-2 §0 修正 1）
├── merge_resolver.py      # 合并单元格还原（向下/向右填充 + 区分"数据合并"vs"标题合并"）
├── column_mapper.py       # alias + 用户配置 column_mapping
├── patient_grouper.py     # 基于合并区 + patient_id 还原值的二维 group_by
└── types.py               # 5 个 dataclass（TableCellProvenance / TableHeaderInfo / ExpandedTableSheet / TablePatient / TablePrescription）
```

**算法分层（PoC-2 §0 修正 1）**：v3 必须区分两类合并：
- **数据合并**（patient 维度向下合并）：向下/向右填充
- **标题/分组合并**（banner / 横向分组表头 / 跳列语义 / 嵌套视觉表头）：保留为 header_only 不进数据区

简单"anchor 复制到整个矩形"对 banner / 横向分组 / 跳列语义 / 嵌套视觉表头会把"标题/分组名"误当字段值——必须 cell 类型识别。

**多行表头识别更鲁棒**（PoC-2 §0 修正 2）：
- 不只是中文密度 + 数字密度打分（算法对其他医院 PPI 表过于乐观）
- 加 cell 格式 / 字体 / 边框 / 背景色 等可视属性辅助判定

调用入口：`parse_table` graph 节点调 `excel_parser.parse(file_path)` 返回 `ExpandedTableSheet`。

### 5.4 extract_table_facts 节点 + 实现指南（**第 9 轮 codex P0-A：输入模型修正**）

**输入来源（v3 第 9 轮拍板）**：
- 处方 Excel 走 **run-scoped input_files**（标准 case scope file upload）
- `state["files"]` 由 ingest_case 提供，第 0 项即上传的 xlsx 文件 id
- `parse_table` 通过 `state["files"][0]` 读 file storage（**不**走 skill_data_tables）
- `state["expanded_table_sheet"]` 由 parse_table 产出，含 cell provenance

**为什么不绑 skill_data_tables**：
- 处方明细是 PHI，每次运行都是新数据，不应作为 skill 资产长期持有
- skill 端只配 column_mapping / parser_preset / patient_grouping_strategy（编辑期常量）
- 当前 `skill_data_tables` 是 skill-bound 数据，跨用户、跨运行复用——不符合 PHI 受控数据语义

```python
def extract_table_facts(state: GraphState) -> GraphState:
    sheet: ExpandedTableSheet = state["expanded_table_sheet"]  # 由 parse_table 产出（基于 state["files"][0]）
    patients = patient_grouper.group_by_anchor(sheet, anchor_field="patient_id")

    facts = []
    for patient in patients:
        # B 组归一字段在此处生成（PoC-2 §0 修正 3 / §6.3 B 组）
        normalized_prescriptions = []
        for rx in patient.prescriptions:
            normalized_prescriptions.append({
                "raw_name": rx.medication_raw_name,
                "drug_class_normalized": drug_class_normalizer.normalize(rx.medication_raw_name),
                "dose_value": dose_normalizer.parse_value(rx.dose),
                "dose_unit": dose_normalizer.parse_unit(rx.dose),
                "frequency_normalized": frequency_normalizer.normalize(rx.frequency),
                "route_normalized": route_normalizer.normalize(rx.route),
                "duration_days": duration_normalizer.to_int(rx.duration),
            })
        indication_tags = indication_extractor.extract_from_diagnoses(patient.patient_facts.get("diagnoses"))

        facts.append({
            "patient_id": patient.patient_id,
            "patient_facts": patient.patient_facts,
            "ppi_medications": [p for p in normalized_prescriptions if p["drug_class_normalized"] == "PPI"],
            "pcab_medications": [p for p in normalized_prescriptions if p["drug_class_normalized"] == "P-CAB"],
            "co_medications": [...],
            "indication_tags": indication_tags,
            "source_rows": list(range(*patient.source_row_range)),
        })

    state["table_patient_facts"] = facts  # **新字段**（决策 P1-3，避免破坏现有 patient_facts dict 契约）
    return state
```

**P1-3 决策**：v3 之前误把 `state["patient_facts"]` 从 dict 改成 list 偷渡，破坏现有节点契约（state.py:33 patient_facts 是 dict）。修订为**新增 GraphState 字段 `table_patient_facts: list[dict]`**——旧 patient_facts dict 不动，下游 `synth_clinical_facts_for_table` 专门处理新字段。

`synth_clinical_facts_for_table` 节点：把 `table_patient_facts: list[dict]` 转成下游节点期望的 `clinical_decision_facts` 形态（**注意**：现有下游节点假设 patient_facts dict / clinical_decision_facts dict 单患者上下文，table_batch 是多患者列表——synth 节点必须按当前 patient 切片或扩展下游节点支持批量）。

### 5.5 ppi_prescription_facts_v1 preset（PoC-2 §6.3 / 综合 §3.6）

物理位置（事实矩阵 §6.1）：`backend/app/chart_platform/presets/facts_contracts/ppi_prescription_facts_v1/manifest.json`

字段分两组（v3 必须同时落地）：

**A. 表格原列字段**（来自实测 Excel 列）：

| 字段 | required/optional |
|---|---|
| patient_id（VARCHAR，因为 `c0983814` 形态） | required |
| prescription_id | required |
| prescription_serial_no | optional |
| prescription_date | required |
| medications.raw_name | required |
| medication_grade | optional |
| medication_specification | optional |
| medication_quantity | optional |
| medication_package_unit | optional |
| medication_cost | optional |
| doctor_id | optional |
| patient_name / age / sex / department | optional |
| diagnoses（VARCHAR，长度 3-41） | optional |

**B. PPI 判定事实字段（6 类归一逻辑，五维点评依赖）**：

| 字段 | 来源 | 用途 |
|---|---|---|
| `drug_class_normalized` | 通用名 → PPI / P-CAB / H2RA / 其他 映射表 | 适应证 / 重复用药 / DDI 判定 |
| `dose_value` + `dose_unit` | 切分"10.0 mg" → (10.0, "mg") | 用法用量判定 |
| `frequency_normalized` | qd / bid / tid / qn / prn 归一 | 用法用量判定 |
| `route_normalized` | "口服(口服)" → "oral"；"静脉" → "iv" | 用法用量判定 |
| `duration_days` | "7d" / "七天" → 整数 | 疗程判定 |
| `indication_tags` | 从 diagnoses 抽取 GERD / 消化性溃疡 / 应激性溃疡 / Hp根除（可能需 LLM） | 适应证判定 |

**仅有 A 不能跑 PPI 五维点评**——B 是 §5 估时大头。

manifest.json 关键字段：

```json
{
  "preset_id": "ppi_prescription_facts_v1",
  "preset_name": "PPI 表格规则筛查事实契约 V1（**第 12 轮 P1-6 重命名**：不叫'处方批量点评'）",
  "preset_kind": "facts_contract",
  "applicable_method_type": "ppi_medication_review",
  "applicable_runtime_adapter": "clinical_table_batch",
  "applicable_product_id": "clinical_table_batch_review",
  "_comment_p2_dup": "第 12 轮 P2 修正：原 applicable_runtime_adapter 重复出现，已去重",
  "required_facts": [
    "patient_id",
    "prescription_id",
    "prescription_date",
    "medications.raw_name",
    "medications.drug_class_normalized"
  ],
  "required_facts_anyof": [
    {
      "name": "medications_dose_freq_route_at_least_one",
      "fields": ["medications.dose_value", "medications.frequency_normalized", "medications.route_normalized"],
      "min_present": 1,
      "_comment": "第 9 轮 codex P1-G：现 facts_contract_validator 仅检查空字符串，不解释复合约束；扩 schema 加 anyOf 表达式，由 prescription_review_engine 在 runtime 验证"
    }
  ],
  "optional_facts": [
    "patient_name", "age", "sex", "department",
    "diagnoses",
    "medications.medication_grade",
    "medications.medication_specification",
    "medications.medication_quantity",
    "medications.medication_package_unit",
    "medications.medication_cost",
    "medications.dose_value", "medications.dose_unit",
    "medications.frequency_normalized",
    "medications.route_normalized",
    "medications.duration_days",
    "doctor_id"
  ],
  "derived_facts": [
    "ppi_medications", "pcab_medications", "co_medications",
    "indication_tags",
    "prescription_original_text",
    "source_rows"
  ],
  "checklist_files": [],
  "evidence_anchor_keys": ["source_row_idx", "source_sheet_name", "source_cell_coord"]
}
```

### 5.6 prescription_review_engine V0（**第 9 轮 codex P0-C 关键修订：必须挂进 graph dispatch**）

位置：`backend/app/skills_runtime/prescription_review_engine/`（V0 模块）+ `backend/app/graph/nodes/run_prescription_review_engine.py`（graph 入口）

PPI 五维（v2 §5.4 + reviewer P2-6 + **第 10 轮 P0-β：V0 输出范围紧缩**）：

| 维度 | V0 deterministic | V0 LLM | V0 是否输出 | 解析层金标 | 临床合理性层 |
|---|---|---|---|---|---|
| 适应证评估 | - | ❌（disabled，flag FEATURE_CLINICAL_TABLE_BATCH_LLM_DIMS）| **不输出 LLM 判断**；仅输出 indication_tags 抽取结果（事实陈述）| indication_tags 抽取（产品标 ≥75%）| 留空待临床方 |
| 药物选择 | - | ❌（disabled）| **不输出**；仅输出 drug_class_normalized 计数 | drug_class_normalized（产品标 ≥95%）| 留空待临床方 |
| 重复用药 | ✓（drug_class_normalized + 处方组聚合） | - | **输出**：deterministic 规则触发条目（事实描述："7 天内同一通用名 ≥2 条"）| 规则触发正确性（产品标 ≥85%）| 临床合理性需临床方双标 |
| 用法用量 | ✓（dose_value + frequency_normalized + route_normalized + duration_days 数值范围比对） | - | **输出**：deterministic 规则触发条目（事实描述："剂量超出 standard_dosing 范围"）| 数值切分准确性（产品标 ≥90%）| 临床合理性需临床方双标 |
| DDI | ✓（药物对查表 + drug_class_normalized） | ❌（解释 disabled）| **输出**：药物对命中条目（事实描述：药物 A + 药物 B + KB 引用文档）；**不输出 LLM 解释** | 药物对命中率（产品标 ≥85%）| 留空待临床方 |

**第 10 轮 P0-β V0 输出语义边界（关键）**：
- V0 输出"事实层面"——deterministic 规则触发的条目 + 命中的 KB 引用文档
- V0 **不输出**"判断层面"——不写"不合理 / 改进建议 / 临床推荐 / LLM 解释"
- 五维表头 UI 改为"五维事实展示"，**不是**"五维点评"
- 报告 PDF / UI 文字必须用"触发了规则 X"、"该处方与规则 Y 不符"，**不**用"不合理"、"建议改用 X"
- 三个 LLM 维度（适应证 / 药物选择 / DDI 解释）**完全 disabled**，flag `FEATURE_CLINICAL_TABLE_BATCH_LLM_DIMS=False`，临床方 onboard 后单独 task 启用
- 这与 §8.2 "临床合理性层留空"原则一致——**不留空就不是 Pilot，是临床产品**

**Graph 接线（P0-C 决策 + 第 10 轮 P0-γ 修订：必须接回证据绑定主链）**：

`derive_skill_views` 后的 `_select_skill_path` dispatch 加第 4 路；**run_prescription_review_engine 输出必须经 retrieve_evidence → bind_evidence → assess_findings**，不能直接跳 aggregate_findings：

```python
# backend/app/graph/workflow.py 修订
def _select_skill_path(state: GraphState) -> str:
    if state.get("runtime_adapter") == "clinical_table_batch":
        return "table_batch"   # ← 第 9 轮 codex P0-C 新增第 4 路（runtime_adapter 优先，必须放在 has_platform_skills 检查前）
    if state.get("blueprint_artifact_present"):
        return "artifact"
    if state.get("has_platform_skills"):
        return "platform_then_rules"
    return "rules_only"

graph.add_conditional_edges(
    "derive_skill_views",
    _select_skill_path,
    {
        "artifact": "generate_artifact_from_blueprint",
        "rules_only": "run_skill_reasoning",
        "platform_then_rules": "run_reasoning_units",
        "table_batch": "run_prescription_review_engine",   # ← 新增
    },
)
# **第 10 轮 P0-γ 修订**：table_batch 不能直接跳 aggregate_findings；必须接回 retrieve_evidence → bind_evidence → assess_findings 主链
graph.add_edge("run_prescription_review_engine", "retrieve_evidence")
# retrieve_evidence / bind_evidence / assess_findings 已是主链共用节点（line 402, 409, 410）；bind_evidence 需扩展支持 table_cell + kb_chunk 双校验（第 10 轮 P0-γ 触面）
```

**`run_prescription_review_engine` node 结构**（**第 10 轮 P1-C 修正**：gated_rules 在生产 graph 是空的，改读 skill_dsl_bundle）：

```python
def run_prescription_review_engine(state: GraphState) -> GraphState:
    table_facts = state.get("table_patient_facts") or []
    if not table_facts:
        state["flags"]["blocked"] = True
        state["errors"].append({"node": "run_prescription_review_engine", "message": "table_patient_facts empty"})
        return state

    # **第 10 轮 P1-C + 第 11 轮 P1-v**：实测 workflow.py 没有 gate_rules add_node 接线，state["gated_rules"] 在生产是空的
    # 改读 skill_dsl_bundle，**第 11 轮 P1-v 修正**：bundle 实际结构是 {review_type: dsl}（load_skill_version.py:810），不是 {"rules": [...]}
    skill_dsl_bundle = state.get("skill_dsl_bundle") or {}
    # **第 12 轮 P1-4 修正**：GraphState 实际是 review_types: list[str]（state.py:19），不是单数 review_type
    review_types = state.get("review_types") or ["ppi_medication_review"]
    primary_review_type = review_types[0]  # PPI table batch 单 review_type
    dsl_for_review_type = skill_dsl_bundle.get(primary_review_type) or {}
    rules = [r for r in dsl_for_review_type.get("rules", []) if r.get("applicable_runtime_adapter") in (None, "clinical_table_batch")]
    ddi_table = load_ddi_yaml(state["preloaded_skill_config"].get("ddi_yaml_version"))
    engine = PrescriptionReviewEngine(rules=rules, ddi=ddi_table)

    findings = []
    per_patient_summary = {}
    for patient in table_facts:
        patient_findings = engine.review_patient(patient)
        # 每条 finding 必带 source_kind="table_cell" + provenance_json
        findings.extend(patient_findings)
        per_patient_summary[patient["patient_id"]] = {
            "finding_count": len(patient_findings),
            "by_dimension": _group_by_dim(patient_findings),
        }

    state["findings"] = findings
    state["per_patient_summary"] = per_patient_summary  # 新 GraphState 字段
    return state
```

**关键约束**：
- 不进 `run_skill_reasoning` / `run_reasoning_units`——这两条按单 patient_facts dict 执行，table_batch 走批量列表，强行复用会破坏现有契约
- evidence 全部带 `source_kind="table_cell"` + `provenance_json`（§5.9 schema），UI 可跳回 cell
- DDI yaml version 来自 `state["preloaded_skill_config"]`，不在节点内 hardcode
- 失败语义：table_patient_facts 空 → blocked → finalize（不回退到 NL path）

### 5.7 DDI 数据 governance（reviewer P2-5）

V0 DDI yaml：`prescription_review_engine/data/ddi_core.yaml`

每条 DDI rule schema：

```yaml
rule_id: ddi_omeprazole_clopidogrel
version: 1
source_doc_id: "kb_doc_<id>"        # 关联 KB 文档（不写未核验来源）
last_reviewed_at: 2026-05-08
last_reviewed_by: "platform_admin"
severity: high
drug_pair:
  - name_aliases: ["奥美拉唑", "艾司奥美拉唑", "Omeprazole", "Esomeprazole"]
    drug_class: "PPI"
  - name_aliases: ["氯吡格雷", "Clopidogrel"]
    drug_class: "antiplatelet"
mechanism: "PPI 抑制 CYP2C19，降低氯吡格雷活性代谢物生成"
clinical_action: "改用泮托拉唑或 H2RA"
kb_evidence_required: true
applicable_special_populations: []
```

V0 5 条规则（v2 §5.7 沿用，不变）。

V0 不做：
- 三方 DDI 数据库接入（DrugBank / Lexicomp 授权问题）
- 跨多药 DDI 链
- 自动从 KB 抽取新 DDI

V0 不做项 → 单独 task 评估 DDI 数据源选型与授权（不在 v3 范围）。

### 5.8 V0 范围聚焦（PoC-2 §0 修正 + reviewer P1-6 折中）

V0 必须做（不可降级）：

| 能力 | PoC-2 验证状态 |
|---|---|
| xlsx + csv 双格式 | ✓ |
| 单 sheet 与多 sheet（用户选 sheet 或自动按 header 检测） | ✓（PoC-2 单 sheet 实测） |
| 一行 / 双行 / 三行表头识别（联合检测算法） | ✓（PoC-2 双行实测，alias 默认 72%） |
| **合并单元格还原 + 算法分层**（区分数据合并 vs 标题合并） | ✓（实测患者维度 49.2% → 100%）|
| 中文列名 alias 映射 + 用户配置 column_mapping 覆盖 | ✓（72% 默认 + 用户配置补全） |
| 空行过滤 | 已纳入 V0 |
| 患者多键分组 fallback（patient_id / visit_id / prescription_id / hospitalization_id） | ✓ |
| 三元组 evidence anchor（source_row_idx + source_sheet_name + source_cell_coord） | ✓ |
| **6 类归一逻辑**（drug_class / dose / frequency / route / duration / indication，§5.5 B 组） | 必须做，估时 +1 周 |

V0 受控范围（**仍是真实医院 Excel，不是手控样本**）：
- **聚焦本院当前表格族**（首版只承诺识别用户医院的 PPI 处方明细表格式）
- 列映射可由用户在创建 skill 时配置
- 解析失败时给明确反馈（哪行 / 哪列 / 缺什么 / 怎么修）
- 算法分层：banner / 横向分组 / 跳列语义 / 嵌套视觉表头**保留为 header_only 不进数据区**

V0 不做：
- 跨医院表格自动识别
- OCR 扫描表格还原（依赖 docling/MinerU）
- 跨工作簿引用
- 复杂公式求值

### 5.9 evidence 类型分层（reviewer P2-3 + 第 8 轮 codex P0-4 决策）

**P0-4 决策（用现有 schema + 加 1 列）**：

evidence_links 表实测已有字段（database_pg.py:952）：`evidence_id / finding_id / chart_section_id / anchor_owner_kind / anchor_owner_id / source_scope / source_kind / source_id / source_chunk_id / is_cross_domain / source_subkind`。已有索引 `idx_evidence_links_source_ref`（source_kind + source_id）。

**修订方案**：
- 复用 `source_kind` 字段（新增枚举值 `"table_cell"`），**不新建 evidence_kind 列**
- 复用 `source_subkind` 表达细分（`"primary"` / `"fallback"` / `"cross_row"`）
- **DDL 新增 1 列 `provenance_json TEXT`** 装 cell 级元数据（row_idx / sheet_name / col_letter / raw_value / merged_from_coord / unmerged_from）
- DDL 不加新索引（查询主要走 `source_kind + source_id` 现有复合键）

DDL（expand-only）：

```sql
ALTER TABLE evidence_links ADD COLUMN IF NOT EXISTS provenance_json TEXT;
```

`source_id` 用 composite key 形态：`{file_id}:{sheet_name}:{cell_coordinate}`，例 `f_abc:处方点评工作表:J5`。

### 5.9.1 三种 evidence_kind 在 schema 上的表达

| 业务 evidence_kind | source_kind | source_subkind | provenance_json |
|---|---|---|---|
| kb_evidence | "kb_chunk"（已有）| - | null |
| **table_cell_evidence** | **"table_cell"** | "primary" / "fallback" / "cross_row" | `{"row_idx": ..., "sheet_name": ..., "col_letter": ..., "raw_value": ..., "merged_from_coord": ...}` |
| reasoning_evidence | "reasoning"（新值）| - | `{"chain_of_thought": "..."}` |

### 5.9.2 guardrail 修订

guardrails 修订（不在 chart_qc 域，独立路径，evidence_utils.py 加分支判断 source_kind）：
- 非 insufficient_info finding 必须有 ≥1 条 `source_kind == "kb_chunk"` + ≥1 条 `source_kind == "table_cell"`
- 仅有 `source_kind == "reasoning"` → status = blocked
- 现有 chart_qc finding 路径不动（仅 case path 加 table_cell 分支）

### 5.10 隐私与审计（PoC-5 + reviewer P2-4，**不复用 audit_service.py 写入端**）

**PoC-5 修正**：
- `audit_service.py:31-86` 仅是审计**查询/列表**服务，**不是通用操作审计写入器**
- 真正写 `audit_runs` 的是 graph 节点 `audit_persist`（仅 graph 路径触发）
- **必须新建** `operation_audit_log_service.py` 写入端 + 新建 `operation_audit_log` 表
- arq 框架仅清理任务可复用（不复用 audit_service 写入端）
- patient_id_masked 脱敏：必须新建 `privacy_desensitize.py` helper

**v3 §5.10 实施（4-5 天，分 D.10.1-D.10.4）**：

**Phase D.10.1（1.5 天 + 第 9 轮 P1-D 触面补，再 +1 天 = 2.5 天）**：审计扩展
- 新建 `backend/app/services/operation_audit_log_service.py`（独立写入端）
- 新表 `operation_audit_log`：`audit_id / actor_user_id / action_type / target_kind / target_id / outcome / created_at / metadata_json`
- **DDL 触面**（第 9 轮 codex P1-D）：在 `database_pg.py` 新增 operation_audit_log 表定义 + idx_operation_audit_actor / idx_operation_audit_target 复合索引
- **arq 触面**（第 9 轮 codex P1-D）：`worker.py` 加 `purge_operation_audit_log_retention_job`（保留期默认 24 个月，与 review_runs 对齐）
- **查询 API 触面**（第 9 轮 codex P1-D）：新建 `backend/app/api/v1/audit.py`（GET /api/v1/audit/operations，admin only），消费 `operation_audit_log_service.list_*`
- **RBAC 触面**（第 9 轮 codex P1-D）：admin 角色才可读 operation_audit_log；导出审计需 record actor + outcome
- 上传 / 创建 run / 导出 / 替换 skill 4 类操作必须调 `write_operation_audit()` 写入
- 现有 `audit_service.py` 作为读取层（list/detail），不动

**Phase D.10.2（1 天）**：脱敏 helper
- 新建 `backend/app/services/privacy_desensitize.py`
- 函数：`mask_patient_id` / `mask_name` / `mask_address` / `mask_id_card`
- 接入点：表格批量点评的 cell_value 中识别到 PHI 字段时强制脱敏；UI 展示前再脱敏一遍
- 失败 parse 文件清理：复用 cleanup_stale_uploads 模式扩展

**Phase D.10.3（1 天）**：数据保留
- arq 任务：`purge_review_runs_retention_job`（建议 24 个月）
- 失败 parse_table 临时文件 24h 清理
- 导出文件审计：GET /export 写 operation_audit_log

**Phase D.10.4（1-1.5 天）**：金标集存储 + 测试
- `tasks/golden-cases/ppi-table-batch-v1/desensitized/`（git-tracked，去标识化数据）
- `tasks/golden-cases/ppi-table-batch-v1/raw/`（.gitignore，原始 PHI 不入库）
- `.gitignore` 加 `tasks/golden-cases/*/raw/`
- 端到端测试：upload → mask → run → audit → export

### 5.11 ppi_table_batch_v1 demo skill JSON（**第 9 轮 codex P0-A：run-scoped upload，不绑 data_source**）

位置：`backend/app/chart_platform/demo_skills/ppi_table_batch_v1.json`

**字段语义重写**（第 9 轮 codex P0-A）：
- `needs_case=false`：不需要病历 PDF
- `supports_case_upload=true`：但需要上传文件（处方 Excel）
- `needs_data_source=false`：**处方 Excel 不绑定为 skill 资产**（每次 run 独立上传）
- `accepts_file_types=["xlsx", "xls", "csv"]`：限定文件类型
- skill 端只保 column_mapping / parser_preset 配置（编辑期常量）

字段（参照 `ppi_analysis_v1.json` 结构 + 表格 batch 特性 + 第 9 轮 P0-A 修订）：

```json
{
  "skill_code": "platform-ppi-table-batch-v1",
  "skill_name": "PPI 处方批量点评（表格版 V1）",
  "skill_category": "table_batch",
  "applicable_review_type": "ppi_medication_review",
  "product_id": "clinical_table_batch_review",
  "_comment_p0_i": "第 11 轮 P0-i：applicable_review_type 是业务类型（轴 1），沿用现有 ppi_medication_review；clinical_table_batch_review 仅作为 product_id（轴 3）",
  "_comment_p1_vi": "第 11 轮 P1-vi + 第 12 轮 P0-ii：原 skill_config.run_contract 已迁移到 default_launch_contract_json（与现有 launch_contract 基础设施对齐）",
  "_comment_p2_dup": "第 12 轮 P2 修正：原本 runtime_adapter 出现两次（顶层 + skill_scope 后），已去重",
  "skill_scope": "case",
  "capability_type": "clinical_table_batch",
  "runtime_adapter": "clinical_table_batch",
  "execution_profile": "medical_strict",
  "facts_contract_preset": "ppi_prescription_facts_v1",
  "report_template_preset": "ppi_table_batch_v1",
  "section_schema_preset": null,
  "compiled_dsl": { "...": "规则筛查 V0 草稿（第 12 轮 P1-6 重命名：PPI 表格规则筛查，不是完整临床判断）" },
  "default_launch_contract_json": {
    "_comment_p1_vi": "第 11 轮 P1-vi 迁移：原 skill_config.run_contract 字段全部进 launch_contract（complete migration）；与 launch_contract_service.py:50 派生逻辑兼容",
    "kind": "case",
    "needs_kb": true,
    "needs_rules": false,
    "accepts_file_types": ["xlsx", "xls", "csv"],
    "runner_scope": "case",
    "result_surface": "table_batch_report",
    "requires_upload": true,
    "max_files_per_run": 1,
    "max_file_size_mb": 50
  },
  "skill_config": {
    "_comment_p1_vi_migration": "第 12 轮 P0-ii：skill_config.run_contract 已迁移到 default_launch_contract_json；本节仅保 parser_preset / ui_manifest（编辑期常量，不是 launch 时配置）",
    "parser_preset": {
      "_comment_p0_a": "第 9 轮 codex P0-A：parser 配置是 skill 端常量（编辑期），不是绑定数据；rename 自原 table_batch_options 概念以避免与 data_source 混淆",
      "sheet_strategy": "user_select",
      "column_mapping": {
        "patient_id": ["患者ID", "病人编号", "住院号"],
        "prescription_id": ["处方号", "医嘱编号"],
        "medications.raw_name": ["药品名称", "药名", "通用名称"],
        "medications.dose": ["剂量", "单次剂量"],
        "medications.frequency": ["频次", "频率", "给药频次"],
        "medications.route": ["给药途径", "用药途径"],
        "diagnoses": ["诊断", "出院诊断", "西医诊断"]
      },
      "merged_cell_handling": "fill_down_then_right_with_layer_separation",
      "header_row_count_auto_detect": true,
      "max_header_rows": 3,
      "patient_grouping_strategy": "by_patient_id"
    },
    "ui_manifest": {
      "_comment_p1_6": "第 12 轮 P1-6 重命名：V0 不冒充完整临床点评，对外名 'PPI 表格规则筛查 Pilot / 药师复核工作台'",
      "display_name": "PPI 表格规则筛查 Pilot",
      "short_description": "上传医院 PPI 处方明细 Excel/CSV，按规则筛查命中条目，输出待药师复核报告（V0 不输出临床合理性判断）",
      "badges": ["规则筛查", "表格批量", "Pilot - 临床方未签核"],
      "empty_state_hint": "请上传医院 PPI 处方明细表（xlsx/csv），系统将按 KB 规则筛查命中条目"
    }
  },
  "authoring_meta": {
    "preset_bundle_id": "ppi_table_batch_v1",
    "demo_skill": true
  }
}
```

注 1：`skill_scope` 设为 "case"（不是 "table_batch"），因为现 SkillScope Literal 仅支持 `case` / `general`（事实矩阵 + reviewer P0-4）。运行时通过 `runtime_adapter=clinical_table_batch` 区分（**第 9 轮 P0-B**：`skill_config_service.normalize_skill_config:100` 必须按 runtime_adapter 加分支，不被 case scope 默认 needs_case=True 覆盖）。

注 2：bootstrap 写 DB 后（**第 9 轮 P1-B**：`PLATFORM_DEMO_SKILL_FILES` 加入 ppi_table_batch_v1.json + `_ensure_platform_demo_skill` 必须写 `runtime_adapter` 字段进 skill_versions），`column_mapping` 的默认值随 skill 一起，用户在 Studio 编辑时可改。

注 3：**第 9 轮 P0-A**：`parser_preset` 故意 rename 自原 `table_batch_options`，让产品语义清晰——这是 skill 端的解析器配置（编辑期常量），**不是**运行时数据。运行时数据（处方 Excel）走 `state["files"][0]` 标准 input_files 路径。

注 4：**第 9 轮 P2-C**：demo skill 创建时 `support_status="pilot"`，UI 必须在 review_runs 列表 / 详情头部显示"Pilot - 临床方未签核"标签（`PilotStatusBanner.tsx`），导出 PDF 必须打"Pilot 阶段，未完成临床签核"水印。

### 5.12 输出报告（**第 10 轮 P0-β 重写：V0 不输出临床判断**）

V0 输出范围（**事实层面，不是判断层面**）：

每患者/每处方：
- 原始表格行 + 结构化 facts（A 原列 + B 归一）
- **5 维事实展示**（不是"5 维结果"）：
  - 适应证：indication_tags 抽取列表（不出 LLM 判断）
  - 药物选择：drug_class_normalized 列表 + 处方对照（不出 LLM 判断）
  - 重复用药：deterministic 规则触发条目（同一通用名 ≥2 条）
  - 用法用量：deterministic 规则触发条目（剂量/频次/疗程超范围）
  - DDI：药物对命中条目（带 KB 文档引用）+ KB rule_id（不出 LLM 解释）
- KB 证据（kb_chunk）+ cell provenance（table_cell）双引用
- 信息不足项：缺字段列表

V0 **不输出**：
- "不合理原因" / "改进建议" / "临床推荐" 这类临床判断字眼
- LLM 生成的 DDI 解释 / 适应证文字 / 药物选择推理
- 任何"该处方应改为 X"的建议

总览：总处方数 + 总患者数 + 5 维事实计数（重复用药命中数 / 用法用量违例数 / DDI 命中数 / 适应证 tag 数 / 药物分类数）+ 信息不足处方数

evidence anchor 强约束：每条非 information_insufficient finding 必须有 `source_row_idx + sheet_name + cell_coord`（cell anchor）+ KB rule reference（kb_chunk anchor），UI 可同时跳回原表格单元格 + KB 文档引用条目。

**严禁条款**：
- 报告 PDF / UI 用语必须用"触发了规则 X"、"与规则 Y 不符"，**不**用"不合理"、"建议改用 X"、"临床应避免"
- LLM 维度三件（适应证 / 药物选择 / DDI 解释）默认 disabled；如开启 flag `FEATURE_CLINICAL_TABLE_BATCH_LLM_DIMS=True`（仅临床方 onboard 后），LLM 输出必须打 "AI 推断 - 待临床方核验" 标签 + watermarking
- V0 报告标题强制 "PPI 处方解析与规则触发报告（Pilot 版 / 未完成临床签核）"，**不**叫 "PPI 处方点评报告"

### 5.13 product_id 运行时 SSOT（**第 11 轮 P0-ii**，最易返工硬伤）

**事实约束**（codex 第 11 轮）：
- `skills` / `skill_versions` 表**无 product_id 字段**（实测 database_pg.py）
- `selected_skills_json` 当前冻结 skill_id / version_id / capability_type / review_type，**不含 product_id / runtime_adapter**（review_service.py:1605）
- banner / publish gate / report renderer 都按 product_id 判断，没 SSOT 会各处 derive，最终漂移

**决策（方案 C：authoring_bundle 单一事实源）**：

product_id + runtime_adapter 是 authoring intent 的一部分，与 SkillCreationPlan 同源。

```
authoring_bundle_json (skill_versions 已有列，无 DDL 变更):
{
  "plan_schema_version": 2,
  "product_id": "clinical_table_batch_review",          # ← SSOT
  "runtime_adapter": "clinical_table_batch",            # ← SSOT
  "review_type": "ppi_medication_review",               # ← 与现有 skills.applicable_review_type 一致
  "intent": "...",
  "recommendation": {...},
  ...
}
```

**冻结规则**：
- bootstrap `_ensure_platform_demo_skill`（**第 9 轮 P1-B 触面已有**）写入 demo skill 时，必须把 product_id + runtime_adapter 写进 authoring_bundle_json
- `_resolve_selected_skill_snapshots`（**第 8 轮 P0-1 已修订**）冻结 selected_skills_json 时，扩展字段：`{skill_id, skill_version_id, review_type, capability_type, product_id, runtime_adapter, authoring_bundle_snapshot}`
- preload_skill_config 仅从 selected_skills_json 读 product_id / runtime_adapter / authoring_bundle_snapshot.parser_preset
- banner / publish gate / report renderer 全部读 selected_skills_json.product_id（不 derive）

**为什么不加 DDL 列**：
- skill_versions 已有 authoring_bundle_json 文本列，product_id 是 authoring intent 自然字段
- 加 DDL 列引入 backfill 麻烦 + 与现有 SkillCreationPlan 语义重复
- 三轴在 authoring_bundle 一处冻结后，下游消费无歧义

**新增触面**（§3.2 白名单已隐含，本节明示）：
- `_resolve_selected_skill_snapshots` 扩展冻结字段（review_service.py:1567-1615）
- bootstrap.py 写 demo skill 时把 product_id 写进 authoring_bundle_json
- selected_skills_json schema doc 更新，product_id / runtime_adapter / authoring_bundle_snapshot 都是 immutable fields

### 5.14 table_cell evidence merge / bind 契约（**第 11 轮 P0-iii**）

**事实约束**（codex 第 11 轮）：
- `bind_evidence.py:34` 直接 `finding["evidence"] = bind_evidence(finding, candidates)` 替换原 evidence
- engine（run_prescription_review_engine）若先放 table_cell evidence 进 finding["evidence"]，经 bind 后会被覆盖

**决策（pass-through + merge guardrail）**：

run_prescription_review_engine 输出 finding 结构：

```python
finding = {
    "finding_id": ...,
    "review_type": "ppi_medication_review",
    "rule_id": ...,
    "_evidence_candidates": [
        # table_cell evidence 由 engine 直接放入候选（不在 retrieve_evidence 抓）
        {"source_kind": "table_cell", "source_id": "f_xxx:Sheet1:J5", "provenance": {...}},
        {"source_kind": "table_cell", "source_id": "f_xxx:Sheet1:J6", "provenance": {...}},
    ],
    # 其他字段不放 evidence/evidence——交给后续节点统一处理
}
```

retrieve_evidence 节点：按 finding 类型查 KB chunk，append 到 `_evidence_candidates`：

```python
finding["_evidence_candidates"] = (
    finding.get("_evidence_candidates", []) +   # ← engine 放的 table_cell 保留
    retrieved_kb_chunks                         # ← retrieve 后的 kb_chunk
)
```

bind_evidence 节点扩展（**新增触面 + 修改逻辑**）：

```python
def bind_evidence(finding, evidence_chunks):
    # 第 11 轮 P0-iii：按 source_kind 分流
    table_cell_evidence = [e for e in evidence_chunks if e.get("source_kind") == "table_cell"]
    kb_evidence_candidates = [e for e in evidence_chunks if e.get("source_kind") == "kb_chunk"]
    bound_kb_evidence = _existing_kb_binding_logic(finding, kb_evidence_candidates)
    return table_cell_evidence + bound_kb_evidence  # merge，不 replace
```

**guardrail 修订**（apply_guardrails / bind_evidence 联合）：
- 非 insufficient finding 必须 `count(evidence where source_kind="table_cell") ≥ 1`
- 非 insufficient finding 必须 `count(evidence where source_kind="kb_chunk") ≥ 1`
- 缺一 → status=blocked + reason="evidence_chain_incomplete"
- 这是 §5.9.2 已写但需在 P0-iii 落实的契约

### 5.15 preload snapshot 严格化（**第 11 轮 P0-iv**，禁 fallback）

**事实约束**（codex 第 11 轮）：
- 第 8 轮 P0-1 / 第 10 轮 P1-B 已说"preload 必须读冻结快照"，但实施步骤又写"查 skills + skill_versions"
- 历史 fallback 允许 → retry/replay 可能读不同版本 → 结果飘

**决策（严格冻结，禁所有 live fallback）**：

selected_skills_json 扩展 schema（**与 §5.13 同源冻结**）：

```json
{
  "skill_id": "...",
  "skill_version_id": "...",       // ← 冻结点
  "review_type": "ppi_medication_review",
  "capability_type": "...",
  "product_id": "clinical_table_batch_review",
  "runtime_adapter": "clinical_table_batch",
  "authoring_bundle_snapshot": {
    "column_mapping": {...},        // ← 冻结点
    "parser_preset": {...},          // ← 冻结点
    "patient_grouping_strategy": "...",
    "launch_contract": {...}         // ← 冻结点
  }
}
```

preload_skill_config 节点严格契约：
- **仅**从 `selected_skills_json.authoring_bundle_snapshot` 读
- **禁** SELECT skills / skill_versions 表（防 live 数据漂移）
- 历史 review_runs 缺 authoring_bundle_snapshot → blocked，提示用户重新发起 run（不允许半路升级 schema）
- preload_skill_config 节点输入是 GraphState（已含 selected_skills 解析结果），不查 DB

**禁条款**：
- ❌ 不允许 fallback 到 `skill_versions.authoring_bundle_json`（即使是 frozen 同 skill_version_id 也不允许，避免在 build_workflow_state 路径产生差异）
- ❌ 不允许 latest 版本 fallback
- ❌ 不允许"snapshot 缺失走默认 mapping"——必须 hard block

**积极点**：与 PoC-1 §0 修正 1 / §0 修正 4 的"重跑稳定还原 adapter" 对齐——authoring_bundle_snapshot 把 column_mapping / parser_preset 也纳入冻结。

### 5.16 launch_contract 复用（**第 11 轮 P1-vi**，不新建 input_contract）

**事实约束**（codex 第 11 轮）：
- 代码已有 `default_launch_contract_json` (skills:266) + `launch_contract_json` (skill_versions:355)
- 已有 `launch_contract_service.py:50` 派生逻辑（按 explicit / inference / fallback 三层取值）
- v3 之前 plan 借 authoring_bundle_json 暂存 input_contract → **重复造概念**

**决策（复用现有 launch_contract）**：

扩展现有 launch_contract schema（不动现有字段，仅新增）：

```json
{
  "// 现有字段（不改）": "...",
  "kind": "case",
  "needs_kb": true,
  "needs_rules": true,

  "// 第 11 轮 P1-vi 新增字段": "...",
  "accepted_file_types": ["xlsx", "xls", "csv"],
  "runner_scope": "case",
  "result_surface": "table_batch_report",
  "requires_upload": true,
  "max_files_per_run": 1,
  "max_file_size_mb": 50
}
```

**触面修订**：
- `backend/app/services/launch_contract_service.py:50-100` 派生逻辑加 5 个新字段（按 runtime_adapter=clinical_table_batch 推导）
- `validate_clinical_table_batch_publish` 校验项**改读 launch_contract**（第 10 轮 P1-E 写的 `run_contract.supports_case_upload` / `accepts_file_types` / `column_mapping` 改名对齐到 launch_contract）
- demo skill JSON 写 `default_launch_contract_json` 而**不**写 `run_contract`（v3 之前的 demo run_contract 字段需 rename 到 launch_contract）
- launch_contract 数据来源：bootstrap 时 demo skill 的 default_launch_contract_json 直接 INSERT；publish 时按 skill_versions.launch_contract_json snapshot 冻结

**砍触面**：
- ❌ skill_config.run_contract（v3 之前自造，是 input_contract 别名）→ 砍，全部迁移到 launch_contract
- 第 9 轮 P0-B `skill_config_service.normalize_skill_config:100` 加 needs_case 分支 → 改为 `launch_contract_service` 加 runtime_adapter 分支（同效）

### 5.17 V0 文案统一（**第 11 轮 P1-vii**，"规则命中 / 需药师复核"）

**事实约束**（codex 第 11 轮）：
- §5.6 表格仍写"违例"、"与规则 Y 不符"——隐含临床判断
- DDI yaml 含 `clinical_action: "改用泮托拉唑或 H2RA"`——明显临床建议

**决策（V0 文案规范）**：

V0 输出层（PDF / UI / API）允许字眼：
- ✅ "规则命中" / "命中规则 X" / "rule_id=X 触发"
- ✅ "需药师复核" / "已标记为待人工审核"
- ✅ "证据：KB 文档 Y, §3.2.1 + 表格 Cell J5"
- ✅ "规则来源：[KB rule_id, version, source_doc]"

V0 输出层禁止字眼：
- ❌ "不合理" / "违例" / "违反" / "不符合"
- ❌ "建议改用 X" / "应该 Y" / "推荐 Z"
- ❌ "临床推荐" / "临床判断"
- ❌ DDI clinical_action / mechanism（这两字段在 V0 输出层不渲染，仅作为 yaml internal）

**实施触面**：
- generate_report node：输出层文案过滤器（grep "违例 | 不合理 | 建议 | 应改" → fail-closed）
- DDI yaml render：当 `FEATURE_CLINICAL_TABLE_BATCH_LLM_DIMS=False` 时，仅渲染 `rule_id / source_doc_id / version`，**不**渲染 `clinical_action / mechanism`
- frontend report renderer：同样的文案审查（前端 ESLint rule 或 runtime check）
- export PDF：水印 "Pilot 阶段，未完成临床签核"（第 9 轮 P2-C 已有）

**测试**：
- land 前 grep 验收：报告 PDF / UI 文本不出现禁止字眼
- 自动化文案 lint：CI 中 grep 检查（参考 §13 land checklist）

## §6 UI 收束三步走（沿用 v2 §6）

按风险从高到低 + 收益依赖关系：

### 6.1 任务型首页（最先做，B.1，1 周）
按 product_registry 渲染卡片，状态 badge（supported / pilot / planned / missing）

### 6.2 字段 i18n 清理（B.2，1-2 天）
新建 `frontend/src/lib/i18n/skill_concepts.ts`，删 `execution_profile` / `runtime_adapter` / `capability_type` 英文外露

### 6.3 维护入口去重（B.3，约 1 周）
每个 product 的 `canonical_maintenance_url_template` 在 product_registry 声明，非 canonical URL 301 redirect

详见 v2 §6.1-§6.3，v3 不修订。

### 6.4 表格批量点评 UI 三件触面（**第 9 轮 codex P1-F + P2-C 新增 / 第 10 轮 P1-D 修正边界**）

P1-F UI 跳回原单元格三件套（**第 10 轮 P1-D + 第 11 轮 P1-viii 修正**：扩展现有 skill_runs.py + review_evidence_preview_service，不新建 /runs 域）：

| 触面 | 文件 | 改动 | 估时 |
|---|---|---|---|
| run-scoped table preview API | `backend/app/api/v1/skill_runs.py`（line 512 周边扩展，**不**新建 runs.py）| GET /api/v1/skill-runs/{run_id}/table-preview（按 file_id 渲染原 xlsx，run owner / admin 可读）| 1.5 天 |
| cell preview endpoint | `backend/app/api/v1/skill_runs.py` + `review_evidence_preview_service` | GET /api/v1/skill-runs/{run_id}/cell-preview?row=&sheet=&col=（高亮单 cell，run owner / admin）| 1 天 |
| report evidence renderer | `frontend/src/components/RunReportEvidence.tsx` | 消费 source_kind=table_cell + provenance_json，点击跳 cell preview；同时消费 source_kind=kb_chunk 跳 KB 文档 | 2 天 |

P2-C Pilot 显式标记四件套（**第 10 轮 P0-β 强化**：报告标题 + 用语 + 水印 + LLM 维度禁用）：

| 触面 | 文件 | 改动 | 估时 |
|---|---|---|---|
| review_runs 列表 banner | `frontend/src/components/PilotStatusBanner.tsx` | 当 product_id=clinical_table_batch_review（**第 10 轮 P0-α 修正**：按产品 ID，不是 review_type）展示"Pilot - 未完成临床签核"标签 | 0.5 天 |
| 详情 header banner | 详情页接入 PilotStatusBanner + 报告标题强制 "PPI 处方解析与规则触发报告（Pilot 版）"，**不**用"PPI 处方点评" | 0.5 天 |
| 导出 PDF 水印 | `backend/app/services/report_export_service.py`（如存在）或 generate_report node | 表格批量点评 PDF 加"Pilot 阶段，未完成临床签核"水印 + 用语审查（不含"建议改用 / 不合理"等临床判断字眼）| 1.5 天 |
| LLM 维度 disabled gating | `backend/app/skills_runtime/prescription_review_engine/dimensions/` + flag `FEATURE_CLINICAL_TABLE_BATCH_LLM_DIMS` | 默认 False；启用需临床方 sign off + 输出加 "AI 推断 - 待临床方核验" 标签 | 1 天 |

## §7 Skill Creator 编译器化（v3 修订：新建独立 publish gate）

### 7.1 SkillCreationPlan 决策协议（沿用 v2）

含 intent / recommendation（含 confidence）/ unsupported_segments / confirmation_questions / risk_level / missing_capabilities / fallback_plan。

存储位：`skill_versions.authoring_bundle_json`（事实矩阵 §8）。

### 7.2 流程（沿用 v2）

```
用户输入 → inspect_capabilities → resolve_skill_intent (LLM) → validate_skill_plan
        → 展示推荐 + 缺口 → 用户确认 → create_skill_from_plan
```

### 7.3 demo_skill 模板拷贝机制（沿用 v2 §7.3）

新建 `backend/app/services/demo_skill_template_service.py`：从 `demo_skills/<id>.json` 文件读模板（不读 DB），拷贝 + 替换业务字段。

### 7.4 publish gate 修订（**第 8 轮 codex P1-2 决策：新建独立 gate**）

**事实约束**（codex 第 8 轮）：
- `publish_gate.py:111-130` NL authoring publish gate **强制** `runtime_adapter == "clinical_case"`：line 113 处 `if str(version.get("runtime_adapter") or "") != "clinical_case": raise ValueError("canonical_contract_violation: runtime_adapter must be clinical_case")`
- `pipeline.py:1191` NL authoring 阶段 stamp `existing_source != _NL_AUTHORING_SOURCE → draft_not_nl_authored`——表格批量点评不能复用 NL pipeline
- `runtime_adapter == "clinical_table_batch"` skill 走现有 NL gate 必然 raise（NL gate 强制 runtime_adapter == clinical_case）

**修订方案（决策 P1-2 短期）**：

新建独立 publish gate（不动 NL gate）：
- `backend/app/services/skill_normalizer/publish_gate.py` 新增 `validate_clinical_table_batch_publish(skill, version)` 函数
- 校验项（**第 10 轮 P1-E 修正**：publish 不可校验 input_files，是 runtime 字段；改校验 run_contract 配置）：
  - `applicable_review_type == "ppi_medication_review"`（**第 10 轮 P0-α 修正**：不是新 review_type，沿用现有业务类型）
  - `runtime_adapter == "clinical_table_batch"`（轴 2 input_shape）
  - `facts_contract_preset == "ppi_prescription_facts_v1"`（或 v3+ 表格 batch preset）
  - `report_template_preset == "ppi_table_batch_v1"`（或对应 product 模板）
  - `has_demo_skill_template = true`
  - **`run_contract.supports_case_upload == true`**（**第 10 轮 P1-E**：必须允许上传，但不校验是否实际上传过文件）
  - **`run_contract.accepts_file_types ⊇ {"xlsx", "xls", "csv"}`**（**第 10 轮 P1-E**：必须接受表格类型）
  - **`parser_preset.column_mapping` 已绑定且非空**（**第 10 轮 P1-E**：column_mapping 是 publish 时必须配置的，不是 runtime）
  - **`parser_preset.patient_grouping_strategy` 已声明**
  - `evidence_policy.requires_kb_evidence = true`（医学类强制）
  - `evidence_policy.requires_table_cell_evidence = true`（§5.9 新约束）
- ❌ **不校验** `has_input_files`（**第 10 轮 P1-E**：input_files 是 runtime 请求字段 skill_runs.py:28，publish 时不可能知道未来 run 是否上传文件）
- dispatch 路径：`validate_skill_publish()` 顶层按 `runtime_adapter` 分发到 NL gate（clinical_case）或 table_batch gate（clinical_table_batch）；**第 10 轮 P0-α 修正**：dispatch 不按 review_type，因 review_type 沿用 ppi_medication_review 与现有 NL skill 同名
- **不动**现有 publish_gate.py:111 NL gate
- **不动**现有 pipeline.py:1191 NL pipeline 路径

**Creator 流程对应**：
- AI Create 在用户选 `clinical_table_batch_review` (product_id) 时，走独立 authoring path（不 stamp `_NL_AUTHORING_SOURCE`）；method_type/review_type 仍是 `ppi_medication_review`（轴 1）
- create_skill_from_plan 写入 `authoring_source = "table_batch_authoring_v1"`（新值）
- publish 时 dispatch 到 `validate_clinical_table_batch_publish()`

**未来路径（不在 v3 范围）**：当 product_registry 完整时升级为"product_registry 调度 publish gate"——每个 product 在 registry 声明 `publish_gate_id`。

### 7.5 fail-closed 规则（沿用 v2）

- `missing_capabilities` 非空 → 不允许 published runnable skill
- `confirmation_questions` 含 required=true 且未答 → blocked
- `risk_level == "high"` → 必须 admin 审核
- LLM 推荐的 product_id 不在 product_registry → blocked + audit log
- feature_flag 关闭 → blocked

## §8 验收策略（**v3 大改：金标集分两层验收**）

### 8.0 两层验收策略（**第 8 轮 codex P1-4 决策**）

**核心原则**：PPI 表格批量点评的金标集**拆两层**，对应不同验收主体和阻塞性：

- **解析层（产品标）**：合并还原 / 列映射 / patient grouping / 6 类归一字段抽取正确性 → 用户产品负责人 5-10 例标注，**≥80% 通过**，**阻塞 land**
- **临床合理性层（临床方标）**：五维点评（适应证 / 药物选择 / 重复用药 / 用法用量 / DDI）的临床指南符合度 → **留空**，标"待临床药师/医生抽样确认"，**不阻塞 land**

**分层动机**（与 "不要手控样本" feedback 不冲突）：
- 产品负责人能验"解析正确性"——这层是真实数据 + 量化阈值，仍禁工程师自造样本
- 产品负责人**不能**验"临床合理性"——五维点评的医学合规性必须真实临床方判断
- 强行让产品负责人当医生 = 验收阈值无医学意义；与其伪通过，不如显式留空

**项目状态映射**：
- 解析层通过 → **"阶段性可发布 (Pilot)"**，不阻塞 v3 完成 / land
- 临床合理性层 → 待真实临床方加入再变 **supported**

**第 9 轮 codex P2-C 强化：Pilot 状态必须显式标记**

不接受"仅文档承诺 Pilot"，必须满足以下 3 处显式标记（详见 §6.4 + §3.2 触面）：

| 显式标记位 | 文件 | 内容 |
|---|---|---|
| review_runs 列表 / 详情头部 banner | `frontend/src/components/PilotStatusBanner.tsx`（新建）| 当 **product_id=clinical_table_batch_review**（**第 11 轮 P0-i**：按 product_id，不是 review_type）显示"Pilot - 临床方未签核"标签 |
| 导出 PDF 报告水印 | `report_export_service.py` 或 generate_report node | 表格批量点评 PDF 必带"Pilot 阶段，未完成临床签核"水印 |
| release notes / 公告 | release notes 文档 | 上线时必须明列"V0 Pilot，未完成临床方五维签核" |

UI 不展示 Pilot 标识 → 视为伪通过，不接受 land。

### 8.1 解析层验收（**产品负责人主导，阻塞 land**）

**金标集存储**：`tasks/golden-cases/ppi-table-batch-v1/desensitized/golden_set.json`（解析维度）

**真实医院 Excel**：必须包含合并单元格 / 多 sheet / 跨页表头中至少 2 项

| 解析维度 | 验收对象 | 通过阈值 | 阻塞性 |
|---|---|---|---|
| 合并单元格还原 | 真实医院 Excel ≥3 张（PPI 0508 + 抗凝 + 用药咨询）| 行级结构化成功率 ≥ 80% | **阻塞** |
| 多 sheet / 跨页表头 | 真实表（至少含 2 项特性）| 列映射 100% 命中 | **阻塞** |
| patient grouping | 5-10 患者样本 | 100% 一致（同一 patient 不被拆 / 不同 patient 不被并）| **阻塞** |
| drug_class_normalized | 50+ 通用名样本（已知映射）| ≥95% | **阻塞** |
| dose_value + dose_unit 切分 | 30+ 实际剂量样本 | ≥90% | **阻塞** |
| frequency_normalized | 20+ 频次样本 | ≥95% | **阻塞** |
| route_normalized | 20+ 给药途径样本 | ≥95% | **阻塞** |
| duration_days 抽取 | 20+ 疗程样本 | ≥85% | **阻塞** |
| indication_tags（LLM）| 30+ diagnoses 样本 | ≥75% | **阻塞** |
| cell provenance 完整性 | 每条 finding 必须可追溯到 source_cell（row/sheet/col/raw_value）| 100% | **阻塞** |
| 信息不足滥用率 | 真实数据集运行 | ≤ 30% | **阻塞** |

**总解析层通过门槛**：上述 11 项全部达标 → 解析层通过；任一项不达标 → 整个 §5 不通过。

### 8.2 临床合理性层验收（**待临床方加入，留空**）

**金标集存储**：`tasks/golden-cases/ppi-table-batch-v1/clinical-pending/`（占位目录，README.md 标"待临床药师/医生加入抽样确认"）

| 五维点评 | 金标量 | 通过阈值 | 标注主体 | 当前状态 |
|---|---|---|---|---|
| 适应证评估 | 待临床方定 | 待临床方定 | 临床药师/医生 | **留空** |
| 药物选择 | 待临床方定 | 待临床方定 | 临床药师/医生 | **留空** |
| 重复用药 | 30+ 例（deterministic）| ≥85% | 产品 + 临床方双标 | 部分可标 |
| 用法用量 | 30+ 例（deterministic + 规则）| ≥85% | 产品 + 临床方双标 | 部分可标 |
| DDI | 待临床方定 | 待临床方定 | 临床药师/医生 | **留空** |

**说明**：
- "重复用药 / 用法用量"中由 deterministic 规则覆盖的部分（同一通用名 ≥2 条 / 与 standard_dosing 表对比）可由产品负责人验**规则触发正确性**，但不验**规则本身的医学合理性**
- 适应证 / 药物选择 / DDI 完全留空——这三维需查临床指南，产品负责人不具备能力

**进入 supported 状态的前提**：
1. 解析层 11 项全过（已发布 Pilot）
2. 临床方加入后五维金标集补齐
3. 五维通过率 ≥ 临床方设定阈值
4. 临床合规审计通过

### 8.3 禁条款（**v3 强化**）

下列做法在 v3 任何 phase 视为伪通过，不接受：
- 工程师自造的简化 Excel（少于真实表 1/10 复杂度）跑通即报"完成"
- 跳过合并单元格 / 多 sheet 处理，仅在 single-sheet flat-table 上报"通过"
- 仅在 mock LLM 模式下跑，不验证真实 LLM 响应
- 解析层金标集由写代码的人自己标注（必须由用户产品负责人标）
- 验收报告无量化数据
- **方向 A 的 v3 解析层验收必须用真实医院 Excel + 11 项解析金标集**——不接受"先用 csv 简化样本通过 V0 再上 xlsx"
- **解析层 11 项不全达标即整个 §5 不通过**——五维点评依赖解析正确性
- **产品负责人代标五维临床合理性**（如自己判断"奥美拉唑 + 克拉霉素是否合理"）——五维必须临床方
- **以"等不到临床方"为由跳过临床合理性层标注**——必须显式标"留空待临床方"，不可绕过

## §9 资产分类与处置（沿用 v2 §9）

### 9.1 分类规则

| 类别 | 条件 | 处置 |
|---|---|---|
| A 保留 | runtime / 输入 / 输出 一致 | 补 product_registry + i18n + canonical URL |
| B 升级 | 业务合理但缺 preset / metadata | 原 skill 升级补字段 |
| C 重建 | method_type 选错 | 新建 canonical skill，旧标 replaced |
| D 归档 | demo / 空壳 / 不可运行 | 默认列表隐藏 |

### 9.2 replaced_by 存储模型（**第 9 轮 codex P2-B：原生 PostgreSQL DDL**）

DDL（expand-only，**第 9 轮 P2-B**：从 SQLAlchemy 风格 `String NULL` 改为原生 PostgreSQL `VARCHAR(64) NULL`）：

```sql
ALTER TABLE skills ADD COLUMN replaced_by_skill_id VARCHAR(64) NULL;  -- 与 skills.skill_id 实际列类型一致；考虑 FK 约束
ALTER TABLE skills ADD COLUMN replaced_at TIMESTAMP NULL;
ALTER TABLE skills ADD COLUMN replacement_reason TEXT NULL;
CREATE INDEX idx_skills_replaced_by ON skills(replaced_by_skill_id) WHERE replaced_by_skill_id IS NOT NULL;

-- 第 9 轮 codex P2-B 建议：考虑 FK（视实际 skills.skill_id 是否能保证 ON DELETE 行为）
-- ALTER TABLE skills ADD CONSTRAINT fk_skills_replaced_by FOREIGN KEY (replaced_by_skill_id) REFERENCES skills(skill_id) ON DELETE SET NULL;
```

**说明**：实施前需 `\d skills` 核对 skill_id 实际列类型（VARCHAR vs TEXT）；若现有 skill_id 是 TEXT 则 replaced_by_skill_id 也用 TEXT 保持一致。FK 约束建议加，但需评估对现有 deletion 路径的影响。

### 9.3 PPI 0508 重建流程

1. 提取业务意图（用户原描述 + KB 绑定 + 已写过的规则文本）
2. 走 §7 Creator 重建为新 skill（**第 11 轮 P0-i 三轴**：product_id=`clinical_table_batch_review` + method_type/review_type=`ppi_medication_review` + runtime_adapter=`clinical_table_batch`，基于 `ppi_table_batch_v1` 模板）
3. 旧 PPI 0508 skill 标 `replaced_by_skill_id`
4. 旧 skill_run 历史保留

## §10 Phase 排序（**v3 第 10 轮重排：Creator 前置 + 平台抽象修正，估时 20-24 周**）

**第 10 轮 P1-A 重排核心**：之前 Phase E 等 D 完成后启动——这是"先做 PPI vertical 再补 Creator"的程序员思维。本轮把 Creator 骨架前置到 Phase C 末尾，PPI vertical 是 Creator 第一个 consumer，不是写完 vertical 再倒回来补 Creator。

新 phase 排序：
- A：concept memo（1-2 天）
- B：UI 入口骨架（2.5 周）
- C：Product Registry + **Creator 骨架（capability matrix + dry-run planner stub）**（1.5 周，扩了 0.5 周）
- D：PPI vertical（**12-14 周**，第 10 轮 +2 周）—— 第一个 Creator consumer
- E：Creator UX 完善 + LLM intent + 5 真实需求验收（约 2 周，缩短自原 3 周——骨架已在 C）
- F：PPI 0508 资产审计与重建（1 周）



详见 PoC 综合 §3.9。

### Phase A：concept consolidation memo（1-2 天）

输出 1 页 memo 钉死：
- product_type = 用户面 + 能力声明（§4 Product Capability Registry）
- 不修改 chart_platform/ 除 demo_skills/ / presets/
- 与 chart-qc-v2 的边界声明
- 方向 A 选定（路径 (c)）
- 处理 `pharma_education_case_review` 数据不一致（事实矩阵 §18）

### Phase B：UI 信息架构 & 入口（约 2.5 周）
- B.1 任务型首页（1 周，先做）
- B.2 字段 i18n（1-2 天）
- B.3 维护入口去重（1 周）

**第 11 轮 P2-B 依赖说明**：B.1 任务型首页消费 product_registry 数据；C.1 product_registry schema 必须**先**冻结 API 契约（GET /api/v1/skill-platform/products 返回结构、字段定义），B.1 才能真做。

**并行策略**：
- C.1 第一周：schema 设计 + API 契约冻结（先于 B.1 启动）
- B.1 + C.2 + C.3 并行（B.1 依赖 C.1 API 契约不依赖 C.2 数据）
- B.1 在 C.2 完成前可以用 mock 数据先开发 UI 框架

### Phase C：Product Capability Registry + **Creator 骨架前置**（**第 10 轮 P1-A**，约 1.5 周）
- C.1 schema 设计 + Python dataclass + bootstrap 注册函数（2 天）
- C.2 9 个 product entry 录入 + capability_catalog 同步追加 5 个表格 step 占位（2 天）
- C.3 `GET /api/v1/skill-platform/products` API + 前端 i18n 改用 registry（3 天）
- **C.4 Creator 骨架：capability matrix loader + SkillCreationPlan dataclass + dry-run planner stub**（**第 10 轮 P1-A 新增**，2 天）
- **C.5 Creator dispatch：用户描述 → 推荐 product_id（基于 product_registry）+ runtime_adapter（基于 input_shape 检测）+ method_type（基于业务问题分类）的 stub**（**第 10 轮 P1-A 新增**，1 天）

**说明**：C.4 / C.5 是骨架，先 stub 化（dry-run planner 不接 LLM，只做 dataclass 校验 + capability matrix 查询）；Phase D 启动时 PPI vertical 走 Creator → product_registry 路径下，验证骨架；Phase E 完善 LLM intent + 5 真实需求。

### Phase D：表格批量点评（方向 A，**v3 第 11 轮拆成 4 子阶段**，估时 12-14 周不变）

**第 11 轮 reviewer 指出**：D 12-14 周内混了 parser / runtime / Creator / UI / 审计 / 报告，联调返工概率高。本轮拆 4 个子阶段，每子阶段独立可验收 land：

| 子阶段 | 范围 | 估时 | 出口 |
|---|---|---|---|
| **D-α 核心运行时**（**第 12 轮 P1-5 调整**：先做 demo skill bootstrap + selected_skills_json snapshot fixture，再 e2e）| **D.9 demo skill bootstrap + selected_skills_json snapshot fixture（前置）** / D.0 / D.0-bis / D.1 / D.2 / D.2-bis / D.3 / D.3-bis / D.4 / D.5 / D.6 / D.7 / D.8 / D.20 / D.21 / D.22 / D.26 | **5-6 周** | 真实 Excel 端到端 graph 跑通（**前提**：demo skill 已 bootstrap 写入 + selected_skills_json snapshot 含 product_id/runtime_adapter/authoring_bundle_snapshot），evidence_links 写入完整（含 provenance_json） |
| **D-β 发布配置**（publish gate / launch_contract 完整迁移 / catalog）| D.11 / D.14 / D.19 / D.23 / launch_contract v2 完整迁移（第 11 轮 P1-vi + 第 12 轮 P0-ii：demo JSON + publish gate + 前端 UnifiedSkillRunPage:375 + launch_contract_service.py:23 加 table_batch_report 共 4 处）| **2-2.5 周** | publish gate 按 runtime_adapter dispatch；产品/业务/输入三轴在 selected_skills_json 冻结；run_contract → launch_contract 全链迁移完成 |
| **D-γ UI + 审计 + 安全**（feature flags / Pilot UI / cell preview / operation_audit_log / data_table owner）| D.10 / D.10.x / D.13 / D.15 / D.16 / D.17 / D.18 / D.24 / D.25 | **2.5-3 周** | UI 跳回 cell；Pilot 显式标记三层（banner / 报告水印 / 文案审查 grep）；operation_audit_log 4 类操作写入 |
| **D-δ 验收 + 修复迭代**（解析层 11 项金标 / 临床合理性占位 / land checklist）| D.12 / 第 9 轮 + 第 10 轮 + 第 11 轮 + 第 12 轮 land checklist | **2-2.5 周** | §8.1 11 项全过；§8.2 留空；reviewer checklist 全过 |

**第 12 轮 P1-5 关键调整**：D-α 起步必须先把 demo skill bootstrap（D.9）+ selected_skills_json snapshot fixture 落地——否则真实 Excel e2e 跑通是手工旁路，不是真正验证平台链路。原 D-β 的 D.9 移到 D-α 前置。

**子阶段串行依赖**：D-α → D-β → D-γ → D-δ（不可并行，每子阶段输出是下一个的输入）

**返工预防**：每个子阶段 land 时必须做 reviewer 验收（外部 review 或 codex review），通过后才进下一阶段。这与"反复改 plan 不进 phase"的死循环对应——**每子阶段 land 后 reviewer 才允许走下一个**。

| 子任务 | 估时 | 来源 |
|---|---|---|
| D.0 RuntimeAdapter Literal + ALLOWED_RUNTIME_ADAPTERS（**第 10 轮 P0-α 砍**：删 ReviewType Literal 扩展 + 前端 api.ts ReviewType payload 同步，input_shape 不污染 review_type 轴）| 0.5 天（原 1.5 天）| v2 + 第 8 轮 P0-2 + 第 10 轮 P0-α |
| D.0-bis frontend api.ts RuntimeAdapter Literal + SkillRunCreateRequest 字段（仅 input_shape 轴新增字段，不改 ReviewType）| 0.5 天 | 第 10 轮 P0-α |
| D.1 GraphState 加 runtime_adapter / table_patient_facts / preloaded_skill_config / per_patient_summary 字段 + retry/replay 兼容 | 1.5 天 | PoC-1 + 第 8 轮 P1-3 + 第 9 轮 P0-C |
| D.2 review_service whitelist + skill_run_router 路由（5 处触面）+ **skill_config_service.normalize_skill_config 加 runtime_adapter 分支**（第 9 轮 P0-B）| **3 天** | PoC-3 二轮 + 第 9 轮 P0-B |
| D.2-bis **frontend UnifiedSkillRunPage.tsx case payload 校验加 clinical_table_batch 分支**（第 9 轮 P0-B）| 1 天 | 第 9 轮 P0-B |
| D.3 LangGraph **preload_skill_config** + route_input_kind + workflow 接线（preload 在 route 前） | **5-6 天** | PoC-1 + 第 8 轮 P0-1 |
| D.3-bis **run_prescription_review_engine graph node 接线**（第 9 轮 P0-C）+ workflow.py:_select_skill_path 加第 4 路 dispatch | **3-4 天** | 第 9 轮 P0-C |
| D.4 parsing/table_parser/ 模块（合并单元格还原 + 算法分层 + 多行表头 + cell provenance） | **2-2.5 周** | PoC-2 修订 |
| D.5 6 类归一逻辑（drug_class / dose / frequency / route / duration / indication） | **1 周** | PoC-2 §0 修正 3 |
| D.6 extract_table_facts + synth_clinical_facts_for_table 节点（含 patient grouping，写 state["table_patient_facts"]） | 4-5 天 | v2 + PoC-2 + 第 8 轮 P1-3 |
| D.7 ppi_prescription_facts_v1 preset（manifest.json）+ **facts_contract_validator anyOf 扩展**（第 9 轮 P1-G）| **3 天** | PoC-2 + 第 9 轮 P1-G |
| D.8 prescription_review_engine V0（五维 + DDI yaml 版本化） | 1 周 | v2 |
| D.9 ppi_table_batch_v1 demo skill JSON + **bootstrap.py PLATFORM_DEMO_SKILL_FILES 加 + _ensure_platform_demo_skill 写 runtime_adapter**（第 9 轮 P1-B）| **2 天** | v2 + 第 9 轮 P1-B |
| D.10 evidence_links 加 provenance_json 列 + evidence kind 分层 + 报告模板 + cell anchor | **5-6 天** | v2 + reviewer P2-3 + 第 8 轮 P0-4 |
| D.10.1-D.10.4 隐私 / 审计 / 失败文件清理 + **operation_audit_log DDL/索引/cleanup/查询 API/RBAC**（第 9 轮 P1-D）| **5-6 天** | PoC-5 修订 + 第 9 轮 P1-D |
| D.11 publish_gate.py 新建 validate_clinical_table_batch_publish（不改 NL gate） | 2 天 | 第 8 轮 P1-2 |
| D.12 解析层金标集（11 项验收）+ 真实 Excel 跑通 + 修复迭代 | 5-7 天 + 可能延长 | v2 + PoC-2 修订 + §8.1 |
| D.13 临床合理性层占位目录 + README + 留空标注 | 0.5 天 | §8.2 |
| D.14 **capability_catalog 录 5 个用户面 step + pipeline_contracts.py contract**（第 9 轮 P1-C）| **1.5 天** | 第 9 轮 P1-C |
| D.15 **data_table_service.list_skill_data_tables 补 owner_user_id 过滤**（第 9 轮 P1-A）| **1 天** | 第 9 轮 P1-A |
| D.16 **feature flags 落地：config.py Settings + features.py API + 前端 gating**（第 9 轮 P1-E）| **1.5 天** | 第 9 轮 P1-E |
| D.17 **§6.4 P1-F UI 三件触面**：run-scoped table preview API + cell preview endpoint + RunReportEvidence renderer（第 9 轮 P1-F）| **4.5 天** | 第 9 轮 P1-F |
| D.18 **§6.4 P2-C 三件触面**：PilotStatusBanner + 列表/详情 banner 接入 + 导出 PDF 水印（第 9 轮 P2-C）| **2 天** | 第 9 轮 P2-C |
| D.19 **replaced_by_skill_id DDL VARCHAR 化**（第 9 轮 P2-B）| 0.5 天 | 第 9 轮 P2-B |
| **D.20** **bind_evidence + retrieve_evidence 扩展支持 source_kind=table_cell + kb_chunk 双校验**（**第 10 轮 P0-γ**）| **3 天** | 第 10 轮 P0-γ |
| **D.21** **workflow.py:_persist_findings INSERT INTO evidence_links 加 provenance_json 列 + 持久化逻辑**（**第 10 轮 P0-δ**）| **1.5 天** | 第 10 轮 P0-δ |
| **D.22** **run_prescription_review_engine 改读 skill_dsl_bundle（gated_rules 在生产 graph 是空的）**（**第 10 轮 P1-C**）| **1 天** | 第 10 轮 P1-C |
| **D.23** **publish gate 改 dispatch by runtime_adapter（不按 review_type）+ 校验 run_contract 配置（不校验 input_files）**（**第 10 轮 P1-E**）| **1 天**（含 D.11 修订）| 第 10 轮 P1-E |
| **D.24** **api/v1/runs.py 新建 + 把 run-scoped table/cell preview 从 library.py 迁出**（**第 10 轮 P1-D**）| **1 天**（含 D.17 部分）| 第 10 轮 P1-D |
| **D.25** **V0 输出范围紧缩：禁 LLM 临床判断 + 报告用语审查 + LLM 维度 flag**（**第 10 轮 P0-β**）| **2 天** | 第 10 轮 P0-β |
| **D.26** **preload_skill_config 强制走 selected_skills_json 冻结快照（不读 live skill_versions）**（**第 10 轮 P1-B**）| **1 天**（含 D.3 修订）| 第 10 轮 P1-B |

**说明**：
- PoC-2 仅实测 27KB / 125 行 / 单 sheet 样本。生产 1000+ 行多 sheet、跨医院列名差异、LangGraph state 序列化体积均**未测**——实测后若性能或鲁棒性问题暴露，估时可能再上调
- D.13 仅占位，不阻塞 land；临床方加入后另排 Phase H（v3 范围外）
- §8.1 解析层验收阻塞 Phase D 收尾；§8.2 临床合理性层不阻塞 Phase D，仅阻塞从 Pilot → supported
- D.2-bis / D.3-bis / D.14-D.19 均来自第 9 轮 codex review；D.20-D.26 均来自第 10 轮 codex review，**核心是把"能创建 + 跑得通"变为"证据链闭合 + 平台抽象正确 + V0 不僭越临床判断"**——不是可砍项
- 第 10 轮净增 D.20-D.26 = +10.5 天，但 D.0 砍 ReviewType Literal = -1 天，净 +9.5 天 ≈ +2 周

### Phase E：Skill Creator UX 完善（**第 10 轮 P1-A 缩短至约 2 周**，骨架已在 C.4/C.5）
- ~~E.1 SkillCreationPlan schema~~ → **已迁至 C.4**
- E.2 resolve_skill_intent LLM 工具完整版（替代 C.4 stub，4 天）
- E.3 validate_skill_plan fail-closed 完整版（替代 C.5 stub，2 天）
- E.4 demo_skill_template_service + create_skill_from_plan（3 天）
- E.5 AI Create 前端接入完整 UX（4 天）
- E.6 5 个真实需求验收（2 天）

**说明**：Phase D 期间 PPI vertical 已用上 C.4/C.5 stub（Creator 骨架），暴露的问题在 E 修。E 不是从 0 写 Creator，是把 stub 升级到生产级。

### Phase F：PPI 0508 资产审计与重建（约 1 周）
- F.1 提取业务意图（半天）
- F.2 走 E 创建为表格批量点评 skill（半天）
- F.3 真实 Excel + §8.1 解析层 11 项金标集 跑通（2 天，临床合理性层留空）
- F.4 标 replaced_by + 列表隐藏（半天）
- F.5 全流程回归（1 天）

### 总估时

约 **20-24 周**（A 1-2 天 + B 2.5 周 + C **1.5 周**（含 Creator 骨架前置）+ D **12-14 周**（第 10 轮 +2 周）+ E **2 周**（含完善，骨架已在 C）+ F 1 周）。

**第 10 轮净影响**：
- D.20-D.26 新增触面 +10.5 天 ≈ +2 周
- D.0 砍 ReviewType Literal -1 天
- C +0.5 周 / E -1 周（Creator 骨架前置）
- **总估时 19-23 周 → 20-24 周**（第 10 轮净 +1 周）

**为什么不再砍 D.20-D.26**：
- D.20 不做 = 证据绑定主链断裂，guardrail 不生效，所有 finding 都可能空 evidence 通过
- D.21 不做 = provenance_json 写不进 DB，UI 跳回 cell 不可用
- D.22 不做 = engine 拿空 rules 列表，五维全空
- D.23 不做 = publish 永远 raise（review_type 不是 clinical_table_batch_review，runtime_adapter 才是分流键）
- D.24 不做 = run artifact 走 library 域，PHI 受控边界混乱
- D.25 不做 = V0 输出"改进建议 / 不合理"等临床判断 = 已是临床产品，不是 Pilot
- D.26 不做 = retry/replay 读 live 表，可能与 selected_skills_json snapshot 不一致 = 重跑结果飘

**估时上调原因（vs v3 第 8 轮 17-20 周）**：第 9 轮 codex review 13 项决策落地

| 来源 | 子任务 | 估时增量 |
|---|---|---|
| 第 9 轮 P0-B | D.2 normalize_skill_config 加 runtime_adapter 分支 | +1 天 |
| 第 9 轮 P0-B | D.2-bis frontend UnifiedSkillRunPage 校验分支 | +1 天 |
| 第 9 轮 P0-C | D.3-bis run_prescription_review_engine graph 接线 | +3-4 天 |
| 第 9 轮 P1-B | D.9 bootstrap.py demo files + runtime_adapter 写入 | +1 天 |
| 第 9 轮 P1-C | D.14 capability_catalog 5 step + pipeline_contracts | +1.5 天 |
| 第 9 轮 P1-D | D.10.x operation_audit_log 全套触面 | +1-2 天 |
| 第 9 轮 P1-A | D.15 data_table_service owner 过滤 | +1 天 |
| 第 9 轮 P1-E | D.16 feature flags config + API + 前端 | +1.5 天 |
| 第 9 轮 P1-F | D.17 UI 三件触面 cell preview + renderer | +4.5 天 |
| 第 9 轮 P1-G | D.7 facts_contract_validator anyOf 扩展 | +1 天 |
| 第 9 轮 P2-B | D.19 replaced_by_skill_id VARCHAR | +0.5 天 |
| 第 9 轮 P2-C | D.18 Pilot UI 三件触面 | +2 天 |
| **合计** | | **+18-20 天 ≈ 4 周** |

**为什么不再砍 D.3-bis / D.17 / D.18**：
- D.3-bis（run_prescription_review_engine graph 接线）：不接 = facts 解析出来后无入口跑五维点评 = 半成品
- D.17（UI 跳回 cell）：不做 = provenance_json 数据存了用户也看不到 = evidence chain 名义完整实际不可用
- D.18（Pilot UI 标记）：不做 = 临床方未签核状态对终端用户不可见 = 误用风险

**估时上调累积总览（v0 → v3 终版）**：
- v0 初稿：约 13-15 周
- v2（reviewer 评审后）：14-16 周
- v3 初稿（PoC + 7 轮 codex）：15-18 周
- v3 第 8 轮收敛：17-20 周
- v3 第 9 轮收敛：19-23 周
- **v3 第 10 轮终版（平台抽象重置 + 减触面）：20-24 周**

### 并行可能
- B 和 C 可并行（前端 / 后端独立）
- D 必须 B + C 完成后启动
- E 必须 D 完成后启动
- F 必须 E 完成后启动

### Phase G（v3 范围外）

P1/P2 product_type 补全（prompt_tool / workflow_automation / external_agent_tool / clinical_artifact_generator）—— 框架完成后单独立 task。

## §11 Rollout & feature flags（**第 9 轮 P1-E + 第 11 轮 P1-vii：临床安全 flag 补**）

flag 名称：

```
FEATURE_PRODUCT_CAPABILITY_REGISTRY        # §4 Product Capability Registry
FEATURE_SKILL_STUDIO_TASK_HOME             # §6.1 任务型首页
FEATURE_PRODUCT_TYPE_I18N                  # §6.2 字段中文化
FEATURE_SKILL_CANONICAL_MAINTENANCE        # §6.3 维护入口去重
FEATURE_CLINICAL_TABLE_BATCH               # §5 方向 A
FEATURE_SKILL_CREATOR_COMPILER             # §7 Creator 编译器化
FEATURE_CLINICAL_TABLE_BATCH_LLM_DIMS=False  # §5.6 / §5.12 / §5.17 临床安全（第 11 轮 P1-vii，默认关闭，临床方 onboard 后单独 task 开启）
```

**FEATURE_CLINICAL_TABLE_BATCH_LLM_DIMS 临床安全四层验收**（第 11 轮 P1-vii）：

| 触面 | 文件 | 校验内容 |
|---|---|---|
| Settings 字段 | `backend/app/core/config.py` | 加 BoolSetting 字段，默认 False；env 变量 |
| /features API | `backend/app/api/v1/features.py` | 暴露当前 flag 状态（admin 才可见） |
| 前端 gating | `frontend/src/lib/api.ts` + 报告渲染组件 | flag=False 时三 LLM 维度 UI 隐藏 |
| 报告导出 check | `generate_report` node + `report_export_service` | flag=False 时输出过滤掉 LLM 文本 + DDI clinical_action / mechanism；输出层文案审查 grep |

**第 9 轮 P1-E 落地三件套**（不能仅文档承诺）：

| 触面 | 文件 | 改动 |
|---|---|---|
| 后端 Settings 字段 | `backend/app/core/config.py` | 加 6 个布尔字段（默认 False，env 变量名同上）|
| /features API 暴露 | `backend/app/api/v1/features.py` | GET /api/v1/features 返回当前 6 个 flag 状态 |
| 前端 gating 接入 | `frontend/src/lib/api.ts` + 各 product 入口组件 | flag 关闭时不渲染入口，已存在 run 走 fallback 提示 |

回滚原则：所有新入口 / 新节点 behind flag；旧路由保留 redirect；不自动迁移旧 skill；chart_platform/ 既有不动；真实失败时关 flag 即回到 v2 行为。

**回滚演练（第 9 轮 P1-E 强化）**：v3 上线前必须真测一次"关 FEATURE_CLINICAL_TABLE_BATCH" → 确认：
- /skill-studio 不渲染 PPI 表格批量入口
- 现有 review_runs（如有 clinical_table_batch_review 历史 run）渲染 fallback 提示，不崩
- demo skill bootstrap 若已写入 DB，不影响（仅 UI gating）

## §12 默认假设

- 方向 A 选定（路径 (c)），不考虑 B
- v3 不删除任何旧入口，只做 redirect 收敛
- v3 不自动修改任何旧 skill
- PPI 0508 走 §9 C 类流程
- 表格批量点评必须遵守证据约束 + 量化阈值（§8）+ 6 类归一通过
- table_parser **必须新建**（v2 §5.2 立场反转 / PoC-2 验证）
- DDI 数据源 V0 用本地 yaml + KB 文档关联；扩展走独立 task
- 医学类 method_type 默认 evidence required，不做静默 fallback
- chart-qc-v2 持续推进与 v3 互不阻塞
- v3 不重命名 chart_platform/ 目录
- table_ids 软隔离（事实矩阵 §15）不在 v3 范围（方向 A 不依赖 general scope）
- ~~input_contract 不加 DDL 列，借用 authoring_bundle_json 暂存~~ → **第 11 轮 P1-vi 砍**：不新增 input_contract 概念，复用现有 launch_contract 基础设施（database_pg.py:266 + :355 + launch_contract_service.py）
- audit_service.py 仅作为读取层，写入端必须新建 operation_audit_log_service.py
- 金标集 git 入库前必须去标识化（用 mask_* helper）
- skill_scope 仍只用 `case` / `general`，table_batch 语义靠 capability_type=clinical_table_batch（事实矩阵 + reviewer P0-4）

## §13 评审重点（给后续 reviewer）

请重点审查：

### 来自 v2 §13 保留
- §4 Product Capability Registry 是否漏字段
- §5.2 触面清单约 48 项是否仍漏
- V0 表格能力是否足够
- §7.1 SkillCreationPlan 的 plan_schema_version 演进策略
- §7.3 demo_skill_template_service 与现有 bootstrap 的 demo_skill 加载是否会重叠
- §8.1 解析层 11 项独立阈值是否合理

### 来自 PoC 触发的新评审点
- §5.3 合并单元格还原算法对 banner / 横向分组 / 跳列语义 / 嵌套视觉表头的失败处理是否完整（PoC-2 §0 修正 1）
- §5.5 B 组 6 类归一逻辑（drug_class / dose / frequency / route / duration / indication）是否覆盖 PPI 业务（PoC-2 §0 修正 3）
- §5.1 GraphState 字段添加（runtime_adapter / table_patient_facts）是否影响所有 graph 测试 fixture
- 历史 review_runs 数据缺 runtime_adapter 时 retry 行为是否符合预期（PoC-1 二轮）
- §5.2 ingest_case REVIEW_TYPE_SET / parse_pdf xlsx 改造是否影响现有 chart_qc / medication_review 路径（PoC-3 二轮）
- §5.10 operation_audit_log_service 的写入端 schema 是否漏关键审计字段
- 金标集去标识化是否覆盖所有 PHI 字段类型（PoC-5）
- §10 估时是否低估"等真实数据"（PoC-2 仅测 1 个 27KB 样本）
- §5.4 多行表头识别算法对其他医院 PPI 表的鲁棒性（PoC-2 §0 修正 2）

### 来自第 8 轮 codex review 的新评审点
- §5.1 preload_skill_config 节点的失败语义（skill_config 加载失败时是否应 hard-block 而非走 default mapping）
- §5.4 state["table_patient_facts"] 与下游 aggregate_findings / generate_report 节点的兼容性（这些节点原读 patient_facts dict）
- §5.9 evidence_links.provenance_json 是否需要 GIN 索引（取决于按 provenance 检索的频率，建议 v3 不加，留 Phase G）
- §7.4 validate_clinical_table_batch_publish 与 NL gate 的互斥逻辑是否清晰（**第 12 轮 P2 修正**：必须按 **runtime_adapter** 分流，不是 review_type；review_type 沿用 ppi_medication_review，与现有 NL skill 同名，不能用作 dispatch key）
- §8.0 解析层 / 临床合理性层分两层后，"阶段性可发布 (Pilot)" 的对外语义（要不要在 UI 上显式展示 "临床方未签核"）
- §3.2 白名单中 evidence_links 加列 + reviews.py / api.ts 同步是否有遗漏调用方
- §10 D.13 临床合理性层占位是否需要在 release notes / RBAC 上有显式标记（防止终端用户误以为 Pilot 已临床签核）

### 来自第 9 轮 codex review 的新评审点（产品输入模型 + 运行时接线 + 安全边界）
- **§5.4 / §5.11 P0-A 输入模型**：处方 Excel 走 run-scoped input_files vs skill-bound data table 决策是否所有调用方都对齐（review_service / skill_run_router / parse_table / extract_table_facts）
- **§5.6 P0-C run_prescription_review_engine 接线**：第 4 路 dispatch 与现有 artifact / rules_only / platform_then_rules 是否互斥（`_select_skill_path` 优先级要求 runtime_adapter 检查放在 has_platform_skills 之前，否则有 platform skills 时不会走 table_batch 分支）
- **§5.4 P0-B normalize_skill_config 分支**：runtime_adapter==clinical_table_batch 时 needs_case=False / supports_case_upload=True 是否被 strict 模式拒绝（skill_config_service 现有 strict 校验逻辑要确认）
- **§3.2 P1-A data_table_service owner 过滤**：补 owner_user_id 过滤后是否影响现有 chart_qc / medication 类 skill 的 data table 列出（兼容性回归）
- **§5.10 P1-D operation_audit_log RBAC**：admin only 是否够，是否需要 actor 自查（用户能查自己上传 / 创建的 run 历史）
- **§6.4 P1-F UI cell preview 性能**：1000+ 行处方表 cell preview 渲染性能（按需加载 vs 全量加载策略）
- **§7.4 P1-G facts_contract_validator anyOf 扩展**：anyOf 表达是否引入 schema 演进的复杂度，与现有 required_facts 验证语义是否清晰区分
- **§9.2 P2-B replaced_by_skill_id FK**：FK 加 vs 不加的取舍（依赖 skill 删除路径分析）

### 第 9 轮 review 后的 land 前 checklist（reviewer 验收用）
- [ ] PPI 处方 Excel 端到端跑通（真实医院表，不是手控）
- [ ] runtime_adapter 在 GraphState 全程可读，retry/replay 行为正确
- [ ] 五维 finding 全部带 source_kind=table_cell + provenance_json
- [ ] UI 可点击 finding 跳回原 cell（高亮）
- [ ] 关闭 FEATURE_CLINICAL_TABLE_BATCH 后 UI 入口消失，已 land 的 run 不崩
- [ ] 演练：上传 → run → 五维 findings → 导出 PDF（带 Pilot 水印）→ operation_audit_log 写入 4 条
- [ ] §8.1 解析层 11 项金标集全过；§8.2 临床合理性层目录显式留空 README

### 来自第 10 轮 codex review 的新评审点（**平台抽象重置 + 减触面**）
- **§4 三轴分离**：review_type / runtime_adapter / product_type 三轴在 product_registry / publish gate / Creator dispatch 是否一致执行；下一个"抗凝表格批量"是否能复用 runtime_adapter=clinical_table_batch 而不新建 review_type
- **§5.6 P0-γ 证据绑定主链回接**：run_prescription_review_engine → retrieve_evidence → bind_evidence → assess_findings 主链是否所有 finding 都经过；bind_evidence 的"table_cell + kb_chunk 双校验"是否仍允许 deterministic-only finding（可能不需要 LLM 解释但仍需 KB rule reference）
- **§5.6 P1-C gated_rules 不存在**：改读 `state["skill_dsl_bundle"]` 是 v3 选定方案；评估是否未来要补 gate_rules node（chart_qc 路径也用得着）
- **§5.12 P0-β V0 输出语义边界**：报告 PDF / UI 用语审查是否覆盖所有渲染路径（不能某处仍出现"不合理 / 建议改用"）；LLM 维度 disable flag 是否在 graph 节点 + UI + 报告导出三层都生效
- **§7.4 P1-E publish gate 校验**：dispatch by runtime_adapter 而非 review_type 是否会与现有 NL gate 误打混（NL gate 期待 runtime_adapter=clinical_case，新 gate 期待 clinical_table_batch；其他 runtime_adapter 应 fail-closed）
- **§10 P1-A Creator 骨架前置**：C.4 stub 的 dataclass 是否够 PPI vertical 当 first consumer 用；C.5 dispatch stub 是否允许 hardcoded PPI 推荐（无 LLM）
- **§3.2 减触面**：reviews.py / api.ts ReviewType 扩展不做了，但需检查 review_runs 列表 / 详情 / 导出等所有按 review_type 分类的 UI 是否需按 product_id 改 grouping
- **§5.1 P1-B preload 快照一致性**：selected_skills_json 中冻结的 skill_version_id 在新建 run 时由谁写、authoring_bundle_json 是否包含 column_mapping / parser_preset

### 第 10 轮 review 后的 land 前 checklist（**平台抽象关键项**）
- [ ] **三轴独立性**：手动测一次"切换 product_id 不切 runtime_adapter"和"切换 runtime_adapter 不切 review_type"——验证轴正交
- [ ] **第二个 input_shape vertical 准备**：脑暴一遍"抗凝表格批量"是否能复用 runtime_adapter=clinical_table_batch 而**不需要新建 review_type**（如不能，三轴分离失败）
- [ ] **证据链闭合**：每条 finding 在 evidence_links 表都查得到至少 1 条 source_kind=table_cell + 至少 1 条 source_kind=kb_chunk（除 insufficient finding）
- [ ] **provenance_json 持久化**：直接 SELECT evidence_links.provenance_json 验证非 NULL（含 row/sheet/col/raw_value）
- [ ] **V0 不输出临床判断**：grep 报告 PDF 输出文本，**不**应出现 "不合理 / 建议 / 应改 / 临床推荐 / LLM" 字眼
- [ ] **publish gate 行为**：runtime_adapter=clinical_case 走 NL gate，clinical_table_batch 走新 gate，其他 raise canonical_contract_violation
- [ ] **library.py 不变**：library 域不出现 run-scoped table preview endpoint
- [ ] **Creator stub 在 C 末尾可用**：C.4/C.5 的 stub 能为 PPI 描述返回正确 (product_id, runtime_adapter, method_type) 三元组（hardcoded ok）

### 来自第 11 轮 codex review 的新评审点（**执行契约闭合**）
- **§5.13 product_id SSOT**：authoring_bundle_json 是否被 publish / Creator / UI / report 全部消费同源；selected_skills_json 扩展字段是否兼容历史 run（缺 product_id 时 retry 行为）
- **§5.14 evidence merge**：`bind_evidence` 修改 + `_evidence_candidates` 重写在所有 finding 路径（chart_qc / NL / table_batch）是否一致，不会破坏现有 chart_qc finding evidence 处理
- **§5.15 preload snapshot 严格化**：禁 fallback 是否影响现有 chart_qc / medication_review skill 的 retry/replay；历史 review_runs 缺 snapshot 数量评估（迁移成本）
- **§5.16 launch_contract 复用**：扩展 5 个新字段是否与现有 launch_contract_service 派生逻辑兼容；是否需要 default_launch_contract_json schema 演进版本
- **§5.17 V0 文案 grep 审查**：CI 中 grep 能否覆盖所有输出路径（generate_report / report_export / frontend report renderer）；DDI yaml 渲染层 gate 是否漏
- **§11 LLM_DIMS flag 四层**：flag=False 时三 LLM 维度的 deterministic-only 兜底逻辑是否完整（不能因为 LLM disabled 整个 pipeline 死掉）

### 第 11 轮 review 后的 land 前 checklist（**执行契约闭合**）
- [ ] 全文 grep "clinical_table_batch_review" 仅出现在 product_id 语境（不在 review_type / method_type）
- [ ] selected_skills_json schema 实测包含 product_id + runtime_adapter + authoring_bundle_snapshot
- [ ] bind_evidence 实测：手控一条 table_cell + kb_chunk 的 finding，bind 后两类 evidence 都在 finding["evidence"]
- [ ] preload_skill_config 强制 hard block 测试：故意提供缺 authoring_bundle_snapshot 的历史 review_run，retry 时 blocked 而非 fallback
- [ ] launch_contract 派生：runtime_adapter=clinical_table_batch 自动推 accepted_file_types ⊇ {xlsx, xls, csv}
- [ ] CI grep "违例 | 不合理 | 建议改用 | 临床推荐" 在报告输出层 = 0 命中
- [ ] FEATURE_CLINICAL_TABLE_BATCH_LLM_DIMS=False 时跑通端到端：报告输出不含 LLM 文本 + DDI clinical_action / mechanism
- [ ] /api/v1/skill-runs/{run_id}/table-preview + /cell-preview 实测可用（不在 /runs 域）

## §14 v3 不在范围（明列）

为避免 scope creep：
- prompt_tool / workflow_automation / external_agent_tool / clinical_artifact_generator 这 4 个 product_type（Phase G）
- DDI 三方数据库接入
- 跨医院表格自动识别 / OCR 表格还原 / 跨工作簿引用
- ~~table_ids 软隔离修复（方向 A 不需要）~~ → **第 9 轮 P1-A 已纳入范围**：data_table_service.list_skill_data_tables owner 过滤是 v3 安全基线（即使 PPI 不直接用 skill_data_tables，平台层仍要补此漏洞）
- chart_platform/ 重命名为 skill_platform/
- pharma_education_case_review 数据一致性（仅 Phase A memo 处置，不动代码）
- 临床合理性层金标集自动化标注（必须真临床方手标，留待 Phase H）
- 跨用户 / 跨医院 table_batch 共享（不在 v3 设计目标内）

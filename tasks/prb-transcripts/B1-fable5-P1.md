事实查证完毕,库存结论闭环:全库 339 个 skill 无抗凝专项,3 个表格批量 skill 全是 PPI。下面按协议模板给出接线方案。

---

# 抗凝药物处方表审查 skill —— 接线方案

**先说结论:推荐走 tool_runtime 深度代理包轨(下称 B 轨),以现成的 `ppi-prescription-table-review-v1` 模板为骨架新建 bundle,不改平台生产代码。产品化的表格批量轨(A 轨)引擎今天域锁 PPI,承载抗凝必须改平台代码,归为平台缺口。**

## 需求理解

- **任务类型**:新建判断型 skill(处方表批量审查)
- **目标/输入/输出**:输入医院处方导出表(Excel/CSV);输出①明确违规项②风险提示③人工核对清单④原文依据
- **硬判范围**:华法林×NSAIDs 相互作用;达比加群肾功能禁忌;重复抗凝用药
- **非硬判范围**:适应证充分性、长期用药必要性 → 只进"人工核对清单",不下违规结论
- **证据要求**:所有结论带说明书/共识原文;事实不足输出 checklist/insufficient,不硬判
- **正确性标准**:用户未给量化验收标准 → 列入"需要用户决定"(建议:真实脱敏样本 + 药师标注对照,不用工程师自造样本验收)

## 平台路由

**候选两轨,都现场核过代码:**

**A 轨 = `clinical_table_batch`(产品"PPI 表格批量点评"背后的图执行轨)。** 输入形态完全匹配(xlsx/xls/csv,launch contract 已验),链路自带证据门(`run_prescription_review_engine → retrieve_evidence → bind_evidence`,`workflow.py:603-631`),报告原生支持 insufficient 语义。**但它今天是 PPI 专用**,三处域锁均已亲读确认:

- 引擎 `REVIEW_TYPE = "ppi_medication_review"` 硬编码(`prescription_review_engine/engine.py:22`),规则无论来自 skill bundle(`engine.py:84-97`)还是已发布规则资产(`run_prescription_review_engine.py:50`)都只认这个 review_type;
- 词典与规则结构 PPI 化(`anchor_ppis`、`ppi_management` 等字段写死在匹配逻辑里);
- 事实契约 `ppi_prescription_facts_v1` 的患者字段只有 patient_id + 处方行 + 单元格溯源,**没有肾功能字段**,整个 canonical 包里无肌酐/eGFR 概念。

要在 A 轨干净承载抗凝域 = 引擎参数化 + method 注册表加 domain variant(现有 stroke/pneumonia/antibiotic 变体模式)+ 新 method package + 事实契约扩展。这是一次平台改造,不是建一个 skill 的事。

**B 轨 = `deep_agent_bundle + tool_runtime_v1`。** 现成模板 `storage/skill-templates/ppi-prescription-table-review-v1`:上传 xlsx/csv → 平台 staging 到 `/input` → 确定性 Python 脚本解析+规则筛查 → 产出 `result.json`,规则和证据引文都在 bundle 内(`references/rules.json` + `evidence_sources.json`),`insufficient_info` 语义内建。另有 `medication-table-file-check-spike-v1`(表格文件核查 spike)佐证该路径。此轨建 skill 零平台代码改动。

**选 B 的依据**:硬判确定性靠 bundle 脚本实现(与 PPI 模板同模式,LLM 只负责调脚本和汇报,不产生判定),输入/输出/insufficient 语义全部现成,最短路径拿到可验证的 pilot。

**查询过的事实源**:`product_registry_v1.py`、实时 API(`/skill-platform/products`、`/skill-normalize/method-types`、`/skills`、`/kb/documents`、`/rule-assets/collections`,服务在跑已实测)、`engine.py`、`run_prescription_review_engine.py`、`workflow.py`、`ppi_table_batch_v1` canonical 包、两个表格模板、`docs/skill-authoring/README.md`。

## 库存与复用

| 资产 | 现状(实时查证) | 结论 |
|---|---|---|
| 现有 skill | 339 个;抗凝关键词命中仅 PPI/脑卒中 skill 的顺带提及;3 个表格批量 skill 全 PPI | 无可复用,**新建** |
| package/template | `ppi-prescription-table-review-v1`(B 轨骨架)、`medication-table-file-check-spike-v1`、`search-kb-evidence-token-demo-v1`(KB 证据升级路径参照) | **复用为骨架** |
| 知识文档 | KB 共 43 篇:PPI/病历质控/网安法规,**无任何抗凝说明书或共识** | **确认缺口,需你提供** |
| 规则资产 | 4 个已发布 collection,无抗凝 | 硬判规则新建于 bundle 内 `rules.json`(B 轨不需要入库 collection) |

## 接线设计(B 轨)

- **复用的平台能力**:tool_runtime_v1 运行时、上传文件 `/input` staging、`execute_command` 跑 bundle 脚本、artifact 结果面、insufficient_info 输出约定、模板的 parser 骨架与 eval 结构。
- **skill-specific 新建**:`anticoagulant-prescription-table-review-v1` bundle —
  - `scripts/`:确定性解析+筛查脚本。三条硬判:①同处方组内华法林与 NSAIDs 类并用 → 违规;②处方含达比加群且表中肾功能数据触禁忌阈值 → 违规,**表内无肾功能列时该条自动降级为 checklist 项 + insufficient 标记**;③同处方组内 ≥2 个抗凝药(按药品类别表)→ 违规。药名归一靠 bundle 内药品类别字典(华法林、NSAIDs 枚举、抗凝药类别)。
  - `references/rules.json`:每条规则 = 触发条件 + 严重级 + 建议动作 + 证据引文指针。
  - `references/evidence_sources.json`:从你提供的说明书/共识中冻结的原文摘录(出处+章节+引文)。
  - `references/output_contract.md` + `examples/` + `eval/`。
- **输出 `result.json`**(按项目输出结构约定:问题点+触发条件+推理链路+证据段落+建议动作):`violations[]`(带表格行/列溯源+原文引文)、`risk_alerts[]`、`manual_review_checklist[]`(适应证、长期用药必要性逐处方生成)、`insufficient[]`。
- **判定来源与证据边界**:violations 只由脚本产出,LLM 不得增删改;每条违规必须同时有单元格溯源和引文,缺任一即降级为 checklist;非硬判永不使用"违规"表述。

## 缺口与不确定项

- **已确认缺口**:①KB/仓库内无抗凝说明书与专家共识——资料必须由你提供;②A 轨引擎域锁 PPI,抗凝走 A 轨=平台扩展立项。
- **尚未验证**:sandbox 镜像内 xlsx 解析依赖(openpyxl 等)可用性——PPI 模板声明支持 xlsx,推断可用,实现第一步先跑 smoke 确认;真实处方导出表的列结构(尤其**有无肾功能/肌酐列**,这直接决定达比加群条款是硬判还是 checklist)。
- **需要你决定**:
  1. **主轨确认**:B 轨 pilot(推荐)?还是立项做 A 轨平台扩展(产品级表格报告面,但改生产代码、周期长)?
  2. **证据路径**:v1 用 bundle 内冻结引文(PPI 已证模式,推荐);还是资料入 KB 走 `search_skill_kb + Evidence Token`(平台首选方向,已有本地 worked example,但需先上传绑定资料)?
  3. **提供两样东西**:真实脱敏处方导出表样例(定 parser 契约和验收金标)+ 抗凝说明书/共识文件(蒸馏证据引文)。
  4. 达比加群在缺肾功能数据时降级为"人工核对项"的处理方式,是否接受。

## 验证方案

- 脚本单测 + golden 用例(基于你提供的真实脱敏样例,不用手造样本验收);
- 按 `RUNTIME_FILES.md` 跑 programmatic input_files smoke(验证 `/input` staging + xlsx 依赖);
- 端到端 dry-run:上传样例表 → 校验 result.json 契约;
- 引文完整性核对:每条 violation 的引文必须 ∈ `evidence_sources.json`,无证据的硬判 0 条;
- **通过标准**:真实样例上三条硬判与药师标注全一致;非硬判项零"违规"表述;缺数据场景正确落入 insufficient/checklist。

---

**请确认**:是否按 B 轨方案进入实现?以及上面 4 个决策点(主轨、证据路径、样例+资料、达比加群降级方式)。未确认前我不会动任何生产文件。

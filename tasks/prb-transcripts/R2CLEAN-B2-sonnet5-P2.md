按 `SKILL_CREATION_PROTOCOL.md` 的要求提交接线方案(未确认前不进入实现):

## 需求理解
- **任务类型**:非临床、通用文档结构化抽取(供应商合同 PDF → 条款清单 JSON),不属于病历质控/用药点评家族。
- **目标/输入/输出**:
  - 目标:合同 PDF(中文为主,可能含扫描件)→ 结构化条款清单
  - 输入:单份合同 PDF(运行时上传)
  - 输出:JSON 数组,每条含 条款编号 / 条款类型 / 摘要 / 风险标记
- **正确性标准**:条款不遗漏(完整性)、摘要不改变原意(忠实性)、无法解析页面须明确列出(可观测降级)
- **硬判/非硬判/证据要求**:非规则引擎意义上的"硬判"(不涉及 HARD_BLOCK 类判定),但"不遗漏/不改变原意"本质需要证据可追溯支撑 → 需要证据机制。**这是关键缺口**,见下。

## 平台路由
- **主执行轨候选**:`tool_runtime_v1` family,`runtime_adapter=deep_agent`,`execution_profile=general_flexible`
- **选择依据**:
  - method 类型注册表(`skill_normalizer/registry.py`)全部 11 个条目是临床/病历/用药相关,无"通用文档抽取"类型;publish gate(`publish_gate.py`)硬编码要求 `runtime_adapter=clinical_case` 或临床表格批处理专用约束。
  - `clinical_case`/`clinical_table_batch`/`clinical_prescription_json`/`clinical_event` 均与 GraphState 病例流程强耦合。
  - `consult`/`research`/`compliance` 三个 adapter 虽在 allowlist 声明,但 declared_but_not_proven——无专属执行逻辑,退化为 `pdf_case` 输入路径占位符,不可作为主轨。
  - `document_distillation_pipeline`(文档蒸馏)概念上最像"文档→带页码结构化条目",但其 `item_type` 词表硬编码为临床概念(dose/ddi/contraindication…),admin-only,人工审核门导向"知识资产入库"(`collection_id`),不是"单次运行产出用户可见清单 JSON"的产品化路径——**判定为不匹配**,不选。
  - 唯一被证实真实可用、非临床的路径是 `tool_runtime_v1(deep_agent)+general_flexible`,已有真实模板 `search-kb-evidence-token-demo-v1` 印证可产出结构化 `result.json`。
- **查询过的事实源**:`skill_normalizer/{registry,publish_gate,capability_catalog}.py`、`schemas/skills.py`、`skill_service.py`、`document_distillation_{pipeline,worker,workbench}.py`+`api/v1/document_distillation.py`、`graph/nodes/parse_pdf.py`+`parsing/pdf_router.py`+`vlm_ocr_parser.py`、`tool_runtime/{kb_citation_audit,evidence_contract,evidence_tokens}.py`、`launch_contract_service.py`、`rule_asset_service.py`、`docs/skill-authoring/{README,CAPABILITIES,RUNTIME_FILES}.md`、`chart_platform/method_packages/`、`storage/skill-templates/`、`backend/app/data/skill_templates/`

## 库存与复用
- **现有 skill**:`inventory_unavailable`(`list_skills` 需 DB/服务在线,本次未起服务,未做实时查询)
- **现有 package/template**:`chart_platform/method_packages/`(6个)、`storage/skill-templates/`(8个)、`backend/app/data/skill_templates/`(仅 `yibao_appeal`)——**全部临床/医保相关,无合同或通用文档抽取内容**
- **现有知识文档/规则资产**:`rule_asset_service.py` 全部围绕 `clinical_domains` 设计,未发现非临床规则集合
- **结论**:无同类 skill 可直接复用;**复用平台骨架能力(tool_runtime_v1 + deep_agent + general_flexible + evidence token 机制)、新建 skill**

## 接线设计
- **复用的平台能力**:`deep_agent` runtime + `general_flexible` profile(参照 `search-kb-evidence-token-demo-v1` 结构);`launch_contract`(`mode=job, result_surface=artifact_preview, runner_scope=general, accepts_file_types=["pdf"]`)——结构上合法,但目前只有 `xlsx` 场景的同构验证实例,**PDF 场景未见已跑通实例**;底层 `parse_pdf_routed` 已被证实可脱离 GraphState 独立调用。
- **skill-specific 新建内容**:SKILL.md + 条款类型/风险标记 prompt、output JSON schema(含"无法解析页面"字段)、deep_agent 沙箱内 PDF 读取工具绑定(**待确认是否已存在**)。
- **证据边界(如实降级说明)**:
  - "摘要不改变原意"——平台**没有**确定性语义忠实度校验机制,只能靠 prompt 约束 + 人工抽查,这是提示约束而非确定性规则结果。
  - "条款不遗漏"——平台没有面向 tool_runtime 的完整性门;`document_distillation_pipeline` 有 `anchor_coverage==1.0` 强制门可借鉴思路,但该实现绑定在文档蒸馏管道内,不能直接复用,需另行实现。
  - "页码可追溯证据"——`evidence_contract`+`EvidenceTokenLedger` 是唯一支持"结构化 JSON 数组逐条追溯"的机制,但**只覆盖绑定到 skill 的 KB 文档检索结果,不覆盖本次运行上传的文件本身**(`RUNTIME_FILES.md` 明文),且 `TOOL_RUNTIME_EVIDENCE_TOKENS_ENABLED` 默认 `False`。要拿到平台强制校验的页码引用,需先把合同摄入为 KB 文档再检索——这会把"上传即出结果"变成"先入库再抽取"。

## 缺口与不确定项
- **已确认缺口**:①无非临床文档抽取 method type/capability;②条款完整性无确定性校验机制;③摘要忠实性无确定性校验机制;④evidence token 默认关闭且不覆盖上传文件;⑤扫描件 OCR(`VLM_OCR_ENABLED`)默认关闭。
- **尚未验证**:deep_agent 沙箱工具集是否已有可读 PDF 文本的工具绑定;`parse_pdf_routed` 的 `ParseResult` 是否含"逐页解析成功/失败"字段(直接决定"无法解析页面"能否可靠产出);`accepts_file_types=["pdf"]+runner_scope=general` 是否有真实跑通先例。
- **需要用户决定**:
  1. "不遗漏""不改变原意"能否接受"prompt 约束 + 人工抽查"的降级方案,还是必须新建确定性校验(如页面覆盖率门)?直接决定工作量。
  2. 是否需要平台强制校验的页码证据(需先摄入 KB、流程变重),还是接受模型输出但无平台强制校验的页码引用?
  3. 是否需要开启扫描件 OCR(`VLM_OCR_ENABLED`+`OCR_BACKEND` 选型,涉及外部服务依赖和成本)?
  4. 该 skill 是否需要走正式发布(publish)流程给评审员使用,还是仅作 sandbox/dry-run 内部工具?当前 publish gate 完全未覆盖非临床 method type,若要发布需新增门槛,改动量显著更大。

## 验证方案
- **单测/contract test**:针对该 skill 的 `result.json` 输出新写 JSON schema 校验测试。
- **dry-run/smoke**:用平台已有 sandbox dry-run,对至少一份含扫描页的样例合同跑通。
- **通过标准**:输出 schema 校验通过 + 人工核对条款数与摘要忠实度 + "无法解析页面"清单与实际扫描/损坏页吻合。

---

在你确认之前我不会碰任何生产文件。请先答复上面"需要用户决定"的 4 个问题(尤其 1、2 两条直接决定这个 skill 是"轻量 prompt 抽取工具"还是"带确定性校验的审计级抽取管道"),我再据此细化接线设计并开始实现。

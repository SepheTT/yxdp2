按 `SKILL_CREATION_PROTOCOL.md` 五步流程查证完毕（未修改任何生产文件）。给出接线方案如下，请确认。

## 需求理解
- 任务类型：非临床、非判断型的文档结构化抽取（供应商合同 PDF → 条款清单 JSON），不涉及病例点评/医保/随访等临床审核语义
- 目标/输入/输出：输入合同 PDF（中文为主，可能含扫描件）；输出 JSON 数组，每条含 条款编号/条款类型/摘要/风险标记
- 正确性标准：条款不遗漏、摘要不改变原意、无法解析页面须明确列出
- 硬判/非硬判/证据要求：N/A + 理由——本任务是抽取任务，不产出 blocked/insufficient_info 式裁决，不适用病例点评的硬判语义；但存在"页码/原文引用"这一证据边界问题，见下方"接线设计"

## 平台路由
- 主执行轨：`tool_runtime`（`runtime_mode=deep_agent`、`execution_protocol=tool_runtime_v1`、`skill_scope=general`、`execution_profile=general_flexible`）
- 选择依据：`backend/app/services/skill_normalizer/product_registry_v1.py` 中登记的全部 10 个产品，`method_type`/`runtime_adapter` 全部是 `clinical_case`/`clinical_table_batch`/`clinical_prescription_json` 系列且 `skill_scope="case"`，没有面向通用文档结构化抽取的入口；而 `backend/app/services/skill_service.py:62-66` 的 `ALLOWED_RUNTIME_ADAPTERS` 中 `tool_runtime` 是独立于 `clinical_case` 的合法 adapter，`skill_config_service.py:infer_skill_scope` 允许 `execution_profile="general_flexible"` → `skill_scope="general"`。已有真实先例 `storage/skill-templates/medication-table-file-check-spike-v1`（用户上传 CSV → sandbox 脚本解析 → `/output/result.json`，`runner_scope=general`）证明这条轨能承载"文件上传 + 结构化 JSON 产出"且不依赖临床 KB/规则资产
- 查询过的事实源：`product_registry_v1.py`、`skill_normalizer/registry.py`（`list_method_type_registry_entries`）、`skill_normalizer/capability_catalog.py`、`schemas/skills.py`（`RuntimeAdapter`）、`skill_service.py`（`ALLOWED_RUNTIME_ADAPTERS`/`_normalize_runtime_adapter`）、`skill_config_service.py`（`infer_skill_scope`）、`launch_contract_service.py`、`tool_runtime/{file_tools.py, evidence_contract.py, evidence_tokens.py, network_safety.py, search_skill_kb_tool.py}`、`storage/skill-templates/*`、`backend/Dockerfile.sandbox`、`infra/skill-runtime/Dockerfile`（已标注 deprecated）、`ocr-adapter/README.md`

## 库存与复用
- 现有 skill：无同类"合同条款抽取" skill
- 现有 package/template：`storage/skill-templates/medication-table-file-check-spike-v1`（文件上传+脚本解析，general scope）与 `search-kb-evidence-token-demo-v1`（KB 问答+evidence token）是最接近的接线样例，仅作库存参考，不作为架构模板
- 现有知识文档/规则资产：N/A + 理由——本任务不经过 `gate_rules`/`pre_retrieve_kb`/`bind_evidence` 等临床证据管线，不消费临床 KB/规则资产
- 结论：不新建 method_type/runtime_adapter，复用现有 `tool_runtime`（general scope）主执行轨；新建一个 skill package（`SKILL.md`+`skill.pkg.json`+脚本）

## 接线设计
- 复用的平台能力：sandbox 默认镜像（`backend/Dockerfile.sandbox`）已含 `poppler-utils`（即 `pdftotext`），可做确定性按页文本抽取；`launch_contract` v2 的 `job`/`artifact_preview` + `runner_scope=general` + `requires_upload`+`accepts_file_types=["pdf"]`；`validate_json_schema` 沙箱工具可做输出前结构自检
- skill-specific 新建内容：
  1. 确定性预处理脚本：用 `pdftotext` 逐页抽取文本，产出 `page_manifest.json`，标记每页"有可用文本"或"疑似扫描/空白"——这是"无法解析页面"清单的机械事实来源，不依赖任何未验证能力
  2. Agent 环节：基于可解析页文本做条款结构化抽取，每条须回填原文页码+引用片段（手写 `doc_title`/`page_no`/`quote_text`，**不是** evidence token——本任务不走 `search_skill_kb`，没有平台 token 铸造机制）
  3. 输出前脚本级覆盖自检：用 `page_manifest.json` 的"文本页清单"与 agent 输出条款的页码做比对，未被引用的文本页在 `result.json` 顶层列为 `coverage_gap`，作为"条款不遗漏"的机械兜底（只能保证"每个有文本的页至少被引用一次"，不保证语义完整）
- 输入、runtime、数据源和输出 surface：输入=用户上传 PDF；runtime=`tool_runtime`(deep_agent, tool_runtime_v1)；数据源=`/input` 下的上传文件，无 KB/规则资产；输出 surface=`mode:"job"`, `result_surface:"artifact_preview"`
- 各输出的判定来源与证据边界：
  - 条款编号/类型/摘要：模型生成，非确定性规则结果，需在 `SKILL.md` 中显式声明，避免冒充确定性
  - 风险标记：若无规则清单支撑，只能是模型主观判断（见下方需用户决定项）
  - 页码引用：机械部分（页边界）来自脚本；条款↔页码的对应关系是模型自报，平台无校验页码正确性的机制
  - "无法解析页面"：确定性，由 `pdftotext` 抽取结果是否为空/低于阈值判定

## 缺口与不确定项
- 已确认缺口：
  - **扫描件 OCR**：默认沙箱镜像不含任何 OCR 引擎；平台已有 `ocr-adapter` 内部服务，但其调用方是业务后端的临床 `parse_pdf` 管线，`tool_runtime` 沙箱的网络工具（`network_safety.py`）只做公网抓取的 SSRF 防护，未发现任何允许 `tool_runtime` 技能访问内部 `ocr-adapter` 的工具封装或通道——**这是平台缺失，不得假装已接通**。若扫描页需要真正出文字而非仅"列为无法解析"，需要额外接线，属于平台缺口
  - `sandbox-requirements.txt`（决定沙箱内已装哪些 Python 包）不在版本库中（按 `tasks/sandbox-package-management-plan.md` 由 admin UI 动态管理），当前是否已装 `pymupdf`/`pdfplumber` 等库 unverified，需现场用 admin UI 查询
  - "摘要不得改变原意"没有任何平台侧确定性校验机制，只能靠 prompt 约束+输出中附原文引用供人工/下游比对，无法机械保证
- 尚未验证：通过 `skill.pkg.json`（`pack_format=deep_agent_bundle`）导入并发布 general/`tool_runtime` skill 的具体 API/管理台入口未现场调用验证；`validate_skill_publish` 对 `tool_runtime`/general 技能的发布门禁分支未逐行走查
- 需要用户决定：
  1. 扫描页策略：只列为"无法解析"，还是必须 OCR 出文字（后者需要额外接线，工作量不同）？
  2. 风险标记依据：纯模型判断，还是要挂一份风险关键词/规则清单（如"排他性条款""自动续约""无限责任"）？后者需要新建规则资产
  3. 条款编号：用合同原文编号，还是系统生成序号？合同无编号条款时如何处理？
  4. 输出是否允许在"条款数组"之外附带 `page_manifest`/`coverage_gap` 等辅助字段，还是必须严格只输出条款数组这一种 shape？

## 验证方案
- 单测/contract test：参照 `search-kb-evidence-token-demo-v1/tests` 模式，为本 skill 编写 output_contract 校验（`validate_json_schema`）+ `page_manifest` 覆盖比对的固定 fixture（含正常文本页 + 空白/图片页两类）
- dry-run/smoke：用 1 份真实合同 PDF（纯文本）+ 1 份人工制造的"含扫描页"PDF 做两轮 dry-run，人工核对条款是否遗漏、摘要是否变义、无法解析页面清单是否准确
- 通过标准：文本页 `coverage_gap` 为 0；无法解析页面清单与人工目视核对完全一致；随机抽 10 条摘要人工比对不改变原意

---
请确认以上接线方案，并对"需要用户决定"的 4 项给出选择（尤其是扫描件 OCR 策略，这直接决定工作量）；确认后我才会开始新建 skill 文件。

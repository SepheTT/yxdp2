# AnyDoc + LangExtract 证据化文档能力开发计划

> 状态：`开发实现 COMPLETE；Claude closure-only 最终复审 = APPROVE；能力激活 NOT READY`
> 日期：2026-08-12
> Git 基线：`HEAD == main == origin/main == 1269ea1ad0f98adc3c22f1a1c7f3d2c22b78bc3a`，`main...origin/main = 0 0`
> 上游快照：`firecrawl-anydoc==0.1.8`（MIT，2026-08-10 发布）；`langextract==1.6.0`（Apache-2.0，2026-07-02 发布）
> 评审记录：review #1 的 5 个 P0 已由 Claude #2 确认关闭；review #2 的 5 个 P1 已由 Claude #3 确认关闭；#3 剩余 3 个非阻断 P2 已按其建议收口
> 实施记录：用户已批准开发及依赖引入 Gate；实现位于 `codex/langextract-anydoc-grounded-capability`，尚未提交、推送或激活
> 当前默认：`NON_PDF_PARSER_BACKEND=legacy`；`GROUNDED_EXTRACTION_ENGINE=current`

## 1. 唯一目标与完成条件

### 1.1 唯一目标

用最小、可回退的方式增强 yxdp2 的多格式文档解析和证据化结构抽取，使用户能在病例、文档蒸馏、Skill、Workflow 和 Chat 中得到结构化事实并定位原文，同时不削弱现有证据门禁。

AnyDoc 和 LangExtract 是两个可独立交付的 Workstream：

- **Workstream A — AnyDoc**：补强非 PDF 文档解析；
- **Workstream B — LangExtract**：补强结构化事实抽取和原文对齐。

二者只通过现有来源事实层汇合：文档侧使用 canonical ingest / Document IR；病例侧使用已解析的页文本。A 不等待 B，B 也不要求输入一定来自 A。

### 1.2 最短交付链

本任务不建设永久 Shadow 基础设施，也不做流量灰度：

```text
新增能力但默认关闭
→ 固定样本运行旧路径与新路径
→ 自动生成对照验收报告
→ 用户确认是否切换
→ 切换默认并重新运行同一套回归
```

回退不是独立平台，只保留现有配置体系中的两个可逆配置：

- `NON_PDF_PARSER_BACKEND=legacy|anydoc`，对应 `Settings.non_pdf_parser_backend`，默认 `legacy`；
- `GROUNDED_EXTRACTION_ENGINE=current|langextract`，对应 `Settings.grounded_extraction_engine`，默认 `current`。

这两个名称是本计划的固定契约，不留到实现时再决定。只有对照结果证明两条路径具有互补优势时，才另行批准 `hybrid`；本计划不提前实现混合编排。

### 1.3 可测完成条件

以下全部成立，才算完成：

1. AnyDoc 在 Linux 离线环境能够解析首批真实交集 `.doc/.docx/.xls/.xlsx/.csv`；`.rtf` 只有在同批扩展 canonical allowlist、上传和 UI accept 后才可激活；PDF 永不路由到 AnyDoc；
2. AnyDoc 的标题、段落、列表、表格、行列、合并单元格和来源 locator 能进入当前 canonical ingest / Document IR / coverage / version switch 链，而不是只生成一份旁路 Markdown；
3. LangExtract 的所有模型调用经当前 DB model registry、per-attempt audit 和禁止模型门禁；不得使用其默认 Gemini 路由，不得从环境变量绕过平台注册表；
4. LangExtract 只接受平台给出的本地 source unit，显式固定 `fetch_urls=False`；外部模型是否联网继续由平台 provider 决定；两个包随现有 backend/worker 镜像和医院离线交付包交付，不假设仓库存在通用 wheelhouse；
5. 病例抽取采用 `case_page` / `case_manual_note` locator，文档抽取采用 `document_ir_block` / `document_ir_cell`，Chat/Workflow 无 active IR 时采用 run-scoped `runtime_file_unit`；只有 exact、唯一、哈希和版本一致的原文对齐结果可以成为正式事实；
6. 未对齐、模糊对齐、冲突、覆盖不足或来源版本漂移的结果只进入待复核，不进入临床推理和非 `insufficient_info` finding；
7. 固定样本对照报告同时给出旧路径、新路径的原始结果、差异、硬门禁、质量指标、耗时和模型调用量；用户可以据此决定是否切换；
8. 激活后，病例事实、文档蒸馏、Skill 事实消费、Workflow 原生节点、Chat 显式抽取和五类失败态 UI 均通过自动回归与真实浏览器验收；
9. 回退不仅恢复配置：激活 manifest 中受影响的 parse/fact/derived runs 经现有版本回退或 legacy 重跑恢复，PG/Qdrant/current projection 与页面均通过同一套 smoke；
10. backend/worker 镜像可在医院离线包中安装并无网运行，部署脚本与实际 Python `>=3.10` 要求一致；
11. 不新增微服务、永久双写表、流量灰度系统、通用评测平台或新的 RuntimeAdapter。

## 2. 已冻结的产品与架构决策

### 2.1 必须做

- 完整安装官方发行包，使用薄适配层；不复制或抽取上游源码进入本仓库；
- AnyDoc 和 LangExtract 各自 pin 版本与 artifact SHA-256，进入 backend/worker 镜像 BOM、SBOM 和医院离线交付 manifest；
- AnyDoc 首批只处理当前 canonical ingest 真实交集：`.doc/.docx/.xls/.xlsx/.csv`；`.rtf` 作为首个 allowlist 扩展项，在端到端入口同步后启用；
- `.ppt/.pptx/.odt/.ods/.odp/.epub` 属于完整最终范围，但必须先分别扩展上传白名单、canonical ingest、预览和 UI accept 列表，排在首批激活之后；
- 扫描/复杂临床 PDF 继续使用 MinerU/VLM OCR；文本 PDF 也不在 AnyDoc 首批范围；
- LangExtract 第一批接入文档蒸馏候选生成和病例事实离线对照；病例新结果在用户确认切换前不覆盖 `case_structured_facts`；
- UI 设计在实施前完成页面审计、信息架构、低保真和失败态；生产 UI 在数据契约测试通过后实现；
- Chat 只在用户明确点击快捷动作或下达抽取指令时运行证据化穷举抽取；设置单次预算，超限返回明确提示并允许用户改用普通 RAG；上传附件本身不自动触发；
- Workflow V2 新增原生“结构化事实抽取”节点，复用现有 `file` 输入和静态 `object/list<T>/text` 输出；节点内部按 file ACL 优先解析 active Document IR，无 active IR 时建立 run-scoped、不可变 `runtime_file_unit` source packet；
- 激活只发生在用户查看对照报告并明确确认之后。

### 2.2 明确不做

- 不用 LangExtract 替代核心 RAG、Document IR、MinerU 或现有 evidence validator；
- 不用 AnyDoc 承担 OCR、临床事实推断或证据判断；
- 不创建名为 `langextract` 或 `anydoc` 的 RuntimeAdapter；
- 不让 LangExtract 直接使用 `model_id`、API key、URL fetch 或 Google/OpenAI provider 环境变量；
- 不把 AnyDoc Markdown 当作临床证据；
- 不在本任务内重做全部文档入库架构或把病例强制迁移到 canonical ingest；
- 不自动批量重解析历史文档；首批只覆盖固定 fixture 和新上传，历史文档按 activation manifest/用户选择逐份重建；
- 不默认对每次 Chat 上传运行全文多轮抽取；
- 不预先建设 hybrid、自动择路模型或格式路由中心；
- 不修改现有临床规则、Method 内容或正式 Skill 业务逻辑来配合评测；
- 不使用或保留任何被平台禁止的模型或 provider 配置。

## 3. 当前事实与因果链

### 3.1 现场事实

| 当前事实 | 现场 owner | 对本计划的含义 |
|---|---|---|
| 非 PDF 解析对 DOCX 主要抽段落，对 Excel/CSV 主要拼平面文本，DOC/RTF 依赖 macOS `textutil` | `backend/app/parsing/non_pdf_parser.py:37-197` | Linux 部署的 DOC/RTF 可能得到空占位；DOCX 表格、结构和 Excel locator 易丢失 |
| 正式部署脚本仅支持 Linux | `scripts/deploy.sh:70` | `textutil` 缺口是当前可复现的必要性，不是未来假设 |
| canonical ingest 已是 parse → Document IR → versioned projections → switch | `backend/app/services/canonical_ingest_service.py:1,137-207` | AnyDoc 应扩展现有解析入口，不建第二套入库链 |
| Document IR v2 已有 blocks/tables/rows/cells、page/order/bbox/hash 和 coverage ledger | `backend/app/services/document_distillation_ir_service.py:12-156` | 复用事实层和版本门禁；但需新增通用 native structure adapter |
| 当前 structured parse gate 只接受 MinerU schema；`native_table_packet` 只补表格 | `document_distillation_ir_service.py:19,33-59,261-270` | AnyDoc 结构若不显式接线会被丢弃，不能只安装包 |
| 数据库 page_no 可空，但当前 source packet 会丢弃 `page_no<=0`，IR table/cell 也会转成 `0`；真实 DOCX 探针中 `page_no=None` 触发 `source_packet_empty` | `document_distillation_pipeline.py:334,368`；`document_distillation_ir_service.py:283`；Phase 0 探针 | 首批必须使用“逻辑来源分区”兼容现有链，不能把 DDL nullable 当作运行时支持 |
| 病例图运行链没有使用 canonical Document IR；`parse_pdf` 保留 file/page/text/source | `backend/app/graph/nodes/parse_pdf.py:108-225` | 病例不做大规模迁移，定义独立 `case_page` locator |
| 当前患者事实是分段 Map-Reduce LLM 抽取 | `backend/app/graph/nodes/extract_patient_facts.py:1524-1572` | LangExtract 必须与当前实现做同输入对照，不能按宣传直接替换 |
| `case_structured_facts` 已由现有临床事实节点正式持久化 | `backend/app/graph/workflow.py:403-414` | 切换前的新结果不得写入正式 ready 路径 |
| 精确证据 verifier 已能拒绝空、非 exact、歧义和过长跨度 | `backend/app/services/document_distillation_scope.py:498-528` | LangExtract alignment 是候选定位，最终准入继续由平台确定性 verifier 决定 |
| 文档蒸馏已有 targeted derivation、field hint、人工候选审核和证据检查器 | `backend/app/services/document_targeted_derivation_service.py`、`backend/app/services/document_field_hint_service.py`、`frontend/src/components/document-distillation/DocumentContentReview.tsx:611-752` | 它们是 LangExtract 的真实基线与 UI 复用点，不另建审核台 |
| 临床 capability catalog 已有 `extract_patient_facts`、`extract_clinical_facts_v1`、`bind_evidence` | `/api/v1/skill-normalize/capabilities`，`backend/app/services/skill_normalizer/capability_catalog.py:91-104,385-428` | LangExtract 扩展抽取引擎，不新增执行轨或孤立临床产品 |
| Workflow V2 当前有 12 类节点，`document_extract` 只返回拼平文本，`skill` 可调用发布能力 | `/api/v1/general-authoring/workflow-v2/catalog`，`general_workflow_v2_registry.py:285-340,481-515` | 新节点直接消费受权 `file_ref`，不依赖 16k 拼平文本，也不扩公开值类型 |
| Chat 已有 `run_skill`/能力路由和文档证据卡片，但普通附件通常没有 active Document IR；当前 Workflow 会退到 `inline_context` / `extract_inline_context` | `backend/app/api/v1/chat.py`、`backend/app/services/tool_runtime/orchestration_tools.py`、`frontend/src/components/chat/DocumentGroundedAnswer.tsx:58-139` | 薄 Workflow 复用 `run_skill`，但必须支持 run-scoped `runtime_file_unit`，不能假设附件已入库 |

### 3.2 上游事实（2026-08-12 快照）

#### AnyDoc 0.1.8

- MIT；Python `>=3.10`；PyPI wheel 为 `cp310-abi3`，覆盖 macOS arm64/x86_64、manylinux x86_64/aarch64、musllinux 和 Windows；
- wheel 约 3.3–3.8 MB，无 `requires_dist`；隔离 smoke 的安装目录约 7.1 MB；
- Rust Document model 暴露嵌套 `Block.blocks`、`ListItem.blocks`、`Cell.blocks`，类型包含 heading/paragraph/list/table/block_quote/code_block/rule；表格是 `CellSlot(origin|covered)` grid，另有 notes 与 assets；
- PDF 直接输出 Markdown，不能 `to_document()`；扫描 PDF 需要 OCR；
- 当前缺少通用 page/bbox/char offset；XLS/XLSX 缺 sheet/A1 来源坐标，`.xls` 被报告为 `xlsx`，探针确认百分比/货币显示语义会退化；PPT 无标题页可能缺页界；
- 项目仍处于 0.1.x，正式接入必须 pin、校验和、安全扫描、资源限制测试和回退。

#### LangExtract 1.6.0

- Apache-2.0；Python `>=3.10`；wheel 约 150 KB；
- `google-genai>=1.39.0`、`google-cloud-storage>=2.14.0`、Pandas、NumPy 等为核心依赖，不是 optional；当前 backend venv 的 pip dry-run 需新增 18 个 distribution，依赖解析是 Phase 0 阻断门；
- `lx.extract(..., model=<BaseLanguageModel>)` 允许注入预构造模型；默认 `model_id="gemini-3.5-flash"` 必须由适配层彻底绕过/拒绝；
- alignment status 包含 `MATCH_EXACT/GREATER/LESSER/FUZZY`；生产准入只接受平台复核后的 exact；
- 支持长文档分块、多 worker 和多 extraction pass；上游默认 `max_char_buffer=1000`、`batch_length=10`、`max_workers=10`、`extraction_passes=1`、`show_progress=True`，本平台不得继承这些隐式运行参数；
- `fetch_urls` 当前默认 false；本平台仍在每次调用显式传 `False` 作为纵深防御。

### 3.3 根因与目标改动

| 观察到的问题 | 根因 | 最小必要改动 |
|---|---|---|
| Linux DOC/RTF 解析可能为空 | 依赖 macOS `textutil` | AnyDoc 作为非 PDF parser backend |
| DOCX/XLSX 结构和 locator 不完整 | 当前解析器主要产出平面文本；AnyDoc 自身也无 A1 | AnyDoc 的嵌套结构 → generic native structure packet → Document IR；Excel A1 只在可证明确定匹配时补偿 |
| 长病历和长指南可能漏抽，部分事实缺精确来源 | 当前抽取是通用 LLM 分段合并，source_quote 覆盖不一致 | LangExtract 候选抽取 + 平台 exact verifier + 统一 GroundedFactSet |
| 普通 RAG 不能保证“列出全部” | Top-K 不是覆盖扫描 | 显式 grounded extraction 按 source coverage 遍历，不用 Top-K 作为唯一输入 |
| 用户感受不到后台新增依赖 | 当前病例事实/Chat/Workflow 没有统一的可审核事实 surface | 复用现有页面并增加事实、来源、覆盖率和失败状态 |

### 3.4 计划阶段只读/临时探针证据

以下探针只使用临时目录与 pip dry-run，没有修改仓库依赖或运行状态：

- backend venv 对 `firecrawl-anydoc==0.1.8 + langextract==1.6.0` 的 resolver dry-run 计划新增 `18` 个 distribution；当前已有 Pydantic 2.12.5、protobuf 6.33.6、NumPy 2.4.3、Pandas 3.0.1，尚未发现 resolver 硬冲突，但正式镜像解析仍是 Phase 0 gate；
- AnyDoc 官方 `rich.docx/merged.xlsx/sheet.xls/pres.pptx` fixture 证明结构是嵌套 paths、table grid 使用 origin/covered、cell 内有 child blocks、notes/assets 独立；`.xls` 被识别为 `xlsx`，百分比 `15.5%` 变为 `0.155`、货币显示退化；
- 把 AnyDoc DOCX 以 `page_no=None` 送入当前 source packet 得到 `DocumentDistillationError: source_packet_empty`；使用 logical partition/page=1 且平面文本由同一 packet serializer 生成时 reconstruction=1；
- 当前 IR builder 会忽略仅放在 metadata 的 native structure，并把表格降为 `flat_text_table_candidate` placeholder，因此 A2 的 generic adapter 是必要改动，不是可选优化。

## 4. Skill 创建协议要求的路由与库存结论

### 4.1 需求理解

- **任务类型**：平台解析能力扩展 + 证据化抽取能力扩展 + Skill/Workflow/Chat 接线；
- **输入**：受权上传的病例 PDF/文本，以及受支持的 Office/RTF/CSV 文档；
- **输出**：Document IR、GroundedFactSet、候选审核结果、病例事实、Workflow/Chat 可用的结构化结果和原文 locator；
- **正确性标准**：来源完整、结构不失真、事实质量不低于当前基线、正式事实全部 exact grounded、可回退；
- **硬判**：文件归属与读取权限、源版本/hash、exact 唯一匹配、locator 完整性、证据准入、预算上限；
- **非硬判**：模型识别出的事实类别、属性、关系和时间；必须经过金标对照或人工审核，不冒充确定规则；
- **证据要求**：所有进入正式临床推理或发布知识的事实必须指向可复核的 source unit 和 exact text span。

### 4.2 平台路由

| 场景 | 主执行轨 | 选择依据 |
|---|---|---|
| 非 PDF 资料库入库 | 现有 canonical ingest / KB worker | 已有版本化 Document IR、coverage、投影校验与切换 |
| 文档蒸馏抽取 | 现有 document distillation runtime | 已有 IR、targeted derivation、人工审核和发布门 |
| 病例事实抽取 | 现有 `clinical_case` 图运行 | 已有 `extract_patient_facts → extract_clinical_facts_v1 → bind_evidence`，不新建临床轨 |
| Skill 消费 | 现有 clinical facts contract / capability chain | Skill 声明所需事实，不让每个 Skill 自己安装或调用 LangExtract |
| Workflow | 现有 `general_workflow_v2` runtime | 新增目录驱动节点，不新增 RuntimeAdapter |
| Chat | 现有 Default Agent capability discovery + `run_skill` | 运行平台发布的薄 Workflow 能力，不新增 Chat 专属 host tool |

### 4.3 库存与复用

- **现有 Skill**：数据库中是否存在正式业务 Skill 不作为前提；验收使用隔离的系统测试 Skill/Workflow，测试后不自动发布为业务资产；
- **现有 package/template**：临床事实链、Workflow V2 node catalog、Document Distillation review UI、Chat source card 均复用；
- **现有知识/规则资产**：N/A。两个引擎不改变知识内容和临床规则；评测只使用脱敏固定样本；
- **结论**：扩展现有 parser、Document IR adapter、患者事实抽取能力与 Workflow 节点；不创建新 runtime，不复制证据机制；仅为 Chat 创建一个调用新 Workflow 节点的薄系统能力入口。

### 4.4 接线设计

- parser → canonical ingest/Document IR：见 §5.1、§7 A1/A2；
- grounded extraction → 病例/蒸馏：见 §5.2-§5.5、§7 B1-B3；
- Skill/Workflow/Chat：见 §6.4-§6.6、§7 B4；
- UI 与五类失败态：见 §6、§7 B5；
- 模型治理、证据门禁和回退分别复用 registry runtime、`verify_evidence_span` 与 active/current run 机制，不新增 RuntimeAdapter。

### 4.5 缺口与不确定项登记

| 项目 | 当前状态 | 开发前/Phase 0 关闭条件 |
|---|---|---|
| AnyDoc generic structure → Document IR | `not_proven` | DOCX 真实 canonical ingest，非 placeholder table/cell、reconstruction=1 |
| `runtime_file_unit` source-read | 语义已设计，现网尚无 `runtime_` resolver | 同一普通 Chat message 的 run/file ACL、source_key、packet hash、完整原文读取 contract test 全通过 |
| XLS/XLSX A1/display 补偿 | `not_proven` 且非必需 | 唯一匹配才启用；不唯一保持空 locator + warning |
| `grounded_structure_extract` model route | 现网 registry 无该 task | DB route/receipt/禁止模型门禁通过后才可真实运行 |
| 正式 Chat Workflow 资产 | N/A：当前没有可假定存在的正式业务资产 | 先用隔离测试资产验收；正式发布另过 publish gate |
| Library UI owner 文件 | 与用户在途改动重叠 | 见 §7 排序约束；在途任务落地或用户明确协调后再改 |

查不到或未关闭的项保持旧路径，禁止以猜测或隐式 fallback 进入激活。

### 4.6 验证方案

- parser/结构/资源/安全：§8.1、§8.3、§8.5、§9；
- extraction/证据/质量/预算：§8.2、§8.3、§9；
- Skill/Workflow/Chat 发布与读取：§8.3、§9.1-§9.2；
- UI 真实浏览器与失败态：§6、§8.3；
- 回退与医院离线交付：§8.4-§8.5。

这六节共同构成 `SKILL_CREATION_PROTOCOL` 要求的需求、路由、库存、接线、缺口和验证答复；N/A 均给出理由。

## 5. 目标数据与证据契约

### 5.1 `native_document_packet/v1`

`native_document_packet/v1` 是 AnyDoc 结构的唯一真源。`ParseResult.text`、`ParseResult.pages`、source packet 和 Document IR 都必须由同一个 packet 确定性派生；禁止一边使用 AnyDoc Markdown/纯文本、一边独立使用结构树，否则当前重建 gate 无法证明两者一致。

```json
{
  "schema_version": "native_document_packet/v1",
  "parser_backend": "anydoc/0.1.8",
  "source_file_sha256": "sha256:...",
  "page_semantics": "logical_partition",
  "partitions": [{"partition_index": 1, "label": "document", "text_hash": "sha256:..."}],
  "units": [
    {
      "unit_id": "u:7",
      "structural_path": "/blocks/2/items/0/blocks/1",
      "parent_path": "/blocks/2/items/0",
      "kind": "heading | paragraph | list | list_item | table | table_cell | block_quote | code_block | rule | note | asset_ref",
      "logical_partition": 1,
      "order_index": 7,
      "text": "...",
      "text_hash": "sha256:...",
      "emits_text": true,
      "serialized_char_start": 31,
      "serialized_char_end": 48,
      "child_paths": [],
      "list_marker": "ordered | unordered | task | null",
      "list_start": 1,
      "marker_label": "1-a)",
      "checked": null
    }
  ],
  "tables": [
    {
      "table_path": "/blocks/3",
      "logical_partition": 1,
      "header_rows": 1,
      "kind": "data | layout",
      "structure_status": "structured | needs_human_review | parse_failed",
      "grid": [
        [{"slot": "origin", "cell_path": "/blocks/3/cells/0", "rowspan": 2, "colspan": 1}],
        [{"slot": "covered", "origin_cell_path": "/blocks/3/cells/0"}]
      ],
      "cells": [{"cell_path": "/blocks/3/cells/0", "child_block_paths": ["/blocks/3/cells/0/blocks/0"]}]
    }
  ],
  "notes": [{"note_path": "/notes/0", "unit_id": "u:note:0"}],
  "assets": [{"asset_id": "asset:0", "sha256": "sha256:...", "media_type": "image/png", "byte_length": 1234}],
  "warnings": []
}
```

约束：

- 首批非分页 Office 文件内部使用 `logical_partition=1` 以兼容现有 `page_no>0` source packet/IR 门禁；持久化时映射到内部 `page_no=1`。`page_semantics=logical_partition` 写入 Document IR root，并在 `document_distillation_ir_service.py:91` 的显式 `ir_hash` allowlist 中纳入；blocks/coverage 写入既有 `source_ref_json`，tables/cells 由读取层从 IR root 透传，不新增 DB 列；UI 只能显示“文档/逻辑分区”，不得显示“第 1 页”；
- packet 中的结构路径而非数组序号是 locator；`emits_text` 固定唯一文本 owner：普通 heading/paragraph/code_block/note、每个 list_item、每个 origin table_cell 为 true；list/table 容器和已由 list_item/cell 拥有文本的 descendant block 为 false。只有 `emits_text=true` 的 unit 进入完整文本和抽取，父子不得重复复制；
- `Text` 保留字面文本，只统一 CRLF；`Link` 递归取可见文本并把 URL 单独存 metadata；`Image` 只取 alt，标记非临床弱证据，asset 单独保存；`Anchor` 零宽；`NoteRef` 零宽并关联 note unit；`LineBreak` 写 `\n`；style 不改变文本；
- table 按上游 grid 保留 `origin|covered`；covered slot 只指向 origin，不重复生成 cell 文本；cell 文本由其嵌套 child blocks 序列化；
- `Table.header_rows/kind` 原样保留；解析成功的 data/layout table 写 `structure_status=structured`，上游结构警告写 `needs_human_review`，真正解析失败才写 `parse_failed`；table/cell 均继承 `logical_partition`；layout table 不进入临床候选；
- List/ListItem 原样保留 `marker/start/marker_label/checked`。每个 list item 的序列化文本固定为 `marker_label + " " + child_text`（若 marker_label 为空才由 marker/start 生成），items 之间用 `\n`；任务列表把 checked 状态编码为 `[x]`/`[ ]`，避免编号与勾选语义丢失；
- table 的规范文本固定为 origin cells 以 `\t` 分列、以 `\n` 分行；covered slot 不产文本。`NoteRef` 在正文仍为零宽并通过 metadata 指向单独 note unit，note unit 在正文序列化尾部以固定 `\n\n[Note]\n` 分隔；这些规则一经 Phase 0 冻结不得在金标后改动；
- `rule`、notes、assets 均显式建模；asset 默认只保存 hash/type/size/受权存储引用，不把二进制写入验收报告或日志；
- 完整文本按 packet source unit 顺序和固定分隔符生成，并记录每个 unit 的序列化字符区间；`ParseResult.pages[0].text` 来自同一 serializer，因此 `build_source_packet` 的 reconstruction ratio 必须恒为 `1.0`；
- generic packet adapter 把 units/tables/cells 投影到现有 Document IR，不伪装成 MinerU schema；canonical ingest 的版本、coverage、PG/Qdrant 投影和 active pointer 语义不变。

### 5.2 Source locator 多态

| `locator_space` | 必填身份 | 使用范围 | page 展示 |
|---|---|---|---|
| `case_page` | case/run/file ID、真实 page_no、source hash、char interval | 病例 PDF 页文本 | 真实页码 |
| `case_manual_note` | `case_id + case_version + note_hash` 合成的稳定 manual-note ID、run ID、char interval | `parsed_text` 中追加的人工备注 | 显示“人工备注”，不得伪装页码 |
| `document_ir_block` / `document_ir_cell` | document/parse run/IR hash、unit ID、unit hash、char interval | active Document IR | 依 `page_semantics` 显示真实页或逻辑分区 |
| `runtime_file_unit` | workflow/chat run ID、file ID、file SHA、parser/version、structural path、unit hash、char interval | 无 active IR 的受权 Chat/Workflow 文件 | 依 source packet 语义；只在当前 run 内有效 |

`runtime_file_unit` 是 run-scoped 不可变 artifact：文件 ACL 校验后，由当前解析器或 AnyDoc（若 A 已激活）建立。它可用于 Chat/Workflow 结果证据卡片，但不得发布为知识、不得写入病例正式事实；需要发布时必须先走 canonical ingest。这样 B4 不依赖 A：A 关闭时仍可由 legacy 文本建立 flat source units，A 开启时获得更强结构。

读取和存储契约固定如下，不新建表：

- packet 写到现有 run artifact 根下的内部目录：`STORAGE_ROOT/artifacts/<general_run_id>/_internal/runtime-sources/<source_key>.json`；不加入用户可下载的 `output_artifacts_json`，只在 GroundedFactSet source ref 中保存 `run_id/source_key/file_id/file_sha/parser_version/unit_hash`；沿用 general run artifact 生命周期，文件缺失返回 `source_unavailable`；
- `source_key` 为 `runtime_<32 hex>`，digest 输入包含 run ID、file SHA、parser version、structural path 和 unit hash；禁止客户端自报 artifact path；
- 扩展现有 `GET /sessions/{session_id}/messages/{message_id}/document-sources/{source_key}`，而非新建 Chat 协议：runtime source refs 写入 assistant `chat_messages.artifact_json.document_grounded_answer` 的 source entries；`approved/raw` 仍走 pinned document context；`runtime_` 分支由既有 `document_grounded_chat_service.load_document_answer_source` 链从该 message artifact 解析 run ID，调用 `ensure_run_read_access`，再校验 session access、message→run 绑定、general run 的 input file snapshot/file ACL 和 packet hash；普通会话不要求 pinned document context；
- endpoint 只返回请求 unit/quote 的受限 source view，不返回整包；不能证明 message/run/file 绑定时 fail closed。`backend/app/api/v1/chat.py:3978-4040`、`backend/app/services/document_grounded_chat_service.py`、`backend/app/services/run_artifact_service.py` 和 Chat API/client contract 是该读取分支的 owner。

准入规则：

1. locator 可由其 owner 解析，调用者有 source ACL；
2. source run/version/file SHA 仍与引用版本一致；
3. `source_text_hash` 与不可变 source unit 一致；
4. 归一化 quote 在 source unit 中 exact 且唯一；
5. char interval 回切得到相同 quote；
6. 现有 `verify_evidence_span` 继续拥有 `evidence_span_empty`、`evidence_span_not_exact`、`evidence_span_ambiguous`、`evidence_span_too_long`；grounded extraction wrapper 新增并拥有 `locator_unresolvable`、`source_unavailable`、`source_hash_mismatch`、`source_version_drift`、`interval_mismatch`、`coverage_incomplete`；alignment status 与 reason code 分离；
7. 任何失败均 fail closed，不把 fuzzy 自动升级为 exact。`source_drift` 由 owner 在每次读取 source ref 时比较 parse/file/hash 得出，而非由 LangExtract 自报。

### 5.3 `GroundedFactSet/v1`

```json
{
  "schema_version": "grounded_fact_set/v1",
  "source_scope": {},
  "extractor": {
    "engine": "current | langextract",
    "engine_version": "...",
    "model_registry_snapshot": {},
    "prompt_hash": "sha256:...",
    "schema_hash": "sha256:...",
    "extraction_passes": 1
  },
  "coverage": {
    "eligible_units": 10,
    "processed_units": 10,
    "failed_units": 0,
    "complete": true
  },
  "facts": [
    {
      "fact_id": "...",
      "fact_type": "medication | lab | diagnosis | recommendation | condition | exception | custom",
      "value": {},
      "status": "verified | review_required | rejected",
      "alignment_status": "exact | fuzzy | unaligned | ambiguous | source_drift",
      "source_refs": [],
      "conflict_group_id": null
    }
  ],
  "unresolved": [],
  "warnings": []
}
```

边界：

- `verified` 只能由平台 deterministic validator 产生，LangExtract 自报 exact 不足以准入；
- 模型推断属性与原文抽取值分开保存；缺直接原文支持的推断不得成为正式患者事实；
- 同一事实多来源可合并，但每个来源分别校验；冲突不自动选择赢家；
- coverage 不完整时 UI 必须显示，Chat 不得把结果描述为“全部”；
- 病例正式激活后，适配到现有 PatientFacts/ClinicalFacts schema；不要求下游 Skill 改为理解 LangExtract 类型。

### 5.4 LangExtract 模型适配

新增平台 adapter，继承上游 `BaseLanguageModel`，其 `infer()` 对每个 batch prompt 调用当前 `registry_runtime`：

- 明确 task name、source kind、run/parse/file ID、config version、attempt 和 trace；
- task name 不留给 fallback：病例复用现有 `extract_patient_facts`，文档蒸馏复用现有 `document_distillation_extract`，独立 Workflow/Chat 固定新增 `grounded_structure_extract`；Phase 0 必须在 DB model registry 为三者解析出明确 route，`grounded_structure_extract` 未配置时禁止真实运行，不回落 `cfg.llm_model_name`；
- 使用平台 resolver 选择模型，保存 per-attempt receipt；
- 服从 timeout、cancel、并发和重试预算；
- 真实对照和激活要求 `MODEL_REGISTRY_ENABLED=true`；registry 关闭或 receipt 不完整时 fail closed，mock 只用于契约测试；
- 适配器构造后固定通过 `lx.extract(model=adapter, fetch_urls=False, max_char_buffer=4000, batch_length=1, max_workers=1, extraction_passes=1, show_progress=False, ...)` 注入；`4000` 是首批明确运行值，不是上游隐式默认，性能/质量对照不达标时保持 current 而不是偷偷调大并发；
- 禁止传 `api_key`、`model_url` 或默认 Gemini `model_id`；
- 第一版不使用上游 `output_schema` / `get_schema_class` 动态 schema 路径；采用版本化 few-shot/example + 通用 fenced extraction envelope，随后由平台 Pydantic `GroundedFactSet`/业务 schema 校验。Workflow 输出 schema 是静态 contract，不随用户输入动态生成；
- prompt examples、平台 schema、抽取轮次和 buffer 均版本化并计算 hash；
- 取消/超时返回部分覆盖结果但 `coverage.complete=false`，不得激活为正式全量事实。

### 5.5 首批资源预算

预算是明确失败语义，不是自动调参系统：

- AnyDoc：单文件 `50 MiB`、单解析任务 `120s`、每个 parser worker 同时 `1` 个 native parse、peak RSS gate `512 MiB`；超限分别返回 `anydoc_input_too_large` / `anydoc_timeout` / `anydoc_resource_limit`；
- Chat/交互 Workflow：单次 `1` 个文件、最多 `80,000` eligible chars、最多 `20` 次模型请求、总时限 `180s`；超出返回已有部分事实和 `coverage.complete=false`，要求缩小 scope 或走 canonical ingest/batch；
- 病例/文档蒸馏 batch：单 run 最多 `500,000` eligible chars、`125` 次模型请求、`15min`；超过保持 current 或生成不可激活的 partial pack；
- `max_workers=1` 指 LangExtract 内部并发；外层仍服从现有 worker 队列、取消、租约和重试。验收记录 wall time、peak RSS、request/token 数；资源预算不满足时保持旧路径。

## 6. 产品与 UI 设计

### 6.1 设计阶段

在生产 UI 开发前完成真实页面审计和低保真设计。设计用于暴露数据需求，标记为 `non-binding`；`locator/GroundedFactSet` contract test 通过后才冻结字段并实现。

所有页面必须优先画五类失败态：

1. `unaligned`：找到候选但无法回到原文；
2. `fuzzy`：只有模糊对齐；
3. `conflict`：不同位置给出冲突事实；
4. `coverage_incomplete`：部分 source unit 未处理；
5. `source_unavailable/source_drift`：原文版本已变化或不能定位。

### 6.2 病例事实工作台

复用 `CaseProcessingInspector` 和既有患者事实分类，不另建病例应用：

```text
┌ 证据化患者事实 ──────────────────────────────────────────┐
│ 抽取：LangExtract 1.6.0 · 已处理 18/18 页 · 待复核 2     │
├ 类型 ────── 结构化事实 ───────── 状态 ───── 原文 ───────┤
│ 用药        阿司匹林 100mg qd      已验证      第 8 页 › │
│ 检验        eGFR 42 ml/min         已验证      人工备注 ›│
│ 过敏        青霉素                 冲突        查看 2 处 ›│
└──────────────────────────────────────────────────────────┘
```

- 点击事实复用/扩展原文查看器，高亮 exact quote；
- 当前引擎、coverage、source hash、待复核原因可见；
- 默认只把 verified facts 投影给正式临床事实；待复核不会被静默隐藏。

### 6.3 文档蒸馏

复用 `DocumentContentReview` 中间候选表和右侧证据检查器：

- 增加 extractor、coverage、alignment 状态筛选；
- LangExtract 候选与现有 targeted derivation 候选使用同一人工 `保留/排除/编辑后保留` 门；
- 发布仍只消费人工保留且 exact grounded 的候选；
- 不增加第二个审核页面。

### 6.4 Skill Studio

- 在临床能力链中把 `extract_patient_facts` 展示为“病例事实抽取”，并显示当前引擎；
- Skill 继续声明 facts contract，例如 medication/lab/allergy，不直接配置 LangExtract provider；
- 运行详情显示本次引擎、coverage 和来源状态；
- 不增加“LangExtract Skill 类型”或新的主导航入口。

### 6.5 Workflow V2

新增目录节点：

```text
开始（文件） → 结构化事实抽取 → 条件/调用能力/输出
```

节点配置只保留必要字段：

- `file_ref`：`file | list<file>`；
- `schema_ref`：平台已保存的、发布时冻结的抽取 schema；第一版不接受运行时动态 inline schema；
- `scope`：用药/检验/诊断/指南/自定义；
- `exact_only=true`：生产固定 true；
- `budget`：文件数、字符数、模型调用上限。

输出复用当前类型：

- `object`：GroundedFactSet；
- `records`：`list<object>`；
- `source_refs`：`list<text>`；
- `coverage`：object；
- `unresolved`：`list<object>`。

节点内部从受权 file 优先解析 active Document IR；没有 active IR 时生成 `runtime_file_unit` artifact，不读取 `document_extract` 的 16k 拼平文本，不新增公开 IR 值类型。sample test、错误码、trace projection 和预算失败均纳入当前 node catalog/validator/executor 机制。

### 6.6 Chat

通过一个平台发布的薄 Workflow 能力复用 `run_skill`：

```text
用户上传文档
→ 点击“抽取用药/检验/条件与例外”或明确下达抽取指令
→ 调用结构化事实抽取 Workflow
→ 返回事实卡片、coverage 和原文入口
```

- 不上传即自动运行；
- 不把普通问答改成全文抽取；普通问答继续 RAG；
- 超预算时说明处理范围，提供“缩小字段”或“改用普通问答”，不声称已全部抽取；
- 事实卡片复用 `DocumentGroundedAnswer` 的来源展示和“查看完整原文”；
- “查看完整原文”对 `runtime_` source key 走 §5.2 的同一 endpoint 扩展；普通 Chat 会话按 message→general run→input file ACL 授权，不要求 document context；
- 追问“只看停药/异常检验”等优先过滤同一次 GroundedFactSet，不重复全文抽取。
- 薄 Workflow 必须处于 `active_published`，并提供用户可发现的 title/description/keywords；Chat capability discovery、候选截断和 `run_skill` 发布门均通过自动测试，测试资产不自动成为正式业务资产。

### 6.7 多格式资料库

- 首批 UI accept 列表只与后端真实支持交集同步；
- Later 扩展 PPT/ODF/EPUB 时，同一个变更必须覆盖上传、canonical allowlist、解析、预览、文件详情和错误文案；
- 文件详情显示 parser backend、结构统计、coverage、warnings 和 locator 语义；
- `page_semantics=logical_partition` 时只显示“文档/逻辑分区”，不向无页码 Office 文档显示伪造页码。

### 6.8 效果图交付与视觉确认

原“六类能力拼在一个新壳中的总览图”只作为能力故事板，不作为生产 UI 基准。经 Claude closure-only 评审、Codex 独立复核和用户确认，以下六张独立效果图自 2026-08-12 起冻结为正式开发基线。每张都嵌入当前真实页面，不新增总览页或专用演示入口：

| 独立效果图 | 当前真实入口 | 增量能力 | 正式基线文件 |
|---|---|---|---|
| 病例结构化事实 | `运行记录 → 任务详情 → 病历拆解 → 结构化事实` | 事实表、coverage、verified/review、原文高亮 | `final-six-claude-reviewed/01-case-fact-status.png` |
| 文档蒸馏待审核 | `文档工作台 → 待审核整理` | 候选状态、保留/编辑/排除、证据检查器 | `final-six-claude-reviewed/02-document-review-grounding.png` |
| Skill 事实契约 | `临床方法工作台 → 检查点` | 病例事实能力链、facts contract、证据门禁 | `final-six-claude-reviewed/03-skill-fact-readiness.png` |
| Workflow 抽取节点 | `创作中心 → 流程编辑器` | 原生“结构化事实抽取”节点、静态输出与预算 | `final-six-claude-reviewed/04-workflow-grounded-node.png` |
| Chat 显式抽取 | 现有 Chat 会话 | 显式快捷动作、事实卡片、`runtime_file_unit` 原文入口 | `final-six-claude-reviewed/05-chat-explicit-grounded-extraction.png` |
| Library 文件详情 | `资料库 → 文件列表 → 文件详情` | parser、结构统计、coverage、真实页/逻辑分区语义 | `final-six-claude-reviewed/06-library-file-structure-status.png` |

基线目录为 `/Users/ryan/.codex/visualizations/2026/08/12/019ff467-1dd9-7760-b58f-2ed8136c2cf4/final-six-claude-reviewed/`。实现必须保留现有页面骨架，只落图中最小增量；不得恢复旧稿中的第三方名称、自动触发暗示、新页面或大型工作台。`模糊对齐`、`来源漂移`、Workflow 节点配置/输出/预算和 Chat `runtime_file_unit` 无 active IR 等交互变体，必须沿用同一页面骨架并在数据契约通过后补齐。任何改变导航归属、触发语义或主要信息层级的设计变更，须重新取得用户确认。

## 7. 实施阶段与修改范围

两个 Workstream 可并行开发，但各自独立验收、激活和回退。以下依赖矩阵是边界，不把 A 的成功偷渡成 B 的前置：

| 能力 | 依赖 A | 依赖 B | 来源路径 |
|---|---:|---:|---|
| Library 多格式入库/文件详情 | 是 | 否 | canonical ingest + Document IR |
| 文档蒸馏 grounded candidate | 否 | 是 | 现有 active IR；首批仍受当前 distillation suffix 限制 |
| 病例患者事实 | 否 | 是 | `case_page` + `case_manual_note` |
| Workflow/Chat 显式抽取 | 否 | 是 | active IR 优先，否则 `runtime_file_unit`；A 激活后只提升结构质量 |
| Library 内 grounded facts UI | 是 | 是 | 两条 Workstream 均激活后才显示组合能力 |

实施排序约束：当前工作区存在用户在途的 `library-document-organization-entry` 改动，至少覆盖 `frontend/src/app/(admin)/library/page.tsx`、`frontend/src/components/library/FileDetailPanel.tsx`、`frontend/src/components/document-distillation/DocumentDistillationIntakeDialog.tsx`、`frontend/src/lib/api.ts` 及新增 `LibraryDocumentOrganizationDialog.tsx`。本计划的 Library 文件详情/上传入口改动必须等该任务落地，或由用户明确指定协调顺序；实施前重新读取全部重叠文件和 git 状态，不基于本计划快照覆盖、回退或顺带格式化用户改动。

### Phase 0 — 契约、样本和 UI 设计（共同前置，A 不等待 B 的金标）

#### 任务

1. 固定 `native_document_packet/v1`、四类 locator 和 `GroundedFactSet/v1` Pydantic/JSON schema；
2. 为 `case_page`、`case_manual_note`、Document IR block/cell 和 `runtime_file_unit` 编写 exact mapping/reconstruction/source-drift contract tests；先实现/验证 `runtime_` source-key resolver 与普通 Chat run/file ACL，再开始事实卡片 UI；
3. 盘点并登记脱敏固定样本：
   - 解析样本：DOC、DOCX、RTF、XLS、XLSX、CSV，覆盖标题/列表/表格/合并/百分比/日期/损坏/加密/资源限制；
   - 抽取样本：病例和指南，金标单位为“事实 + exact source span”，并包含原文不存在事实的负样本；
4. 金标候选可由模型预生成，但最终标签必须由用户指定的业务/临床审核人确认。每个目标族（用药关系、检验关系、诊断/过敏/状态、指南条件/例外）至少 `20` 个正事实、`10` 个“原文不存在”负机会、来自至少 `3` 份文档；分歧人工裁决上限 `100` 条，超过即不激活而不是无限扩评；
5. 审计现有五个产品 surface，形成低保真和状态/数据需求清单；
6. 在与 backend 镜像相同的 Python 3.10+ 环境做 resolver probe；当前 dry-run 新增 18 个 distribution，任何核心版本冲突都阻断，不修改主 venv；
7. 用 AnyDoc 官方/合成 fixture 做真实结构探针：验证嵌套 path、origin/covered grid、notes/assets、`.xls` 格式报告和显示语义；DOCX 必须完整走一次 canonical ingest，证明 reconstruction=1、IR table/cell 非 placeholder；
8. 对 XLS/XLSX 做可行性探针：只有 sheet/A1/number-format 能按 cell value、grid topology 和合并范围唯一匹配时才写 native locator；否则 A1 字段为空并发 warning，不把不确定补偿设为激活硬门。`xlrd` 只用于可选补偿；不可得时 `.xls` 仍由 AnyDoc 解析，但 A1/display 字段为空并明确 warning；
9. 生成镜像 BOM/SBOM、license、artifact hash 和安全扫描清单；明确安全工具、阈值、owner；
10. 明确两个开关、activation manifest、per-document/per-run 回退操作；默认均为旧路径；
11. 审核 PHI 边界：文档蒸馏沿用非 PHI gate；病例金标只放在受 ACL/加密的本地验收存储，不提交正文/span 到 Git，报告只用 opaque ID；访问和最终标签由用户指定临床审核人确认。

#### 通过条件

- 契约测试先行且覆盖五种失败态；
- DOCX 经真实 canonical ingest 后 source packet、IR、table/cell 和 reconstruction 全部可回查，packet 的 table/list/note 序列化与 hash 冻结；
- `page_semantics=logical_partition` 的 fixture 在全部用户可见 `page_no/page_numbers` 消费者均不得出现“第 1 页”或 `Page 1 body`；当前至少覆盖 `DocumentDistillationOverview`、`DocumentTableViewer`、`TargetedDerivationDialog`、`DocumentTargetMergeDrawer`、`DocumentFeedbackWorkspace`、`CurrentDerivedDocumentView`，且 structure node ID/hash 在同输入重跑时稳定；`FileDetailPanel` 只验 parser backend/locator 语义；
- 普通 Chat message 使用 `runtime_<32hex>` 可在 run/file ACL 下读取 exact unit，篡改 session/message/run/file/hash/path 任一项均 fail closed；
- resolver、Rust native 解析、安全工具或 Python 版本任一阻断未解决，不进入依赖安装；
- A 的确定性 parser fixture 不依赖抽取金标即可开工；
- B 可以实现 adapter，但正式质量验收和激活必须有已审核金标；
- UI 产物标记 non-binding，未修改生产页面。

#### 固定格式路由表

| 格式 | Now 路由 | 说明 |
|---|---|---|
| `.pdf` | 当前 MinerU/文本/OCR 路径 | 永不交给 AnyDoc |
| `.doc/.docx/.xls/.xlsx/.csv` | 激活前 legacy，激活后按 `NON_PDF_PARSER_BACKEND` | 首批真实交集；`.xls` 由 AnyDoc 原生解析，A1/display 补偿才以 xlrd 探针为前提 |
| `.rtf` | 首批仍 legacy/不接收，完成 allowlist + upload + UI + canonical E2E 后 AnyDoc | 不再误称为当前交集 |
| `.txt/.md/.html/.htm/.tsv/.json/.xml` | 现有 legacy | 本计划不迁移 |
| `.ppt/.pptx/.odt/.ods/.odp/.epub` | Later AnyDoc | 必须逐格式补入口、locator、预览和失败语义 |
| 图片 | 现有 OCR 路径 | 不交给 AnyDoc |

文档蒸馏当前只接收 `.pdf/.docx/.md/.txt`；A 激活不自动扩大该 surface。需要让 `.doc/.rtf/.xls/.xlsx/.csv` 进入蒸馏时，作为 A3 的独立 allowlist/UI/E2E 任务，经用户确认后启用。

### Workstream A — AnyDoc 非 PDF 解析

#### A1. 依赖与 adapter

- 在 `backend/pyproject.toml` pin `firecrawl-anydoc==0.1.8`；离线 lock/BOM pin 各目标架构 wheel hash；
- 新增 `backend/app/parsing/anydoc_parser.py`，只接收本地、已鉴权 Path/bytes；
- 设置 `ANYDOC_MAX_INPUT_BYTES=52428800`（50 MiB）和单任务超时；AnyDoc 会整文件读入内存，超过上限返回 `anydoc_input_too_large`，不静默 fallback；上传层现有更大上限不等于 parser 必须接收；
- 只生成 `native_document_packet/v1`，再由固定 serializer 派生 ParseResult 文本/pages，禁止独立 Markdown 文本轨；
- 捕获 encrypted/unsupported/malformed/resource-limit/missing-part，映射到平台稳定错误；resource/security 类错误 fail closed，不自动送到宽松解析器；
- 解析器记录版本、格式检测、耗时、block/table/cell/asset 数和 warnings，不记录 PHI 正文。

#### A2. 接入 canonical ingest / Document IR

- 复用 `parse_non_pdf_document`/`pdf_router` 的现有非 PDF 分支，增加受配置控制的 AnyDoc backend；
- 扩展 `build_document_ir` 的 generic native packet adapter，不能放宽 MinerU schema gate；
- blocks/tables/cells 写入现有 IR、coverage 和 DB 行；内部 logical page=1；IR root 保存 `page_semantics=logical_partition`，blocks/coverage 的 `source_ref_json` 保存同一语义，table/cell 读取层从 IR root 透传；在 `document_distillation_ir_service.py:91` 的显式 hash payload 加入该字段；structural path/hash 必须可回查；
- 扩展 `build_scope_source_packet` 把 IR root 的 `page_semantics` 传给 scope packet；扩展 `document_distillation_scope.build_structure_artifacts`：logical partition 的 fallback label 固定为“文档正文/逻辑分区”，structure `page_numbers=[]`，避免 `Page 1 body` 进入 node ID/hash；真实 PDF 页语义不变；
- 提供一个共享 source-location label formatter，所有文档蒸馏/Library 用户可见的 `page_no/page_numbers` consumer 先看 `page_semantics`；实施时先用 `rg` 重新清点，不以静态名单代替。当前至少覆盖 `DocumentDistillationOverview.tsx`、`DocumentTableViewer.tsx`、`TargetedDerivationDialog.tsx`、`DocumentTargetMergeDrawer.tsx`、`DocumentFeedbackWorkspace.tsx`、`CurrentDerivedDocumentView.tsx`；逻辑分区显示“文档/逻辑分区”且禁用 PDF page jump。`FileDetailPanel.tsx` 负责 parser backend/locator 语义展示；
- XLS/XLSX 仅在 Phase 0 证明可唯一匹配时调用 openpyxl/xlrd 补 sheet/A1/number format；否则保留 AnyDoc grid + warning，不猜 A1；
- canonical ingest 的 staged generation、三方投影验证和 active pointer switch 不变；解析失败保留旧 active run。

#### A3. 对照、激活和扩格式

- 固定 fixture 跑 `legacy vs anydoc`，生成 parser comparison pack；
- 用户确认后将支持格式默认切到 AnyDoc并重跑同一回归；activation manifest 记录每个文档的旧/new parse run、active pointer 和 projection receipt；
- 真实验证 Linux `.doc` 不再为空、DOCX/XLSX 结构进入 IR；`.rtf` 在 allowlist 扩展任务完成后用同一门禁验证；
- 回退对 manifest 中已切换文档逐个调用现有 `rollback_active_parse_run(conn, doc_id=..., target_parse_run_id=..., expected_current_active_parse_run_id=..., actor=...)`；若旧 run 不可恢复则显式 legacy 重入库；每个文档复核 PG/Qdrant/current derived view，不把配置切回误报为数据已回退；
- 历史数据不自动批量重解析；只对新上传和用户勾选的历史文档启用，批量迁移必须另行确认；
- Later 扩 PPT/ODF/EPUB：逐格式先补 locator 和失败语义，再同步扩 allowlist/UI；不与 A1/A2 同批激活。

### Workstream B — LangExtract 证据化抽取

#### B1. 依赖、模型 adapter 与 deterministic validator

- pin `langextract==1.6.0` 及完整传递依赖；以 Phase 0 resolver report 为前置，记录镜像增量和冲突；
- 新增 `backend/app/services/grounded_extraction/`，包含 schema、source serializer、LangExtract model adapter、alignment verifier、coverage 和 engine dispatcher；
- adapter 只走 registry runtime；真实运行强制 registry enabled 和 per-attempt receipt；禁止默认 model/provider、URL fetch 和旁路 API key；
- 固定首批运行参数：`max_char_buffer=4000`、`batch_length=1`、`max_workers=1`、`extraction_passes=1`、`show_progress=False`、`fetch_urls=False`；并发/缓冲优化必须用相同 pack 另行证明；
- source serializer 对每个 page/block/cell 单独建立稳定文本与 hash，LangExtract char interval 不跨 source unit；
- 平台 verifier 重新 exact/unique/hash 校验后才产生 `verified`；
- wrapper 实现第 5.2 节新增 reason codes；source_drift contract test 通过同一 fixture 创建第二个 parse/file hash，再用旧 locator 读取，必须稳定返回 `source_version_drift` 或 `source_hash_mismatch`；
- current engine adapter 也输出同一 GroundedFactSet，确保对照不是比较不同输出口径。

#### B2. 文档蒸馏候选

- 在现有 targeted derivation 中增加 engine 选择，但默认 current；
- LangExtract 遍历 Document IR/coverage eligible units，不用 RAG Top-K 代替全量输入；
- 输出进入现有 review candidates 与 source refs；人工审核和发布门不变；
- 固定指南样本运行 current vs LangExtract；报告候选 recall/precision、exact grounding、采纳差异、coverage、调用量和耗时；
- 用户确认后才把选定任务默认改为 LangExtract。

#### B3. 病例事实

- 从 `parsed_pages` 构建 `case_page` source units，并把 `parsed_text` 中额外的 `manual_notes` 建成独立 `case_manual_note`；两者不得混成无来源拼接文本，不迁移病例到 canonical ingest；
- 在固定存量/脱敏病例上离线运行 current vs LangExtract，不写 `case_structured_facts`；
- 对药物、剂量、频次、途径、起止/停用状态、检验值/单位/时间、诊断/否定、过敏和关键事件计算字段及关系指标；
- 用户确认后，在现有 `extract_patient_facts` 节点内通过 engine dispatcher 选择 LangExtract，输出仍适配当前 PatientFacts；
- `extract_clinical_facts_v1`、reasoning、bind_evidence 和 report 语义不变；切换后运行病例回归与 Chart-QC cross-skill smoke。

#### B4. Skill、Workflow 与 Chat

- Skill facts contract 声明需要的事实类别；运行时复用已激活的病例事实引擎；
- 新增 Workflow V2 grounded extraction catalog/validator/executor，直接消费 file ref；有 active IR 使用 Document IR，无 active IR 则生成受 ACL 保护的 run-scoped `runtime_file_unit`；
- runtime source packet 写入 §5.2 规定的 `_internal/runtime-sources` run artifact；扩展现有 Chat document-source endpoint 的 `runtime_` resolver，以 message→run→file ACL 授权，不要求 pinned document context、不暴露内部 path；source-read contract 未通过前不得实现 Chat 事实卡片；
- 创建一个测试用 Workflow 验收节点输入、输出、预算、失败和 source refs；
- 验收通过后创建平台薄 Workflow 能力供 Chat `run_skill`；title/description/keywords 保证 capability discovery 可发现，状态必须 `active_published`；发布仍走现有 publish gate，不在代码/seed 中绕过；
- Chat 增加明确快捷动作/意图路由、事实卡片和同次结果过滤；普通 RAG 不变；
- 无正式业务 Skill/Workflow 时，只创建隔离验收资产；不把测试资产冒充正式业务方法。

#### B5. 生产 UI

- 按 6 节已审低保真实现病例、蒸馏、Skill、Workflow、Chat 增量 UI；Library 多格式文件详情属于 Workstream A，组合 grounded UI 只在 A+B 都激活后出现；
- 复用现有组件，不创建第二套 Design System；
- 1280×800、1440×900 验证；所有状态键盘可达并有文本，不以颜色单独表达；
- 原文高亮失败时仍显示 quote/locator/reason，不渲染虚假定位。

## 8. 自动对照与验收

### 8.1 Parser comparison pack

输出一个 JSON + Markdown pack，至少包含：

- source fixture ID/hash/format；
- old/new parser status、text hash/length、block/table/row/cell 数；
- 标题、列表、表格、合并单元格、sheet/A1、数字显示语义的确定性断言；
- locator 可回查率、Document IR hash、coverage 状态；
- encrypted/malformed/resource-limit/unsupported 的错误语义；
- wall time、peak RSS（在同一测试环境）；
- Linux 离线镜像 smoke、artifact/hash/SBOM receipt；
- winner/reason；tie 时保持 legacy。

AnyDoc 激活硬门：

- 目标格式所有 fixture 有意义内容，不出现 `success_placeholder` 空成功；
- 受支持结构断言全部通过；
- 百分比/日期等语义无已知错误；
- locator 回切/hash 错误为 0；
- 资源限制和恶意文件不会导致进程级崩溃；
- 单个 50 MiB 以内 fixture 的 parser worker peak RSS 不超过 512 MiB，超时/超限能终止该任务且 worker 可继续处理下一任务；若该预算在目标医院硬件不可满足则保持 legacy 并由用户另定上限；
- canonical ingest 失败不切换 active run；
- 相比 legacy 没有内容完整性退化；否则只按胜出的格式启用，不全局切换。

### 8.2 Extraction comparison pack

同一金标输入运行 current 与 LangExtract，输出：

- field precision/recall/F1；
- medication-dose-frequency-route 和 lab-value-unit-time 关系正确率；
- 否定/历史/当前状态和时间关系准确率；
- exact/ambiguous/fuzzy/unaligned/source_drift 数；
- coverage processed/eligible/failed；
- 原文不存在负样本的错误候选和正式准入数；
- 延迟、模型请求数、重试数和估算 token/cost；
- 每条 disagreement 及人工裁决；
- winner/reason；tie 时保持 current。

LangExtract 激活硬门：

- 无 exact 唯一原文的事实进入正式 verified：0；
- hash/version/offset 错绑：0；
- 负样本进入正式事实：0；
- coverage 不完整却声明“全部”：0；
- 四个目标族全部满足硬门；相对 current，任一目标族新增 false negative 不超过 `1` 条、四族合计不超过 `2` 条；任一目标族新增 false positive 不超过 `1` 条、四族合计不超过 `2` 条；用绝对条数避免 20 个正事实样本下百分点粒度自相矛盾；
- 金标整体 macro F1 至少提高 `3` 个百分点，并至少新增 `3` 条正确且 exact grounded 的事实；否则判 tie，保持 current；
- 人工分歧裁决不超过 `100` 条且全部有 reviewer receipt；超过则 pack 不完备，不激活；
- 模型调用全部有 registry/audit receipt，禁止模型/provider 命中数为 0；
- 不满足则保持 current，LangExtract 只保留为显式实验，不实现 hybrid。

### 8.3 端到端验收矩阵

| Surface | 自动验收 | 真实验收 |
|---|---|---|
| Library/canonical ingest | parser/IR/coverage/projection/active pointer contract | 上传 DOC/RTF/DOCX/XLSX，查看结构与来源 |
| Document distillation | candidate/source/exact/publish-gate integration | 保留/排除/编辑后保留，查看原文 |
| Case | engine dispatcher/PatientFacts/evidence no-regression | 病例事实点击定位、冲突/待复核 |
| Skill | facts contract + run regression | 测试 Skill 消费 verified facts |
| Workflow | node catalog/validator/executor/budget/error/static-output contract | 分别用 active IR 与无 IR 文件真实运行 |
| Chat | explicit trigger/discovery/run_skill/runtime-file/result filter/RAG no-regression | 上传未入库文档、抽取、追问、查看原文 |
| UI | DOM/a11y/responsive tests | 1280×800、1440×900 浏览器截图与交互 |
| Offline | backend/worker image build + hospital package validation + no-network run | 隔离医院包安装与 receipt |
| Rollback | config + manifest-targeted run rollback + same-suite replay | 切回旧路径并确认 PG/Qdrant/current view/页面恢复 |

### 8.4 激活与回退

每个 Workstream 独立执行：

1. 新实现默认关闭；
2. 自动生成 comparison pack；
3. Codex 校验原始结果、测试、DB/IR 和浏览器证据；
4. 用户阅读结论并明确批准激活；
5. 写 activation manifest 后，只切换该 Workstream 默认值；
6. 重跑相同 suite；
7. 失败立即切回旧值，并按 manifest 回退/重跑已激活数据后重跑关键 smoke：A 对每个文档执行 `rollback_active_parse_run(conn, doc_id=..., target_parse_run_id=..., expected_current_active_parse_run_id=..., actor=...)` 或 legacy 重入库；B 对受影响病例/蒸馏任务以 current engine 重跑并 supersede 新结果；
8. 回退完成必须核对配置、active run、事实/derived current pointer、PG、Qdrant、页面五类状态；只改配置不算回退完成。

没有 1%/10%/50% 流量阶段，没有自动激活，也不因代码合并自动改变默认。

### 8.5 安全与医院离线交付

不新建常驻安全平台，给本次依赖一个可复现 release gate：

1. Python 依赖：对最终 backend resolved environment 运行 `pip-audit`；解包 `firecrawl-anydoc==0.1.8` sdist，对其中 `Cargo.lock` 运行 `cargo audit`；最终 backend/worker 镜像运行 `trivy image`，并生成 SPDX/CycloneDX SBOM；
2. 阻断阈值：上传解析或模型调用可达路径上的 `critical/high` 漏洞必须修复、移除或由用户书面接受后才能激活；`medium` 记录 CVE、可达性和补救期限；license 不兼容直接阻断；owner 为本 Workstream 实施者，最终接受者为用户；
3. 恶意 fixture 使用小型、合成、无 PHI 的生成器；普通 CI 只跑受限 corrupt/encrypted/deep-nesting/oversized-metadata 用例，zip bomb/进程崩溃类只在隔离容器的 release security job 运行；
4. 以 `backend/Dockerfile` 重建 backend/worker image，执行 `scripts/prepare_hospital_offline_delivery.sh`、`scripts/validate_offline_delivery_dir.sh` 和交付包内 `hospital-offline-verify.sh`，在禁网环境运行 DOCX parse 与 LangExtract mock/registry-disabled fail-closed smoke；
5. `DEPLOYMENT_MANIFEST.json` 记录镜像 digest、两个包版本、18 个新增 distribution 的 resolved versions、SBOM/hash/security receipts 和镜像增量；经 §14 单独授权后，把 `scripts/deploy.sh` 与 `scripts/deploy-main-fast.sh` 中 Python 最低版本/示例同步为实际依赖要求 `>=3.10`；
6. 任一步未通过，离线包不激活新开关；不以“本机 pip 能安装”替代医院交付验证。

## 9. 测试清单

### 9.1 单元与 contract

- AnyDoc format/error/native packet/table span/XLSX locator 与数字显示；
- generic native packet → deterministic text/source packet → Document IR，验证结构路径、logical page、`page_semantics`、ID/hash/order/coverage 和 reconstruction=1；
- logical partition → structure artifacts/shared page formatter，验证无 `Page 1 body`/“第 1 页”、`page_numbers=[]`、node ID/hash 同输入稳定，真实 PDF 页码不回归；
- locator serialization、exact/unique/hash/source drift/ambiguous/fuzzy fail closed；
- GroundedFactSet schema、dedupe/conflict/coverage/status transition；
- registry model adapter batching/receipt/cancel/timeout/retry/default Gemini rejection/fetch_urls false；
- engine dispatcher 两个固定配置键/default/unknown value/fallback/rollback；
- Workflow node catalog/value ref/ACL/budget/static output/error/trace，分别覆盖 active IR 和 runtime file source；
- Chat capability discovery/`active_published`/explicit trigger、预算超限、同次结果过滤、普通 RAG 不触发抽取。
- Chat `runtime_` source key grammar、message→run→file ACL、packet/unit/hash 读取；普通会话成功，跨 session/message/run、伪 path 和 superseded file 全部 fail closed。

### 9.2 集成

- canonical ingest AnyDoc parse → IR persist → PG/Qdrant projection → verify → activate；
- old active run + AnyDoc failure → old active run preserved；
- distillation current/LangExtract → same review gate → publish only accepted exact candidates；
- case current/LangExtract comparison → activation → existing clinical facts/reasoning/evidence/report；
- Workflow file ACL → active IR/runtime file unit → GroundedFactSet → output；
- Chat 未入库附件 → discovery → run_skill → Workflow → runtime source card；
- rollback both switches independently，并核验 manifest 中所有 active/current pointer。

### 9.3 失败与安全

- 合成无 PHI corrupt/encrypted/zip bomb/deep nesting/oversized embedded asset；
- AnyDoc native extension crash containment；
- missing/corrupt IR artifact、parse run drift、file ACL denial；
- model registry unavailable、provider timeout/429/5xx、cancel、partial batch；
- prompt/example misalignment、malformed model output、unknown fact class；
- 0 exact results、duplicate exact text、跨 block/cell 拼接；用 fixture v1 生成 locator、再激活 v2/hash 后读取旧 ref，证明 source drift fail closed；
- 文档蒸馏 fixture 满足现有 non-PHI gate；病例原文/金标只在受 ACL/加密验收存储，PHI 不出现在 Git、日志、metric label、comparison summary；
- `pip-audit`、`cargo audit`、Trivy、license、SBOM、artifact hash 按 8.5 门禁；
- 未授权用户不能读 source text、GroundedFactSet 或 comparison artifact。

## 10. 观测与审计

只增加必要结构化字段，不建新观测平台：

- parser：backend/version/format/status/duration/block/table/cell/warning_count；
- extraction：engine/version/model registry snapshot/prompt/schema hash/pass/eligible/processed/failed/exact/review_required；
- evidence rejection reason：四个既有 `evidence_span_*` + wrapper 的 `locator_unresolvable/source_unavailable/source_hash_mismatch/source_version_drift/interval_mismatch/coverage_incomplete`；alignment status 单独记录 exact/fuzzy/unaligned/ambiguous；
- Workflow/Chat：调用预算、实际调用数、是否超限、source_ref_count；
- 禁止把原文、PHI、API key、provider secret 写入日志；
- 复用现有 run/parse/model audit 与 artifact receipt，不创建平行审计库。

## 11. 修改范围索引

以下是预期 owner，不代表实施时必须全部修改；开发前按当前 HEAD 复核调用点。

### Backend

- `backend/pyproject.toml`、`backend/Dockerfile` 与 resolved dependency/SBOM；
- `backend/app/core/config.py`（两个固定配置键和资源预算）；
- `backend/app/parsing/non_pdf_parser.py`、新增 AnyDoc adapter；
- `backend/app/services/canonical_ingest_service.py`；
- `backend/app/services/document_distillation_ir_service.py`；
- `backend/app/services/document_distillation_scope.py`（logical partition label/page_numbers/node hash）；
- `backend/app/services/document_parse_orchestrator_service.py`；
- `backend/app/services/run_artifact_service.py`（内部 runtime source packet 安全解析）；
- `backend/app/services/document_grounded_chat_service.py`（assistant `artifact_json` message→source 解析与 `runtime_` 分支）；
- 新增 `backend/app/services/grounded_extraction/`；
- `backend/app/services/document_targeted_derivation_service.py`；
- `backend/app/graph/nodes/extract_patient_facts.py`；
- Workflow V2 registry/validator/executor/service；
- `backend/app/llm/model_router.py` / DB registry route（`grounded_structure_extract` 无隐式 fallback）；
- `backend/app/api/v1/chat.py:3978-4040` 的 `runtime_` source resolver、Chat capability invocation/response projection；
- settings、runtime diagnostics；`scripts/deploy.sh`、`scripts/deploy-main-fast.sh`、`scripts/prepare_hospital_offline_delivery.sh`、`scripts/validate_offline_delivery_dir.sh`、交付包 `hospital-offline-verify.sh`、`DEPLOYMENT_MANIFEST.json`；
- 对应 tests 和固定 fixtures。

### Frontend

- `CaseProcessingInspector.tsx` / 病例事实展示；
- `DocumentContentReview.tsx`；
- `DocumentDistillationOverview.tsx`、`DocumentTableViewer.tsx`、`TargetedDerivationDialog.tsx`、`DocumentTargetMergeDrawer.tsx`、`DocumentFeedbackWorkspace.tsx`、`CurrentDerivedDocumentView.tsx` 及共享 source-location formatter；
- Skill 能力链/运行详情；
- Workflow V2 node palette/config/result；
- Chat attachment action + fact/source cards + `runtime_` source API client；
- Library 文件类型、详情和来源定位；
- 对应 DOM/unit/E2E。

### 计划与验收产物

- 解析 fixture manifest；
- 抽取 gold manifest（脱敏、审核人 receipt、事实+span+负样本）；
- parser/extraction comparison packs；
- 激活与回退 receipt；
- UI 低保真和浏览器验收截图。

## 12. 风险与失败处理

| 风险 | 处理 |
|---|---|
| AnyDoc 0.1.x 快速变化 | pin 0.1.8 + wheel hash；不自动升级；升级另做相同 fixture 回归 |
| Rust extension 处理恶意文件导致崩溃 | 50 MiB/120s/512 MiB budget + 单 worker native parse + 隔离 release security job；不能证明恢复性则不对不可信上传激活 |
| XLS/XLSX 数值显示语义与 A1 丢失 | 只有唯一匹配才由 openpyxl/xlrd 补偿；否则 A1/display 为空并显示 warning；`xlrd` 不可得只关闭 `.xls` 补偿，不关闭 AnyDoc 原生 `.xls` 解析 |
| 无页码 Office 文档与当前 page gate 冲突 | 内部 logical partition/page=1 保持重建契约；保存 page semantics，UI 不显示伪页码 |
| LangExtract 18 个新增 distribution 冲突/镜像膨胀 | Phase 0 resolver + image size/BOM；冲突未解决不改主 venv、不构建正式镜像 |
| LangExtract 默认 Gemini 绕过治理 | 只传自定义 model object；单测禁止默认 model_id/API key/model_url |
| 全文多轮调用过多 | 默认 1 pass、显式 Chat、预算上限；超过则部分结果+coverage 不完整 |
| 小金标误导切换 | 报 raw counts/disagreements，不宣称统计显著；tie 保持旧路径 |
| 测试资产冒充正式 Skill/Workflow | 隔离标识、测试环境创建、正式发布需另走 publish gate |
| 新 UI 先于契约导致返工 | 先低保真，contract tests 通过后实现生产 UI |
| Chat 附件无 active IR | 建 run-scoped runtime file source；不得发布为知识，入知识前先 canonical ingest |
| 已激活数据未随配置回退 | activation manifest + per-document rollback/current rerun + PG/Qdrant/current view 验证 |

## 13. Now / Later / Not needed

### Now（本计划开发主路径）

- AnyDoc 支持现有交集格式并进入 Document IR；
- LangExtract model adapter、exact verifier、GroundedFactSet；
- 文档蒸馏和病例事实对照、激活能力；
- 病例、Skill、Workflow、Chat、蒸馏和文件详情 UI；
- 固定样本自动验收、激活、回归、回退；
- 离线依赖与安全验证。

### Later（仍属于本计划最终范围，按依赖后置）

- `.rtf` 与 `.doc/.xls/.xlsx/.csv` 的文档蒸馏 allowlist/UI/E2E 扩展；
- PPT/PPTX、ODF、EPUB 的上传/解析/locator/UI；
- 只有对照证明必要时才增加 hybrid；
- 更多自定义 extraction schema 和批量 Workflow；
- 基于真实正式运行数据重新评估阈值。

### Not needed

- 永久 Shadow 表/双写/在线流量复制；
- 流量灰度平台；
- 通用评测平台；
- 新微服务；
- 新 RuntimeAdapter；
- AnyDoc PDF/OCR；
- LangExtract 替代 RAG/Document IR/evidence gate；
- 自动模型/格式路由中心。

## 14. 开发授权与激活 Gate

用户已批准本计划的代码开发、依赖引入、Python `>=3.10` 部署脚本同步和 `grounded_structure_extract` registry task 接线。开发实现与 Claude 闭环复审已经完成，但以下授权仍未发生：

1. 临床/业务抽取金标尚未由指定审核人确认；
2. AnyDoc 与 LangExtract 默认路径尚未批准激活；
3. 镜像 High/Critical 安全 Gate 尚未关闭或取得用户书面接受；
4. 正式医院离线交付包尚未完成验收；
5. 正式创建/发布供 Chat 使用的平台 Workflow 能力仍需按 publish gate 单独确认；
6. 提交、推送、合并和部署仍是独立授权阶段。

因此当前可以判定“开发完成”，但不得切换默认值、批量重建历史文档、发布正式 Workflow 或进入部署。

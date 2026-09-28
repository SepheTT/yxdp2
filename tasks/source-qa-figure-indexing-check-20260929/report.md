# 图中已识别文字未进入检索：只读核查与最小修复方案

## 结论

**根因已确认：文字没有在解析中丢失，而是在 IR → 检索投影阶段，被“整图必须经过精确版本人工接受”的既有规则排除。** 节点文字和图的连线结构共用 `graph_qa_eligible()`，目前没有独立的图中文字准入路径。不是向量检索没召回，也不是最终保留 12 条导致这张图缺席。

- 图 1 的关键文字确实存在于当前 IR；投影的排除记录明确为 `figure_graph_review_required`。
- **影响范围：16 份生效文档、39 张已有节点文字的图**没有对应可检索图单元。全部 39 张均有至少一个节点的完整文字未出现在当前可检索文本中；不能说 39 张图的所有字都完全消失。
- 第 7 页“且合并≥”是原 PDF 左右栏之间的解析块边界；后半句就在下一条 active、可检索 chunk。**存在句子被分块，不存在这段后半句被截掉丢失。**
- 最小修复：复用已有 IR 的节点文字，建立与图结构审核分开的文字证据通道；保留整图连线审核门，补齐投影、精确读取、模型可见来源和引用状态；已有资料只需重建投影及索引，无需重新解析。

本次未实现方案，也未验证修复后的完整答案。判定为 **READY：只读诊断及方案完成**，不是上线验收通过。

## 1. 核查范围、版本和证据

此次从线上数据库、当前解析产物、已部署源文件及原 PDF 重新读取，没有把上次报告作为事实依据。代码行号均指本目录 `live-code/` 中保存的**线上源文件副本**，对应仓库路径为 `backend/app/...`；本地主目录 HEAD 为 `de090999…`，比相关线上代码旧，未用它的行号冒充线上行号。未改动表题修复分支。

| 核查项 | 实际结果 |
| --- | --- |
| 文档 | 《中国血脂管理指南（2023年）》 |
| doc_id | `a3364a73-1b7c-4a7e-867d-213d1898b694` |
| files.lifecycle_status / 文档可检索 | `active` / `true` |
| active parse | `prun_bac3e661242aab0ba9a75f486432c261` |
| active projection | `drp_8e6c7c7db9304938aafc0f2349c0a9e3` |
| PDF | 35 页；本次直接渲染核对第 7 页，印刷页 227 |
| 原 PDF SHA-256 | `f90d5cf043c4850b6a0ad86b973fbc10ed43c665e6c09a988b2bde3c231f7bec`，与 IR 绑定的源文件 hash 一致 |
| 图 ID | `dfigure_83216a18f2d0554d46e038a0` |
| 关键节点 ID | `fnode_f7001d677a413a4b38716800` |

该图有 35 个节点。`.figure_nodes[3].text` 包含“超高危人群:发生过≥2次严重ASCVD事件或发生过1次严重ASCVD事件,且合并≥2个高危因素”，同一节点内还有“3 缺血性脑卒中史”“5 糖尿病”“6 高血压”；`.figures[0].structure_mermaid` 也保留这些内容。原图左侧说明框可直接核对这些文字，见 `pdf-page-7.png`。

它补足了原题风险分层的关键来源，但本次只确认来源文字和系统丢失机制，不把识别结果本身、患者适用性、表 15 目标值和最终答案可靠性混为一次已通过的验收。

证据：`01_live.json`、`04_final_reads.json`、`05_findings.json`。

## 2. 丢失环节与代码位置

### 2.1 持久化链路

| 层次 | 本次实际结果 | 结论 |
| --- | --- | --- |
| 原 PDF → IR | 图中文字、节点 ID、图/节点 hash、页码、bbox、识别收据均存在 | 识别结果已保存 |
| IR → projection | 图的 `unit_coverage`、`excluded_units` 均为 `excluded_with_reason`，reason=`figure_graph_review_required`，`chunk_ids=[]` | **首个确定的排除点** |
| projection → kb_chunks | 投影和 kb_chunks 均 795 条；figure_node/figure_edge 为 0；“缺血性脑卒中史”命中为 0 | 不是已有图 chunk 在落库时丢失 |
| kb_chunks → retrieval_chunks | 同一 doc/parse/projection 的 795 条均能匹配，并且 active、is_searchable=true | 现有记录没有在词法索引层丢失 |
| projection → Qdrant | 对该 doc+projection 做只读 count：795 个 point；figure_node/figure_edge point 为 0 | 与上游无图投影一致；未做向量生成或相似度检索 |

### 2.2 直接代码证据

以下文件均在 `backend/app/services/`，除另行说明外：

| 文件:行号 | 当前行为与判断依据 |
| --- | --- |
| `document_structure_contract.py:219`（条件在 230–236） | `graph_qa_eligible()` 要求提取状态可审核、`graph_review_status=accepted`、graph hash 精确匹配、非空 reviewer、parse 绑定一致；仅“识别成功”不够 |
| `document_retrieval_projection_service.py:1459` 附近 | 普通 block 通道排除 visual block，不能靠图的原始 block 绕过图通道 |
| `document_retrieval_projection_service.py:1710` | 在生成节点和连线之前调用 `graph_qa_eligible()`；失败就写 `figure_graph_review_required` 并 `continue`，整图节点/连线均不投影 |
| `document_retrieval_projection_service.py:1926`、`:1950` | 证据重建也对 figure_node/figure_edge 再执行同一图审核门；只改生成分支仍会校验失败 |
| `canonical_ingest_service.py:966`、`:1047`、`:1055` | 分别将投影写入 kb_chunks、词法索引与 Qdrant；Qdrant 沿用投影 payload，未在这里补回 IR 图文字 |
| `document_retrieval_gateway.py:1687` | 结构加载再次检查图资格，另核对审核记录和 graph/mermaid hash；只把新 chunk 塞进索引仍不足以让它通过读取 |

当前图实际状态为 `graph_extraction_status=needs_human_review`、`graph_review_status=unreviewed`、`qa_eligible=false`；当前 parse 的图审核记录 **0 条**，排除了“已有接受记录但只看了原始 IR 状态”的误判。

## 3. 有意设计，还是遗漏？

**当前排除是明确的既有设计，不是偶然漏写节点循环。** 缺的是“已识别文字不依赖整图连线审核即可作为带边界的来源”这一细分能力。

规则出处（原文件及摘录检索结果已存 `rules/`、`05_rule_queries.json`）：

- `tasks/document-knowledge-structural-fidelity-and-state-plan-2026-08-13.md:449`：无 accepted review 不得 qa_eligible。
- 同文件 `:741`：自动 graph schema 校验不能证明语义真实；新增 exact parse/hash 的管理员整图接受/拒绝门，未 accepted 不进入问答。
- `tasks/document-reupload-visual-structure-root-fix-plan-2026-08-14.md:224`：图形不能因 source QA 可用而绕过 figure gate；只有 exact graph hash 的 accepted review 才使 QA eligible。
- 对应测试 `backend/tests/unit/test_document_structure_contract.py:110` 起，验证 exact accepted review。

**直接原因不是“PDF 文字层核对失败”。** 此处挡住它的是整图审核状态。原 PDF 的图中文字层确有乱码，但“文字层乱码”和“图审核门拒绝”是不同事实。

这道门有具体理由：当前图的 `ambiguities` 明确记载，部分表格相邻单元格按视觉顺序补成的边“不代表真实流程跳转”，部分语义关系仍需核对，还有遮挡/转录不完整的提示。因此不能把整图标为 accepted，也不能将自动生成的 `natural_language_paths` 全部当成原文。

## 4. “且合并≥”是否被截断

| 顺序 | chunk_id | 原文边界 |
| --- | --- | --- |
| 122 | `kbc_ed07c8857adec44e8b5d099d5b64c8494f12e39c` | 末尾为“事件且合并≥” |
| 123 | `kbc_5a0dcc6422b486510690728c0e9d8b92165cff6d` | 开头为“2个高危险因素者列为超高危人群，其他ASCVD患者列为极高危人群。” |

两条均在 PDF 第 7 页，均 active、可检索。第一条只有 91 字符，`window_count=1`、`char_start=0`、`char_end=91`，其 evidence_text 与对应 IR block.text 完全相同；第二条也与其 IR block.text 完全相同。

原始 `raw_ocr_payload.json` 的 `.pages[6].items[2].content.text` 和 `.pages[6].items[3].content.text` 就已经是上述两块。原 PDF 左栏末尾是“且合并≥”，右栏顶部是“2个高危险因素者……”。因此是**解析按左右栏分块、投影保留分块**，不是 projection 字数上限、数据库字段长度或模型输入裁剪导致后半句消失。

若只交付第一条，仍会造成语义不完整，但那属于相邻证据的读取覆盖问题。本任务不因此扩大到全局拼段、提高名额或修改正文切分。

## 5. 全库影响范围（只统计数量）

口径：线上 `files.lifecycle_status='active'` 的知识库文档；仅使用每份文档当前 active parse/projection。以有非空 `figure_nodes.text` 的 figure_id 为已识别文字图；单纯图题不算，尚未识别出节点文字的图不算。还检查了 Mermaid 有内容但节点文字为空的情况，本次为 0。

| 统计 | 数量 |
| --- | ---: |
| 生效知识库文档 | 60 |
| 有 active parse/projection 且成功读取 IR | 57 |
| 没有 active parse 的文档 | 3 |
| 当前 IR 图总数 | 141 |
| 有节点文字的文档 / 图 | **16 / 39** |
| 有文字但没有图 projection chunk 的图 | **39** |
| 有文字但没有 active 可检索图 chunk 的文档 / 图 | **16 / 39** |
| 至少一个完整节点文字在任意可检索 chunk 中也不存在的图 | **39** |
| 所有节点完整文字均未在任意可检索 chunk 中找到的图 | 4 |
| 非空节点 / 完整节点文字未命中任意可检索 chunk | 541 / 383 |
| IR 文件读取错误 | 0 |

39 张图中，38 张 `needs_human_review`、1 张 `structured`；有效审核状态均为 unreviewed，均不满足 graph_qa_eligible。未导出其他文档的逐图内容。

“任意可检索 chunk”的补充比对去除空白和转义换行、忽略大小写，以完整节点文本连续包含关系判断；不是语义相似度评测。158 个节点文字可在其他文本处找到，并不意味着存在可引用的图节点身份。主统计 **16/39** 由同图身份的投影/索引缺失确认，不依赖相似度或模型判断。

证据：`02_population.py/.json`，包含 SQL、返回数量、聚合口径、IR 扫描 hash 和统计；没有全库模型评测。

## 6. 资料问答当前能否接纳图

**不能端到端接纳；底层识别到 figure 这个类型不等于资料问答已支持它。**

| 环节 | 当前状态 |
| --- | --- |
| Gateway 类型识别 | `document_retrieval_gateway.py:3046` 可将已有 figure_node/figure_edge 映射成 `source_type=figure` |
| 图结构加载 | `:1546`、`:1687` 把图单元绑定到 Mermaid/graph 并要求 exact accepted review |
| 原文读取 | `document_source_reading_service.py:1186` 能表示 figure，但 Query 按调用方的 supported_source_types 筛选 |
| Source QA 接线 | `source_qa_service.py:352`、`:355` 仅允许 paragraph、heading、table_row，排除 figure |
| 结构身份校验 | `document_source_reading_service.py:1362` 当前只针对 table_row，新增文字路径需要自己的 figure/node 精确验证 |
| S 编号准入 | `source_qa_service.py:408` 是已验证单元的通用身份绑定，不应绕过 reader 直接往 sources 注入图文字 |
| 模型可见来源 | `document_source_limited_explanation_service.py:172` 中凡有 structural_ref 都要求 table_context_binding（`:189`）；直接送图会报 table_context_missing |
| 最终来源再验证 | `document_source_reading_service.py:1980` 重读并比较精确身份和文字；新文字 receipt/节点绑定必须在这里保持一致 |

此外，共用受控工具的 `_supported_source_types()`（`agent_controlled_excerpt_tool_service.py:3234`）也只允许正文、标题、表格行。本次最小方案限定 Source QA，不顺带开放其他 agent 工具的图读取权限。

## 7. 最小修复方案（只写方案，未实施）

### Now：闭合“图中文字 → 可检索 → 可引用”

1. **分离文字资格与整图结构资格。** 保留 `graph_qa_eligible()` 对边、路径和结构推理的限制，增加限定于图中文字的资格判断。仅接纳已有节点 text 与 node_id/text_hash、figure_id、parse/IR/file hash、页码、图及节点 bbox、asset_hash/crop_transform 和已有识别收据能精确绑定的内容。缺绑定、hash 不一致、parse_failed/unsupported、明确拒绝或已知文字损坏的内容仍不得成为确定证据；不能为了放行而伪造人工审核。
2. **复用现有 figure_node 投影和节点身份。** 在新的投影策略中，把合格节点序列化为“图中文字”证据；保留换行、列表、否定、阈值、条件和同一说明框的标题。图题有原文才附带；本例 figure.caption 为空，不凭图数组序号伪造“图1”标签，使用页码、figure_id 和原图定位保证可追溯。
3. **节点文字与连线分开。** 新文字单元明确 `text_only`（具体字段由实现中的合同定义），不携带可当作事实使用的整张 Mermaid、自动路径、未接受边或视觉邻近推断。一个说明框的完整文字可以支持框内显式陈述；跨节点关系只有在原文明确写出、或现有结构审核确已接受时才有来源支持。
4. **不丢节点内条件。** 复用现有有界窗口和完整单元机制；节点超过单片额度时保留 node_id、各片 char range、text hash 和完整性状态。在原有额度内交付所需连续片，额度不足就明确未读全；不能把半段条件标成完整节点。无需扩大扫描窗口或最终候选数。
5. **补齐读取与引用链。** Gateway 加载精确节点文字，Reader 验证图/节点身份，Source QA 新冻结策略启用 figure 文字单元，model_evidence_unit_view 增加图文字分支，沿用 `admit_units` 签发 S 编号和最终再验证。引用展开保留图/节点 ID、原文范围及页码。

### 来源边界与证据规则

需要与表格相当的**来源绑定及程序识别状态**，但不能把 `ocr_accepted` 说成人工确认准确。可复用该状态值，在新图文字 receipt 中明确 reason/contract 来自视觉识别、不是 PDF 文字层逐字核对；至少绑定：

`doc_id + parse_run_id + projection_id + figure_id + node_id + page_no + source_file_sha256 + document_ir_hash + asset_hash + crop_transform/bbox + node_text_hash + evidence_text_hash + char range`。

本例已有识别收据来自历史视觉模型结果；本次只读取它，不重新调用。该 receipt 证明“这个文字来源于这份文件的这个图区域”，不证明 OCR 字字正确，也不接受整图结构。向模型和读者保留 `program_recognized`、`human_review=unknown/unreviewed` 及对含义有影响的限制；不能冒称 `text_layer_verified`，也不能错误提示为 MinerU 正文识别。

这样仍满足“每条结论必须有证据”：引用只支持交付节点文字及其显式条件，未读节点、未审核连线和图中缺失内容均不成为证据。**它保证来源可追溯，不等于新增语义审核或保证模型最终结论正确。** 不改生成提示词，不加核验轮次。

### 必要文件清单

以下是实现范围，不表示本次已修改；目录均为 `backend/app/services/`。

| 文件 | 最小必要改动 |
| --- | --- |
| `document_structure_contract.py` | 单独定义图文字资格和身份/边界规则；保持 graph_qa_eligible 原语义 |
| `document_retrieval_projection_service.py` | 新策略下输出图节点文字、记录 receipt/coverage；证据重建和校验采用同一文字规则；旧投影验证维持旧语义 |
| `canonical_ingest_service.py` | 把图文字策略写入 projection_identity 的 chunk_policy；构建与身份计算一致，避免复用旧的空图投影或触发同身份不同内容 |
| `document_retrieval_gateway.py` | 识别文字限定的 figure_node 引用；按 IR/node/hash/来源边界加载，边和路径仍走 accepted graph 门 |
| `document_source_reading_service.py` | 图文字结构身份校验、文字 materialization、完整性/额度和提交前重读一致性；不得只把 figure 加入白名单就结束 |
| `source_qa_contract.py` | 新冻结 `figure_text_policy`（具体版本名可定为 `source-qa-figure-text/v1`），验证与 hash 绑定；图文字引用状态展示 |
| `source_qa_service.py` | 仅新策略请求传递图文字能力、启用对应 source type；继续使用原 S 编号准入、引用和再验证流程 |
| `document_evidence_status_service.py` | 图文字的程序识别 snapshot/校验与限定说明，避免误套表格状态或 MinerU 提示 |
| `document_source_limited_explanation_service.py` | `model_evidence_unit_view` 按结构类型分支：图文字不再强求 table_context_binding，不把未审核 Mermaid/路径交付为事实 |

`document_retrieval_projection_repository_service.py`、`document_reading_group_service.py`、`agent_controlled_excerpt_tool_service.py` 的共用路径需覆盖回归；只有现有验证/完整单元传递确有缺口时才作必要接线，不因此开放完整 graph QA。当前 Source QA 最终发布用自身 `display_result`，无需顺带改造其他运行时的引用发布体系或 UI。

### 生效方式

- **不用重新解析。** 当前 IR 已有节点及绑定材料。复用 `projection_repair`：`canonical_ingest_service.py:3345` 起明确读取固定 active parse 的已有 IR；`:3373` 注释说明重建投影而不重建 parse facts。
- **必须生成新 projection 身份。** 在 projection chunk_policy 中加入图文字策略版本，保持旧 schema/旧策略的重建验证兼容。更新 kb_chunks、retrieval_chunks、Qdrant 后，通过现有一致性校验与 `activate_projection_pair()`（`:1564`）原子切换；禁止直接补几条 SQL 或原地改旧投影。
- 完整向量索引建立通常需要对新文本做 embedding，属于后续实施/生效阶段的模型调用和数据写入；本次没有执行，不能宣称“完整生效也能零模型调用”。仅词法验证可离线完成。
- **新旧请求需要隔离。** 新请求冻结 figure_text_policy 并绑定新 projection；旧冻结对象不补字段、不改 hash、不自动获得新来源类型。历史已完成记录保持原来源快照。活跃旧请求遇到投影切换应沿用现有 stale/版本拒绝语义，不悄悄替换成新图证据。
- 首先仅对本指南验证并激活；39 张图/16 份资料是后续显式安排的投影修复范围，不自动启动全库任务。本次没有触发任何修复。

### 测试与验收

建议扩展现有 `test_document_structure_contract.py`、`test_document_rag_vnext_builders.py`、`test_document_retrieval_gateway.py`、`test_document_source_reading_service.py`、`test_source_qa_retrieval.py`、`test_source_qa_structure.py` 及相关 model-view/recognition 测试；可新增一个集中测试文件 `test_source_qa_figure_text.py`。

1. **复现正例：** 固定本图 IR（脱敏 fixture）证明旧策略没有图 chunk；新策略可按“缺血性脑卒中史”词法命中节点，完整包含严重事件定义、≥2 危险因素、糖尿病和高血压，原有表格证据不变。
2. **证据负例：** 篡改 file/IR/asset/text hash、parse/projection、figure/node/page/bbox 或 char range 必须失败；缺绑定、拒绝、失败识别不放行；仅有字样不能授权未知边和路径。
3. **歧义边界：** 使用本图“视觉顺序边不是真实跳转”反例，确认新文字投影及模型来源不夹带这些边/自动路径；文字内明确陈述可以保留，未读取部分仍无引用授权。
4. **读取闭环：** 正常预算下 Query/Open → `admit_units` → `model_sources` → 最终重读与引用展开均能保留同一节点身份和文字；不报 table_context_missing；超额/半节点给不完整结果，不放宽任何预算。
5. **兼容：** 旧请求、旧 projection、已接受 graph、表格、表题导航和真实专业名称检查均保持原行为；新策略字段参与冻结 hash，不能被旧请求伪造启用。
6. **生效一致性：** 后续仅对本指南重建投影，parse ID、IR/file hash 不变；三处索引的新增节点身份/文本 hash 一致；构建中断不切换 active 指针，成功后一次切换。
7. **验收层次：** 先用固定候选做无模型的交付/引用闭环；再用现有词法策略回放原题，记录候选、排名、读取和模型可见来源。最终 12 条名额保持不变。若图文字已可检索但原题仍未选中，明确记录为后续检索选择问题，不能拿“可索引”冒充“已交付”。完整生成答案正确性未在本任务中验证，也不作为可索引事实的替代证据。

### Later / Not needed

- **Later：** 其余受影响文档逐批投影修复；若原题真实回放仍未交付，则另行定位候选选择；完整答案适用性验收另立范围。
- **Not needed：** 重解析、修改最终 12 条名额、换模型、开启思考、修改全局配置、改变生成提示词、增加核验轮次、开放未审核流程连线、全库模型评测。

## 8. 未确认事项及核查材料

- 没有实施新文字策略，因此尚无修改后的索引、最终排名、交付成功率或完整答案验收结果。
- 全库统计是身份和文本覆盖检查，不是对 39 张图做逐字视觉准确性验证；本次只视觉核对本指南第 7 页。
- 3 份无 active parse 的生效文件没有可供统计的图 IR，不能据此推定它们没有图。
- 现有图文字可能含小字、遮挡和分段问题；需由后续实现中的来源边界和不完整性状态如实表达，不把整图 `unreviewed` 伪装为已审核。
- 现有投影 repair 会进入索引写入和可能的 embedding 调用；本次未执行其可写流程，仅核对源码。

材料清单：

- `00_workspace.json`：开始时工作区/HEAD/代码差异；`06_final_scope.json`：结束时范围核对。
- `01_live.py/.json`：线上当前文档、parse、projection、795 条 chunk/索引状态、完整目标 IR、线上代码副本。
- `02_population.py/.json`：全库只读统计、当前图审核记录、真实投影 artifact、原 OCR 分块证据；其他文档仅保留统计及 hash。
- `03_downstream.py/.json`：下游源码、Qdrant 只读 count 请求与结果。
- `04_final_reads.py/.json`、`pdf-page-7.png`：原 PDF hash、当前页图像、模型可见格式相关源码。
- `05_summarize.py`、`05_findings.json`、`05_code_queries.json`、`05_rule_queries.json`：本地汇总、逐项依据和含行号的检索结果。
- `queries.sql`：所有本次数据库查询及参数；对应返回结果在上述 JSON 中。`live-code/`、`rules/` 保存核对的源码和规则原文。

所有数据库会话使用 `default_transaction_read_only=on`，并显式 `SET TRANSACTION READ ONLY`、结束 rollback。Qdrant 只调用 count，虽用 HTTP POST，语义为只读统计，没有创建集合、索引、point 或向量。

**本次零模型调用、零数据改动、零代码改动。** 仅新增本目录核查脚本、数据快照、图片和报告；未修改业务/生产源码、数据库、运行配置或旧计划，未重解析，未提交、推送或部署；未使用被禁止的工具、模型或 provider，未启用思考模式。

判定：根因已确认；方案可执行（尚未实施或完成上线验收）。

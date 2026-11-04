**READY：Now 1、Now 2 已实现，生成前验证完成。待用户审阅和真实模型答题验收。**

- 塔奎妥两题均接纳全文：520 个可引用单元；模型输入分别为 **181,924 字节 / 69,843 估算 token**、**181,873 字节 / 69,834 估算 token**。指定 order 全覆盖。
- 地塞米松交付 119 个单元：**28,961 字节 / 10,299 估算 token**。
- 相关回归共 **367 通过、1 跳过、0 失败**。没有调用真实模型。未提交、推送或部署。

工作区为 `yxdp2-wt-wholedoc`，分支 `fix/source-qa-whole-doc-view`，基线 `1c46b88a084bdac26921fd64edef013a8d977952`。本次仅处理 Source QA 的 Now 1、Now 2；技能、索引、数据库 schema、模型路由和部署均未改。

## 改动与原因

| 文件 / 函数 | 改动及原因 |
|---|---|
| `backend/app/services/source_qa_contract.py`：策略常量、`freeze`、`validate_frozen` | 新冻结请求使用 whole-target-document/v2、model-view/v4；继续接受 v1 全文策略与 v1–v3 视图，保留历史重放行为。 |
| `backend/app/services/document_source_reading_service.py`：`prepare_small_document_query_read` | 新全文路径按 canonical 唯一行的原文字节计资格、计读取预算。渲染体积单列，不再挡住 101KB 原文。保持所有已核验原文、原文 hash、渲染 hash 和结构绑定。整组展开后恢复 canonical 阅读顺序。unsupported 表题/表注完整交付为不可独立引用的上下文。拒绝也返回到调用方提供的 decision 字典。默认参数保持普通读取与旧冻结请求行为。 |
| `backend/app/services/source_qa_model_view.py`：`whole_document_tables`、`compact_payload` | 只压缩新全文读取标记的表格。表头、表题、表注、关系说明存一次；每行保留 S 引用、值、表号和关系索引。位置上下文复用同表已交付行的 S 编号。保留合并继承与关系不确定状态。空 cells 时保留 Host 原文回退，防止漏字。普通 Top-K 仍为 v3 形状。 |
| `backend/app/services/source_qa_service.py`：`whole_document_fits`、`_retrieve`、`model_sources`、`generation_messages`、`record_whole_document_input`、执行 checkpoint | 用真实 `generation_messages` 的 messages 序列化字节和现有 token 估算器接纳全文。先带历史检查，超限再去掉仅供理解的生成历史；仍超限则走现有目标资料相关章节读取。再次检查实际读取回执及已交付材料，拒绝时撤销本次全文交付预算。已全文交付的文档跳过重复的同级/整表补读。决策、实际输入和 fallback 写进现有 traces；同时给出回退进度和模型阅读范围提示。 |
| `backend/tests/unit/test_source_qa_whole_document_view.py` | 新增 11 项回归，覆盖视图信息保留、空 cells、引用映射、阅读顺序、原文字节计费、历史裁剪、拒绝回退、三类 trace 和旧版本兼容。实际 checkpoint 的 JSON 更新结构也以 mock 验证。 |
| `tasks/kb-chunking-direction-2026-11-04/scratch/probe_round2.py` | 旧、新策略分别走真实资料和 Source QA 入口；在 registry resolver 前停止。增加 hash 重核验、引用范围核验、order 覆盖、旧全文视图容量对照、地塞米松重放。 |
| `scratch/run_scoped_tests.py`（相对本任务目录） | 清空继承配置，拦截 `.env` 文件读取，先加载仓库测试隔离，再用指定 venv 执行本工作区测试并打印 `app.__file__`。 |

不是提高模型容量。220,000 总字节上限、全文 208,000 字节 / 85,000 估算 token 接纳门均保留；双文档还保留各自份额。生成历史裁剪只记录在 trace 并用于交付，不改冻结请求或其 hash。

## 新表格视图片段

下例来自塔奎妥表 1，展示 order 37、43 对应的两个 S 编号。`cells` 第一项引用表头文本字典；关系 2 保留“矩阵合并继承，医学归属未独立验证”。表注在此节选，实际输入完整保留，且只按行内索引使用。

```json
{
  "tables": [{
    "columns": ["", "给药方案", "阶段", "给药日", "剂量a"],
    "captions": ["表 1: 塔奎妥单抗的推荐剂量"],
    "notes": ["a 按实际体重计算。……（本段展示省略，实际完整）"],
    "relations": [
      {"context_scope":"target_row","relation_status":"explicit_row_and_headers_only","row_relationship":"explicit_row_and_headers_only"},
      {"context_scope":"target_row","relation_status":"matrix_inheritance_not_semantically_validated","row_relationship":"matrix_inheritance_not_semantically_validated"}
    ]
  }],
  "sources": [
    {"citation":"S37","table":1,"row":{"cells":[[3,"治疗期"],[4,"此后每周一次c"],[5,"0.4 mg/kg"],[2,"每周一次给药方案"]]} ,"relation":2},
    {"citation":"S43","table":1,"row":{"cells":[[3,"治疗期"],[4,"此后每2周一次c"],[5,"0.8 mg/kg"],[2,"每两周一次给药方案"]]} ,"relation":2}
  ]
}
```

完整表注与实际视图片段见 [table-view-example.json](scratch/table-view-example.json)。每个 S 仍指向已核验的 authority 原文；视图转换没有修改 S→单元→原文/hash 映射，也没有扩大单行引用范围。

## 本机重放结果

全部停在生成前，使用原脚本的安全显式配置：lexical_only、不使用远程 embedding、reranker 降级。不是线上原排序重现。PG 连接只读，checkpoint/finish 在内存；没有访问 registry 凭据或调用模型。

下表每格为“可引用单元数；真实 messages 字节 / 估算 token”。修前是 v1/v3 **实际回退结果**，不是全文输入。

| 问题 | 修前实际路径 | 修后全文 |
|---|---:|---:|
| 塔奎妥 Q1：治疗期剂量、附近留观时间 | 25；22,999 / 8,451 | 520；181,924 / 69,843 |
| 塔奎妥 Q2：装量、浓度、批准文号、执行标准 | 18；27,977 / 9,465 | 520；181,873 / 69,834 |
| 地塞米松：执行标准、批准文号、有效期 | 119；29,073 / 10,355 | 119；28,961 / 10,299 |

同一批完整单元的旧、新视图容量对照如下。旧全文视图是强制物化的诊断对照，旧路径在读取门已拒绝，未真正交付模型。

| 完整视图 | 旧视图 字节 / token | 新视图 字节 / token |
|---|---:|---:|
| 塔奎妥 Q1 | 360,948 / 126,774 | 181,924 / 69,843 |
| 塔奎妥 Q2 | 360,897 / 126,766 | 181,873 / 69,834 |

塔奎妥两题原文均为 **101,076 字节**，552 个 canonical 单元；原有渲染 authority 仍为 **132,815 字节**，没有为省空间截断原文。交付 520 个可引用单元，另 19 个 table_caption、13 个 table_footnote 作为上下文全部覆盖；仍不赋予独立引用权，不宣称可引用单元穷尽所有证据类型。Q1 的 **37/43/45**、Q2 的 **528/529/536/538/539** 均已交付。逐单元重新执行 `qa.revalidate`；projection 原文 hash 不变，520 个 S 的范围解析通过。

地塞米松原文 **9,315 字节**，119 单元，无 unsupported。执行标准 order 106/107、批准文号从 108/109 起、有效期 104/105 及全文其余单元均已交付；119 个 S 的范围解析通过。

三题冻结历史均为 **657 JSON 字节**，无需裁剪。超限裁历史和裁后仍超限的分支由单测验证。token 为现有 `estimate_tokens` 估算，不是供应商 usage。

原始结果：[replay-now12.jsonl](scratch/replay-now12.jsonl)。

## 运行记录口径

现有 `source_qa_execution.traces[*].whole_document[*]` 按文档保存：

- `attempted`、`unit_count`、`inventory_complete`、`source_bytes`。
- `expanded_bytes` / `delivered_bytes`：完整候选 / 实际交付的 authority 渲染文本字节。`delivered_model_view_bytes`：该文档 sources + tables 独立序列化体积，不含全局提示与 unsupported 上下文。
- `model_input_bytes/tokens` 及裁历史前数值：全文接纳试算，包含系统与历史。`actual_model_input_bytes/tokens`：实际最终交付输入，拒绝全文时对应回退输入。真实生成循环也会更新这些字段。
- `history_bytes/tokens`、`actual_history_bytes/tokens`、`system_bytes/tokens`、`history_trimmed`。
- `rejection_reason`、`fallback_path`、`delivered_unit_count`；`unsupported_units` 的 ID/类型/order/`context_delivered`，以及覆盖计数。

拒绝包括 `source_bytes_exceeded`、`model_input_exceeded`、`unit_count_exceeded`；旧计费分支可记录 `expanded_read_bytes_exceeded`。未尝试记录 `not_attempted:<原因>`。未读取的文档库存数值用 null；超过单元上限时只记录已探测下界，并令 `inventory_complete=false`。无新增表。

三题成功决策已到真实执行入口的内存 checkpoint；成功、拒绝、未尝试三种结构均通过现有 `checkpoint` 更新 JSON 的测试。没有向本机业务库写入新请求。

## 测试

全部从仓库根使用主仓 `backend/.venv/bin/python`，入口为本任务的安全测试脚本，`PYTHONPYCACHEPREFIX=/tmp/pycache`。日志中的 `app.__file__` 均确认来自 **本工作区/backend/app/__init__.py**。PG 测试与相关单测串行执行。

| 范围 | 结果 |
|---|---|
| 31 个相关 unit 文件，包括新增文件 | 298 项：297 通过、1 跳过、0 失败 |
| `integration/test_source_qa_parent_siblings_pg.py` | 3 项通过 |
| `integration/test_source_qa_figure_text_pg.py` | 8 项通过 |
| 引用审计 / Evidence Token 的 5 个相关文件 | 59 项通过 |
| 合计 | **367 通过、1 跳过、0 失败** |
| `git diff --check` | 通过 |

相关 unit 文件逐项结果：

| 文件 | 结果 |
|---|---|
| `test_document_source_reading_service.py` | 全部通过 |
| `test_evidence_model_view.py` | 全部通过 |
| `test_source_qa_admission_relevance.py` | 全部通过 |
| `test_source_qa_answer_fidelity.py` | 全部通过 |
| `test_source_qa_caption_navigation.py` | 全部通过 |
| `test_source_qa_citation_ranges.py` | 全部通过 |
| `test_source_qa_cited_version.py` | 全部通过 |
| `test_source_qa_common_reserves.py` | 全部通过 |
| `test_source_qa_contract.py` | 全部通过 |
| `test_source_qa_deadline_failure.py` | 全部通过 |
| `test_source_qa_default_config.py` | 全部通过 |
| `test_source_qa_evidence_boundary.py` | 通过；1 项跳过 |
| `test_source_qa_figure_text.py` | 全部通过 |
| `test_source_qa_figure_text_real_ir.py` | 全部通过 |
| `test_source_qa_following_context.py` | 全部通过 |
| `test_source_qa_lexical_deadline.py` | 全部通过 |
| `test_source_qa_model_view.py` | 全部通过 |
| `test_source_qa_parallel_retrieval.py` | 全部通过 |
| `test_source_qa_parent_siblings.py` | 全部通过 |
| `test_source_qa_patient_merge.py` | 全部通过 |
| `test_source_qa_progress.py` | 全部通过 |
| `test_source_qa_retrieval.py` | 全部通过 |
| `test_source_qa_retrieval_notice.py` | 全部通过 |
| `test_source_qa_section_completion.py` | 全部通过 |
| `test_source_qa_selection_budget.py` | 全部通过 |
| `test_source_qa_structure.py` | 全部通过 |
| `test_source_qa_supplement_input_capacity.py` | 全部通过 |
| `test_source_qa_table_group.py` | 全部通过 |
| `test_source_qa_title_context.py` | 全部通过 |
| `test_source_qa_whole_document.py` | 全部通过 |
| `test_source_qa_whole_document_view.py` | 全部通过 |

引用额外回归为 `test_kb_citation_audit.py`、`test_chat_visible_citation_audit.py`、`test_tool_runtime_evidence_tokens.py`、`test_evidence_token_formal_evidence_projection.py`、`test_search_kb_evidence_token_demo_bundle.py`。这些回归验证现有引用机制；Source QA 使用自身的 S/authority 引用机制，没有改技能运行时。

跳过项：`test_source_qa_evidence_boundary.test_historical_real_frozen_prompt_is_byte_identical`，仓库未包含私有历史夹具。合成旧冻结请求兼容测试、v3 Top-K 字节一致测试及本机 v1/v3 重放均通过。

日志：[相关单测](scratch/tests-source-qa-all.log)、[PG 集成](scratch/tests-pg.log)、[引用与 Token](scratch/tests-citation-evidence.log)。

用户已列出的 main 旧失败 `test_label_catalog_pg` ×2、`test_chat_reference_retrieval.test_pi_turn_freezes_explicit_reference_scope` 不在本次相关测试组，本次未重跑、未修复，也未计入本次结果。

复现命令（均在仓库根）：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/kb-chunking-direction-2026-11-04/scratch/probe_round2.py replay --summary
PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/kb-chunking-direction-2026-11-04/scratch/run_scoped_tests.py
PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/kb-chunking-direction-2026-11-04/scratch/run_scoped_tests.py backend.tests.integration.test_source_qa_parent_siblings_pg backend.tests.integration.test_source_qa_figure_text_pg
```

## 剩余范围

**Now 已完成**：新请求 Source QA 全文读取、单份表格表达、容量检查、历史优先裁剪、明确回退与运行 trace。

**待用户验证**：三题真实模型答案及逐项语义引用；线上检索排序和中间机验收。本次没有真实模型输出，不能据生成前覆盖判定答题正确。

**Later**：技能读取路径，按用户要求留给下一 PR。

**Not needed**：重入库、重算向量、全库切片、提高模型容量、切换模型或新增服务。

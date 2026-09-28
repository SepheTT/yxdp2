# 图文字真实 IR 身份修复（2026-09-29）

## 结论

**READY FOR REVIEW。** 独立复核确认 #577 把 repository envelope 的 `source_document_id` 错当成 document IR 字段；真实 IR 使用 `source_id`。仅修正资格判断和 receipt.document_id 两处取值，未增加双字段兼容。

线上只读内存空跑使用目标 active parse 的完整真实 IR，已产出 **38 条 figure_node_text，总计 833 条**；图 1 目标节点完整产出。原有 795 条的 chunk ID、正文、检索文本、hash、source_ref 均一致；顺序和少量分组元数据变化另列如下。未部署、未持久化、未调用模型（含 embedding），未清理失败 staged 投影。

## 范围与基线

- 分支：`codex/source-qa-figure-text-fix-20260929`，从 main `3353d841cad0f84e96923a2221af65ae83a6eb42` 新建。
- 复用本会话已有 worktree，保留上一轮未跟踪的 rollout 证据目录；该目录不纳入本 PR。
- Now：修正身份字段、真实数据回归、检查本系列新增字段读取、离线回归、线上只读空跑、开新 PR。
- Later：评审后的合并/部署/重建/三题验收需另行授权；本轮不执行。
- Not needed：双字段兼容、全局策略变化、修改图连线权限、OCR 页数配置、清理历史失败投影。

## 根因独立复核

1. canonical_ingest_service.py 的 IR 生产代码写 `"source_id": str(document["doc_id"])`，projection_repair 原始身份校验同样检查 `ir.get("source_id")`。
2. 本地真实快照 `tasks/source-qa-figure-indexing-check-20260929/01_live.json.ir` 与线上 active parse 都只有 source_id，没有 source_document_id。快照文件 SHA-256：`42fe72067472565629d6c4e99ea5d38067666ec7099271a410e57fa235071bcd`。
3. 修复前真实数据回归两项均失败：原样 source_id 无法绑定；替换为错误别名后旧代码反而可绑定。日志 `01-before.log`。
4. 本次线上同一内存对象分别交给旧函数和修复函数：旧 binding 为 null；修复 binding 有效、document_id 正确。除这两处字段读取外，所有资格约束原样保留；目标节点通过全部余下约束，证明不是表格安全降级或其他绑定条件导致该目标缺失。线上 `table_page_safety_present=false`。
5. 旧 fixture 人工写 `source_document_id` 掩盖了生产契约错误。已改为 source_id，篡改身份的负例也同步改为 source_id；新增真实快照子集 fixture 不重命名、不手工补顶层身份字段、不重算原始 ir_hash。

没有发现本轮核查对象中存在 source_document_id 形式的 document IR；未进行全库扫描，也不据此声称全库都没有。`load_document_ir` 返回的外层 envelope 确实有 source_document_id，Gateway 校验外层 envelope 的取值正确，不应改成 source_id。

## #577 及收尾新增字段逐项核对

核查范围为 squash commit `3353d841^..3353d841` 的全部生产新增 diff（包含 #577 初始及收尾）。原始新增读取行见 `02-added-field-reads.txt`、`05-pr-series-added-reads.txt`；AST 列表与真实快照逐项存在性、类型检查见 `audit_fixture_fields.py`、`06-field-audit.json`。

| 实际读取位置 | 真实快照核对 |
|---|---|
| `ir.figure_nodes` | 存在，类型 list |
| `ir.figures` | 存在，类型 list |
| `ir.ir_hash` | 存在，类型 str |
| `ir.parse_run_id` | 存在，类型 str |
| `ir.source_file_sha256` | 存在，类型 str |
| `ir.source_id` | 存在，类型 str |
| `figure.asset_hash` | 存在，类型 str |
| `figure.bbox` | 存在，类型 list |
| `figure.bbox_space` | 存在，类型 str |
| `figure.crop_transform` | 存在，类型 dict |
| `figure.extractor_receipt` | 存在，类型 dict |
| `figure.figure_id` | 存在，类型 str |
| `figure.graph_extraction_status` | 存在，类型 str |
| `figure.graph_review_status` | 存在，类型 str |
| `figure.page_no` | 存在，类型 int |
| `figure.page_order_index` | 存在，类型 int |
| `figure.parse_run_id` | 存在，类型 str |
| `node.bbox` | 存在，类型 list |
| `node.figure_id` | 存在，类型 str |
| `node.node_id` | 存在，类型 str |
| `node.text` | 存在，类型 str |
| `node.text_hash` | 存在，类型 str |
| `node.text_status` | 不存在；可选拒绝标记，缺省不拒绝 |
| `receipt.activation_mode` | 存在，类型 str |
| `receipt.asset_hash` | 存在，类型 str |
| `receipt.contract_version` | 存在，类型 str |
| `receipt.crop_transform` | 存在，类型 dict |
| `crop.effective_bbox` | 存在，类型 list |
| `crop.node_bbox_space` | 存在，类型 str |
| `crop.source_bbox` | 存在，类型 list |

- `ir.source_document_id`：原 bug，不存在，已删除这项读取；receipt.document_id 现在明确来源于 `ir.source_id`。
- `node.text_status`：真实节点没有该字段；代码只在值为 damaged/rejected/unreadable 时拒绝，缺省 None 可接受。这是可选拒绝标记，不是另一处必填字段错配。
- Projection 新增分支只读取表中 figure/node 字段，重建证据通过 `figure_text_from_ref` 共用同一契约。
- Gateway 新分支读取的 document_id、source_boundary_receipt、text_only、window_policy 等属于**生成后的 source_ref/receipt**，不是原始 IR 字段；由投影代码构造，并在 hydrate 时重新绑定。
- Reader、Source QA、model_evidence_unit_view、recognition snapshot 新分支读取的是上述结构化来源和冻结策略，不额外从原始 IR/figure/node 猜字段；现有读取→准入→S 编号→最终重读回归保持通过。
- 收尾 SQL 消费者仅读取 source_ref.unit_kind 并排除 figure_node_text，不增加原始 IR 字段依赖。
- **结果：除 source_document_id/source_id 错配外，未发现本系列新增代码对真实 IR/figure/node 的其他必需字段名错配。**

## 代码与测试文件

- `backend/app/services/document_structure_contract.py`：两处 source_id 修复，加一条区分 IR 与 envelope 的注释。
- `backend/tests/unit/test_source_qa_figure_text.py`：合成 fixture 和身份篡改负例使用 source_id。
- `backend/tests/fixtures/source_qa_figure_text_real_ir.json`：原样抽取真实图 1、35 个节点、其连线及顶层标量身份；无关 blocks/tables 为空，仅作为单图 builder fixture。保留 ir_hash 是保留原始来源身份，不伪称子集文件是完整 IR artifact。
- `backend/tests/unit/test_source_qa_figure_text_real_ir.py`：真实节点绑定+投影完整文字正例、错误别名不能替代 source_id 的负例。连线原样存在于 fixture，模型来源边界仍由原回归保护。
- 本 tasks 目录：查询/运行脚本、实际日志与 JSON、报告。

fixture 审计断言：所选顶层原值、figure、35 个 nodes、edges 与 01_live.json 精确相等；没有手工修复业务内容。

## 离线测试（无 .env，仅测试库）

沿用 `backend.tests` 的环境初始化和网络守卫，PYTHONPATH=.:backend，Python 使用既有 backend/.venv；仅本机 pharmacy_review_test。全部模型交互为测试桩，无真实模型/embedding 外呼。执行脚本与逐测试日志入库本 tasks 目录。

| 范围 | 执行 | 通过 | failure | error | 跳过 |
|---|---:|---:|---:|---:|---:|
| 修复前新增真实回归 | 2 | 0 | 2 | 0 | 0 |
| 修复后真实回归 + 原图文字定向 | 18 | 18 | 0 | 0 | 0 |
| 全部 Source QA（下行子集） | 141 | 140 | 0 | 0 | 1 |
| 原 #577 50 模块 + 新真实回归模块（51 模块） | 620 | 616 | 1 | 2 | 1 |
| #577 额外 15 消费路径模块 | 404 | 403 | 1 | 0 | 0 |
| 两组互不重叠回归合计 | **1024** | **1019** | **2** | **2** | **1** |

定向测试及 Source QA 是大回归子集，不重复累加。

与 #577 已保存结果逐个测试名核对，**失败/错误名单完全相同，新增失败 0**：

- `test_direct_retrieval_tables_have_only_exact_nonquery_owners`：既有 SQL owner 白名单断言失败。
- `test_server_accept_host_hash_and_tool_consume`、`test_actual_accept_and_host_share_lifecycle_both_conditions`：既有 agent_host_frozen_target_invalid 错误。
- 扩展消费者 `test_multi_document_context_has_an_independent_handler_and_no_feedback_gate`：既有历史页面分支源码断言失败。
- 跳过：`test_historical_real_frozen_prompt_is_byte_identical`，私有历史证据不在源码仓库；不是本次新增 skip。

保留失败原文，没有改断言/白名单或跳过失败。git diff --check 通过。

## 合并前线上只读空跑门槛

`live_dry_run_body.py` 是执行主体；`live_dry_run.py` 将本地修复文件以 base64 随 stdin 发送，**只在临时 Python 进程内加载替换函数**，不安装或修改服务文件。线上执行 `python -B` 禁止 pycache；设置当前执行进程 PGOPTIONS default_transaction_read_only=on，再显式 SET TRANSACTION READ ONLY；HTTP 入口被禁止。仅读取 active 指针及现有 artifact，调用纯内存 `build_document_retrieval_projection_v3` 和 validator，无 persist/activate/index/embedding。

| 项目 | 结果 |
|---|---|
| doc_id | `a3364a73-1b7c-4a7e-867d-213d1898b694` |
| active parse | `prun_bac3e661242aab0ba9a75f486432c261` |
| active projection | `drp_8e6c7c7db9304938aafc0f2349c0a9e3`，未修改 |
| IR hash | `sha256:9f17cee626703600488644af56c6ca22e20c35be971f3abe6d60ae3d371f4ebd` |
| 修复源码 SHA-256 | `75e13b4358550725656e74477c1aab15bfa2c19b61123b14e2226bedc82d6504` |
| 旧 binding / 新 binding | null / 成功，source_id 精确绑定 |
| table_page_safety | 不存在；不是本次零产出的原因 |
| 原 chunk / 空跑总 chunk | 795 / **833** |
| figure_node_text | **38**，目标节点产出 1 条完整文本 |
| 其余 795 条证据 | chunk ID、evidence/search 文本及 hash、source_unit_id、source_ref 完全一致 |
| 元数据差异 | 671 条 chunk_order 改变；2 条 semantic_parent_id、child_order_in_parent 改变；不宣称所有字段逐字不变 |
| 上次失败投影 | `drp_d39dea47fc5975de7723cde7df4ae6a5` 仍 failed / 795，未清理 |
| 线上模型 / embedding / 数据库写入 / 文件写入 | **0 / 0 / 0 / 0** |

为使其余 chunk 可精确对比，空跑复用 active projection_id **作为内存参数**；从未将空跑对象持久化或替换原 artifact。插入图单元会使顺序号和现有连续分组的成员划分变化，原非图证据内容和定位保持一致。真实上线时仍须使用标准新 projection_id 和原子切换流程。

### 图 1 目标节点文字（原样）

figure=`dfigure_83216a18f2d0554d46e038a0`；node=`fnode_f7001d677a413a4b38716800`；第 7 页。

```text
超高危人群:发生过≥2次严重ASCVD事件或发生过1次严重ASCVD事件,且合并≥2个高危因素
严重 ASCVD 事件:
1 近期ACS病史(<1年)
2 既往心肌梗死病史(除上述ACS以外)
3 缺血性脑卒中史
4 有症状的周围血管病变,既往接受过血运重建或截肢
高危危险因素:
1 LDL-C≤1.8 mmol/L、再次发生严重的ASCVD事件
2 早发冠心病(男<55岁,女<65岁)
3 家族性高胆固醇血症或基线LDL-C≥4.9 mmol/L
4 既往有CABG或PCI治疗史
5 糖尿病
6 高血压
7 CKD 3~4期
8 吸烟
极高危人群:不符合超高危标准的其他ASCVD患者
```

该段包含用户指定全部关键词；这是图像程序识别原文，保留“程序识别、未人工核对”来源边界，不代表本轮对图中文字做了医学勘误。没有输出连线、自动路径或 Mermaid 作为图文字证据。

## 限制与交付边界

空跑证明真实 IR 在修复代码下能产出目标图文字，不能替代部署后的三方索引验收和真实问答质量验收。本次不合并、不部署、不重建线上投影、不执行三题，不处理 240 页上限问题，不清理 staged 证据；不改全局模型配置，未启用思考模式，未使用禁止的工具/provider。

READY FOR REVIEW（线上只读内存空跑已产出目标图文字；新增失败 0，既有回归失败如实保留）

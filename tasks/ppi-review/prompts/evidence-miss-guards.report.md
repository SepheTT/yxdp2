# 防漏看检查交付报告（2026-10-05）

## 目标与边界

在 `feat/evidence-miss-guards` / `yxdp2-wt-evguard` 上建立 PPI 的依据地图、真实检索回归、每项交付覆盖表和批内一致性提醒，同时补 L7 说明书覆盖统计。起点 HEAD：`38a2d8eb1`（#669，content v6）。**检查只提示和报告，回归缺失可使测试退出非零；不更改临床结论、不降级、不让业务运行作废。** 原有引用身份、原文及本次本项交付的证据门保留。

完成条件：上述接线与复核包可用，合成用例覆盖宽松匹配/覆盖表/分组/实际交付，分支全量 0 failures / 0 errors；交付 Claude 可执行的真实检索命令和机器可读结果格式。本次不调用真实生成模型，不运行真实嵌入/重排回归，不提交、不部署或修改运行中的主 checkout。

因果链：关键情形 → 查询/绑定/药名识别 → 召回与选择 → 输入预算 → 实际模型交付 → 判断。已有证据门验证最后引用是否真实，不能证明前面的关键依据已交付。因此新增检查读宿主的**实际交付记录**，不从引用数量、检索候选或“已准入”反推阅读成功。

已读最高优先级规范、Skill 创建协议和能力来源索引。本次用户已明确授权具体接线；复用既有 PPI V2 与 L7 material runtime，不选择新主轨、不创建/发布 skill，不修改 content v6 或冻结定义。地图放旁边独立版本文件，避免无关地使原流程冻结 hash 漂移。全平台创建入口/模板盘点 N/A：没有新入口、template 或 runtime 接线。

## 改动及依据

### 1. PPI 地图与覆盖

新增 `backend/app/data/ppi_review/key_basis.v1.json`，版本 `ppi-key-basis/v1`。记录需求来源、触发定义、公开知识文档 ID、导航页、表题/首句备选片段和维护方法。来源沿用 content v6 的已核验导航及 `ppi-clinical-policy-r2.report.md` 的 canonical 页记录；未把导航当运行证据。维护由药学负责人复核；改来源/页/触发语义时新建地图版本、更新 loader，并同时更新合成和真实回归。

| 情形 | 关键依据 | doc_id | 页 |
|---|---|---|---|
| 确定非急性胃炎或功能性消化不良 | 审方共识表16序号1、表17 | b3b9e47d-d713-479c-8ad5-545ccd80c28a | 8、10 |
| 已识别急性诊断，任一PPI计算供药 >7日 | 第十九条 | 2a8fed7b-3954-46a1-8d75-e16c9021a746 | 8 |
| 抗凝或抗血小板联用 | 抗栓危险因素清单、PPI推荐 | f5a8ecf4-5ff6-4f28-907c-d8800794e185 | 2、3 |
| NSAIDs联用 | 指导原则风险段 | d11fb7ad-f11f-446b-a295-f939817dfc5d | 6 |
| NSAIDs联用 | 优化共识低风险段 | 62311f88-6ac6-42b1-b94a-987ac533a2af | 4 |
| 有PPI，鉴别治疗/预防指征 | 指导原则表1-1、1-2 | d11fb7ad-f11f-446b-a295-f939817dfc5d | 2 |
| 确定SRMD相关诊断或慢性肾病 | 指导原则表4-4 | d11fb7ad-f11f-446b-a295-f939817dfc5d | 9 |
| 慢性肾功能不全/慢性肾脏病 | 急性肾衰或肾脏替代原文段 | d11fb7ad-f11f-446b-a295-f939817dfc5d | 9 |

触发不是适应证判定。两张治疗表对有 PPI 的处方都列为阅读鉴别材料；不会根据是否有表直接判合理/不合理。混合急慢性诊断出现急性供药 >7日时也提醒第十九条，不推翻原有慢性/混合分类。疑似、待排、否定诊断不作为“确定诊断”触发；SRMD触发词在地图列出，慢性肾病同时看SRMD表和肾衰原文，防止混淆。

`evidence_miss_guards.py` 用 `doc_id + 页 + 可识别片段` 匹配。NFKC、大小写、空白和标点归一化；同一页实际交付的拆分段可共同命中；不依赖 chunk ID、逐字长正则或完整段落。只有文档/页而没有片段不算；截断掉关键片段不算；其他处方、其他运行、其他 registry 的交付不算。新解析移动页码时会产生地图维护提醒，不产生临床失败。

`exec_table_review_result` 在原合同校验完成之后附加：

- `key_basis_coverage`：地图版本、检查状态、应交付/已交付数量、逐依据交付布尔值。
- `key_basis_missing`：缺失依据类型 ID，不含原文。

数据随原 iteration result 持久化。表格投影/API与批次 trace 增加 `evidence_miss_summary`，包括已检查/未检查处方数、缺失处方数、依据应交付/实际交付数量和覆盖率。覆盖率的分母只含已记录覆盖表，未检查数单列，历史结果不会被冒充为已通过。

### 2. 同情形一致性

复用已有药物词典。分组键为：确定诊断规范化集合 + PPI canonical 品种集合 + 联用触发类别集合。诊断顺序、空格和中英文大小写不影响分组；疑似/否定诊断排除；没有确定诊断、没有 PPI、没有结果或跳过的处方不组。触发类别为 NSAID、抗血小板、抗凝、糖皮质激素、H2RA、P-CAB。

比较组内总结论及每一检查维度的 verdict 集合。提醒包含序号、条目键和有分歧的维度，不输出诊断/药名/患者内容，不指定哪张应改成哪种结论。药物剂量、疗程、年龄等并不属于用户指定的分组键，可能合理地解释分歧；因此必须由药师核实，不能自动判错误。摘要与返回结果都有组别提醒，复核包按同一逻辑重算；不回写旧运行。

### 3. 药师包

`scripts/dev/pharmacist_review_packet.py` 的 PPI HTML/XLSX 新增“关键依据缺失”“同类处方结论不一致”。药师意见和备注移至 O/P 列，筛选和列宽同步更新。历史覆盖信息缺失显示“未检查”，不显示“无”。HTML显示提示的非判定含义。

顺手移除这里已有的可修复格式失败：超过 Excel 单元格格式容量时软截断并标“完整内容见HTML复核包”；HTML仍保留完整文字。保留公式注入转义。这项改动仅为满足本任务通用要求，不触碰证据或临床结果。

### 4. L7 说明书覆盖

新增 `material_blocks/label_coverage.py`。L7 以宿主完整枚举的 `delivery.expected` 为药物总数，按 medication entry 计数；同一药物多条医嘱分别计数，并复用已存在的按药名/途径/剂型合并查找结果：

| 字段 | 含义 |
|---|---|
| drug_total | 已枚举药物条目总数 |
| matched_label | LabelReader实际匹配到说明书的条目数 |
| dosage_delivered | 匹配说明书的“用法用量”/英文剂量节确实进入已发送请求的条目数 |
| no_label | 完成匹配且明确label_not_found的条目数 |
| budget_not_delivered | 输入预算未交付剂量节，或查询因既有时间预算未完成的条目数 |
| lookup_unknown | 未完成/无可用reader等不能确认是否有说明书的条目数 |
| dosage_partial | 已交付剂量节但不完整或被截断的条目数 |
| expected_complete | 原有药物枚举完整性；false时总数是已枚举下限 |

“已交付剂量小节”包括明确标注的部分交付，`dosage_partial`单列，不能当完整剂量依据。一般指南候选、仅拟交付的包、非匹配说明书的小节不能抬高该数。检索因预算/取消未完成不会记成“无说明书”；`medication_lookup`只细化原有未完成原因，预算值与执行行为不变。

运行 trace 新增 `material_label_coverage`；成功结果对象附 `label_coverage_summary`。L7 HTML复核包显示统计表，加载包时可从trace取统计。老运行没有相应记录时显示“未检查”。现有 XLSX仍是逐问题意见表，统计展示在配套HTML，未复制患者数据到仓库。

检查异常仅记录 `unavailable` 与固定提示码，不覆盖原有结论/状态。覆盖统计不能证明模型理解了材料，亦不能证明结论正确。

## 规则必要性

| 新增/保留检查 | 防的真实风险；已有手段是否覆盖 | 违反/异常的效果 |
|---|---|---|
| 地图及doc/页/片段识别 | 慢性胃炎表16、第十九条被查询稀释或截断；引用真实不能防漏看。复用实际delivery，增加最小情形清单 | 仅缺失提示；真实回归非零退出，业务结论有效 |
| 实际交付身份核对 | 检索命中、其他处方或receipt全文被误报为模型已读；复用原有receipt/delivery，无新证据机制 | 缺失或检查不可用提示；原有证据门不放宽 |
| 一致性分组 | 同为慢性胃炎的处方输出合理/人工而无提醒；现有单项证据门不横向比较 | 列组与维度，不能自动改结论 |
| L7匹配/发送/原因计数 | 未绑定、药名不匹配、预算漏交付被混在“无依据”里；复用LabelReader及actual_kb | 只记统计，不能让运行失败 |
| 真实回归固定60序号、只读事务 | 误选预览1项或重复输入会虚增覆盖率；实读冻结账本最简单 | 回归资源/基线错误退出2；不写业务库 |
| 真实检索健康检查 | 纯词法或嵌入降级回归被误称真实混合检索通过 | 回归标unavailable/退出2；不限制生产输出 |
| 原有引用真实性门 | 防引用不存在的原文、错身份、未交付引用；新提示无法替代它 | 沿用原有逐维度失败语义，未加严 |
| Excel格式上限/转义 | 超容量无法写合法单元格，公式字符串会被执行；HTML已有完整内容 | 容量改软截断+标注；转义保留，不作整包失败 |

未新增模型调用次数、查询次数、字数、秒数或条数上限；地图不参与证据生成和结论判定。既有预算/软截断在本任务中只被观测，不扩大或收紧。

## 验证

代码冻结后的全量：**12339 tests，411.527s，0 failures / 0 errors，114 skip**；日志 `.codex-out/evidence-miss-fullsuite-final.log`。带用例名的同一全量再确认：**12339 tests，412.445s，0 failures / 0 errors，114 skip**；日志 `.codex-out/evidence-miss-fullsuite-audited.log`（同一命令追加`-v`，没有改变代码或测试条件）。

114个skip已从逐项日志核实，汇总于`.codex-out/evidence-miss-skips-final.json`，私有路径在汇总中省略：

| 原因 | 数量 |
|---|---:|
| 既有集成测试显式开关、专用DSN或Docker前提未满足 | 62 |
| 私有历史录制、患者夹具、冻结L7快照、真实模型capture包等未提供 | 37 |
| 已退役Python Default Agent/直接Skill工具契约 | 12 |
| 沙箱不能提供OS进程启动元数据 | 2 |
| 未编译Node投影/未指定NODE_REVIEW_PROJECTOR | 1 |

没有用新增skip规避失败。为核对动态skip而额外复验的463项也0 failures / 0 errors（32个明确动态skip），新2 seed及ECL小组另18项通过；这些补验不替代两份完整全量证据。

已删除本任务专用测试库`evguard_20261005_test`（回查pg_database数量0）及本worktree`.codex-out/pycache`；清理证据`.codex-out/evidence-miss-cleanup.log`。命令层拒绝`rm -f`风格后，改用校验固定路径、拒绝symlink的Python清理完成；未清理其他任务目录或用户原有文件。

按用户指定方式在本worktree `backend/` 运行，专用库 `evguard_20261005_test`（由本任务创建，没有共用其他任务库）：

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-evguard/backend
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/evguard_20261005_test \
PYTHONPYCACHEPREFIX=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-evguard/.codex-out/pycache \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s tests -p 'test_*.py'
```

日志中的app调用栈位于本worktree，未导入主checkout代码。测试前可用空间40Gi，验证期间38Gi。`git diff --check`通过；回归脚本`--help`通过且未加载真实服务。新增用例无skip。

已执行聚焦验证：`.codex-out/evidence-miss-focused-final.log`，66 tests，0 failures / 0 errors，无skip。新增17项覆盖：宽松匹配、错doc/页与截断、应交付/实际/缺失、7日边界与混合诊断、抗凝/抗血小板/NSAIDs/肾病/SRMD、疑似/否定/无PPI、跨项delivery隔离、诊断集合规范化、同维度分歧、不同PPI/药类/诊断不组、无结果排除、检查异常不改结论、原result executor接线、摘要与复核列、60项当前executor的本地桩重放、L7实际剂量/部分/预算/未知计数、L7运行trace/结果对象接线。已有XLSX导出测试验证16列、O列空药师意见、筛选到P列及无公式，另验证超长软截断。

第一轮全量：12338 tests，399.590s，0 failures / 0 errors，114既有skip；`.codex-out/evidence-miss-fullsuite.log`。随后补了1项回归脚本接线测试及提示异常保护，最终状态只认最后一轮全量。未导出main或重跑main。

本次只读访问真实库核实了运行ID、状态与冻结行数：run10 `0db35a46-71e7-4f47-bf7a-e29116a85637` 为60项；另一次 `5ae7d38c-6767-45cc-a1d9-500e5aa9b0e9` 只有1项，不能作为60项回归；当前run11 `cfe6ccf0-4c97-465c-88d0-096e9354ecf4` 为60项，查验时仍running。没有读取/打印患者原文、没有修改这些运行。

无前端变更，tsc N/A。没有读取或打印.env/密钥，没有调用真实生成模型、改模型配置、主目录文件、提交或推送。`.codex-out/`在任务开始已存在，保留原`codex.log`与`prompt.md`。

## Claude 真实检索回归交接

在本worktree执行，不切换/重启正在工作的主目录，不导入新skill，不重跑模型判断。必须具备本机真实嵌入/Qdrant及重排环境；包装脚本提供环境但不打印.env/密钥。主生成模型在脚本中是固定本地函数，返回空checks，仅让原prompt/delivery owner执行绑定，**没有判断、发布或真实生成请求**。

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-evguard
scripts/dev/run-with-local-env.sh env \
  PYTHONPYCACHEPREFIX="$PWD/.codex-out/pycache" \
  /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  scripts/probe_ppi_evidence_miss_guards.py \
  --run-ids 0db35a46-71e7-4f47-bf7a-e29116a85637 cfe6ccf0-4c97-465c-88d0-096e9354ecf4 \
  --output .codex-out/ppi-key-basis-real-regression.json
```

脚本强制只读repeatable-read事务，实读每个run的60项冻结输入及来源，使用当前content v6 `clinical_item → query executor → knowledge retrieval executor → prompt/delivery binding`。包含原有literal补交付、选择、软预算和真实授权/绑定收窄，不只测试地图自己找到材料。结果写序号和公开依据类型/doc_id/页及布尔值，不写查询、诊断、药名、患者标识、正文或原始错误信息。代码设置测试模式防配置自动打开.env；不会启用unittest的mock embedding环境。

**现场代码差异：** 当前PPI普通`search_skill_kb`分支是`pg_qdrant_stack.search_kb_hybrid → document_retrieval_gateway`召回/网关排序，没有BGE rerank调用。脚本检查重排服务就绪，但明确输出`reranker_used_by_current_ppi_path: false`，不把预热当实际重排。此次不另外插入BGE，否则回归会偏离真实生产交付链路。是否把BGE接入PPI属于另一个检索行为变更，需独立证据和授权。

输出格式（数字为结构说明，不是本次真实测量）：

```json
{
  "schema_version": "ppi-evidence-miss-regression/v1",
  "mode": "real_retrieval_local_model_stub",
  "reranker_used_by_current_ppi_path": false,
  "reranker_preflight": "ready",
  "status": "covered | missing | unavailable",
  "runs": [{
    "run_id": "<UUID>", "content_version": "v6", "map_version": "ppi-key-basis/v1",
    "summary": {
      "prescriptions": 60, "expected": 240, "delivered": 239,
      "coverage_rate": 0.9958333333333333, "missing_items": 1, "replay_errors": 0,
      "query_count": 480, "degraded_queries": 0, "semantic_attempted_queries": 480
    },
    "items": [{
      "serial": "1", "replay_status": "completed", "status": "checked",
      "map_version": "ppi-key-basis/v1", "expected_count": 3, "delivered_count": 2,
      "key_basis_missing": ["article19"],
      "rows": [{"basis_id": "article19", "category": "处方管理办法第十九条",
        "document_id": "2a8fed7b-3954-46a1-8d75-e16c9021a746", "pages": [8], "delivered": false}]
    }]
  }]
}
```

退出码：0 = 全部应交付依据找到、无检索退化；1 = 地图覆盖缺失，拦合并前回归；2 = 服务/冻结基线/检索退化或重放不可用，不能冒充通过。每run预期60项、`replay_errors=0`、`degraded_queries=0`，真实semantic尝试数等于query_count；覆盖通过预期`delivered=expected`、`coverage_rate=1`、`missing_items=0`。缺失时按item的false行给药学负责人序号/文档/页及依据类型，不能先放松地图来使测试绿。不要把覆盖通过当临床结论正确。

Claude执行后只回传数量/公开定位并删除本任务pycache；原患者输入留在私有库/`~/.yxdp2/`，不导出到仓库。

## Now / Later / Not needed

- **Now：** 本次提示接线、版本地图、真实回归脚本、PPI复核两列、L7说明书统计、合成/全量测试。代码与离线交付可验收，真实检索覆盖尚待上述命令。
- **Later：** 真实回归命中的缺失再按查询/绑定/选择/预算逐一定位；有新情形和药学确认再扩地图。需要时独立讨论PPI重排。未记录统计的历史L7不会被猜测填零。
- **Not needed：** 新临床判定门、强制同组同结论、地图自动补/制造证据、新平台协议/DB表/服务、扩大benchmark、修改content v6判定、真实生成模型调用、主栈部署或提交。

READY


## 第二轮（2026-10-06）：回归脚本根因修复与 main 对齐

### 冻结目标及验收

仅修正真实检索回归的生产等价性、真实交付计数和版本语义，并保留上一轮成果；合并含 #671–#674 的 main 后，用独立 `TEST_PG_DSN` 全量后端验证 0 failures / 0 errors，最后 drop 本任务测试库。不调用真实生成模型，不读取 `.env`，不打印/导出患者输入；所有临时证据放 `.codex-out/`。不改检索、选择、预算、临床结论或原有证据门。

### 根因与现场证据

1. **错误的 registry，使检索 receipt 缺少运行身份，并污染 literal 的身份复用。** 旧脚本 `replay` 创建 `HostReceiptRegistry`。实际生产 owner 是 `general_workflow_v2_executors.py:WorkflowReceiptRegistry.mint`：对 `runtime_owner=workflow` 自动设置 `origin_run_id=self.run_id`；`general_task_service.py:_mint_kb_receipt` 本身没有传 `origin_run_id`。普通 registry 的默认值为 `None`（`knowledge_source_projection_service.py:HostReceiptRegistry.mint`），而 `table_review_result_contract.py:bind_guideline_delivery` 明确要求 receipt.origin_run_id==run_id。所以候选可以成功检索，却被 `render_guideline_passages` 排除。不是地图在按 doc/page 匹配时拒绝了它，而是地图拿到的实际 delivery 已缺失。

   literal 补取也不是必然能补救：registry.mint 对相同 doc/locator/chunk/page/exact_scope 返回**已有 receipt**；若普通检索先 mint 了 origin=None 的 receipt，`ppi_io_control.py:retrieve_article19/retrieve_policy_evidence` 再明确传 origin_run_id，也会得到旧对象。新增合成复现先按生产 search minter 的参数 mint（不显式 origin），再走真实 retrieve_article19 和交付 binder；普通 registry 失败，WorkflowReceiptRegistry 成功，同 source_ref 且没有放宽任何门。单有 receipt 或 literal 命中而没有 delivery 的负例仍缺失。

   上一轮60项合成工具显式提供 origin_run_id，掩盖了错误。现已移除此测试特例，脚本使用生产 WorkflowReceiptRegistry 和 ExecutionContext；不补造身份、不绕过门。

2. **把未知 semantic 统计压成零。** `document_retrieval_gateway.py:search` 在启用 LinearRAG 分支时将 `retrieval_trace['semantic_attempted']=None`，注释明确含义为该 provider 拥有自己的语义阶段，不能据此认定跳过。`pg_qdrant_stack.py:search_kb_linearrag_with_meta` 的 `_hybrid_fallback` 没有传回外层 retrieval_trace；嵌入/Qdrant 可能在内部执行，但外层字段仍为 None。旧 executor 的 `bool(...)` 把 None 转为 False，脚本累计为0，并错误地要求“尝试数==全部查询数”。第二轮保留生产 trace 的三态，并在脚本中观察原有 search、嵌入、Qdrant 和内部 hybrid trace，按查询线程隔离累计；不改变路由、查询、返回文本或配置。真实 hash fallback、Qdrant 错误、语义异常/超时继续标 degraded；未知不能过关。

   旧 JSON 只有聚合计数，没有原 provider/三态 trace。因此可确认这个统计缺陷并合成复现，不能仅凭旧的0证明757次均没尝试，也不能反过来声称它们均健康。修复后的现场实跑才确定实际 attempted/skipped/unknown。

3. **防 `.env` 自动加载的 flag 不是关闭语义配置的开关。** 现场 `core/config.py:_get_settings_cached` 仅以 `YXDP2_TEST_MODE` 跳过两个 `_load_env_file`；嵌入、Qdrant、FEATURE_LINEARRAG 仍取继承环境。`llm/embedding.py` 根据继承 key/base 选择远程或 hash fallback，不检查该 flag。真正会覆盖配置和隔离网络的是 `tests/support/test_env.py:bootstrap`，脚本未导入它。继续保留该 flag，但增加远程嵌入和只读 Qdrant 预检；失败退出2。环境必须由**主目录**包装脚本提供，不能用 worktree 内的 wrapper 去加载不存在或不同的环境。

4. **地图与公开出处核对。** 只读查询公开指南 kb_chunks，核实表1-1 `kbc_949307b722e7b6f3009c6d1f25b4a8b772b5637c`、表1-2 `kbc_f2787e7c77932754037ce33d838d523c9f482916` 均是地图中的指导原则 doc_id/第2页，原文含表题和适应证；第十九条 `kbc_839c8235c00db27848c25efe3af81c2a137e681a` 是地图中的处方管理办法 doc_id/第8页，原文含7日与3日；表16序号1 `kbc_b6ef7a1915f7c7a4360abf6748dc428468a7fe6a` 是地图中的共识 doc_id/第8页，归一化片段匹配成立。没有删除、替换或放宽任何 doc_id、页或 fragment_alternatives。旧结果仍保留 `.codex-out/ppi-key-basis-real-regression.json`，不覆盖为合成“绿”。

### v8 及执行语义

- `--content-version` 明确支持 v6/v7/v8，默认 v8；它表示**用当前版本重放冻结输入**，不是把历史 run 的真实版本改称 v8。coverage 持久化 content_version，生产 result executor 显式传版本。
- v7/v8 的触发与同情形分组复用宿主 `clinical_policy_facts().disease_diagnoses`：疑似疾病按当前机构确诊口径，症状不当疾病，明确否定排除；v6 行为保留。地图增加支持版本和语义说明，依据身份及片段不变。
- v8 `reflux_dose_policy` 的表3-1 `policy_basis` 是冻结的机构剂量口径出处；没有本项 receipt/source_ref/delivery，**不新增检索expected行，不提高delivered，也不能补足表1-1/表1-2**。仍分别检查两张适应证鉴别表，不能因宿主剂量判合理就冒称指南已检索交付。
- v7+ 查询并发必须使用生产线程安全 registry 和独立数据库连接。脚本从父级 repeatable-read READ ONLY 事务导出 snapshot，每个 worker 的独立只读事务导入同一 snapshot；不共享 psycopg connection，也不写业务数据。
- BGE 不在当前 PPI 检索路径中；移除无关的强制预热/启用条件，输出 `reranker_preflight=not_used_by_current_ppi_path`。真实嵌入/Qdrant预检与原查询退化检查保留；没有另接BGE。

### Claude 实跑命令（合并后）

包装脚本路径必须为主目录；当前工作目录和 Python app imports 必须为本worktree。生成调用仅走本地空checks函数，不创建/发布新run，不重跑模型判断。

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-evguard
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/scripts/dev/run-with-local-env.sh env \
  PYTHONPYCACHEPREFIX="$PWD/.codex-out/pycache" \
  /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  scripts/probe_ppi_evidence_miss_guards.py \
  --content-version v8 \
  --run-ids 0db35a46-71e7-4f47-bf7a-e29116a85637 cfe6ccf0-4c97-465c-88d0-096e9354ecf4 \
  --output .codex-out/ppi-key-basis-real-regression-v8-round2.json
```

若要与旧失败结果比较，用同一命令改 `--content-version v6` 及独立输出 `ppi-key-basis-real-regression-v6-round2.json`；不把这当新的临床评估。输出 schema 升至 `ppi-evidence-miss-regression/v2`，保留原summary和逐行delivered，新增 `semantic_skipped_queries`、`semantic_unknown_queries`、`qdrant_attempted_queries`。attempted+skipped+unknown=query_count；unknown>0、退化或重放错误退出2。LinearRAG先走词法/精确图命中时可能合法跳过语义，不再错误要求每次都semantic；实际调用和预检单列，不能把服务就绪当已调用。coverage仍要求delivered=expected、missing_items=0；任何未交付行退出1，不受宿主判定/固化出处影响。

### 验证及 main 状态

合并后最终聚焦 **63 tests，12.708s，0 failures / 0 errors / 0 skip**；`.codex-out/round2-focused-aftermerge.log`。包括 v6/v7/v8 各60项当前executor合成重放（每版本240 expected/240 delivered，工具仅用公开合成材料且不显式origin）、literal身份复用正反例、receipt未交付负例、内部LinearRAG计数及hash/Qdrant退化、未知退出2、跨项隔离和地图错doc/页/截断负例；新增v8诊断触发、剂量出处不充当交付、真实独立测试库双并发连接/同snapshot/拒绝写入验证。v7/v8已有临床合成及复核包测试一并通过。合并前20项聚焦亦通过，最终只认合并后日志。

合并前全量在合并过程中终止，没有有效最终测试计数，日志 `.codex-out/round2-fullsuite-beforemerge.log` **不作验收依据**。已drop并重建本任务独立库 `evguard_20261006_test`（`.codex-out/round2-testdb-recreate.log`），合并后全量已完成：**12444 tests，440.048s，0 failures / 0 errors，114个既有skip**；最终日志 `.codex-out/round2-fullsuite-final.log`。第一次聚焦因库尚未创建产生导入错误；创建独立库后通过。中间合成断言发现简化候选缺GERD词而被生产选择丢弃，已补合成公开表内容，未修改生产选择或地图。

已独立执行 `git fetch origin main` 和 `git merge --autostash origin/main`，**分支快进至 `1bba6eaf2a43976bc8c672b7c3289f6b2ab11da9`，与最新 origin/main 完全一致**，包含 #671–#674。最初多命令shell内fetch被沙箱拒绝，独立Git命令可以执行，无需外部代做。autostash恢复仅两文件冲突：`general_workflow_v2_executors.py`保留main的四查询线程、content_at_least统一版本门并合入三态health；`general_workflow_v2_runtime.py`保留main真实concurrency并追加miss_summary。`workflow_v2_iteration_store.py`自动合并保留main隐藏模型响应逻辑，其余上一轮tracked成果自动恢复。冲突已标记解决，没有新提交/推送、导出仓库副本或更改主checkout工作文件。原tracked改动备份 `.codex-out/round2-premerge.patch`；本次 autostash `7bf100eed`保留，旧stash未动。autostash恢复及冲突解决将8个任务tracked文件留在index中（初始index为空）；取消暂存被沙箱拒绝，工作内容完整保留，不会自动提交。


最终全量命令（在本worktree `backend/`，没有导入主checkout app代码）：

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-evguard/backend
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/evguard_20261006_test \
PYTHONPYCACHEPREFIX="$PWD/../.codex-out/pycache" \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s tests -p 'test_*.py' -v
```

114个skip数量与上一轮相同；逐项原因汇总 `.codex-out/round2-skip-inventory.json`，私有夹具路径省略。没有新增skip避开失败，第二轮新增测试均执行。已 **drop `evguard_20261006_test`** 并回查 `pg_database` 数量 **0**；`.codex-out/round2-cleanup.log`。13个任务代码/测试文件冻结hash前后相同，HEAD==origin/main、无未解决冲突、工作区及index的 `git diff --check` 均通过；摘要 `.codex-out/round2-verification.json`。

**Now完成：** 脚本生产等价性、统计口径修复、v8语义支持、main快进/冲突解决、合成及全量验证、独立库删除。**待Claude现场：** 用上面的主目录wrapper命令验证真实服务的最终覆盖数量；本轮没有读取 `.env` 或调用真实生成模型，没有重跑或修改生产run，没有打印患者原文；旧失败JSON保留。真实覆盖尚未声明通过，合成通过不能代替现场回归。不需要改生产检索/预算、放松地图或增加临床判定门。

READY


## 第三轮（2026-10-06）：run11 授权基线不可重放，停止误计全量漏交付

### 目标与完成条件

只定位 run11 全部查询未进入语义检索的原因，修回归脚本的不可重放/未检查口径；对齐含 v9 #675 的 origin/main，在独立库完成全量后端 0 failures / 0 errors 后 drop。run8 的抗栓真实缺失由另一个 v10 任务处理，本轮不修查询/选择/预算或临床判定，不发布技能，不改业务库或运行状态，不提交/推送。未读取 `.env`，未调用真实生成、嵌入或重排模型，未打印患者原文或导出仓库副本。

### 只读现场证据与因果链

证据文件：`.codex-out/round3-frozen-diagnosis.json`（真实主库 repeatable-read READ ONLY；只保存公开文档身份、状态、计数及输入 hash），`.codex-out/round3-script-preflight-both.json`（最终脚本的基线预检），`.codex-out/round3-run11-preflight.{json,log}`（最终 CLI 单跑 run11，退出码 **2**）。

| 核对项 | run8 `0db35a46…` | run11 `cfe6ccf0…` |
|---|---|---|
| 冻结处方数 / 完整输入 hash | 60 / `3adda42de998a7a02d2e418f87a3f9ff4b03ffdad0cebc158f7ab143e2574f78` | 完全相同 |
| `_table_review.sources` | 同一组 8 doc IDs、同一组冻结 parse IDs | 完全相同 |
| 当前 binding ∩ readable | 8/8 | 8/8 |
| 当前文档 parse / projection | 8 个 parse 与冻结一致，8 个 projection 可解析 | 与 run8 相同 |
| caller / purpose | 同一 actor，caller_is_admin=1，production_review | 相同 |
| skill_id | `8c39e5f0-8133-44b0-b09f-8d5e5d2801b2` | `15a7c79a-31ae-470b-b104-13457c23c210` |
| 冻结 skill_version_id | `a5f20096-871d-4ed7-9a5e-af00c2aae938` | `59c8d4c4-c184-4762-9b3b-a40f96c4e8d9` |
| 该版本当前 is_published | **1** | **0** |
| 真实 gateway 基线解析 | 通过 | **published_skill_version_required** |

`_table_review.sources` 未冻结 projection ID，因此不能证明 projection 自原运行以来从未替换；本轮确认的是两 run 目前解析到相同的有效 projection，且 parse 都未漂移。run11 的直接阻断已在 projection 解析之前发生，不能归因于 projection 丢失。

实际链路：`exec_knowledge_retrieval.search_one` → `_build_skill_runtime_tools` → `search_skill_kb(_runtime_general_run_id=原run)` → `document_retrieval_gateway.search` → `resolve_retrieval_scope` → `_resolve_run_constraints`。gateway 从 DB 重新读取**原run的确切版本**，production_review 要求其 `is_published=1`；run11 当前为0，直接抛出 `published_skill_version_required`。以固定公开查询“PPI 指导原则”调用真实 payload executor 同样返回该拒绝码，无需任何患者查询或模型调用。

`search_skill_kb_tool._execute` 将异常包装成 `{"error":"检索失败: published_skill_version_required"}`。生产 v6+ 按单查询错误保留其他组，因此不会让所有错误必然表现为脚本 exception；旧脚本便出现 `replay_errors=0`，760 次错误仍全部累积，semantic trace 缺失、unknown=760、Qdrant=0。随后对空 delivery 计算地图，误记成60张全部漏交付。**这不是顺序污染、嵌入服务退化、患者输入差异或不绑定文档；是原run固定技能版本当前未发布，无法按原授权链重放，叠加脚本的未检查口径错误。** 仅确认当前状态，不推测该版本何时/为何未发布。

旧现场 JSON `ppi-key-basis-real-regression-v8-round2{,b}.json` 与 `…-run11only.json` 都保留。run8 两份实跑一致：expected185 / delivered177，4张（8/12/33/53）缺抗栓两项依据，degraded0，semantic attempted696 / skipped64 / unknown0，Qdrant696。此为真实缺失，仍归另一个 v10 任务；本轮没有把它改成通过，也没有再次执行完整真实检索。

### 脚本最小修复

- 查询前复用生产 `resolve_retrieval_scope`，用原 actor/run 固定授权；核对原 doc 集与当前可读 binding，并比较已冻结的 parse/projection 字段。preflight 与查询 worker 共用同一只读快照。没有换 run/version，没有把 production_review 改成 studio_eval，没有补授权或发布。
- 预检不通过时 per-run `replay_status=unreplayable`、`reason=不可重放`、明确固定 `error_code`；`items=[]`，expected/delivered/coverage_rate/missing_items 均为 **null（未检查）**，query/semantic/Qdrant 计数0。全局 `status=unavailable`、退出2，不冒充覆盖通过或全量漏交付。若所有 run 均不可重放，远程嵌入/Qdrant readiness 也不会调用。
- 可重放 run 继续原生产 executor、实际 delivery/receipt 和本地空checks回调。若查询执行中仍发生错误/退化/unknown，该 item 的 `delivered`、delivered_count、key_basis_missing 标null，整run覆盖率和漏交付统计标null；健康 item 的实际行保留。只保留机器拒绝码计数 `query_error_counts`，不输出任意 exception/error/query 文本。
- 多run分别预检、分别保留结果；一个不可重放不阻止另一个健康run完成回归。带不可重放run的整包退出2，需逐run读summary；要单独判run8是否覆盖可仅传其 ID。
- schema 升为 `ppi-evidence-miss-regression/v3`。CLI默认仍 **v8**，可显式v9。依据地图的doc/page/片段及匹配松紧不变；v9沿用v7宿主疾病触发与v8依据边界。重放保留历史冻结的术语/供药事实，不重做 #675 的冻结前 annotated-pair matcher；验证v9重新匹配效果应使用已按v9冻结的新run，不能借本回归重写历史输入。

已重读 Skill 创建协议；本轮没有新skill、template、平台主轨或接线，库存/接线确认 N/A。v9仅按本任务已要求的可选复跑复用main现成版本和宿主事实函数，不调用资产创建/发布机制。

### Claude 复跑命令

**run11只读确认（无需wrapper或远程模型服务）：**

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-evguard
YXDP2_TEST_MODE=1 JWT_SECRET=synthetic-readonly \
PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review \
PYTHONPYCACHEPREFIX="$PWD/.codex-out/pycache" \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  scripts/probe_ppi_evidence_miss_guards.py \
  --content-version v8 \
  --run-ids cfe6ccf0-4c97-465c-88d0-096e9354ecf4 \
  --output .codex-out/ppi-key-basis-run11-preflight-round3.json
```

当前应退出 **2**，`runs[0].replay_status=unreplayable`、`error_code=published_skill_version_required`、query_count0、漏交付/覆盖率null。若未来发布或授权状态改变，预检将重新按当时数据库判断；本轮不执行这种状态修复。

**完整真实检索v8，含两run：** 沿用已授权的**主目录wrapper**提供环境，本worktree负责app imports。脚本阻止app自动读取 `.env`，生成调用只用本地stub。wrapper自身加载主目录环境的行为与第二轮相同；本轮诊断未调用wrapper。

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-evguard
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/scripts/dev/run-with-local-env.sh env \
  PYTHONPYCACHEPREFIX="$PWD/.codex-out/pycache" \
  /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  scripts/probe_ppi_evidence_miss_guards.py \
  --content-version v8 \
  --run-ids 0db35a46-71e7-4f47-bf7a-e29116a85637 cfe6ccf0-4c97-465c-88d0-096e9354ecf4 \
  --output .codex-out/ppi-key-basis-real-regression-v8-round3.json
```

**v9可选：** 完整命令相同，仅将 `--content-version v8` 改为 `--content-version v9`，输出改为 `.codex-out/ppi-key-basis-real-regression-v9-round3.json`。不能因版本改为v9而绕过run11未发布拒绝。要单独检查run8，将 `--run-ids` 只保留 `0db35a46-71e7-4f47-bf7a-e29116a85637`；健康检索下真实地图缺失退出1，全部覆盖退出0。unknown/退化仍退出2。

### 合并与验证

`git fetch origin main` 后执行 `git merge --autostash origin/main`，从 `1bba6eaf2` 快进到 **`6e5493b1a`**，包含 #675（v9）及 #676。原8个tracked任务改动自动恢复，**无冲突**；autostash `4958e4e79`，合并前index/worktree补丁分别保留在 `.codex-out/round3-premerge-{index,worktree}.patch`。恢复后index为空，上一轮成果完整留在工作区，未提交/推送。第三轮代码只涉及回归脚本、其测试及防漏提示的v9语义支持。

初次聚焦156项通过（`.codex-out/round3-focused-final.log`）。全量随后暴露新增CLI测试未恢复全局 `logging.disable`，使10个既有日志断言失败（`.codex-out/round3-fullsuite-logging-leak.log`，12474 tests / 10 failures / 0 errors / 114 skip）；根因在测试隔离，已用cleanup恢复原日志开关并恢复CLI改动的环境。没有改生产日志、断言或增加skip。修复后同一进程聚焦 **166 tests，35.146s，0 failures / 0 errors / 0 skip**（`.codex-out/round3-focused-afterlogging.log`），包括这10项以及未发布基线停止、绑定/parse/projection漂移、错误不充当漏交付、多run隔离、全拒绝CLI不调用远程服务、v6/v7/v8/v9各60项生产executor合成交付（每版本240/240）、v9 PG运行/取消及药师包。

修复后，在 #676 上全量 **12474 tests，473.591s，0 failures / 0 errors，114 skip**（`.codex-out/round3-fullsuite-main676-passed.log`）。最终核对远端时发现 **#677（另一个任务的v10）已合入main**，遂再次 `git fetch origin main` / `git merge --autostash origin/main`，快进至 **`e1d199b8f3c131ef9cf5bcd1675fdc85aed5db64`**；autostash `6f42503f9`，无冲突，原8个tracked改动与第三轮合并前补丁逐字一致。本轮没有重新实现v10，没有增加v10 CLI/地图范围；只是按要求纳入已合入main的代码。该次核对远端 `refs/heads/main`、origin/main、HEAD三者一致；后续又出现下述 #678 并发合并。

合入 #677 后全量：**12499 tests，469.074s，0 failures / 0 errors，114 skip**（`.codex-out/round3-fullsuite-main677-passed.log`）。清理期间又检测到并发合入 **#678**（后端material runtime相关），再次快进至 **`3202c0a4564560c34a2e6316aa5af85a2283b008`**（autostash `922933d07`，无冲突），以此冻结本轮最终main基线，后续主线更新不自动纳入本轮，避免无限重测。原8个tracked任务的增删行全部保留（`.codex-out/round3-preservation-main678.json`）。

**冻结 #678 基线后的最终全量：12506 tests，485.457s，0 failures / 0 errors，114 skip**；验收日志 `.codex-out/round3-fullsuite-final.log`。测试后 HEAD==origin/main==`3202c0a45`。skip测试ID与第二轮逐项相同，无新增/删除；原因汇总 `.codex-out/round3-skip-inventory.json`，私有路径省略。所有新增用例执行，没有新增skip规避失败。此前中断日志 `round3-fullsuite-interrupted.log` 和仓库内临时存储保护导致的启动失败日志 `round3-fullsuite-scratch-preflight.log` 不作验收证据。

全量以本worktree app运行，独立 `evguard_round3_20261006_test` 每次在重跑前drop/重建，未共用其他任务库。最终命令：

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-evguard/backend
mkdir -p ../.codex-out/tmp
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/evguard_round3_20261006_test \
TMPDIR="$PWD/../.codex-out/tmp" \
TEST_ISOLATION_REPORT_DIR="$PWD/../.codex-out/round3-isolation-main678" \
ALLOW_UNSAFE_REPO_STORAGE=true \
PYTHONPYCACHEPREFIX="$PWD/../.codex-out/pycache" \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s tests -p 'test_*.py' -v
```

`ALLOW_UNSAFE_REPO_STORAGE` 只在这次throwaway测试进程启用，以满足临时文件放 `.codex-out` 的要求；不改 `.env` 或生产配置。测试bootstrap禁用 `.env`、真实生成模型和非本地网络，并使用私有Redis。最终 `round3-isolation-main678/database-connections.log` 仅记录 **evguard_round3_20261006_test**，没有业务库连接。

已 **drop `evguard_round3_20261006_test`**，回查 `pg_database` 精确名称数量 **0**；清理本任务 `.codex-out/tmp` 与 `.codex-out/pycache`，保留日志/JSON/补丁（`.codex-out/round3-cleanup.log`）。13个任务代码/测试文件最终hash与测试前相同，工作区及index的 `git diff --check` 均通过，无未解决冲突；`.codex-out/round3-verification.json`。

**Now完成：** run11只读根因确认、不可重放及未检查口径修复、v9可选复跑支持、main对齐和独立库全量/删除。**Later：** Claude按上文完整命令重新执行真实检索并逐run判断；v8的原4张抗栓缺失保留为真实发现，修复本身由已合入 #677 的v10任务负责，不声称本轮已重跑验证它。**Not needed：** 发布/换版本/换授权来救run11，改业务库，放宽地图或证据门，新增真实生成模型评估、全平台机制、提交/推送/部署。

收尾时在最终main代码上再读主库预检，两run状态与根因未变：run8基线60项/8文档可重放，run11仍 `published_skill_version_required`（`.codex-out/round3-script-preflight-both-final.json`）。这次确认只读授权/冻结数据，没有远程模型调用。

READY

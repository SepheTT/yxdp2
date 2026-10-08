# 表格审核逐项结果：复用核实与停止报告

BLOCKED

本轮在用户要求的 30 分钟核实窗口内发现：现有 `check_items/v1` 的传输、累计、单项资格和封存能力可复用，但它的声明、冻结身份和来源授权仍绑定病历。表格不能仅增加版本标记便接入；必须先改造共享输入/结果合同与创建助手声明链路。按任务第 5 条停止生产实现，未放宽病历校验，也未另建表格依据出口。

## 冻结目标与现场基线

- 唯一目标：新表格版本每个冻结对象 × 声明检查项恰有一条封存结果；遗漏补“未检查＋原因”；资格由 `evidence_floor_service.qualify_item` 唯一决定；单份、批量与导出只投影封存结果。
- 完成条件：对象原文支持的 `no_concern` 无需靠“未发现重复”等措辞识别；规范性 `issue` 缺资料原文及伪造引用均降该项为需人工；旧精确版本及历史数据不变；要求的离线验收及全量脚本通过。
- 硬判范围：对象/版本身份、真实交付、引用匹配、覆盖、枚举、状态推导、封存。业务适用性和合理性由 skill 判断，保留人工审核。真实临床准确率验收为 N/A：本任务禁止真实模型调用。
- 工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-tableitems`；分支 `feat/table-review-check-items`。
- 当前 HEAD 与本地 `origin/main` 均为 `a466fbbb44acaadb12270abb70e9df387a4c400b`；未 fetch。
- 初始仅 `.codex-out/` 未跟踪，保留且未读取内容。没有并发生产文件修改。
- 基准 #3 的 2/4/44、基准 #2 的 31/50 为用户提供的历史基线；本轮没有复跑或声称降低需人工比例。

已读本工作区 AGENTS 的 Decision and Execution Standard、优先开发/架构文件、`docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` 及能力来源索引。指定的两份设计输入不在此 SHA/worktree 中，实际只读读取：

- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/platform-capability/record-merge-step3-contract-design.md`
- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/platform-capability/platform-principles-2026-10-07.md`

这些是外部设计输入；以下判断均以本 worktree 当前代码为证，不将外部工作区实现混入本分支。

## 真实复用点与缺口

| 现场 owner（文件:函数） | 已有能力 | 阻断本次直接接线的事实 |
|---|---|---|
| `backend/app/services/check_items_contract.py:declaration / validate_declaration`（124/140 行） | 精确版本声明、唯一检查 ID、角色校验 | 仅认病历 marker，且强制 `kind=patient_record_report`、`object_collection=medication_entries`；`assessed_basis_roles` 必须同时有对象和参考原文，没有仅对表格 `no_concern` 使用对象原文的声明语义 |
| 同文件 `freeze / validate_saved`（164/268 行） | 冻结 O×C、hash、封存形状复核 | 冻结直接要求 `encounter_id/version_id`；保存直接要求 `record_reading_contract=bound_document_items_v1`。不能用表格文件/行号伪造就诊身份 |
| 同文件 `resolve_item_basis / authorize_source / authorize_saved_sources`（184/293/352 行） | 真交付窗口匹配、来源权限与生命周期复核、局部引用失败 | 对象原文经病历 `_record_ref`；其余来源按 supplement 或 reference owner 授权。缺冻结表格对象的授权适配；把表格对象扮成 record 或 reference 会混淆角色 |
| `backend/app/services/structured_table_result_service.py:TableRowAccumulator.bind_items / _append_items / _finish_items`（480/491/592 行） | 分批、幂等、逐项降级、补缺与 completion | `bind_items` 消费病历 `record_input.context/delivery.expected` 并调用病历 `revalidate`；收尾写病历身份与 marker。不存在接收现有冻结表格对象的 bind 接口 |
| `backend/app/services/tool_runtime/table_rows_tool.py:builder`（22 行） | 同一个 `append_table_rows` 能运输六个结构化字段 | 工具可复用，无需新增工具；只改工具 schema 不能解决上述输入与资格缺口 |
| `backend/app/services/evidence_floor_service.py:qualify_item`（568 行） | 单项资格唯一 owner，枚举驱动，不识别判断关键词 | issue/no_concern 共用 assessed roles；直接把它改成对象原文即可会放宽现有病历合同，必须先建立版本及输入域隔离 |
| `backend/app/services/common_result_exit_service.py:submit_result`（174 行） | 经累计器补缺、验证、渲染、seal；采用 seal 后不重核引文 | item 分支固定开启病历报告，存病历审计，消费病历 input/delivery。封存结果本身也需与表格身份适配同时调整 |
| `backend/app/services/deep_agent_tool_runtime_service.py:run_tool_runtime_agent`（3704 行，3777–3778 行门） | 已有 Python 工具循环、累计器和共同出口 | 任意 items 声明没有 encounter binding 都立即 `check_items_record_binding_required`；items 的绑定/提示/交付观察安装在病历 skill loop 中 |
| `backend/app/services/knowledge_source_projection_service.py:HostReceiptRegistry`；`tool_runtime/document_delivery.py:DocumentDelivery` | 共享实际发送窗口底座已经存在 | 可复用，不能声称缺共享登记器；当前非病历表格没有安装对应冻结对象与真实发送生命周期。`BoundDocumentInput` 本身仍继承病历输入适配 |
| `backend/app/services/general_workflow_v2_executors.py:exec_skill`（1938 行） | 精确子版本、父子身份和冻结迭代对象 | 普通表格子 skill 收到渲染文本及 `_table_capture_tool_receipts`；没有把 `frozen_input_json` 的对象身份/行坐标交给 items 入口。对象冻结存在于父迭代表，不等于子累计器已绑定该对象 |
| `backend/app/services/user_table_review.py:capture_child / extract_child_result / _extract_child_floor`（255/358/422 行） | 接受子结果 seal、继承底线和交付来源 | `capture_child` 能验 items seal，但未向后续提取器保留 canonical items；`extract_child_result` 仍进 floor/正文分支；`_extract_child_floor` 用正则提取总体结论和单项业务词，且再调用 `record_basis`。新 items 不能沿此分支消费 |
| `backend/app/services/table_finding_evidence.py:record_basis / child_basis / item quote helpers` | 对象行及交付资料原文的既有匹配 | 匹配器存在并可复用；不是冻结检查分母或对象身份 owner，不应承担第二套资格判断 |
| `backend/app/services/skill_brief.py:build_table_reviewer_candidate`（353 行） | 一步创建单对象 skill、发布后组装批量入口 | 生成 `kind=text` 与“总体结论＋正文”；没有 check_id 清单。brief.points 是原文换行分段（187 行附近），未证明每段都是业务检查项，不能把输出要求/资料说明机械当检查项 |
| `backend/app/schemas/general_authoring.py:ResultContract`（51 行）；`general_authoring_service.py:_draft_skill_config`（755 行） | 严格创建/手工候选校验和版本保存 | ResultContract `extra=forbid`，没有 schema_version/object_collection/checks 字段；新逐项声明当前会被拒绝。配置白名单也不传 items marker；非 encounter 的 `normalize_material_config` 会移除 record marker |
| `backend/app/services/table_review_export_service.py:workbook_bytes / append_check_items_sheets`（17/210 行）；`frontend/src/components/skill-run/CheckItemsReport.tsx` | 已有 items Excel 与 React 明细 | items 投影可复用，但当前标记、身份展示和“病历对象”文案固定为病历；批量结果还采用 findings 投影。必须消费同一 canonical items，不能仅重渲染正文 |

查询了能力来源索引列出的代码 owner 与仓库 package/template 目录。保留 `user_table_review/v1` 的 V2 批量轨及 `deep_agent/tool_runtime_v1` 单对象轨，不创建 runtime/package/template/业务 skill。业务库/API 的实时 skill、资料和规则库存未查询，标记 `unverified`；本轮核实平台代码接线，并未声称特定业务资产可用。

## 停止判断及必要范围

已确认需同时改变三个相互约束的层：

1. 共享合同：把病历身份/来源授权保留为域适配，增加表格冻结对象适配；引入表格按结论代码选择角色的声明。病历现有 marker、双原文要求和来源校验保持原语义。
2. 执行与创建：让表格单张/批量都提供同一种宿主冻结对象身份和原文交付；创建 schema、配置保存及发布版本声明必须能承载真实检查清单。不能用正文切句或 brief 换行替代业务清单。
3. 消费：共同出口保存可区分域的 canonical items；单份/批次/导出从 seal 投影，绕开当前正文提取路径。

这是对共享输入/声明/封存合同的跨层改造，不能通过表格版本分支或扩大关键词集合闭合。依据用户任务第 5 条，停止实施。此结论是范围判断：**并非现有底座不可复用，也非需要新增 runtime/工具/资格服务**。后续最小路径仍是上述原 owner 的域适配扩展。

病历第 4/5 步：设计输入明确第 4 步切默认和 workflow 依赖，第 5 步删除旧执行器；本轮未证明与其业务方向冲突，也未改动其默认、版本或删除计划。已证明的停止原因是现有通用合同尚未解耦病历身份，不能借本表格任务直接改其公共语义。

## 新旧分支判据

当前实际判据：只有 `record_reading_contract` 为既有 items marker 且 result_contract.schema_version 为 `check_items/v1` 才进入病历逐项合同；schema/marker 不齐会拒绝。普通表格当前无新合同分支，继续原轨。

本轮没有新增表格版本 marker、创建默认或发布升级。后续设计必须以**精确版本持久化的表格声明＋check_items/v1**双条件分支；不得通过 skill 名称、当前最新版、正文、运行时间推断新模式。旧版新发布若无有效检查声明，需在发布前显式处理声明缺口，不能运行时猜测 C；旧版本与历史结果不回填、不重判。具体表格 marker 名称尚未实施或确认，不冒充已存在接口。

## 改动清单（文件:函数）

- 仅新增 `tasks/platform-capability/prompts/table-review-check-items.report.md`（本文，无代码函数）。
- 生产代码、版本、发布状态、测试与 `offline_manifest.json` 均未修改。没有创建任务业务 skill。
- 未写业务库 `pharmacy_review`，未创建/删除数据库，未调用模型，未重启服务，未 commit/push，未配置任何禁止模型。

## 验证结果

执行 5 项临时离线能力探针，直接调用当前 owner；Python socket.connect 强制拒绝网络，未引入测试环境数据库 bootstrap。使用主工作区现有 venv（本 worktree 无 venv），`PYTHONDONTWRITEBYTECODE=1`、`PYTHONPATH=backend`；没有安装依赖或写主工作区。

| 探针 | 实际结果 |
|---|---|
| 表格 kind/collection 调用 validate_declaration | `ValueError: check_items_collection_invalid` |
| assessed roles 仅对象原文 | `ValueError: check_items_clinical_roles_required` |
| 无 encounter 的表格 context 调用 freeze | `KeyError: encounter_id` |
| 表格 marker 的 check_items 报告调用 validate_saved | `ValueError: check_items_saved_contract_invalid` |
| check_items 声明调用创建助手 ResultContract | `ValidationError: Extra inputs are not permitted` |

5/5 探针确认缺口。这证明合同/创建入口拒绝这些接线，不是业务正确性、实现验收或临床效果证明。

- `scripts/acceptance/run_platform_acceptance.sh`：未执行，因核实阶段触发停止条件且无实现。
- `scripts/test-all.sh`：未执行，同上。没有把静态阅读或能力探针计作全量测试通过。
- 独立 TEST_PG_DSN：未创建，故无待删除测试库。
- offline_manifest：无新增实现测试，未添加探针冒充功能验收。后续实现需覆盖对象×检查分母、no_concern 对象原文、issue 规范原文、伪造/跨对象引用、补缺、旧版隔离、seal 投影与一步创建，再加入 manifest 并执行两份脚本。

## 遗留风险与 Now / Later / Not needed

- Now：报告共享合同解耦、表格冻结身份/交付、真实检查声明、canonical 投影四个缺口；停止生产修改。
- Later：在跨层范围明确后，按原 owner 扩展表格域适配并完成用户指定测试。此之前基准问题仍存在，需人工比例改善尚未验证。
- Not needed：关键词补丁、新 runtime、新 append 工具、第二套依据判定、历史迁移、病历第 4/5 步默认切换或旧执行器删除、真实模型调用、业务库写入、服务重启、commit/push。

## 实施结果（2026-10-08，已批准三层范围）

状态：READY。已批准的三层范围已实施，规定离线验收及全量回归通过，测试资源已清理。上文 BLOCKED 是实施前的历史停止结论，用户已解除该范围停止条件。

### 实际实现与原因链

新表格精确版本声明检查分母，宿主冻结对象、交付原文并观察实际模型请求；模型通过既有 `append_table_rows` 提交枚举项；既有累计器逐项调用唯一资格出口、补缺、经共同出口封存。单份、批量、Excel 读取同一 canonical items。没有新增 runtime、工具、依据判定服务或临床标准。

- 表格 `no_concern`、`not_applicable/out_of_scope` 的宿主声明只要求对象原文；`issue` 仍要求对象及参考原文。带有伪造或跨对象引用的项保留原判断并降为需人工，其他有效项独立保留。
- 对象身份是文件 ID/hash、sheet、对象键、原行集合；批量从宿主迭代表及父子绑定读出，不相信模型填的身份。单份当前文字输入冻结为明确标记 `entered_text` 的输入文本对象，以输入 hash 标识，坐标为输入文字行，不冒充上传文件的物理单元格。
- 依据只认 registry 内确实发送的窗口。准备和返回都不等于发送；累计器接入原 `DocumentDelivery`，不补读全文来提升已拒项。
- 输入本身有缺口时，由 `qualify_item` 在封存前降项；防止单份显示合理而批量投影改为需人工。对象总体结论只由封存枚举推导：有已核对 `issue` 为不合理；否则有需人工或未检查为需人工；其余为合理。
- 一步创建先在原创建模型路由上语义整理用户明确写出的要点，返回带需求原文的检查清单；第一次操作只更新需求卡，未创建 skill。用户可增删、修改清单，确认后生成草稿；清单随精确版本保存。换行段落仍只是需求原文对照，不是检查分母；修改需求原文后清单失效并重新整理。

### 改动清单（文件:函数 / 组件）

| 文件 | 改动 owner |
|---|---|
| `backend/app/services/check_items_contract.py` | `declaration/validate_declaration` 表格域及 marker 配对；`freeze` 冻结表格身份；`resolve_item_basis/authorize_source` 表格原文授权与局部拒绝；`validate_saved/render/parent_item_gaps` 域适配；`table_host_input/bind_table_input/table_item_verdict` 宿主输入适配及纯枚举投影 |
| `backend/app/services/structured_table_result_service.py` | `TableRowAccumulator.returned/_append_items/_finish_items` 共用交付观察、逐项资格、对象限定、补缺与封存形状 |
| `backend/app/services/evidence_floor_service.py` | `qualify_item` 仅按表格声明的 `no_concern_basis_roles` 选择对象角色；病历声明禁止携带该覆盖字段，保留双原文要求 |
| `backend/app/services/common_result_exit_service.py` | `_item_marker/submission_input/submit_result` 识别表格版本，绑定完整保存输入，封存同一 items；表格不进入病历补充资料私有区 |
| `backend/app/services/deep_agent_tool_runtime_service.py` | `run_tool_runtime_agent` 接收宿主对象绑定，安装现有累计器和实际交付 observer，使用原 append 工具与共同出口 |
| `backend/app/services/general_task_service.py` | `_execute_deep_agent` 传递宿主表格绑定；`_validate_general_authoring_result_contract` 接受已封存表格 items 并拒绝篡改，避免再解析报告正文 |
| `backend/app/services/general_workflow_v2_executors.py` | `exec_skill` 交付父运行和冻结对象键，精确子版本与原宿主迭代表继续作为身份 owner |
| `backend/app/services/skill_run_router_service.py` | `get_skill_run_detail` 验 seal 后直接返回表格 items；病历分支继续查询原就诊身份，表格不读取 encounter |
| `backend/app/schemas/general_authoring.py` | `CheckDeclaration/ResultContract/SkillBriefEditRequest` 承载检查项、域、schema 和需求卡编辑字段 |
| `backend/app/services/general_authoring_agent_service.py` | 现有 `_SKILL_TOOL_SCHEMAS.set_skill_spec` 承载同一声明；没有增加模型工具 |
| `backend/app/services/general_authoring_service.py` | `_draft_agent_policy/_draft_skill_config` 为新表格版本保存 marker 与原工具轨配置 |
| `backend/app/services/general_authoring_session_service.py` | `_organize_table_checks/confirm_brief/edit_brief` 原创建路由整理、需求原文核对、用户确认与失效；既有候选 freshness 重建保留清单 |
| `backend/app/services/runtime_capability_catalog_service.py` | `normalize_runtime_declarations` 在原入口校验表格域、evidence/tool runtime 条件，拒绝混入 encounter |
| `backend/app/services/skill_brief.py` | `make_brief/table_check_declaration/build_table_reviewer_candidate/choice_errors` 检查清单随需求 hash 冻结、创建默认新合同、拒绝候选改写已确认清单 |
| `backend/app/services/user_table_review.py` | `capture_child/extract_child_result/_extract_child_items` 验子 seal 后保留 canonical report；新表格分支绕开正文、正则及 `record_basis` 二次匹配 |
| `backend/app/services/table_review_export_service.py` | `_basis_text/_basis_check/user_workbook_bytes/append_check_items_sheets` 从同一 items 导出单份与批量明细、依据、完成计数，旧结果保留原明细 |
| `frontend/src/components/skill-run/CheckItemsReport.tsx` | `CheckItemsReport/CheckItemsReportValue` 表格身份、总状态、逐项结论、原行与引用展示 |
| `frontend/src/components/skill-run/UserTableReviewSummary.tsx` | `UserTableReviewSummary` 新批量结果显示 canonical report；旧结果仍显示原 findings |
| `frontend/src/components/skill-studio/authoring/SkillBriefReview.tsx` | `SkillBriefReview` 清单可见、可改、增删，未保存修改阻止确认 |
| `frontend/src/components/skill-studio/authoring/CapabilityAuthoringShell.tsx`、`frontend/src/lib/api.ts` | `saveBrief/editSkillBrief/SkillBrief` 提交清单编辑 |
| `backend/tests/unit/test_table_check_items.py` | 新增表格合同、真实工具循环＋合成模型、PG 保存/详情/批量捕获、创建卡整理编辑保存、Excel 一致性，以及前端 DOM 调用的 20 项测试 |
| `backend/tests/unit/test_authoring_gaps_batch1.py` | 现有表格创建与发布配对测试改为先整理、核对清单，再生成和保存；未修改任何现有病历测试 |
| `frontend/src/components/skill-run/TableCheckItems.dom.test.tsx` | 单份枚举投影与检查清单编辑、保存、确认锁定 |
| `frontend/src/components/skill-studio/authoring/SkillBrief.dom.test.tsx` | 修正独立表格无既有 reviewer 时的旧入口预期：HEAD 本已选择单对象 skill，原测试仍期待 workflow |
| `scripts/acceptance/offline_manifest.json` | 纳入 `tests.unit.test_table_check_items`，包括新 DOM 测试及三个既有前端回归脚本的执行 |

### 新旧分支判据

新表格运行必须由**精确版本**同时声明：

```json
{
  "skill_config": {"table_review_contract": "frozen_table_items_v1"},
  "output_schema": {"result_contract": {
    "kind": "table_review_report", "schema_version": "check_items/v1",
    "object_collection": "table_objects", "checks": ["有效且唯一的检查项声明"]
  }}
}
```

上例 `checks` 的字符串只是文档占位，不是可提交声明；实际检查项含 `check_id/label/instruction` 及角色数组。schema、marker、域不配对时在模型执行前拒绝，不从名称、正文或运行时间猜测模式。

保存的表格报告带 `schema_version=check_items/v1`、`table_review_contract=frozen_table_items_v1`、`table_ref`、`coverage_snapshot`、`items/completion/evidence_floor` 和共同出口 seal。批量捕获必须先验证子 run/精确版本、完整输入 hash 及 seal；消费只投影通过验证的 report。

病历仍使用原 `record_reading_contract` marker、medication_entries、encounter 身份、对象/参考双原文、原来源授权和实际交付校验。未替病历填表格身份，也未切病历默认或删除执行器。

没有新 marker/检查声明的旧精确版本继续原路径；旧版和历史结果不回填检查项、不改写、不迁移、不重判。手工新版本要进入新模式，必须显式提交有效声明与匹配 marker；创建助手的一步新表格版本默认生成新模式。

### 验收输出摘要

- 定向：表格新增 20 项＋原病历合同/身份/流式保存 69 项，共 89 项通过，0 失败、0 错误；覆盖对象原文 no_concern、scope、issue 缺参考原文、伪造/跨对象、未实际发送、补缺、冲突/预算、封存防篡改、输入缺口、创建语义清单/编辑、实际子工具循环与详情读取、Excel 一致性。
- 前端：`tsc --noEmit --incremental false` 通过；新表格 DOM＋原病历 items、UserTableReview、SkillBrief 共 4 个 DOM 脚本通过，已由新增 unittest 纳入离线 manifest。
- 最终平台离线验收：`scripts/acceptance/run_platform_acceptance.sh` 通过；831 项，失败 0、错误 0、跳过 0，186.089 秒。最终日志 `/tmp/table-items-acceptance-verified.log`。
- 最终 `scripts/test-all.sh`：退出码 0；后端发现 13,564 项，失败 0、错误 0，既有条件跳过 114 项（13,450 项通过），707.022 秒；HMAC proxy 3 项通过，0.08 秒。新增表格测试未跳过。最终日志 `/tmp/table-items-full-verified.log`。
- 清理：仅删除本轮 7 个 `table_items_*_20261008_test` 库，回查剩余为 0；没有终止连接，待全部测试退出后清理。日志 `/tmp/table-items-cleanup.log`。临时 `frontend/node_modules` 链接已移除，随后以 `FRONTEND_TEST_NODE_MODULES` 指向已有依赖再次运行 4 个 DOM 脚本，通过（2.524 秒，日志 `/tmp/table-items-frontend-clean.log`）。
- 最终代码核对：26 个代码/测试/manifest 文件与最终脚本启动前冻结 hash 一致；`git diff --check` 通过；HEAD 保持 `a466fbbb44acaadb12270abb70e9df387a4c400b`，暂存区为空。

测试均显式使用本轮新建的本机 `*_test` 数据库及仓库 test bootstrap；`LLM_MOCK_MODE=true`，应用数据库连接 guard 拒绝业务库，网络 guard 在应用 import 前安装。使用主工作区已有 Python/Node 依赖；前端依赖临时链接仅用于测试，交付前移除。没有安装依赖、调用真实模型、写 `pharmacy_review`、重启服务、commit/push 或使用禁止模型。

### 遗留风险 / Now / Later / Not needed

- Now（已完成）：已批准三层接线、只读历史分支、原样病历回归、两份规定脚本及测试库清理。
- Later：真实模型是否稳定提交协议、创建模型对检查要点的语义整理质量，以及真实临床判断准确率、基准 #2/#3 需人工比例和时延改善均未验证。本任务禁止真实模型调用，合成模型测试不能证明这些指标；专业内容仍须用户/药师核对。
- Later：单份仍沿当前文字输入入口，明确标识为输入文本坐标；批量沿真实文件/表格行坐标。此次没有新增单份上传/映射 UI。
- Not needed：新 runtime、新工具、第二套依据判定、关键词补丁、业务阈值入平台代码、历史迁移、病历第 4/5 步切默认/删执行器、服务重启或 Git 发布。

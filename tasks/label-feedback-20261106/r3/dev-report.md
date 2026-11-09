# R3 + G4 + 同药多份全文读取：开发报告

状态：PARTIAL。实现及离线验收完成；全量数据库测试未完成。只开草稿 PR，不合并、不部署。

工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-r3`，分支 `fix/source-qa-scope-r3`，起点 `623e08b9cd1cd3f69a7b2fa9ffdc9bfc324bfb7f`。

## 目标、因果链和实现

目标：精确身份不被弱提及扩宽；真实 G4 不误拒；总量能装下的五份小说明书全读；未读完时只能说“本次未读到”。

因果链：精确身份与泛名并集 / 书名号丢外部限定 → 错误范围或澄清；目标超过两份 → 全文模式关闭 → 三次片段读取耗尽 → 模型把未读到写成原文未写。

| 需求 | 实现位置 | 为什么需要 |
|---|---|---|
| 身份和内部表题分开 | `backend/app/services/agent_composable_delivery_service.py:561` | 先解析所有真实身份，未命中书名号只有在已有前置身份、且无第二来源语法时作为内部引用；不写 unmatched、不触发澄清。未知第二来源及未知单一书名号仍澄清。 |
| 外部括号、横线、斜杠、前置厂家、规格 | 同文件 `:187`、`:363`、`:561` | 身份限定按同一实体相交；保留盐型、剂型及产品本身括号，不把后文给药剂量当规格，mg/ml 与 10mg/2ml 保持整体。 |
| 精确后同药复述、G4 裸名 | 同文件 `:630` 附近 | 更弱候选包含已确定文档时沿用交集；比较两个明确不同来源时保留两者。比较“禁忌和用法”不能让同一来源复述扩宽。 |
| G4 澄清文案 | 同文件 `:823` | 用“对应到多份资料，无法确定是哪一份”，并保留用户原文 B6 大小写及原标点。“没有找到”留给未找到的身份。 |
| 新请求解析审计 | 同文件 `:758` | 冻结 `source_reference_policy`、原文及原文 span、问题/历史来源、保留/排除文档和理由；不增加 content_locators。 |
| 多份同药按总量全读 | `backend/app/services/source_qa_service.py:365`、`:376`、`:501` | 按全部目标共享的容量试读，全部能交付后才计一次有界读取；试读失败不消费既有动作/字节额度，返回原有限制读取路径。 |
| 新旧冻结兼容 | `backend/app/services/source_qa_contract.py:47`、`:124`、`:167` | 新请求增加 `whole_document_scope_policy=source-qa-total-capacity/v1`；旧冻结没有该字段，保留原两份分支及原 hash，不回填历史数据。旧门槛只服务历史重放。 |
| 合计上限及表注 | `backend/app/services/document_source_reading_service.py:799` | 合计剩余单位数可能小于 8，此时 source_accounting 仍沿用全文的非引用上下文处理，不意外退回普通小资料语义。 |
| 未读完禁止全文缺失结论 | `backend/app/services/source_qa_service.py:844`、`:864` | 从现有 whole_document limit receipts 推导未读范围，加入 reading_scope 并给系统指令；不把读取状态当来源事实。 |
| 用户看到哪些未读完 | `backend/app/services/runtime_limit_visibility.py:445`、`:502`、`:571` | 使用同一未读范围，给已有 runtime_limits 补资料标题，用大白话点名。已在后续完整交付的资料不再进入模型未读名单。 |

容量没有调大：120000 原文字节、220000 模型输入字节、600 个单位、85000 输入 token 的全文门槛，以及最多 3 次读取动作。初查仍预留 4096 字节和一次动作给补查。五份全读作为同一次有界目标集合读取，模型中每份资料开头有其真实标题，其后按现有 source_layout 继承；未改模型视图格式。

已替换旧分支：同一精确身份再并泛药名、所有书名号强制独立找文件、书名号丢外部限定。新请求不再按两份关全文；旧冻结的两份分支仅为明确要求的历史重放保留。

## 离线真实问题重放

真源：11-06 的 `evidence/target-documents.json`、F05/F06/F08/F11 原题、11-09 的 `docs-3drugs.json`、`messages.json`，以及复测 F13/F14 原题。甲泼尼龙按 `f06-file-lifecycle.json` 排除已归档 5e1e。默认范围是该取证副本内可读标题的并集，属于离线授权适配，不声称重新验证了线上 ACL。

改前直接执行 `git show 623e08b9c:backend/app/services/agent_composable_delivery_service.py` 的原实现；改后执行 worktree 实现。完整冻结记录见本目录 `scope-replay.json`。

| 原题 | 改前目标 / 澄清 | 改后目标 / 澄清 |
|---|---|---|
| F05 seq1 | 020b、3756、9e92、7776、e4e6 / 否 | 仅 020b / 否 |
| F06 seq9 | 6f63、41bf / 否 | 仅 6f63 / 否 |
| F06 seq17 书名号外括号 | 空 / 是 | 仅 6f63 / 否 |
| F06 seq21 裸题 | 显式选定 6f63 的范围上界 | 同样只有所选 6f63；target 为空表示不进一步缩窄，不拿裸题让空会话猜资料 |
| F08 seq29 无厂家 | eed5、569e、4ef5 / 否 | 相同三份 / 否，未擅自补厂家 |
| F08 seq37 精确题 | 569e、eed5、4ef5 / 否 | 仅 569e / 否 |
| F11 seq21、29 | a3c5 / 是 | 仅 a3c5 / 否 |
| F11 seq33 | 空 / 是 | 仅 a3c5 / 否 |
| F11 seq37 | a3c5 / 否 | 相同 / 否 |
| F13 | a088、e37b / 否 | 仅 a088 / 否 |
| F14 | e37b、a088 / 否 | 仅 e37b / 否 |
| G4 seq65 | 140d，但仍澄清 | 仅 140d / 否 |
| G4 seq69 | 140d / 否 | 相同 / 否 |
| G4 seq73 仅裸名 | 空 / 是 | 仍澄清，提示“维生素B6 对应到多份” |
| G2 seq33、G3 seq1 | 五份苯唑西林，份数门槛关闭全文 | 相同五份，合计容量容纳，全部全文 |

瑞阳苯唑西林的横线、括号、前置厂家、生产的、书名号外限定及斜杠变体均仅 9e9213c0；甲氧氯普胺无厂家仍两份（879a5c27、3fb79318）。

五份苯唑西林的真实页数为 4 / 4 / 2 / 2 / 2。按 active parse + active retrieval projection 精确筛选后是 114 + 128 + 102 + 72 + 124 = 540 个单位、60009 字节；与 11-09 G2/G3 冻结上下文的五份 parse/projection 一一相同。容量单测用这些真实正文、数量、字节通过真实小资料读取器和编排；授权/投影适配为构造 fixture。其他四份未全部保存 document_ir，因此不声称完成了五份真实 IR 水合端到端重放。

## F05/F08 目标表实际交付

使用真实 `document_ir.json` 和确切 parse/projection 的 `target-chunks.json`，经过现有 `_trusted_structural_ref → _hydrate_structural_refs → prepare_small_document_query_read → _read_whole_targets → admit_units → generation_messages`。只替换只读数据库适配，未调用检索服务或任何模型。

| 材料 | 原文单位/交付单位 | 原文字节 | 最终输入字节 / token 估计 | 动作 | 目标 |
|---|---:|---:|---:|---:|---|
| F05 020b | 114 / 114 | 11689 | 40612 / 14693 | 1 | 第3页 dtable_246ecfa64e968e2ea7ada891，11–12mm 行进入输入 |
| F08 569e | 104 / 103 | 10374 | 35158 / 13071 | 1 | 第1页 dtable_bf578ca10b19313364ba719c，肝功能异常等频率行进入输入 |
| F08 4ef5 单独选定 | 103 / 102 | 10392 | 35085 / 13020 | 1 | dtable_a84a170fd8bef237672529bd，同样实际进入输入 |

F08 的一条表题仍作为非引用上下文进入全文输入；未给它伪造引用 ID。真实行的 projection 文本 hash 核对通过。完整输入保存在本目录 `F05-model-input.json`、`F08-model-input.json`、`F08-other-model-input.json`；摘要及目标 chunk IDs 见 `material-replay.json`。这证明输入交付，不证明模型最终答案正确。

## 测试命令与结果

worktree 无 `.venv`，使用主仓 Python，但 `sys.path` 明确指向本 worktree backend，运行器断言了解析器文件路径。

已运行（均从 worktree 根）：

    PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH="$PWD/backend" /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python backend/tests/unit/test_label_title_resolution.py
    PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/label-feedback-20261106/r3/replay_scope.py
    PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/label-feedback-20261106/r3/replay_real_material.py
    PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/label-feedback-20261106/r3/run_offline_tests.py backend.tests.unit.test_label_title_resolution backend.tests.unit.test_composable_delivery_boundary backend.tests.unit.test_selected_copy_title backend.tests.unit.test_source_qa_whole_document backend.tests.unit.test_source_qa_whole_document_view backend.tests.unit.test_source_qa_table_positions backend.tests.unit.test_runtime_limit_delivery_edges backend.tests.unit.test_document_source_reading_service backend.tests.unit.test_runtime_limit_visibility backend.tests.unit.test_runtime_limit_projection_safety.ProjectionFailureTests backend.tests.unit.test_source_qa_supplement_input_capacity
    git diff --check

最终相关离线测试：290 项，0 失败、0 错误、0 跳过。覆盖解析、所选副本/授权边界、旧冻结 hash、真实容量、容量超限回退及模型/用户提示、读取器、v5 表格列号与 F07/F04/F13/F14 已有真实 IR 回归。

测试运行器只为遵守“不改任何库数据”而跳过数据库 bootstrap/init，并拒绝真实 PG 连接；不改变生产运行。额外扩展到完整 `test_runtime_limit_projection_safety` 时，PG 测试类被连接保护明确阻断，其余通过。全量无库尝试遇到 PG pool 等待后已中止，未把它算成全量通过。

**未完成：用户指定的标准全量 unittest discover。** 仓库测试入口会建/初始化并写入 *_test 数据库，和“不改任何库数据”冲突；已通过异步问题请求仅允许隔离测试库，尚无答复。因此没有实际写库，也没有足够证据给出“相对 main 的全量新增失败数”。不能把相关单测 0 失败当成全量 0 新增失败。

收到测试库写入授权后才可运行的命令（尚未执行）：

    PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH="$PWD/backend" /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_*.py'

## 风险、Later、Not needed

- Now 已实现输入层目标及上述离线验收。共享解析器影响普通 QFO 与资料问答，相关边界回归通过；全量门禁尚未闭环。
- Later：标准全量测试及 main 基线对照；合并上机后由 Claude 安排真实答案验收；F07 续表/频列表头绑定。
- 4.3 整条定位读取分支砍掉：真实精确题收窄后已有全文读取足够，F05/F08 的表已实际进入输入，无必要新增定位函数、导航扫描或 content_locators。
- F07 已知未覆盖：保留 `unconfirmed_do_not_borrow_headers`、原列号/空格，不声称修复续表关系。已有真实 IR 回归仅证明未破坏现有保护。
- Not needed：新增服务、调大全文/动作/token 容量、药品/厂家/表名白名单、改检索排序、模型切换、前端改动、schema/数据迁移、重建索引或向量。
- 提示约束不能替代真实答案验收；本次没有模型行为成功证据。

## 交付限制

指定 `~/.yxdp2/qa/label-feedback-20261106/r3/dev-report.md` 写入被系统 `Operation not permitted` 拒绝，报告和证据保存在本 worktree 的 `tasks/label-feedback-20261106/r3/`。没有绕过权限写入外部目录。

普通 `git add` 同样被拒绝，因为实际索引在主仓 `.git/worktrees/yxdp2-wt-r3/`，不属于可写根。已尝试 GitHub 连接器创建提交树，但自动审批拒绝：`MCP tool call requires approval, but approval policy is never`。没有产生远端提交、分支或 PR；未改用其他写入渠道绕过此拒绝。本地 worktree 的 HEAD/索引不变，文件仍显示未提交。将本批文件在 worktree 内独立 Git 元数据中制作可复核的 fix 提交和 bundle，见 `commit-receipt.json`、`r3-fix.bundle` 及 `changes.patch`，它们尚未进入原 worktree 的分支。

PR 链接：未创建（自动审批拦截远端写入）。全量测试结果：未完成，相对 main 新增失败数未知；相关离线测试 290 项通过。verdict：PARTIAL（隔离测试库写入待确认；外部报告目录和原 Git 元数据不可写；远端写入审批被拒绝）。

## 审核修复 1

本轮锚点：`0708b73ae9e1f3bee5beda70f8aea91622f94fe9`，分支 `fix/source-qa-scope-r3`。Claude 已将上一轮提交归入该分支；本节记录这次 B1/B2 修复，前文保留为历史。当前授权只包含改文件、相关离线测试及重放；提交、推送、PR 和全量测试均由 Claude 处理，不属于本轮未完成项。

### B1：只有实际完成目标集合全文交付，才取得全文预算

根因确认：此前 `whole_document_scope()` 将“非空可读集合”同时当成全文试读资格、读取额度和模型输入额度的依据，因此无目标泛问以及失败回退也获得了 120000/220000 字节。

本次采用比新增冻结统计更小的办法：**复用现有权威读取器和 whole_document 完成交付回执，分开“试读资格”和“运行额度”。** 没有新增冻结时的库查询或全资料逐份预查；仅当原冻结 `target_document_ids` 非空且完全落在授权文档集合中，才运行现有全文试读。所有新请求在实际交付前均以常规预算启动；完整集合通过实际单位数、原文字节、模型输入字节及 token 检查后，才提升运行预算。这个判断比只统计原文字节更直接，也避免估算通过后在普通回退路径保留高额度。

实现位置：

- `backend/app/services/source_qa_service.py:373`：`_whole_target_set()` 只准许明确的、完整落在授权范围内的目标集合；泛问不会逐份试读。
- 同文件 `:384`、`:366`：`whole_document_scope(frozen, traces)` 对新请求读取既有整集合成功回执；没有回执或仅部分目标成功时，`input_limit()` 返回常规 `max_input_bytes`。旧冻结没有 TOTAL_CAPACITY_POLICY 时保留 ≤2 份的原行为。
- 同文件 `:404`、`:448`：全文试读使用独立临时额度，单位/字节/模型输入检查失败直接丢弃试读结果，原读取预算没有被提升或扣费；只有实际成功后才提升预算并记一次读取动作。
- 同文件 `:270`、`:291`、`:297`：保留初查 4096 字节和一次动作的补查预留；试读成功才把阶段额度的提升同步回本轮预算。
- 同文件 `:321`：全文模型输入检查可使用既有全文上限进行试算，但这个试算不会授权普通路径或实际模型调用。
- 同文件 `:355`、`:1017` 附近、`:1227`、`:1360`：补查接纳、最终生成及运行额度展示都使用实际 traces 决定输入上限；不会在试读失败后回到无回执的高上限。

| 情况 | 修复前 0708b73a | 本轮修复后 |
|---|---|---|
| 新泛问，无目标，1/2/5 份可读资料 | 试读，120000/220000 字节 | 不试读，24000/96000 字节 |
| 新请求，五份明确目标，整体实际装得下 | 预先授予 120000/220000 | 初始常规预算；完整集合实际成功后才取得 120000/220000 |
| 新请求，目标超单位/字节/模型输入容量 | 普通回退仍有 120000/220000 | 普通回退为 24000/96000；初查阶段 19904 字节，剩余 4096 留补查 |
| 新请求，≤2 份目标，但试读失败 | 保留高额度 | **本轮选择同样统一回到 24000/96000**，没有利用旧请求例外放大新请求回退 |
| 旧冻结，≤2 份 | 原全文额度 | 保留 120000/220000；冻结内容和 hash 不变 |
| 旧冻结，>2 份 | 常规额度 | 保持常规额度 |

容量常量未增加：仍为全文 120000 原文字节、220000 模型输入字节、600 单位、85000 输入 token，以及 3 次读取动作。没有修改模型、模型路由或部署策略。新旧判定只读取冻结字段及既有运行回执，不修改冻结值或 hash。

B1 回归位置：`backend/tests/unit/test_source_qa_whole_document.py:148`、`:155`、`:171`、`:192`、`:267`、`:384`、`:395`。覆盖无目标不试读、只完整集合有输入额度、旧冻结预算及 hash、真实执行入口初始预算、五份 540 单位/60009 字节成功、三类容量失败、1/2/5 份失败后的实际普通读取额度，以及失败回退后不能用补查塞进超常规容量的内容。

### B2：厂家限定后的多规格是合法集合

根因确认：此前用 `qualified` 直接判多候选歧义，将“所有候选都符合厂家条件、但规格不同”的集合误当成必须选一份。

`backend/app/services/agent_composable_delivery_service.py:668` 附近现在区分：同一产品满足限定的多个标题可以全部保留；弱名无法确认产品、跨产品候选，以及同标题但不同内容的真实版本仍澄清。未匹配厂家/规格继续保留缺口，不降级为无厂家泛名。没有药品或厂家白名单。

新增真实标题用例：`backend/tests/unit/test_label_title_resolution.py:473`、`:481`，并扩展既有限定冲突和原题重放用例。标题来自已有真实标题 fixture；B2 的四个问法是本次审核提供的变体，序号是变体编号，不冒称真实会话 seq。

| 审核问法 | 原基线 623e08b9c | 审核前 0708b73a | 本轮修复后 |
|---|---|---|---|
| 注射用苯唑西林钠（倍特药业）的禁忌有哪些？ | 020b+3756，不澄清 | 空目标，澄清 | 仅 020b+3756，不澄清 |
| 倍特药业的注射用苯唑西林钠禁忌有哪些？ | 020b+3756，不澄清 | 空目标，澄清 | 仅 020b+3756，不澄清 |
| 注射用苯唑西林钠-倍特药业（换行）禁忌有哪些？ | 五份，不澄清 | 空目标，澄清 | 仅 020b+3756，不澄清 |
| 注射用苯唑西林钠的禁忌有哪些？ | 五份，不澄清 | 五份，不澄清 | 保持五份，不澄清 |

020b=`020b71f6-51b1-4e77-bf85-4882e7896b66`（倍特 0.5g），3756=`3756cbf2-bdd1-4a79-b63a-d220bdd9c6eb`（倍特 1g）。G4 seq65 仍仅 140d、不澄清；seq73 裸名仍澄清。不存在厂家、规格 2g、厂家/规格冲突及同标题不同内容版本的负例通过。

### 本轮实际执行与结果

均从 worktree 根运行，代码路径断言仍为本 worktree backend。未运行全量测试，未调用任何模型，未连接中间机或验证机，未写数据库。

    PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/label-feedback-20261106/r3/run_offline_tests.py backend.tests.unit.test_label_title_resolution backend.tests.unit.test_composable_delivery_boundary backend.tests.unit.test_selected_copy_title backend.tests.unit.test_source_qa_whole_document backend.tests.unit.test_source_qa_whole_document_view backend.tests.unit.test_source_qa_table_positions backend.tests.unit.test_runtime_limit_delivery_edges backend.tests.unit.test_document_source_reading_service backend.tests.unit.test_runtime_limit_visibility backend.tests.unit.test_runtime_limit_projection_safety.ProjectionFailureTests backend.tests.unit.test_source_qa_supplement_input_capacity
    PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/label-feedback-20261106/r3/replay_scope.py
    PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/label-feedback-20261106/r3/replay_real_material.py
    git diff --check

结果：**296 项相关离线测试通过，0 失败、0 错误、0 跳过。** 运行器禁用数据库初始化并拒绝真实 PG 连接。`scope-replay.json` 已重跑，保留 623e08b9c 的改前值，并新增 0708b73a 的 `before_review_fix`，四个 B2 变体结果见上表。F05/F06/F08/F11/F13/F14 和 G2/G3/G4 的目标集合保持前轮已通过口径。

真实材料重放三项均通过，原行 hash 和目标表进入最终输入的断言通过，输入测量未变：

| 材料 | 实际交付单位 | 原文字节 | 最终输入字节 / token 估计 | 读取动作 |
|---|---:|---:|---:|---:|
| F05 020b，临床判定表 11–12mm 行 | 114 | 11689 | 40612 / 14693 | 1 |
| F08 569e，频率表 | 103 | 10374 | 35158 / 13071 | 1 |
| F08 4ef5 单独选定，频率表 | 102 | 10392 | 35085 / 13020 | 1 |

`replay_real_material.py:80` 显式沿用现有初查试读上限；没有把本轮执行额度改为全量临时额度。`material-replay.json` 数值及三个完整输入文件内容保持一致。上述只证明材料交付，不声称真实模型答案验收。F07 续表关系仍是已知未覆盖项，没有新增实现。

本轮只修改工作区文件，未做 Git 暂存/提交/推送、bundle/patch 或 GitHub 连接器操作。全量测试、提交、推送、开 PR 由 Claude 接手执行。

改动文件:行号摘要：`source_qa_service.py:270,366,373,384,404,448,1227,1360` 修复全文资格、实际预算及输入上限；`agent_composable_delivery_service.py:668` 修复厂家多规格与版本歧义边界；`test_source_qa_whole_document.py:148,267`、`test_label_title_resolution.py:473` 新增回归；相关 fixture/重放脚本及产物同步更新。测试结果：296 项全过，两份重放脚本通过，diff 检查通过。verdict：DONE（本轮 B1/B2 修复范围；全量、Git 和 PR 按授权交给 Claude）。

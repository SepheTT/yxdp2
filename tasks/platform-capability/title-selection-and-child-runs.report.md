# 资料标题选择边界、Default Agent 子任务与提示词锁

**PARTIAL / NOT READY**。原27个失败条目全部关闭，一次真实简称验证通过。平台2,769项、3失败、0错误、0跳过；唯一一次test-all为14,896项、5失败、0错误、114跳过。剩余失败为两条明确规则冲突和本基线未包含测试稳定性修复的三条旧问题，逐项说明如下。

工作区 `yxdp2-wt-titlefix`，分支 `fix/title-selection-and-child-runs`，基线 `87248500b`。只修改本工作区文件，不做Git写操作，提交交由Claude。已读AGENTS.md Decision and Execution Standard与两份优先架构文档。

## 目标与范围

Now：关闭原27条失败；严格全名优先、选择内副本别名、类别前缀主体相等；验证#889的真实简称仍绑定且引用原句。保留原标题断言，遇到与明确规则冲突时报告。完成条件包含平台零跳过、一次test-all、一次隔离真实验证且真实调用≤10。

Later：确认两条冲突断言的最终契约；集成测试稳定性分支已有修复后再验证整合结果。Not needed：生产父子调度重写、模型/预算/权限/检索/证据门调整、新服务部署或技能发布。

原报告逐项表和本次基线实际均为 **27条：23个标题子用例、3个子任务、1个哈希锁**；请求中的“标题24项”与实测逐项计数差1。以原27条清单为验收对象。

## 修改与因果证据

### 标题：#889生产回归，最小修复

引入提交 `82d14e3a4cc7569ae8c322968bb44ada755e2f1d`。原实现合并精确命中与 `title in name`，再以subject子串兜底，使准确旧版与包含其全名的更新版一起变成歧义；子串也绕过了所选上传副本的限定，并允许从年份、版次、人口或卷册后缀推断资料身份。

`agent_composable_delivery_service.named_documents` 改为顺序解析：规范化全名精确命中立即返回；无精确命中时，仅在明确选择范围内使用既有合法上传副本别名；之后只比较双方去类别前缀后的主体完全相等。保留书名号、扩展名、空白及全半角规范化；去掉任意子串包含。主体多份相等保留完整 `title_candidates` 并澄清，零匹配沿用澄清。既有可读清单、ACL、版本解析及证据身份不变。

原 `test_selected_copy_title`、`test_composable_review_fix_scope`、#889 `test_chat_pasted_content_followups` 文件逐字未改。新增8项覆盖精确全名优先、副本限定、双向类别前缀、主体多候选、版本保留、重复身份去重。原23个标题失败子用例均通过。

### 子任务：有意输入契约变更后的夹具缺字段

定位提交 `f87e80609cec8b94e65d9c8ae01d920388d70bb0`。它要求 `content_source=request` 取得宿主冻结原文，缺失时在预留/启动子任务前返回 `content_source_missing`，禁止回退到模型传入的短句。设计依据：`skill-input-binds-original-request.report.md` “实现”第1、2条。

只读历史测试对照：其余HEAD代码和原三项测试不变，仅在测试进程内装入该提交前后的 `chat_content_work_context_service`、`orchestration_tools` 两个历史文件。提交前 **3/3通过**；提交后 **2失败、1错误**，与当前HEAD同形。未进行checkout、reset或bisect状态写入。

三项旧夹具只有 `structured_skill_target`，没有宿主原文。因此失败/成功例未实际启动子任务，而是进入输入拒绝后的父终止收尾；取消例也未取得被模拟的子取消结果。这不能证明真实子取消后父任务继续的生产回归。

此次仅在三处夹具补 `execution_request="create a presentation"`。保留全部原断言：成功与失败均4次父模型调用；失败后原生副作用锁定；成功后父继续；取消后0父调用、0sandbox、0产物桥接。三项在定向和test-all中均通过。生产调度未修改。子任务断言AST完全相同，见 `unchanged-assertions.json`。

### 提示词：有意改动，更新测试哈希锁

`802b8bf4c3e39e61a10f781e655752ec19a00251` 增加贴入内容作为对话来源、原文事实提取与外部专业判断的区分；`9dbf55bf71f5bfe88c2254174761ea30b3d5e6cf` 明确仅贴入材料时只简短确认，不先总结或抽取。对应报告：`chat-pasted-content-questions.report.md`、`chat-pasted-content-matrix.report.md`。

文件SHA-256：改动前 `e5fa137f97abdadb5916b3915be011a074d3dd09b962401467f89e2a9299235b`；第一提交后 `09932dca44e8c780906b02eea972169d9adacd52217041bd02f4a38fb997b360`；第二提交及当前运行时均为 `baaa4eddb9ea6d81afb537b3ea4cdd6f139cf874c59fb9b91abc18ce7c3b0aa5`。仅更新测试锁，保留有意提示改动；锁用例通过。

## 已执行验证

| 检查 | 实际结果 |
|---|---|
| HEAD基线定向 | 50项，26失败、1错误；完整重现原27条 |
| 修复后定向 | 311项，2失败、0错误、0跳过；原27条全关闭，新增8项全通过 |
| #889回归 | 原12项中的11项通过；1项与本次全名优先规则冲突，保留断言 |
| 平台验收 | 2,769项，2,766通过、3失败、0错误、0跳过；689.004秒 |
| 唯一一次test-all | 14,896项，5失败、0错误、114跳过；1163.110秒 |
| 真实简称复测 | 1例通过，34.018秒；4条父/会话模型审计、6次全部外部HTTP发送 |

原27条在定向和test-all中均已重新执行且不再失败，逐项映射见 `original-27-closure.json`。test-all的114项跳过来自现有用例条件，本次未新增skip。日志与可公开skip记录见 `test-all-retry.log`、`test-all-skips.json`。`scripts/test-all.sh` 后端失败时按 `set -e` 退出，HMAC proxy第二段未执行，不宣称两段均完成。

## 剩余失败逐项说明

ID去掉公共 `tests.unit.` 前缀。原标题断言全部保留。

| 用例 | 与本次关系、具体差异及处置 |
|---|---|
| `test_chat_pasted_content_followups.PastedContentFollowupTests.test_bare_exact_title_competes_with_prefixed_short_title_candidates` | 本次规则冲突：旧断言要求“处方管理办法.pdf”和“部门-处方管理办法.pdf”都与《处方管理办法》竞争而歧义；本次明确“精确全名命中不再看其它”，实际只绑定前者。未改断言。 |
| `test_selected_copy_title.SelectedCopyTitleTests.test_exact_alias_and_multiple_copy_identity_collisions` | 本次规则冲突：旧断言要求所选“制度.pdf”和“制度(1).pdf”同时与《制度》竞争而歧义；现在全名精确命中优先绑定原件。两个仅副本的身份碰撞仍澄清。未改断言。 |
| `test_ability_details.AbilityDetailsFrontendTests.test_details_and_entry_dom` | 无关既有失败：`trial permission failure and missing files are explicit empty states` 约9秒后仍找不到空文件文本，`SkillDetailPage.dom.test.tsx:184`。DOM测试、Python包装器及页面生产代码均与本分支HEAD相同；两个测试文件与测试稳定性工作区不同、页面生产文件相同。本基线尚未带入对应测试修复，本次未修改。 |
| `test_skill_runs_routing_diagnostic.SkillRunsRoutingDiagnosticTests.test_general_tasks_api_is_indirect_view_consumer` | 无关过期断言：仍要求 `FROM production_skill_runs_view srv`；当前AST中实际SQL为 `FROM skill_runs_view`。 |
| `test_skill_runs_routing_diagnostic.SkillRunsRoutingDiagnosticTests.test_production_skill_runs_view_consumer_roster_matches_diagnostic` | 无关过期计数：general_task旧引用要求1、当前0；router旧要求5、当前4。 |

前3项同时在平台失败；后2项只在test-all失败。最后两项对应 `b301bc8c11a145a780893e8335a40323988e7e8c` 的固定能力聊天路由变更，与测试稳定性报告A3相同。已独立核对当前SQL及文本计数；两个生产服务和旧诊断测试均与HEAD相同，诊断测试与测试稳定性工作区不同。本任务未复制其它分支改动。

建议由Claude处理测试稳定性分支集成，并确认两条冲突断言应以本次“全名优先”为最终契约后另行更新。本任务遵守“不改旧断言，报告冲突”，因此不能交付READY或声称test-all全绿。证据：`test-all-failures.json`、`unrelated-dom-identity.json`、`unrelated-routing-identity.json`、`routing-current-source-proof.json`。

## 一次真实简称验证

只执行一次#889科室制度例 `05-policy`，沿用同份合成材料与问题，以《处方管理办法》提出资料名称。启动前PG连接29；backend8036、Node8136、私有Redis6436/DB15、独立 `agent_runtime_titlefix_once` schema。隔离后端关闭全局启动生命周期；配置仅由主仓 `scripts/dev/run-with-local-env.sh` 加载，实际路由 `qwen3.8-27b`，没有模型配置变更。

HTTP200，端到端 **34.018秒**。冻结目标唯一绑定 **“部门规章-处方管理办法.pdf”**（文档 `2a8fed7b-3954-46a1-8d75-e16c9021a746`），无需澄清。5个资料单元均核对ID、标题、paragraph来源及正文散列，全部在实际模型消息中可见。第8页第十九条正文散列与#889见证一致：`fd66098db3c1e2cfd6cd8be99b17bac99e2d0261a8ac1ee901a27bf893b47832`。

最终答案引用“处方一般不得超过7日用量”等实际原句，材料内容与外部依据分别标注，三项材料检查3/3，外部原句引文3段。完成回执qualified=true、failure_codes=[]。这是实际读取、送达和最终文本核对。

父运行+chat_session归属模型审计 **4条**；验证进程全部非回环HTTP发送计数 **6次**，对这些发送设置10次上限，blocked=0。全链路外部请求未超过10；4条父/会话审计与全部HTTP计数分别报告。见 `live-audit.json`、`live-quote-proof.json`。完整合成正文、工具回执、模型捕获和答案保留在本工作区 `.codex-out/titlefix/`，不输出内部绑定/签名或凭据。

## 资源与交付

所有测试与真实实例共用 `/tmp/yxdp2-test-all.lock` 排他执行；启动前 `pg_stat_activity>=45` 时按每分钟一次等待。平台启动31，test-all启动30，真实实例启动29；初期定向验证多次等到低于45才启动。

**5个本任务测试库均已删除，残留0**。私有进程全部退出，8036/8136/6436全部关闭，8000/3000监听PID与启动前一致。3个临时依赖符号链接已移除；原有 `.codex-out/` 保留。隔离runtime schema及合成运行捕获保留审计。5份代码/测试/manifest冻结散列未漂移，`git diff --check`通过。

manifest原119组的原文本、顺序和值保持不变，仅末尾增加 `title_selection_and_child_runs`，现在120组。证据见 `manifest-proof.json`、`final-cleanup-proof.json`、`frozen-source-hashes.json`、`final-verification.json`。

证据目录：`tasks/platform-capability/title-selection-and-child-runs.evidence/`。未执行commit/push、主服务重启、SSH或技能发布。

## Claude 收尾决定（两条冲突断言）

- 选中原件"制度.pdf"和上传副本"制度(1).pdf"后说《制度》：**保持歧义并请用户选择**（沿用 #889 之前的既有契约）。重新上传的副本内容可能与原件不同，不能静默挑一个。实现：精确全名与"已选择时的副本别名"同一层竞争；Codex 新增的 test_exact_full_name_precedes_selected_upload_alias 相应改为 test_selected_upload_copy_competes_with_exact_full_name。
- 同时存在"处方管理办法.pdf"与"部门-处方管理办法.pdf"时说《处方管理办法》：**精确全名优先，直接绑定前者**。用户写出的完整标题就是他要的那份；去类别前缀只在没有精确命中时兜底。#889 当时由 Codex 写的断言 test_bare_exact_title_competes_with_prefixed_short_title_candidates 改为 test_bare_exact_title_wins_over_prefixed_short_title。
- 复测：test_selected_copy_title、test_composable_review_fix_scope、test_chat_pasted_content_followups（后端部分）、test_title_selection_and_child_runs、test_agent_runtime_contract_inventory 共 54 项全过。另两项路由诊断与能力详情 DOM 失败已由 #890 修复，合并主干后带入。

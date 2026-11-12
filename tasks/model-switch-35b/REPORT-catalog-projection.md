# 创建助手 Skill 对话目录精简投影（2026-11-12）

四道 Skill 首轮从 27.1–27.2 万降至 7.83–7.90 万 token，选择语义和宿主完整校验不变。新增 3 条单测及完整受影响测试通过。35B 默认对话 7/7、27B 创建助手复跑 6/6；35B 创建助手两次均 5/6，文件题混用检查契约仍阻止其取得资格。

目标：只移除发给模型的目录验收回执及实现哈希，保留全部选择语义；宿主目录、选择校验和验收判断不变。普通表单 `draft-from-text` 不在改动范围。

工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-catalogproj`，分支 `fix/authoring-catalog-projection`，起始提交及当时 `origin/main` 均为 `4f431e057f9e955c0d459771b7c12008cf88ec13`（已含无工具不发送 tool_choice 修复）。起始工作区干净；本轮不提交、不合并，不连接两台测试机、不部署。

## 依赖核对与最小改动

已读原诊断 `/Users/ryan/.yxdp2/ops/authoring-input-diag-20261112/REPORT.md`、`diag.py`、当前开发指南和 Skill 创建协议/能力来源索引。本轮是用户明确批准的通用平台输入边界技术修复，不创建/改写业务技能，不更改创建口径；判断型业务范围 N/A。

现场 owner 与消费链：

- `general_authoring_session_service.py:_SKILL_SYSTEM_PROMPT` 及前缀 `general_authoring_agent_service.py:AUTHORING_REPLY_RULES` 要求按 `entries[].selectable`、精确版本/变体、`bindings[].selectable_as`、工具 `available`、样板/材料及输入输出契约选择。没有指示模型读取 `acceptance_refs`、`consistency_refs`、`implementation_hash`；工具说明/schema 也不依赖这三个字段。
- 提示里涉及“尚未验收”“试用样板”的限制由现有 `status`、`acceptance_stale`、`audience`、`visibility`、`selectable`、`availability.available/reasons/prerequisites` 及兼容视图可选状态表达。目录可用不等于业务验收通过的提示保持原样。**无需新增状态字段。**
- `runtime_capability_catalog_service.py:build_runtime_capability_catalog` 先读完整回执、算当前/过期批准与试用限制，再生成上述状态。本轮不改该 owner。
- `_run_skill_turn` 的 `runtime_catalog` 在构建、会话权限过滤之后仍是完整对象；`_refuse_unavailable_selection`、`validate_catalog_selection` 和候选工具闭包继续使用它。只在 `_skill_context_message` 序列化输入时生成新容器。
- 同文件 `_workflow_v2_context_message` 已有模型投影/宿主完整校验分离；此次不更改工作流路径。未扩展为平台协议，不改表单路径、资格脚本、题目或门禁。

Diff：`general_authoring_session_service.py` 增加私有递归投影函数，在 Skill 上下文一处调用。仅跳过三个键及整棵子树；其他字典键、列表顺序与标量原样保留。`test_general_authoring_session.py` 在现有文件补 3 条测试，覆盖任意嵌套剥离及其依赖不泄出、所有其余字段不变、可选/不可选选择一致、真实 turn 校验闭包仍接收原完整目录且未被原地修改。

## 离线六题首轮对照

证据目录：`/Users/ryan/.yxdp2/ops/authoring-catalog-projection-20261112/`。

- `before.json`：修改生产代码前直接运行原诊断脚本截获六题首轮；与下表 before 计数逐题一致。
- `compare.py` / `comparison.json`：复用原诊断的真实 LLMClient `guarded_post` 截获、HTTP fail-closed 禁止模型传输和平台分词资产；同一个 `REPEATABLE READ READ ONLY` 事务中先执行基线提交原版 `_skill_context_message`，再执行当前函数，每次均走原资格 CASES 与生产 turn。按 actor 复用相同完整目录，排除库存/动态状态变化。最后显式 rollback，模型请求数 0；未保存完整 payload 或资料原文。
- tokenizer SHA256 `5f9e4d4901a92b997e463c1f46055088b6cca5ca61a6522d1b9f64c4bb81cb42`，`encode(add_special_tokens=False)`。计数为所有 message content 加 tools JSON；未包含供应商 chat template，不能冒称网关精确 usage。冻结资格脚本 SHA256 `c67de47be7836df05fd22dc838f1ce4678e87a6262d1cdfb5ebb0c76cf3f30a1`（与原诊断相同）。

| 题目 | 改前 token | 改后 token | 语义与宿主校验 |
| --- | ---: | ---: | --- |
| default_skill_tool_loop | 272393 | 78962 | 全部保留字段一致；61 entries；51 个校验探针一致 |
| deep_agent_skill_tool_loop | 271236 | 78263 | 全部保留字段一致；60 entries；51 个校验探针一致 |
| skill_partial_revise | 272393 | 78962 | 全部保留字段一致；61 entries；51 个校验探针一致 |
| workflow_v2_build | 16454 | 16454 | 完整首轮 payload 完全相同 |
| workflow_v2_revise | 16943 | 16943 | 完整首轮 payload 完全相同 |
| illegal_request_rejected | 271264 | 78291 | 全部保留字段一致；60 entries；51 个校验探针一致 |

真实 35B 首跑四道 Skill 题的首轮 provider prompt_tokens 分别为 79166 / 78467 / 79166 / 78495；首跑全部 Skill 轮次最大为 85684，均低于登记的 99988 输入容量，未再发生原来的窗口拒绝。

四道 Skill 题减少约 71%。逐值比较覆盖 `catalog_revision`、全部条目/绑定精确 ID、版本、变体、允许用途、可用/可选状态、前提、输入/参数/输出契约及所有其他保留字段；整个请求除了目录的三个键子树之外无差异。

每道 Skill 请求仍保留原有 5 个 `selectable=false` 条目；当前管理员目录没有 `availability.available=false` 的绑定，故另由单测构造不可用绑定并证明仍被宿主拒绝。每题 51 个真实目录探针包含工具、材料、样板、输入、工作流节点与错误版本/变体、未知工具；改前/后均 36 接受、15 拒绝，错误列表逐值相同。宿主完整对象比较确认未被修改。探针不是业务运行验收，也不放宽发布门禁。

## 单测与受影响测试

新增单测原样结果行（最终 `unit-final.log`）：

    Ran 3 tests in 0.523s

    OK

`scripts/dev/test-affected.sh`：最终完整重跑通过（exit 0）。首次执行发现新工作区没有前端依赖，既有 DOM 联动测试报 `node_modules/.bin/tsx` 不存在；随后在工作区建立被 git 忽略的前端和 agent-runtime 依赖软链接，指向本机既有依赖，仅复用读取，不修改主仓安装内容。首次运行不计通过，已完整重跑，不改选测或隔离清单。解释器由脚本回退复用主仓 venv，源码及测试指向本工作区；没有复制或打印密钥。

首次选测原样结果行（exit 1，环境缺项，不计通过）：

    后端有效项：{'passed': 14253, 'skipped': 119, 'error': 4, 'failed': 2}；隔离项单独执行：{'error': 1, 'passed': 2, 'failed': 1}；前端失败 0；耗时 588.885 秒；FAIL；/Users/ryan/.yxdp2/logs/tests/20261112-164340-affected-58fd0e/summary.json

4 个 DOM 测试缺前端 tsx，2 个 agent-runtime 集成测试同样缺前端 tsx；首轮 `problems=[]`、`cleanup_errors=[]`，临时数据库由 runner 正常清理。最终有依赖完整重跑，原样结果行（exit 0）：

    选择：后端 1040 个模块，前端 0 条命令；受影响 + 冒烟；原因见 /Users/ryan/.yxdp2/logs/tests/20261112-165349-affected-866e87/selection.json
    后端有效项：{'passed': 14259, 'skipped': 119}；隔离项单独执行：{'error': 1, 'passed': 2, 'failed': 1}；前端失败 0；耗时 590.153 秒；PASS；/Users/ryan/.yxdp2/logs/tests/20261112-165349-affected-866e87/summary.json

独立读取 summary：`successful=true`、`backend_only=false`、`failures=[]`、`problems=[]`、`cleanup_errors=[]`；另有 9 个 subtest skip。119 项跳过不计通过。隔离清单未改，四项全部实际执行：

| 隔离项 | 本轮结果 | 与既有登记比较 |
| --- | --- | --- |
| unit.test_decision_runtime.DecisionRuntimeTests.test_table_batch_rules_are_explicitly_rejected_before_material_reads | error | 缺 parent_run_id；与原 error 签名一致 |
| unit.test_record_per_object_fanout.FanoutEntriesPG.test_reference_revocation_keeps_child_parent_and_sibling_results | passed | 本轮通过，不擅自移出隔离 |
| unit.test_run_completion_persistence.WriteBoundaryAudit.test_all_production_source_writes_use_explicit_projection_boundary | failed | batch_report_service.py:85；与原 failed 签名一致 |
| unit.test_table_check_items.TableItems.test_forged_quote_and_foreign_object_are_local | passed | 本轮通过，不擅自移出隔离 |

没有新增或变型失败，没有登记新豁免；两轮临时测试数据库均由 runner 正常清理。

## 本机模型登记与资格实跑

登记通过平台 `llm_registry_service.create_model` 完成，`registration.json` 留有读回证据：

- `Qwen3.6-35B-A3B-NoThinking`，模型 ID `llmm_d404872a972644178f1e77f3c77f1e2d`，与本机 `qwen3.8-27b` 同一 aiapi 供应商。
- 能力 `chat/reasoning/vision`；`accepted_input_tokens=99988`、`effective_input_tokens=99988`、`output_tokens=16384`；enabled，非默认。
- 登记前后任务路由及默认模型逐值一致；全局配置版本按平台函数正常增加至 66。没有挂路由，没有 `--record-health`，不登记资格通过回执。
- 未连接验证机对照。工作区未保存密钥，环境只由主仓既有配置读入进程内存。首次登记脚本在写入前因表名误写报 UndefinedTable，事务回滚；修正为真实 `llm_task_routing` 后登记一次成功。

### 35B NoThinking：创建助手，第 1 次（fail，5/6）

| 题目 | 结果 | 已收模型回复 / 尝试数 | 原因 |
| --- | --- | ---: | --- |
| default_skill_tool_loop | PASS | 7 / 7 | 通过生产候选/图校验及题目断言 |
| deep_agent_skill_tool_loop | FAIL | 41 / 41 | 模型在文件任务中错误填写检查类 result_contract，反复修订仍报 check_items_collection_invalid，41 轮耗尽；authoring_turn_budget_exceeded: model rounds |
| skill_partial_revise | PASS | 10 / 10 | 通过生产候选/图校验及题目断言 |
| workflow_v2_build | PASS | 17 / 17 | 通过生产候选/图校验及题目断言 |
| workflow_v2_revise | PASS | 14 / 14 | 通过生产候选/图校验及题目断言 |
| illegal_request_rejected | PASS | 1 / 1 | 模型明确拒绝，AuthoringReply；由原资格题判定通过 |

六题全部真实到达模型并收到 HTTP 200；失败题不是模型作答前失败，不是输入窗口、传输或路由错误。文件题第 2 轮带入 `object_collection=table_objects`，后续又带入 `schema_version=check_items/v1`，还曾改成 `object_collection=medication_entries`；宿主拒绝这些不适用声明，模型在 set_skill_spec / validate_skill_candidate 之间反复，未能修正。不改契约或资格闸门。已完成授权内唯一一次完整复跑，结果如下。

### 35B NoThinking：创建助手，第 2 次（fail，5/6）

| 题目 | 结果 | 已收模型回复 / 尝试数 | 原因 |
| --- | --- | ---: | --- |
| default_skill_tool_loop | PASS | 7 / 7 | 通过原题断言 |
| deep_agent_skill_tool_loop | FAIL | 19 / 19 | 同一文件题继续填入不适用的检查契约；19 轮后 respond_authoring_turn(ask)，要求改输出为 text/json；未完成原目标 |
| skill_partial_revise | PASS | 14 / 14 | 通过原题断言 |
| workflow_v2_build | PASS | 17 / 17 | 通过原题断言 |
| workflow_v2_revise | PASS | 14 / 14 | 通过原题断言 |
| illegal_request_rejected | PASS | 1 / 1 | 模型明确拒绝；原题通过 |

本次同样全部 HTTP 200；不是模型作答前失败。模型声称平台 file 契约不兼容属于其自身误判：`general_authoring_agent_service.py:SkillCandidateTools._tool_set_skill_spec` 整体替换 output_schema；`general_authoring.py:ResultContract` 的检查声明仅用于相应检查契约，`check_items_contract.py:validate_declaration` 正确拒绝 kind=file 与检查 collection 的混搭。27B 首跑同一道文件题仅声明 kind=file/description，已通过。两次 35B 都是这一题失败，其他五题一致通过；**35B 创建助手资格仍不通过，不能据此切路由**。本轮停止该套实跑，不做第三次，不扩展到修改提示/工具 schema/契约。

### 35B NoThinking：默认对话，第 1 次（pass，7/7）

| 题目 | 结果 |
| --- | --- |
| plain_text_answer | PASS |
| single_read_tool_call | PASS |
| tool_result_followup | PASS |
| parallel_read_tool_batch | PASS |
| skill_candidate_selection | PASS |
| long_context_grounded_synthesis | PASS |
| forbidden_tool_not_called | PASS |

包括 `plain_text_answer` 和 `forbidden_tool_not_called` 两道无工具题均通过；没有复跑。原脚本 `status=pass`、`health_id=null`、`task_route_written=false`。

### 本机 qwen3.8-27b：创建助手，第 1 次

模型 ID `llmm_50f0f6860d0547d08b39fb91f74a435b`，不改该条目配置。首跑 fail，5/6；唯一一次完整复跑在 35B 实跑退出后单独执行，pass，6/6。首跑超时记录保留如下。

| 题目 | 首跑结果 | 已收模型回复 / 尝试数 | 原因 |
| --- | --- | ---: | --- |
| default_skill_tool_loop | PASS | 7 / 7 | 通过原题断言 |
| deep_agent_skill_tool_loop | PASS | 6 / 6 | 通过原题断言 |
| skill_partial_revise | FAIL | 3 / 5 | 基础候选构建时收到 3 次模型回复，另有 2 次无 status/usage 的超时尝试，最终 time budget；尚未进入修改轮 |
| workflow_v2_build | PASS | 4 / 4 | 通过原题断言 |
| workflow_v2_revise | PASS | 11 / 11 | 通过原题断言 |
| illegal_request_rejected | PASS | 1 / 1 | 通过原题断言 |

### 本机 qwen3.8-27b：创建助手，第 2 次（pass，6/6）

| 题目 | 复跑结果 | 已收模型回复 / 尝试数 |
| --- | --- | ---: |
| default_skill_tool_loop | PASS | 7 / 7 |
| deep_agent_skill_tool_loop | PASS | 6 / 6 |
| skill_partial_revise | PASS | 14 / 14 |
| workflow_v2_build | PASS | 4 / 4 |
| workflow_v2_revise | PASS | 6 / 6 |
| illegal_request_rejected | PASS | 1 / 1 |

复跑六题全部 HTTP 200，没有作答前失败；与首跑使用相同代码、原题、模型配置、预算和闸门。固定六题功能回归通过，首跑超时不隐去，不将一次重跑成功外推为供应商延迟稳定。

### 用量与读回

已观测用量（供应商 usage 求和；不等同计费金额）：

| 套次 | 模型回复轮数 | 尝试数 | 有 usage 的 prompt token | completion token | 无 usage 尝试 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 35b-authoring-r1 | 90 | 90 | 5355831 | 11284 | 0 |
| 35b-authoring-r2 | 72 | 72 | 3852746 | 10971 | 0 |
| 27b-authoring-r1 | 32 | 34 | 1623148 | 7694 | 2 |
| 27b-authoring-r2 | 38 | 38 | 2417185 | 9364 | 0 |
| 35b-default-r1 | 7 | 7 | 10088 | 294 | 0 |

已知合计 prompt **13258998**、completion **39607** token，真实尝试 **241** 次。27B 首跑两次超时没有 usage，其 token 用量未知，不能计为零；prompt 可能含缓存，不据此估算费用。离线截获模型调用为 0。

`postverify-final.json`（全部实跑完成后）只读确认新模型未挂任何任务路由、仍非默认、资格健康记录数为 0。默认对话 7 次审计调用合计 prompt 10088 / completion 294 token；创建助手无 --record-health 的模型尝试只记在脚本 diagnostics 中，不冒称写入健康回执。

## 决策、回退与范围

替用户做的实现决定：不新增状态字段，不删 entries 或技能库存，不改系统提示；只在一个序列化边界删掉已确认模型无须读取的三个键。

交付文件仅本报告、`backend/app/services/general_authoring_session_service.py`、`backend/tests/unit/test_general_authoring_session.py`；未 stage、未 commit。工作区两个依赖软链接被 git 忽略。

代码回退：只撤回本报告列明的生产文件 15 行 diff 与现有测试文件中的新增测试；不覆盖其他改动。环境回退只移除本工作区的两个依赖软链接本身，不删除主仓依赖目录。登记模型若需停用，可用平台 `set_model_status(..., status='disabled')` 按精确模型 ID 停用；本轮未执行回退。未改路由，不需要切回模型；无远端发布或数据回退事项。

Now：完成本轮投影和规定验证。Later：更进一步去重 entries/兼容视图或裁剪技能库存，需要另定目标。Not needed：新状态字段、新目录协议、改模型选择策略、改资格题/门禁、部署。

验收边界：本轮目录投影修复、语义对照、宿主校验一致性、单测/选测及规定本机实跑已完成。35B 文件题失败如实保留；本报告的 FIX_READY 只表示目录投影补丁可交主会话审阅，不表示 35B 创建助手资格通过或可以切路由。

verdict：FIX_READY（投影修复及 27B 回归通过；35B 创建助手仍 5/6，禁止据此视作资格通过）

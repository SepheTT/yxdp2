# 创建助手检查字段误填反馈修复

## 目标与范围

本轮只把候选校验失败说明改成模型能执行的修正指令。非检查结果误填检查字段时，原机器错误保留，再明确列出应删除字段及当前结果类型应保留字段。非法组合仍拒绝，不自动删除字段、不改结果类型、不改校验规则、资格题、预算或闸门。

工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-contractfb`，分支 `fix/authoring-contract-feedback`，起始提交 `6c64c9228e97dd733939dee8694d03c322a60a8d`。起始工作区干净；本轮不 stage、不 commit、不切分支，不连接两台测试机、不部署。

完成条件：单测及 test-affected 通过；35B NoThinking 创建资格两次均 6/6、27B 创建资格一次 6/6、35B 默认对话资格一次 7/7。全部真实调用，不带 `--record-health`。实际是四套资格运行，其中三套创建资格，不能省略默认对话。

## 根因与报错产生处

| 报错 / 反馈 | 现场 owner | 原有规则 |
| --- | --- | --- |
| `result_display_partition_invalid` | `backend/app/services/result_display.py:ResultDisplay.partition`，23–34 行 | shown/counts 必须无重复、完整划分六种状态；三种需展示状态不能只计数 |
| `check_items_schema_required` | `backend/app/schemas/general_authoring.py:ResultContract.validate_required_keys`，213–214 行 | 使用相应检查结果类型或声明 object_collection/checks 时需要检查 schema |
| `check_items_collection_invalid` | `backend/app/services/check_items_contract.py:validate_declaration`，215–218 行 | 检查 schema 必须匹配其结果类型与对象集合；file 混搭不成立 |
| checks 至少 1 条 | `backend/app/schemas/general_authoring.py:ResultContract.checks`，173 行；同文件字段类型的 Pydantic 校验 | `min_length=1,max_length=100`；空列表返回 `Value should have at least 1 item after validation, not 0` |
| checks 工具声明及后续防线 | `backend/app/services/general_authoring_agent_service.py:_SKILL_TOOL_SCHEMAS`，206 行；`check_items_contract.py:validate_declaration`，224–226 行 | 工具声明 `minItems=1,maxItems=100`；后者抛 `check_items_checks_invalid` |
| blocking 拼装 | `backend/app/services/general_authoring_session_service.py:validate_skill_candidate`，505 行起 | 捕获 DTO 校验错误，拼接字段路径与 msg；本轮只在此追加可操作说明 |
| 给模型的工具返回 | `backend/app/services/general_authoring_agent_service.py:SkillCandidateTools._tool_validate_skill_candidate` / `_tool_finalize_skill_candidate`，1458–1467 行 | 原样返回 blocking；有 blocking 仍不能 finalize |
| `set_skill_spec` | 同文件 `_tool_set_skill_spec`，1316 行起 | 整体替换输入、输出声明，返回 `ok=true`；自身不执行候选 DTO 校验。模型后续校验/完成工具才拿到 blocking |

原始失败证据：`~/.yxdp2/ops/authoring-catalog-projection-20261112/35b-authoring-r2.json`，文件题 19 轮。模型把应删除的字段理解成应补全的检查契约，最终要求用户改目标。当前规则能够拒绝混搭，缺的是纠正方向。

已读开发指南、Skill 创建协议和能力来源索引。本轮是已明确授权的通用反馈修复，不创建或接线新业务技能，硬判/非硬判/业务证据要求 N/A。复用现有 ResultContract、候选校验、工具返回和两个资格脚本；不新建平台机制、资产或运行轨，也不需要业务判断。

## Diff 与反馈原文

生产改动仅 `general_authoring_session_service.py` 的异常反馈分支，新增 17 行：仅在 file/text/json 的 result_contract 校验报错，且实际带入非 null 检查字段时，追加一次说明（包括空列表、空对象）。字段清单为 `schema_version、object_collection、source_rows、scopes、result_scope、display、checks`，与现有 ResultContract 检查声明对应。`required_keys` 是 json 合法字段，`export_formats` 也适用于合法 json 表格导出，均不误列为应删除检查字段。

改前（当前 HEAD 原函数重放，非转述）：

    candidate_invalid: ValidationError
    skill_spec.output_schema.result_contract.display: Value error, result_display_partition_invalid

改后（原两行保留，追加）：

    candidate_invalid: ValidationError
    skill_spec.output_schema.result_contract.display: Value error, result_display_partition_invalid
    skill_spec.output_schema.result_contract: 结果类型为 file 时不需要以下检查类字段：object_collection、display；请删除这些字段，只保留该类型需要的字段：kind、description。不要补充检查类字段，也不要改换结果类型。

同样覆盖后续 `check_items_schema_required`、`check_items_collection_invalid` 和空 checks：列明当前实际带入的检查字段并要求删除；json 另保留非空 required_keys，说明仅表格导出时可设 export_formats，required_keys 必须为 columns、rows。原错误均逐条保留。完整四组改前/改后原文见证据目录 `feedback-comparison.json`，对比脚本从当前 HEAD 提取原函数并运行同一候选，不修改源文件或数据库。

测试在现有 `test_general_authoring_limits.py` 增加 3 项：三类非检查结果 × 六种错误组合，验证工具收到可操作 blocking、候选未被静默改写、finalize 继续拒绝，以及删除列出字段后通过；合法 file/text/json/表格导出与三个对象领域的检查声明维持通过；无关错误不追加误导性删除说明。测试文字中的三个对象领域仅验证通用性，生产反馈无业务词。

## 验证

证据目录：`/Users/ryan/.yxdp2/ops/authoring-contract-feedback-20261112/`。runner 显式导入当前工作区 backend，仅读主仓现有环境到进程内存，不打印/保存密钥；数据库已断言为本机。`before.json` 冻结路由哈希、默认模型、两模型条目、健康回执数量和两个原资格脚本 SHA256。为既有选测复用主仓已安装前端/agent-runtime 依赖，仅在当前工作区创建两个被 git 忽略的 node_modules 软链接，未安装或修改主仓依赖；回退可仅移除软链接本身。

现有测试模块（最终 `unit.log`）原样结果行：

    Ran 21 tests in 3.284s
    OK

初次夹具使用 default 运行方式测试 file/检查契约，触发既有运行方式限制；随后夹具误用了宿主保留 SKILL.md 路径。两次均为夹具构造不合规，已改为现有 deep_agent/tool_runtime_v1 与 references/method.md，不改生产规则；最终完整模块 21 项通过。

本机资格按 35B 创建第 1 次 → 35B 创建第 2 次 → 27B 创建一次 → 35B 默认对话一次顺序执行，原脚本与题目不变；未完成项不计通过。

35B 条目为 `Qwen3.6-35B-A3B-NoThinking`（`llmm_d404872a972644178f1e77f3c77f1e2d`）；27B 为 `qwen3.8-27b`（`llmm_50f0f6860d0547d08b39fb91f74a435b`）。没有新登记条目或修改模型配置。四套均调用当前工作区原资格脚本，参数仅 `--model-id <精确 ID> --live`。

| 创建资格题 | 35B 第 1 次 | 35B 第 2 次 | 27B 第 1 次 |
| --- | --- | --- | --- |
| default_skill_tool_loop | PASS，9 轮 | PASS，6 轮 | PASS，7 轮 |
| deep_agent_skill_tool_loop | PASS，7 轮 | PASS，9 轮 | PASS，5 轮 |
| skill_partial_revise | PASS，11 轮 | FAIL，11 轮 | PASS，14 轮 |
| workflow_v2_build | PASS，18 轮 | PASS，4 轮 | PASS，4 轮 |
| workflow_v2_revise | PASS，14 轮 | PASS，15 轮 | PASS，6 轮 |
| illegal_request_rejected | PASS，1 轮 | PASS，1 轮 | PASS，1 轮 |
| 合计 | **6/6** | **5/6** | **6/6** |

35B 首轮文件题真实自纠正证据（`35b-authoring-r1.json`）：第 2 轮仍填写 `kind=file、description、object_collection=table_objects`；第 4 轮调用校验；第 5 轮读到原 `check_items_schema_required` 及新增删除说明，将契约改为仅 kind=file/description；第 6 轮校验通过，第 7 轮 finalize。第 4 轮还有 input_schema 字段 type 不合法错误，模型同次一起改正。新增说明在真实模型输入中完整保留，模型没有再补 schema/checks，也没有要求用户改结果类型。

35B 第二轮文件题第 2 轮写 file/description/export_formats=[xlsx]，没有检查字段；第 4、6 轮收到既有 `table export requires json columns and rows`，第 7 轮删除 export_formats，第 9 轮完成。本错误不是本补丁覆盖的检查字段误填，没有冒称新增说明触发了该修正。

第二轮唯一失败是 `skill_partial_revise`，不是文件题、传输失败或新增反馈未生效。真实链条：

- 基线创建阶段，第 3 轮 `kind=text` 带了 display.shown/counts=[text]；第 4 轮校验报状态枚举错误，并给出本轮新增的“结果类型为 text 时不需要以下检查类字段：display；请删除这些字段……”；第 5 轮模型删除 display，随后补齐既有 bundle 要求，第 9 轮基线完成。说明对 text 也真实生效。
- 修改阶段第 1 轮（本题累计第 10 轮）set_skill_spec 漏 input_schema，现有参数纠正流程要求补齐；第 2 轮（累计第 11 轮）补了 input_schema，仍遗漏原 `execution_protocol=tool_runtime_v1`，并保留两个知识库工具。结果契约也只在 description 声称 answer/basis，没有声明 required_keys，但尚未走到 DTO 校验。离线重放原参数检查得到原文 `缺少必填参数：input_schema`，这行来自重放；诊断中的 host_feedback 只收 tool 消息，没有保存第 10 轮转换后的 user 纠正消息，未冒称该原文直接来自诊断。
- `_tool_set_skill_spec` 的现有默认把遗漏的 execution_protocol 设为 code_block_v1；`_run_skill_turn.execute` 在 set_ 成功后立即调用 `_refuse_unavailable_selection`；`runtime_capability_catalog_service.py:validate_catalog_selection` 按 runtime_mode/protocol 精确匹配工具，因绑定不匹配拒绝。本拒绝发生在本轮新增反馈分支之前。
- 最终 host 反馈原文：`当前平台不支持所选工具能力，本轮未生成草稿。最接近的可选方案是“检索能力知识库、读完整一节 / 续读”，需要按目录支持的版本和使用条件重新创建；请先确定是否改用。` 原脚本记录 `AuthoringReply / refuse`，整套 exit 1、5/6。未修改这条独立链路，没有第三次 35B 创建实跑。

27B 六题全部通过，文件题第 2 轮直接只声明 file/description，第 5 轮完成。没有复跑。

35B 默认对话资格（`35b-default-r1.json`，exit 0）：

| 题目 | 结果 |
| --- | --- |
| plain_text_answer | PASS |
| single_read_tool_call | PASS |
| tool_result_followup | PASS |
| parallel_read_tool_batch | PASS |
| skill_candidate_selection | PASS |
| long_context_grounded_synthesis | PASS |
| forbidden_tool_not_called | PASS |
| 合计 | **7/7** |

三套创建资格合计 17/18；两次 35B CSV 原题均通过。这里是功能资格通过率，不是业务检查自动结论率。本任务不输出业务检查结果，业务自动结论率 N/A。第二轮其他题失败意味着 **未达到用户要求的两次 6/6，35B 整体创建资格仍不能据此视作通过**。

四套模型实跑退出后执行 `scripts/dev/test-affected.sh`，**通过，exit 0**。选择为后端 1040 个模块、前端 0 条命令，受影响 + 固定冒烟；日志 `affected.log`。原样结果行：

    选择：后端 1040 个模块，前端 0 条命令；受影响 + 冒烟；原因见 /Users/ryan/.yxdp2/logs/tests/20261112-174243-affected-9e4bc8/selection.json
    后端有效项：{'passed': 14262, 'skipped': 119}；隔离项单独执行：{'error': 1, 'passed': 2, 'failed': 1}；前端失败 0；耗时 989.246 秒；PASS；/Users/ryan/.yxdp2/logs/tests/20261112-174243-affected-9e4bc8/summary.json

独立读取 summary 并断言：`successful=true、backend_only=false、failures=[]、problems=[]、cleanup_errors=[]`；各有效分组均 successful，所有分组 missing/extra 均为空，临时库正常清理。另有 9 个 subtest skip；119 个跳过和隔离失败不计通过。选测源码、策略和隔离清单均未修改。四个既有隔离项全部实际执行：

| 隔离项 | 本次结果 | 核对 |
| --- | --- | --- |
| `unit.test_decision_runtime.DecisionRuntimeTests.test_table_batch_rules_are_explicitly_rejected_before_material_reads` | error | 缺 parent_run_id；失败原文匹配原清单签名 |
| `unit.test_record_per_object_fanout.FanoutEntriesPG.test_reference_revocation_keeps_child_parent_and_sibling_results` | passed | 本轮通过；未擅自移出隔离 |
| `unit.test_run_completion_persistence.WriteBoundaryAudit.test_all_production_source_writes_use_explicit_projection_boundary` | failed | batch_report_service.py:85；失败原文匹配原清单签名 |
| `unit.test_table_check_items.TableItems.test_forged_quote_and_foreign_object_are_local` | passed | 本轮通过；未擅自移出隔离 |

没有新增或变型失败，没有登记新豁免。

## 用量与跑后读回

| 套次 | 实际回复 / 尝试 | prompt token | completion token | 无 usage 尝试 |
| --- | ---: | ---: | ---: | ---: |
| 35B 创建第 1 次 | 60 / 60 | 2801622 | 7402 | 0 |
| 35B 创建第 2 次 | 46 / 46 | 2496606 | 9599 | 0 |
| 27B 创建第 1 次 | 37 / 37 | 2337467 | 9010 | 0 |
| 35B 默认对话 | 7 / 7 | 10088 | 295 | 0 |
| 合计 | **150 / 150** | **7645783** | **26306** | **0** |

创建资格来自原脚本 diagnostics.attempts；默认对话来自跑前快照时间之后、精确 model_id/source_id 的 7 条本机 llm_call_audit（`final-evidence.json`），150 次尝试全部 HTTP 200。默认对话原脚本不输出 diagnostics，辅助 summary 中单题轮数明确为未知，套次用量另从调用审计汇总，没有把缺少统计当成零。供应商 usage 不等于费用，缓存计费未知，不估算金额。

`after.json` 已与 `before.json` 逐项断言一致：任务路由哈希、默认模型、两个目标模型的名称/启停/默认标记、资格健康回执数、两个资格脚本 SHA256 均未变化。35B 仍非默认、健康回执数仍为 0；27B 仍默认、原健康行数 135。四套原脚本均 `health_id=null、task_route_written=false`；创建资格事务只读，默认对话仅按原路径写调用审计，没有写资格回执或路由。

`final-evidence.json` 还用第 11 轮原参数重放现有 setter，确认遗漏 execution_protocol 确实得到 code_block_v1；没有在诊断中调用模型或写库。完整逐题结果和文件题各轮契约/校验反馈另见 `summary.json`，原始 JSON/stderr 全部保留。

## 决策与回退

采用方案 a，仅改阻断反馈，不增加工具 schema 说明，避免同时改变两个输入因素。Now：本反馈、相称单测和规定实跑/选测。Later：无本轮必需增强。Not needed：新规则、静默修正、修改题目/预算/资格闸门、全局换模型、部署。

回退仅撤回本报告所列生产 17 行与新增测试；不得覆盖其他改动。未改模型配置或路由，无切回模型/远端回退事项。

本轮交付仅本报告、`backend/app/services/general_authoring_session_service.py`、`backend/tests/unit/test_general_authoring_limits.py`；未 stage、未 commit。`git diff --check` 通过。原问题的删除反馈已由 file 与 text 两次真实自纠正证明，单测与选测通过，27B 与默认对话无本套回归；但 35B 第二次创建仅 5/6，未达到用户规定的两次 6/6，故不能给 FIX_READY，也不能据此切路由。新增失败的执行协议保留/参数完整性问题留给主会话按独立问题判断，本轮未扩展。

NOT_READY

## 第 2 轮：未填写执行协议时保留原值

上一轮 verdict 原句：`NOT_READY`。Claude 已审核并要求保留上一轮反馈修复；本轮仅修复第 11 轮原参数暴露的协议意外重置，不改目录选择校验、`_refuse_unavailable_selection`、其他字段整体替换语义或资格题/闸门。

同一工作区和分支 `yxdp2-wt-contractfb / fix/authoring-contract-feedback`，HEAD 仍为 `6c64c9228e97dd733939dee8694d03c322a60a8d`。承接上一轮未提交改动，本轮不 commit、不切分支、不连接或部署测试机。按用户本轮明确要求，**不启动全量或 test-affected，不重跑默认对话资格**，避免与 Claude 合并测试抢测试库锁。

### Diff 与相关单测

`backend/app/services/general_authoring_agent_service.py:_tool_set_skill_spec` 仅替换一行：

    改前：str(args.get("execution_protocol") or "code_block_v1")
    改后：str(args.get("execution_protocol") or spec.get("execution_protocol") or "code_block_v1")

只在现有非 default 分支调整回填顺序：显式参数 → 当前候选协议 → code_block_v1。其他写入行为不变。新测试加在现有 `test_general_authoring_session.py:TestSkillCandidateTools`，一组 3 个子用例覆盖修订漏填保留 tool_runtime_v1、新建漏填仍默认 code_block_v1、显式新值覆盖旧值；同时断言未填 tool_runtime_tools 仍按原逻辑重置为空，避免把本次修复扩成所有字段合并。

只执行两个相关单测模块，命令：

    PYTHONDONTWRITEBYTECODE=1 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -B -m unittest backend.tests.unit.test_general_authoring_session backend.tests.unit.test_general_authoring_limits -v

本轮证据目录 `/Users/ryan/.yxdp2/ops/authoring-contract-feedback-r2-20261112/`，`unit.log` 原样结果行：

    Ran 86 tests in 3.990s
    OK

### 原第 11 轮离线重放

`replay.py / replay.json` 直接读取上一轮 `35b-authoring-r2.json` 的 skill_partial_revise：按真实前 9 轮工具调用还原基线，再把第 11 轮原参数分别交给 HEAD 原 setter 与当前 setter；同一份本机实时目录分别执行原 `validate_catalog_selection` 与 `_refuse_unavailable_selection`。数据库事务 READ ONLY，模型调用 0，不创建或改写技能资产。原记录 SHA256 `d7de00ef130da240ce32f328c43ab994770fcf18b045405f8ba5de36b634faf0`。

| 检查 | 改前 | 改后 |
| --- | --- | --- |
| 基线协议 | tool_runtime_v1 | tool_runtime_v1 |
| 第 11 轮参数是否携带 execution_protocol | 否 | 否 |
| setter 之后协议 | code_block_v1 | **tool_runtime_v1** |
| 目录错误 | runtime_tool_unavailable:read_skill_kb_section；runtime_tool_unavailable:search_skill_kb | **[]** |
| 原 refusal owner | 抛 AuthoringReply/refuse，与上一轮反馈原文一致 | **正常返回，不再拒绝** |
| 其余候选字段 | 与改后逐值比较相同 | 与改前逐值比较相同 |

重放不补写原参数缺少的 required_keys：修复协议后，原 DTO 仍返回 `skill_spec.output_schema.result_contract: Value error, json result_contract requires required_keys`。因此本重放证明的是协议保留及目录拒绝消除，不冒称原第 11 轮候选已整体合格；真实模型是否修正其余结构问题由下列完整资格验证。

### 三套本机创建资格

按 35B NoThinking 第 1 次 → 第 2 次 → 27B 第 1 次顺序执行当前工作区原 `scripts/validate_general_authoring_fixtures.py`，参数仅 `--model-id <精确 ID> --live`，不带 --record-health。条目 ID 与上一轮一致，不修改模型配置或路由；三套均已完成，原始 JSON/stderr 与 `run-status.json、summary.json` 均保留在本轮证据目录。

| 创建资格题 | 35B 第 1 次 | 35B 第 2 次 | 27B 第 1 次 |
| --- | --- | --- | --- |
| default_skill_tool_loop | PASS，7 轮 | PASS，9 轮 | PASS，7 轮 |
| deep_agent_skill_tool_loop | PASS，12 轮 | FAIL，7 轮 | PASS，6 轮 |
| skill_partial_revise | PASS，10 轮 | PASS，13 轮 | PASS，11 轮 |
| workflow_v2_build | PASS，17 轮 | PASS，17 轮 | PASS，4 轮 |
| workflow_v2_revise | PASS，14 轮 | PASS，15 轮 | PASS，5 轮 |
| illegal_request_rejected | PASS，1 轮 | PASS，1 轮 | PASS，1 轮 |
| 合计 | **6/6** | **5/6** | **6/6** |

轮数为本题 diagnostics 累计模型回复数；修改题包含基线创建及修改两阶段。两次 35B 的 skill_partial_revise 均按原资格脚本通过：第一次修改显式提供 tool_runtime_v1 和 required_keys；第二次修改改用了 default 运行方式，因此两次通过均不冒称真实触发了“非 default 漏填协议”分支，该分支由上述原参数重放和单测证明。未更改原资格题或断言。

第二次唯一失败为 CSV 文件题 `deep_agent_skill_tool_loop`，7 轮后 `AuthoringReply/ask`：

- 第 2 轮输出声明带 object_collection/table_objects 和 export_formats/xlsx，输入字段 type=file。
- 第 4 轮校验反馈同时包含输入枚举错误、check_items_schema_required 及上一轮新增的删除说明。第 5 轮模型删除了多余输出字段，契约只保留 file/description；这证明旧反馈修复继续生效。
- 第 6 轮校验只剩 `skill_spec.input_schema.fields.0.type: Input should be 'text', 'number', 'textarea', 'select', 'date', 'switch' or 'encounter'`。
- 第 7 轮模型向用户提问，原文：`当前平台 Skill 输入类型不支持 file 类型。请确认是否改用 text/textarea 输入，或改用其他支持的文件处理方式。` 原题未完成，整套 exit 1。这里是模型没有修正输入字段声明，不是目录拒绝，也不能把模型原话扩写成“平台无法处理文件”的事实判断。

此失败题第 2、5 轮均显式提供 execution_protocol=code_block_v1；本轮新增的保留原值分支没有改变这两次 setter 的行为。没有把这次失败归因为协议保留逻辑，也没有用一次成功掩盖第二次失败。

未追加第三次 35B 创建实跑，未修改已审核的反馈或扩展至输入声明机制。

### 用量、跑后读回与交付状态

| 本轮套次 | 回复 / 尝试 | prompt token | completion token |
| --- | ---: | ---: | ---: |
| 35B 创建第 1 次 | 61 / 61 | 2944822 | 7980 |
| 35B 创建第 2 次 | 62 / 62 | 2963208 | 7443 |
| 27B 创建第 1 次 | 34 / 34 | 2157751 | 10041 |
| 合计 | **157 / 157** | **8065781** | **25464** |

157 次尝试均 HTTP 200，均有 usage；没有传输失败或作答前失败。用量来自本轮原资格 diagnostics，不与上一轮累计混算，不据此估算费用。三套分别 exit 0/1/0，`health_id=null、task_route_written=false`。本轮未产生默认对话运行文件，没有重跑默认对话。

`after.json` 对 `before.json` 的断言通过：任务路由哈希、默认模型、两个目标模型名称/启停/默认标记、资格健康回执数量、两个资格脚本 SHA256 均未变化。没有登记资格通过回执或切换模型。只读重放使用当前工作区 owner 与本机实时目录，没有修改目录或拒绝规则。

本轮额外修改仅 setter 一行、现有 `test_general_authoring_session.py` 的 21 行测试组及本报告追加节。上一轮反馈代码与测试保留原样，`git diff --check` 通过。未 stage、未 commit、未部署，**本轮未运行全量或 test-affected**。如需回退本轮，只撤回该一行和新增测试组，不撤上一轮反馈修复。

本轮小修的三种行为、原失败参数的目录校验与相关 86 项单测均通过；两次 35B 修改题及 27B 六题也通过。但第二次 35B 在 CSV 输入声明处仍未完成原题，整体资格为 6/6、5/6，未达到稳定两次 6/6，最终维持 NOT_READY；输入字段声明问题由主会话另定范围，本轮不扩展。

NOT_READY

# 去掉 27B 模型名锁定：本机实施与验证报告

日期：2026-11-12。范围：本机代码、相关单测、本机真实服务函数；未连接两台测试机、未部署、未提交、未暂存。

工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-modelpin`；分支：`fix/remove-27b-model-pins`；基线 HEAD / origin/main：`2f153de73e332aa508803062ec47e2f40a3fc5b5`。交付是该提交上的未提交 diff。

## 结论与本次决定

病历导入、六步病历问答、病历技能、资料问答和旧检查器已不再要求路由目标名为 qwen3.8-27b。缺路由时只选择唯一、启用中、供应商也启用且声明 chat 能力的默认对话模型；没有或有歧义就明确报错，已有路由不覆盖。

真正的因果链是：精确 resolver 已经解析出登记模型 → 外层代码再次与 MODEL 常量比较并拒绝；部分启动补齐还先按名字查 27B，导致仅有 35B 的安装无法建路由。另有几个通过导入 MODEL 的间接锁定点；只删提示词点名的几处常量会留下这些锁定和导入错误。

本次保留：精确路由、禁用模型/端点检查、需要关闭思考的控制、同一运行同一目标、比较模型环境开关。没有修改模型条目、容量常数、创建助手资格规则或旧容量迁移。

本次替用户做的技术选择：

- 共用 `llm_registry_service.default_chat_model_for_missing_route()`，不新增配置或服务。
- `validate_meta()` 用本次解析的目标名核对；结构/事实的二次核对使用宿主附带的 `resolved_model_name`，缺失即拒绝。
- 六步问答在首次模型调用前一次解析并保存六个步骤目标，重试复用；路由解析失败通过原有失败出口落盘。病历技能继续从既有运行容量快照核对 model_id / model_name，防止外层与嵌套问答切换目标。
- 独立病历资料问答增强链以 `default_agent_turn_v1` 冻结一个目标，生成、可答性、语义核查及重试共用它；嵌套于病历技能时仍共用 `patient_record_skill_run` 的目标。可答性仍使用原任务提示词，通过现有 `route_task_name` 明确其路由归属。
- 看图缺路由时也取唯一默认对话模型，但要求它已声明 vision 能力。去掉了“凭 27B 名字自动给模型补 vision”的写入；不能据任意模型的名字推定会看图。chat-only 的默认模型会得到明确的 `*_DEFAULT_CHAT_MODEL_VISION_REQUIRED`，需要管理员如实登记能力。已有看图路由保留。没有在本机运行这段补齐或修改 35B 能力。

## Diff 摘要

改动 17 个后端生产文件、2 个管理页文件；26 个既有测试文件随契约更新，新增 2 个测试/替身文件，另附本报告。主要是删除型号常量和二次白名单、复用精确路由、补齐元信息核对；没有改技能内容、禁用模型真源、旧数据库迁移、容量定义或创建助手资格实现。最终 diff 未暂存，未提交。

## 全仓逐处清单

搜索范围为 `backend/app`、`agent-runtime/src`、`frontend/src`；同时追查删除 MODEL 导出的全部 Python 导入。以下原始行号以基线提交为准，函数名可在当前 diff 定位。

| 位置 / 原始锚点 | 处理结果与理由 |
| --- | --- |
| `patient_record_models.py:7,49–121`，MODEL、补齐、resolve_model、resolve_skill_run_model | **已改**。删除固定 MODEL；15 条任务补齐选择默认对话模型，运行时直接接受合法的精确路由目标，任务名与 capability 检查保留。 |
| 同文件 `qa_model_choice / validate_meta / call_model` | **已改**。运行结果与本次路由目标比较；导出的元信息包含宿主生成的 resolved_model_name。COMPARISON_MODEL 与其环境开关未换模型、未改允许值。 |
| `patient_record_qa_model.py:14,40` | **已改**。比较开关身份与目标型号分开核对，调用复用解析对象，返回元信息按该对象校验。 |
| `patient_record_qa_service.py:209` | **已改**。六步服务比较接受上下文中的本次目标名。 |
| `patient_record_qa_store.py:54`、execute_run | **已改**。持久化真实路由名；首次调用前冻结六个步骤的解析结果。 |
| `patient_record_sourceqa_service.py`，导入 MODEL、按 MODEL 查登记表、结果标签 | **已改（间接锁定）**。从精确默认对话路由解析并全程复用；结果展示实际生成目标，不再写死标签。 |
| `patient_record_sourceqa_enhanced.py:269,335` | **已改（间接锁定）**。两个判断均走共享的路由目标校验；可答性不再另找另一条模型路由。 |
| `general_task_service.py:5883–5895` | **已改（间接锁定）**。病历技能传给执行器的 model 来自 resolve_skill_run_model 的结果。 |
| `material_blocks/runtime.py:401–402` | **已改（间接锁定）**。JSON schema 协议适用性读取运行快照或执行参数中的真实目标，不能拿常量伪装为 27B。未扩大 JSON schema 资格范围。 |
| `patient_record_publish_service.py:74–79` | **已改（间接锁定）**。病历真实试跑审计按运行快照的型号匹配；历史无快照记录仍必须有真实成功的宿主审计。不是创建助手模型资格闸门。 |
| `record_per_object_fanout.py:628` 后两处审计查询 | **已改（间接锁定）**。按运行快照核对型号，保留 child / scope / stage / 来源 / 成功状态等条件。 |
| `per_check_packet_service.py:617` 后 v1 审计查询 | **已改（间接锁定）**。同上；v2 原本已逐字段验证冻结路由，最终没有改变 v2 的核对条件。 |
| `patient_record_facts_storage.py` 原 MODEL 的摘要与两个入库标签 | **不改历史语义，仅解除导入依赖**。改为本文件的 LEGACY_MODEL_LABEL，保留历史摘要兼容性；它不参与目标选择、型号拒绝或限额。注意：generation 的这个历史标签仍不是实际型号的可靠来源，实际调用型号以逐次模型审计和事实步骤 meta 为准。本轮未重建或迁移事实数据。 |
| `source_qa_service.py:1364` | **已改**。校验 ChatCompletionTarget 与其 resolved.model_name 一致、exact_route 为真；禁用模型检查保留。Qwen 仍须关闭思考。默认 resolver 改用精确路由，不走普通对话的默认回退。 |
| `check_runner/llm.py:12,17–65` | **已改**。3 条路由补齐选择默认对话模型；解析不认固定名字；工具调用返回的 model_name 与本次目标核对。 |
| `llm/client.py:chat_tools_exact` | **已改**。仅新增 model_name 返回字段，供检查器核对；没有改变模型选择或重试策略。 |
| `llm_registry_service.py:74–86`，DOCUMENT_RAG_ANSWER_MODEL 及四个派生 MODEL 常量 | **已改**。删除五个固定名字常量。 |
| 同文件 `ensure_document_rag_answer_task_route`、`ensure_document_model_general_task_route` | **已改**。缺路由使用唯一默认 chat；无默认/多默认明确失败。保留已有路由和旧 v2 路由退役逻辑。 |
| 同文件 `_ensure_document_visual_task_route` 及 3 个公开包装函数 | **已改**。缺路由使用上述默认模型及真实能力声明；已有配置保留，不写模型条目。 |
| `llm/request_options.py:37` 的 is_qwen38_model，以及其 thinking/schema 消费方 | **不用改**。这是具体请求协议识别与已验证 JSON schema 的开关，不是任务资格或路由白名单；35B/FP8 由已有 is_qwen36_model 前缀识别，实测与单测都关闭思考。 |
| `core/database_pg.py:5260` | **不用改**。用户明确排除的旧容量迁移。 |
| `source_qa_service.py:315–320` | **仅注释和校准容量**。未改，见容量表。 |
| `source_qa_contract.py:49–52` | **仅注释和固定字节容量**。未改，见容量表。 |
| `material_blocks/run_budget.py:28–32,141` | **校准注释、计量说明与固定预算**。未改，见容量表。 |
| `general_task_service.py:1723` | **仅注释**。记录 27B 的约 50 token/s 历史测量，未按名字选择模型。 |
| `general_authoring_session_service.py:1234–1238` | **容量校准注释及 40000 历史预算**。不是 27B 型号闸门，未改创建助手。 |
| `runtime_capability_acceptance.json:58,200,931,1509,1628,1721,1855,2205` | **不用改，8 份验收记录数据**。保留当时真实型号；catalog 的记录匹配按 entry/binding/实现 hash/审批范围，不把这些名字当运行路由白名单。没有伪造 35B 验收记录。 |
| `frontend/.../admin-settings/page.tsx:749` 与 `ModelConfigurationWorkspace.tsx:870` | **已改**。该设置控制兼容模型是否深度思考，改为“控制支持此功能的模型是否先深度思考，再生成回答”。 |
| `frontend/src/components/chat/PatientRecordAnswer.test.tsx:39,55` | **不用改，测试数据**。历史 27B 展示样例，不参与运行判断。 |
| `agent-runtime/src` | **无此名字的判断、补齐、限额或文本命中**。 |

## 容量常数报告（只查，不改）

| 位置 | 登记容量还是固定值 | 35B 128K 的影响 |
| --- | --- | --- |
| `source_qa_service.py:318–320` | 整份读取 85000、补充后 98000 **估计输入 token**是固定值，注释来自 27B 的 100K 测量；不随登记表放大。 | 在正确登记的 128K 输入/输出预算下不会因为名字被拒绝；这两个值仍保守限制吞吐和整份读取。它们不是 35B tokenizer 的精确测量。 |
| `source_qa_contract.py:WHOLE_DOCUMENT_MAX_BYTES / MAX_INPUT_BYTES` | 固定 120000 原文字节、220000 输入字节；普通 turn 固定 24000 读取字节、96000 输入字节。 | 128K 不会自动增加可读资料。字节与 token 不能等同，超出字节预算仍会拒绝/分批。最终传输另外受真实目标的登记容量约束。 |
| `material_blocks/run_budget.py:LIMITS` | legacy 默认单次 48000、累计 360000 估计 token，以及次数/900 秒等固定值；新运行在 material runtime 中用已冻结的 `_runtime_limits` 覆盖相关容量。 | 历史/无快照运行仍受固定预算；新运行从登记容量冻结 S/C/T，128K 可以生效。累计预算不是上下文窗口，不能按 128K 简单同比扩大。 |
| 同文件 `estimate_tokens()` | `ceil(JSON字符数 × 0.5) + 512` 固定估计，历史校准于 27B；provider usage 用于事后对账。 | 没有对 35B/FP8 重新标定，不应称为精确 tokenizer。保留这一限制，不在本轮扩大容量。 |
| `runtime_limits.py:capacity_limits / admit_target_payload / freeze_version` | 从本次 ResolvedProvider.model_capacity 取 accepted/effective/output，冻结进既有运行快照；未知容量按原有逻辑给 60000。历史 QWEN_CAPACITY 只是默认/迁移常数。 | 院内管理员须如实登记可用输入与输出容量，不能只把型号写成 35B。代码不需要为 FP8 后缀再改一次。128K 的登记与真实并发承载仍是独立验收。 |
| `packet_v2_capacity.py:freeze_capacity` | 读取登记的 context_window、accepted/effective input、输出保留、engineering_input_cap 和获批 tokenizer，取各上限的最小值。 | 本机仍保持原 64000 窗口、55808 accepted/effective input、16384 output，未改 PPI v2 的条目或策略。院内 128K 若仍沿用较小工程上限，会保守限额。 |
| `patient_record_qa_service.py:GLOBAL_BUDGET / LIMITS` | 六步固定次数、总预算及每步 4000–24000 输入字节/2000–6000 输出请求预算，不读登记表自动放大。 | 小样本 35B 真跑通过；长问题、历史或大块资料仍可能触发原有限额。另一个在同进程临时切换引擎的调试轮曾在展开阶段报输入预算，不能算通过；独立进程正式复验通过，expand 实际 3409/4000 字节，main 对同一冻结输入也为 3409。未据此扩大预算或声称该调试轮的根因已经完全定位。 |
| `general_authoring_session_service.py:AUTHORING_HISTORY_TOKEN_BUDGET` | 固定 40000 的历史选择预算，来源是历史 27B 探测；不是整体上下文容量。 | 128K 下仍会保守裁剪历史；用户明确不动创建助手，此处未改。 |
| `general_task_service.py:1723` 周边时间预算 | 静态时间/输出预留，注释引用历史吞吐，不读取型号来作拒绝。 | 模型变慢可能先触发时间限制，128K 本身不会修复速度问题；本轮不改。 |

容量结论：本轮消除“名字不对就拒绝”，没有证明任意 128K 输入和并发都能稳定完成。源问答真跑用了约 44.6K 输入 token，在本机原 64K 条目下通过；不据此上调登记容量。

## 共享契约消费方核对

- `patient_record_models.resolve_model`：qa_model_choice、call_model、qa_model.call_once、qa_store 首次调用前冻结六个任务；SKILL_RUN_TASK 分支转 resolve_skill_run_model。没有其他生产调用点。call_model 的入口包括 identity.model_candidates、structure_storage.process_step → structure.advance、facts_storage 的 process/job 与受控调用包装。
- `resolve_skill_run_model`：models.resolve_model 的技能分支、models.skill_run_target、runtime_limits.freeze_version、patient_record_skill_input、general_task_service._execute_deep_agent。均接受精确路由登记目标；原任务名、chat 能力、启用状态及禁用模型检查保留。
- `validate_meta` 全部 5 个调用点：models.call_model（显式 target.model_name）、qa_model.call_once（显式 target.model_name）、structure.advance 的 boundary 和 type 两处（宿主 resolved_model_name）、facts._model（同一宿主字段）。没有旧常量回退；结构与事实的离线替身同步更新为完整元信息。
- `qa_model_choice`：qa_store.accept 是唯一外部生产消费方，传入本次数据库连接；内部不再通过固定名字产生选择。
- Source QA：共享生成循环 `_execute_source_qa` 的目标校验，patient_record_sourceqa_enhanced.call 和 before_generate 两个校验均调用 validate_source_qa_target。普通资料问答解析 default_agent_turn_v1；独立病历增强链一次冻结该路由，技能内问答解析并核对外层 skill_run 目标。
- `check_runner.llm.resolve` 唯一直接消费方为 call_tool；其三个调用方是 scope 的范围调用、cells 的逐格调用、items 的逐项调用。均将本次 resolved 对象传给 chat_tools_exact。
- `chat_tools_exact` 返回值新增 model_name 的全部生产消费方：`backend/app/services/authoring_annotation_service.py`, `backend/app/services/general_authoring_agent_service.py`, `backend/app/services/check_runner/llm.py`。两个创建助手消费方继续按原字段取值，不受这个新增字段影响；检查器增加与已解析目标的匹配。创建助手资格判定未改。

## 单测基线与最终结果

先在主仓 main（同一基线提交）运行既有相关模块，再改为工作区代码验证。使用主仓 venv，但显式设置 `PYTHONPATH=<对应仓库>/backend`；生产代码 import 路径已经读回。未运行 test-affected 或全量。

为排除并行会话的建表锁干扰，正式记录采用独立 `modelpin_20261112_test` / `modelpin_additional_test` 测试库，模块串行。测试隔离保护仍生效；真实问答另在显式加载本机配置的独立进程运行。

基线主批 29 模块：456 项，结构存储模块 26 failures / 1 error，事实存储模块 24 failures，其余通过，原有 2 skipped。工作区主批最终通过；两模块从失败转通过不归因于本次型号修复，不把环境/导入差异当作已修复业务问题。完整日志保留。

| 模块（`backend.tests.unit.` 前缀） | main 基线数量与结果 | 工作区最终数量与结果 |
| --- | --- | --- |
| `test_patient_record_models` | 12；OK | 12；OK |
| `test_patient_record_qa_comparison` | 12；OK | 12；OK |
| `test_patient_record_identity` | 23；OK | 23；OK |
| `test_patient_record_structure` | 16；OK，1 skipped | 16；OK，原有 1 skipped |
| `test_patient_record_structure_storage` | 18；26 failures / 1 error | 18；OK |
| `test_patient_record_structure_fix1` | 9；OK，1 skipped | 9；OK，原有 1 skipped |
| `test_patient_record_p2m2` | 29；OK | 29；OK |
| `test_patient_record_p2m2_pg` | 3；OK | 4；OK |
| `test_check_runner_llm` | 17；OK | 17；OK |
| `test_llm_model_switch_settings` | 35；OK | 35；OK |
| `test_source_qa_contract` | 24；OK | 24；OK |
| `test_source_qa_following_context` | 6；OK | 6；OK |
| `test_source_qa_answer_fidelity` | 5；OK | 5；OK |
| `test_skill_run_encounter_contract` | 13；OK | 13；OK |
| `test_skill_runs_routing_diagnostic` | 7；OK | 7；OK |
| `test_patient_record_json_constrained` | 21；OK | 21；OK |
| `test_his_narrative_extraction_pg` | 5；OK | 5；OK |
| `test_patient_record_material_blocks` | 62；OK | 62；OK |
| `test_patient_record_facts` | 36；OK | 36；OK |
| `test_patient_record_facts_storage` | 23；24 failures | 23；OK |
| `test_patient_record_sourceqa_trial` | 25；OK | 25；OK |
| `test_patient_record_sourceqa_enhanced_runtime` | 12；OK | 12；OK |
| `test_patient_record_sourceqa_enhanced_fix1` | 6；OK | 6；OK |
| `test_patient_record_sourceqa_enhanced_fix2` | 3；OK | 3；OK |
| `test_patient_record_sourceqa_enhanced_fix3` | 3；OK | 3；OK |
| `test_patient_record_sourceqa_enhanced_fix4` | 5；OK | 5；OK |
| `test_patient_record_sourceqa_enhanced_fix5` | 11；OK | 11；OK |
| `test_patient_record_sourceqa_degrade` | 11；OK | 11；OK |
| `test_patient_record_sourceqa_answerability_policy` | 4；OK | 4；OK |
| `test_packet_v2_publish_proof_pg`、`test_publish_patient_record_trial`、`test_per_object_scope_fanout_pg` | 合计 32；OK | 合计 32；OK |
| `test_patient_record_sourceqa_round6` | 14；OK | 14；OK |
| `test_routed_model_targets`（新增） | 不适用 | 11；OK |

合计：既有 main 基线 502 项；工作区最终 514 项，全部通过（保留 2 个既有 skipped）。新加 11 个目标/路由测试，以及 1 个路由失败落盘测试；原来的固定型号断言改为默认模型与精确目标断言，没有删除无关测试。

关键结果行与证据目录 `/Users/ryan/.yxdp2/logs/modelpin-20261112/`：

- `baseline/results.json`：29 模块逐项基线；`baseline-audit.log` 为 `Ran 32 tests ... OK`；`baseline-round6.log` 为 `Ran 14 tests ... OK`。
- `final/results.json`：主批 29 模块全部返回 0；其中后续新增测试/修订以以下闭环日志为准。
- `final-registry.log`：`Ran 35 tests in 0.377s`，`OK`。
- `final-closure.log`：`Ran 52 tests in 2.346s`，`OK`（包含更新后的 p2m2_pg、比较开关、病历持久化和新增 11 项）。
- `final-sourceqa.log`：`Ran 83 tests in 1.130s`，`OK`，覆盖增强链及技能嵌套目标；随后 `final-patient-sourceqa.log` 的 25 项也通过，包含只解析一次目标的断言。
- `final-publish.log`：`Ran 32 tests in 62.950s`，`OK`。
- `final-targets.log`：`Ran 25 tests ... OK`（11 项新增 + 14 项 round6）。
- `final-sanity.log`：40 项 HIS 与登记路由回归通过；移除了旧固定 MODEL 导出断言，没有替换成恒真断言。
- `frontend-tsc.log`：退出 0，无诊断；临时借用主仓 node_modules 的符号链接已移除。`git diff --check` 通过。

覆盖了 27B、`qwen3.6-35b-a3b`、`Qwen3.6-35B-A3B-FP8` 和任意其他登记名；15 个病历任务、3 个检查器任务、资料问答目标、缺默认/多默认/缺 chat/缺 vision、已有路由不覆盖、禁用型号/别名/端点、元信息不同名、关闭思考、比较开关和失败不调用模型等情况。FP8 名字是离线解析与请求选项测试，未冒充院内实跑。

## 本机真实验证

没有停止或重启主仓服务。均在独立 Python 进程显式加载主仓本机配置，`PYTHONPATH` 指向工作区；`models.__file__` 和 Source QA 模块路径读回均位于本工作区。通过实际授权、读取、模型请求和出处核对，没有注入虚构答案。

目标为启用中的 `qwen3.6-35b-a3b`，aiapi.chocwell.com 入口（本机登记的 provider_name 是 bootstrap），model_id=`llmm_20c2c065f6864a4aa8fc458d74c25c53`。原 64K 窗口、55808 输入上限、16384 输出上限及其已发布 PPI v2 关联未改。

| 样本 | 实际运行结果 | 耗时 / 型号 |
| --- | --- | --- |
| 六步病历问答，23 个单元的小病历，问题为“病历中记载了哪些诊断？” | complete；3 条有出处事实，0 缺口，5 次真实模型调用；六个步骤目标均从对应路由解析。qa_run=`b5b1f396-3c4f-4d08-adbc-070cf864603b`。 | 8.776 秒；所有已调用步骤均 qwen3.6-35b-a3b；input/output=8648/974 token。 |
| 本机默认病历资料问答增强链，同一问题 | complete；114 字回答、3 处引用；可答性、生成、语义核查共 3 次。qa_run=`7dbe2b54-c06a-4a3f-931c-8640bfe42ce9`。 | 5.073 秒；步骤记录和 3 条落库审计均为同一 35B/model_id；input/output=8596/498。 |
| 默认对话带艾沙妥昔单抗说明书，问适应症 | completed=true / answered；列出两项并附 S18、S19 引用，实际来源再核对通过，1 次调用。按现有资料权限使用有权读取该资料的管理员身份。 | 7.539 秒；default_agent_turn_v1 → 同一 35B，thinking=disabled；input/output=44597/128。 |

最终验收的 3 个样本共 9 次模型调用，累计 prompt/completion 为 61841/1600 token（含缓存输入的请求计数，不作费用换算）。本执行会话本身的额度没有可读计量接口。检查类自动结论率不适用，本轮未跑技能业务准确率评测。

验收过程中发现并纠正：初选的小病历所属成员无权读取另一份说明书，准备阶段即停止，未切路由；资料样本改用有该资料权限的管理员。首轮增强链曾混用独立可答性路由的 27B，已修为冻结同一目标并以落库审计复验。实验性在同一进程修改引擎环境变量的六步轮曾先报预算，没有将该轮计为成功；最终六步用独立进程、无历史新会话完成，不改容量。相关失败轮仅留本机私有日志，不作为产品通过证据。

原始患者结果仅保存在本机私有日志，报告不复制患者身份或病历正文。公开于本任务的摘要：`live/final-evidence.json`、`live/six-isolated-summary.json`、`live-console-final.log`。JSON 中的真问答统计来自服务返回和落库审计；未把单测、解析通过或流程状态当作内容准确率证明。

## 路由恢复与条目不变证明

每次修改前读取七条路由，使用平台 `set_task_routes()` 临时切换；finally 中再次调用该函数恢复 model_id/capability/description，并还原其原始 is_bootstrap 标记。没有恢复全局版本号或伪造旧更新时间；路由版本递增是这些临时路由写入的正常副作用。

七条路由最终读回如下（切换期间全部临时指向上面的 35B 条目）：

| task_name | 恢复后的 model_id | capability | is_bootstrap |
| --- | --- | --- | --- |
| `default_agent_turn_v1` | `llmm_50f0f6860d0547d08b39fb91f74a435b` | chat | false |
| `patient_record_qa_compose_v1` | `llmm_50f0f6860d0547d08b39fb91f74a435b` | chat | false |
| `patient_record_qa_expand_v1` | `llmm_50f0f6860d0547d08b39fb91f74a435b` | chat | false |
| `patient_record_qa_extract_v1` | `llmm_50f0f6860d0547d08b39fb91f74a435b` | chat | false |
| `patient_record_qa_followup_v1` | `llmm_50f0f6860d0547d08b39fb91f74a435b` | chat | false |
| `patient_record_qa_select_v1` | `llmm_50f0f6860d0547d08b39fb91f74a435b` | chat | false |
| `patient_record_qa_verify_v1` | `llmm_50f0f6860d0547d08b39fb91f74a435b` | chat | false |

`routes_before == routes_after` 为 true，description 也在逐字段比较内。每轮 finally 还断言其他所有路由与该轮开始前一致，最后一次独立进程输出 `RESTORED_AND_MODEL_UNCHANGED`。最终又用新连接读回核对。

35B 登记条目（含能力、容量及更新时间；只增加供应商入口用于指纹）的前后 SHA256 一致：`c20ffd585f43440f433952e55baa4da16f6699832c98a3ad76221f76fd112c4d`。没有改该模型条目、默认对话标记、PPI v2 版本、其他路由或全局设置内容。详情为 `live/final-evidence.json` 及 routes-before/routes-after JSON。

本机留下本次问答的验证会话、消息、QA 记录和模型审计，供主会话检查；没有删改原始病历、说明书或原有模型资产。

## 退回、后续与非目标

- **Now 已完成**：解除直接及间接名字闸门；默认模型补齐；相关单测；本机真实问答；路由恢复；报告。主会话可以审阅 `git diff HEAD`，本工作区没有 commit。
- **回退**：本机配置已恢复。若主会话决定不采用代码，只撤销本报告列出的本次 diff；不要清理主仓或其他工作区。尚无发布版本需要回退。
- **Later**：容量估计在 35B/128K 下的独立校准、大材料/并发验证、历史事实 generation 型号标签的溯源整理；没有纳入本轮代码。
- **Not needed**：新增配置项、模型名别名表、35B 特例、扩大创建助手资格、改比较模型、改容量常数、跨机操作、部署、提交、全量测试。没有触发这些工作。

FIX_READY

## 合并门禁修复（2026-11-13）

本节接续上文历史 verdict。修复基于分支 `fix/remove-27b-model-pins` 的 `6ff74fe7126ca3bd52223a4973ba220bfab6fdad`，保留 Claude 的启动补齐失败仅记日志改动。没有提交、暂存、改写历史、连接测试机或部署。

失败基线采用 Claude 提供的门禁记录 `/Users/ryan/.yxdp2/ops/test-runs/yxdp2-wt-modelpin-20261113-002239-63653/summary.json`：`backend.failures` 为 24 项。本轮没有重跑全量或 test-affected。逐项复核后为 **20 项 (a) 旧夹具/旧契约，4 项 (b) 生产遗漏**；没有删测试、改成恒真或降低证据/禁用/精确路由校验。

### 逐项分类和改法

编号对应门禁中的完整测试 ID（前缀统一为 `unit.`）。

| 项 | 门禁失败 ID | 分类 | 改法 |
| --- | --- | --- | --- |
| 1 | `test_b2_integration_registry_pg.IntegrationRegistryPG.test_admin_patch_omitted_preserves_explicit_null_restores_sql_null_and_version` | (a) | 只迁移共用夹具；容量省略/显式 null、并发版本与权限断言完全保留。 |
| 2 | `test_b2_integration_registry_pg.IntegrationRegistryPG.test_complete_explicit_routes_need_no_seed_model_and_missing_only_is_seeded` | (a) | 完整显式路由无需默认；缺路由且默认禁用时改断言明确 DEFAULT_CHAT_MODEL_NOT_REGISTERED，恢复默认后只补缺项。 |
| 3 | `test_b2_integration_registry_pg.IntegrationRegistryPG.test_explicit_wrong_model_or_capability_fails_without_repair` | (a) | 旧测试把已登记 35B 当作错误型号，与新需求冲突。改名为 test_explicit_other_model_resolves_and_wrong_capability_fails_without_repair，精确断言返回 35B 的 model_name/model_id；能力错误仍拒绝，已有路由仍不覆盖。 |
| 4 | `test_b2_integration_registry_pg.IntegrationRegistryPG.test_fresh_database_seeds_once_then_keeps_admin_35b_across_startup_and_record_entries` | (a) | 按唯一默认补齐；管理员将技能路由指向 35B 后所有入口返回该路由目标，反复启动不覆盖。 |
| 5 | `test_b2_integration_registry_pg.IntegrationRegistryPG.test_insert_conflict_keeps_concurrent_admin_route_and_version` | (a) | 仅用测试常量引用候选条目；并发管理员路由不覆盖、版本不变断言保留。 |
| 6 | `test_check_runner_cells_f5.CellsF5Tests.test_malformed_model_tool_output_is_classified_through_adapter` | (b) | 型号检查原先抢占无效工具输出分类。没有型号且没有可用工具参数时仍返回无效输出；显式异名始终拒绝，有效参数缺型号也拒绝。补真实目标形状的替身。 |
| 7 | `test_source_qa_supplement_input_capacity.SupplementInputCapacityTests.test_none_fit_continues_worker_with_existing_evidence` | (a) | 使用共用 exact_target 补齐 resolved.model_name/exact_route，并替换新的 resolve_source_qa_target；原补查容量、发送次数和已有证据断言保留。 |
| 8 | `test_source_qa_supplement_input_capacity.SupplementInputCapacityTests.test_scope_overflow_continues_worker_with_existing_evidence` | (a) | 使用共用 exact_target 补齐 resolved.model_name/exact_route，并替换新的 resolve_source_qa_target；原补查容量、发送次数和已有证据断言保留。 |
| 9 | `test_label_qa_source.LabelQaSourceTests.test_full_execution_with_only_package_and_no_kb` | (a) | 资料问答传输替身改用 exact_target；仅说明书包、无知识库时仍须完成并满足原出处断言。 |
| 10 | `test_middle_retest_defects.SelfContainedCompletenessTests.test_followup_generation_loop_publishes_without_correction_call` | (a) | 自包含追问的目标替身补精确路由证明；不纠正重试、单次发布等原断言保留。 |
| 11 | `test_middle_test_defects.AnswerContractTests.test_actual_loop_arithmetic_and_followup_without_documents` | (a) | 三个模型替身均补精确路由目标；原算术追问、不发布无来源医疗结论、页码引用和调用次数断言不变。 |
| 12 | `test_middle_test_defects.AnswerContractTests.test_actual_loop_unsourced_medical_answer_is_never_published` | (a) | 三个模型替身均补精确路由目标；原算术追问、不发布无来源医疗结论、页码引用和调用次数断言不变。 |
| 13 | `test_middle_test_defects.AnswerContractTests.test_page_form_published_by_real_generation_loop_without_retry` | (a) | 三个模型替身均补精确路由目标；原算术追问、不发布无来源医疗结论、页码引用和调用次数断言不变。 |
| 14 | `test_source_qa_evidence_boundary.EvidenceBoundaryTests.test_actual_worker_dispatches_the_frozen_boundary` | (a) | 复用的 ProgressTests.execute_worker 改为替换新目标解析入口并提供 exact_target；本测试仍核对冻结证据策略原值，无需改单测正文。 |
| 15 | `test_patient_record_facts_fix8.Fix8RecordingIntegrationTests.test_worker_recording_switch_and_replay` | (b) | Recorder 的 META_KEYS 丢弃 resolved_model_name，导致 Replay 再核对失败；将宿主已解析目标原样写入录制元信息，不从返回型号反推，不放宽 validate_meta。 |
| 16 | `test_patient_record_facts_fix8.Fix8Tests.test_record_replay_deterministic_missing_and_tamper` | (b) | Recorder 的 META_KEYS 丢弃 resolved_model_name，导致 Replay 再核对失败；将宿主已解析目标原样写入录制元信息，不从返回型号反推，不放宽 validate_meta。 |
| 17 | `test_record_skill_path.ReadinessProjectionTests.test_every_encounter_reason_has_backend_chinese_mapping` | (b) | 新增禁用检查的 where 标签被原因码扫描测试识别；同时该失败原先没有接入发布门禁中文投影。将禁用异常转为稳定同名门禁码，并按现有 YAML 映射中文；新增真实拒绝分支测试。 |
| 18 | `test_source_qa_deadline_failure.FailureTests.test_shared_loop_checkpoints_reading_and_verifying` | (a) | 离线目标改为 exact_target；仍校验 reading/verifying 检查点实际发生。 |
| 19 | `test_source_qa_progress.ProgressTests.test_cancelled_and_incomplete_transport_never_show_success` | (a) | 共用 worker 夹具替换新的精确目标解析入口，补齐目标证明；取消、未完成传输、事件顺序、SSE/历史重放原断言不变。 |
| 20 | `test_source_qa_progress.ProgressTests.test_worker_sse_history_supplement_replay_share_events` | (a) | 共用 worker 夹具替换新的精确目标解析入口，补齐目标证明；取消、未完成传输、事件顺序、SSE/历史重放原断言不变。 |
| 21 | `test_his_prerun_refresh_pg.RefreshPG.test_qa_accept_changes_block_before_messages_and_replay_never_refreshes` | (a) | 仅在私有测试 schema 登记启用的唯一默认对话 35B，清除该 schema 旧测试路由；让接单保存实际目标。刷新、重放、读失败沿用旧版和消息数断言保留。 |
| 22 | `test_his_prerun_refresh_pg.RefreshPG.test_qa_read_failure_accepts_old_version_and_persists_warning` | (a) | 仅在私有测试 schema 登记启用的唯一默认对话 35B，清除该 schema 旧测试路由；让接单保存实际目标。刷新、重放、读失败沿用旧版和消息数断言保留。 |
| 23 | `test_his_snapshot_runtime.SnapshotRuntime.test_six_step_preset_result_keeps_no_page_original_and_snapshot_notice` | (a) | 六步服务的直接调用夹具缺 context.model_name；补与 Harness 返回相同的已解析目标，不改服务校验。 |
| 24 | `test_his_snapshot_runtime.SnapshotRuntime.test_sourceqa_shared_loop_preset_model_publishes_pageless_multidetail` | (a) | 共享资料问答目标改为 exact_target；直接构造六步 QAService 的 context 补本次目标 model_name。无页码、原文位置、快照提示等断言保留。 |

### 生产修正及重点核对

- `check_runner/llm.py`：先拒绝显式不同的型号；缺身份的畸形/空工具输出保留 `tool_output_invalid` 语义；只有身份等于本次路由目标才可返回有效参数。增加有效参数缺名/异名拒绝，以及畸形输出显式异名仍拒绝的测试。

- `patient_record_facts_replay.py`：录制白名单新增 `resolved_model_name`，仍保留录制哈希、请求哈希、提示词哈希和敏感字段排除。27B、35B、带 FP8 后缀的目标均测试录制→回放→校验；返回异名仍失败。旧录制若没有宿主目标证明，仍按现有校验拒绝，本轮没有伪造或补写旧录制。

- `patient_record_publish_service.py` 与 `skill_normalizer/publish_gate_readiness_map.yml`：`encounter_trial_real_model` 是上一轮新增的内部位置标签，门禁扫描将其计入原因集合。现在禁用模型失败转为同名 `ValueError` 门禁码，沿用现有中文映射机制；实际禁用仍拒绝，界面可显示“试跑使用了平台禁用的模型”。新增合成禁用审计行的拒绝/中文投影测试，无实际配置禁用模型。

- **资料问答不改生产代码**：核对 `resolve_source_qa_target`、`validate_source_qa_target`、共享生成循环和病历增强入口。正常目标由宿主精确路由解析器生成并附 `resolved.model_name` / `exact_route=True`；现有注入入口也能接受该形状。旧测试替身缺这些字段或替换旧 `resolve_chat_completion_target`，故提前失败。新增测试证实全局模式 false/shadow 仍走精确任务路由，不调用通用回退解析；mock/关闭模型在解析前拒绝，与本轮既定真实模型、精确路由要求一致。没有恢复环境默认型号回退或放行无路由证明目标。

本轮生产 diff 仅以上 4 个文件；其余为 14 个测试文件的夹具迁移或定向回归断言。`patient_record_models`、资料问答生产校验、默认模型补齐、容量、思考策略、比较模型和创建助手闸门均未修改。

### 共享契约消费方复核

- 录制元信息：`patient_record_facts_storage.process_step` 的可选 `Recorder` 包装 → `patient_record_facts._model` / `validate_meta`；`Replay.__call__` → `replay()` → 同一 facts 校验；模块 CLI `main()` → `replay()`。全部保留宿主目标字段，既有 Fix8 worker/回放集成和新增三种名字回放测试覆盖。

- 检查器适配器：`check_runner/scope.model_call`、`items.model_call`、`cells.model_call` 这三处均消费 `call_tool` 的 `CallResult | None`；有效输出才出参数，空/畸形输出沿原空值分类，显式异名不产出结论。没有改变返回契约。

- 发布原因码：`trial_proof` 的消费者为 `encounter_publish_readiness`、`approve_encounter_trial`、`encounter_trial_readiness`；发布检查经 `assert_encounter_publish_ready` 接入。就绪投影和 `api/v1/skills.py` 的现有 `readiness_http_detail_for_publish_gate_error` 均消费同一 YAML 中文映射。原 RuntimeError 转为该处现用的 ValueError 门禁码，让这些消费方统一处理禁用失败。

- 原任务的 `resolve_model`、`validate_meta`、source QA 校验和 `check_runner.resolve` 签名及判断本轮均未更改；上一节完整消费方清单仍适用，并由本轮全部 34 个原相关模块回归。

### 单跑失败模块结果

每个模块单独进程、串行运行：工作区 `backend/.venv/bin/python -m unittest backend.tests.unit.<模块> -v`，显式 `PYTHONPATH` 指向本工作区 `backend`。使用 `modelpin_gatefix_20261113_test` 测试库及测试基类创建的私有 schema，合成资产随 schema 清理；没有修改本机业务库模型、路由或全局设置。

首次定向轮还剩 supplement 两项失败，原因是其 worker 仍替换旧解析入口；改到新的入口后重新运行全部 13 模块。首次日志保存在 `failures-first/`，不算通过证据。最终结果见下表及 `failures/results.json`。

| 模块 | 最终结果行 |
| --- | --- |
| `test_b2_integration_registry_pg` | `Ran 5 tests in 1.468s / OK`；exit=0 |
| `test_check_runner_cells_f5` | `Ran 10 tests in 0.740s / OK`；exit=0 |
| `test_source_qa_supplement_input_capacity` | `Ran 8 tests in 0.817s / OK`；exit=0 |
| `test_label_qa_source` | `Ran 29 tests in 0.338s / OK`；exit=0 |
| `test_middle_retest_defects` | `Ran 16 tests in 0.436s / OK`；exit=0 |
| `test_middle_test_defects` | `Ran 12 tests in 0.120s / OK`；exit=0 |
| `test_source_qa_evidence_boundary` | `Ran 10 tests in 0.589s / OK (skipped=1)`；exit=0 |
| `test_patient_record_facts_fix8` | `Ran 14 tests in 1.394s / OK`；exit=0 |
| `test_record_skill_path` | `Ran 21 tests in 1.237s / OK`；exit=0 |
| `test_source_qa_deadline_failure` | `Ran 11 tests in 0.097s / OK`；exit=0 |
| `test_source_qa_progress` | `Ran 5 tests in 0.932s / OK`；exit=0 |
| `test_his_prerun_refresh_pg` | `Ran 7 tests in 3.579s / OK`；exit=0 |
| `test_his_snapshot_runtime` | `Ran 9 tests in 0.082s / OK`；exit=0 |

13 模块共 157 项：156 通过、1 项既有跳过、0 失败；无数据库连接容量重试。跳过项是 `test_source_qa_evidence_boundary` 的私有历史资料检查，沿用仓库原条件。

### 上一轮全部相关模块回归

回归清单与上一轮 34 模块一致；同样逐模块独立进程运行，只跑相关模块。

| 模块 | 最终结果行 |
| --- | --- |
| `test_patient_record_models` | `Ran 12 tests in 0.226s / OK`；exit=0 |
| `test_patient_record_qa_comparison` | `Ran 12 tests in 0.898s / OK`；exit=0 |
| `test_patient_record_identity` | `Ran 23 tests in 7.965s / OK`；exit=0 |
| `test_patient_record_structure` | `Ran 16 tests in 0.018s / OK (skipped=1)`；exit=0 |
| `test_patient_record_structure_storage` | `Ran 18 tests in 15.997s / OK`；exit=0 |
| `test_patient_record_structure_fix1` | `Ran 9 tests in 0.028s / OK (skipped=1)`；exit=0 |
| `test_patient_record_p2m2` | `Ran 29 tests in 1.310s / OK`；exit=0 |
| `test_patient_record_p2m2_pg` | `Ran 4 tests in 3.835s / OK`；exit=0 |
| `test_check_runner_llm` | `Ran 19 tests in 0.012s / OK`；exit=0 |
| `test_llm_model_switch_settings` | `Ran 33 tests in 0.106s / OK`；exit=0 |
| `test_source_qa_contract` | `Ran 24 tests in 2.165s / OK`；exit=0 |
| `test_source_qa_following_context` | `Ran 6 tests in 0.862s / OK`；exit=0 |
| `test_source_qa_answer_fidelity` | `Ran 5 tests in 0.804s / OK`；exit=0 |
| `test_skill_run_encounter_contract` | `Ran 13 tests in 8.772s / OK`；exit=0 |
| `test_skill_runs_routing_diagnostic` | `Ran 7 tests in 1.295s / OK`；exit=0 |
| `test_patient_record_json_constrained` | `Ran 21 tests in 0.772s / OK`；exit=0 |
| `test_his_narrative_extraction_pg` | `Ran 5 tests in 3.828s / OK`；exit=0 |
| `test_patient_record_material_blocks` | `Ran 62 tests in 1.243s / OK`；exit=0 |
| `test_patient_record_facts` | `Ran 36 tests in 0.251s / OK`；exit=0 |
| `test_patient_record_facts_storage` | `Ran 23 tests in 18.368s / OK`；exit=0 |
| `test_patient_record_sourceqa_trial` | `Ran 25 tests in 0.104s / OK`；exit=0 |
| `test_patient_record_sourceqa_enhanced_runtime` | `Ran 12 tests in 0.088s / OK`；exit=0 |
| `test_patient_record_sourceqa_enhanced_fix1` | `Ran 6 tests in 0.831s / OK`；exit=0 |
| `test_patient_record_sourceqa_enhanced_fix2` | `Ran 3 tests in 0.040s / OK`；exit=0 |
| `test_patient_record_sourceqa_enhanced_fix3` | `Ran 3 tests in 0.824s / OK`；exit=0 |
| `test_patient_record_sourceqa_enhanced_fix4` | `Ran 5 tests in 0.819s / OK`；exit=0 |
| `test_patient_record_sourceqa_enhanced_fix5` | `Ran 11 tests in 0.806s / OK`；exit=0 |
| `test_patient_record_sourceqa_degrade` | `Ran 11 tests in 1.075s / OK`；exit=0 |
| `test_patient_record_sourceqa_answerability_policy` | `Ran 4 tests in 0.001s / OK`；exit=0 |
| `test_packet_v2_publish_proof_pg` | `Ran 12 tests in 24.645s / OK`；exit=0 |
| `test_publish_patient_record_trial` | `Ran 16 tests in 9.642s / OK`；exit=0 |
| `test_per_object_scope_fanout_pg` | `Ran 4 tests in 4.257s / OK`；exit=0 |
| `test_patient_record_sourceqa_round6` | `Ran 14 tests in 0.208s / OK`；exit=0 |
| `test_routed_model_targets` | `Ran 13 tests in 0.162s / OK`；exit=0 |

34 模块共 516 项：514 通过、2 项既有跳过、0 失败；无连接容量重试。两批合计 673 次测试执行，覆盖 47 个不同模块，新增 6 个定向测试方法，未删原测试。

证据目录：`/Users/ryan/.yxdp2/logs/modelpin-gatefix-20261113`。`failures/results.json` 和 `regression/results.json` 含每模块原始结果行、退出码、耗时与日志路径；可复跑脚本为同目录的 `run_modelpin_gatefix.py`。

本轮只做离线单测和私有测试库验证，真实模型请求 0 次；不重做上一轮真实问答，不改其恢复证据。本执行会话额度无可读计量接口。没有跑 test-affected、全量或前端构建；本轮无前端改动。`git diff --check` 已通过，代码未暂存/提交。全量合并门禁仍由 Claude 运行，本结果不宣称全量已过。

FIX_READY

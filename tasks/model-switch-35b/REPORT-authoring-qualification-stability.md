# 创建助手资格只出报告不拦

已按用户 2026-11-12“只出报告不拦”的决定移除创建助手的检测拦截。模型启用状态、chat 能力、禁用模型检查、精确路由和会话换模提示保留；默认对话规则不变。管理页已可选择全部可用对话模型，并显示最近一次检测的通过题数；781 项相关后端测试、前端相关测试和类型检查通过，本机 35B 两条真实路径均成功，原路由与实验条目已恢复。

## 范围与现场

- 工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-authqual`；分支：`feat/authoring-qualification-stability`；基线 HEAD：`6311b59dba4c93788584a22b087f5cf037b8783b`。
- 在上一轮未提交修改上续做；本工作区不 commit、不连接两台测试机、不部署。
- 用户新决定替代上一轮“最近三份逐题过两次”门槛。六题脚本及其写入格式继续保留，仅供管理员查看；本批不对模型回答评分。
- 本批只作本机验证；验证机以普通用户身份新建表格、病历、文件三类技能的浏览器验收由 Claude 后续执行。

## 消费点处理

| 原消费点 | 处理结果 | 保留保护 |
| --- | --- | --- |
| `llm_registry_service.seed_task_route_if_missing / upsert_task_route / set_task_routes` | 删除 `_require_authoring_model_qualified` 调用 | 原 `_require_active_model` 检查 provider/model 已启用、所需能力与禁用模型策略 |
| `set_scenario_assignments` | 不再检查创建助手检测结果 | 改动目标模型仍检查是否可用；其他用途规则不变 |
| `ensure_general_authoring_task_route` | 缺路由时直接取 `is_default_chat` 的启用中 chat 模型；不再遍历检测通过者 | 已有路由不覆盖；默认模型不可用时明确报错，不另选模型 |
| `registry_runtime.resolve_exact_chat_completion_target` | 创建助手分支只调用 `route_is_available` | exact task route、Registry 模式、配置解密和禁用策略；默认对话仍走原资格函数 |
| `general_authoring_session_service` readiness、新建、首轮、后续/恢复检查 | facade 改为当前可用性检查；没有读取检测记录 | `_resolve_route`；`_assert_route_stable` 的冻结路由身份比较和 `authoring_route_changed` 提示 |
| 兼容 `general_authoring_service` readiness / 一次性生成 | 与会话路径共用可用性检查 | 精确路由、资源权限、取消与候选校验 |
| `agent_model_gateway_service` | 创建助手分支按可用性绑定；无检测记录也可绑定与调用 | 模型网关授权、实际 dispatch 前身份复核、换模后原 rebind 确认流程 |
| `authoring_annotation_service` | 经原 `resolve_authoring_route`，现在只检查模型可用 | 标注权限、来源和精确路由不变 |
| 表单 `draft_form_from_text` / 检查项整理 / 生成 | 原调用的 `_assert_route_stable` 已改为可用性；不再因检测拦截 | 原输入、表单、资源和路由变化校验 |
| 管理页模型列表 | 不再使用合格名单；检测信息单独返回 | 模型和服务启用状态、chat 能力 |

代码锚点：`backend/app/services/authoring_model_governance.py:35` / `:54` / `:120`；`backend/app/services/llm_registry_service.py:772` / `:1636` / `:2122` / `:2216`；`backend/app/services/general_authoring_session_service.py:91`；`backend/app/llm/registry_runtime.py:363`；`backend/app/services/agent_model_gateway_service.py:127`。

共享 owner 是 `backend/app/services/authoring_model_governance.py` 的 `route_is_available`：只查询当前 provider/model、启用状态与 chat 能力，并保留禁用模型/端点检查；不查询 `llm_capability_health`。路由变更描述保留既有 Agent wire 字段名，以当前可用性和检查时间填充，不改变共享契约；它也不再查询检测记录。

已对 `llm_registry_service.py` 做 AST 函数源码比较：资料问答 `ensure_document_rag_answer_task_route` 与资料模型 `ensure_document_model_general_task_route` 均与基线完全一致；只改创建助手启动选模函数及本次需要的管理展示/写路由闸门，未碰另一个工作区负责的资料问答选模段。

## 管理页改前与改后

现场：`frontend/src/app/(admin)/admin-settings/ModelConfigurationWorkspace.tsx:229` / `:545` / `:802`；后端 `llm_registry_service.list_registry`；类型 `frontend/src/lib/api.ts:6313`。

改前：后端返回 `authoring_qualified_model_ids`；用途设置的创建助手下拉框禁用不在名单中的模型，保存时再拒绝；高级设置的创建助手任务下拉框也单独禁用。显示文案包括“尚未通过制作验证”“制作验证通过”“未通过能力制作验证”，保存错误为“所选模型尚未通过能力制作专项验证，请选择已验证的高质量模型”。因此只改后端会留下前端拦截。

改后：

- 两处下拉框均列出全部已启用、供应商已启用且有 chat 能力的模型，检测结果不影响选项和保存。
- 取消前端保存闸门。沿用原 select、Badge、日期组件，不增加页面或交互步骤。
- 后端用 `authoring_model_checks` 返回每个模型最近一次 `manual / general_authoring_v1` 检测的 `passed_cases / total_cases / checked_at`；按 provider/model 分组、时间倒序，不筛掉失败记录，不依赖技术配置是否变化。
- 用途设置的状态徽章和两处模型选项旁显示“最近检测：6 题过 5 题”；无记录显示“尚未检测”，并说明“检测结果仅供参考，不影响选择和使用”。停用模型仍显示原有停用状态。
- 新文案不出现“资格”“收据”“指纹”；日常对话与文档模型的状态展示未改。

## 清理与保留

删除：上一轮 `qualification_window_passes` 及整个 `test_authoring_qualification_stability.py`；创建助手旧 `authoring_model_is_qualified`、`_require_authoring_model_qualified`、单收据/窗口判定 facade；后端合格名单字段、前端名单消费与阻断文案；旧资格闸门的单测断言。相关既有测试中的 mock 点改名为 availability，避免留一个恒真“资格”函数或无效拦截分支。

保留：两处上传文件可操作说明及其触发/不触发/合法候选测试；两个资格脚本、manual 写入格式；默认对话生产治理代码和共享单份收据判定代码。后两者与基线字节一致。管理员只需要最近一次题数，不需要窗口判定，故未为展示保留它。

## Diff 摘要

- 创建助手全部模型入口统一从“检测结果决定是否放行”改为 `route_is_available`；不留下恒真资格函数，也不修改默认对话资格策略。
- Registry 创建助手写路由入口移除专项检测调用；缺路由时只用启用中的默认对话模型。资料问答及其他模型路由的启动选模函数未改。
- 管理接口以 `authoring_model_checks` 替代合格名单，更新其所有前端消费点；用途设置和高级设置均取消检测限制，沿用既有组件显示最近结果。
- 删除无用途窗口函数、专用窗口单测和旧拦截分支；重写相应门禁测试，其他相关模块只调整可用性 mock 名称。文件提示和测试保持。

## 单测

证据目录：`/Users/ryan/.yxdp2/ops/authoring-advisory-20261112/`。

仅跑相关模块与前端脚本，未跑 test-affected 或全量。后端模块清单在证据目录 `unit-modules.json`（29 个模块）。

- 后端最终结果原行：`Ran 781 tests in 722.043s`；`OK`，监督进程退出 0。日志 `unit-tests.log`。
- 覆盖：无检测记录可 set_task_routes、新建会话并跑首轮、精确 Registry 调用不读取检测历史；停用模型仍拒绝；启动直接选默认模型并保留已有路由；默认对话原规则、禁用模型/端点策略、会话换模、模型网关权限；两处文件提示的触发/不触发及合法候选。
- 管理页：`npm run test:model-configuration` 退出 0；原行 `ModelConfigurationWorkspace DOM test: passed`。覆盖两处下拉框和保存、无记录/失败报告可选、普通话检测计数、停用/非 chat 模型不出现在创建助手可选项。
- 会话错误提示脚本：`shared authoring canvas state: 5 passed, 0 failed`。
- 表单页面相关 DOM 脚本：`tests 172`、`pass 172`、`fail 0`、`skipped 0`，退出 0（`frontend-form.log`）。
- TypeScript：`tsc --noEmit --incremental false` 退出 0，日志 `tsc.log` 无错误。
- 初次新增会话测试漏传必需的 `is_admin`，已修正测试调用；初次管理页校验发现高级设置还有旧拦截引用，已清除并补测。这些失败没有被记为通过；上述为最终完整相关运行结果。
- 本工作区未安装依赖，临时链接本机主工作区已有的 frontend / agent-runtime node_modules；验证后已移除这两处链接。

## 本机真实验证

只连接本机 PostgreSQL 与 Redis，脚本中均有回环地址断言。使用本机现有普通 `member` 账户，无管理员身份代跑创作路径；未展示任何用户或患者身份。

执行前记录：创建助手路由 `general_capability_authoring_v1` → `llmm_50f0f6860d0547d08b39fb91f74a435b`，capability `chat`、description `null`、is_bootstrap `false`。指定实验模型 `llmm_f05d23c4b24840b0a9f15911cda1816f / qwen3.6-35b-a3b` 与其 `aiapi-thinking-experiment` 专用供应商均为 disabled；供应商只含该模型。

通过平台 `set_provider_status`、`set_model_status` 临时启用，再用 `set_task_routes` 只修改创建助手这一条路由。实际返回 `updated_count=1`，精确解析得到指定 35B，`route_is_available=true`。管理员读取到该模型最近一次检测为 **6 题过 5 题**，本次成功设置和调用没有被这一结果阻断（`route-switched.json`）。

两条路径均使用上一轮固定口语需求：

> 做一个把上传的 CSV 用脚本清洗并输出汇总文件的能力，需要在隔离环境里执行脚本。

| 路径 | 实际结果 | 耗时 | 证据 |
| --- | --- | ---: | --- |
| `draft_form_from_text` | 正常返回七个分栏，`fallback_reason=null`，没有走失败兜底 | 2.74 秒 | `form-result.json`、`outcomes.json` |
| `create_session` + 首轮 `run_turn` | 会话成功建立；首轮 `state=succeeded`，产出 `revision=1` 的有效候选草稿 | 46.01 秒 | `session-created.json`、`session-result.json`、`outcomes.json` |

会话 ID：`gas_25edb4e20a8b4841baebf947edea27d0`。草稿留在本机供主会话查看，没有执行 apply/publish，也未创建 Skill/Version/package。按用户决定，本次只验证正常返回，不对内容评分，不将生成候选当作沙箱真实文件处理验收。

本次实际 8 次 API 尝试全部 HTTP 200，全部使用指定实验 model_id；prompt `403,486` tokens，completion `4,494` tokens，共 `407,980` tokens，未调用其他模型。证据 `attempts.json`、`usage-summary.json`。

## 恢复读回、回退与交接

在 `finally` 中使用平台函数恢复原创建助手路由，再停用实验 model 和专用 provider；随后重新读库并比较（`before.json`、`after.json`、`cleanup.json`）：

- 原路由完整恢复为 `llmm_50f0f6860d0547d08b39fb91f74a435b / chat / description=null / is_bootstrap=false`。
- 实验 model=`disabled`，专用 provider=`disabled`。
- 全部模型配置/默认标志、全部供应商状态、全部任务路由、Registry 全局停用开关，与执行前比较均为 `true`；其余条目、路由和设置没有变化。
- 该实验模型的检测记录数量仍为 `3 → 3`，未新增资格检测记录。配置版本 `76 → 82` 是启用、切路由、恢复、停用共六次平台操作的正常审计递增，不是更改全局模型策略。
- 监督进程退出 0，恢复比较全部通过；没有遗留启用的实验模型或临时路由。
- 两个资格脚本、默认对话治理生产文件、共享单份收据判定文件均与基线字节一致；资料问答选模函数已单独对比一致。
- 全程未连接两台测试机，未部署，未 commit。工作区保留本次及上一轮文件提示的完整未提交 diff。

代码如需回退，由主会话按本报告的修改块反向恢复创建助手治理和管理页展示，保留用户决定继续使用的两处文件提示及其他人的改动；本机配置已经恢复，无待执行回退操作。

- **Now**：本批“只出报告不拦”已完成；本机自动检查与两条真实调用通过，可交主会话审核。
- **Later**：Claude 按用户决定在验证机浏览器以普通用户身份新建表格、病历、文件三类技能，做真正的可用性验收；本会话不连接或部署测试机。
- **Not needed**：继续修六题闸门、保留窗口判定、迁移/删除旧检测记录、改变默认对话资格规则或全局模型策略。

FIX_READY

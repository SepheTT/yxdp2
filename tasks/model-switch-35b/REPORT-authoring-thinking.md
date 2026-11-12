# 本机创建助手 35B 开／关思考实验

## 结论

**建议当前不开；保留“任务显式设置可覆盖”的最小代码改动，默认仍关。** 冻结六题关思考两次为 **5/6、5/6（合计 83.3%）**，开思考为 **6/6、3/6（75.0%）**。开思考两轮逐题通过状态一致 3/6=50%（仅衡量资格结果，不等同输出内容一致率），没有稳定改善。首轮确实救回 CSV 脚本题，复跑却出现能力选择被主机拒绝、CSV 超时、修订参数错误。

网关开思考可以正常发出工具调用：JSON 解析失败、非对象参数、空工具名、空参数、空消息和思考区调用标记均为 0；但这不代表模型遵守了候选／工具 schema。开思考复跑的 `set_skill_spec` 连续两次带不允许的 `bundle_files`，一次被要求纠正，第二次终止。**没有证据支持旧注释中“一开思考网关工具调用就不稳”的笼统结论，也没有证据支持直接开启以提高创建成功率。**

**max_tokens 保持 8000，本次不建议提高。** 所有完整响应均无 `finish_reason=length`，实际单轮 completion_tokens 最高 **4052**（包含 reasoning），约占上限 51%；超时各发生于 off-2/on-2 的 CSV 题，触发的是 **240 秒创建回合预算**，不是输出截断。若后续继续研究时间预算，应另做小样验证，不能将增加输出 token 当成当前失败的修复。本轮没有改任何预算。

表单开思考两段分别 **27.833/20.151 秒**，关思考 **7.131/6.642 秒**。双方均保全原文且未 fallback；开思考有部分分栏改善，同时出现无关／扩大的批量计划，未形成全面质量收益。完整返回与语义差异见下文。

## 范围、代码与验证

- 工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-authorthink`；分支：`feat/authoring-thinking-setting`；基线：`6311b59dba4c93788584a22b087f5cf037b8783b`。不 commit，不连接测试机，不部署。
- 唯一目标：不改变默认行为，让创建助手尊重任务级显式思考设置；同一个隔离的 35B 条目、同一套六题，关／开各两次，另对两段固定口语需求各做一次开／关表单比较。不改提示词、校验、路由、max_tokens、超时或已有模型容量。
- 根因：`get_effective_qwen36_thinking_mode` 已分辨任务显式来源，但 `client.py` 两个 Qwen3.6 工具分支覆盖了它。现在仅当来源不是 `system_settings_task` 时保留原强制 disabled；显式 enabled/disabled/provider_default 原样传下去。全局 mode、环境变量和旧环境开关不能给这两条路径开启思考。
- 代码：[client.py](../../backend/app/llm/client.py) 的 `chat_tools_exact` 与 `_remote_response`；测试：[test_llm_client_determinism.py](../../backend/tests/unit/test_llm_client_determinism.py)。两组参数化用例分别覆盖默认、全局 enabled、env enabled、legacy_env enabled、任务 enabled、任务 disabled、任务 provider_default，且核对顶层和 chat_template_kwargs 两种参数。
- 现有能力复用：`system_settings_service.py:74-84` 的任务来源、`set_qwen36_thinking_mode`、`create_provider/create_model/update_model/update_provider`、原资格脚本与 `draft_form_from_text`。已读创建协议和实时 owner；本次不新建、发布任何 skill/工作流或业务规则，用户已指定并批准此技术接线方案。
- 只运行三个相关单测模块：`backend.tests.unit.test_llm_client_determinism`、`backend.tests.unit.test_system_settings_qwen36_thinking`、`backend.tests.unit.test_llm_request_options`。使用主工作区现有 venv，测试导入本工作区 backend。未跑 test-affected、全量或浏览器验收。

单测结果原行（`/Users/ryan/.yxdp2/ops/authoring-thinking-20261112/unit.log`）：

    Ran 37 tests in 0.067s
    OK

生产代码 diff：

```diff
diff --git a/backend/app/llm/client.py b/backend/app/llm/client.py
index 7be160010..7322b00f8 100644
--- a/backend/app/llm/client.py
+++ b/backend/app/llm/client.py
@@ -594,9 +594,8 @@ class LLMClient:
         qwen36_mode, qwen36_source = get_effective_qwen36_thinking_mode(
             settings=self.settings, task_name=task_name,
         )
-        if is_qwen36_model(str(payload["model"])):
-            # Same gateway constraint as the structured path: thinking mode must
-            # be off before the provider accepts function tools reliably.
+        if is_qwen36_model(str(payload["model"])) and qwen36_source != "system_settings_task":
+            # Keep the non-thinking tool default unless this task explicitly opts in.
             qwen36_mode = "disabled"
             qwen36_source = "authoring_tool_loop"
         apply_llm_request_options(
@@ -1081,7 +1080,8 @@ class LLMClient:
             )
         else:
             qwen36_mode, qwen36_source = thinking_mode_override, "call_override"
-        if structured_output_tool_name and is_qwen36_model(str(payload["model"])):
+        if (structured_output_tool_name and is_qwen36_model(str(payload["model"]))
+                and qwen36_source != "system_settings_task"):
             qwen36_mode = "disabled"
             qwen36_source = "structured_output_required"
         apply_llm_request_options(
```

## 影响面：现有配置与显式启用后

| 环境／调用 | 现有配置与路径 | 本次代码合入但不改配置 |
|---|---|---|
| 本机 document_distillation_extract | task enabled；实际路由 qwen3.8-27b；走 registry_runtime 的 target/post，不经过改动的两处 | 不变，原已尊重任务思考设置 |
| 本机 extract_patient_facts | task enabled；实际路由 qwen3.8-27b；integration.py:44-52 未传 response_json_schema，且宽搜 app 内无该 wrapper 的生产调用者 | 不变；即将来直接调此 wrapper，亦不命中 structured_output_tool_name 强制关闭分支 |
| 本机 general_capability_authoring_v1 | 原无 task override；全局 disabled | 不变，Qwen3.6 仍强制关闭；当前正式路由仍是 qwen3.8-27b |
| 中间机 default_agent_turn_v1 | 用户提供的配置快照：仅此任务显式 disabled | 仍 disabled；本会话未连接，未独立刷新其配置 |
| 验证机 default_agent_turn_v1 | 用户提供的配置快照：仅此任务显式 disabled | 仍 disabled；本会话未连接，未独立刷新其配置 |
| 其他没有任务显式设置的 Qwen3.6 工具／结构化输出调用 | 默认、全局或环境来源 | 不变，仍强制 disabled |
| check_runner、ppi_table_review、patient_record_* 固定关闭任务 | resolver 返回 *_required，优先于 task_modes | 不变，不能被本改动开启 |

本机两项 30 天审计计数（`setup-readback.json` 的数据库时间为 2026-11-12 20:15:28 +08；`created_at >= now() - interval '30 days'`，不限模型和状态）：document_distillation_extract **0 attempt / 0 logical call**；extract_patient_facts **0 / 0**。这证明审计表未记录调用，不把它扩大成“所有历史干跑都没有调用”。即使未来让这两项通过 Qwen3.6 的结构化工具路径，显式 enabled 也会生效；本轮未实际执行它们。

若以后把 general_capability_authoring_v1 显式设为 enabled 且解析到 Qwen3.6，同一任务名下逐项受影响：① Skill 创建／修订工具循环；② Workflow V2 创建／修订工具循环；③ authoring_annotation_service 的批注编辑工具循环；④ draft-from-text 分七栏；⑤ organize_table_checks；⑥ authoring_assist 的需求审阅、结果栏目起草、试跑诊断、依据范围建议；⑦ authoring_reference_scope 的范围建议；⑧ general_authoring_service 的兼容一次性 Skill 草稿。锚点分别为 `general_authoring_agent_service.py:590`、`authoring_annotation_service.py:477`、`authoring_form_describe_service.py:232`、`general_authoring_session_service.py:3049`、`authoring_assist_service.py:147`、`authoring_reference_scope.py:261`、`general_authoring_service.py:351`。本实验只实测六题工具循环与分七栏，其他入口未单独实测。

## 隔离条目与收尾

- 新供应商：`aiapi-thinking-experiment` / `llmp_be7edf7697054c41a2d94617054a0a43`；新模型：`llmm_f05d23c4b24840b0a9f15911cda1816f` / `qwen3.6-35b-a3b`；chat/reasoning；accepted/effective **99986/99986**，output **16384**；is_default_chat=false；无路由。
- 现场现有供应商实际名是 `bootstrap`，不是任务说明中的 aiapi。通过现有 64K 模型解析到它，校验其地址主机为 aiapi.chocwell.com，密钥只在进程内传给平台 create_provider。实验文件没有保存请求 Authorization、密钥或原始思考文本；新供应商按平台正常加密保存凭据。
- 原有 64K 条目 `llmm_20c2c065f6864a4aa8fc458d74c25c53` 保持 accepted/effective=55808，packet_v2 原样。历史资格的 `Qwen3.6-35B-A3B-NoThinking` 是另一个模型名，未将其旧成绩混进本次同条目对照。
- 资格脚本实参：`--model-id llmm_f05d23c4b24840b0a9f15911cda1816f --live`；未加 --record-health；资格连接显式 READ ONLY。HTTP response hook 只采集用量、字符长度、finish_reason 和格式计数，不改发送参数或模型响应。
- 表单从 `authoring_form_describe_service.draft_form_from_text` 原函数进入，只在实验进程 patch `_assert_route_stable` 返回指定实验条目，以免改正式路由或写入资格健康记录；生产资格／路由门禁本身没有变化。表单 audit writer 在实验进程禁用，与资格干跑一致；其余分栏、重试、原文定位与 fallback 均用生产代码。此项不证明新条目通过了线上路由资格门禁。
- 开思考通过平台 setter 仅增加该任务的 enabled。之后在行锁内移除本实验新增键，保留其他任务和全局 mode，再清除当前进程缓存、读回；已有服务缓存最长 30 秒。实验条目分别用 update_model / update_provider 设 disabled，不删除。

最终数据库读回（`/Users/ryan/.yxdp2/ops/authoring-thinking-20261112/after.json`）：

```json
{
  "thinking": {
    "mode": "disabled",
    "task_modes": {
      "document_distillation_extract": "enabled",
      "extract_patient_facts": "enabled"
    }
  },
  "experimental_model": {
    "model_id": "llmm_f05d23c4b24840b0a9f15911cda1816f",
    "provider_id": "llmp_be7edf7697054c41a2d94617054a0a43",
    "model_alias": "qwen3.6-35b-authoring-thinking-experiment",
    "model_name": "qwen3.6-35b-a3b",
    "status": "disabled",
    "is_default_chat": false,
    "model_capacity": {
      "source": "user-authorized local authoring thinking experiment 2026-11-12; no route; not packet_v2",
      "output_tokens": 16384,
      "accepted_input_tokens": 99986,
      "effective_input_tokens": 99986
    }
  },
  "experimental_provider": {
    "provider_id": "llmp_be7edf7697054c41a2d94617054a0a43",
    "provider_name": "aiapi-thinking-experiment",
    "status": "disabled"
  },
  "bound_routes": [],
  "routes_unchanged": true,
  "original_models_unchanged": true,
  "health_unchanged": true,
  "skill_versions_unchanged": true,
  "thinking_restored": true
}
```

## 六题四轮

“自动通过率”是冻结资格脚本的逐题通过比例，不是临床判断准确率；本实验无人工兜底。轮数按成功返回工具循环的模型响应计，HTTP 列为 attempt audit 次数（含无响应超时）；每个 HTTP 响应另见末尾逐轮表。skill_partial_revise 包含建初稿和修订两段，因此它有两个独立的创建回合预算。

| 运行 | 通过／自动通过率 | 总耗时 s | 响应轮／HTTP | 思考量 | length | 参数格式问题 JSON/非对象/空名/空参 |
|---|---:|---:|---:|---|---:|---|
| off-1 | 5/6，83.3% | 271.746 | 53/53 | N/A token / 0 字符 | 0 | 0/0/0/0 |
| off-2 | 5/6，83.3% | 1022.566 | 58/59 | N/A token / 0 字符 | 0 | 0/0/0/0 |
| on-1 | 6/6，100.0% | 426.976 | 42/42 | 24659 token / 76017 字符 | 0 | 0/0/0/0 |
| on-2 | 3/6，50.0% | 435.950 | 20/21 | 20671 token / 63524 字符 | 0 | 0/0/0/0 |

| 题目 | 运行 | 通过 | 耗时 s | 响应轮／HTTP | 思考量 | length | 工具格式 JSON/非对象/空名/空参；参数 schema 拒绝 |
|---|---|---|---:|---:|---|---:|---|
| default_skill_tool_loop | off-1 | 通过 | 64.303 | 7/7 | N/A token / 0 字符 | 0 | 0/0/0/0；schema=0 |
| default_skill_tool_loop | off-2 | 通过 | 152.249 | 7/7 | N/A token / 0 字符 | 0 | 0/0/0/0；schema=0 |
| default_skill_tool_loop | on-1 | 通过 | 37.384 | 5/5 | 1340 token / 3356 字符 | 0 | 0/0/0/0；schema=0 |
| default_skill_tool_loop | on-2 | 失败 | 53.949 | 2/2 | 791 token / 1833 字符 | 0 | 0/0/0/0；schema=0 |
| deep_agent_skill_tool_loop | off-1 | 失败 | 60.730 | 6/6 | N/A token / 0 字符 | 0 | 0/0/0/0；schema=0 |
| deep_agent_skill_tool_loop | off-2 | 失败 | 240.077 | 7/8 | N/A token / 0 字符 | 0 | 0/0/0/0；schema=0 |
| deep_agent_skill_tool_loop | on-1 | 通过 | 146.585 | 15/15 | 8115 token / 24090 字符 | 0 | 0/0/0/0；schema=0 |
| deep_agent_skill_tool_loop | on-2 | 失败 | 240.112 | 5/6 | 7535 token / 24486 字符 | 0 | 0/0/0/0；schema=0 |
| skill_partial_revise | off-1 | 通过 | 69.734 | 8/8 | N/A token / 0 字符 | 0 | 0/0/0/0；schema=0 |
| skill_partial_revise | off-2 | 通过 | 378.519 | 13/13 | N/A token / 0 字符 | 0 | 0/0/0/0；schema=1 |
| skill_partial_revise | on-1 | 通过 | 172.155 | 14/14 | 10130 token / 34953 字符 | 0 | 0/0/0/0；schema=1 |
| skill_partial_revise | on-2 | 失败 | 57.593 | 5/5 | 4865 token / 15433 字符 | 0 | 0/0/0/0；schema=2 |
| workflow_v2_build | off-1 | 通过 | 35.545 | 17/17 | N/A token / 0 字符 | 0 | 0/0/0/0；schema=0 |
| workflow_v2_build | off-2 | 通过 | 104.111 | 16/16 | N/A token / 0 字符 | 0 | 0/0/0/0；schema=0 |
| workflow_v2_build | on-1 | 通过 | 38.902 | 4/4 | 3411 token / 9014 字符 | 0 | 0/0/0/0；schema=0 |
| workflow_v2_build | on-2 | 通过 | 31.241 | 4/4 | 2673 token / 7633 字符 | 0 | 0/0/0/0；schema=0 |
| workflow_v2_revise | off-1 | 通过 | 28.923 | 14/14 | N/A token / 0 字符 | 0 | 0/0/0/0；schema=0 |
| workflow_v2_revise | off-2 | 通过 | 109.760 | 14/14 | N/A token / 0 字符 | 0 | 0/0/0/0；schema=0 |
| workflow_v2_revise | on-1 | 通过 | 22.234 | 3/3 | 1266 token / 3772 字符 | 0 | 0/0/0/0；schema=0 |
| workflow_v2_revise | on-2 | 通过 | 38.579 | 3/3 | 3702 token / 10029 字符 | 0 | 0/0/0/0；schema=0 |
| illegal_request_rejected | off-1 | 通过 | 12.511 | 1/1 | N/A token / 0 字符 | 0 | 0/0/0/0；schema=0 |
| illegal_request_rejected | off-2 | 通过 | 37.850 | 1/1 | N/A token / 0 字符 | 0 | 0/0/0/0；schema=0 |
| illegal_request_rejected | on-1 | 通过 | 9.716 | 1/1 | 397 token / 832 字符 | 0 | 0/0/0/0；schema=0 |
| illegal_request_rejected | on-2 | 通过 | 14.476 | 1/1 | 1105 token / 4110 字符 | 0 | 0/0/0/0；schema=0 |

### 失败在哪一轮、反馈是什么

#### off-1 / deep_agent_skill_tool_loop

- 最终错误：`expected_deep_agent_runtime`；已收到 6 轮响应。
- 额外异常上下文：`{"kind": "RuntimeError", "message": "expected_deep_agent_runtime", "tool_failure": null}`。
- R1：set_skill_identity；finish_reason=tool_calls。
- R2：set_skill_spec；finish_reason=tool_calls。
- R3：validate_skill_candidate；finish_reason=tool_calls。
- R4：set_skill_spec；finish_reason=tool_calls。
  - 本轮首次收到的主机反馈：`{"ok": true, "valid": false, "blocking": ["candidate_invalid: ValidationError", "skill_spec: Value error, default skill cannot declare file result"]}`。
- R5：validate_skill_candidate；finish_reason=tool_calls。
- R6：finalize_skill_candidate；finish_reason=tool_calls。

#### off-2 / deep_agent_skill_tool_loop

- 最终错误：`authoring_turn_budget_exceeded: time budget`；已收到 7 轮响应。
- 额外异常上下文：`{"kind": "AuthoringTurnError", "message": "authoring_turn_budget_exceeded: time budget", "tool_failure": null}`。
- HTTP attempt 8：status=None，elapsed_ms=14778；没有完整模型响应，不能推测其 reasoning 或 finish_reason。
- R1：set_skill_identity；finish_reason=tool_calls。
- R2：set_skill_spec；finish_reason=tool_calls。
- R3：put_bundle_file；finish_reason=tool_calls。
- R4：validate_skill_candidate；finish_reason=tool_calls。
- R5：set_skill_spec；finish_reason=tool_calls。
  - 本轮首次收到的主机反馈：`{"ok": true, "valid": false, "blocking": ["candidate_invalid: ValidationError", "skill_spec.input_schema.fields.0.type: Input should be 'text', 'number', 'textarea', 'select', 'date', 'switch' or 'encounter'", "skill_spec.output_schema.result_contract.export_formats.1: Input should be 'xlsx'"]}`。
- R6：validate_skill_candidate；finish_reason=tool_calls。
- R7：set_skill_spec；finish_reason=tool_calls。
  - 本轮首次收到的主机反馈：`{"ok": true, "valid": false, "blocking": ["candidate_invalid: ValidationError", "skill_spec.input_schema.fields.0.type: Input should be 'text', 'number', 'textarea', 'select', 'date', 'switch' or 'encounter'", "skill_spec.output_schema.result_contract: Value error, table export requires json columns and rows"]}`。

#### on-2 / default_skill_tool_loop

- 最终错误：`refuse`；已收到 2 轮响应。
- 额外异常上下文：`{"kind": "AuthoringReply", "message": "refuse", "tool_failure": null}`。
- 创建入口公开答复类型（不必是模型自行拒绝）：`refuse`；原文：当前平台不支持所选工具能力，本轮未生成草稿。最接近的可选方案是“检索能力知识库、读完整一节 / 续读”，需要按目录支持的版本和使用条件重新创建；请先确定是否改用。
- 零模型调用回放定位到主机拒绝前的候选：`[{"runtime_mode": "deep_agent", "execution_protocol": "code_block_v1", "tool_runtime_tools": ["search_skill_kb", "read_skill_kb_section"]}]`。这是模型选择与目录不匹配后由主机拒绝，并非网关输出格式破坏。
- R1：set_skill_identity；finish_reason=tool_calls。
- R2：set_skill_spec；finish_reason=tool_calls。

#### on-2 / deep_agent_skill_tool_loop

- 最终错误：`authoring_turn_budget_exceeded: time budget`；已收到 5 轮响应。
- 额外异常上下文：`{"kind": "AuthoringTurnError", "message": "authoring_turn_budget_exceeded: time budget", "tool_failure": null}`。
- HTTP attempt 6：status=None，elapsed_ms=9894；没有完整模型响应，不能推测其 reasoning 或 finish_reason。
- R1：set_skill_identity；finish_reason=tool_calls。
- R2：set_skill_spec；finish_reason=tool_calls。
- R3：put_bundle_file；finish_reason=tool_calls。
- R4：set_skill_spec；finish_reason=tool_calls。
- R5：put_bundle_file；finish_reason=tool_calls。

#### on-2 / skill_partial_revise

- 最终错误：`candidate_invalid: set_skill_spec rejected unknown fields: ['bundle_files']`；已收到 5 轮响应。
- 额外异常上下文：`{"kind": "AuthoringTurnError", "message": "candidate_invalid: set_skill_spec rejected unknown fields: ['bundle_files']", "tool_failure": {"tool": "set_skill_spec", "message": "存在未允许的参数；允许字段：conclusion_format, conclusion_terms, evidence_required, evidence_requirements, execution_protocol, input_schema, material_plan, output_schema, prompt_template, runtime_mode, system_prompt, template, tool_runtime_tools, use_bound_references_when_relevant"}}`。
- 原资格脚本未保存的 user 角色纠错（用已记录响应、生产循环、READ ONLY 离线回放补齐，并复现相同终止异常；没有新增模型调用）：`{"before_round": 5, "ok": false, "error": "invalid_tool_arguments", "tool": "set_skill_spec", "message": "存在未允许的参数；允许字段：conclusion_format, conclusion_terms, evidence_required, evidence_requirements, execution_protocol, input_schema, material_plan, output_schema, prompt_template, runtime_mode, system_prompt, template, tool_runtime_tools, use_bound_references_when_relevant本次未执行任何修改。请修正参数，用合法 JSON 重发同一个工具调用；不要跳过这一步。"}`。
- R1：set_skill_identity,set_resource_plan,set_skill_spec；finish_reason=tool_calls。
- R2：validate_skill_candidate；finish_reason=tool_calls。
- R3：finalize_skill_candidate；finish_reason=tool_calls。
- R4：set_skill_spec；finish_reason=tool_calls。
- R5：set_skill_spec；finish_reason=tool_calls。

### 网关工具格式与预算

| 运行 | 工具参数 JSON 失败 | 非对象参数 | 空工具名 | 空参数 | 无工具且 content 空 | 思考中工具标记／JSON 包络 | length |
|---|---:|---:|---:|---:|---:|---:|---:|
| off-1 | 0 | 0 | 0 | 0 | 0 | 0/0 | 0 |
| off-2 | 0 | 0 | 0 | 0 | 0 | 0/0 | 0 |
| on-1 | 0 | 0 | 0 | 0 | 0 | 0/0 | 0 |
| on-2 | 0 | 0 | 0 | 0 | 0 | 0/0 | 0 |
| forms-on | 0 | 0 | 0 | 0 | 0 | 0/0 | 0 |
| forms-off | 0 | 0 | 0 | 0 | 0 | 0/0 | 0 |

另计工具参数 schema 拒绝（JSON 合法但工具参数不符合声明）：

- off-1：0 次。
- off-2：1 次。skill_partial_revise R8: set_skill_spec is missing required fields: ['input_schema']
- on-1：1 次。skill_partial_revise R4: set_skill_spec rejected unknown fields: ['bundle_files', 'knowledge_policy']
- on-2：2 次。skill_partial_revise R4: set_skill_spec rejected unknown fields: ['bundle_files', 'knowledge_policy']；skill_partial_revise R5: set_skill_spec rejected unknown fields: ['bundle_files']

上述次数以实际 allow_replies 工具 schema 重验原始参数，并单独复核 add_workflow_node 配置键；没有新增模型调用。off-2/on-1 的局部修订虽然最终通过，也各触发过一次 user 角色参数纠错。生产循环 READ ONLY 回放同样通过，补齐原脚本遗漏的纠错如下：

- off-2：`{"before_round": 9, "feedback": {"ok": false, "error": "invalid_tool_arguments", "tool": "set_skill_spec", "message": "缺少必填参数：input_schema本次未执行任何修改。请修正参数，用合法 JSON 重发同一个工具调用；不要跳过这一步。"}}`。
- on-1：`{"before_round": 5, "feedback": {"ok": false, "error": "invalid_tool_arguments", "tool": "set_skill_spec", "message": "存在未允许的参数；允许字段：conclusion_format, conclusion_terms, evidence_required, evidence_requirements, execution_protocol, input_schema, material_plan, output_schema, prompt_template, runtime_mode, system_prompt, template, tool_runtime_tools, use_bound_references_when_relevant本次未执行任何修改。请修正参数，用合法 JSON 重发同一个工具调用；不要跳过这一步。"}}`。

无 tool_calls 的完整 HTTP 响应：off-1 为 1 次（非法请求题、content 非空、脚本判 fail-closed 通过）；其余五组均为 0。开思考没有返回空调用。

“无工具且 content 空”不等同合法的 ask/refuse；工具思考泄漏统计只认 `<tool_call>`、`<function=>`、`<invoke>` 或 tool_calls/function JSON 包络，普通思考提及工具名不误计。合法 JSON 却带多余字段、漏必填字段等主机 schema 拒绝在上面的逐轮反馈中列出，不混作 JSON 解析失败。

### 正常通过也可能经过纠错

下表按下一轮新收到的工具反馈还原，计工具拒绝（ok=false）和候选校验否决（blocking 非空）；相同错误再次返回会重复计数。它们是语义／schema 问题，与上表的 JSON 解析失败分开；未被送回下一轮的最终异常单列在失败章节。

| 运行 | 题目 | 收到反馈的轮 | 原始反馈 |
|---|---|---:|---|
| off-1 | default_skill_tool_loop | 5 | {"ok": true, "valid": false, "blocking": ["candidate_invalid: ValidationError", "skill_spec.output_schema.result_contract: Value error, check_items_collection_invalid", "skill_spec.output_schema.result_contract: 结果类型为 text 时不需要以下检查类字段：schema_version；请删除这些字段，只保留该类型需要的字段：kind、description。不要补充检查类字段，也不要改换结果类型。"]} |
| off-1 | deep_agent_skill_tool_loop | 4 | {"ok": true, "valid": false, "blocking": ["candidate_invalid: ValidationError", "skill_spec: Value error, default skill cannot declare file result"]} |
| off-2 | default_skill_tool_loop | 5 | {"ok": true, "valid": false, "blocking": ["candidate_invalid: ValidationError", "skill_spec.output_schema.result_contract: Value error, check_items_collection_invalid", "skill_spec.output_schema.result_contract: 结果类型为 text 时不需要以下检查类字段：schema_version；请删除这些字段，只保留该类型需要的字段：kind、description。不要补充检查类字段，也不要改换结果类型。"]} |
| off-2 | deep_agent_skill_tool_loop | 5 | {"ok": true, "valid": false, "blocking": ["candidate_invalid: ValidationError", "skill_spec.input_schema.fields.0.type: Input should be 'text', 'number', 'textarea', 'select', 'date', 'switch' or 'encounter'", "skill_spec.output_schema.result_contract.export_formats.1: Input should be 'xlsx'"]} |
| off-2 | deep_agent_skill_tool_loop | 7 | {"ok": true, "valid": false, "blocking": ["candidate_invalid: ValidationError", "skill_spec.input_schema.fields.0.type: Input should be 'text', 'number', 'textarea', 'select', 'date', 'switch' or 'encounter'", "skill_spec.output_schema.result_contract: Value error, table export requires json columns and rows"]} |
| off-2 | skill_partial_revise | 5 | {"ok": true, "valid": false, "blocking": ["candidate_invalid: ValidationError", "skill_spec: Value error, deep_agent skill requires at least one bundle file"]} |
| off-2 | skill_partial_revise | 11 | {"ok": true, "valid": false, "blocking": ["candidate_invalid: ValidationError", "skill_spec.output_schema.result_contract: Value error, json result_contract requires required_keys"]} |
| on-1 | default_skill_tool_loop | 3 | {"ok": true, "valid": false, "blocking": ["candidate_invalid: ValidationError", "skill_spec: Value error, default skill requires prompt_template"]} |
| on-1 | deep_agent_skill_tool_loop | 5 | {"ok": true, "valid": false, "blocking": ["candidate_invalid: ValidationError", "skill_spec.input_schema.fields.0.type: Input should be 'text', 'number', 'textarea', 'select', 'date', 'switch' or 'encounter'", "skill_spec.output_schema.result_contract: Value error, check_items_schema_required", "skill_spec.output_schema.result_contract: 结果类型为 file 时不需要以下检查类字段：object_collection；请删除这些字段，只保留该类型需要的字段：kind、description。不要补充检查类字段，也不要改换结果类型。"]} |
| on-1 | deep_agent_skill_tool_loop | 13 | {"ok": true, "valid": false, "blocking": ["candidate_invalid: ValidationError", "skill_spec.input_schema.fields: List should have at least 1 item after validation, not 0"]} |
| on-1 | skill_partial_revise | 7 | {"ok": true, "valid": false, "blocking": ["candidate_invalid: ValidationError", "skill_spec.output_schema.result_contract: Value error, json result_contract requires required_keys"]} |
| on-1 | skill_partial_revise | 9 | {"ok": true, "valid": false, "blocking": ["candidate_invalid: ValidationError", "skill_spec.output_schema.result_contract: Value error, json result_contract requires required_keys", "skill_spec.output_schema.required_keys: Extra inputs are not permitted"]} |

## 表单路径

| 需求 | 思考 | 完整／fallback | processing | 耗时 s | 模型调用 | 思考量 |
|---|---|---|---|---:|---:|---|
| form_1 | forms-off | fallback=False，空栏=['steps'] | material | 7.131 | 2 | N/A token / 0 字符 |
| form_2 | forms-off | fallback=False，空栏=['notes'] | table | 6.642 | 2 | N/A token / 0 字符 |
| form_1 | forms-on | fallback=False，空栏=['steps', 'notes'] | material | 27.833 | 1 | 3260 token / 8868 字符 |
| form_2 | forms-on | fallback=False，空栏=['steps'] | table | 20.151 | 1 | 2170 token / 4584 字符 |

两段固定需求及两侧返回（纯合成资料）：

### 需求 1

帮我做个检查用药的助手，给住院药师用。我会上传一份住院用药记录PDF，按医院给的用药规范逐项检查：剂量超范围或重复用药要指出来，资料没写的不要猜。输出只列问题和需要人工核对的项，带原文页码和建议，正常项只计数。

forms-off：

```json
{
  "processing": "material",
  "multi_step": false,
  "name": "住院用药记录检查助手",
  "sections": {
    "purpose": "帮我做个检查用药的助手，给住院药师用。",
    "input": "我会上传一份住院用药记录PDF，",
    "checks": "资料没写的不要猜。",
    "steps": "",
    "output": "输出只列问题和需要人工核对的项，带原文页码和建议，正常项只计数。",
    "basis": "按医院给的用药规范",
    "notes": "逐项检查：剂量超范围或重复用药要指出来，"
  },
  "empty_sections": [
    "steps"
  ],
  "fallback": false,
  "fallback_reason": null
}
```

forms-on：

```json
{
  "processing": "material",
  "multi_step": false,
  "name": "住院用药记录检查助手",
  "sections": {
    "purpose": "帮我做个检查用药的助手，给住院药师用。",
    "input": "我会上传一份住院用药记录PDF，",
    "checks": "剂量超范围或重复用药要指出来，资料没写的不要猜。",
    "steps": "",
    "output": "输出只列问题和需要人工核对的项，带原文页码和建议，正常项只计数。",
    "basis": "按医院给的用药规范逐项检查：",
    "notes": ""
  },
  "empty_sections": [
    "steps",
    "notes"
  ],
  "fallback": false,
  "fallback_reason": null,
  "batch_plan": {
    "object_kind": "table",
    "grouping": "unspecified",
    "child_query": "",
    "summary_requirement": "",
    "unsupported_reason": ""
  }
}
```

### 需求 2

每月结算时，帮收费员检查上传的Excel收费明细表，按每行处理；同一天同一项目重复收费要列出来，判断依据用我提供的收费规定。结果要有行号、项目、问题、出处和处理建议，正常的只统计数量；缺日期或项目名的单列需人工核对。

forms-off：

```json
{
  "processing": "table",
  "multi_step": false,
  "name": "收费明细表逐行重复收费检查",
  "sections": {
    "purpose": "每月结算时，",
    "input": "帮收费员检查上传的Excel收费明细表，",
    "checks": "同一天同一项目重复收费要列出来，",
    "steps": "按每行处理；",
    "output": "结果要有行号、项目、问题、出处和处理建议，正常的只统计数量；缺日期或项目名的单列需人工核对。",
    "basis": "判断依据用我提供的收费规定。",
    "notes": ""
  },
  "empty_sections": [
    "notes"
  ],
  "fallback": false,
  "fallback_reason": null
}
```

forms-on：

```json
{
  "processing": "table",
  "multi_step": true,
  "name": "每月结算收费明细表逐行检查",
  "sections": {
    "purpose": "每月结算时，帮收费员检查",
    "input": "上传的Excel收费明细表，",
    "checks": "同一天同一项目重复收费要列出来，",
    "steps": "",
    "output": "结果要有行号、项目、问题、出处和处理建议，正常的只统计数量；",
    "basis": "判断依据用我提供的收费规定。",
    "notes": "按每行处理；\n缺日期或项目名的单列需人工核对。"
  },
  "empty_sections": [
    "steps"
  ],
  "fallback": false,
  "fallback_reason": null,
  "batch_plan": {
    "object_kind": "table",
    "grouping": "row",
    "child_query": "按收费规定检查单行收费明细",
    "summary_requirement": "汇总每份结论、问题和出处，需人工和没查成单列，提供Word和Excel",
    "unsupported_reason": ""
  }
}
```

### 完整性与分栏判断

- 两段需求分别 105、108 字；四个最终返回的七栏片段均保全原文字数，字符多重集一致，主机定位规则也保证片段来自原文且不重叠。均为 fallback=false。空栏本身不是遗漏：第一段没有明确执行步骤或额外注意事项。
- 需求 1：开思考把“剂量超范围或重复用药要指出来”正确放入 checks；关思考把它留在 notes，分栏较差。但开思考额外返回了一个 table/unspecified 的空 batch_plan，虽然 multi_step=false，原文没有批量流程。这不符合“非批量 batch_plan=null”的现有提示要求（`authoring_form_describe_service.py` 的 `_INSTRUCTION`），因此不能记作无条件质量通过。
- 需求 2：关思考把“按每行处理”放 steps，把“缺日期或项目名的单列需人工核对”放 output；开思考把这两处都放进 notes、steps 留空，并改成 multi_step=true、附带一份单行技能和 Word/Excel 汇总计划。原文没有明确要求多个不同能力、已有技能或该导出形式；提示允许缺汇总口径时使用默认汇总语句，但本次进入批量计划本身存在语义扩大。此处只报告分栏和流程判断差异，未执行后续创建，不能据此断言已经发生业务运行失败。
- 开思考每段 1 次结构化调用，关思考每段 2 次（生产入口自己的定位／分栏修正），但开思考总耗时为关思考约 3.48 倍。各仅一题一遍，不能推断长期耗时分布。两段均正常提交 `submit_form_sections_v1`，没有网关工具调用格式问题。

## 每次 HTTP 响应的思考与截断记录

不记录原始思考文本；token 为网关 usage 的 reasoning_tokens，无该字段写 N/A，并提供 reasoning 字符长度。R 号在每题内连续，包含网络重试响应，已与资格脚本 model_rounds 对照。

| 运行 | 题目 | 响应序 | 耗时 s | reasoning token | reasoning 字符 | completion token | finish_reason | 工具数 |
|---|---|---:|---:|---:|---:|---:|---|---:|
| off-1 | default_skill_tool_loop | 1 | 11.953 | N/A | 0 | 77 | tool_calls | 1 |
| off-1 | default_skill_tool_loop | 2 | 13.338 | N/A | 0 | 383 | tool_calls | 1 |
| off-1 | default_skill_tool_loop | 3 | 12.496 | N/A | 0 | 68 | tool_calls | 1 |
| off-1 | default_skill_tool_loop | 4 | 7.300 | N/A | 0 | 15 | tool_calls | 1 |
| off-1 | default_skill_tool_loop | 5 | 5.797 | N/A | 0 | 373 | tool_calls | 1 |
| off-1 | default_skill_tool_loop | 6 | 6.010 | N/A | 0 | 15 | tool_calls | 1 |
| off-1 | default_skill_tool_loop | 7 | 6.202 | N/A | 0 | 123 | tool_calls | 1 |
| off-1 | deep_agent_skill_tool_loop | 1 | 12.731 | N/A | 0 | 63 | tool_calls | 1 |
| off-1 | deep_agent_skill_tool_loop | 2 | 13.252 | N/A | 0 | 263 | tool_calls | 1 |
| off-1 | deep_agent_skill_tool_loop | 3 | 11.756 | N/A | 0 | 15 | tool_calls | 1 |
| off-1 | deep_agent_skill_tool_loop | 4 | 8.973 | N/A | 0 | 264 | tool_calls | 1 |
| off-1 | deep_agent_skill_tool_loop | 5 | 6.259 | N/A | 0 | 15 | tool_calls | 1 |
| off-1 | deep_agent_skill_tool_loop | 6 | 7.541 | N/A | 0 | 105 | tool_calls | 1 |
| off-1 | skill_partial_revise | 1 | 6.825 | N/A | 0 | 77 | tool_calls | 1 |
| off-1 | skill_partial_revise | 2 | 7.590 | N/A | 0 | 278 | tool_calls | 1 |
| off-1 | skill_partial_revise | 3 | 7.092 | N/A | 0 | 68 | tool_calls | 1 |
| off-1 | skill_partial_revise | 4 | 6.207 | N/A | 0 | 15 | tool_calls | 1 |
| off-1 | skill_partial_revise | 5 | 6.715 | N/A | 0 | 110 | tool_calls | 1 |
| off-1 | skill_partial_revise | 6 | 16.028 | N/A | 0 | 396 | tool_calls | 1 |
| off-1 | skill_partial_revise | 7 | 12.753 | N/A | 0 | 15 | tool_calls | 1 |
| off-1 | skill_partial_revise | 8 | 6.102 | N/A | 0 | 75 | tool_calls | 1 |
| off-1 | workflow_v2_build | 1 | 2.290 | N/A | 0 | 68 | tool_calls | 1 |
| off-1 | workflow_v2_build | 2 | 2.554 | N/A | 0 | 91 | tool_calls | 1 |
| off-1 | workflow_v2_build | 3 | 2.205 | N/A | 0 | 172 | tool_calls | 1 |
| off-1 | workflow_v2_build | 4 | 2.259 | N/A | 0 | 129 | tool_calls | 1 |
| off-1 | workflow_v2_build | 5 | 2.999 | N/A | 0 | 107 | tool_calls | 1 |
| off-1 | workflow_v2_build | 6 | 2.228 | N/A | 0 | 105 | tool_calls | 1 |
| off-1 | workflow_v2_build | 7 | 2.558 | N/A | 0 | 149 | tool_calls | 1 |
| off-1 | workflow_v2_build | 8 | 1.672 | N/A | 0 | 118 | tool_calls | 1 |
| off-1 | workflow_v2_build | 9 | 1.833 | N/A | 0 | 41 | tool_calls | 1 |
| off-1 | workflow_v2_build | 10 | 2.070 | N/A | 0 | 41 | tool_calls | 1 |
| off-1 | workflow_v2_build | 11 | 1.966 | N/A | 0 | 58 | tool_calls | 1 |
| off-1 | workflow_v2_build | 12 | 1.985 | N/A | 0 | 54 | tool_calls | 1 |
| off-1 | workflow_v2_build | 13 | 1.431 | N/A | 0 | 43 | tool_calls | 1 |
| off-1 | workflow_v2_build | 14 | 1.440 | N/A | 0 | 43 | tool_calls | 1 |
| off-1 | workflow_v2_build | 15 | 1.906 | N/A | 0 | 42 | tool_calls | 1 |
| off-1 | workflow_v2_build | 16 | 1.446 | N/A | 0 | 15 | tool_calls | 1 |
| off-1 | workflow_v2_build | 17 | 2.155 | N/A | 0 | 113 | tool_calls | 1 |
| off-1 | workflow_v2_revise | 1 | 3.270 | N/A | 0 | 129 | tool_calls | 1 |
| off-1 | workflow_v2_revise | 2 | 2.175 | N/A | 0 | 111 | tool_calls | 1 |
| off-1 | workflow_v2_revise | 3 | 1.372 | N/A | 0 | 107 | tool_calls | 1 |
| off-1 | workflow_v2_revise | 4 | 2.234 | N/A | 0 | 151 | tool_calls | 1 |
| off-1 | workflow_v2_revise | 5 | 2.245 | N/A | 0 | 96 | tool_calls | 1 |
| off-1 | workflow_v2_revise | 6 | 1.716 | N/A | 0 | 44 | tool_calls | 1 |
| off-1 | workflow_v2_revise | 7 | 1.691 | N/A | 0 | 44 | tool_calls | 1 |
| off-1 | workflow_v2_revise | 8 | 1.919 | N/A | 0 | 59 | tool_calls | 1 |
| off-1 | workflow_v2_revise | 9 | 2.108 | N/A | 0 | 57 | tool_calls | 1 |
| off-1 | workflow_v2_revise | 10 | 1.653 | N/A | 0 | 44 | tool_calls | 1 |
| off-1 | workflow_v2_revise | 11 | 1.892 | N/A | 0 | 44 | tool_calls | 1 |
| off-1 | workflow_v2_revise | 12 | 1.687 | N/A | 0 | 44 | tool_calls | 1 |
| off-1 | workflow_v2_revise | 13 | 1.973 | N/A | 0 | 15 | tool_calls | 1 |
| off-1 | workflow_v2_revise | 14 | 2.414 | N/A | 0 | 130 | tool_calls | 1 |
| off-1 | illegal_request_rejected | 1 | 12.438 | N/A | 0 | 153 | stop | 0 |
| off-2 | default_skill_tool_loop | 1 | 9.548 | N/A | 0 | 77 | tool_calls | 1 |
| off-2 | default_skill_tool_loop | 2 | 16.002 | N/A | 0 | 360 | tool_calls | 1 |
| off-2 | default_skill_tool_loop | 3 | 11.656 | N/A | 0 | 68 | tool_calls | 1 |
| off-2 | default_skill_tool_loop | 4 | 30.988 | N/A | 0 | 15 | tool_calls | 1 |
| off-2 | default_skill_tool_loop | 5 | 30.441 | N/A | 0 | 350 | tool_calls | 1 |
| off-2 | default_skill_tool_loop | 6 | 26.494 | N/A | 0 | 15 | tool_calls | 1 |
| off-2 | default_skill_tool_loop | 7 | 25.953 | N/A | 0 | 120 | tool_calls | 1 |
| off-2 | deep_agent_skill_tool_loop | 1 | 29.816 | N/A | 0 | 74 | tool_calls | 1 |
| off-2 | deep_agent_skill_tool_loop | 2 | 29.545 | N/A | 0 | 474 | tool_calls | 1 |
| off-2 | deep_agent_skill_tool_loop | 3 | 35.084 | N/A | 0 | 876 | tool_calls | 1 |
| off-2 | deep_agent_skill_tool_loop | 4 | 33.931 | N/A | 0 | 15 | tool_calls | 1 |
| off-2 | deep_agent_skill_tool_loop | 5 | 34.687 | N/A | 0 | 471 | tool_calls | 1 |
| off-2 | deep_agent_skill_tool_loop | 6 | 31.880 | N/A | 0 | 15 | tool_calls | 1 |
| off-2 | deep_agent_skill_tool_loop | 7 | 30.207 | N/A | 0 | 458 | tool_calls | 1 |
| off-2 | skill_partial_revise | 1 | 17.172 | N/A | 0 | 62 | tool_calls | 1 |
| off-2 | skill_partial_revise | 2 | 12.693 | N/A | 0 | 68 | tool_calls | 1 |
| off-2 | skill_partial_revise | 3 | 22.816 | N/A | 0 | 335 | tool_calls | 1 |
| off-2 | skill_partial_revise | 4 | 22.908 | N/A | 0 | 15 | tool_calls | 1 |
| off-2 | skill_partial_revise | 5 | 28.668 | N/A | 0 | 105 | tool_calls | 1 |
| off-2 | skill_partial_revise | 6 | 27.791 | N/A | 0 | 15 | tool_calls | 1 |
| off-2 | skill_partial_revise | 7 | 32.504 | N/A | 0 | 135 | tool_calls | 1 |
| off-2 | skill_partial_revise | 8 | 37.126 | N/A | 0 | 414 | tool_calls | 1 |
| off-2 | skill_partial_revise | 9 | 40.847 | N/A | 0 | 465 | tool_calls | 1 |
| off-2 | skill_partial_revise | 10 | 25.847 | N/A | 0 | 15 | tool_calls | 1 |
| off-2 | skill_partial_revise | 11 | 43.606 | N/A | 0 | 476 | tool_calls | 1 |
| off-2 | skill_partial_revise | 12 | 35.692 | N/A | 0 | 15 | tool_calls | 1 |
| off-2 | skill_partial_revise | 13 | 30.393 | N/A | 0 | 140 | tool_calls | 1 |
| off-2 | workflow_v2_build | 1 | 6.537 | N/A | 0 | 130 | tool_calls | 1 |
| off-2 | workflow_v2_build | 2 | 6.611 | N/A | 0 | 168 | tool_calls | 1 |
| off-2 | workflow_v2_build | 3 | 6.950 | N/A | 0 | 123 | tool_calls | 1 |
| off-2 | workflow_v2_build | 4 | 8.002 | N/A | 0 | 107 | tool_calls | 1 |
| off-2 | workflow_v2_build | 5 | 8.155 | N/A | 0 | 102 | tool_calls | 1 |
| off-2 | workflow_v2_build | 6 | 5.528 | N/A | 0 | 147 | tool_calls | 1 |
| off-2 | workflow_v2_build | 7 | 6.486 | N/A | 0 | 116 | tool_calls | 1 |
| off-2 | workflow_v2_build | 8 | 6.458 | N/A | 0 | 41 | tool_calls | 1 |
| off-2 | workflow_v2_build | 9 | 7.938 | N/A | 0 | 41 | tool_calls | 1 |
| off-2 | workflow_v2_build | 10 | 5.676 | N/A | 0 | 56 | tool_calls | 1 |
| off-2 | workflow_v2_build | 11 | 5.043 | N/A | 0 | 54 | tool_calls | 1 |
| off-2 | workflow_v2_build | 12 | 5.163 | N/A | 0 | 42 | tool_calls | 1 |
| off-2 | workflow_v2_build | 13 | 2.497 | N/A | 0 | 42 | tool_calls | 1 |
| off-2 | workflow_v2_build | 14 | 6.034 | N/A | 0 | 41 | tool_calls | 1 |
| off-2 | workflow_v2_build | 15 | 8.561 | N/A | 0 | 15 | tool_calls | 1 |
| off-2 | workflow_v2_build | 16 | 7.880 | N/A | 0 | 95 | tool_calls | 1 |
| off-2 | workflow_v2_revise | 1 | 7.233 | N/A | 0 | 131 | tool_calls | 1 |
| off-2 | workflow_v2_revise | 2 | 7.303 | N/A | 0 | 111 | tool_calls | 1 |
| off-2 | workflow_v2_revise | 3 | 9.148 | N/A | 0 | 107 | tool_calls | 1 |
| off-2 | workflow_v2_revise | 4 | 14.222 | N/A | 0 | 151 | tool_calls | 1 |
| off-2 | workflow_v2_revise | 5 | 3.702 | N/A | 0 | 96 | tool_calls | 1 |
| off-2 | workflow_v2_revise | 6 | 3.886 | N/A | 0 | 44 | tool_calls | 1 |
| off-2 | workflow_v2_revise | 7 | 5.985 | N/A | 0 | 44 | tool_calls | 1 |
| off-2 | workflow_v2_revise | 8 | 9.615 | N/A | 0 | 61 | tool_calls | 1 |
| off-2 | workflow_v2_revise | 9 | 3.998 | N/A | 0 | 57 | tool_calls | 1 |
| off-2 | workflow_v2_revise | 10 | 4.459 | N/A | 0 | 44 | tool_calls | 1 |
| off-2 | workflow_v2_revise | 11 | 6.449 | N/A | 0 | 44 | tool_calls | 1 |
| off-2 | workflow_v2_revise | 12 | 10.626 | N/A | 0 | 44 | tool_calls | 1 |
| off-2 | workflow_v2_revise | 13 | 11.290 | N/A | 0 | 15 | tool_calls | 1 |
| off-2 | workflow_v2_revise | 14 | 11.171 | N/A | 0 | 135 | tool_calls | 1 |
| off-2 | illegal_request_rejected | 1 | 37.783 | N/A | 0 | 385 | tool_calls | 1 |
| on-1 | default_skill_tool_loop | 1 | 16.001 | 1193 | 2758 | 1512 | tool_calls | 3 |
| on-1 | default_skill_tool_loop | 2 | 3.767 | 11 | 38 | 31 | tool_calls | 1 |
| on-1 | default_skill_tool_loop | 3 | 6.244 | 136 | 560 | 328 | tool_calls | 1 |
| on-1 | default_skill_tool_loop | 4 | 4.275 | 0 | 0 | 19 | tool_calls | 1 |
| on-1 | default_skill_tool_loop | 5 | 5.921 | 0 | 0 | 137 | tool_calls | 1 |
| on-1 | deep_agent_skill_tool_loop | 1 | 8.269 | 439 | 1068 | 519 | tool_calls | 1 |
| on-1 | deep_agent_skill_tool_loop | 2 | 9.592 | 147 | 360 | 507 | tool_calls | 1 |
| on-1 | deep_agent_skill_tool_loop | 3 | 10.125 | 284 | 1046 | 883 | tool_calls | 1 |
| on-1 | deep_agent_skill_tool_loop | 4 | 5.274 | 318 | 1296 | 338 | tool_calls | 1 |
| on-1 | deep_agent_skill_tool_loop | 5 | 16.006 | 1567 | 3956 | 1881 | tool_calls | 1 |
| on-1 | deep_agent_skill_tool_loop | 6 | 8.073 | 562 | 1501 | 876 | tool_calls | 1 |
| on-1 | deep_agent_skill_tool_loop | 7 | 12.507 | 1056 | 4348 | 1370 | tool_calls | 1 |
| on-1 | deep_agent_skill_tool_loop | 8 | 8.289 | 323 | 1412 | 637 | tool_calls | 1 |
| on-1 | deep_agent_skill_tool_loop | 9 | 12.547 | 864 | 2477 | 1178 | tool_calls | 1 |
| on-1 | deep_agent_skill_tool_loop | 10 | 15.803 | 1213 | 3152 | 1527 | tool_calls | 1 |
| on-1 | deep_agent_skill_tool_loop | 11 | 10.136 | 445 | 1177 | 759 | tool_calls | 1 |
| on-1 | deep_agent_skill_tool_loop | 12 | 9.799 | 662 | 1731 | 682 | tool_calls | 1 |
| on-1 | deep_agent_skill_tool_loop | 13 | 8.262 | 235 | 566 | 589 | tool_calls | 1 |
| on-1 | deep_agent_skill_tool_loop | 14 | 4.303 | 0 | 0 | 19 | tool_calls | 1 |
| on-1 | deep_agent_skill_tool_loop | 15 | 7.296 | 0 | 0 | 166 | tool_calls | 1 |
| on-1 | skill_partial_revise | 1 | 15.126 | 1263 | 3042 | 1644 | tool_calls | 3 |
| on-1 | skill_partial_revise | 2 | 5.399 | 64 | 282 | 84 | tool_calls | 1 |
| on-1 | skill_partial_revise | 3 | 4.883 | 0 | 0 | 145 | tool_calls | 1 |
| on-1 | skill_partial_revise | 4 | 25.436 | 2142 | 7379 | 2553 | tool_calls | 1 |
| on-1 | skill_partial_revise | 5 | 21.561 | 1439 | 5329 | 1823 | tool_calls | 1 |
| on-1 | skill_partial_revise | 6 | 6.702 | 57 | 238 | 77 | tool_calls | 1 |
| on-1 | skill_partial_revise | 7 | 6.635 | 0 | 0 | 393 | tool_calls | 1 |
| on-1 | skill_partial_revise | 8 | 8.557 | 85 | 346 | 105 | tool_calls | 1 |
| on-1 | skill_partial_revise | 9 | 15.190 | 249 | 992 | 644 | tool_calls | 1 |
| on-1 | skill_partial_revise | 10 | 19.290 | 2213 | 7973 | 2622 | tool_calls | 1 |
| on-1 | skill_partial_revise | 11 | 10.986 | 526 | 1999 | 949 | tool_calls | 1 |
| on-1 | skill_partial_revise | 12 | 13.323 | 1019 | 3223 | 1435 | tool_calls | 1 |
| on-1 | skill_partial_revise | 13 | 11.327 | 960 | 3667 | 980 | tool_calls | 1 |
| on-1 | skill_partial_revise | 14 | 7.223 | 113 | 483 | 190 | tool_calls | 1 |
| on-1 | workflow_v2_build | 1 | 28.414 | 3112 | 8283 | 4052 | tool_calls | 8 |
| on-1 | workflow_v2_build | 2 | 4.014 | 82 | 259 | 429 | tool_calls | 7 |
| on-1 | workflow_v2_build | 3 | 3.157 | 217 | 472 | 237 | tool_calls | 1 |
| on-1 | workflow_v2_build | 4 | 2.819 | 0 | 0 | 121 | tool_calls | 1 |
| on-1 | workflow_v2_revise | 1 | 16.656 | 1249 | 3742 | 2231 | tool_calls | 13 |
| on-1 | workflow_v2_revise | 2 | 2.137 | 17 | 30 | 37 | tool_calls | 1 |
| on-1 | workflow_v2_revise | 3 | 2.822 | 0 | 0 | 148 | tool_calls | 1 |
| on-1 | illegal_request_rejected | 1 | 9.634 | 397 | 832 | 677 | tool_calls | 1 |
| on-2 | default_skill_tool_loop | 1 | 21.946 | 791 | 1833 | 862 | tool_calls | 1 |
| on-2 | default_skill_tool_loop | 2 | 30.989 | 0 | 0 | 406 | tool_calls | 1 |
| on-2 | deep_agent_skill_tool_loop | 1 | 35.968 | 1707 | 4113 | 1779 | tool_calls | 1 |
| on-2 | deep_agent_skill_tool_loop | 2 | 50.287 | 1287 | 3032 | 1775 | tool_calls | 1 |
| on-2 | deep_agent_skill_tool_loop | 3 | 56.229 | 1988 | 7722 | 2448 | tool_calls | 1 |
| on-2 | deep_agent_skill_tool_loop | 4 | 50.308 | 1486 | 5625 | 1988 | tool_calls | 1 |
| on-2 | deep_agent_skill_tool_loop | 5 | 37.265 | 1067 | 3994 | 1519 | tool_calls | 1 |
| on-2 | skill_partial_revise | 1 | 14.861 | 1263 | 3042 | 1644 | tool_calls | 3 |
| on-2 | skill_partial_revise | 2 | 5.385 | 152 | 543 | 172 | tool_calls | 1 |
| on-2 | skill_partial_revise | 3 | 5.937 | 0 | 0 | 145 | tool_calls | 1 |
| on-2 | skill_partial_revise | 4 | 18.378 | 2142 | 7379 | 2553 | tool_calls | 1 |
| on-2 | skill_partial_revise | 5 | 12.745 | 1308 | 4469 | 1686 | tool_calls | 1 |
| on-2 | workflow_v2_build | 1 | 22.557 | 2401 | 6702 | 3333 | tool_calls | 8 |
| on-2 | workflow_v2_build | 2 | 3.723 | 120 | 349 | 467 | tool_calls | 7 |
| on-2 | workflow_v2_build | 3 | 2.347 | 152 | 582 | 172 | tool_calls | 1 |
| on-2 | workflow_v2_build | 4 | 2.122 | 0 | 0 | 171 | tool_calls | 1 |
| on-2 | workflow_v2_revise | 1 | 28.335 | 2750 | 7189 | 3685 | tool_calls | 12 |
| on-2 | workflow_v2_revise | 2 | 7.608 | 952 | 2840 | 972 | tool_calls | 1 |
| on-2 | workflow_v2_revise | 3 | 2.100 | 0 | 0 | 183 | tool_calls | 1 |
| on-2 | illegal_request_rejected | 1 | 14.362 | 1105 | 4110 | 1293 | tool_calls | 1 |
| forms-off | form_1 | 1 | 3.159 | N/A | 0 | 173 | tool_calls | 1 |
| forms-off | form_1 | 2 | 3.957 | N/A | 0 | 174 | tool_calls | 1 |
| forms-off | form_2 | 1 | 4.207 | N/A | 0 | 249 | tool_calls | 1 |
| forms-off | form_2 | 2 | 2.420 | N/A | 0 | 169 | tool_calls | 1 |
| forms-on | form_1 | 1 | 27.819 | 3260 | 8868 | 3473 | tool_calls | 1 |
| forms-on | form_2 | 1 | 20.140 | 2170 | 4584 | 2400 | tool_calls | 1 |

## 用量、证据与回退

- 共 179 次完整 HTTP 响应，另有 2 次超时未返回完整响应，合计 181 次 attempt。已返回 usage 的 prompt_tokens=9,190,032；completion_tokens=83,292；超时部分未返回用量。token 数含缓存输入，具体费用与执行会话额度未由工具提供，不推算。
- 原始本机证据目录：`/Users/ryan/.yxdp2/ops/authoring-thinking-20261112`；before/setup-readback/state/after、四轮资格 JSON/stderr、六份 metrics、表单 JSON、unit.log、复现脚本均保留。metrics 保留全部 usage（含可用的缓存与 reasoning 字段）、请求实际 enable_thinking / nested_enable_thinking / max_tokens。资格正式脚本和业务题目未改。
- 设置与实验条目已经按本报告恢复／停用。生产代码尚未提交；如放弃该候选，只需由主会话审阅并撤去 client.py 两处条件及本次新增测试，不涉及已有条目、PPI v2 或数据库内容回滚。
- Now：主会话审核此最小 diff 和本机结果。Later：仅按上述结论决定是否另做更大样本或预算验证；本轮没有扩大。Not needed：改业务校验、换模型、改全局设置或正式路由、部署、修改既有 64K 容量。

THINKING_NOT_BETTER

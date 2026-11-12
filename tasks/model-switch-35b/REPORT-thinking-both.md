# Qwen3.6 思考参数双写（2026-11-12）

本机修复完成：Qwen3.6 的公共组装同时发送两个同值开关，删除两处重复补参；85 项相关单测通过。aiapi 真实网关 5 条合成请求全部 HTTP 200，关闭时三个组装路径均无返回思考内容，开启对照确实返回思考。未提交、暂存、合并、部署或连接两台测试机，未修改持久化系统设置和模型路由。

## 范围与完成条件

- 工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-thinkboth`。
- 分支：`fix/qwen36-thinking-both-params`；起始及交付 HEAD：`c41379e91bac1ad30a83117997c5039442da0b15`；起始工作区干净。
- 用户授权：2026-11-12“可以，两种参数一起带”。本轮只解决同一 Qwen3.6 条目在 aiapi 与标准 vLLM 上使用不同思考开关入口的问题。
- 完成条件：enabled 两处为 true、disabled 两处为 false、provider_default 不注入；覆盖指定三种名字及元数据；普通/流式/工具真实请求关闭成功，普通开启对照成功。
- 不改 Qwen3.8、v2 请求策略、全局模型或部署配置；未碰并行会话的 `general_authoring_*` 文件。

## pop 的历史与当前判断

亲自执行 `git log --all -- backend/app/llm/request_options.py`、`git blame` 和以下提交的 `git show`：

| 提交 | 当时行为与理由 |
| --- | --- |
| `391dc804ede79ea6fab609cebe474df2a9be3f9b`，2026-06-06 | 首次引入开关时就有两个 `payload.pop("enable_thinking", None)`：选择嵌套 transport 时移除顶层字段，确保只用一种入口；当时常量为 `extra_body.chat_template_kwargs`。该提交没有提供未知字段报错证据。 |
| `d469f0f5f2e97e175cd0505c100b6e3c9bc2b740`，2026-06-06 | 切换为 `top_level_enable_thinking`；注释明确说当时网关只认顶层，嵌套字段被忽略。 |
| `ef4b4296bd18cd664d8627b05c656b36ffb86b64`，2026-06-24 | 常量改成 `chat_template_kwargs`，重新启用原有 pop 分支。注释理由是旧院内网关只有此写法能关思考，顶层 false 虽被部分网关接受，但该部署会返回 `content=null`。这是响应行为记录，不是未知字段导致 HTTP 报错的记录；该提交及测试没有附原始响应或状态码。 |

因此，pop 是早期“只选一种 transport”的遗留实现，后来又承载旧院内网关的空正文兼容处理。不能把历史注释当作 2026-11 的现场实测。

现在可以双写的依据：用户已授权；Claude 的前置探测说明当前 aiapi 可接受双写，本轮又通过平台三条路径独立确认；下文固定版本的标准 vLLM 源码表明未知顶层字段会被忽略并告警。院内实际服务版本、前置代理及模型模板尚未现场验证，仍需院内同事做一次双写小请求确认；本轮没有宣称院内已通过。

## 最小 diff 与调用路径

- `backend/app/llm/request_options.py`：`_set_qwen36_thinking` 固定写入顶层和顶层 `chat_template_kwargs` 中的同值布尔开关，删除旧的单选 transport 分支；不放进 `extra_body.chat_template_kwargs`。
- `QWEN36_THINKING_TRANSPORT` 改为 `top_level_enable_thinking+chat_template_kwargs`，所有调用 `qwen36_thinking_metadata` 的路径据此记录。provider_default 仍不注入开关，injected=false、transport=null；不清理调用方原先自行提供的参数。
- `backend/app/llm/client.py`：删除原约 609、1096 行的顶层 false 重复写入；保留工具与结构化路径原有强制 disabled 的决策、source 标记及执行顺序。共享函数现在一次写齐，两个开关不会冲突；原有工具请求精确字节断言仍通过。
- 更新 `test_llm_request_options.py`、`test_llm_registry_runtime.py`；其余生产文件未改。

下表 `v` 指 enabled=true、disabled=false。表中公共入口的 provider_default 均不注入这两处开关。

| 调用路径 | 改前发送 | 改后发送 |
| --- | --- | --- |
| `registry_runtime.post_chat_completion_to_target`，apply_request_options=True | 只有 `chat_template_kwargs.enable_thinking=v`；顶层字段被 pop | 顶层 `enable_thinking=v` 和 `chat_template_kwargs.enable_thinking=v` |
| `chat_stream._build_payload` → `stream_chat_completion_to_target` | 只有嵌套开关 v | 两处同为 v |
| `LLMClient.chat_tools_exact` | Qwen3.6 已强制 disabled；公共函数写嵌套 false，随后局部补顶层 false | 仍强制 disabled；公共函数一次写两处 false，局部重复逻辑删除 |
| `LLMClient._remote_response`，存在 structured_output_tool_name | 已强制 disabled，嵌套 false 后局部补顶层 false | 仍强制 disabled，公共函数一次写齐 |
| 同一个 client 方法，无结构化工具 | 公共函数只写嵌套开关 v | 公共函数写两处 v |
| `general_task_service._call_llm_with_tools` 普通路径 | 调用公共函数，只写嵌套开关 v | 沿用公共函数，写两处 v；本轮未修改此文件 |
| Qwen3.8 所有现有公共路径 | 顶层开关 v | 不变 |
| 病历 v2 `_call_packet_v2_json` | 使用冻结路由策略，二选一 | 不变，不经过本次公共组装函数 |

## vLLM 的未知顶层字段行为

核对版本：**vLLM v0.15.0 官方 tag**，不是院内版本声明。

- [OpenAIBaseModel 官方源码](https://github.com/vllm-project/vllm/blob/v0.15.0/vllm/entrypoints/openai/engine/protocol.py#L26-L57) 使用 `ConfigDict(extra="allow")`；validator 对未知字段执行 `logger.warning`，接受请求，不因为多了字段直接拒绝。[同版本官方源码文档](https://docs.vllm.ai/en/v0.15.0/api/vllm/entrypoints/openai/engine/protocol/#vllm.entrypoints.openai.engine.protocol.OpenAIBaseModel) 可直接查看该实现。
- [ChatCompletionRequest 同版本官方定义](https://docs.vllm.ai/en/v0.15.0/api/vllm/entrypoints/openai/chat_completion/protocol/#vllm.entrypoints.openai.chat_completion.protocol.ChatCompletionRequest) 继承此基类，没有顶层 `enable_thinking` 声明，声明了传给模板渲染器的 `chat_template_kwargs`。
- 结论限定在该版本标准服务：额外顶层 `enable_thinking` **被接受、对推理无效，并记录 warning**；实际思考控制取模板参数。不是静默忽略，也不是仅因未知字段返回 4xx。院内实际版本及其代理是否另作严格校验，查不到，未猜测。

## 病历 v2：本次不改

实际链路：`per_check_packet_service._execute_v2_page` → `general_task_service._call_llm_with_tools(packet_v2_snapshot=...)` → `_call_packet_v2_json` → `packet_v2_capacity.payload_for` → 直接 `guarded_post`。

参数归属在 `packet_v2_capacity.RoutePolicy.thinking_transport`（Literal 仅允许 `chat_template_kwargs`、`top_level_enable_thinking`、`unsupported`）；`_request_options` 根据它二选一，`freeze_capacity` 冻结进 request_options。`packet_v2_transport.py` 负责错误分类与停止标记，不负责推断或双写参数。

院内以后启用 v2，应把该 35B 路由策略的 **thinking_transport 配为 `chat_template_kwargs`**，由模板读取开关；不能填本次遥测用的双写字符串，当前 Literal 不支持。当前 aiapi 若单独使用 v2，则应选 `top_level_enable_thinking`，其依据是前置探测及本轮 aiapi 结果，不能把这个值照搬给院内。该配置属于以后开 v2 时的路由验收，本轮没有改库、策略或 v2 文件，也没有声称 v2 已通过真实请求。

## 相关单测

工作区无独立 venv，使用主仓库已有解释器，显式把本工作区 backend 放到 PYTHONPATH；核实加载的 `request_options.__file__` 属于本工作区。测试经 `backend.tests` 的现有隔离入口执行，未运行 test-affected、全量或两机测试。

命令（从本工作区根运行）：

    PYTHONPATH="$PWD/backend" PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest backend.tests.unit.test_llm_request_options backend.tests.unit.test_llm_registry_runtime backend.tests.unit.test_llm_client_determinism backend.tests.unit.test_agent_model_stream -v

原样结果行，退出码 0：

    Ran 85 tests in 0.174s
    OK

日志：`/private/tmp/qwen36-thinking-both-unit.log`。

覆盖 `qwen3.6-35b-a3b`、`Qwen/Qwen3.6-35B-A3B-FP8`、`Qwen3.6-35B-A3B-NoThinking` × enabled/disabled/provider_default 九个 subtest，并核对参数与 transport 元数据。另保留 27B、Qwen3.8、非目标模型、reasoning_split、兄弟参数保留、重复调用与冲突旧值覆盖测试；registry 断言双写发生在 request hash 之前；client 的既有精确工具请求字节及 Qwen3.8 行为测试通过。

## 真实网关结果

- 网关 `aiapi.chocwell.com`，模型 `qwen3.6-35b-a3b`；registry_mode=true、mock=false；每条 max_tokens=600；source_kind 全部 `admin_test`，source_id 前缀 `codex-thinking-both-20261112:`。
- 请求前后读取实际系统设置，均为 `disabled / system_settings`。前三条路径在此设置下执行；工具路径保留既有 `authoring_tool_loop` 强制 disabled。开启对照只在 `ChatCompletionTarget` 内存副本设 enabled / call_override，不修改 DB 或环境中的思考设置。
- 普通与工具请求在真实 `guarded_post` 前后透明观察最终 payload 和未清洗响应，观察器不修改参数或响应；工具返回值不暴露 reasoning，因此从原始 HTTP JSON 检查。流式走模块自带 capture_response_shape，检查清洗前 reasoning 字段计数及 SSE 终止标记；不是仅看最终用户正文。
- 每次发送前均断言顶层与嵌套值一致、max_tokens≤600；普通路径明确 apply_request_options=True，未直接拼参数绕过平台。

| case / 路径 | 两处开关 | HTTP | 结果 | reasoning_content | reasoning_tokens | prompt/completion tokens | 秒 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| ordinary_disabled / registry_runtime | false / false | 200 | 42，stop | 0 字符 | 缺失 | 25 / 2 | 0.846 |
| stream_disabled / chat_stream | false / false | 200 | 42，stop；4 个 SSE chunk，[DONE]=true | 0 字节，0 个 reasoning chunk | 缺失 | 25 / 2 | 0.770 |
| tools_disabled_call / chat_tools_exact | false / false | 200 | 调用 sum_probe，参数 `{}`，finish=tool_calls | 0 字符 | 缺失 | 297 / 13 | 0.723 |
| tools_disabled_answer / chat_tools_exact | false / false | 200 | 本地工具返回合成值 42 后再问，答 42，stop | 0 字符 | 缺失 | 330 / 2 | 0.459 |
| ordinary_enabled / registry_runtime | true / true | 200 | 42，stop | 497 字符 | 162 | 23 / 169 | 2.209 |

关闭的非流式响应额外检查 reasoning 字段为空；流式 observation_complete=true、stream_completed=true。缺失 reasoning_tokens 如实记缺失，没有当作实测 0。这里只证明网关返回的 reasoning 字段和计数符合开关，不能观察服务内部未返回的计算。

独立只读查询本机 `llm_call_audit`，核实恰好 5 条成功审计、无 error_kind，全部记录 `top_level_enable_thinking+chat_template_kwargs`；四条 disabled、一条 enabled。总用量：**700 prompt tokens + 188 completion tokens = 888 tokens**；费用未获取；本会话自身模型额度工具未提供。该小探测不属于检查类业务报告，自动结论率不适用。

| case | 本机 audit_call_id |
| --- | --- |
| ordinary_disabled | llma_46a8ceb7a5aa4f30bceb78e2cb4f81e6 |
| stream_disabled | llma_bdf675b06c1a4c678cebedf2305f55cb |
| tools_disabled_call | llma_373b7a1936c948e0821bfe2c0a5b4e65 |
| tools_disabled_answer | llma_79e5d4bf65ec4bf2ab15acb661f51da1 |
| ordinary_enabled | llma_a6fe73a1ad6f4f3eba96bf4e6237e6fc |

探测脚本 `/private/tmp/qwen36-thinking-both-probe.py`，结果 `/private/tmp/qwen36-thinking-both-live.json`、`/private/tmp/qwen36-thinking-both-probe.log`，审计摘要 `/private/tmp/qwen36-thinking-both-audits.json`。仅使用合成问题与工具，不含患者资料；密钥只在内存中读取，没有打印或写入产物。

环境插曲：前两次启动在 HTTP 发送前被旧 `.env` 的 LLM_EVALUATION_CAPTURE_DIR 写权限阻断，没有产生网关调用；查明原因后用本次进程参数将捕获目录配置到 `/private/tmp/qwen36-thinking-both-capture`，再完成上述唯一一组 5 条请求。未更改 `.env`；未向旧目录写入或提升权限。

## 交付边界与回退

Now 已完成：公共双写、删除重复补参、相关单测、真实网关三路径及开启对照、历史与 vLLM/v2 说明。最终 `git diff --check` 通过；交付仅两个生产文件、两个测试文件及本报告，均未提交。

Later：Claude 合并前按主会话流程审查并跑全量；院内同事核对实际 vLLM 版本/前置代理，用双写小请求确认；以后开启 v2 时单独核实路由 thinking_transport。不需要另建 35B 思考/非思考条目或扩展 v2 双写协议。

回退：移除本报告并反向应用本任务的四个代码/测试文件 diff 即恢复起始行为；不涉及部署或系统配置回退。真实探测只新增正常的 admin_test 调用审计及运行时用量记录，无业务数据修复。

FIX_READY

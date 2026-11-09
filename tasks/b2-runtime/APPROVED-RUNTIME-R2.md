# v2 生成参数的批准与读取（R2）

状态：读取点已实现；本轮只在隔离测试库登记合成批准配置。**没有批准、写入或改动业务库路由。** 实际中转的思考开关、输出硬界仍须沿 L 的证据核准，不能搬用测试参数或旧 gate 的 UNVERIFIED 声明。

## 最小存放点

复用现有精确任务路由 `llm_task_routing.task_name=patient_record_skill_run, capability=chat`，及所指模型的 `llm_model_registry.model_capacity`。不新建表、配置服务或环境变量旁路。

`model_capacity` 的已有 `accepted_input_tokens/effective_input_tokens/output_tokens/source` 及 `packet_v2` RoutePolicy 描述获准的实际路由容量、输出语义、思考支持/参数位置、采样范围与计数模板。R2 在 `packet_v2` 增加可选 `authoring_defaults`，它是一份**管理员批准的平台生成参数**，不是作者表单，也不是从技能反推的默认值。

`authoring_defaults` 必须显式包含以下所有字段；nullable 的字段也要写 null，缺失不推断：

- `temperature, top_p, thinking, thinking_budget, max_tokens, output_reserve_tokens`
- `concurrency, total_token_limit, stage_token_limit, authorized_batch_token_limit`
- `tokenizer`
- `narrative_preparation`：同样显式含 `thinking, thinking_budget, max_tokens, output_reserve_tokens, material_serialized_char_cap`

字段类型、上下界复用 `packet_v2_contract.GenerationDefaults/NarrativeConfig`。不在批准对象内写 model；读取精确任务路由后从注册表取得准确 `model_name`。平台参数不带模型 URL、密钥或用户可填的内部路由身份。

`tokenizer=null` 是对既有 `utf8-byte-upper/v1` 保守计数策略的明确批准；生成后的 runtime JSON 可按既有 serializer 省掉 null，admission 会把具体 counter 身份冻结。它不是 chars/4 估算。当前桥接没有 tokenizer 文件打包路径，非 null 明确拒绝生成（`packet_authoring_tokenizer_packaging_unavailable`）；不引用机器私有路径或实验 tokenizer。将来确需精确 tokenizer 时需另行批准包装路径，当前不扩展。

`output_reserve_tokens=null` 表示按**已批准的路由输出语义**计算保守总输出预留；有 thinking 独立上界时仍按既有容量 owner 核算，不把可见输出冒充总输出。total/stage/batch 是累计授权额度；不从模型 context window 倍乘出预算，也不修改祖先池。

## 管理员如何批准

1. 先在真实路由证据上确认现有模型/提供方身份、输入容量、总输出语义、思考开关位置、独立整理 profile 和 tokenizer 策略；没有证据就保留缺口。
2. 按用户明确批准的运行额度和参数，用已有管理员 `PATCH /api/v1/admin/llm/models/{model_id}` 更新完整 `model_capacity`。遵守现有 TLS、Phase0 与 If-Match/config-version 门；不要用业务库 SQL 绕过它们。
3. 若当前任务路由已经指向该模型，无须改路由。若确需更换模型，由用户明确批准后使用已有 `PUT /api/v1/admin/llm/task-routing`；本轮不改全局/现有路由策略。不要静默改成另一个模型。
4. 使用普通作者重新读取确认页并生成版本。返回的生成参数/来源描述变化会改变 capabilities hash 与 generation_key；旧确认不能偷偷采用新参数。撤回/改变批准后，桥接旧版的新试跑也不能继续使用不再获准的参数。

不提供一套“可直接粘贴进业务库”的参数值：R2 测试配置只定义测试路由的合成容量，不能为真实网关担保。MiniMax 禁令继续由现有单一门禁执行，读取点不吞掉禁用错误。

## 消费与失败边界

- `packet_v2_contract.authoring_bridge_runtime(conn,user_id,is_admin)`：读精确任务路由→要求完整批准→验证判断与整理两个 profile→返回 RuntimeConfig；缺失/不合格为 `bridge_runtime_approval_required` HTTP 503，草稿保留。
- `patient_record_snapshots.authoring_bridge_sources(...)`：读取 R1 已核来源资产的结构投影；目录映射漂移拒绝。不读业务病历，不授予样例权限。
- compiler 仍只拷贝这两份宿主输入，作者不能用 DTO 写配置/技术映射。
- 桥接 admission 使用同一精确任务路由，冻结实际 model/provider/fingerprint/config_version 与容量；`validate_bridge_approval` 逐字段核对保存版本与当前批准。失效的配置在创建 general_run/发送模型前失败。手写旧 v2 与其他执行轨的历史声明不因 R2 被强制补默认。
- 本轮来源资产来自 `source-description-R1.json` 的 19 种已核类型：13 类自由文本只经其四类目录整理；其余结构记录作为原行来源。新类型、自由文本结构变化或映射版本未知会明确报来源范围未核，不靠任务名、关键词或 unit_type 推断。

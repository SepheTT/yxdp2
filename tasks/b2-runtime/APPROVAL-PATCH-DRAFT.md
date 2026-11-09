# 汇合二：管理员 PATCH 草案（未批准、未执行）

**最小影响办法可行：保持现有 `model_capacity` 的全部顶层字段原值，只新增 `packet_v2`，不改模型、默认项或任务路由。** 当前精确路由是 `patient_record_skill_run/chat → qwen3.8-27b`，不是历史 gate 的 `qwen3.6-35b-a3b`。若原意是后者，须另行明确批准换路由，本稿不代为切换。

业务库只读现场：`r3-evidence/route-metadata.json`，事务 `transaction_read_only=on`；配置版本 **60**，model_id **llmm_50f0f6860d0547d08b39fb91f74a435b**，是当前默认 chat 模型，37 条精确路由共用此模型。未选择密钥字段，未打印 endpoint。这里核实的是数据库配置，不证明运行中的服务已加载当前工作区代码。

顶层现值：accepted_input_tokens=191239、effective_input_tokens=100000、output_tokens=16384、source=`runtime-limits-audit:2026-10-09; L7 56643 pass/113242 fail`。这些是现场原值，不重新背书其历史校准。R2 中“业务库此前空配置未复查”是历史限制，已由本轮现场读取更新。

## 所有现有消费者与影响

检索覆盖本仓库 backend / agent-runtime / frontend / scripts（排除依赖、构建产物、测试、旧任务证据）。完整直接引用见 `r3-evidence/model-capacity-consumers-rg.txt`；下表同时列出间接消费链。实例任务名全集保存在 route-metadata 的 same_model_exact_routes，不凭名字推断还在使用的退役入口。

| 消费者 / 当前 owner | 实际消费 | 只追加合法 packet_v2 的影响 |
|---|---|---|
| `database_pg.py:llm_model_registry`、启动迁移 | JSONB 存储、缺列迁移；指定模型 NULL 时回填旧容量 | 本轮不改 schema、不执行启动或回填 |
| `api/v1/llm_registry.py:ModelCreate/ModelUpdate`；`llm_registry_service.create_model/update_model` | 管理 API 验证并**整块替换** capacity；非 JSON Merge Patch | 必须发完整顶层对象；仅发 `{packet_v2:...}` 会 422，不能删旧字段 |
| `llm_registry_service` 的 ResolvedProvider、精确任务/模型名/默认 resolver、config snapshot、list_registry | 传递完整对象；版本快照/管理读回 | 新字段会进入新配置快照；配置版本递增、resolver 本地缓存失效；不是静默零影响 |
| `runtime_limits.validate_capacity/capacity_limits` | 校验整个对象（含 packet_v2），但对普通消费者只投影 S=min(accepted,effective)、O=output、source | 顶层原样则 S=100000、O=16384、source 不变；**错误或不完整 packet_v2 会令普通消费者也校验失败**，必须先验证完整草案 |
| `runtime_limits.freeze_version/derive_budget` | v1 普通/病历技能冻结 S/O、衍生单次/累计/时间限额 | 旧顶层原样，v1 生成预算不变；旧运行沿自己的 snapshot；不会采用 authoring_defaults |
| `registry_runtime._post_chat_completion_to_target`、`chat_stream.stream_chat_completion_to_target`、`general_task_service._call_llm_with_tools` 的普通分支 | `admit_target_payload` 对最终消息核输入、夹 max_tokens；再走原有池 | v1、默认模型任务、结构化模型任务仍按旧 S/O；不注入 v2 thinking/temperature 等生成参数 |
| `general_workflow_v2_runtime` | 从 capacity_limits 冻结 workflow_limits.model_capacity，跨节点传播；runtime_limits.target_run_limits 使用运行快照 | 新工作流投影不变；旧工作流保持旧快照 |
| `agent_runtime_phase6_host_service` | 默认对话从绑定路由读 DB capacity，经 capacity_limits 冻进 frozen_target_json；composable parent 由 S 推导输入 byte 门 | 顶层不变则父请求门及 S/O 不变；authoring_defaults 不进 Node 模型参数 |
| `agent_model_gateway_service._dispatch_target` / `_prepare` | 从冻结 S/O 恢复普通对话 target，并对真实 payload admission | 旧 frozen_target 与新 S/O 都不变；路由资格身份见下文 |
| `agent_runtime_chat_adapter` | 仅从 frozen_target 的 S 派生输入过大提示 | 提示阈值不变 |
| `source_qa_service._execute_source_qa` | 走 default_agent_turn_v1 和 chat_stream；另有自身 input_bytes / ReadingBudget 门 | 底层 S/O 不变，自身读取门不改；不会采用 packet_v2 的生成参数 |
| `packet_v2_contract.authoring_bridge_runtime` / `resolve_runtime_route` / `validate_bridge_approval` | 精确任务路由读 authoring_defaults，判断/整理分别校验；生成确认 hash 和 admission 核当前批准 | **本次有意改变的新桥接路径**；缺失仍拒绝，批准后须刷新确认并生成，不给旧确认偷偷补值 |
| `packet_v2_capacity.freeze_capacity`，`packet_v2_contract.extraction_snapshot` | 全部 packet_v2 路由政策 + 保存的 runtime；冻结输入/总输出预留、思考形状、计数身份 | 新 v2 admission 采用新增政策；手写已有 v2 不自动使用 authoring_defaults，但仍要符合新路由政策 |
| `packet_capacity.PacketBudget`、`general_task_service._call_packet_v2_json`、packet transport / input / narrative | 使用上述冻结 capacity/count receipt，实送、原子预占、结算及违规停点 | 只在显式 v2 生效；后续参数/路由变化会使冻结一致性门拒绝，不能在活动运行中热换批准 |

没有发现 Node 侧直接读注册表 `model_capacity`。它接收 Python 已投影的模型与宿主合同。前端本轮无直接 model_capacity 消费点；管理员响应仍可展示注册表 JSON。底层 transport 的间接覆盖也包含表格 checker、文档蒸馏、事实提取、资料回答等当前解析到此模型的调用，不将退役任务名的存在视为运行已验证。

**配置版本副作用必须单列：** `update_model → _bump_config_version → _write_config_snapshot + invalidate_local`。普通对话/authoring 的技术资格指纹 `_qualification_model_identity` 不包含 model_capacity 或全局版本，故本项本身不要求重新绑定技术路由；它们的真实浏览器行为本轮未验。v2 冻结路由身份包含 config_version，正在执行的 v2 可能在后续一致性检查停止；已有确认的 capabilities hash 也会变化。应在无在途/未知 v2 的维护窗口审批写入，再重新读取确认/预检。不要宣称“对所有功能绝对无影响”。

## 数值与证据边界

官方来源（2026-11-09 现场核对）：[当前模型卡](https://help.aliyun.com/zh/model-studio/qwen3-8-27b)、[Chat 参数](https://help.aliyun.com/zh/model-studio/qwen-api-via-openai-chat-completions)。官方说明不替中转担保。

| 草案字段 | 数值 / 依据 | 写入前还差什么 |
|---|---|---|
| 顶层四字段 | 全部逐值保留现场原值 | 再 GET registry，若变化重做 diff，不能以旧 If-Match 硬推 |
| context_window_tokens | 1000000，当前模型卡；不是旧 gate 的262144 | 中转实际路由/模板证据；本短探针不能做长输入容量认证 |
| engineering_input_cap | 100000，沿现有 effective 上界收紧 v2 | 不扩大旧输入容量；保守字节计数可能增加页数，如实接受 |
| max_tokens_semantics | visible_output，官方当前 Chat 定义 | 探针记录 completion 是否大于 max_tokens；单次未超过不能证明总输出语义 |
| thinking_output_limit_tokens | 262144，模型卡最大思维链长度 | **中转硬界未核**；output_bound_source 须换成经过审核的真实指针 |
| thinking_budget_transport | unsupported；max=null；defaults.budget=null | 当前 3.8 小预算映射档位，不能填32/128作硬界。只有实证精确参数语义后才另议修改；本稿不隐式开启 |
| thinking_transport / modes | top_level_enable_thinking；enabled/disabled | 当前 transport 确实能发顶层，实际开关效果待探针；不是把 SDK extra_body 原样当 HTTP 包裹 |
| chat_template_identity / tokenizer_sha256 | DRAFT_ONLY 未核身份 / null | 必须确认实际中转模板身份；tokenizer=null 明确批准生产已有 UTF-8 byte upper/v1，无私有tokenizer打包 |
| temperature / top_p / 范围 | 0.3 / 0.95，各只允许这一个取值 | **拟议控制点，未获批准、未做质量调优**；探针可检验参数是否被 HTTP 接受，不能据此证明质量 |
| 判断 max_tokens / output_reserve | 16384（不超过既有O）/ null | null 按路由保守总界，草案推导16384+262144=278528；硬界仍待证 |
| 整理 thinking / budget / max_tokens / reserve | disabled / null / 8192 / null | 8192为拟议独立正文额度（既有O的一半），不是成功样本证明；真关闭及8192是否有效仍待证，短探针只测形状，不验证8192容量 |
| narrative material_serialized_char_cap | 20000，现有 NarrativeConfig 默认切段上界 | 原文完整分页，不以此截掉剩余来源；不是20k token或事实召回保证 |
| concurrency | 1，拟议最小串行运行 | 不改平台/其他技能并发，不做性能优化 |
| total_token_limit | 1000000，**待用户批准的单次授权提案** | 来自示例运行上界：2段整理×(100000+8192)+1页判断含一次补问×2×(100000+278528)=973440，取整至1000000。不是按context倍乘；真实稿段/页更多须重算，不能承诺完整完成 |
| stage_token_limit / authorized_batch_token_limit | null / null，明确不新增额外子池 | 各已有祖先池仍生效；两个独立preview不会凭字段名自动成为共享批次，汇合二必须另有明确的会话累计授权与逐份结算门 |

草案通过结构验证只证明 API 可接受其形状。它含 `DRAFT_ONLY`，**现在不能执行 PATCH**。真实边界、额度、模板身份、取证门及管理员批准未齐，不把文档字符串当批准。

## 完整请求草案

先由已有管理员读取 `GET /api/v1/admin/llm/registry` 的 `data.global_config_version` 和目标行。当前是60，仅作可审阅示例；实施时必须重新取值。`config_version` 不属于 ModelUpdate body；用 `If-Match` 传版本，响应 `data.global_config_version` 留作新快照。API 的 If-Match 在代码中可选，本次实施规程要求必带。

```http
PATCH /api/v1/admin/llm/models/llmm_50f0f6860d0547d08b39fb91f74a435b
Content-Type: application/json
If-Match: "60"
Authorization: Bearer <由已有安全登录会话提供，不写入文件>
```

完整 JSON 正文同时保存在 [approval-patch-draft.json](approval-patch-draft.json)：

```json
{
  "model_capacity": {
    "source": "runtime-limits-audit:2026-10-09; L7 56643 pass/113242 fail",
    "output_tokens": 16384,
    "accepted_input_tokens": 191239,
    "effective_input_tokens": 100000,
    "packet_v2": {
      "context_window_tokens": 1000000,
      "engineering_input_cap": 100000,
      "max_tokens_semantics": "visible_output",
      "total_output_limit_tokens": null,
      "thinking_output_limit_tokens": 262144,
      "output_bound_source": "DRAFT_ONLY: https://help.aliyun.com/zh/model-studio/qwen3-8-27b; relay bound UNVERIFIED, replace with reviewed evidence before approval",
      "thinking_budget_max_tokens": null,
      "thinking_budget_transport": "unsupported",
      "chat_template_identity": "DRAFT_ONLY: relay-chat-completions-template-unverified",
      "tokenizer_sha256": null,
      "temperature_range": [
        0.3,
        0.3
      ],
      "top_p_range": [
        0.95,
        0.95
      ],
      "thinking_modes": [
        "enabled",
        "disabled"
      ],
      "thinking_transport": "top_level_enable_thinking",
      "authoring_defaults": {
        "temperature": 0.3,
        "top_p": 0.95,
        "thinking": "enabled",
        "thinking_budget": null,
        "max_tokens": 16384,
        "output_reserve_tokens": null,
        "concurrency": 1,
        "total_token_limit": 1000000,
        "stage_token_limit": null,
        "authorized_batch_token_limit": null,
        "tokenizer": null,
        "narrative_preparation": {
          "thinking": "disabled",
          "thinking_budget": null,
          "max_tokens": 8192,
          "output_reserve_tokens": null,
          "material_serialized_char_cap": 20000
        }
      }
    }
  }
}
```

该 API 沿既有 admin、TLS（或既有本机debug例外）、Phase0 和禁用模型门执行；不伪造转发头绕TLS。412时重新取快照和重审，不去SQL更新、不更换路由、不重置预算。写入后核新版本、完整顶层原值、精确任务绑定、两阶段capacity和新确认身份，再安排独立获准的member实跑。发布、部署、重启不在本稿。

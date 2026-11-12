# Qwen3.6 35B / 27B 前缀识别修复（2026-11-12）

已完成：生产代码仅改一行，Qwen3.8 判断未变；15 项专项测试通过，完整受影响测试通过（14,274 通过、119 跳过、0 新失败），四个隔离项单独执行并在下文报告。未提交，交 Claude 主会话审查。

## 目标与现场

目标：规范化模型名字后，以 `qwen3.6-35b` 或 `qwen3.6-27b` 开头即识别为 Qwen3.6，使 FP8、NoThinking 等服务端名字沿用现有思考参数及工具兼容处理。完成条件为指定正反例、FP8 关思考请求测试、`scripts/dev/test-affected.sh` 通过，并列清所有调用点和其他名字依赖。

- 工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-qwenprefix`。
- 分支：`fix/qwen36-prefix-recognition`，起始 HEAD：`6c64c9228e97dd733939dee8694d03c322a60a8d`，与本地 `fix/authoring-catalog-projection` 相同；起始工作区干净。
- 本地 `origin/main`：`4f431e057f9e955c0d459771b7c12008cf88ec13`。本轮未 fetch、切分支、commit、暂存、合并。
- 仅本机代码和离线测试；未连接两台测试机、未部署、未调用真实模型，未读取业务数据库中的全局思考设置。测试显式使用 `disabled`，对应主会话给定的关思考设置。
- 未改 `general_authoring_session_service.py`；它与原有创建助手测试、目录报告是基分支已提交的改动，选测相对 `origin/main` 会包含这些改动。

因果链已由修改前测试复现：精确名单拒绝带后缀名字 → `apply_llm_request_options` 跳过 Qwen3.6 分支 → `disabled` 请求没有 `chat_template_kwargs` → 不能通过本平台参数关闭思考。本轮修复的是请求参数遗漏；未对模型实际输出或服务端参数实现作实测结论。

## 最小 diff

- `backend/app/llm/request_options.py:31`：精确集合判断替换为 `name.startswith(("qwen3.6-35b", "qwen3.6-27b"))`，生产代码仅改一行。
- 保留现有 `strip()`、转小写、`rsplit("/", 1)` 去机构前缀；只用于识别，不修改请求实际发送的 `model` 名字。
- 原有三个名字继续命中；按用户要求使用纯前缀判断，不额外限定后缀格式。
- `is_qwen38_model`、两种 transport、全局思考设置、模型路由、容量、分词配置均未改。
- `backend/tests/unit/test_llm_request_options.py`：在现有文件补后缀、指定正反例、空值、FP8 请求参数、Qwen3.8 FP8 保持不匹配的断言。

## 全部直接调用点及行为变化

搜索：`rg -n 'is_qwen36_model|is_qwen_thinking_model' backend agent-runtime`。以下为本工作区全部生产调用点。表中“新名字”同时包括 `Qwen3.6-35B-A3B-NoThinking`、`Qwen/Qwen3.6-35B-A3B-FP8` 以及同规则的 27B 后缀名字。

| 调用点 | 修改前（新名字未命中） | 修改后（新名字命中） |
| --- | --- | --- |
| `backend/app/llm/request_options.py:51`，`is_qwen_thinking_model` | 对新名字返回 `False` | 返回 `True`；搜索未发现此包装函数的外部调用者，因此当前无独立生产路径变化 |
| `backend/app/llm/request_options.py:102`，`apply_llm_request_options` | 不注入 Qwen3.6 思考开关；若旧兼容 `legacy_enable_thinking=True`，会落到顶层 `enable_thinking=True` | `disabled` 注入 `chat_template_kwargs.enable_thinking=false`；`enabled` 注入 `true`；`provider_default` 不注入；识别后直接返回，不再落入旧兼容开关 |
| `backend/app/llm/request_options.py:128`，`qwen36_thinking_metadata` | transport 未识别，`qwen36_thinking_injected=false`、transport 为 `None` | `enabled/disabled` 时 injected 为 `true`、transport 为 `chat_template_kwargs`；`provider_default` 仍不注入，transport 仍为 `None` |
| `backend/app/llm/client.py:597`，`chat_tools_exact` | 沿用系统/任务思考设置，不触发工具调用专用覆盖 | 强制 mode=`disabled`、source=`authoring_tool_loop`，由共享组装器注入关闭参数；即使系统设置 enabled/provider_default 也强制关闭 |
| `backend/app/llm/client.py:609`，`chat_tools_exact` | 不补工具网关兼容用的顶层开关 | 再补顶层 `enable_thinking=false`；此工具路径同时带顶层和 `chat_template_kwargs` 两处开关 |
| `backend/app/llm/client.py:1086`，结构化输出路径 | 即使存在 `structured_output_tool_name` 也不强制关思考 | 仅当存在 `structured_output_tool_name`，强制 mode=`disabled`、source=`structured_output_required`，共享组装器注入关闭参数 |
| `backend/app/llm/client.py:1096`，结构化输出路径 | 不补结构化工具网关兼容开关 | 仅当存在 `structured_output_tool_name`，再补顶层 `enable_thinking=false`；两处关闭开关同时发送 |
| `backend/app/services/kb_fast_answer_service.py:1399`，`_thinking_telemetry` | 没有旧开关时报告 `provider_default` / `no_verified_model_transport` / injected=`false`；旧开关开启时报告 legacy enabled | 改为报告 target 中规范化的 Qwen3.6 mode/source；`enabled/disabled` 时 injected=`true`，`provider_default` 时为 `false`；此函数仅描述遥测，不组装请求 |

定义/导入不是调用：`request_options.py:27,50` 为定义；`client.py:26`、`kb_fast_answer_service.py:34` 为导入。测试里的直接调用仅在 `backend/tests/unit/test_llm_request_options.py:8-10,13-17,27,48`，均为真假断言，未发现其他文件调用这两个函数。

### 通过共享组装器间接受影响的请求入口

这些入口没有另写名字判断，本轮无须修改：

| 入口 | 对新名字的变化 |
| --- | --- |
| `backend/app/llm/chat_stream.py:198,209` | 流式请求开始按 mode 注入 Qwen3.6 思考参数，并记录对应 metadata |
| `backend/app/llm/registry_runtime.py:691,711` | 默认 `apply_request_options=True` 时，共享非流式请求开始注入开关；相应 metadata 开始识别 transport；调用者显式禁用共享组装时仍由调用者负责参数 |
| `backend/app/services/general_task_service.py:4945,4962` | 工具运行时/通用任务请求开始按 target mode 注入开关并记录 metadata |
| `backend/app/llm/client.py:602,611,1089,1103` | 分别承接上述创建助手与结构化输出的强制关闭分支，以及对应审计 metadata |
| `backend/app/services/agent_model_gateway_service.py:514` | 普通对话网关复用 `stream_chat_completion_to_target`，间接受到 `chat_stream.py` 的共享修复；Node 侧无需改动 |

Qwen3.8 保持原样：规范名字 `qwen3.8-27b` 继续走顶层 `enable_thinking`；`Qwen3.8-27B-FP8` 在两个版本里都不被 `is_qwen36_model` / `is_qwen38_model` 认出，本轮不改变此行为。未对验证机配置作现场读取。

## 其他写死名字与实际影响（只查不改）

已对后端与 agent-runtime 搜索大小写不敏感的 `qwen3.6-35b` / `qwen3.6-27b`，并直接阅读分词资产、v2 容量策略、运行时容量消费路径。**此分支除了本次修改的判断函数，生产代码没有其他写死 `qwen3.6-35b-a3b` 的地方，也没有按此名字选择分词资产/v2 策略/容量默认值的分支。**以下按实际存在的依赖列出，不把其他分支或部署配置当作当前代码。

| 文件/位置 | 实际依赖 | 院内服务名字不同的影响 |
| --- | --- | --- |
| `backend/app/services/packet_tokenizer_assets.py:29,58,82` | 资产由 sha256、chat template identity、count policy 形成身份，再按 asset_id/hash 读取；无 Qwen 模型名字常量 | 名字不同不改变资产选择。已批准资产引用及 hash/template 匹配仍必须满足；本次前缀修复不提供资产注册或批准 |
| `backend/app/services/packet_v2_capacity.py:17,67,131,202` | v2 策略来自 resolved target 的 `model_capacity.packet_v2`；思考 transport 来自批准策略，发送 model 来自冻结 runtime config | 不会因 FP8/NoThinking 后缀漏掉思考参数；也不会因本次识别自动获得路由批准或迁移原有冻结 model 名字。该路径自行组装参数，不依赖 `is_qwen36_model` |
| `backend/app/services/runtime_limits.py:14,48,64,77` | `QWEN_CAPACITY` 名称虽带 Qwen，只在 `validate_capacity` 中提供允许字段集合；容量实际读取 resolved target / run snapshot，缺少容量时 S=60000、O=None | 无按 35B 名字自动套用的容量值。后缀本身不改变容量；不同 Registry 条目仍须有正确容量，不能从此次前缀识别推断院内 128K 已配置 |
| `backend/app/llm/model_router.py:21,25` | legacy `document_rag_answerability` 默认模型为 `qwen3.6-27b` | 不是输入模型家族判断。走该兼容默认且无 Registry/任务覆盖/强制默认设置时，仍会发旧的精确 model 名；仅有 35B-FP8 的服务可能拒绝。qualified 路径不用此表；本轮不改路由策略 |
| `backend/app/services/document_grounded_chat_service.py:102` | 非 Registry 分支给 `resolve_task_model` 的 fallback 为 `qwen3.6-27b` | 覆盖生效时沿用配置；fallback 实际落地时仍请求旧名字，不会自动映射到院内 FP8。Registry 分支走精确任务路由；本轮不改 |
| `backend/app/core/config.py:999` | 未设 `CHAT_AVAILABLE_MODELS` / `LLM_MODEL_NAME` 时的候选列表含 `qwen3.6-27b` | 无名字分类逻辑；未配置的旧兼容列表不会自动新增 FP8 名字。实际路由/注册仍独立配置 |
| `backend/app/core/forbidden_models.py:23` | 禁用模型报错里的替代提示字符串含 `qwen3.6-27b` | 只影响提示文案，不参与是否允许模型的判断，不影响后缀识别 |
| `backend/app/llm/registry_runtime.py:53` | 注释记录 27B 的 reasoning_content 探测历史 | 无运行时名字分支，不受影响 |
| `backend/.env.example:29,34,36-37` | 示例候选列表及思考开关注释仍以 27B 为例 | 示例不会自动适配院内名字；注释范围比现有实际识别能力窄。本轮未改模板或部署配置 |
| `backend/scripts/dmxapi_qwen_thinking_probe.py:280` | 手动探测 CLI 的 `--model` 默认是 `qwen3.6-27b` | 若以后手动探测院内不同名字，需显式传 `--model`；本轮未运行此脚本 |
| `agent-runtime/src/` | 搜索未发现 Qwen3.6 35B/27B 写死模型常量或名字判断 | 本次修复由 Python 网关的共享请求组装器生效，Node 无相关改动 |

非生产精确名字还出现在以下合成测试/夹具，不读取部署名字、不用于生产分支，均未改：`backend/tests/support/packet_v2.py:12`、`backend/tests/unit/test_llm_client_determinism.py:120,137`、`test_b2_integration_registry_pg.py:27,54,76,92,118,138,143`、`test_authoring_reference_scope.py:125`、`test_b2_business_evidence.py:131,137`、`test_llm_model_switch_settings.py:455`。本轮 `test_llm_request_options.py` 中的名字用于覆盖识别及组装行为。

Now：一处识别修复、现有文件补测试、调用点/名字依赖说明。Later：院内路由、分词资产和容量配置由相应发布任务核实。Not needed：为后缀另建别名表、改 Qwen3.8 行为、改 Node 运行时或自动改 Registry 数据。

## 测试与本地环境

- 修改前先补测试：15 项测试，后缀识别产生 4 个失败 subtest，FP8 请求因缺少 `chat_template_kwargs` 报 1 个错误；其余通过，精确复现原问题。
- 修改后执行：`PYTHONDONTWRITEBYTECODE=1 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -B -m unittest backend.tests.unit.test_llm_request_options -v` → **15 tests，OK，退出码 0**。
- 正例覆盖全部用户指定名字，并额外覆盖 27B 后缀和空白/机构前缀；反例覆盖 Qwen3.8、Qwen3.5、DeepSeek、空串、None。FP8 请求断言 `chat_template_kwargs.enable_thinking is False`，且没有顶层兼容开关或 extra_body；当前 transport 为 `chat_template_kwargs`。
- 首轮 `scripts/dev/test-affected.sh --report-dir /Users/ryan/.yxdp2/logs/tests/qwen36-prefix-20261112`：选择 1041 个后端模块、0 条前端命令、非全量回退，包含固定冒烟和四个隔离项。暴露新工作区缺少 `frontend/node_modules`，6 个 Python 包装的 DOM 测试找不到 tsx，随后通过所属工具会话 Ctrl-C 正常中断（`KeyboardInterrupt`，退出码 1），不是通过记录。
- 已在本工作区创建忽略的本机依赖软链接：`frontend/node_modules`、`agent-runtime/node_modules` 指向主仓库已有同版依赖，无安装/联网/生产代码变化。首轮日志与 summary 保留。
- 补齐依赖后完整重跑 `scripts/dev/test-affected.sh --report-dir /Users/ryan/.yxdp2/logs/tests/qwen36-prefix-20261112-retry`：**PASS，退出码 0**。原样结果行：

    后端有效项：{'passed': 14274, 'skipped': 119}；隔离项单独执行：{'error': 1, 'passed': 2, 'failed': 1}；前端失败 0；耗时 597.488 秒；PASS；/Users/ryan/.yxdp2/logs/tests/qwen36-prefix-20261112-retry/summary.json

- 独立读取最终 summary：`successful=true`、`backend_only=false`、`failures=[]`、`problems=[]`、`cleanup_errors=[]`，所有 worker 的 `missing=[]` / `extra=[]`；119 项跳过不记通过，另有 9 个 subtest skip。临时测试数据库清理无错误，无新增隔离或豁免。
- 测试 runner 使用独立本机 `*_test` 数据库、隔离 Redis、mock 模型及非回环网络保护；不使用两机或真实模型。
- 隔离清单未改，四项在重跑中均实际执行完毕：

| 隔离项 | 结果 | 与登记比较 |
| --- | --- | --- |
| `unit.test_decision_runtime.DecisionRuntimeTests.test_table_batch_rules_are_explicitly_rejected_before_material_reads` | error | 与登记相同：`SimpleNamespace` 缺 `parent_run_id` |
| `unit.test_record_per_object_fanout.FanoutEntriesPG.test_reference_revocation_keeps_child_parent_and_sibling_results` | passed | 本轮通过，不擅自移出隔离 |
| `unit.test_run_completion_persistence.WriteBoundaryAudit.test_all_production_source_writes_use_explicit_projection_boundary` | failed | 与登记相同：`services/batch_report_service.py:85` 写入未通过统一边界 |
| `unit.test_table_check_items.TableItems.test_forged_quote_and_foreign_object_are_local` | passed | 本轮通过，不擅自移出隔离 |

选测整体已通过；隔离项中的两个已登记失败不记作通过。最终 `git diff --check` 通过；相对起始 HEAD 的任务交付为两个修改文件和本报告，未触碰并行会话文件。

回退仅需恢复本轮 `request_options.py` 的一行及其测试修改、移除本报告；依赖软链接是本机未跟踪环境，可单独 unlink，不涉及服务或业务数据。未提交，交 Claude 主会话审查后决定提交。工具不提供本轮 token/额度统计，未作估算；本次为参数正确性修复，临床自动结论率不适用。

FIX_READY

你是资深后端工程师。在 worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-s1`（分支 `feat/phase3-step1-run-context`，基于已确认方案提交 f4bf04bbb）实现阶段 3 第一刀的**第 1 步：共享病历工具与按运行绑定病历**。用户已确认方案，授权本步生产代码修改。

# 先读

1. `tasks/patient-record-platform/phase3-slice1-plan.md`（总方案，已确认，唯一执行顺序）
2. `tasks/patient-record-platform/phase3-slice1-wiring-plan.md`：「平台路由」「接线设计 · 2. 共享 Python 工具」，以及切片表中"S1"那一行（总方案里叫"第 1 步"）
3. `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` 第 5 步「实现与自证」
4. `AGENTS.md` 的 `## Decision and Execution Standard (Required)`

# 本步范围

1. 新建 `backend/app/services/patient_record_run_context.py`：作为 chat 与 general_run 两种使用方的授权与快照适配层。
   - 运行上下文从宿主运行记录加载 actor 与固定 `encounter_id + version_id`，用现有 `patient_record_access` 校验以下几项：上传人隔离、管理员可跨上传人、版本归属与 merge resolve、active、可读页。
   - 冻结 parse_run、structure、generation、file hash、page manifest。
   - 每次工具调用和发布前都要重新核验，不缓存权限。
2. 新建 `backend/app/services/tool_runtime/patient_record_tool_catalog.py`：五个工具的唯一定义（overview、list_records、search、read_original，以及 patient_record_qa adapter），包括 schema、executor、required context、read effect、redaction、display 和 gateway spec 投影。
   - 模型只能传问题、分类、关键词、位置、分页参数，不能传身份、版本或范围。
   - 抽出 `patient_record_tools.py` 的 `_EXECUTORS` 内核共享使用，不复制算法。
   - chat 原入口 `execute_tool` 的行为保持不变，包括 start_context、发布前复核、mark_returned。
3. 数据结构（expand-only，沿用 `database_pg.py` 的现有启动 DDL 惯例，并遵守 README「启动时 DDL 抢锁」的已修复做法，即已存在就跳过）：
   - 新表 `encounter_run_bindings`：`run_id` 作 PK，FK 到 general_runs；`encounter_id`、`version_id` 作 FK；`context_json`、`created_at`；建 `(encounter_id, version_id)` 索引。
   - `patient_record_qa_runs`：新增 `general_run_id`（FK 到 encounter_run_bindings.run_id）；`binding_id` 改为可空；加 CHECK，要求 chat binding_id 与 general_run_id 恰好有一个。说明对现有数据的迁移安全性：现有行都有 binding_id。
4. 证据：
   - `patient_record_qa_evidence.py` 的 `valid_subset`、`register`、`validate_citation`、`mark_returned` 要支持 general_run consumer。validate_citation 的 chat-start 前置条件改为由 consumer 自己复核。
   - 分类和搜索候选仍然 `citation_eligible=false`；只有 read_original 或 Source QA 已读的 citation 可以引用。
5. 病历问答 adapter：脱离 chat accept/history/append_message 这些前提，复用增强 `execute_source_qa` 与 `sourceqa_index.authorize`（改为接受宿主加载的 run context，仍然用 `AuthorizationContext(kind='patient_record')` 加严格单文档 scope）。终态写回关联的 QA run。增强的 partial、未经独立核验、手写提示必须原样随 tool envelope 返回。
6. tool_runtime：
   - `run_tool_context.py` 增加就诊上下文字段。
   - `registry.py` 和 `tool_authority.py` 增加病历工具的有界授权分支：只有存在宿主就诊上下文时才暴露。
   - `deep_agent_tool_runtime_service.py` 适配共享 executor。
   - 本步**不**开放任何入口（无 API、无 UI、无输入类型），所以在第 2 步之前这些工具对线上实际不可达。请说明如何确认这一点。
7. **不改** Node/pi host、profile、grant，也不改 `agent_default_tool_executor_service.py` 的事务边界（详细方案里记载的 pi 前置缺口留到迁移阶段）。只做"两种 spec 投影一致"的离线 contract 测试。

# 测试（离线，不调用真实模型）

- 扩展 `test_patient_record_p2m1[_pg].py`、`test_patient_record_sourceqa_trial.py`、`test_tool_runtime_registry_security.py`；新增 run-context 和 catalog 的 contract 测试。
- 至少覆盖：
  - 本人、他人、管理员；
  - 版本作废、parse/hash 变化、跨用户、跨版本、跨 qa_run 引用；
  - 搜索和分类候选不可引用；
  - 分页 continuation；
  - 增强提示保留；
  - 没有上下文时工具不暴露；
  - chat 路径回归不变。
- QA 用注入的 fake 或 replay。
- 从 `backend/` 运行：`.venv/bin/python -m unittest discover -s tests -t . -p 'test_patient_record*.py'`，以及 `-p 'test_tool_runtime*.py'`。先确认导入的是本 worktree 的 `app`。若沙箱阻止连接本地 PG/Redis，或阻止绑定端口，就说明哪些测试没跑、为什么。全量测试由 Claude 在沙箱外跑。

# 纪律

- 不读不打印 `.env` 和密钥；MiniMax 永久禁用；不调用真实模型；不重启服务；不写本机主库（DDL 只通过测试库验证）。
- 不提交、不推送。
- 不碰其他 worktree（`yxdp2-wt-p3-m1` 正在并行做用药清单原型，`yxdp2-wt-prp-impl` 属于另一个会话）。
- 改动最小，匹配周边风格。超出本步范围的发现写进报告，不顺手改。

# 最终回复（中文）

依次写明：改动文件及原因、数据结构变更与迁移安全性、两种使用方的授权如何统一、"线上不可达"的确认方式、测试命令与结果、未做事项与疑问。

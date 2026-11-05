# C 批实施与验证报告

**结论：NOT READY。** C 批实现与新增自动化验证已完成；全部相关后端测试尚有 4 个基线错误，未满足“所有测试通过”的整体门槛。受本轮禁止真实模型运行的约束，未进行计划 §4.C 要求的真实模型单份／两份／文件浏览器验收，不把 DOM 测试写成真实业务验收。

工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-composer-c`。分支 `feat/chat-composer-c`，HEAD 仍为 `877b715f9`。没有提交、推送或切换分支。

## 实现

- 保留三个正式启动 owner：`POST /skill-runs`、`/skill-runs/batch-check`、`/skill-runs/table-review/start`。两个前端入口调用共享 `prepareSkillLaunch` 和 `launchPreparedSkillRun(launch, chatOrigin)`，没有先创建 run 再另发请求补关联。
- `chat_skill_run_service.py` 验证当前用户、发布版本、运行权、会话所有权与普通 `chat/pi_v1/open` 范围。固定资料、受控资料、病历 QA、pinned、knowledge_query 不能挂接。推荐来源复用已持久 Host receipt 校验。
- `general_task_service._persist_queued_launch` 统一持久化区段：会话行锁 → 同 ID/hash replay → run INSERT／病历绑定／批量 child 与台账冻结 → queued 事件 → 原文用户消息／卡片消息 → link，同一事务。内部不提前 commit；COMMIT 成功后才 submit。savepoint 同时保护“调用方捕获异常后继续 commit”的情况。
- `(session_id, client_request_id)` 唯一，SHA-256 对规范化业务请求、会话、操作者、原文、精确目标计算；相同请求返回原 run，不重新 freeze／enqueue；异请求体 409。replay 重新验证当前权限，并先于可变化的材料 preview／准备返回。
- 表格 start 的校验抽到 `table_review_entry_service.prepare_start_request`，仍重新 preview 与比较 material_hash。表格 child 使用登记 wrapper 时，`PreparedLaunch.requestedSkill` 保留原选择；`chat_origin` 的可选 `requested_skill_id/requested_version_id` 由后端对照 wrapper 的冻结子技能复验，link 不混写原选择和实际 wrapper。
- 两种宿主消息是 `skill_run_request` 与 `skill_run_card`。用户原文允许空串；卡片 artifact 只持久保存 `schema/run_id/link_id`。adapter 的文本和工具两侧均建立合并边界，LLM history 和前端 fast recent context 排除两类消息。
- 卡片 GET 与会话消息恢复均经过会话归属、link 与正式运行读权限；每次重验即时病历权限。撤权后清除统计、问题、报告及导出动作，不能把 link 当授权。卡片响应为 `private, no-store`。
- 卡片复用正式完成度、受权报告投影和批量结果。检查类统计明确“项／份／对象”；未查完只数明确未检查单位，不把 pending 原因条数当统计；无精确统计保留 null。覆盖未知明确显示，非检查类不制造 0。展示至多两条已有问题，报告链接指向原 run；导出调用已有 `exportRunExcel`，停止调用 `cancelSkillRun(run_id)`。
- 仅活动卡片持续轮询；普通运行使用正式 current_step，批量使用逐份进度。终态只读恢复；续跑进入完整报告。
- 清空、删除、bulk-delete 与正式 launch 共用会话锁；有活动 link 时 409，先停止再清理。消息/link 随会话清理，正式 run 保留。
- 新任务先准备材料、创建普通会话，再直接正式 launch，不写 Pi PendingFirstTurn。独立 pending 键在 POST 前保存会话、业务请求和 UUID；失败／刷新后只在用户重试时重发同一请求。存储不可用时不 POST，原会话与草稿保留内存。
- 默认技能展开同一材料清单；取消本次默认不 PATCH 偏好。普通消息冻结 `composer_skill_mode=prepare`，Host 拦截默认直接执行、initial selected call 和模型 run_skill。Host 只有关联表已迁移才宣告聊天启动支持。未实现 D 批的丰富推荐卡或新材料摘要协议。
- 原有 previous_answer/artifact 转换保留原确认执行链；新正式结果卡不提供追问。病历历史版本政策保持原合同。

## 迁移 DDL

SQLAlchemy Table 与启动幂等迁移同时加入。只做加法，不回填／删除历史消息，不改正式 run purpose/origin，不改技能资产或内容包。

```sql
CREATE TABLE IF NOT EXISTS chat_skill_run_links (
    link_id varchar PRIMARY KEY,
    session_id varchar NOT NULL REFERENCES chat_sessions(session_id) ON DELETE CASCADE,
    client_request_id varchar NOT NULL,
    request_hash varchar(64) NOT NULL,
    run_id varchar NOT NULL REFERENCES general_runs(run_id) ON DELETE RESTRICT,
    user_message_id varchar NOT NULL REFERENCES chat_messages(message_id) ON DELETE CASCADE,
    card_message_id varchar NOT NULL REFERENCES chat_messages(message_id) ON DELETE CASCADE,
    requested_skill_id varchar NOT NULL REFERENCES skills(skill_id),
    requested_version_id varchar NOT NULL REFERENCES skill_versions(skill_version_id),
    launch_kind varchar NOT NULL CHECK (launch_kind IN ('general','record_batch','table')),
    created_by varchar NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(session_id,client_request_id), UNIQUE(run_id),
    UNIQUE(user_message_id), UNIQUE(card_message_id)
);
CREATE INDEX IF NOT EXISTS idx_chat_skill_run_links_session
    ON chat_skill_run_links(session_id,created_at,link_id);
```

## 原子性、幂等与权限证据

真实本机 PostgreSQL：guarded 本机 `*_test` 库，每类使用随机私有 schema。DDL、FK、行锁、并发、INSERT、SAVEPOINT、COMMIT 真实执行；仅执行器、传输、模型等外部依赖为受控测试替身，不调用真实模型。

`backend/tests/unit/test_chat_skill_run_pg.py` 中关键测试：

| 要求 | 测试名 |
|---|---|
| 相同 ID/业务请求、COMMIT 后响应丢失、全新连接重试 | `test_same_id_same_body_single_run_and_disconnect_after_commit_replay` |
| 异请求体 409 | `test_same_id_different_body_409` |
| 并发同请求只建／submit 一次 | `test_concurrent_identical_requests_create_and_enqueue_once` |
| 并发异请求一个 409 | `test_concurrent_conflicting_requests_one_409` |
| 两条消息任一失败回滚 run、binding、计数与 link | `test_message_failure_rolls_back_run_binding_both_messages_and_counters` |
| freeze/binding 已写后抛错仍无卡／run | `test_freeze_failure_has_no_card_even_if_caller_commits` |
| PostgreSQL 延迟约束触发器在 COMMIT 报错，不 enqueue | `test_real_postgres_commit_failure_rolls_back_and_never_enqueues` |
| submit 失败状态可见，重试不重新执行 | `test_executor_failure_remains_visible_and_replay_does_not_submit_again` |
| 两份病历恰好两个冻结 child／台账，link 记录 requested child | `test_two_records_one_formal_parent_link_and_one_frozen_child_per_record` |
| 批量消息失败回滚父／子／台账／卡 | `test_batch_message_failure_rolls_back_parent_children_ledger_and_card` |
| 表格正式参数/hash、重放不重新 preview | `test_table_same_payload_frozen_hash_and_postcommit_retry_without_repreview` |
| hash 未确认无 run／卡 | `test_table_unconfirmed_hash_never_creates_run_or_card` |
| 实时撤权、其他用户不可借 link 读取 | `test_live_permission_revocation_hides_card_and_denies_replay` |
| 卡 endpoint no-store、既有导出再次复验权限 | `test_card_endpoint_no_store_and_existing_export_recheck_live_record_acl` |
| reset/delete/bulk-delete 活动守卫、清理保留原 run | `test_reset_delete_and_bulk_delete_block_active_then_preserve_run` |
| lifecycle 锁封住并发 launch 空窗 | `test_lifecycle_lock_closes_concurrent_launch_window` |
| 旧库重复执行加法 DDL | `test_additive_ddl_is_idempotent_on_existing_chat_schema` |

另有 8 个 contract test 覆盖消息双向合并／LLM 排除、覆盖未知、非检查类空统计、精确未检查计数、两条问题上限、Host prepare 守卫，以及表格原选择身份复验。

前端 DOM／请求测试覆盖：空文字＋固定版本病历正式发送、新任务不产生 Pi 首轮、默认清单与取消、原请求丢响应重试、刷新仅 GET、浏览器存储失败不 POST、持久消息 `toInitialMessages` 恢复、权限撤销移除内容、停止的正式 run ID、原导出 owner，以及三分支业务请求一致性。

## 退场删除点

- 删除 general 聊天材料清单的“打开技能运行页”过渡分支；case 等专用入口保留。
- 删除无调用方的 `materialRunPageHref`、`restoreMaterialRunDraft`、`material_draft` URL／运行页消费分支。
- 材料任务发送不再 append `requested_skill_id` 启动 Pi child；推荐点击和 ordinal 在本期材料路径只展开清单。
- 新卡不进入 Markdown／AssistantTurnCard／产物自动打开链。保留专用 pinned/case/原答案转换调用。

## 验证命令与结果

从仓库根目录，使用用户指定的虚拟环境：

```bash
YXDP2_MODEL_REFERENCE_PG_TEST=1 PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest <backend_modules> -v
PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest backend.tests.unit.test_chat_skill_run_pg backend.tests.unit.test_chat_skill_run_contract -v
```

模块以 `rg --files ... | grep ...` 及 owner 符号检索选取。完整的 101 个后端模块、98 个前端文件、命令和结果保存在 [c-verification.json](c-verification.json)。启用已有 `YXDP2_MODEL_REFERENCE_PG_TEST=1`，避免把 5 个可执行 PG 测试留作 opt-in skip。

```bash
cd frontend
npx tsc --noEmit
node --import tsx --test --test-concurrency=2 <frontend_files>
# 仓库根目录
git diff --check
```

| 验证 | 结果 |
|---|---|
| C 新增后端 | 25 / 25 通过：17 个真实 PG + 8 个 contract；0 失败／错误／跳过 |
| 后端全部相关模块 | 首次扩展跑 1601 项：1591 通过、4 基线错误、6 退役路径跳过。最终当前代码复跑 1601 项：1588 通过、7 错误、6 跳过；其中 3 个 schema 迁移锁环境错误串行复跑 3/3 通过，剩余仍为 4 个基线错误 |
| 前端 chat + skill-run 全部 | 98 文件，Node runner 243 项全部通过，0 失败／跳过 |
| 最新前端针对性回归 | 39 项全部通过 |
| TypeScript | `npx tsc --noEmit`，0 错误 |
| whitespace | `git diff --check` 通过 |
| 基线复验 | HEAD 原生产代码 overlay，4 项同样错误；未 checkout／覆盖工作区 |

最终复跑中 `BatchAuthoringPG` 的 3 个错误发生在 schema 初始化：日志出现 `SCHEMA_MIGRATION_DEFERRED`（250ms 全局迁移锁等待），随后合成上传因未初始化 schema 返回非 JSON。这轮与基线验证进程重叠；串行单独运行该类 3 项全部通过，未改生产迁移策略。日志 `/tmp/composer-c-pg-lock-retry.log`。不把这 3 项算作已修复的代码缺陷。

剩余后端 4 个错误均为 `test_content_release_record_wrapper.RecordDerivedDeploymentTests`：

- `test_generation_sql_failure_rolls_back_only_derivative`
- `test_managed_upgrade_without_backlink_revises_local_system_wrapper`
- `test_old_package_activation_publishes_selectable_wrapper_and_replay`
- `test_wrapper_publish_gate_failure_keeps_single_and_draft_retry`

因果链：`test_content_general_install.make_payload` 取得包含 `skills.lifecycle_history` 的合成行 → `content_release_service._general_configuration` → `general_skill_release_codec._inventory` 拒绝 `skill.lifecycle_history`。失败在 setUp 的内容打包阶段，尚未进入 C 的运行创建链；HEAD 原生产文件复验同样 4 错误。未修改内容发布 owner 来扩大本批范围。

日志：`/tmp/composer-c-backend-final-current.log`、`/tmp/composer-c-c-tests.log`、`/tmp/composer-c-baseline.log`、`/tmp/composer-c-frontend-complete.log`、`/tmp/composer-c-targeted-verified.log`、`/tmp/composer-c-tsc-last.log`。

## 文件清单

已修改：

- `backend/app/api/v1/chat.py`
- `backend/app/api/v1/skill_runs.py`
- `backend/app/core/database_pg.py`
- `backend/app/schemas/chat.py`
- `backend/app/schemas/skill_runs.py`
- `backend/app/services/agent_runtime_phase6_host_service.py`
- `backend/app/services/agent_session_lifecycle_service.py`
- `backend/app/services/batch_check_service.py`
- `backend/app/services/chat_message_adapter.py`
- `backend/app/services/chat_service.py`
- `backend/app/services/general_task_service.py`
- `backend/app/services/skill_run_router_service.py`
- `backend/app/services/table_review_entry_service.py`
- `backend/tests/unit/test_agent_runtime_phase6_chat_adapter.py`
- `backend/tests/unit/test_chat.py`
- `backend/tests/unit/test_chat_reference_retrieval.py`
- `backend/tests/unit/test_entry_audit_chat_frontend.py`
- `frontend/src/app/skills/[skillId]/run/page.tsx`
- `frontend/src/components/chat/ChatView.capabilitySelection.test.ts`
- `frontend/src/components/chat/ChatView.first-send.dom.test.tsx`
- `frontend/src/components/chat/ChatView.skill-menu.dom.test.tsx`
- `frontend/src/components/chat/ChatView.tsx`
- `frontend/src/components/chat/EntryCapabilityMenus.dom.test.tsx`
- `frontend/src/components/chat/NewTaskComposer.tsx`
- `frontend/src/components/chat/SkillMaterialChecklist.tsx`
- `frontend/src/components/chat/agentActivity.ts`
- `frontend/src/components/chat/capabilitySelection.ts`
- `frontend/src/components/chat/composer-state.ts`
- `frontend/src/components/chat/first-turn.ts`
- `frontend/src/components/skill-run/UnifiedSkillRunPage.tsx`
- `frontend/src/components/skill-run/skill-run-launch.test.ts`
- `frontend/src/components/skill-run/skill-run-launch.ts`
- `frontend/src/lib/api.ts`

新增：

- `backend/app/services/chat_skill_run_service.py`
- `backend/app/services/skill_run_card_presentation.py`
- `backend/tests/unit/test_chat_skill_run_contract.py`
- `backend/tests/unit/test_chat_skill_run_pg.py`
- `frontend/src/components/chat/ChatSkillRunCard.dom.test.tsx`
- `frontend/src/components/chat/ChatSkillRunCard.tsx`
- `frontend/src/components/chat/ChatView.formal-skill-launch.dom.test.tsx`
- `frontend/src/components/chat/skill-launch-pending.dom.test.tsx`
- `frontend/src/components/chat/skill-launch-pending.ts`
- `frontend/src/components/chat/useChatSkillLaunch.ts`
- `frontend/src/components/skill-run/skill-run-launch.chat-origin.test.ts`

- 本报告 `c-implementation-report.md` 与机器可读验证清单 `c-verification.json`。

测试维护只更新被替代的 B 行为断言、执行记录新增 JOIN 的 mock，并隔离入口测试已有的固定资料政策 owner；未更改那些业务政策。前端测试包装器的数量断言同步为脚本实际执行的 8 个场景（原断言为 9，与脚本不符）。

## 边界与后续

Now：C 实现、真实 PG 原子性硬门槛和前端自动化验证完成。整体 NOT READY 原因如上，未用双请求方案降低门槛。

Later：在另行允许真实模型运行后完成计划中的普通 member 浏览器真实单份／两份／文件验收；内容发布基线错误需要独立处理。

Not needed：D 批丰富推荐卡、正式结果追问、新执行器／基础设施、技能／wrapper 发布、内容包协议、模型／部署策略变更。

安全范围：未读取 `.env` 或密钥文件，未 SSH／访问远程机器，未发起真实模型运行；用户列出的七个禁止修改服务文件均无 diff。迁移仅在隔离测试 schema 执行，未迁移应用数据或启动／重启本地应用服务。

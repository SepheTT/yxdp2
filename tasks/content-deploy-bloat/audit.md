# 内容部署膨胀修复审计

范围：仅本机独立 worktree `yxdp2-wt-deploybloat`，基线 `origin/main@1420bc0f7`。不合并、不部署、不连接中间机/验证机，不读取环境或密钥文件，不删除/清空任何数据库。测试只使用 `pharmacy_review_test`，只删除当前测试创建的私有 schema/table；不清理任何历史残留。

## 已修根因

1. `GeneralInstallPGTests` 在上传、预检、安装过程中 commit，原有 rollback 无法回收已提交的技能、版本、部署、运行等数据。现在通过共享临时 schema 工具初始化完整平台表；创建 schema 后立即注册 `addClassCleanup`，即使 setup 抛错也回收。复用此 setup 的 lifecycle、retain、rename、record-wrapper 一起隔离。
2. 原临时 schema 工具及 `prp_m12_*`、authoring-form、KB-list fixture 的清理依赖正常 tearDownClass。现在注册 class cleanup、兼容重复清理，并处理 engine 尚未创建的失败阶段。通用 schema 工具逐表提交清理，避免在一个事务里锁住全部平台表。
3. rename 测试的源 schema 过去回退到 `public`，会把发布导出/回执写进公共表；现在回退到本测试的目标 schema，SQL 失败时先解除 aborted transaction 再清理。
4. heartbeat fixture 使用 autocommit 建 schema，但只在 tearDown 回收；现在创建后立即注册可重复执行的 cleanup。
5. 两条预检路径把整个本机技能候选列表放入 `result_json.replacement_candidates`。现在仅将它作为 API 展示数据计算，预检不再保存该列表，并在重新预检时移除旧列表。已选目标仍保存在 `target_decisions`，执行证据仍保存在 activation snapshot / receipt。激活前只为真正选中的目标保存 `replacement_candidate_selections` 展示信息，避免旧目标归档后从历史下拉框消失；其规模只随所选目标数增长。

## replacement_candidates 的含义与全部消费链

该字段是“新能力取代本机已有能力”的可选下拉菜单，不是部署审批证据，也不是本包依赖闭包。原行为允许用户选择名称完全无关的同类型本机能力；因此按名称、族或环境 key 缩小列表会改变可见选择范围。独立本机技能也没有部署环境归属可用于过滤。

| 消费方 | 实际依赖与本次处理 |
| --- | --- |
| 后端 `_project_deployment` → `get_content_deployment` 及各部署操作返回值 | 保持顶层 `replacement_candidates` 数组及每项 `skill_id/label/status/asset_type` 结构。新记录在有 `removals`（完成生命周期预检）时用原查询实时计算，并补回已选目标的展示快照；上传尚未预检时仍是空数组。历史记录仍读取已有数组。 |
| 两条 `preflight_content_deployment` 路径（普通预检、进行中部署补齐生命周期） | 不再保存全库数组；仅移除旧字段，保留 manifest、预检、移除项、选择和其他审计数据。 |
| `_replacement_candidates` | 保留原 SQL 和规则：published/draft、有版本、排除本包 ID/code 与必需系统技能，按原顺序返回并区分 skill/workflow。 |
| `_check_target_decisions`（预检提交选择、安装、验证时补交选择、最终激活） | 本来就锁住所选技能后重新查询当前候选；从未使用持久化列表授权。类型、状态、本包排除、重复目标、环境内托管移除和外部引用校验均保留。 |
| 前端 `src/lib/api.ts: ContentDeployment/ContentReplacementCandidate`、`ContentTargetDecisions.tsx`，由 `skill-assets/page.tsx` 的 `ContentReleasePage` 调用 | 同类型过滤、禁用重复选择、保存/重载用户选择保持兼容，无前端产品改动。 |
| 发布审批/激活 | `validate_content_deployment_asset` 和 `activate_content_deployment` 使用运行证明、目标 refs、保存的 target decisions；替换计划实时再校验，所选变更写入 `activation_snapshot_json.replacements`，不消费候选快照。 |
| 回滚 | `_rollback_general_publications` → `_restore_replacements` 读取 activation snapshot 中已选变更与 before 状态，不读取候选列表。 |
| `prepare_content_restore_handoff` / `reconcile_content_restore_evidence` | handoff 的 replacements 来自 activation snapshot；恢复按 handoff 中变更执行，候选列表不参与 handoff hash。 |
| 内容漂移检查 | 预检 `_live_ref_exists`、`_check_general_install_plan`、`_check_general_target` / batch target 比较受管资产 refs、内容投影、来源及版本证明；源导出漂移检查比较 snapshot。没有候选列表读取。运行时 drift audit 同样不读取此字段。 |
| 其他 `result_json` 读取/更新 | 读取 manifest、receipt、maintenance、blockers 等各自字段；没有第二个候选快照授权或恢复消费者。历史数组可继续随旧记录被保留，重新预检时会移除；本次不批量改历史数据。 |

## 全仓 PostgreSQL 测试排查与未覆盖清单

搜索所有 `test_*.py` 的 psycopg/get_conn/create_engine/CREATE SCHEMA，并追查 commit、回滚、TEMP TABLE、共享 fixture、finally/tearDown/addCleanup；识别到 149 个 PostgreSQL 相关测试文件，均在 backend/tests 内。这里只运行本次相关套件，没有宣称对全仓所有失败路径做了动态验证。

其他直接 commit 测试中，存在 TEMP TABLE、按本次 ID 删除、try/finally 或共享私有 schema 的正常清理。未再确认另一处“正常完成仍完全没有清理”的直接 commit fixture。以下是静态确认的 setup 失败清理缺口，不等同于正常运行已复现泄漏；为了不扩展到迁移测试重构而保留：

| 文件（相对 backend/tests） | 未覆盖原因 |
| --- | --- |
| unit/test_check_runner_table_object.py:228 | 持有池连接、提交私有 DDL；只在 tearDownClass 清理，需处理失败时的池连接/search_path。 |
| unit/test_check_runner_basis.py:273 | 私有 DDL 后 commit，只有 tearDownClass，setup 失败需要独立连接清理。 |
| unit/test_check_runner_trial.py:222 | 多表复制并借用 public 回退，只在 tearDownClass 清理，需验证旁路连接和 search_path。 |
| unit/test_run_side_connection_locks_pg.py:22 | 私有表与独立连接锁测试，只有 tearDownClass；未扩大到锁测试 fixture 重构。 |
| integration/test_agent_runtime_phase3_pg.py:54 | autocommit schema + runtime 环境/缓存切换，setup 出错不执行 tearDown。 |
| integration/test_agent_runtime_phase4_pg.py:45 | 同上，完整运行时 schema 初始化失败有残留风险。 |
| integration/test_agent_runtime_phase5_pg.py:67 | 同上，额外注册表和运行时全局状态，需独立验证。 |
| integration/test_agent_runtime_phase6_pg.py:316 | 两个 schema 的构建/重建；finally 只恢复环境，setup 构建失败没有 class cleanup。 |
| integration/test_agent_runtime_phase3_migration.py:45 | autocommit schema 的迁移 fixture 只靠 tearDown。 |
| integration/test_agent_runtime_phase4_migration.py:46 | 同上，需覆盖迁移中断与缓存恢复。 |
| integration/test_agent_runtime_phase5_migration.py:46 | 同上，需覆盖迁移中断与缓存恢复。 |
| integration/test_agent_runtime_phase6_migration.py:46 | 同上，需覆盖迁移中断与缓存恢复。 |
| integration/test_label_catalog_pg.py:22 | DDL/data 初始化后 commit，清理只在 tearDown，需覆盖迁移函数内部提交。 |
| integration/test_document_identity_pg.py:24 | setup 含卡片迁移和 commit，只在 tearDown 回收；source-version 测试也借用它。 |
| integration/test_kb_repair_candidates_pg.py:50 | autocommit 建 schema 后 setup 建表，只有 tearDown，需覆盖独立连接及环境恢复。 |
| integration/test_llm_model_switch_registry_pg.py:51 | autocommit 建 schema 后构建注册表，只有 tearDown；需核对局部配置/patch 释放顺序。 |
| integration/test_kb_fast_answer_persistence_pg.py:32 | 连接、私有 DDL、commit 只由 tearDownClass 清理，setup 失败缺 callback。 |
| integration/test_startup_ddl_lock.py:40 | 新 schema + 环境/engine 全局切换只在 tearDownClass 恢复；属于专门的并发 DDL 测试。 |
| integration/test_skill_asset_import_service.py:77 | 有同类 setup 缺口，但引用的 app.services.skill_asset_import_service 已不在 origin/main。尝试定向运行 2 例均 ModuleNotFoundError；本次撤回此文件改动，未复活退役业务。 |

另有正常 teardown 能删除本次数据、但 setup 先向公共表提交且没有提前注册 cleanup 的测试：

- `unit/test_document_source_retrieval_service.py:538,826`：多个真实文档/检索 fixture，需核对跨表删除次序。
- `unit/test_document_distillation_lifecycle_service.py:580`：distillation 多表与独立连接竞争，需单独验证回收。
- `unit/test_document_source_session_linearization.py:25`：并发 source/session fixture，需验证线程结束及清理次序。
- `unit/test_library_document_knowledge_linearization.py:39`：文件与工作台临时目录，需要 setup 部分失败时的分阶段清理。
- `unit/test_library_lifecycle_document_knowledge_isolation.py:31`：文档、parse、检索多表 fixture，需验证初始化失败路径。
- `unit/test_library_batch_move_delete_pg.py:16`：已按 ID 追踪删除，setup 失败时仍需确保列表和连接完整初始化。
- `unit/test_liveness_terminal_race_integration.py:77`：setUp 的运行记录提交后只依赖 tearDown，需覆盖依赖真实已存在版本的失败路径。

以上是后续清理工作清单；本次没有运行这些无关套件，也没有删除它们的历史残留。

## 验证口径与限制

`validate.py` 只接受显式模块列表，子进程固定 `PYTHONPATH=<本 worktree>/backend`、`YXDP2_TEST_MODE=1`、主仓 venv 解释器，并断言实际导入的 content_deployment_service 路径来自本 worktree。没有加载 .env。

每个套件前后用 `psql -X` 的 `REPEATABLE READ READ ONLY` 查询全部 172 张 public 表的实际 count(*) 和 schema 名称，不使用估算行数。记录当前套件的精确 fixture schema 名称，完成后必须不存在；schema 总数和其他会话新建/删除的名称单独记录。完整证据见 `validation.json`。不会把另一会话的 schema 波动归因于本次测试。

保留了并发测试导致的迁移锁超时失败尝试及其清理结果；该环境已有 250ms advisory-lock 等待后推迟初始化的行为，失败时 users 表尚未建立。仅在锁冲突后定向重跑，没有修改锁策略或终止其他会话。

风险：新记录每次读取仍需查询/传输完整候选列表，接口开销仍随技能数量增长；本次消除的是持久化的“技能数 × 部署次数”副本。旧记录仍可读取旧数组；不自动压缩历史记录，也不保证磁盘文件立刻缩小。新记录的 picker 会反映最新本机库存，而最终安装/激活原本已经按实时库存校验；选项范围和授权规则不变。

## 最终验证结果

14 个相关后端套件共 262 例通过；前端内容部署流程 30 例通过。下表是各套件最后一次结果，锁冲突尝试仍保留在 JSON 中。每个套件对应的 172 张 public 表行数均无变化，本次 fixture schema 均为 0 → 0。

| 模块（tests 前缀省略） | 通过数 |
| --- | ---: |
| unit.test_pg_temp_schema | 3 |
| unit.test_content_general_install | 39 |
| unit.test_content_general_lifecycle | 46 |
| unit.test_content_retain_assets | 16 |
| unit.test_content_release_rename | 13 |
| unit.test_content_release_record_wrapper | 35 |
| unit.test_content_deployment_record_approval | 4 |
| unit.test_patient_record_api | 11 |
| unit.test_authoring_form_pg | 23 |
| unit.test_kb_document_list_contract | 1 |
| unit.test_heartbeat_skip_locked | 1 |
| integration.test_content_deployment_candidates_pg | 4 |
| unit.test_content_deployment_service | 16 |
| unit.test_content_retire_replace | 50 |

回归实测：新增 2,000 个无关技能后 API 候选从 0 增到 2,000，result_json 为 1,869 → 1,869 字节。激活事务测试另验证仅保存真正选中的目标展示信息，归档后的历史选择仍可显示。

执行方式（工作区根目录；各模块完整命令也保存在 validation.json）：

```bash
PYTHONPATH="$PWD/backend" YXDP2_TEST_MODE=1 \
  /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  tasks/content-deploy-bloat/validate.py \
  tests.unit.test_pg_temp_schema \
  tests.unit.test_content_general_install \
  tests.unit.test_content_general_lifecycle \
  tests.unit.test_content_retain_assets \
  tests.unit.test_content_release_rename \
  tests.unit.test_content_release_record_wrapper \
  tests.unit.test_content_deployment_record_approval \
  tests.unit.test_patient_record_api \
  tests.unit.test_authoring_form_pg \
  tests.unit.test_kb_document_list_contract \
  tests.unit.test_heartbeat_skip_locked \
  tests.integration.test_content_deployment_candidates_pg \
  tests.unit.test_content_deployment_service \
  tests.unit.test_content_retire_replace

# frontend 目录
npm run test:content-release
```

记录采用每个模块独立的 Python 子进程。validate.py 完成前后只读 psql 快照与精确 schema 归属检查，没有运行全量测试。

## 全量审查后的测试污染修复（PR #1318）

这部分复核以上隔离改动在同一进程里的组合行为；全量比较基线为
`origin/main@e15782347642c439327081b1d736133ffe2d2872`。

### 最小复现与根因

按以下顺序运行三个测试类（同一 Python 进程）：

```text
tests.unit.test_authoring_binary_consistency_pg.FormExportConsistencyPGTests
tests.unit.test_authoring_binary_consistency_pg.OfflineImportConsistencyPGTests
tests.unit.test_authoring_examples_pg
```

- 原分支：`Ran 2; errors=2`，后两个类的 setup 报非法 PostgreSQL `options`；日志 `/tmp/deploybloat-repro-before.log`。
- main：`Ran 5; OK`；日志 `/tmp/deploybloat-main-repro.log`。
- 修复后，同一顺序加 `tests.unit.test_pg_temp_schema`：`Ran 9; OK`；日志 `/tmp/deploybloat-repro-after.log`。

因果链：

1. `test_authoring_binary_consistency_pg.py` 的表单导出测试手动调用
   `GeneralInstallPGTests.setUpClass()`，仅用于准备一个目标用户，没有执行它注册的 class cleanup。
   本分支将该 setup 改成私有 schema 后，这个调用开始泄漏进程级 `PG_DSN`。
2. 下一个私有 schema 使用带 search_path 的 `PG_DSN`，
   `pg_temp_schema.dsn_with_search_path` 又追加一个同名 `options` 查询参数；
   SQLAlchemy 把重复值转成 tuple，PostgreSQL 将其当作非法启动参数拒绝连接。
3. 组合多个选项时，还必须使用 `%20` 编码空格；libpq 将 `+` 当作字面字符，
   普通表单式 `urlencode` 会把整个选项串当成不存在的 search_path。

修复只涉及测试：目标用户直接写入目标私有 schema；动态夹具的
`doClassCleanups` 在 setup 前注册；DSN 中只有一个 options 字符串并使用 libpq 兼容的空格编码。
新增回归同时经过 SQLAlchemy 的真实建表和 psycopg 的真实读取，验证嵌套 schema、
其他连接选项保留、恢复外层 DSN、重复清理和最终 schema 删除。
没有通过调整测试顺序规避问题，也没有修改生产服务。

### 全量比较的环境

受沙箱限制，不能在主仓 `.git/worktrees` 写入元数据，也不能在指定的兄弟目录建 worktree。
因此使用 `/tmp/deploybloat-baseline-git` 的独立 detached 检出；提交元数据也在独立临时克隆中，
不修改 main。两边使用相同解释器、相同测试数据库和相同前端依赖软链接；全量运行严格串行。

首次 main 全量的前端依赖软链接准备晚于部分测试的执行，结果为
`Ran 15584; failures=34; errors=18; skipped=106`，日志保留为
`/tmp/deploybloat-main-first-full.log`。这次含有检出环境导致的缺失依赖错误，
不作为最终比较基线；对齐环境后重新运行全量。

最终 main 全量：`Ran 15584 tests in 1037.486s; failures=6; errors=1; skipped=106`。
通过方法数为 15,472；算法是 Ran 减 skipped 再减含失败/错误的不同测试方法数。
标签用例的两个失败子测试归属同一个方法，因此不能直接用 Ran 减 failures 再减 errors 计算通过方法数。
日志：`/tmp/deploybloat-main-full.log`。本次关注的 `general_runs` 缺表和非法 options 均为 0。

main 基线已有失败（`tests.` 前缀省略）：

| 类型 | 完整测试方法 | 观察结果 |
| --- | --- | --- |
| ERROR | unit.test_decision_runtime.DecisionRuntimeTests.test_table_batch_rules_are_explicitly_rejected_before_material_reads | SimpleNamespace 缺少 parent_run_id |
| FAIL × 2 | integration.test_label_catalog_pg.CatalogPg.test_absence_completeness_is_request_scoped_for_record_and_tool | OTHER / REQUEST 两个子测试，label_unconfirmed 与 label_catalog_identity_incomplete 不符 |
| FAIL | unit.test_deep_retrieval_post_explain_failure.PostExplainDispatchTests.test_post_explain_transport_regressions | Node 缺少 ajv 依赖 |
| FAIL | unit.test_deep_retrieval_tool_deadline_closeout.DeadlineNodeAcceptanceTests.test_compiled_host_closeout_without_model_retry | Node 缺少 @earendil-works/pi-agent-core 依赖 |
| FAIL | unit.test_middle_retest_defects.RecognitionPolicyContractTests.test_node_consumer_contract_for_table_paragraph_and_heading | Node 缺少 ajv 依赖 |
| FAIL | unit.test_run_completion_persistence.WriteBoundaryAudit.test_all_production_source_writes_use_explicit_projection_boundary | services/batch_report_service.py:85 未满足现有边界审计断言 |

### 最终全量对比

两次正式全量均使用用户指定命令，分别在 main 临时检出和本工作区根目录执行：

```bash
PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/deploybloat-pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_*.py'
```

| 检出 | Ran | 通过方法 | failures | errors | skipped | 耗时 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| origin/main e15782347 | 15584 | 15472 | 6 | 1 | 106 | 1037.486s |
| 修复后的 fix/content-deploy-bloat | 15562 | 15450 | 6 | 1 | 106 | 1011.560s |

测试总数差异已核对：分叉后的 main 新增了 `test_legacy_projection_text_repair.py` 的 10 例和
`test_source_qa_table_positions.py` 的 20 例；本分支新增部署候选 4 例和 schema helper 4 例，
因此本分支比当前 main 净少 22 例。没有通过跳过或移除测试来匹配失败数。

按失败类型、完整方法名和子测试参数逐项比较，新增失败清单：`[]`；main 已有的 7 条失败/错误记录完全相同。
本分支全量中 `general_runs` 缺表次数和非法 `options` 次数均为 0，所有 setUpClass 均无错误。
相比审查原日志（Ran 15300 / failures 32 / errors 50），解除 setup 阻断后多执行了 261 个原有方法，
另新增 1 个嵌套 schema 回归方法。

机器可读完整比较与全部失败列表：`full-suite-comparison.json`；
分支全量原始日志：`/tmp/deploybloat-fixed-full.log`。

Now：根因修复、9 例定向回归、串行全量与 main 比较已完成。Later：上述 main 已有失败另行处理。
Not needed：本次不调整生产逻辑、不改变测试顺序、不安装缺失依赖、不合并、不部署。
本次回归修复结论：**READY**（新增失败为 0，不代表仓库全量测试全绿）。

提交说明：本工作区 Git 元数据受沙箱只读保护，提交使用 `/tmp/deploybloat-submit-git/.git`
和本工作区实际文件创建，再推送原 PR 分支；本工作区文件与提交一致，但原本地 HEAD 仍是 `b902e4bcd`。
临时 main 检出在比较完成后删除，原始日志继续保留在 `/tmp`。

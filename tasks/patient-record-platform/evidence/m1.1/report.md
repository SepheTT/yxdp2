# M1.1 最小通用文档归属实施报告

结论：**READY（本次 M1.1 实现）**。新增验证全部通过；最终全量未发现由本次改动引起的剩余失败。全量本身不是全绿，基线之外的 5 条失败已用修改前 HEAD 实现复现，详见下文。

工作目录：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`。分支保持 `feat/patient-record-center-phase1`，HEAD 保持 `2e1ebf50a2f8619811e13759470d87806152e51b`。未 commit、push、切换分支或连接应用数据库。

## 1. 文件改动

| 文件及位置 | 改动与必要性 |
|---|---|
| `backend/app/core/database_pg.py:522` | 新建 `documents`、`encounters`、`encounter_identifiers`、`encounter_identity_confirmations`、`encounter_versions`、`encounter_lifecycle_events`。上传版本允许待确认时就诊为空，包含文件、哈希、上传序号、上传人范围内幂等键、active/voided 与正整数 revision。就诊默认指针约束在同一就诊内。M2–M4 结果关联随相应契约后续落地，本次没有预建这些表。 |
| `backend/app/core/database_pg.py:1425`、`:1492`、`:1538`、`:1568` | 四类来源外键改指向 `documents`；旧蒸馏 `document_id` 仍指向原来的蒸馏表。 |
| `backend/app/core/database_pg.py:4271`、`:4329`、`:5949`、`:6241` | KB 原 ID 回填、事务触发器、旧来源 FK 迁移及初始化接线；初始化 DDL 同步更新，下一次启动不重新引入 KB 来源 FK。 |
| `backend/app/services/document_rag_reset_service.py:93`、`:176` | 同步四处来源关系的依赖登记，加入通用身份目标及病历文件/身份的 preserve 声明。保留原登记键，未改变清理执行逻辑或扩大数据枚举。这是现有清理回归实际失败后必须补齐的兼容改动。 |
| `backend/tests/unit/test_patient_record_document_ownership.py:88` | 新增 9 项真实 PostgreSQL 约束/迁移测试。每例在指定测试库内创建独立空 schema，执行完整初始化，最后删除 schema。 |
| `backend/tests/unit/test_document_rag_reset_service.py:61`、`:161` | 扩充依赖扫描测试目标并新增 1 项病历引用必须保留、共用来源必须登记的测试。 |
| `tasks/patient-record-platform/evidence/m1.1/` | 保存测试原始日志、逐行基线差异、186 个模块清单与逐模块结果、环境对照和代码哈希。原有 baseline 与 prompts 文件未改动。 |

`document_retrieval_projections`、`kb_chunks` 的来源 FK 保持 KB 用途，测试直接查询 PostgreSQL catalog 验证（`backend/tests/unit/test_patient_record_document_ownership.py:73`）。未实现上传接口、身份识别、前端、解析业务适配、检索、第三层或作废接口；未配置或使用被禁模型。

## 2. KB 插入的数据库层保证

选择数据库层保证，无需依赖业务插入点枚举：

- `documents.document_id = kb_documents.doc_id`；原 `doc_id` 不重编号。KB 对通用身份有外键（`database_pg.py:624`）。
- `AFTER INSERT OR UPDATE OF doc_id` 行触发器在同一事务建立 knowledge 身份，拒绝与 encounter 身份冲突。KB FK 为 `DEFERRABLE INITIALLY DEFERRED`，提交时必须完整（`database_pg.py:4296`、`:4320`）。
- 使用 AFTER 而不是 BEFORE 是因为 KB 已有 `source_file_id` 唯一索引。插入被 `ON CONFLICT DO NOTHING` 跳过时，不得留下多余身份；新增用例先复现此问题，修正后通过（`test_patient_record_document_ownership.py:156`；[失败证据](conflict-test-before.txt)）。
- 删除 KB 时清理对应通用身份。仍有摄入/解析/结构来源引用时，删除触发器内的 FK 拒绝使整条语句回滚，保留原来的依赖删除限制（`database_pg.py:4304`、`:4324`；测试 `:190`）。
- 初始化先锁 KB 表，幂等回填，再安装触发器；四处旧 FK 按实际表和列查找、删除，不假设旧约束名称。新 FK 直接验证历史数据，失败则初始化事务回滚（`database_pg.py:4278`、`:4329`、`:6241`）。

测试覆盖普通 SQLAlchemy 插入、批量 SQL、upsert、另一唯一键上的冲突跳过、事务回滚和归属碰撞（`test_patient_record_document_ownership.py:141`、`:156`、`:201`）。

## 3. 新增测试及结果

归属测试模块：`backend.tests.unit.test_patient_record_document_ownership`。

| 测试 | 验证内容 |
|---|---|
| `test_fresh_initialization_twice_is_identical` | 空 schema 两次完整初始化，表/约束一致，四处来源 FK 已验证。 |
| `test_legacy_backfill_preserves_ids_rows_and_switches_all_fks` | 重建旧外键及两条 KB 记录，回填保留 KB 数量、ID 和关键字段，四类共用来源记录完整保留，两次升级幂等。 |
| `test_kb_insert_upsert_bulk_and_rollback_are_atomic` | 新 KB 自动具有同 ID 身份；批量/upsert/回滚一致性与身份 FK。 |
| `test_skipped_insert_on_other_unique_key_does_not_leave_identity` | 唯一键跳过插入不留孤立身份。 |
| `test_encounter_document_can_own_all_four_sources_after_restart` | encounter 来源可供摄入、解析、结构注释和修复引用；再初始化不恢复旧约束。 |
| `test_nonexistent_document_rejected_by_all_four_sources` | 四处来源列均拒绝不存在的 document。 |
| `test_kb_delete_retains_old_dependency_restriction_then_cleans_identity` | 有依赖时拒绝删除；清理依赖后连同身份删除。 |
| `test_owner_collision_is_rejected` | KB 不得占用 encounter 身份。 |
| `test_version_pending_identity_lifecycle_and_idempotency_constraints` | 待确认版本、默认状态/revision、非法状态/revision 与重复版本约束。 |

先写并执行测试，初次运行失败，随后实现并修正夹具；补充的唯一键冲突用例也记录了先失败后通过的结果。最终日志：[new-tests-after.txt](new-tests-after.txt)。

```text
Ran 9 tests in 4.327s

OK
```

清理模块新增 `test_encounter_references_are_preserved_and_shared_sources_are_registered`；连同原有用例一起执行：[reset-tests-after.txt](reset-tests-after.txt)。

```text
Ran 10 tests in 0.012s

OK
```

共新增 10 项测试（9 项归属 + 1 项清理登记）。清理模块也包含在最终相关回归及全量回归中。

## 4. 现有模块与全量回归

严格使用指定解释器、测试库及三个环境变量；另用 `TEST_ISOLATION_REPORT_DIR` 留存连接审计。两轮最终审计中观察到的数据库名称均只有 `pharmacy_review_prp_test`，见 [database-isolation.txt](database-isolation.txt)。完整命令见 [validation-commands.txt](validation-commands.txt)。

以 `rg -l 'canonical_ingest|document_ingest|document_parse|document_structure|retrieval' backend/tests --glob 'test_*.py'` 找出模块，排除本次新建模块后执行 186 个现有模块。**全部名称及逐模块结果**见 [existing-module-results.md](existing-module-results.md)，机器可读名单见 [existing-modules.txt](existing-modules.txt)，原始日志见 [existing-tests.txt](existing-tests.txt)。

```text
Ran 3958 tests in 102.327s

FAILED (failures=16, errors=20, skipped=25)
```

本次引起的清理依赖失败已经消除。子集中的 5 条上传用例错误为 `EncryptionKeyMissing` / `SystemExit: 78`，在应用 preflight 阶段发生，未出现在最终全量失败清单；对应路径为 `backend/app/startup/preflight.py:20`、`backend/app/llm/key_manager.py:66`。其余子集失败与基线对应，loader 条目因指定模块/发现模式产生名称形式差异。

最终冻结代码后运行指定全量命令，见 [full-tests.txt](full-tests.txt)：

```text
Ran 10321 tests in 178.942s

FAILED (failures=91, errors=219, skipped=63)
```

与提供的基线清单逐行集合比较（只提取 unittest 的 `FAIL:`/`ERROR:` 结果标题，排除同前缀的应用日志）：

- 基线：10,311 项，306 条失败/错误。
- 本次：10,321 项，310 条失败/错误；总数增加 10 正好对应新增测试。
- 305 条与基线相同；1 条基线失败未复现，不将其归因为本次修复。
- 基线之外 5 条：4 条 `test_document_distillation_process_identity`，1 条 `test_document_distillation_runtime_queue_e2e`。
- 这 5 条均在独立 Python 进程重新加载 HEAD 原始两个生产模块后复现：18 项，5 条失败。测试及进程服务文件与 HEAD 哈希一致；当前执行 `ps` 得到 `PermissionError: Operation not permitted`。进程启动时间依赖 `ps`（`backend/app/services/document_distillation_process_identity.py:64`），因此回执校验出现 `receipt_start_time_missing`。证据：[HEAD 对照](head-process-comparison.txt)、[复现脚本](head_process_comparison.py)、[环境与哈希](environment-evidence.txt)。

精确差异：[baseline-diff.txt](baseline-diff.txt)；计数及完整条目：[baseline-comparison.json](baseline-comparison.json)。没有通过跳过、修改这些测试或放宽回执校验消除环境失败。

第一轮全量期间触发器代码仍在调整，两个 `inspect.getsource` 用例因此读到旧行号对应的不同函数；最终冻结后两项均不再失败。初轮日志保留为 `full-tests-initial.txt`，最终结论仅采用 `full-tests.txt`。最终验证期间四个代码文件的 SHA256 均保持一致，记录在 [code-hashes.json](code-hashes.json)。`git diff --check` 通过。

## 5. 风险和未核实事项

- 未连接 `pharmacy_review`，故真实库的孤儿记录、现有约束偏差、活动任务和真实升级耗时均未核实。迁移用例证明的是指定测试库中重建旧状态的升级能力。
- 回填与约束变更需要表锁；大数据量或并发写入下的锁等待没有负载验证（`database_pg.py:4278`）。遇到来源孤儿或归属冲突会回滚并阻止初始化，不会静默丢弃数据。
- KB → documents 外键在提交时验证；四处引擎来源 FK 仍立即拒绝非法引用。普通成功插入返回时 AFTER 触发器已经建立身份。
- 全量保留 310 条失败/错误和 63 项跳过，不能宣称整仓全绿；其中基线外 5 条已证明与本次修改无关。
- 未运行真实病历上传、OCR、生产检索、前端或病历业务读写。这些不属于本次 M1.1；解析/文书/第三层结果关联及服务适配留给后续任务。
- 没有提交、发布或执行真实库迁移；原有未跟踪工作未覆盖。

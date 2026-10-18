# 批量提速第一刀实施与验证（2026-10-18）

目标：扩大平台批量并发容量，并将工具模型流的内容停滞等待从上游约 60 秒缩短为默认 20 秒止损；保持业务判断、引用核对、重试次数和预算约束。

开始时工作区干净，HEAD 与本地 origin/main 均为 `1167f09352af11fc737c11d80de8092bc23de9e8`；未 fetch、未做 Git 写操作。

实证路径：表格 `execute_items` 与病历 `execute_iteration` 均调用 `workflow_item_dispatch.dispatch_items`，子运行通过该调度器的线程池 `pool.submit` 执行，不作为独立 arq 子作业排队。因此共享默认值 6 可直接进入两条路径；review-worker 槽位也读取同一设置，不需要扩大一个并不存在的子作业队列。六路线程同时进入由屏障用例验证；真实数据库子运行未验证。

`BATCH_CONCURRENCY` 默认 6，合法范围 1–8；旧 `ENCOUNTER_BATCH_CONCURRENCY` 已退场，部署配置需要改名。表格现有流程显式 `max_concurrency`、病历运行已冻结的并发继续保留，不批量改写存量数据。病历固定识别图仍保留原有串行外壳声明，实际批量调度并发来自运行冻结标记。

`LLM_STREAM_CONTENT_IDLE_SECONDS` 默认 20 秒，必须为正有限数。内容包括正文、推理增量和工具调用名称/参数增量；心跳、空 delta、usage、finish 事件不续期。首增量前也受相同空闲时限约束；超时关闭响应，沿现有重试次数与预算立即重试。HTTP transport 同时限制单次读取等待，后台读取线程使用有界队列并在响应关闭后退出。

审计复用 `generation_params_json.stream_timing`，`first_content_ms` 为请求开始到首内容增量耗时，`max_content_gap_ms` 为最大无内容间隔（包含末尾等待），不新建表。空结束原因且已收到结束标志的未完成参数 JSON 使用原有截断类型与小批提示；完整合法参数继续接受，明显语法错误继续按无效 JSON 处理。

## 逐文件变更

- `backend/app/core/execution_settings.py`：新增并发与内容空闲超时的单一配置源，默认 6 / 20 秒，并发上限 8，非法覆盖直接报错。
- `backend/app/llm/content_stream.py`：新增有界逐行读取器，心跳不续期，内容停滞时关闭响应并记录首增量与最大间隔。
- `backend/app/llm/provider_quota.py`：增加真正的 HTTP streaming 发送方式，同时保持现有额度门禁与错误响应识别。
- `backend/app/services/batch_check_service.py`：病历批量改读共享并发设置，删除独立环境变量与旧默认实现，保留冻结值。
- `backend/app/services/general_task_service.py`：删除工具流完整缓冲读取，接入逐行超时、立即有界重试和逐次审计元数据。
- `backend/app/services/general_workflow_v2_registry.py`：流程目录的并发硬上限引用共享常量 8。
- `backend/app/services/general_workflow_v2_service.py`：迭代校验统一使用上限 8，删除表格上限 60 的例外。
- `backend/app/services/tool_call_protocol.py`：识别空结束原因且已见结束标志的未完成 JSON 为上游截断，沿用小批提交提示。
- `backend/app/services/user_table_review.py`：表格默认并发改读共享设置，保留显式并发并按共享上限校验。
- `backend/app/worker.py`：worker 槽位改读共享设置，并注明子运行实际在线程池内执行。
- `backend/tests/unit/test_batch_speed1.py`：新增共享设置、六路线程、假流超时/心跳/正常输出/重试/审计与截断回归。
- `backend/tests/unit/test_batch_check_concurrency_pg.py`：更新病历并发环境变量、默认值与非法配置的预期。
- `backend/tests/unit/test_general_workflow_v2_registry.py`：更新安全目录并发上限快照为 8。
- `backend/tests/unit/test_general_workflow_v2_service.py`：验证并发 9 被拒绝且 8 被接受。
- `backend/tests/unit/test_patient_record_models.py`：把流审计 fixture 接到真实 streaming transport 所用的 send/iter_lines 接口。
- `backend/tests/unit/test_tool_call_protocol.py`：将协议审计 fixture 从缓冲 POST 调整为流式发送与逐行读取。
- `backend/tests/unit/test_user_table_call_skill.py`：更新表格默认并发 6 与 1–8 合法、9 非法的断言。
- `backend/tests/unit/test_user_table_review.py`：将超上限反例从 5 改为 9。
- `frontend/src/components/skill-editor/workflow-mode/v2/WorkflowV2Inspector.tsx`：并发输入上限读取后端目录，删除前端写死的 4。
- `frontend/src/components/skill-editor/workflow-mode/v2/__fixtures__/workflow-v2-catalog.json`：同步后端目录的并发上限快照为 8。
- `frontend/src/components/skill-editor/workflow-mode/v2/table-review-call-skill.dom.test.tsx`：验证选择审核技能保留显式 1/2/6/8，并验证输入框使用目录上限。
- `frontend/src/components/skill-editor/workflow-mode/v2/table-review-call-skill.ts`：删除选择审核技能时强制将并发改为 3 的覆盖行为。
- `frontend/src/components/skill-editor/workflow-mode/v2/workflow-v2-catalog.test.ts`：将前端目录一致性断言更新为上限 8。
- `scripts/acceptance/offline_manifest.json`：将新增测试的三个类和现有协议回归纳入对应离线验收组。
- `tasks/skill-framework-v2/retire-inventory-2026-10-16.md`：追加本批删除项、保留项、环境变量迁移及其原因。
- `tasks/skill-framework-v2/batch-speed1-report-2026-10-18.md`：记录本批逐文件变更、实际测试命令、结果与未验证边界。

## 实际测试结果

1. 后端离线回归：346 通过，0 失败，0 错误，0 跳过。使用临时离线 harness，保留仓库临时目录和隔离设置，mock 数据库初始化/测试库预检，阻断网络和服务进程启动；这些结果不证明 PostgreSQL/Redis 集成或审计落库。

```bash
PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/tmp/speed1-pycache backend/.venv/bin/python /tmp/speed1_run_tests.py $(cat /tmp/speed1-offline-modules.txt)
```

实际选择的模块/类如下：

```text
tests.unit.test_batch_speed1
tests.unit.test_tool_call_protocol
tests.unit.test_user_table_call_skill.CallSkillContracts
tests.unit.test_user_table_review.GenericTableTests
tests.unit.test_user_table_review.GenericCalculatorTests
tests.unit.test_skill_tool_loop_budget
tests.unit.test_budget_actual_compute.BillableUsageTests
tests.unit.test_budget_actual_compute.LoopCumulativeTests
tests.unit.test_budget_actual_compute.TransportUsageTests
tests.unit.test_budget_actual_compute.RunBudgetActualComputeTests
tests.unit.test_budget_actual_compute.FairShareTests
tests.unit.test_budget_actual_compute.TruncationRetryTests
tests.unit.test_budget_actual_compute.RecordAttemptCapTests
tests.unit.test_table_output_truncation.TableOutputRecoveryTests
tests.unit.test_provider_quota.QuotaTests
tests.unit.test_provider_quota.ProviderErrorCodeAuditTests
tests.unit.test_general_workflow_v2_registry
tests.unit.test_general_workflow_v2_service
tests.unit.test_general_workflow_v2_runtime
tests.unit.test_general_workflow_v2_node_contract_snapshots
tests.unit.test_workflow_s4_convergence
tests.unit.test_batch_child_budget.ChildBudgetTests
tests.unit.test_batch_check_s3s4_contract
tests.unit.test_patient_record_material_blocks.TransportBudgetTests
tests.unit.test_worker_health
tests.unit.test_review_worker_reranker_warmup
tests.unit.test_general_workflow_v2_encounter_batch
tests.unit.test_patient_record_models.PatientModelTests
tests.unit.test_patient_record_models.TransportDecodeTests
tests.unit.test_patient_record_models.BackgroundPriorityTests

```

2. 前端：3 个测试文件通过，0 失败；tsc 退出 0，0 类型错误。实际执行入口 `python3 /tmp/speed1_frontend_checks.py`，内部命令均在 `frontend` 目录执行：

```bash
node --import tsx src/components/skill-editor/workflow-mode/v2/workflow-v2-catalog.test.ts
node --import tsx src/components/skill-editor/workflow-mode/v2/workflow-v2-definition.test.ts
node --import tsx src/components/skill-editor/workflow-mode/v2/table-review-call-skill.dom.test.tsx
node node_modules/typescript/bin/tsc --noEmit --incremental false
```

3. 数据库用例无法完成：首次仓库测试引导连接本机 PostgreSQL 时被沙箱以 Operation not permitted 拒绝；未启动数据库或 Redis。随后以下离线探测明确阻断数据库，结果 0 通过、0 断言失败、7 个环境错误（4 组 setUpClass，3 个审计用例），不能计为通过：

```bash
PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/tmp/speed1-pycache backend/.venv/bin/python /tmp/speed1_run_tests.py tests.unit.test_batch_check_concurrency_pg tests.unit.test_batch_check_s3s4_pg tests.unit.test_user_table_review.GenericTablePG tests.unit.test_user_table_call_skill.CallSkillPG tests.unit.test_patient_record_models.SkillRunUsageAuditTests
```

4. 最终 `git diff --check` 通过；Python AST 与 JSON 解析检查通过。开发中发现并修正了 HTTPX Timeout 构造兼容问题，并将旧上限断言调整为 8/9；上面 346 条为修正后的最终结果。

## 未验证及刻意保留

- 未验证实际 PostgreSQL 台账、两类批量端到端执行、真实审计落库和 Redis worker 健康；离线审计检查验证的是调用参数。
- 未调用真实模型、未复测 60 对象墙钟或生成吞吐，因此没有新的加速倍数结论。
- 未启动服务、未连接远程机器、未修改环境文件、未做 Git 写操作；没有新增业务规则或改变引用/判断规则。
- 保留现有显式流程并发、冻结运行、写操作串行、非流式调用、额度门禁与原有预算/重试次数；未迁移存量流程或修改部署配置。
- 临时测试 harness 与模块清单位于 `/tmp`，未加入仓库；新增正式测试已接入离线 manifest，前端断言在已有 `test:table-review` 测试脚本覆盖的文件中。

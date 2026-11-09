# 病历旧结构事实：开发与离线验证

日期：2026-11-10。工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-stale-facts`；分支：`fix/record-stale-facts`；基线：`7785335739a14cf82fe4702ef0796fafc976f0b4`。

真源：`/Users/ryan/.yxdp2/qa/record-stale-facts-20261110/design.md` 第 5、6.1、7.1、7.2 节。已读 AGENTS.md 十条和 CLAUDE.md。

## 目标、根因和完成条件

根因链：目录替换完成 → 全局首次提取暂停挡住事实调度/执行 → 旧 published 指针保留 → 部分消费者把新目录和旧事实冻结在一起 → 原有 medication 范围校验正确拒绝。

本轮目标：新冻结只产生同 version/parse/structure 的事实配对，或 generation=None；结构替换只登记有来源、范围可核实的维护请求，关闭首次提取时仍能消费维护任务；原文回退、分类不可用和维护状态对用户一致可见。离线验收完成；不宣称存量病历已修复或真实药物问答已恢复。

未部署、未连接两机、未执行存量维护、未调用真实模型、未 git add/commit/push、未生成 bundle/patch、未使用 GitHub 连接器。业务库没有本任务写入；PG 样本全部通过 tests.support.test_env 建在测试库/私有 schema。

## 实现与文件锚点

路径均相对 worktree 根；行号对应本次交付。

| 文件与行号 | 改动及必要性 |
|---|---|
| `backend/app/services/patient_record_fact_maintenance.py:29`（新增） | 单一 SQL 许可谓词供扫描与执行核实；核对活动 version、同 parse、complete 目标、来源 generation/旧 superseded 结构及固定 input_hash。第 74 行登记来源，第 118 行 CAS 更新状态，第 130 行统一过渡文案，第 143 行精确请求取消/恢复。 |
| `backend/app/services/patient_record_structure_storage.py:107` | 共用 supersede_others 在目录发布事务内登记请求，同时停止被替换目录上的活动请求；普通完成、已完成结构复活、HIS publish_directory 都经此边界。 |
| `backend/app/services/patient_record_facts_storage.py:47` | 显式维护请求 ID 固定在事实输入身份中，并在 pinned manifest 校验时保留。历史目录复活可能命中已退休的已完成 input_hash；此字段使受限重建产生自己的稳定身份，不重开/覆盖旧 published payload。**不进入结构 input_hash/result**。 |
| `backend/app/services/patient_record_facts_storage.py:145` | schedule 只接受数据库核实的维护许可；当前已存在配对 published 时结束请求；同请求按 input_hash 复用。无历史事实时仍不允许 PDF 首次提取。 |
| `backend/app/services/patient_record_facts_storage.py:282`、`:294`、`:345`、`:461` | pending_versions、prepare_facts、pending、process_step 都覆盖维护许可；准备期错误也持久化可见 failed，避免无 generation 时每轮补扫重试。HIS 确定性 mapping 例外保留，叙述首次提取仍暂停。 |
| `backend/app/services/patient_record_facts_storage.py:376` | checkpoint 合并保存 state 固定字段；发布仍沿原 manifest、租约和原子指针切换。维护任务按 structure→generation 锁序；取消撤销租约，晚结果/晚异常不能覆盖已取消或新租约。 |
| `backend/app/services/patient_record_facts_storage.py:593`、`:631`、`:666`、`:680`、`:746`、`:821` | progress 不被全局 paused 掩盖；统一已选目录配对读取；拒绝历史混绑而不重写 context；summary/list 当前语义一致；unavailable total=None；额度恢复只消费当前有效维护许可。 |
| `backend/app/services/patient_record_chat.py:124` | 问答先选目录，再按该目录解析 generation；冻结 facts_availability；无事实沿原 terminology 行为，不取旧词典。历史 qa_run 在授权和漂移核对后核实冻结 tuple。 |
| `backend/app/services/patient_record_run_context.py:86`、`:110`、`:153` | 启动前置提示维护状态；目录先选、事实后配对；原文契约不改变，事实必需契约继续拦截。历史绑定保持固定。 |
| `backend/app/services/patient_record_versions.py:81` | 列表复用轻量 generation 绑定选择，不读取事实 snapshot；has_published 与详情一致，维护失败/取消/运行状态可见。 |
| `backend/app/services/patient_record_sourceqa_facts.py:137` | 空事实材料带结构更新原因；不会触发旧药物投影或泄漏旧分类/词典。 |
| `backend/app/services/patient_record_sourceqa_service.py:133`、`:164`、`:180`、`:257` | 提示进入用户进度、正常原文回答和失败结果；目录漂移提示不再被一般索引文案覆盖。 |
| `backend/app/services/source_qa_failure.py:14` | medication_generation_scope_mismatch → reading_consistency；目录漂移提示重新提问；不放宽错误放行条件。 |
| `backend/app/services/patient_record_tools.py:29`、`:52` | overview/旧分类入口明确 has_published/unavailable，携带相同过渡提示。 |
| `backend/app/services/patient_record_slim_tools.py:51`、`:95` | overview 和分类清单沿冻结上下文，空事实 total=None，保留导航不可引用语义。 |
| `backend/app/services/tool_runtime/patient_record_tool_catalog.py:115` | medication_list/list_records 无事实时复用过渡提示、unavailable/total=None、citation_eligible=false。 |
| `frontend/src/components/patient-records/RecordFacts.tsx:235`、`:263`、`:309` | 切版本清旧分类；处理 total=null；显示维护文案及额度提示；pending/running 继续现有轮询。 |
| `frontend/src/components/patient-records/RecordProgress.tsx:100` | 优先显示服务端维护提示；后端给真实 pending/running，现有轮询不会因全局暂停提前停止。 |
| `frontend/src/components/patient-records/RecordWorkspace.tsx:144` | 唯一另一个事实分页消费者兼容 total=null，避免错误把不可用清单当零条。 |
| `frontend/src/components/chat/PatientRecordAnswer.tsx:61` | 既有 notice 位于折叠详情中，因此最小补充始终可见的维护提示，不改版。 |
| `frontend/src/lib/api.ts:2495`、`frontend/src/lib/patient-record-chat.ts:17` | 维护状态/notice 和 nullable total 类型。 |
| `scripts/ops/rebuild_stale_record_facts.py:19`、`:43`、`:60`（新增） | 默认只读清单/估算；显式白名单提交；本脚本批次的状态、取消、恢复。只输出技术 ID、时间、散列、状态和计数；不运行模型/提取循环。 |

测试新增/调整：

- `backend/tests/unit/test_patient_record_stale_facts_pg.py:1`：合成 PDF/医嘱、配对复现、真实 PG 事务、维护生命周期、脚本和 HIS 发布。
- `backend/tests/unit/test_record_run_fact_requirements.py:59`、`:101`：迁移 selector mock；维护提示下事实契约拦截与原文契约保持。
- `backend/tests/unit/test_patient_record_run_context.py:31`、`test_patient_record_p2m1.py:129`：旧单测补充新 selector/冻结核对边界的 mock；真实 tuple 校验另由新 PG 测试覆盖。
- `backend/tests/unit/test_patient_record_facts_storage.py:190`：不可用 total 断言从 0 改 None。
- `backend/tests/unit/test_patient_record_medication_tool.py:131`：历史 generation 夹具同步构造一致的冻结目录，不再保留另一个 SID。
- `backend/tests/unit/test_patient_record_sourceqa_auto_index.py:288`、`:311`：结构漂移断言采用准确提示。
- `backend/tests/unit/test_patient_record_sourceqa_snapshot_session.py:21`、`:313`：新的冻结校验参与原有完整性测试；成功/失败结果及进度提示验证。
- `backend/tests/unit/test_source_qa_deadline_failure.py:15`：一致性错误与漂移文案不泄漏技术 ID。
- `frontend/src/components/patient-records/RecordFacts.dom.test.tsx:91`、`RecordProgress.dom.test.tsx:52`：维护状态下不显示旧分类/零条，继续轮询，终态停止。
- `frontend/src/components/chat/PatientRecordAnswer.dom.test.tsx:21`：提示无需展开详情即可见。

## 第 3、4 节安全边界对照

### 第 3 节：来源与历史完整性

| 边界 | 本轮处理与证据 |
|---|---|
| 原件、OCR 页面、结构 artifact、散列核验 | 沿用 bound_run、read_artifact、manifest、原文/index 门禁；没有重新 OCR、改原件、改结构 result 或复制临床事实。合成原件/页面走现有导入路径。 |
| 旧 generation / snapshot / 来源只属于旧目录 | 不修改 generation.structure_id，不复制旧事实行；新维护生成自己的快照和来源，原子切 current；PG 测试核对旧 structure_id 保留。 |
| 原文相同不代表结构/覆盖相同 | 不做 ID 前缀重写或事实搬运；按新目录重新 build_work/验证覆盖，失败 work 和缺口仍由原机制记录。 |
| 历史成对冻结与新请求分开 | validate_frozen 只拒绝混绑；一致的历史 superseded 代次不自动变 None，不重绑历史运行/报告。既有覆盖与药物服务校验保留。 |
| 历史文书、HIS 快照、Source QA 索引约束 | 不新增历史目录/历史索引兼容；不绕过 HIS canonical snapshot、索引 structure/projection、原文可读性与漂移拒绝。 |
| 权限与来源伪造 | 授权、version/parse/file/revision 校验仍先执行；只有核实的同 version/parse 结构替换才标 stale；跨 scope 仍拒绝。 |

设计第 3.1/3.2 的真实环境计数、时间线未重新查询，不将本轮合成测试冒称真实存量修复。

### 第 4 节：逐入口

| 入口 | 结果 |
|---|---|
| 新病历问答 | 选定目录的配对 generation 或 None；stale 走既有原文检索，提示进入进度与结果。 |
| facts/summary、facts 分类页 | 当前不可用时 has_published=false，无旧分类/coverage；清单 total=None。 |
| 版本列表、详情 | 同一配对定义；列表仅查询 generation 绑定小字段，事实 snapshot 不进入列表。 |
| 单病历技能、Studio 运行 | 原有事实需求判断不变；需要事实的启动前拒绝并带维护提示；明确原文计划继续。 |
| 批量 | 不改 batch 启动/事务；沿 bind_run 的相同门禁。原有半冻结回滚及批量测试通过。 |
| material_blocks | 不改业务/材料计算逻辑；沿既有 unavailable 和缺口处理，不能解释为零用药。 |
| medication_list | 无 generation 时 unavailable、total=None、不可引用；有混绑时原药物范围检查继续拒绝。 |
| list_records / overview | 使用冻结事实配对和相同过渡状态；不能带出旧分类计数。 |
| search / read_original | 原文范围、来源和 receipt 校验保持；事实缺失不解除索引/原文失败。 |
| 技能内 QA | 原绑定冻结继承，validate_frozen 拒绝旧混绑；不在旧 run 内重新取新事实。 |
| 新报告生成/发布 | 不改结果契约、证据校验或覆盖规则；继续继承启动门禁/冻结上下文。 |
| 历史报告、历史问答查看 | 不回写，不重新生成，不改历史绑定；当前访问控制保持。 |

额外硬边界：`patient_record_medication_service.py`、`runtime_limits.py`、`general_task_service.py`、`packet_capacity.py` 均无改动；没有新表、新服务、新队列、扩容或模型路由变更；没有打开生产 PATIENT_RECORD_FACTS_ENABLED；维护测试显式将 facts_enabled 置 false。MiniMax-M2.7 及 MiniMax 端点未选择、配置或调用。没有业务口径进入平台代码。

## 第 7.1 场景映射

新 PG 模块简称 `stale_pg`；完整测试名和结果见模块清单及验证日志。

| 场景 | 已执行覆盖 |
|---|---|
| S2 pending/running 仍可用 S1/G1 | stale_pg.replacement 的共同前置断言；structure_storage 的旧完成目录保留测试。 |
| S2 complete 且首次提取暂停 | stale_pg.test_reproduction_pairing_fallback_and_fake_maintenance_publication、hook_failure_backfill…；确认请求和后续 worker 放行。 |
| 新病历无历史事实且暂停 | facts_pause_pg.test_paused_pdf_creates_no_work_progress_paused_and_directory_makes_run_ready；模型禁止调用。 |
| 普通发布、复活、HIS | stale_pg 的 reproduction…、historical_complete_revival…（含再次复活）、HisReplacementPGTests；原 HIS pause 测试整组。 |
| hook 失败、掉线、重复派发 | hook_failure_backfill_duplicate_dispatch_checkpoint_restart：同请求、同 generation、work 不重复。 |
| checkpoint/重启 | 同测试验证 maps 和固定维护字段，已完成 work attempts=1、剩余调用数。 |
| failed、额度、取消 | terminal_failure_quota…、preparation_failure…、cancelled_late_exception…；人工恢复，扫描不自动恢复终态。 |
| S3、parse、作废、伪造许可 | s3_publication_revokes_g2…；new_structure_parse_void_and_forged_permissions_never_call_model。 |
| 发布与冻结并发 | concurrent_publication_freeze_and_duplicate_schedule：双读线程共 16 次冻结，允许明确目录更新重试；所有返回 tuple 成对或 None，无死锁。 |
| 旧指针下药物提问 | reproduction… + stale_medication_question_retrieves_originals_and_keeps_index_failure；药物投影禁止调用，原文 retrieval/read 被调用。 |
| G2 后新问答与词典 | reproduction…：S2/G2，terminology_ref 来自 G2；已冻结 None 的原文上下文不被升级。 |
| 混绑旧 run / 一致历史 | no_receipt_stale_semantics… + run_context、sourceqa_snapshot_session 历史 superseded / 漂移测试。 |
| 分类、overview/list/medication_list | no_receipt_stale_semantics…、facts_pause_pg 轻量列表、tool_catalog、medication_tool、p2m1 工具回归。 |
| 事实契约与原文契约、批量 | record_run_fact_requirements.test_maintenance_notice_blocks_fact_contract_and_preserves_original_contract；batch_check_pg 的绑定失败回滚及所有 batch_check*。 |
| scope 伪造 | 原 medication_service / medication_tool 全模块；新维护字段伪造 PG 测试；冻结 SID/目录前缀校验。 |
| 全局暂停下维护 UI 轮询 | facts_pause_pg 与新 PG running 断言；RecordFacts/RecordProgress 新 DOM 测试。 |
| mismatch 文案 | source_qa_deadline_failure.RecordConsistencyNotices；PatientRecordAnswer 既有失败显示和新提示 DOM。 |
| 索引失败、原文不可读 | stale_medication_question… 的 INDEX_FAILED；sourceqa_auto_index、snapshot_session 及原有 unreadable 回归。 |

## 第 7.2 第 1–3 步离线复现

使用测试库、纯合成三页 PDF：两条带起止日期的医嘱，以及一个不构成医嘱的药物提及。提取模型为可计数 fake，产出两条医嘱；原文回退测试不运行问答模型。

1. 构造 S1/G1，再发布同 version/parse 的 S2。用保留的原 pointer 读取函数与目录选择复演旧基线配对算法，得到 S2/G1；未修改的药物服务明确抛 medication_generation_scope_mismatch。
2. 相同输入经修复后的 chat.start_context 得 S2/None。事实准备不调用旧药物投影；原文 retrieval/read 分支被调用；提示在事实 audit、用户进度、成功结果与失败结果中验证。
3. 关闭全局事实提取，fake 维护发布 G2 后，新冻结为 S2/G2；词典来自 G2。**fake_calls=5，重复派发新增调用=0**。额度失败 fake=1 次，不自动重试；取消的晚结果/异常不改 pointer 或取消终态；checkpoint 已完成 work 不重做；S3 和 parse/version 漂移阻止旧输入发布；并发保持配对。

第 4 步真实本机维护及两机原题复测均留给 Claude，本轮没有执行。

## 验证命令与结果

- 后端：82 个相关模块，完整清单 `backend-test-modules.txt`；最终 **1068 tests，OK (skipped=16)，114.088 秒**。16 个 skip 是框架已有的缺失历史真实病历/回放夹具或相应子用例，本轮新增合成场景无 skip；不能将这些 skip 称为真实病历验收。
- 前端：`npm run test:patient-records` 退出 0，含 99 个 TAP 用例和其余 assertion 脚本；单独 PatientRecordAnswer.dom.test.tsx 退出 0；`npx tsc --noEmit --incremental false` 退出 0。
- `git diff --check` 通过；暂存区为空，分支/HEAD 未改变。
- app.__file__：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-stale-facts/backend/app/__init__.py`。
- 最终 TEST_PG_DSN 由框架 DEFAULT_TEST_PG_DSN 保留测试连接参数、仅替换数据库名为 `record_stale_facts_codex_20261110_test`，由 tests.support.test_env 校验并初始化。连接日志仅该数据库；nonlocal-attempts.log 为 0 行。不在报告中写连接凭据。

根目录运行方式（TEST_PG_DSN 应设为上述独立 *_test 库；不得设业务库）：

```bash
DOCUMENT_IR_STORAGE_ROOT=/tmp/stale-facts-isolated-ir \
PATIENT_RECORD_QA_ENGINE=six_step \
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=$PWD/backend \
xargs /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest -v \
  < tasks/record-stale-facts-20261110/backend-test-modules.txt

PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=$PWD/backend \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -c 'import app; print(app.__file__)'

cd frontend
npm run test:patient-records
node --import tsx src/components/chat/PatientRecordAnswer.dom.test.tsx
npx tsc --noEmit --incremental false
```

显式 DOCUMENT_IR_STORAGE_ROOT 防止本机 .env 的外部存储路径进入测试。six_step 仅固定旧引擎回归的测试环境，Source QA 测试直接注入相应执行器；没有修改产品引擎或生产环境。最终执行使用独立测试库，规避此前默认共享测试库在 schema 初始化时的 advisory lock 超时/缺表；没有为此修改平台数据库代码。早期旧 mock/旧 total/旧索引文案断言已经按新契约调整。

额外范围探针：曾运行未纳入本任务 82 模块的 `test_patient_record_material_blocks.DeclarationTests.test_catalog_generated_and_save_validation_uses_same_definition`，其“所有 material block available=false”旧断言与当前 catalog 的 true 冲突。该测试及 catalog/registry 文件没有本轮 diff；未修改 authoring/capability 策略去迎合该断言，也不把此探针报告为通过。作为独立 Later 交 Claude 判断。

## 运维脚本用法（本轮只在合成测试库执行过）

从根目录使用既有后端 Python；正常环境按已配置连接选择本机数据库。脚本不打印连接参数。

```bash
# 默认只读，完整清单 + 页数、旧代次、当前 complete SID、历史墙钟/留存回执估算
PYTHONPATH=$PWD/backend python scripts/ops/rebuild_stale_record_facts.py
# 也可只查看精确批准的版本
PYTHONPATH=$PWD/backend python scripts/ops/rebuild_stale_record_facts.py --version <完整-version-UUID>
# batch-id 由操作者选定完整 UUID；每份一个事务，仅登记请求，不执行模型
PYTHONPATH=$PWD/backend python scripts/ops/rebuild_stale_record_facts.py --execute --version <完整-version-UUID> --batch-id <完整-batch-UUID>
# 状态/取消/恢复均要求该批的精确 version 白名单，绝不接管自动发布或其他脚本批次的请求
PYTHONPATH=$PWD/backend python scripts/ops/rebuild_stale_record_facts.py --status --version <完整-version-UUID> --batch-id <完整-batch-UUID>
PYTHONPATH=$PWD/backend python scripts/ops/rebuild_stale_record_facts.py --cancel --version <完整-version-UUID> --batch-id <完整-batch-UUID>
PYTHONPATH=$PWD/backend python scripts/ops/rebuild_stale_record_facts.py --resume --version <完整-version-UUID> --batch-id <完整-batch-UUID>
```

可重复 --version 构成精确批次；按设计真实执行时仍应一次只提交一份、核对终态/成本后再提交下一份。中途前置条件变化/错误会停止后续提交，已提交任务留给既有 worker；不关闭共享队列。取消撤销该请求的 generation 租约，在途调用可能已发生，不能承诺立即零消耗。恢复重新核实结构/parse/输入，保留已完成 work；不是重新打开全局提取。

估算是旧 generation 的终态墙钟和留存 audits 回执数的约 1–2 倍，不是硬预算、完整实际调用量或费用承诺。真实 canary、停止阈值和后续存量名单由 Claude 按设计第 6 节执行。

## 风险、Later / Not needed

- Now 已完成：新读防混绑、受限维护闭环、状态/文案、脚本、合成 PG 与 DOM 验收。
- Later：Claude 独立审查、全量测试、本机真实 canary/第 7.2.4 步、存量按白名单重建、合并与另行授权部署。设计列出的独立原文索引失败不在本轮修复；合成测试证明该门禁仍保留。上述 catalog 旧断言单独判断。
- Not needed：旧事实复制/改挂、历史运行重绑、全局首次提取、新队列/服务/表、模型或预算/容量策略改变、重新 OCR、历史目录兼容改造。
- 事实 published 仍可能有显式覆盖缺口；本轮没有把 published 等同于所有临床问题可答。未进行真实供应商成本或真实答案正确性验证。

改动摘要：统一目录/事实配对读取，结构替换登记受限维护请求，补齐暂停门禁、幂等/失败/取消/恢复及用户提示；新增默认只读运维脚本。测试结果：后端 1068 项 OK（16 项历史夹具 skip），病历前端 DOM、答案 DOM、tsc 与 diff 检查通过；合成维护 fake_calls=5、重复新增调用=0。verdict：DONE（开发与离线验证完成；真实维护、提交、合并和部署未执行）。

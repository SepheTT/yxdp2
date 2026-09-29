# Claude 运行交接（2026-09-28）

**READY：增强接线及离线检查完成；真实运行验收尚未执行。** 本文替代此前因配置不明而暂停的交接。

## 已固定的行为

用户提供、Claude 于 2026-09-28 核实的主系统配置为 prose=legacy、answerability_runtime=legacy。本次没有读取主系统设置或数据库。

病历 source_qa 的流程：检索／读取 → legacy answerability → 候选生成（保留原补查、格式／名称纠正）→ 独立语义核验 → 必要时一次修订 → 重新核验 → 原文身份复验 → 结果与引用一起持久化。

- 所有模型步骤精确解析 qwen3.8-27b，thinking=disabled，无回退，保留 default_agent_turn_v1 / document_rag_answerability 原 task_name。
- legacy 使用原 `_assess_answerability_legacy` 的 schema、重试及宿主校验，注入病历专用传输；不查询 qualification，不读取全局 answerability 路由，不冒充资格已通过。
- answerability_runtime_mode 与 thinking 的来源均为“沿用主系统配置（2026-09-28 核实）”。
- 整段正文作为一个候选段适配现有增强核验 prompt、结构验证和发布判断；不恢复逐行裁剪或引用继承。首次通过为 passed；修订后通过为 revised；复核仍不通过为 rejected；修订／复核异常为 revision_failed；首次核验异常为 error。失败不发布正文，保留原因与已有核验回执。
- 所有步骤共用原总 deadline；环境总上限 300 秒、检索 30 秒保持不变。预热仍在总计时开始前。总时限不是成功保证。
- 结果 JSON 保存正文、逐条引用与扫描提示、reviews、revision_reason、steps（角色、task、模型、thinking 及来源、耗时、传输回执），检索耗时在 retrieval_traces。沿用现有 state_json/result_json 与消息事务，无迁移。
- 六步默认开关未变。知识库入口不注入 Enhanced 或病历 resolver。

## 本次证据

- 先写测试：`wiring-tests-before.log`、`frontend-wiring-before.log`。
- 后端：`wiring-tests-after.log`，95/95 通过（包含 6 项隔离测试、四路径、legacy 不查资格、所有角色模型固定、知识库行为、默认六步、持久化适配器、超时／不完整响应／证据 hash 错配）。
- 前端：`frontend-wiring-tests.log`，16 个病历测试入口加 PatientRecordAnswer 入口通过；node:test 共 55 项通过，另含脚本式断言及 5 种增强状态展示断言。
- typecheck：`wiring-typecheck.log`，`tsc --noEmit --incremental false` 退出 0。
- runner：`node --check .../run-dev6.mjs` 退出 0；新增 EXPECT_ENHANCED=1 校验逐步模型、thinking、来源和审核回执。
- 未调用真实模型、未连接数据库、未启停服务、未读 .env 或金标、未提交、未切分支。持久化测试采用 mock DB，不代表真实 DB 验收。

## 1. Claude 重启与健康检查

先确认 canonical 脚本管理的是本试验实例，避免误停并行实例；环境加载沿用既有 dev-env.sh 流程。

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl
scripts/dev/doctor-local-stack.sh
scripts/dev/stop-local-stack.sh
scripts/dev/start-local-stack.sh
scripts/dev/status-local-stack.sh
```

不加 --infra，不重建数据。如果 canonical 脚本管理的不是本试验实例，使用已有实例管理方式，不猜 PID。

确认：PATIENT_RECORD_QA_ENGINE=source_qa，PATIENT_RECORD_SOURCEQA_RETRIEVAL_DEADLINE_SECONDS=30，PATIENT_RECORD_SOURCEQA_DEADLINE_SECONDS=300；精确 qwen 注册项与 provider enabled 且唯一，传输授权有效。无需修改全局路由或资格记录。

## 2. 确认索引 v2 且可用

针对 runner 绑定的 s1/s4/s5 版本，用现有 `index_context` + `require_index` 核对 projection 以 `pr-sourceqa-v2:` 开头，以及 parse_run、revision、page_manifest、file_sha256 与 ready pointer 一致。核对 PostgreSQL 与 Qdrant 可检索、可 hydrate 原文、同文书阅读展开有效。索引有效直接复用；失败先记录原因，不自动重建。

已有不同版本的 QA run 可用于真实隔离探针（由 Claude 执行，涉及 DB/Qdrant，临时 void 操作最终 rollback）：

```bash
export PRP_PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
export PYTHONPATH="$PWD/backend"
"$PRP_PY" scripts/patient_record_sourceqa_verify.py \
  --run-id <已有版本A的run-id> --other-run-id <已有版本B的run-id> \
  --other-user-id <另一个真实测试用户id>
```

## 3. 离线复核命令

```bash
"$PRP_PY" tasks/patient-record-platform/evidence/p2-sourceqa-trial/offline_tests.py \
  backend.tests.unit.test_patient_record_sourceqa_enhanced_runtime \
  backend.tests.unit.test_patient_record_sourceqa_isolation \
  backend.tests.unit.test_patient_record_sourceqa_trial \
  backend.tests.unit.test_patient_record_sourceqa_fix2 \
  backend.tests.unit.test_patient_record_sourceqa_enhanced \
  backend.tests.unit.test_patient_record_sourceqa_answerability_policy \
  backend.tests.unit.test_source_qa_contract \
  backend.tests.unit.test_source_qa_answer_fidelity \
  backend.tests.unit.test_patient_record_qa_comparison
(cd frontend && npm run test:patient-records && \
  node --import tsx src/components/chat/PatientRecordAnswer.test.tsx && \
  ./node_modules/.bin/tsc --noEmit --incremental false)
```

## 4. 24 道电子题 × 2 次

```bash
export OUT_DIR="$PWD/tasks/patient-record-platform/evidence/p2-sourceqa-enhanced/results/"
ALLOW_HOLDOUT=1 RUN_TAG=r1 EXPECT_ENGINE=source_qa EXPECT_ENHANCED=1 \
  node tasks/patient-record-platform/evidence/p2m2/real/run-dev6.mjs electronic
ALLOW_HOLDOUT=1 RUN_TAG=r2 EXPECT_ENGINE=source_qa EXPECT_ENHANCED=1 \
  node tasks/patient-record-platform/evidence/p2m2/real/run-dev6.mjs electronic
```

每题新建会话；每轮 24 个文件。runner 先保存结果再检查，报错保留现场。检查持久化后刷新／重进历史仍显示正文、原文引用、核验状态和调用详情，点击“看原页”对应正确版本、文书和页码。检查修订失败仍显示原因；只有 passed/revised 可有正文。由 Claude 使用其授权的评分资料验收准确率与真实延时。本次未运行 48 次验收，也不预判模型效果。

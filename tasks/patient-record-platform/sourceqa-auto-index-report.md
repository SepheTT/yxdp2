# 病历 Source QA 自动索引接线修复

基线：`fix/patient-record-sourceqa-auto-index`，HEAD `44d56ffe4e15ae8b042dad5c1a5390730e665b6d`。
目标：正常上传版本的文书整理到达 complete/failed 后自动建立可用索引；缺失、过期或失败的索引有明确状态，不再向用户暴露 UndefinedTable。

## 实现与取舍

- `backend/app/core/database_pg.py`：表加入 metadata，沿用 `create_all(checkfirst=True)`；旧试验表补列使用 `_ensure_schema_ddl` 的 catalog 检查、250ms 锁等待和三次 DDL 重试。已有列不执行 ALTER。
- 表只新增 `status`、`attempts`、`error_code`、`updated_at`、`lease_token`、`lease_until`。旧成功记录的 status 默认 complete，attempts 默认 0；原有 projection、chunk_count、collection 和 created_at 不变。待建记录明确写 pending / chunk_count=0；完成后才发布 complete 指针。
- 新增 `backend/app/services/patient_record_sourceqa_jobs.py`：持久排队、租约、失败分类、cron 扫描和进度投影。扫描 active 且有终态文书记录的版本，再核对当前文书记录与当前 projection，防止历史终态误触发；有效旧索引跳过。完整扫描避免固定 LIMIT 第一页的有效记录饿死后续过期记录；不做模型调用。
- `backend/app/patient_record_worker.py`：任务放在现有 `PatientRecordFactsWorkerSettings` 的 `arq:patient_record_facts`，每 10 秒扫描。与事实任务共享该队列现有并发，但不占 OCR/文书整理单并发队列，也不新增服务。
- `backend/app/services/patient_record_structure_storage.py`：文书 complete/failed 提交后尝试写入待建状态；调度失败不回滚文书结果，cron 补漏。文书算法不变。
- worker 使用版本 `uploaded_by` 对应的真实、当前启用账号，经 `load_user` 和原 `access.version` 检查，不虚构 admin/system 身份。现有结构/事实 worker 从绑定版本派生内部工作；索引额外保留其现有用户 ACL，不扩大范围。排队、领取、执行均检查 active；执行持有版本锁，与手动重建及作废串行。
- 同版 Redis job_id 固定，DB pending→running 原子领取并带租约 token；进程超时终止子进程，过期租约由扫描恢复。普通故障最多 3 次；授权、禁用、账号权限等失败不重试，即使文书 projection 改变也不自动再次调用。修正配置后可用现有手动脚本显式重建。
- `backend/app/services/patient_record_sourceqa_index.py`：移除业务路径 DDL，继续作为手动/自动共用 builder；成功写入重置状态。读路径用保存点处理缺表，返回明确未就绪错误，避免污染外层事务；安全错误码映射中文原因。
- `backend/app/retrieval/vector_qdrant.py`：仅病历分支保留 embedding / Qdrant 的授权、配置错误类别，避免被统归临时故障反复重试；KB 默认路径、检索和切片算法不变。
- `backend/app/services/patient_record_sourceqa_service.py`：索引预检早于 reranker 预热与模型调用，未就绪时按原终态结果结构写入中文 gaps；运行中索引状态变化同样映射提示。保留原预热后开始问答 deadline 的语义。
- `backend/app/services/patient_record_processing.py`、`frontend/src/lib/api.ts`、`frontend/src/components/patient-records/RecordProgress.tsx`：增加问答索引进度和轮询终止条件。
- 测试：新增 `backend/tests/unit/test_patient_record_sourceqa_auto_index.py`，更新 `test_patient_record_sourceqa_trial.py`、`backend/tests/integration/test_startup_ddl_lock.py`、`RecordProgress.dom.test.tsx`。
- `scripts/patient_record_sourceqa_index.py` 无需修改，仍调用同一 build_index；新旧环境先完成正式启动迁移，脚本不再承担 DDL。

## 实际验证

未读取 `.env` 或密钥，未调用真实 embedding/模型，未修改业务数据库，未重启、部署、提交、推送。原有 `frontend/tsconfig.json` 和未跟踪提示词文件保留。

用户指定的标准命令已尝试（cwd 为 worktree/backend）：

```sh
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest tests.unit.test_patient_record_sourceqa_trial tests.unit.test_patient_record_structure_storage tests.unit.test_patient_record_sourceqa_fix2 -v
```

结果：测试导入阶段即被 `tests/support/test_env.py` 的隔离 Redis 启动阻塞，`sock.bind` 报 `PermissionError: Operation not permitted`；测试用例尚未执行。

为验证纯替身用例，以下辅助命令用 `YXDP2_TEST_MODE=1` 禁止加载本地 .env，并按文件导入测试模块，跳过统一 Redis/PG 引导；它不等同完整集成验证：

```sh
YXDP2_TEST_MODE=1 PYTHONPATH=. /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python - <<'PY'
import importlib.util, unittest
suite=unittest.TestSuite()
for name in ('test_patient_record_sourceqa_auto_index','test_patient_record_sourceqa_trial','test_source_qa_parallel_retrieval','test_kb_index_reliability'):
    spec=importlib.util.spec_from_file_location(name,'tests/unit/'+name+'.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(module))
result=unittest.TextTestRunner(verbosity=2).run(suite)
raise SystemExit(not result.wasSuccessful())
PY
```

结果：68 项中 67 通过、1 项受沙箱限制报错。分别为新增自动索引 23/23、已有 Source QA trial 22/22、并行检索 17/18、KB 索引可靠性 5/5。唯一阻塞是已有 `test_lexical_cancel_keeps_semantic_and_real_connection_usable` 的真实 PG 连接被沙箱拒绝；没有成功连接数据库。该辅助套件退出码 1，不能表述为全通过。

前端（cwd 为 worktree/frontend）：

```sh
node --import tsx --test src/components/patient-records/RecordProgress.dom.test.tsx
```

最终 4/4 通过，包含其他阶段结束后继续等待索引、索引完成/失败停止轮询。

`git diff --check` 通过。

## 沙箱外复测

以下仍需 Claude 运行；不属于本次已通过的证据：

```sh
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest tests.unit.test_patient_record_sourceqa_auto_index tests.unit.test_patient_record_sourceqa_trial tests.unit.test_patient_record_structure_storage tests.unit.test_patient_record_sourceqa_fix2 tests.unit.test_source_qa_parallel_retrieval tests.unit.test_kb_index_reliability tests.integration.test_startup_ddl_lock -v
```

特别核实真实 PG 新建表、旧表补列、重复启动无该表 DDL/不抢读锁；实际 Redis 去重和租约恢复未做运行环境验证。未启动新上传或真实重建，既有 151 片段版本未处理。

结论：实现和纯替身/UI 验证已完成，可进入 Claude 审核；真实 PG/Redis 验证未闭合，发布验收 NOT READY。

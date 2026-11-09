# 病历原文索引失败恢复：2026-11-10

## 结论与完成条件

目标：修复索引任务的错误分类与输入变化后的恢复，不改变问答、事实生成或原文完整性校验；本机 15 个失败版本逐一复现，对可构建的版本通过现有 worker 重排并验收，无法构建的保留可见失败。

代码修复已完成。本机 13 个版本经新脚本重排后均由现有 worker 完成构建；2 个上游输入阻断版本保持 failed。13 份共 10,211 chunks，当前 projection、PG 与 Qdrant 数量逐项一致。最终状态及验收统计见本文末尾。

范围：`fix/record-index-retry`，基线 `7785335739a14cf82fe4702ef0796fafc976f0b4`。只编辑本 worktree；未 add、commit、push、制作 bundle/patch 或使用 GitHub 连接器；未访问两机、未部署、未重启本机服务。未修改并行开发线文件及 runtime_limits.py、general_task_service.py、packet_capacity.py。未更改模型或服务配置。

## 已证实的因果链

1. **错误原因被压平，重试策略跟展示文案表耦合。** 基线 `patient_record_sourceqa_jobs.failure()` 将不在 ERROR_REASONS 的 ValueError 压为 BUILD_FAILED，只有四个码可重试；STRUCTURE_CHANGED 之类一次就会终止。ERROR_REASONS 中的 WORKER_INTERRUPTED 也直接判为不可重试。当前修复位置：`backend/app/services/patient_record_sourceqa_jobs.py:138`、`backend/app/services/patient_record_sourceqa_index.py:216`。
2. **普通调度扫描漏选 failed。** 基线 `pending()` 只选缺失、pending、过期 running 和目录更新的 complete；目录更新的 failed 无法走到 projection 检查。每小时 full 扫描原本就会选 failed，但授权类旧失败还被 schedule_version() 的提前返回挡住。现在普通扫描纳入目录更新的 failed，并由 prepare 检查 projection；full 扫描继续覆盖无目录时间戳更新的 revision/manifest 变化。位置：`backend/app/services/patient_record_sourceqa_jobs.py:24`、`:84`。
3. **同一输入失败没有新的预算是正确边界，缺的是有证据的恢复入口。** 同 projection 的普通 failed 仍不自动重试；projection 改变才重新 pending、attempts=0。即使 collection 改了，同 projection 的 failed 也不靠此自动清零。中断仅使用剩余额度（ATTEMPTS=3），到上限保持 failed。现有过期 running 恢复机制保留。位置：同文件 `:45`、`:65`、`:102`、`:124`、`:190`。
4. **问答拒绝 failed 是结果，不是根因。** `backend/app/services/patient_record_sourceqa_index.py:299` 的 failed 门禁保持不变；不允许读取失败/半成品索引。

重要纠正：本机 12 个 BUILD_FAILED 实际 attempts 都是 3；“未知 ValueError 一次失败”是已验证的代码缺陷，不能据此断言这 12 行的历史原因。它们今天在同 projection 下均成功构建；原异常已被旧代码丢失，本机现存 facts worker 日志也没有对应原始索引错误码。不能把历史失败归因为已证实的结构竞态、embedding 故障、权限故障或超时。中间机 23:02–23:11 的目录替换与 23:05 失败仅为用户提供的相关性线索，本次未连接中间机，未验证因果。

## 15 个版本的安全复现与根因分类

诊断真实调用 build_index，不 mock 原文、embedding 或 Qdrant。PostgreSQL 总是 rollback，不发布 complete 指针；Qdrant 可能实际 upsert（本机已授权）。每版独立子进程，600 秒上限；输出仅技术 ID、计数、封闭错误码、异常类型及代码位置，不输出异常原文或患者内容。

| 当前复现分类 | 数量 | 原始持久化分类 | 证据与根因定位 |
| --- | ---: | --- | --- |
| 当前可构建，历史原异常不可恢复 | 12 | BUILD_FAILED，attempts=3 | `diagnosis.jsonl`，同 projection 成功，完整走过 lexical/vector 写入与发布前校验；历史原因丢失点为基线 failure()，修复后位置 jobs.py:138 |
| 当前可构建，历史中断已解除 | 1 | WORKER_INTERRUPTED，attempts=3 | version `7718e5ad-a578-4aa4-84eb-15a47d9db66b`，423 chunks，8.490 秒；历史具体中断来源没有证据，不推断 |
| 原始快照文件缺失 | 1 | WORKER_INTERRUPTED，attempts=3 | version `5d9a8e1a-d759-48f0-a8b6-15d53c12243e`；真实 build_index 抛 FileNotFoundError，新分类 INDEX_IO_UNAVAILABLE；snapshots.py:600 → :245 → processing.py:42；存储解析后的原件和 shadow 原件均不存在，位置不在 tmp；见 missing-original-build.jsonl、input-failures.json |
| 上游页面反复中断，无可索引原文单元 | 1 | INDEX_EMPTY，attempts=1 | version `e52d5c53-af59-43d9-8242-32c14d554c55`；1 页 failed、0 units；页面失败原因精确匹配 processing.py:155 的反复中断终态文案；原 PDF 存在、1 页、67 个原生文本字符、0 图像，不能称原件为空。build_index 在 index.py:175 抛 INDEX_EMPTY。见 input-failures.json、empty-original-counts.json |

没有复现出目录损坏、构建期间输入变化、embedding/Qdrant 故障或权限错误；这不证明历史未发生这些错误。构建期间输入变化的真实 PostgreSQL 竞态/拒绝发布由现有 lock_boundary 测试覆盖。

缺原件版本必须先恢复同哈希原始快照；页面失败版本必须先处理并重试上游页面解析。本任务不修改原文、解析任务、目录或事实生成，不将失败索引伪装为 complete。这两行保持原来的可见失败码；诊断码单独留证，不覆盖历史终态。

## 改动与边界

| 文件:行 | 改动及必要性 |
| --- | --- |
| `backend/app/services/patient_record_sourceqa_jobs.py:45` | 同输入 failed 保持终态；未耗尽预算的中断恢复 pending 且保留 attempts；新 projection 走既有 upsert 获得新预算 |
| `backend/app/services/patient_record_sourceqa_jobs.py:84` | 普通扫描纳入目录更新的 failed、未耗尽预算的 failed 中断；扫描只选 ID，projection IO 继续留在可终止的 prepare 子任务中 |
| `backend/app/services/patient_record_sourceqa_jobs.py:138` | 保留精确白名单错误码、独立判定可重试性；任意 ValueError 文本统一 INVALID_INPUT；权限/超时/IO 使用封闭分类，避免 URL、凭据或患者文本入库 |
| `backend/app/services/patient_record_sourceqa_index.py:216` | 只改错误分类与固定安全说明，新增 RETRYABLE_ERRORS；不改 build、授权、projection 或 require_index |
| `scripts/ops/requeue_failed_record_indexes.py:17` | 默认只读列出 failed 的 version/error_code/attempts/projection_changed/建议动作；旧任意错误文本不会原样输出 |
| `scripts/ops/requeue_failed_record_indexes.py:55` | 显式重排只更新白名单内 failed；先读输入，再短暂锁元数据并核验 stamp；状态、projection、attempts、error_code、updated_at 全部比较后更新，避免并发覆盖 |
| `scripts/ops/requeue_failed_record_indexes.py:79` | --execute 缺少精确 --version 列表立即拒绝；重复 UUID 去重；非 UUID/通配符拒绝；不直接构建、不 enqueue 新服务 |
| `scripts/ops/diagnose_record_indexes.py:23` | 有时限、隔离异常输出的真实 build 复现；仅允许本机 PG/Qdrant，PG rollback，Qdrant 写入已授权 |
| `backend/tests/unit/test_patient_record_sourceqa_retry.py:18` | 新增离线错误分类/预算测试及隔离真实 PG 的调度、扫描、运维边界测试 |
| `backend/tests/unit/test_patient_record_sourceqa_auto_index.py:75` | 更新旧授权失败调度预期（输入变化可重新验证，授权本身不豁免）与 TimeoutError 的新封闭码预期 |

Now：上述修复、15 版复现、13 版本机重排及计数验收。
Later：原件恢复、失败页面解析修复；Claude 完成全量测试/提交/合并后，使常驻 worker 采用新代码；两机操作需要独立部署授权。
Not needed：无限自动重试、改问答门禁、修改事实存储/结构存储、增加服务/全局策略、重做模型或检索架构、大规模评测。

## 测试

主仓解释器 + worktree PYTHONPATH；打印的 app.__file__ 为：
`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-index-retry/backend/app/__init__.py`。

定向命令（仓库根）：

    DOCUMENT_IR_STORAGE_ROOT=/private/tmp/record-index-retry-test-ir PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=$PWD/backend /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest backend.tests.unit.test_patient_record_sourceqa_retry backend.tests.unit.test_patient_record_sourceqa_auto_index backend.tests.unit.test_patient_record_sourceqa_lock_boundary -v

最终实际执行同三模块的 unittest loader，并在同进程打印 app.__file__，结果 **45 tests / OK / 8.815s**，完整记录 `tests.log`。其中 12 项新增测试（4 项离线、8 项隔离 PG）；已有自动索引 28 项、已有锁边界 5 项。真实 PG 测试写入隔离 `_test` 数据库的私有 schema，不使用开发库/Qdrant/真实模型。

覆盖：具体错误码及内容变化/目录未就绪重试、三次上限、未知消息脱敏、输入变化清零、输入未变不重试、collection 单独变化不清零、普通/每小时扫描、中断恢复保留预算、过期 running 恢复与 claim 上限、默认 dry-run 无写入、execute 无白名单/通配符拒绝、只动选定 failed、不动 complete/pending/未选 failed、并发状态/输入变化拒绝更新、发布前竞态拒绝。

首轮 PG 夹具因继承 DOCUMENT_IR_STORAGE_ROOT 指向不可写目录而产生 PermissionError，页面无法完成；第二轮有一个测试误把单页扫描当全量扫描。已分别使用临时产物目录及 keyset 分页收集修正；未改变生产逻辑去迎合测试。`baseline-lock-test.log` 留存首轮环境失败。全量测试按任务分工留给 Claude。

`git diff --check` 通过；未运行全量测试、未做浏览器病历问答测试。单测、真实重建、索引计数分别证明不同事实，不互相替代。

## 本机执行与复核方式

- `baseline.json`：15 个初始 failed 的安全元数据快照。
- `diagnosis.jsonl`：15 个当前输入复现；`missing-original-build.jsonl`：缺原件版本进一步直接调用真实 build 的异常位置。
- `requeue-dry-run.jsonl`：默认扫描 15 行；13 个建议诊断后重排，1 个原件检查失败，1 个 EMPTY 保持失败。
- `requeue-versions.json`：13 个精确 UUID；`requeue-execute.jsonl`：selected=13 / requeued=13 / skipped=0。
- `run_local_ops.py`、`run_local_diagnosis.py`：仅在内存加载主仓配置，不复制配置或密钥；校验 PG/Qdrant 为回环地址。
- 常驻 worker pid 在本次核验为 83071，cwd=`/Users/ryan/Documents/dev/vscodeprjs/yxdp2`，主仓 HEAD 为 `7785335739a14cf82fe4702ef0796fafc976f0b4`。构建由该现有 worker 完成，没有启动 worktree worker 或替换主仓代码。
- `verify_local_indexes.py` / `local-final.json`：对原始 15 个 ID 读状态；complete 必须通过当前 context 的 require_index，并比较 pointer.chunk_count、PG exact scope 的 active/searchable chunk 数、Qdrant exact scope 向量数（不读 payload）。

本机旧 13 行恢复不依赖新 worker 逻辑：显式重排后，主仓原有 builder 就能成功。**新自动调度/错误分类尚未进入常驻 main worker；只在 worktree 定向测试中验证。** 后续由 Claude 合并并按正常流程使本机 worker 使用新代码。

## 两机后续步骤建议（本次未执行）

在 Claude 完成合并、另行获准部署并使目标机 worker 使用新代码后，于各目标机项目根目录，使用该机正常应用环境执行（不要把本机配置、密钥或 13 版白名单复制过去）：

    PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=$PWD/backend backend/.venv/bin/python scripts/ops/requeue_failed_record_indexes.py

中间机：用户已给出的 version 为 `d9536196-7edd-4ba5-8f41-89ab42421896`；先定向 dry-run 检查当前 projection/输入，确认能构建后仅重排此 ID：

    PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=$PWD/backend backend/.venv/bin/python scripts/ops/requeue_failed_record_indexes.py --version d9536196-7edd-4ba5-8f41-89ab42421896
    PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=$PWD/backend backend/.venv/bin/python scripts/ops/requeue_failed_record_indexes.py --execute --version d9536196-7edd-4ba5-8f41-89ab42421896

如果 projection 已变，新调度扫描本身会恢复；显式命令用于定向修复，无需等整点 full 扫描。输入未变也可在诊断后显式重排，不改自动重试边界。

验证机：用户仅给出 failed=2，未给出具体 ID；本次禁止访问两机，**不知道这两个 UUID，不能虚构**。从目标机上述默认 dry-run 的两个 version_id 建立精确白名单，逐项确认输入可读后执行：

    PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=$PWD/backend backend/.venv/bin/python scripts/ops/requeue_failed_record_indexes.py --execute --version UUID_FROM_DRY_RUN_1 --version UUID_FROM_DRY_RUN_2

两个 UUID_FROM_DRY_RUN 是说明性占位符，脚本会拒绝直接执行占位符；需替换为实际 UUID。原文缺失、目录校验失败或上游页面未完成者先修输入，不盲目重排。等待现有 worker 完成后，对每个精确 version 比较当前 projection、终态与 PG/Qdrant 数量；不能只以命令退出码 0 当作构建成功。


## 本机最终逐项结果与交付 verdict

| version_id | 原错误 / attempts | 最终状态 / attempts | pointer / PG / Qdrant | 结论 |
| --- | --- | --- | --- | --- |
| `0183bd39-86b8-4ce5-942b-cd3129c2d420` | BUILD_FAILED / 3 | complete / 0 | 195 / 195 / 195 | 当前 projection 有效，三方数量相同 |
| `350c875c-f439-4381-9f98-d7bb6a4ba887` | BUILD_FAILED / 3 | complete / 0 | 566 / 566 / 566 | 当前 projection 有效，三方数量相同 |
| `42a70e62-632e-4a95-b118-43d4edbd019b` | BUILD_FAILED / 3 | complete / 0 | 259 / 259 / 259 | 当前 projection 有效，三方数量相同 |
| `49be28b7-406e-498f-895c-4012bef3ee10` | BUILD_FAILED / 3 | complete / 0 | 1617 / 1617 / 1617 | 当前 projection 有效，三方数量相同 |
| `5d9a8e1a-d759-48f0-a8b6-15d53c12243e` | WORKER_INTERRUPTED / 3 | failed / 3 | 0 / — / — | 原始快照缺失，未重排 |
| `7718e5ad-a578-4aa4-84eb-15a47d9db66b` | WORKER_INTERRUPTED / 3 | complete / 0 | 423 / 423 / 423 | 当前 projection 有效，三方数量相同 |
| `7ff46390-0d34-4c6f-abc1-978f521ba6c8` | BUILD_FAILED / 3 | complete / 0 | 2510 / 2510 / 2510 | 当前 projection 有效，三方数量相同 |
| `81229d5f-3927-4d88-bed8-f5770198b727` | BUILD_FAILED / 3 | complete / 0 | 167 / 167 / 167 | 当前 projection 有效，三方数量相同 |
| `9aedba4c-c20a-4210-a067-352c2fdd17fc` | BUILD_FAILED / 3 | complete / 0 | 595 / 595 / 595 | 当前 projection 有效，三方数量相同 |
| `9e3f3c83-64ca-41d0-aef1-c4073c2e31cc` | BUILD_FAILED / 3 | complete / 0 | 766 / 766 / 766 | 当前 projection 有效，三方数量相同 |
| `a55bf39d-5452-4c70-a90a-3a7d4d2c06b6` | BUILD_FAILED / 3 | complete / 0 | 910 / 910 / 910 | 当前 projection 有效，三方数量相同 |
| `aa7040df-0ece-44ef-bc90-ece48d6f3afc` | BUILD_FAILED / 3 | complete / 0 | 493 / 493 / 493 | 当前 projection 有效，三方数量相同 |
| `ad888ed8-3b9b-4bc7-9e0e-5f20fcd2830c` | BUILD_FAILED / 3 | complete / 0 | 1595 / 1595 / 1595 | 当前 projection 有效，三方数量相同 |
| `d34ec8e6-1ba6-4b0e-8bef-65a3a3a55dec` | BUILD_FAILED / 3 | complete / 0 | 115 / 115 / 115 | 当前 projection 有效，三方数量相同 |
| `e52d5c53-af59-43d9-8242-32c14d554c55` | EMPTY / 1 | failed / 1 | 0 / — / — | 上游单页反复中断、0 units，未重排 |

重排 13/13 成功；最终 complete=13、failed=2、pending=0、running=0。13 份合计 **10,211 chunks**；13/13 当前 projection 有效、13/13 PostgreSQL 与 Qdrant 精确数量一致。两份 failed 保持原错误码与尝试次数，没有清零或伪造成功。

改动摘要：索引任务保留封闭具体错误码，内容/目录变化可有限重试，输入变化获得新预算，同输入失败保留终态，中断遵守三次上限；新增只读默认、精确白名单执行的运维脚本。测试：45 项定向测试通过，git diff --check 通过。本机修复：13 份恢复、2 份输入阻断留在可见失败；历史 12 份 BUILD_FAILED 的具体原异常无法从已丢失的信息恢复，未冒称已确认结构竞态。**verdict：DONE（本任务范围；输入恢复、全量测试、提交合并及两机部署另行处理）。**

# 资料草稿批量重新识别脚本：本机演练报告

日期：2026-11-12。工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-reextract`，分支 `feat/identity-reextract-script`，基线 `4096967368c61c7ddfad8665bf6a69e76d806ccb`。未 commit、stage、push；未连接中间机或验证机，未部署或重启现有服务，业务模型调用 0。工具未提供会话 token 总量，无法报告准确额度数字。

## 结果与边界

新增 `scripts/ops/reextract_document_identity.py` 和 `backend/tests/unit/test_reextract_document_identity.py`。真实测试库正常写入 3 份、增加 3 个事件，状态保持 pending；中途失败与 revision 冲突均停止在第 2 份，保留第 1 份提交；恢复后 7 张表逐行哈希与写入前完全相同。独立主会话再用最终脚本完成 2 份 CLI 全链，结果一致。

业务库 `pharmacy_review` 的所有访问均在显式 `SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY` 事务中。资料 73 行、identity 事件 526 行，独立前后完整哈希一致。测试库 `pharmacy_review_reextract_test` 保留，未删除。**执行中有一次默认共享测试库初始化失误，见下文；不能声称所有测试写入从始至终都仅落在本轮自建库。**

七问沿用派活已定答案：方向为可核对、可恢复的批量草稿升级；正确性为只动未确认、无人改、pending 草稿且逐行回读；使用文件式子命令；复用现有确定性抽取和 mutate；顺序为代码核实、纯函数、只读业务 plan、隔离库真实演练、选测、报告；复用 generate_candidate/load_document/digest、mutate、qualifies/file_matches；不作业务判断，doc_type 与允许字段由配置声明。不涉及界面和平台机制扩展。

## 代码核实及涉及表

已亲读 `document_identity_extractor.py`、`document_identity_service.py`、`document_file_identity_service.py`、`material_blocks/label_catalog.py`、平台表定义和只读 preview 脚本。v8 是确定性本地抽取；不会调用模型。`mutate(action='extract')` 对非空正式卡会转 needs_review，因此脚本绝不允许这类资料进入候选。

| 表 | 真实调用用途 | 测试库复制行数 |
|---|---|---:|
| kb_documents | plan 全行基线、load_document、锁行、mutate 草稿和 revision、恢复 | 73 |
| kb_document_identity_events | edit 排除、抽取历史、operation 幂等、写事件、按 operation 恢复删除 | 526 |
| files | load_document 源文件哈希/文件名、锁文件哈希、file_matches | 71 |
| kb_chunks | generate_candidate 读取当前 doc/parse/projection 的证据与定位 | 23670 |
| document_parse_runs | file_matches 对旧快照核实 source_file_id 与文件哈希历史 | 131 |
| document_retrieval_projections | load_document SQL / file_matches 的历史快照核验 | 838 |
| system_settings | mutate 末尾 view 只读 drug_label_preferences_v1 | **0** |

未复制病历、运行、对话、用户、密钥或模型配置表。system_settings 仅建空表，正常走 view 的默认偏好。files 仅复制被资料或所需 parse 引用的元数据；源文件目录没有写入，抽取只读库内 active chunks 和仓库词典，实际无需打开源 PDF。

建库脚本保存在本机受保护证据目录 `~/.yxdp2/ops/reextract-20261112/rehearse.py`：先从当前本机连接配置读取 DSN、不打印或写入 DSN，再创建唯一的本机回环 `pharmacy_review_reextract_test`。从业务库 READ ONLY 的 pg_catalog 导出这 7 张表的列、默认值、NOT NULL、主键、唯一约束、check 和索引，复制限定资料行，然后建立 7 表内部 FK。**省略指向未复制表的外部 FK**，避免为了演练引入病历等无关表。首次 FK 顺序不对导致建表事务整体回滚；随后改为先主键/unique 再 FK，在原空测试库重跑成功，未删库重建。`setup.json` 记录行数、建库标识及初始逐行哈希。

## 脚本行为与核对方法

- 所有输入输出为显式 UTF-8 JSON；所有输出 `ensure_ascii=True`、0600、临时文件 fsync 后原子替换并 fsync 目录；不使用 stdin、CSV 或把 JSON/repr 拼入 Python 源码。CLI 参数及脚本源码均限制 ASCII。
- plan、backup、verify、restore 默认演练使用 READ ONLY；plan 还在事务中 SHOW `transaction_read_only=on`。计划保存 config、随机 run_id、数据库名/OID/服务地址/端口、版本、全部资料整行及排除两列后的 SHA256、正式卡/confirmed 数量、全事件基线。
- 候选必须无正式卡、pending、无确认人/时间、存在字典草稿、无 edit 事件、任何层无 manual_basis、doc_type 符合、在指定 doc_ids 内且不在保护清单；qualifies 必须是 label_unconfirmed。排除项包含原因、字段、最多 40 字符的值。
- 整份草稿差异只允许配置字段、对应 provenance 子树及 extractor_version/extraction_key/issues。v8 **没有生成时间等易变字段**，因此规范化哈希不排除任何字段。按规范化 JSON 比较，区分缺失/null、bool/int/float；不使用 Python `True == 1` 作为 JSON 相等判断。
- source_snapshot 只有 source_file_id 从 null/缺失补成该资料当前 source_file_id，且快照其余字段规范化 JSON 完全相同才放行。即使配置也不能把 source_snapshot/provenance/schema_version 整体加入允许字段。
- generate_candidate 与旧草稿完全相同的不列候选。现有 mutate 可能因同 extraction_key no-op 或重用旧 metadata；plan 排除已知不相容历史，write 仍严格要求新增对应事件、revision+1 和新草稿完全等于计划哈希，否则该份整事务回滚。
- backup 保存完整旧草稿、旧 revision/state、旧整行和保护列哈希；立刻读回 JSON 并逐份与同一只读快照核实，另写 `<backup>.readback.json`。write 校验 backup SHA256、plan SHA256、readback 回执内容及其 SHA256，绑定数据库，防止混用不同库/运行的文件。
- write 每份独立事务：锁资料行/源文件哈希、重核全部资格、revision/旧草稿/整行/重新生成候选，调用现有 mutate；同事务回读新草稿、pending、revision+1、qualifies 和其余列哈希，再提交。uuid5(run_id, doc_id) 确定 operation_id。
- 写回执前的进程崩溃可凭库内 operation 事件和完整行/事件证据重建进度；已有回执也必须重新核对数据库，不能盲跳。失败输出 status=failed、错误资料、稳定错误码和实际已完成份数，立即停止后续份。
- verify 核实全部候选、完整回执、正式卡/confirmed 数量、本次 operation 的新增事件数。其他文档行变化（含各时间列）和其他用户事件单列报告，不因此失败；候选历史被改则失败。
- restore 默认仅列 would_restore。`--execute` 只恢复本次 event 仍在、当前 revision/草稿哈希/其余列及写入证据均符合的资料。事务内仅恢复旧草稿/revision/state，删除该 operation 的单个事件，再要求旧整行哈希完全相等；冲突跳过列出，整份回滚。已恢复后用同一旧回执重复 write 会拒绝，重新升级应重新 plan/backup。

## 配置与本机命令

配置文件内容示例（中文仅在文件中；下面 doc_id 需换成此次审核的完整编号）：

```json
{
  "doc_type": "drug_label",
  "doc_ids": ["FULL-DOC-ID"],
  "protected_doc_ids": ["FULL-PROTECTED-DOC-ID"],
  "allowed_fields": [
    "product.specifications",
    "product.manufacturer",
    "product.marketing_authorization_holder"
  ],
  "reason": "升级说明书资料草稿识别到 v8",
  "actor": "claude-identity-reextract"
}
```

省略 doc_ids 或用空列表表示扫描全部资料；保护清单是完整 doc_id 精确匹配，不是前缀。脚本先从实际候选扣掉保护项。未指定 `--dsn-env` 时使用后端现有 get_settings().pg_dsn；测试时用进程内构造的 `REEXTRACT_DSN` 环境变量，值不写入文件或命令日志。

```bash
PYTHONPATH=backend backend/.venv/bin/python -B scripts/ops/reextract_document_identity.py plan --dsn-env REEXTRACT_DSN --config /tmp/reextract/config.json --output /tmp/reextract/plan.json
PYTHONPATH=backend backend/.venv/bin/python -B scripts/ops/reextract_document_identity.py backup --dsn-env REEXTRACT_DSN --plan /tmp/reextract/plan.json --output /tmp/reextract/backup.json
PYTHONPATH=backend backend/.venv/bin/python -B scripts/ops/reextract_document_identity.py write --dsn-env REEXTRACT_DSN --plan /tmp/reextract/plan.json --backup /tmp/reextract/backup.json --output /tmp/reextract/receipt.json
PYTHONPATH=backend backend/.venv/bin/python -B scripts/ops/reextract_document_identity.py verify --dsn-env REEXTRACT_DSN --plan /tmp/reextract/plan.json --backup /tmp/reextract/backup.json --receipt /tmp/reextract/receipt.json --output /tmp/reextract/verify.json
PYTHONPATH=backend backend/.venv/bin/python -B scripts/ops/reextract_document_identity.py restore --dsn-env REEXTRACT_DSN --plan /tmp/reextract/plan.json --backup /tmp/reextract/backup.json --receipt /tmp/reextract/receipt.json --output /tmp/reextract/restore-dry.json
PYTHONPATH=backend backend/.venv/bin/python -B scripts/ops/reextract_document_identity.py restore --execute --dsn-env REEXTRACT_DSN --plan /tmp/reextract/plan.json --backup /tmp/reextract/backup.json --receipt /tmp/reextract/receipt.json --output /tmp/reextract/restore.json
```

## 两机交给 Claude 的执行样例

**本轮没有连接或执行两机操作。** Claude 应在已获该次上机写库授权、对应后端代码部署完成后，审核 plan 排除项/变化字段和备份读回文件，再执行 write。下面是容器内部已有后端环境的样例；容器名及此次唯一目录由 Claude 填入，保护名单由现场完整编号生成，不复制本机计划去另一库。

```bash
docker exec BACKEND_CONTAINER mkdir -p /tmp/reextract-run
docker cp scripts/ops/reextract_document_identity.py BACKEND_CONTAINER:/tmp/reextract-run/reextract_document_identity.py
docker cp /tmp/reextract-run/config.json BACKEND_CONTAINER:/tmp/reextract-run/config.json
docker exec -e PYTHONPATH=/app BACKEND_CONTAINER python /tmp/reextract-run/reextract_document_identity.py plan --config /tmp/reextract-run/config.json --output /tmp/reextract-run/plan.json
docker exec -e PYTHONPATH=/app BACKEND_CONTAINER python /tmp/reextract-run/reextract_document_identity.py backup --plan /tmp/reextract-run/plan.json --output /tmp/reextract-run/backup.json
docker cp BACKEND_CONTAINER:/tmp/reextract-run/. /tmp/reextract-run/
docker exec -e PYTHONPATH=/app BACKEND_CONTAINER python /tmp/reextract-run/reextract_document_identity.py write --plan /tmp/reextract-run/plan.json --backup /tmp/reextract-run/backup.json --output /tmp/reextract-run/receipt.json
docker exec -e PYTHONPATH=/app BACKEND_CONTAINER python /tmp/reextract-run/reextract_document_identity.py verify --plan /tmp/reextract-run/plan.json --backup /tmp/reextract-run/backup.json --receipt /tmp/reextract-run/receipt.json --output /tmp/reextract-run/verify.json
docker cp BACKEND_CONTAINER:/tmp/reextract-run/. /tmp/reextract-run/
```

四个业务子命令为 plan/backup/write/verify，备份及读回回执在写入前 docker cp 到主机保存。异常立即保留 receipt，使用相同 plan/backup/output receipt 重新 write 可以安全续跑；先看失败原因。恢复同上 restore 命令，换成容器 python，先默认演练，再 `--execute`，并留存恢复回执。不要通过宿主机 Python stdin 转发任何草稿。

## 必测场景实际结果

演练证据根：`/Users/ryan/.yxdp2/ops/reextract-20261112/`，完整操作脚本 `rehearse.py`、`scenarios.py`，聚合 `results.json`。所有故障注入仅在测试库或测试脚本 monkeypatch 中；未改平台生产代码。

| 场景 | 实际结果 | 证据 |
|---|---|---|
| (a) 正常写入 | 3 份、3 新事件、pending、revision+1；仅候选草稿/revision 变，其余 5 表完全未变 | `a-normal/plan.json`、`receipt.json`、`verify.json` |
| (b) 六类保护 | 正式卡、edit、任意层 manual_basis、错误 doc_type、保护清单、非 pending 各 1 份全部排除，0 候选 | `b-protections-plan.json` |
| (c) 全草稿差异门 | publisher 非允许变化排除；source_file_id null→本文件编号放行；null→错误编号排除 | `c-difference-plan.json`；错误编号在 plan 的 generate_candidate 返回值处注入，实际生成器正常总取本行编号 |
| (d) plan 后 revision 被改 | 第二份 revision 从 7 改到 16；第一份提交到 8，写到第二份停止，回执已写 1 份 | `d-revision/receipt.json`、`restore.json` |
| (e) 中途异常 | 第二份 mutate 完成 SQL 后人为抛异常；第二份行和新增事件均回滚，第一份保留，回执 1 份 | `e-injected/receipt.json`、`restore.json` |
| (f) 幂等/回执 | 重复执行零额外写；删掉磁盘回执最后一项模拟提交后回执陈旧，按 operation 证据补齐，零额外事件；改回执 operation 或改备份字节拒绝；恢复后旧回执再次 write 拒绝 | `a-normal/receipt.json`、`bad-receipt.json`、`results.json` |
| (g) 恢复 | 默认演练 3 份、库不变；实际恢复 3 份后 7 表所有行哈希与写入前完全相同。另已改草稿的资料跳过；其他文档及他人事件变更仅报告 | `a-normal/restore-dry.json`、`restore.json`、`restore-conflict.json`、`verify-other-user.json` |
| (h) 大字段中文备份 | 规格单字段 140014 字符（含中文），超过 CSV 旧限制；完整 JSON 写入/读回一致，文件 ASCII 转义，权限 0600 | `a-normal/backup.json`、`backup.json.readback.json`、`results.json` |
| (i) 清洁 C 环境 | Python 子进程仅带 PATH=/usr/bin:/bin、LANG=C、LC_ALL=C 及必需 PYTHONPATH/DSN 变量/禁 pyc，6 条 CLI plan→backup→write→verify→restore 演练→execute 全成功，库完全恢复 | `i-clean-locale/commands.json` 及各子命令 JSON |
| (j) ASCII | 源码 bytes.isascii() 为真；源码未嵌中文 reason/草稿，CLI 也校验参数 ASCII | `results.json`、单测 |

本机业务只读 plan 的 2 个真实候选仅涉及 extractor_version/extraction_key/source_file_id 补齐，没有真实规格清理差异。测试样例从已复制的实际资料生成 v8 草稿后，在测试库注入旧公式规格和旧版本/key；其中一份同时加长中文以覆盖备份大字段。没有修改 chunks、PDF 或源文件。

主会话独立用最终脚本（SHA256 `e8af3e9d83bb9a0b99c864a6dc8250427a80518bb08d165165ed351a1876c030`）在同一测试库以清洁 C 环境完成新 plan/backup、写入 2 份、verify、重复 write、restore 演练及实际恢复；2 份/2 事件，pending 保持、仅两列变化、7 表全库逐行哈希完全恢复。最终证据：`/Users/ryan/.yxdp2/ops/reextract-root-roundtrip-20261112-final/result.json`、`before-hashes.json`、`after-restore-hashes.json`；前轮 `/Users/ryan/.yxdp2/ops/reextract-root-roundtrip-20261112/` 保留作过程证据。执行会话正常 3 份及独立最终 2 份两轮正常+恢复结论一致，2/2（100%）；这是确定性资料写入/恢复验收，不涉及临床自动判断率。

初次 a-j 演练后，代码审核又关闭了 JSON 比较中 Python bool/int/float 相等混淆，以及 SQL NULL/JSONB null 被 psycopg 同时解码成 None 的边界。前者补纯函数单测；后者在实际测试库把一份卡设为 JSONB `null`，plan 正确按正式卡非 SQL NULL 排除，然后 finally 恢复 SQL NULL，7 表快照相等，证据 `json-null-plan.json`、`json-null-result.json`。最后由主会话对以上最终版本重新独立全链验收。

## 业务库只读核对

独立主会话在所有实施前、业务 plan 后、测试完成后分别取快照，全部 READ ONLY on，资料/事件行数和完整 SHA256 不变：

- kb_documents：73 行，`35a49df53980f7e1fcf861ee6c61edee759f1c38bc2bb3f22c30bbdd7cdb3ec0`。
- kb_document_identity_events：526 行，`5eabc167cba991d7f63e7dcec4dd033019b4395fbbdeab959f680279f79d7842`。
- 证据：`/Users/ryan/.yxdp2/ops/reextract-root-audit-20261112-before.json`、`...-after-plan.json`、`...-final.json`、`...-post-suite.json`。最后一份在全套及补验结束后取得，73/526 和上述完整哈希仍相同。
- 独立 plan：`/Users/ryan/.yxdp2/ops/reextract-root-plan-20261112.json`，2 候选/71 排除。
- 执行会话 plan 和导出前后核对：本轮证据根 `business-plan.json`、`business-readonly-check.json`；显式只读事务、73/526、事务前后资料/事件哈希相等。

## 单测、选测及一次测试入口失误

直接纯函数测试命令：

```bash
PYTHONPATH=backend PYTHONDONTWRITEBYTECODE=1 backend/.venv/bin/python -B backend/tests/unit/test_reextract_document_identity.py -v
```

当前 **13/13 通过**，主会话另独立执行同命令通过。涵盖允许字段/provenance、未列字段、任意层 manual_basis、source_file_id 的等值/其他快照变化/已非空规则、缺失与 null、bool/int/float 类型差异、SQL NULL 与 JSONB null 的正式卡门禁、大字段截断、禁止覆盖隐式 readback 输入和未核实的易变字段不豁免。

执行早期曾运行：

```bash
PYTHONDONTWRITEBYTECODE=1 backend/.venv/bin/python -m unittest backend.tests.unit.test_reextract_document_identity -v
```

当时 10 项通过，但该模块入口导入 `backend/tests/__init__.py`，会 bootstrap 默认 `pharmacy_review_test` 并调用 `init_db()/init_pg_tables()`，没有事先指定本轮 TEST_PG_DSN。这是执行失误。bootstrap 不只读：会创建/升级全平台表、索引、约束，运行幂等迁移和条件 UPDATE/INSERT（例如模型容量回填、资料身份任务、默认病历处理配置等）；没有执行前共享库快照，**无法证明该共享测试库没有发生改动**。未对该共享库尝试回退、清理或进一步操作。业务库及两机没有被写入。随后独立纯函数检查改为直接文件入口（无 bootstrap、无数据库）；全套与最后局部补验都交给 suite_runner 的本轮自建专属 shard。

要求的选测命令已真实执行完毕：

```bash
scripts/dev/test-affected.sh origin/main --workers 2 --report-dir /Users/ryan/.yxdp2/ops/reextract-20261112/affected --timeout 1800
```

选测器根据两个未提交的新文件，判 `no static test coverage: scripts/ops/reextract_document_identity.py`，按现有规则自动退回 **1286 后端模块、204 前端命令全量**；没有更改门禁或绕过。suite_runner 已核实会生成独占 `yxdp2_suite_*_test` DSN，子进程覆盖 TEST_PG_DSN/PG_DSN，不使用共享测试库或本轮集成库。原始全套自然完成，用时 **1409.445 秒，原始 verdict=FAIL**：后端有效项 16223 通过、154 跳过、3 失败；隔离项 2 通过、1 error、1 fail，全部按现有清单匹配，`problems=[]`、`cleanup_errors=[]`；204 条前端离线命令、前端 tsc、runtime dist 一致性共 **206 条全部成功**。原始 3 个 active 失败均为本 worktree 漏 runtime 依赖软链所致，详见下面归因与补验。原始 summary 保留 FAIL，不冒称首轮全量 PASS。它启动时的脚本为 `81a1e464bbec6d70b140941f6c47e72743a3e0964fcede54ac913a8ce81ef84b`，已加载本轮前 12 项单测；随后 SQL NULL 边界修复通过额外 13 项直接测试和最终版本独立真实全链覆盖，没有重启全套或把前轮套件结果冒充最终版本全量。

首个 active 失败为 `unit.test_deep_retrieval_tool_deadline_closeout.DeadlineNodeAcceptanceTests.test_compiled_host_closeout_without_model_retry`：Node `ERR_MODULE_NOT_FOUND`，缺少 `@earendil-works/pi-agent-core`。已核实失败 Python 模块、Node src/test、对应已跟踪 dist JS、package.json/package-lock.json 均逐字节等于 `HEAD=origin/main=409696736`，整个 agent-runtime 无 diff；本工作区 `agent-runtime/node_modules` 确实缺失。证据 `affected-environment-check.json`。另两个先前失败 `unit.test_deep_retrieval_post_explain_failure`、`unit.test_middle_retest_defects` 同样缺 `ajv`，根因相同。主 checkout 已有完整 runtime 依赖，本 worktree 建立时只链接了 frontend/node_modules，漏了 agent-runtime/node_modules。亲自核实两边 package.json/package-lock.json 字节相同、已安装核心版本与锁定版本均为 `0.84.1-yxdp.5` 后，只在本 worktree 补 `agent-runtime/node_modules -> /Users/ryan/Documents/dev/vscodeprjs/yxdp2/agent-runtime/node_modules`；没有安装或更改共享依赖，没有修改 runtime 跟踪文件。证据 `runtime-dependency-link.json`。后端结束后，只在另一套 runner 自建独占 shard 重跑以上 3 个受影响模块，并包含最终版本的 13 项纯函数：**34/34 通过**，`problems=[]`、`cleanup_errors=[]`，覆盖这些缺包失败的确切原始测试，未重复整套。脚本：`rerun-environment-failures.py`，补验结果：`affected-rerun/summary.json`。原始结果：`affected/summary.json`。最后核实首轮 3 份及补验 1 份 `isolation/database-connections.log`，每份只出现它自己 `yxdp2_suite_*_test`，没有共享库、业务库或演练库连接；聚合 `final-validation.json`。因此环境根因及 3 项失败已关闭，目标脚本无剩余失败；这与首轮原始 summary=FAIL 是不同结论。

## 已知限制及交接

1. 本轮证明本机相同平台版本的 deterministic 抽取、写入、恢复可靠；没有证明两机现场数据或容器环境，Claude 必须各自重新生成 plan/backup，核对保护清单及字段差异。
2. 备份、计划、readback、写回执必须成套留存。计划绑定同一数据库标识/版本；它们不是签名或针对恶意操作者的认证机制。不要手改产物或用新 receipt 文件伪装同一旧运行。
3. restore 的“跳过”是保护当前他人修改，需看 skipped；不是“已完全恢复”的宣告。当前候选若其他列有变化，也跳过以保证旧整行哈希恢复要求。全部恢复后再升级应新建 plan/backup。
4. verify 的正式卡/confirmed 计数是全库严格比较，白天他人确实确认资料时会报告该项失败；其他资料行/事件变化独立列出供 Claude 判断，不回滚他人资料。
5. 全表行哈希用于审计对照，会读取全部 kb_documents/identity_events 元数据；不读病历表。大规模资料库成本随这两表线性增长，此处不引入新的批处理平台。
6. 复制结构刻意省略资料表指向无关表的 FK，未模拟线上并发进程；用锁行、写前重新生成、revision 冲突及异常注入验证事务边界。
7. 集成库 `pharmacy_review_reextract_test` 与证据目录全部保留，由 Claude 决定清理；不要把这里的故意造旧样例恢复到业务库。`review-ready` 留有已读回备份的 2 候选，独立验收另建 root 运行后已恢复到测试基线。

SCRIPT_READY

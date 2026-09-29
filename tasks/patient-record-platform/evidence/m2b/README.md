# M2-B 离线工程交付

目标：上传版本独立启动全页完整转录，批次持久化、断点恢复和有限重试；119 页无漏页、无重复发布，成功页不重跑。

## 实现与边界

- `document_parse_pages`：`(parse_run_id,page_no)` 主键，存状态、识别方式、等级、完整质量信号（包括 affects_grade）、几何、制品与响应哈希、失败原因、尝试次数。`backend/app/core/database_pg.py:1549`。
- `document_content_units`：`(parse_run_id,unit_id)` 主键和所属页面外键，保存完整文本、原始内容、表格引用、坐标、质量与使用限制。`backend/app/core/database_pg.py:1572`。
- `patient_record_parse_batches`：持久化页集合、到期时间、租约令牌和派发次数。`backend/app/core/database_pg.py:1590`。
- 上传版本增加 `parse_run_id`，初始化已有表采用幂等 ALTER；run 的来源为中性 documents，不创建 KB 记录。`backend/app/core/database_pg.py:557`、`:6344`；`backend/app/services/patient_record_processing.py:58`。
- 上传事务同时登记身份任务和整份页清单/解析批次。身份未确认也可解析；worker 每 5 秒派发，Redis 暂时不可用不会丢失数据库任务。`backend/app/api/v1/patient_records.py:186`；`backend/app/patient_record_worker.py:10`。

新增 FK 已纳入 KB 重置依赖清单，病历行及制品显式 preserve；既有依赖回归验证通过。`backend/app/services/document_rag_reset_service.py:93`。

## 队列、租约和恢复

- 独立 `arq:patient_record_parse` 队列，`max_jobs=1`；不占用 `arq:kb_ingest` 的两个 worker 槽位。复用既有 Redis/arq，不新增服务基础设施。`backend/app/patient_record_worker.py:9`。
- 标准本地启动/停止/状态脚本已登记该 worker；本次没有启动或重启本地服务。`scripts/dev/lib-local-stack.sh:22`、`:673`。
- 每批最多沿用 M2-A 的页数上限（24 与配置值取小），子 PDF 大于 8 MiB 时二分；总页数无截断。每批有独立 900 秒作业期限；文档没有整项 1800 秒期限。`backend/app/services/patient_record_processing.py:71`、`:137`。
- 960 秒租约；运行实例持有随机 token。读原件/OCR 不持有数据库事务。提交时重新校验 token、租约、页集合和源哈希，并按 run→batch→page 锁序写入。失效实例不得发布。`backend/app/services/patient_record_processing.py:110`、`:253`。
- 每批页面结果、内容单元、重试批次及完成标记一起提交。提交失败全部回滚；文件使用内容寻址、原子替换、写入 fsync 和哈希验证。恢复只认数据库提交结果；事务前写出的孤立制品不计进度。`backend/app/services/patient_record_processing.py:232`、`:253`。
- 过期批次回收；连续三次进程中断/超时后转为可见失败，允许手动续跑。成功页不再可 claim。真正超时的 OCR 子进程会被终止，不使用超时后仍继续运行的线程。`backend/app/services/patient_record_processing.py:85`、`:110`、`:345`。

## 重试和内容保存

- 初次批次某页失败/空正文，持久化其结果后，单独创建该页的重试批次。最多再送两次，间隔 15、60 秒；服务暂时不可用同样采用单页退避。其他已成功页面不再送 OCR。`backend/app/services/patient_record_processing.py:253`。
- 耗尽后为 `failed / 识别失败`，保留可读原因；原件缺失/哈希不符直接可见失败，不把任何失败当成疑似空白。`backend/app/services/patient_record_processing.py:308`。
- M2-A 的 blocks、tables、image_regions、unrecognized_regions 每个成员均独立保存，表格/区域记录是对应的结构注释，并非把重复表示当作新 OCR 段落；来源集合和索引随单元返回。保存双来源正文与原始表格草稿，不经过 KB 隔离、短页置空或检索排除。纯文本无块结构的响应补整页文字单元，不编造坐标。`backend/app/services/patient_record_processing.py:188`。
- 原始响应完整保存，单独记录语义哈希与磁盘字节哈希；每次页面制品链接上一尝试制品，失败重送不删除旧响应。成功页不可手动覆盖。`backend/app/services/patient_record_processing.py:253`。

## API

前缀 `/api/v1/patient-records`。全部先做 M1 准入和上传人授权，再校验上传版本、parse run、document、file 与原件哈希绑定。省略 parse_run_id 时仅使用该上传版本的 run；指定错误 run 返回 404，不回退到 KB 或最新版。已作废版本允许原授权用户读取并返回 voided 标志。私有响应禁止公共缓存。`backend/app/api/v1/patient_records.py:34`、`:476`；`backend/app/services/patient_record_processing.py:371`。

| 方法 | 路径 | 权限/说明 |
|---|---|---|
| GET | `/versions/{version_id}/progress` | 上传人/管理员；viewer 仅限自己的记录 |
| GET | `/versions/{version_id}/pages` | 同上；filter=all/failed/low_confidence，limit/offset |
| GET | `/versions/{version_id}/pages/{page_no}/content` | 同上；完整页面结果、按顺序的内容单元与来源；制品缺失/损坏返回 409 |
| POST | `/versions/{version_id}/retry` | 上传人 member 或管理员；body={page_numbers:[...],parse_run_id?:...} |

所有接口拒绝 chat_first；viewer 拒绝写入。重试仅为指定失败页创建任务；待处理/运行中页已有持久化任务，不重复创建；成功页保持不变。不存在的页返回 404，整次请求不产生部分重试。接口实现：`backend/app/api/v1/patient_records.py:487`、`:503`、`:517`、`:557`。

进度从已提交页面行计算，processed_pages 是已有持久化结果的页数（包括待重试页的失败响应）；success_pages 包含较可靠、需核对、低可信度、疑似空白，质量计数为子集。success + failed + pending 恒等于 total。stage 为 received/recognizing/partially_readable/readable；失败页始终另列，readable 不代表全部识别成功。`backend/app/services/patient_record_processing.py:385`。

## 证据和未核实事项

- 最终结果：专项 14 项通过；相关回归合计 125 项通过；全量 10,396 项，91 failures、219 errors、63 skipped。相对基线仅新增约定的 5 项 ps 沙箱失败，其他新增失败为 0；readiness 偶发项本次通过。详见 `baseline-comparison.json`。最终代码与 `code-hashes.json` 一致。
- 先红：`red.txt`；实现前缺少 processing 服务导致测试导入失败。
- 专项：`focused-final.txt`；相关回归：`targeted-final.txt`（125 项全通过，包含专项 14 项）；全量：`full-final.txt`；基线差集：`baseline-comparison.json`。
- 样例 3 回放：119 页、5981 内容单元（5730 blocks、102 tables、131 image_regions、18 unrecognized_regions），55 较可靠、58 需核对、6 低可信度。`replay-summary.json`。持久化行数、完整块文本和原始内容逐项一致的断言见 `backend/tests/unit/test_patient_record_processing.py:52`。
- PostgreSQL 测试仅连接 `pharmacy_review_prp_test`，隔离 schema；OCR 使用历史回放，网络调用被测试边界拦截。没有连接应用库或 prp_dev，没有真实 OCR、Redis worker 部署或浏览器验收。
- 未核实真实服务耗时、跨进程真实 OCR 中断、院内部署质量和机器断电恢复。本轮租约/事务使用真实测试 PG；子进程取消使用 mock；不能冒充真实 worker 故障演练。
- 既有 M1 上传且 parse_run_id 为空的历史记录没有自动补解析；本轮只在新上传事务建立清单。前端、文书切分、第三层、搜索和版本合并不在范围；未提交、推送、切换分支。


## 复现命令

```bash
export TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test
export PYTHONPYCACHEPREFIX=/tmp/pycache-prp
export PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest tests.unit.test_patient_record_processing -v
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_*.py' -v
python3 tasks/patient-record-platform/evidence/m2b/compare-baseline.py
```

`full.txt` 是修复依赖清单登记前的首次全量，最终结论以 `full-final.txt` 为准。`focused-final.txt` 是补充逐项内容对照断言前的专项记录；最终专项的 14 项同样在 `targeted-final.txt` 和 `full-final.txt` 中全部通过。测试文件本身包含 PostgreSQL schema 清理，不操作应用库。

结论：**READY（M2-B 离线工程验收）**。真实 OCR / worker 部署及内容质量验收未执行。

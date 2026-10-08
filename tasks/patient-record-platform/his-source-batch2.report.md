# 院内病案表接入：第 2 批交付报告

**READY：本批查阅、目录、原件、全文搜索及两项界面修复已完成，指定验收全部退出 0，测试资源已清理。** 全量脚本保留仓库原有 81 项可选/退休场景跳过；默认平台验收零跳过。未部署，不代表批 3–4 或临床验收完成。

## 冻结目标与边界

目标：在现有病历中心查阅已冻结的院内快照、全文搜索、按文书/明细回放原文及原始 JSON；仅在转录、目录与材料校验完成后成为可读版本。快照问答、技能、事实整理、用药映射、向量索引、刷新和医院接口均不在本批开放。

工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-hisb2`，分支 `feat/his-source-batch2`，实施基线 `cbe9fddd4`（含第 1 批 #793 与 #794）。核对时本地 `origin/main` 已推进至 `76ac78166`，比 HEAD 多 2 个提交；没有 fetch、rebase 或合并这些后续变动。原有未跟踪 `.codex-out/` 保留；无 commit/push。

依据为本批计划第 3、7、9、11 节及批 1 报告的“合并时调整”。最初因果链：批 1 已有不可变 JSON 原件、转录单元与 manifest；目录/搜索/阅读界面仍按 PDF 页工作，并且快照固定不可读。直接开放通用 readable 标志不能证明目录和材料完整，也不能据此开放模型入口。因此只补确定性目录、校验后的阅读/扫描和来源分支。

## 实现与验收合同

| 改动 | 最终行为与必要性 |
| --- | --- |
| `patient_record_snapshots.py` | 新转录按来源类别、稳定源序生成阅读顺序，仍保留原 `source_order`；每条源明细在 manifest 和目录中恰有一个去向。长文保留全部 Unicode 码点和换行，不改原文。 |
| 确定性目录 | 本机只读核对到 `ADMISSION_RECORD/CASE_COVER/COURSE_RECORD/LONGTERM_ORDER/TEMPORARY_ORDER`，分别映射入院记录/病案首页/日常病程记录/长期医嘱单/临时医嘱单。入院/医嘱明确为类别目录；每条病程独立成文书，同日不合并。未知及未确认代码保持“未识别”，保留源编码。类别节点不借另一行的日期；空正文仍有明细入口。 |
| `load_snapshot/snapshot_directory/snapshot_readiness` | 绑定精确 version/parse/file/hash，核对原件、规范载荷、manifest、每个数据库单元的正文/顺序/元数据/定位和目录 artifact/result。缺单元、坏 hash、跨版或错误文书定位拒绝读取；不能只看数量或 success 状态认定完整。 |
| 目录发布与 worker | 单元、目录、完成状态及可读指针在同一事务中发布，最后再次核对租约；目录构建期间租约过期，整笔数据库写入回滚。复用既有结构表及 worker，无新 DDL/服务。已有批 1 成功快照由既有目录 dispatcher 补齐；原单元、manifest、原件和 parse_run 不重写。旧类别的非连续段保持各自连续目录位置。 |
| `structure.py/structure_storage.py` | PDF 保持正页、页范围、角色与连续覆盖规则；快照以单元序和完整明细覆盖为真源，页范围为空。快照不进入边界/类型模型。读取文书仍核对精确不可变结构 artifact。 |
| API/access/reading | 新增精确版本的 `snapshot/details/{detail_id}` 和 `units/{unit_id}/content`；现有目录/文书接口增加来源分支。按原有 owner/admin ACL，私有缓存头、身份确认和作废历史阅读规则执行。规范编码的明细路径只作标识查找，不能用作存储路径。 |
| 搜索 | 扫描全部被冻结明细正文，覆盖第一、中间、末尾及后续结果分页；完整明细搜索避免分段边界漏词。命中保留完整明细码点区间和全部实际相交单元定位。目录未就绪为 partial，未转录为 not_ready，空源为 empty，完整扫描无命中才显示无匹配；坏材料 HTTP 409。导航不生成可引用 source_ref。 |
| `versions/processing` | 只有非空单元、完整目录且全部材料校验通过才进入可读选择；空病案保留原件、不成为默认可读版本。目录完成不生成事实/索引待办。 |
| 前端类型与位置工具 | PDF 和快照文书/搜索位置为判别联合类型；快照使用独立文本单元类型。共享位置标签、精确版本跳转和码点高亮，页面编号留在 PDF 分支。 |
| `RecordSnapshotReader/Workspace/Directory/Search/DetailPage` | 快照默认原文，按文书→明细导航，可切换冻结 raw JSON、下载该版本原件。命中高亮按 Unicode 码点计算；无页图、页筛选、裁剪、旋转和 PDF 回退。PDF 原阅读组件继续独立挂载。过期明细地址不会跳到首条/最新版；换版清除旧明细区间。 |
| 两项本机问题 | 读入页、进度、版本面板和来源列表统一 `Asia/Shanghai` 友好读取时间。零明细显示“这个病案没有明细内容，暂不能查阅；院内数据补齐后可再次读入”，无 0/0 等待提示；来源列表保留读入按钮，进度停止等待轮询。 |

`RecordReader/RecordTranscript/RecordTableViewer` 的 PDF 生产实现没有修改：在 Workspace 来源分支之前选择快照组件，因而不会挂载其 PDF hooks。Reader/Transcript/Workspace/DetailPage 的 DOM 回归已扩展；新增 SnapshotReader/Search DOM 模块已加入现有 `test:patient-records` 脚本。

## 计划外改动

1. `patient_record_chat.py:bind`、`patient_record_run_context.py:authorized_version` 各增加快照来源的短路拒绝，保留既有 `PATIENT_RECORD_NOT_READABLE` 错误合同。原因是本批开始让快照“可查阅”，但批 2 明确不开放问答/技能；拒绝必须独立于是否存在 PDF 页，不能把可读资格误当模型运行资格。真实 PG 测试要求在查询任何 PDF 页之前拒绝两条入口。这是关闭本批边界，没有接入新的运行能力。
2. 批 1 合同测试把目录 scheduler 的整段拒绝改为等待已校验快照输入，同时保留 PDF/model 禁止调用和事实 scheduler 拒绝；目录正例由真实 PG 测试覆盖。批 1 导入测试中，已转录快照的不可读/default=null 断言改为批 2 的可查阅/default=该版；尚未转录的搜索从来源不支持改为明确 not_ready。原件、幂等/复用、权限、租约及 PDF 拒绝断言保留。不是跳过旧测试或放宽完整性门槛。

跨分段全文搜索、既有快照补目录和最终租约检查属于计划内“全文搜/原件冻结/后台恢复/原子发布”的必要实现；没有引入批 3–4 的 receipt、字段事实、药物对象、模型或索引。

## 只读源核对

业务库仅使用 `REPEATABLE READ READ ONLY` 事务查询两表，输出列名、类型、代码分布及匿名数量；没有患者姓名、病案号、住院号、源 ID 或正文输出。源表为 8 个主表/200 条明细；3 个非空病案分别 173、4、23 条，另 5 个空病案。已在内存中对全部 200 条构建单元、manifest、目录并逐字回拼，全部相等且每条目录归属唯一；单元总数 200。只输出匿名槽位/数量，未保存源行或复制进仓库。

这是只读确定性复算，不是向业务库读入、不是真实浏览器或临床验收；没有建立平台真实样例版本，也没有运行模型。源表无本机 `embedding` 列；本批没有改变表结构或安装 vector。

## 测试环境、命令与结果

后端解释器：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python`。主测试库 `hisb2_20261009_01_test`；冻结 PDF 基线使用独立 `hisb2_pdf_base_20261009_test`。测试 bootstrap 强制 mock、独立临时 storage/Redis，并禁止非 loopback 及运行中 6379/6333。没有写 `pharmacy_review`、重启服务、真实模型/OCR、SSH、禁用模型、commit/push。

```bash
export TEST_PG_DSN='postgresql://postgres:postgres@127.0.0.1:5432/hisb2_20261009_01_test'
export PYTHON_BIN='/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python'
export FRONTEND_TEST_NODE_MODULES='/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules'
export PYTHONPATH="$PWD/backend:$PWD"
export YXDP2_TEST_MODE=1 LLM_MOCK_MODE=true MODEL_REGISTRY_ENABLED=false
export PYTHONPYCACHEPREFIX=/tmp/hisb2-pycache
export PRP_REAL_EVIDENCE_DIR=/tmp/hisb2-private-replay
export PRP_REPO_FIXTURES_DIR=/Users/ryan/.yxdp2/prp-phase3-gold/snapshots/v4

# 批 2 指定模块；三个旧 PDF 模块需下面的私有配置
"$PYTHON_BIN" -m unittest tests.unit.test_his_snapshot_reading tests.unit.test_his_snapshot_reading_pg \
 tests.unit.test_patient_record_processing tests.unit.test_patient_record_reading \
 tests.unit.test_patient_record_structure_storage tests.unit.test_patient_record_search_table -v

# 默认平台验收：明确移除私有回放环境变量，要求零跳过
 env -u PRP_REAL_EVIDENCE_DIR -u PRP_REPO_FIXTURES_DIR bash scripts/acceptance/run_platform_acceptance.sh
bash scripts/test-all.sh
cd frontend
npm run test:patient-records
node node_modules/typescript/bin/tsc --noEmit --incremental false
```

私有回放按批 1 合并调整单独执行，不加入默认组：

```bash
PRP_REAL_EVIDENCE_DIR=/tmp/hisb2-private-replay \
PRP_REPO_FIXTURES_DIR=/Users/ryan/.yxdp2/prp-phase3-gold/snapshots/v4 \
 "$PYTHON_BIN" -m unittest tests.unit.test_patient_record_pages tests.unit.test_patient_record_processing \
 tests.unit.test_patient_record_reading tests.unit.test_patient_record_structure \
 tests.unit.test_patient_record_search_table tests.unit.test_patient_record_medication_projection -v
```

私有入口只包含原归档软链：3 份原 PDF 的 SHA256 与既有 `m2a-real` 捕获一致；OCR/空白页/药物快照使用原捕获，不造替代病历、不重写私有文件。冻结基线从实施前 HEAD 的 Git 对象导出到 `/tmp`，执行同一六模块命令，不更换当前分支。初次临时导出缺少 scoring 脚本而加载失败，补齐同 HEAD 的该脚本后重跑；失败运行不计通过。

| 检查 | 实跑结果 | 证据 |
| --- | --- | --- |
| 实施前 API/身份/结构/批 1 基线 | 66 项，零失败/错误/跳过 | `/tmp/hisb2-baseline.log` |
| 冻结 HEAD 的六模块私有 PDF 基线 | 133 项，零失败/错误/跳过；97.117s | `/tmp/hisb2-pdf-frozen-base-final.log` |
| 批 2 指定六模块 | 52 项，零失败/错误/跳过；53.354s | `/tmp/hisb2-final-modules.log` |
| 改动后六模块私有 PDF 回放 | 133 项，零失败/错误/跳过；95.217s | `/tmp/hisb2-final-pdf.log` |
| 默认平台离线验收 | 1348 项，零失败/错误/跳过；254.716s；未设置私有回放变量，新组仅登记两个不依赖私有资料的 Python 模块 | `/tmp/hisb2-final-platform.log` |
| `scripts/test-all.sh` | unittest 13758 项，失败/错误 0，skipped=81，实际通过 13677；879.145s。随后 HMAC pytest 3 passed（0.12s）；脚本到达 All test suites complete，退出 0 | `/tmp/hisb2-final-all.log` |
| `npm run test:patient-records` | TAP 70 项，pass=70，fail/skip/cancel/todo=0；另有 Chat/Picker/S4 自执行及 7 项 authoring DOM 合同通过 | `/tmp/hisb2-frontend-final.log` |
| tsc | 退出 0，无类型错误 | `/tmp/hisb2-tsc-final.log` |
| 批 1 scheduler 合同修订复核 | 14 项，零失败/错误/跳过；0.119s | `/tmp/hisb2-contract-final.log` |
| `git diff --check` 与改动文件 hash 复核 | 无空白错误；冻结的 38 个代码/测试文件无漂移 | `/tmp/hisb2-change-hashes.json` |
| 全 8 病案只读内存复算 | 200/200 明细回放相等，5 个空病案，无源行落盘 | `/tmp/hisb2-source-check.log` |

新增后端用例覆盖：200 条完整且唯一归属、同日独立病程、未知/空正文、Unicode 长段、跨分段命中、后续分页、原件/目录/正文损坏与漏单元、跨版本文书和代次、owner/admin/其他用户/chat_first、作废历史、空源与空词、readable 发布、最终过期租约回滚、批 1 旧单元顺序不变、问答与技能拒绝。全套只用合成 PG 夹具；结构模型被调用即失败，原 PDF 仅捕获回放。

默认验收首次完整执行为 1348 项、失败 1、错误 0、跳过 0；失败是上述批 1 目录 scheduler 的旧断言。修正后重跑的结果如下表为准。

本轮定位中失败均未计为通过：批 1 旧断言与当前批次资格不同；等长篡改用例原先被 PG 长度约束先拒绝，改为等长字符串后验证 hash 防线；补目录 dispatcher 测试最初未注入该用例隔离 schema 的连接，改为复用原 fixture connection，保留单元逐行相等断言；两处旧 ISO 时间断言更新为北京时间；过期地址 DOM 用例改为核对所有 alert，仍要求零明细请求。没有新增 skip 或降低生产完整性合同。

## 清理与最终结论

清理实测：两个测试库的连接数分别为 **0**，未强制终止连接；仅 DROP 本轮两库后，`pg_database` 查询均为不存在。三条依赖软链逐条核对指向用户指定主仓目标后删除，复核路径均不存在。临时私有回放链接、冻结 HEAD 副本及读取/编辑辅助脚本已清理；原 `~/.yxdp2` 档案和 `.codex-out/` 保留。证据：`/tmp/hisb2-cleanup.log`。

最后四个后端阶段的隔离记录均只有 `hisb2_20261009_01_test`，非本地或业务 Redis/Qdrant 端口拦截日志均 **0** 条；冻结 PDF 基线单独使用另一指定测试库。隔离日志位于 `/tmp/hisb2-isolation-final-{modules,pdf,platform,all}/`。所有源核对只读事务均回滚结束，没有业务库写入。失败 DOM 日志已只留诊断摘要，最终日志/报告核对无本机来源表身份值。

全量 81 项既有跳过分类如下；本轮没有新增 skip、删除测试或让失败变成 skip：

| 门禁 | 数量 |
| --- | --- |
| 未开启额外 PG 集成、专用 DSN 或其它 DB opt-in | 61 |
| 已退休的旧 Python Default Agent/direct Skill 合同 | 12 |
| 其它私有 sanity/外部捕获/冻结 L7/历史材料未提供 | 4 |
| Node review projector 未指定编译结果 | 1 |
| 当前环境不提供实际跨进程 ps lstart metadata | 2 |
| 未开启真实 Docker sandbox smoke、daemon/image 未满足 | 1 |
| 合计 | 81 |

本批完成条件已满足。真实浏览器联调与部署未执行；前端证据是模拟 API 的 DOM 与 tsc，旧 PDF 是原件及捕获的离线回放。没有扩大到事实/药物映射、模型问答、技能运行或索引。

Now：本批查阅、目录、原件、搜索及两项界面修复。Later：计划批 3–4 和运行前刷新。Not needed：新 DDL、连接器、模型/索引任务、新服务、部署及 Git 发布。

# 院内病案表接入第 4 批报告

状态：BLOCKED（代码和离线闭环已完成；缺少已发布病历逐项检查 skill 的接线证据，不能按用户指定资产条件放行）。

## 范围与因果链

工作区为 `yxdp2-wt-hisb4`，分支 `feat/his-source-batch4`。开始及复核时 HEAD / 本地 origin/main 均为 `5391fe59c5c107787ac620be1bef5b37b5be53dc`，已含前三批；未 fetch、commit/push。初始未跟踪 `.codex-out/` 保留。

先读 AGENTS.md 的 Decision and Execution Standard、两份优先规范、计划第 3.4 / 7（批 4）/ 9 / 11 节和前三批报告。目标是将既有问答、原文实际交付及检查合同接到已冻结快照，补五项指定体验问题；完成条件是长文无损、合法实际交付可引用、非法身份/区间/未交付拒绝、旧版不漂移、PDF 回归及指定测试通过。不增加数据库 DDL、服务、模型政策、skill 包或大规模评测。

观察到的阻断链：快照原文已有无页单元和完整目录 → chat/run 明确拒绝快照并以 PDF 页判断可读 → 普通/slim/绑定原文工具遍历物理页或过滤空页 → Source QA 用物理页构片/邻接 → 材料与固定对象匹配漏掉无页位置 → 报告/聊天把空页位置渲染成页号。改动分别闭合这些已存在的调用点，未把来源接入扩为新的运行轨。

## 实现

| 环节 | 当前行为与边界 |
| --- | --- |
| 固定输入 | HIS 用原件 hash、manifest hash、精确 version/parse、冻结目录及事实 generation；同时冻结安全的读取/截至解释、manifest_ref 和明细分母。每次工具/发布重新查当前 actor、权限、版本状态及原件身份，不追随新版/current。PDF 原 page_manifest 与 `pr-sourceqa-v4:` 算法不变。 |
| 读原文 | 普通及 slim 工具、BoundRecordReader 支持 unit/文书及区间续读。快照拒绝页参数与表格表示，不造页号、PNG、bbox；原文逐码点保留。目录/分类/搜索仅导航。原有数量/字节/输入预算保持，slim 包采用小窗口并继续返回有效续读键；绑定 reader 的 cursor 仍属本实例/run。 |
| 引用 | 新 `patient_record_runtime_source.py` 共用不可变原件核验、定位等值校验、服务器回放链接和子区间映射。直接窗口必须逐字等于对应单元；Source QA 内部 chunk 用 `locators[]` 的原单元区间和 `chunk_start/end` 重建，插入换行不成为原件区间。一个引用可映射多个明细，窄引用只打开相交原件区间。来源/定位/hash/链接伪造拒绝。 |
| 实际交付 | prepare、returned 与实际模型输入仍分开；沿既有 DocumentDelivery / HostReceiptRegistry 的 sent_ranges 验证。阅读凭据的 returned 资格与实际发送窗口证明两件事；通用运行的报告/逐项检查仍核对模型实际可见的窗口和角色，未降低引用底线。 |
| 两条问答 | 默认 six_step 的概览、文书补读与位置文字支持无页单元；可选 Source QA 用独立 `pr-sourceqa-his-v1:` projection，原文读取/邻接按同文书单元顺序。两者都有预设模型输出的离线发布证据，结果带静态快照和业务截至解释。没有切换默认引擎。 |
| 索引 | readable_only 的人工/自动入口在任何外部索引动作前拒绝；full 仍检查既有 embedding / Qdrant / rerank 端点授权，不使用医院 embedding。FTS 和向量计数均完整后才发布 ready 指针；部分写入无 ready，失败不冒充无命中。 |
| 材料/逐项 | 默认材料、追加原文、导航台账都保留 locator 并读取所选药物实际原文。对象来源键含版/代次/原件及 manifest hash/明细/单元/文书，不能以 `(None, unit)` 跨版匹配。分页后的对象分母不丢失，每对象有结果或明确缺口；缺规范时仍降级需人工，临床状态仍待药师审核。 |
| 回放界面 | Answer、Chat、两类报告共用位置工具，链接固定到历史版本和全部相交明细；Chat 先取服务器保存的历史 source receipt。PDF 页图/多物理单元、表格及补充资料分支保留。空/坏/未完成快照没有运行入口；可读快照沿现有选择已发布病历能力入口。 |
| 小型验收脚本 | `scripts/acceptance/his_source_acceptance.py --help` 说明私有选择文件形状；仅本机只读 GET 或读取明确提供的私有捕获，默认不创建运行、不调用模型。核对原件/raw、单元逐字及定位、确定性用药覆盖、明确给定的运行引用和 PDF hash/页面 PNG。输出仅匿名槽位、数量/hash及闭集错误码。捕获文件核对不能代替 live ACL 或真实临床验收。 |

## 五项体验修复

1. 类别明细用可滚动连续按钮列表，显示药名/剂量或首行短标题及日期，保留跳转和高亮。短标题只在核验后的目录展示层追加，不改历史目录 artifact。
2. 搜索显示所属文书、明细序号/短标题/日期及段落；位置跳转仍是精确版本明细和码点区间。
3. 去掉 reader/facts 重复的关闭提示；状态卡按是否可读显示当前资格。
4. 列表无明细显示 `0（无明细）`；长说明留在读入后页面。
5. HIS 确认页显示“读入与确认”“院内病案原件”“作废这次读入”等；PDF 上传措辞与行为保留。

## 计划外改动

| 改动 | 为何本批必须改、接受指标、延期后果 |
| --- | --- |
| 共用 `patient_record_runtime_source.py` | 两套问答及运行/报告都需从同一不可变原件验证定位与回放，不各自信任 payload。影响伪定位拒绝和多明细回放；延期无法安全发出 HIS 原文引用。 |
| `patient_record_slim_tools.py` | 当前技能目录真实 executor 使用 slim 路径，仅改普通工具不会送入无页原文。支持快照文书/单元、保持原预算与无损续读；额外导航字段仅 HIS，避免撑大旧 PDF 概况。 |
| `tool_runtime/bound_document_input.py` 两处预取筛选 | 当前默认和逐对象输入还以 `page_no` 过滤原文，会漏全部 HIS 原件。只增加类型明确的快照单元资格，仍按原预算预取并由原实际发送观察器登记。 |
| `PatientRecordResultCard.tsx` | Chat 的显式搜索/原文工具卡也含页号及空页错误提示；仅改答案卡仍会误显示“第 0 页”。共用位置文字并保留 PDF 按页分组。 |
| 前两批两处旧测试断言 | 旧测试在转录成功后仍断言快照不可绑定，属于前批的能力阶段限制。改为未完成拒绝、完成可绑定，同时保留 source_channel 伪造拒绝。 |
| 默认组剔除私有用例、加入既有 `test_patient_record_output_budget` | 旧默认组的 identity / identity_fixb / inline_images 混有 7 项私有文件测试；改登记其中不读私有资料的类/方法，私有项单独执行，合成覆盖保留。全量首轮观察到 PDF 概况误携 unit_ids，引发分页回归；此离线模块能直接防止重现，且不依赖私有病历。前端原有 Answer / Report.items / ReportSources 测试也加入实际命令，避免只写测试不执行。 |

## 已发布 skill 与能力查询

已读 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` / `SKILL_CAPABILITY_SOURCES.md`；用户本次已明确批准计划批 4 的现有 runtime 接线，未另设确认流程。现场 owner 是既有 `BoundDocumentInput`、`BoundRecordReader`、`DocumentDelivery`、`check_items_contract.declaration`、`TableRowAccumulator` 和 `common_result_exit_service`；本批只扩来源读取/定位，不创建或改造 skill/package/template/规范规则。

只读库存查询采用 REPEATABLE READ READ ONLY，结束 rollback。2312 个版本标为已发布，但病历 `bound_document_items_v1` / `bound_document_items_per_object_v1` / `skill_loop_v1` / `bound_document_v1` 各一个版本均 `is_published=0`。唯一已发布 `check_items/v1` 的对象集合是 `table_objects`、合同为 `table_review_report`，不能擅自接作病历药物检查。按入口真实筛选条件另查 `input_schema.fields[].type=encounter`：共 20 个版本，其中 1 个已发布，合同为 `patient_record_report`；已发布病历 `check_items/v1` 为 0。这区分“有已发布病历能力”与“有已发布病历逐项检查能力”。合成离线测试复用当前病历合同；它不等于“用已发布的现有病历 skill”完成接线验收。已向用户请求正确已发布版本或私有冻结快照；未发布草稿、未改造表格 skill、未将这个缺口藏为已完成。

## 本机样例只读复算

两源表在单个 REPEATABLE READ READ ONLY 事务内查询，rollback；只在内存复算，没有复制源行进测试库或写业务库。匿名槽位不含源键/病案号/姓名/正文。

| 匿名槽位 | 明细 / 单元 | 基础药物 / 每日药物 | Source QA 片段 | 原文码点回放 |
| --- | --- | --- | --- | --- |
| 1 | 173 / 173 | 70 / 37 | 19 | 18560 |
| 4 | 4 / 4 | 0 / 0 | 2 | 319 |
| 7 | 23 / 23 | 0 / 0 | 2 | 1994 |
| 其余 5 个空槽位 | 0 / 0 | 0 / 0 | 0 | 0 |

8 主表、200 明细全部核对；各明细正文与重建单元逐字相等，Source QA 所有原单元区间合计码点数相等，静默丢弃 0。每日资料不新增基础药物对象；unknown/缺资料规则不改。这是确定性只读复算，不是在业务库创建版本/事实/索引，不证明整住院完整或临床准确率。证据 `/tmp/hisb4-source-check.log`。

## 执行证据

| 命令 / 范围 | 实际结果 | 日志 |
| --- | --- | --- |
| 计划批 4 的 11 模块 | 192 项，失败/错误/跳过 0；28.646s | `/tmp/hisb4-final-batch4.log` |
| 输出预算 + 两个新闭环模块 | 43 项，失败/错误/跳过 0；5.538s | `/tmp/hisb4-budget-final.log` |
| 默认平台最终组 | 1417 项，失败/错误/跳过 0；258.976s；清除私有环境变量执行，退出 0 | `/tmp/hisb4-final-platform4.log` |
| `bash scripts/test-all.sh` | 退出 0；13753 项，失败/错误 0，原有 opt-in 跳过 114；723.426s；HMAC proxy 3 项通过 | `/tmp/hisb4-final-all3.log` |
| `npm run test:patient-records` | 27 个登记脚本完成；17 个 Node test 文件汇报 71 项，零失败/跳过；另 10 个直接断言脚本退出 0 | `/tmp/hisb4-final-frontend3.log` |
| `npx --no-install tsc --noEmit` | 退出 0 | `/tmp/hisb4-tsc-final2.log` |
| 六模块私有 PDF 回放（当前） | 133 项，失败/错误/跳过 0；127.255s | `/tmp/hisb4-final-pdf4.log` |
| 同六模块冻结 HEAD 基线 | 133 项，失败/错误/跳过 0；126.905s | `/tmp/hisb4-base-pdf4.log` |
| 默认组移出的 7 项私有 PDF/身份回放（当前 / 冻结 HEAD） | 两份代码各 7 项，失败/错误/跳过 0；1.668s / 1.702s | `/tmp/hisb4-private-extra-{final,base}.log` |
| 电子 PDF 真实页图/API分支 | 匿名样本 1，第 28 页，两份代码渲染 PNG hash 相同；原文件 49 页；验收脚本退出 0 | `/tmp/hisb4-{base,final}-png.log`；`/tmp/hisb4-acceptance-pdf2.log` |
| `git diff --check` | 无空白错误；55 个代码/测试文件相对最终测试冻结 hash 无非预期漂移（仅默认 manifest 的私有筛选调整，已单独重跑） | `/tmp/hisb4-change-hashes.json` |

全量脚本原有 114 项 opt-in 跳过包括模型/集成开关及未提供的可选私有资料；不把它们计为已验证。用户指定的默认平台验收另外执行，已零跳过通过；其中新闭环模块不依赖仓库外资料。

电子 PDF 第 28 页 PNG SHA256 为 `9772a550c40c0957fc31014b36ee25f7b7d3324abfc4eb1de2640fe2a0ed0bd3`。冻结基线从 HEAD 导出到 `/tmp`，未切换当前分支；基线回放在开发后执行，但确为未改代码，未把开发时同时运行的初轮平台称为冻结基线。

六模块私有回放沿前三批命令，使用原 emr-probe / m2a-real / p2-sourceqa-degrade 捕获及按原文件 hash 匹配的三份 PDF，不制造替代正文。捕获中存在 sample 3 的局部 retry 包，初次辅助软链错误地用了局部文件；最终改按完整包的独立 hash 与 119 页原件核对。错误软链阶段的失败及用例不足不计通过；没有改生产解析或放宽断言来过关。历史录制回放不等于新 OCR/模型准确率验证。

复现命令（依赖软链清理后请显式提供已有解释器；私有回放软链重新按 hash 建立）：

```bash
export TEST_PG_DSN='postgresql://postgres:postgres@127.0.0.1:5432/hisb4_replay_test'
export PYTHON_BIN='/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python'
export PYTHONPATH="$PWD/backend:$PWD" PYTHONPYCACHEPREFIX=/tmp/hisb4-pycache
export FRONTEND_TEST_NODE_MODULES='/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules'

"$PYTHON_BIN" -m unittest tests.unit.test_his_snapshot_runtime tests.unit.test_his_snapshot_runtime_pg \
 tests.unit.test_bound_record_reader tests.unit.test_bound_document_delivery \
 tests.unit.test_check_items_basis_identity tests.unit.test_check_items_contract \
 tests.unit.test_patient_record_result_contract tests.unit.test_patient_record_historical_report \
 tests.unit.test_patient_record_sourceqa_isolation tests.unit.test_patient_record_sourceqa_auto_index \
 tests.unit.test_record_skill_input -v

env -u PRP_REAL_EVIDENCE_DIR -u PRP_REPO_FIXTURES_DIR bash scripts/acceptance/run_platform_acceptance.sh
bash scripts/test-all.sh
# 在 frontend 目录执行 npm run test:patient-records 和 npx --no-install tsc --noEmit。

export PRP_REAL_EVIDENCE_DIR=/tmp/hisb4-private-replay
export PRP_REPO_FIXTURES_DIR=/Users/ryan/.yxdp2/prp-phase3-gold/snapshots/v4
"$PYTHON_BIN" -m unittest tests.unit.test_patient_record_pages tests.unit.test_patient_record_processing \
 tests.unit.test_patient_record_reading tests.unit.test_patient_record_structure \
 tests.unit.test_patient_record_search_table tests.unit.test_patient_record_medication_projection -v
# 单独私有组（7 项）；仍需原有受控原件/捕获，不应进入默认 manifest。
"$PYTHON_BIN" -m unittest \
 tests.unit.test_patient_record_identity.ExtractionTests.test_actual_sample_homepages \
 tests.unit.test_patient_record_identity_fixb.ElectronicIdentityTests.test_real_sample_runtime \
 tests.unit.test_patient_record_inline_images.RealPage \
 tests.unit.test_patient_record_inline_images.BackfillAndProjection.test_backfill_idempotent_and_m4_byte_identical \
 tests.unit.test_patient_record_inline_images.BackfillAndProjection.test_real_page_read_adapter_and_changed_annotation_identity -v
```

私有数据回放的实际执行用了等价 unittest loader 和不打印异常原文的结果器，避免失败断言泄露病历正文/私有路径；保留用例名、数量、结果。两个新增模块只用合成数据及真实隔离 PG，不依赖这些仓库外私有资料。另 7 项私有用例为 identity 的 actual_sample_homepages、identity_fixb 的 real_sample_runtime、inline_images 的 RealPage 三项和两项真实补算/适配；保留原私有依赖、原断言，分别在当前和冻结 HEAD 回放。默认选择中不含这些私有用例。

## 隔离、清理与未做事项

测试 bootstrap 强制 mock、隔离 storage / Redis、只允许 loopback 和 *_test 库，禁止应用 6379 / 6333 与真实外部连接。真实 PG 约束/事务用测试库验证；模型、embedding、Qdrant、rerank 出站用替身。7 个本批独立测试库已在连接数为 0 后 DROP，未强制断连，复核剩余 0。清理 `backend/.venv`、`frontend/node_modules`、`agent-runtime/node_modules` 三个本批软链，剩余 0；主仓依赖未删除。私有路径映射、回放软链、只读 skill 捕获、冻结基线导出及测试隔离目录已删除，保留安全计数日志和 hash 清单。证据 `/tmp/hisb4-cleanup-db.log`、`/tmp/hisb4-cleanup-files.log`。

检索旧测试时，一次工具输出显示了旧代码硬编码的私有样本路径/编号；已显示的工具输出无法撤回。后续改为仅输出用例名、计数和闭集错误码；这些身份内容不写入本报告或新增文件。

未写 `pharmacy_review`，未重启服务、SSH、调用真实模型、commit/push。未选取或路由任何禁用模型，未使用禁用工具。未刷新旧运行输入，未实现“超过 10 分钟重新读入”，未创建/改造/发布 skill，未放宽规范依据与临床底线。

Now：指定代码、离线引用/交付合同、五项体验修复、默认零跳过验收和全量测试已完成；仍需用户给出已有已发布病历逐项检查版本/私有冻结快照，才能完成指定资产的离线接线验收。
Later：经用户独立授权的真实模型问答/skill、full 样例索引联调及临床审核。
Not needed：新基础设施/模型策略/医院 embedding/新 skill 包/实时连接器或运行前刷新。

验收结论：BLOCKED。唯一未完成的交付验收是复用用户指定的已有已发布病历逐项检查 skill；合成合同测试不能替代该资产证明。没有资产时不创建/改造/发布包以绕过约束。当前改动仅在本分支，未部署或启用业务运行。

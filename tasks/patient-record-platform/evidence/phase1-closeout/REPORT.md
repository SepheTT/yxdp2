# 阶段1收口：证据对照与补验脚本

**NOT READY。当前不能宣布阶段1整体通过。** 这次完成的是证据复核和脚本交付，不是补验执行。第三层内容按约定暂停；其余硬门槛还有全量证据缺口。

核对基线：`feat/patient-record-center-phase1`，`d89af5d07f1906879cdf7271e59a0a185bd6c265`。计划依据为 `tasks/patient-record-platform/phase1-plan.md` §1.5、§5.1。未启动服务、未绑定端口、未连接数据库、未运行浏览器/数据库测试、未读.env、未修改生产代码、未提交。原有 `frontend/tsconfig.json` 和两份 closeout 提示词/日志保留。执行期间外部更新了README、阶段2决策及阶段2提示词/日志，已复读相关差异：README确认收口进行中、部署准备暂缓；阶段2决策不改变本次阶段1门槛，均未改动。

统计按“整行是否达到验收线”计，不能把行内已完成部分计成整行通过：

| 对照表 | 已满足 | 部分满足 | 未满足/无证据 | 按约定暂停 | 未核实 |
|---|---:|---:|---:|---:|---:|
| §1.5，15项 | 0 | 14 | 0 | 1 | 0 |
| §5.1，8项 | 0 | 6 | 1 | 1 | 0 |
| 合计，23项 | 0 | 20 | 1 | 2 | 0 |

“0项已满足”不等于M1–M5没有成果，而是最终验收线要求全量或组合场景，现有材料尚不能证明整行。两张表的“暂停”指同一项第三层内容，不是两个独立问题。未核实列为0，是因为下面每项所引用的文本/JSON/测试代码均实际打开；**截图未逐张查看，因此不拿截图本身作独立通过证据**。浏览器证据是已阅读的验收记录及保存的页面文本，作者为Claude，本轮不是重新操作浏览器。

下面 `evidence/`、`evaluation/` 均相对于 `tasks/patient-record-platform/`；`backend/`、`frontend/` 相对于仓库根目录。

## §1.5 证据对照

| 项目 | 判定 | 已核对的证据、类型及剩余缺口 | 补验 |
|---|---|---|---|
| 原件完整 | 部分满足 | **真实运行文件**：`evidence/m2a-real/s1.json`、`s2.json`、`s3.json`分别含原件哈希及49/17/119页。**浏览器记录**：`evidence/m1-browser/FINDINGS.md`“M1通过”“M2修复后复验”；仅证明选定页可开。缺上传文件与当前保存原件字节哈希全量比对、185页逐页打开。 | db-audit、content-audit |
| 页面完整 | 部分满足 | 本轮逐份读取上述JSON，页号集合分别完整49/17/119且无重复。s1状态28成功+20低可信度+1疑似空白；s2成功17；s3早期101成功+15低可信度+3失败。**后续浏览器保存文本** `evidence/m1-browser/m5-replay/after-s3.json` 的 `s3-v1-p1` 显示119/119成功。不能把早期响应当作当前数据库全量清单。缺当前保存行/原件物理页数核对。 | db-audit |
| 转录保存完整 | 部分满足 | **数据库单元测试代码** `backend/tests/unit/test_patient_record_processing.py::PatientRecordProcessingTests.test_long_record_resume_duplicate_and_complete_units` 逐项核对四类成员、文本、原始内容、响应哈希；**历史执行日志** `evidence/m2b/targeted-final.txt` 125项OK。使用历史OCR回放，非开发库全量真实响应核对。缺三样例当前制品和归一化前原始响应之间的全量对应。 | db-audit、RUNBOOK内容附件核对 |
| 识别准确性 | 部分满足 | **内容核对记录** `evaluation/M4-STATUS.md`“转录层的已知问题”、`evaluation/transcript-coverage.json`及协议说明有OCR整行丢失/手写风险；`report-m4.md`是事实评分，不能代替打印、手写、数值、单位的识别准确率。缺四类分子分母及关键错误提示核对。 | content-review |
| 文书边界 | 部分满足 | **离线回放** `evidence/m3.1-fix1/REPORT.md`“离线回放结果”及`evidence/m3.1-fix2/replay-summary.json`核对了护理连续、未知表单、空白页等。报告明确模型为确定性替身，不是原页金标准。缺固定范围按页内块计的精确率/召回率≥95%，及全部已知吞并案例原页复核。 | content-review |
| 文书类型 | 部分满足 | 同上，fix2摘要真实列出第20、22–23、25页“未识别”等独立范围。证明保留未知范围的回放行为，不证明已确认类型正确率≥95%。缺人工目录、正确数/已确认数及未识别比例。 | content-review |
| 文书覆盖 | 部分满足 | **离线回放JSON** `evidence/m3.1-fix2/replay-summary.json`：三份原始单元2963/800/5988，未覆盖0、重叠0、顺序true。已读README，确定这些是模型替身回放。缺当前真实发布目录与全部存储单元逐项对照。 | content-audit |
| 第三层 | 按约定暂停 | **内容评分/暂停记录** `evaluation/M4-STATUS.md`，r18仅算转录完整页：s1召回488/529=92.3%，字段1553/1576=98.5%；s2召回219/252=86.9%，字段433/469=92.3%；s3召回450/582=77.3%，字段1353/1465=92.4%。召回距95%差2.7/8.1/17.7个百分点；s2/s3字段距98%差5.7/5.6。s2另2页、s3另6页转录不全，召回77.8%/34.6%，按约定二期处理。不能写通过。 | 不启动补模型或修复；保留暂停 |
| 关键事实 | 部分满足 | **评分记录** `evaluation/report-m4.md` s1“已确认但错误的关键事实”：当前已判定范围无，但260条不一致仍未判定；该报告明确“未判定项仍可能发现错误”。`M4-STATUS.md`还列用户抽查和剩余逐条判定未完成。缺所有核对集关键字段“错误且无提示”为0的证据。M4暂停不自动豁免此安全门槛。 | content-review |
| 出处 | 部分满足 | **测试代码** `test_patient_record_facts_storage.py::test_multiple_sources_survive_storage_and_version_scoped_read`、`test_atomic_rollback_new_input_and_retained_old_generation`；**浏览器记录** FINDINGS“ M4真实运行”记录从事实回同版原页。缺全部已发布及历史事实有效来源、全部搜索命中关系、指定旧版本跳转全量核对。 | db-audit、content-audit、history；字段级来源门禁仍以专项单测补证 |
| 历史版本 | 部分满足 | **浏览器文本快照** `evidence/m1-browser/m5-replay/{before,after,after-s3}.json`，已打开原始内容：包含s3第1/20/60页、s2第1/10页、s1合并前后链接及体温搜索；旧版横幅变化符合预期。FINDINGS“M5重复上传与旧链接回放”。缺同一次操作前后的原件字节哈希、全部旧表格及事实出处回放。 | history，before/after之间必须记录实际上传/合并 |
| 权限 | 部分满足 | **浏览器记录** FINDINGS“M1通过/修复后复验”有B、viewer、chat_first页面拒绝；`m5-replay/admin-cross-merge.txt`原始响应为409 `ENCOUNTER_OWNER_CONFLICT`。**测试代码** `test_patient_record_api.py::test_reader_permissions_and_voided_old_links`、`test_patient_record_search_table.py::test_api_permissions_version_binding_and_crop_bounds`。缺五账号×全部读取入口及计数、历史/合并/作废组合的真实API矩阵。 | permissions |
| 作废与恢复 | 部分满足 | **浏览器记录** FINDINGS“M5”有单版本/整条作废恢复、默认版退回、默认列表隐藏；**测试代码** `test_patient_record_api.py::test_single_and_whole_encounter_lifecycle_with_revisions`、`test_patient_record_m5a.py::test_merged_whole_void_restore_preserves_progress_and_hash`。缺待确认及处理中的真实作废/恢复、任务结束仍作废、四场景前后ID/哈希/进度完整包。 | regression、db-audit、history；成功写路径只交Claude的人工步骤，不由权限脚本执行 |
| 长病历恢复 | 部分满足 | **真实运行/浏览器文本** after-s3记119/119；**回放单测** `test_long_record_resume_duplicate_and_complete_units`及`test_expired_lease_fences_old_writer_and_recovers`。`evidence/m2b/README.md`明确“没有真实worker故障演练”。缺半程杀进程、重启后成功页未重做、101–119完成的真实证据。 | worker-control、db-audit快照、RUNBOOK逐步SQL |
| 知识库保护 | 部分满足 | **历史单测日志** `evidence/m5a/reset-final-tests.log`15项OK；**测试代码** `test_document_rag_reset_service.py::DocumentRagResetManifestTests.test_patient_reference_overlap_blocks_untagged_reset_inventory`、`test_m4_and_merge_protection_registry_and_contamination`明确保护作废文件/病历来源。缺当前提交完整KB相关回归以及隔离环境上传/查阅/检索冒烟、病历负查询。 | regression、kb-smoke、前后db-audit |

## §5.1 执行方式对照

| 执行方式 | 判定 | 已核对证据及缺口 | 补验 |
|---|---|---|---|
| 自动测试 | 部分满足 | `evidence/m2b/targeted-final.txt`125项OK；`evidence/m5a/m5a-final-tests.log`13项OK；`reset-final-tests.log`15项OK。是不同阶段历史日志，不能拼成当前d89af5d07的一次全量通过。`m3.1-fix1/REPORT.md`还明确全量存在基线及无关波动。缺当前提交的相关模块统一结果。 | regression |
| 真实解析 | 部分满足 | m2a-real三份JSON及s3.log，后续after-s3显示119/119；尚无119页真实硬中断恢复、当前185页持久化完整比对。 | content-audit、db-audit、长病历步骤 |
| 数据库一致性 | 未满足/无证据 | 已读schema、API和单测，未发现可证明当前开发库全部版本/页/来源/合并/生命周期的统一只读结果。测试库断言不能当开发库实测。 | db-audit；输出违规行ID与未完成记录 |
| 浏览器 | 部分满足 | 已读FINDINGS M1–M5及m5-replay原文，证明主要交互做过。缺当前提交的组合复验、185页遍历、真实恢复和全账号矩阵；本轮未直接打开截图。 | content-audit、screens、permissions、history |
| 内容质量 | 按约定暂停 | `M4-STATUS.md`明确第三层暂停未通过；协议冻结108页，`report-m4.md`仍有未判定项和待抽查。暂停仅指第三层；文字识别/边界/类型/关键错误尚缺证据，不能一并宣布免验。 | content-review补非暂停项；M4保持暂停 |
| 故障验证 | 部分满足 | 已读processing测试中批次失败、租约、事务、取消及facts_storage发布回滚；**前端组件测试代码** `RecordWorkspace.dom.test.tsx`的`directory starts at its first block; search stays open across hits and separates empty from failure`含搜索失败断言。缺真实worker故障，以及故障UI证据统一记录。 | regression、search-failure、RUNBOOK五类故障 |
| 知识库回归 | 部分满足 | reset保护的历史单测日志及代码已核实，不等于上传/查看/表格/检索/权限/重新解析全套当前结果。 | regression、kb-smoke；浏览器范围限制见RUNBOOK |
| 屏幕及交互 | 部分满足 | FINDINGS“M2修复后复验”记录1366/1440对照；“M3”记录搜索面板及焦点修复，截图名仅作检索索引未另行目视确认。缺1920/390全页面截图、横向页面溢出、键盘/关闭后焦点返回结果。 | screens |

## 缺口是否阻塞收口

会阻塞阶段1按原验收线收口：

1. 原件、页面、转录目录及真实文书覆盖的全量证据；归一化之前原始响应是否漏项仍须Claude逐页附件核对，脚本只比较归一化制品与存储。
2. 五账号完整权限矩阵，以及所有已发布来源、历史链接、作废数据保留的检查。
3. 119页真实硬中断恢复。仅完成119页或单测模拟均不够。
4. 边界/类型≥95%的原页计分；识别四类统计；关键错误无提示为0；用户抽查。
5. 当前提交的相关自动回归、KB隔离冒烟、故障UI、四宽度/键盘验收。
6. M4尚未达标，因此**完整阶段1内容验收仍不能通过**。约定暂停允许先交付其他工程部分，不等于降低95%/98%门槛；是否以“工程收口、内容暂停”单独签收，应沿用用户约定，不由本报告宣布整体通过。

不阻塞本次脚本交付，也不扩大范围：

- 云端OCR整行漏字专项、手写识别优化、转录不全页按已约定二期处理；但发现已确认关键错误无提示时仍阻塞安全门槛。
- 院内部署耗时与识别质量、容器部署worker登记属于部署验收，不能拿本次云端证据替代。
- 合并不可撤销、跨人不合并、语义检索/问答保持原边界，不增加需求。
- 不为验收新建服务、不调整全局模型、不修生产代码。

## 脚本运行顺序和预期

完整命令、权限矩阵、故障步骤及每步SQL见 [scripts/RUNBOOK.md](scripts/RUNBOOK.md)。结果统一写 `results/`，不要把凭据或含患者原文的结果上传到公共位置。

| 顺序 | 文件 | 预期结果 |
|---|---|---|
| 1 | `scripts/db-audit.py` | 开发库只读；原件哈希、页清单、四类目录、事实关系、合并/事件链、作废保留检查；输出违规ID及inventory。待确认无就诊是合法状态，单列。 |
| 2 | `scripts/content-audit.mjs` | 三样例逐页API和UI渲染；原件哈希、目录覆盖、来源和搜索验证；生成真实裁剪/文书夹具。自动画布非空检查不代替Claude目视判断。 |
| 3 | `scripts/permissions.mjs` | 五账号每入口预期/实际比对，完整列表和总数核对；可成功写操作标“不执行”。 |
| 4 | `scripts/screens.mjs` | 1366/1440/1920/390的列表、上传、确认、四种详情、版本/合并/搜索/表格截图；无页面横向溢出、焦点返回。 |
| 5 | `scripts/search-failure.mjs` | 当前浏览器503注入明确失败，解除后恢复查询。 |
| 6 | `scripts/regression.sh` | 病历/KB模块在专用测试库执行，各自保留日志；不能对prp_dev跑单测。 |
| 7 | `scripts/worker-control.sh` + db-audit快照 | Claude控制专用识别worker；真实119页硬中断后已成功页次数/哈希/更新时间不变，最终119/119。 |
| 8 | `scripts/history.mjs before/after` | 固定旧版本原件/每页/文书/事实/搜索哈希一致；必须附两次间真实操作记录，不能空跑冒充。 |
| 9 | `scripts/kb-smoke.mjs` | 无患者信息PDF通过UI上传、预览、解析内容和真实检索；正查询非空，病历来源不在系统KB诊断结果中。其范围不替代个人目录/全局聊天检索。 |
| 10 | `scripts/content-review.py init/score` | 冻结108页原图核对表与分项计分，缺签名/附件/未判定不通过；不恢复M4模型评测。 |
| 共用 | `scripts/common.mjs` | 复用lib.mjs登录和浏览器会话API；不输出令牌/密码。 |

## 疑似产品缺陷及证据限制

没有将旧“已修复”条目重新当成当前缺陷。以下仅列本轮能定位的未决风险，不自行修复：

- **转录框存在却漏字可能不提示。** `backend/app/services/patient_record_coverage.py:191`：只要块有非空文字，就把整个框从未覆盖图中清除；前面的表格行数启发式也不能证明每个格子有字。`evaluation/M4-STATUS.md`末节记录s3第38/60/63/69页同类情况。需原页复核错误是否涉及无提示的已确认关键事实；若是则阻塞，否则按已约定二期。
- **历史文书链接受当前规则版本约束。** `backend/app/services/patient_record_structure_storage.py:241`：历史文书结构规则标记不同于当前规则时直接拒绝读取。它不直接证明本轮“新上传/合并”会破坏链接；但在处理规则升级后可能使保存过的文书链接不可回放。按当前范围记风险，不扩大为规则升级迁移任务。
- **来源检查仍有层次差别。** db-audit检查实际保存关系及摘录可追溯；表格摘录可能来自拼接格子，简单文本比较报出的“出处摘录需复核”须回到原表核对，不能自动认定产品错。字段门禁和事务回滚由专项测试提供不同证据。

静态核验：7个Node脚本（含共用模块）经 `node --check`、2个Python脚本经AST解析、2个Shell脚本经 `bash -n`，以及 `git diff --check` 均无报错。这只证明语法/空白检查，不证明运行结果；选择器、库内夹具和服务返回仍须Claude实跑核实。

最后结论：**NOT READY（阶段1整体）；证据报告和补验脚本已交付，实际补验结果待Claude执行。**

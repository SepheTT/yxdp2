<!-- 用法：Claude按顺序执行；预期证据写入../results，不改生产代码。本文包含人工步骤与SQL。 -->
# 执行说明

当前 Codex 只检查脚本语法，以下都未运行。所有命令从工作区根目录执行。不要 source dev-env.sh：它最后一行会执行动作。不要读取或打印 .env、密码、令牌。浏览器登录复用 lib.mjs 的既有账号文件。

```bash
S=tasks/patient-record-platform/evidence/phase1-closeout/scripts
R=tasks/patient-record-platform/evidence/phase1-closeout/results
PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
mkdir -p "$R"
"$PY" "$S/db-audit.py"
node "$S/content-audit.mjs"
node "$S/permissions.mjs"
node "$S/screens.mjs"
node "$S/search-failure.mjs"
bash "$S/regression.sh"
```

先准备五账号、A的有效已处理样例、A的作废版本、A的待确认上传、A的已合并旧链接、B的已确认记录。只读检查不会创建夹具；缺夹具明确失败，不能跳过算通过。若仍有历史未完成上传，db-audit 的 notes 逐个解释，不能把它们作为三样例完成证据。inventory 仅列页面全部成功的已确认样例供内容检查；目录尚未完成会阻断内容检查。

权限预期（对象均属于A，脚本循环每个入口，不仅此汇总）：

| 入口 | A | B | 管理员 | viewer | chat_first |
|---|---|---|---|---|---|
| 列表/总数，有效及作废 | 200，仅自己 | 200，仅自己 | 200，全体 | 200，仅自己 | 403 |
| 按A上传人筛选 | 200 | 403 | 200 | 403 | 403 |
| 详情、版本列表、原件、页图、页面、表格、裁剪、文书、搜索、分类、历史版本、作废内容 | 200 | 404 | 200 | 404 | 403 |
| 已合并旧ID指定旧版本读取 | 200，版本不变 | 404 | 200，版本不变 | 404 | 403 |
| 合并候选 | 200，仅同上传人有效记录 | 404 | 200，同上传人边界不放宽 | 404 | 403 |
| 已合并来源的候选 | 409 | 404 | 409 | 404 | 403 |
| 作废、恢复、确认身份、整条作废、合并 | 不执行 | 404 | 不执行 | 403 | 403 |
| 管理员跨上传人合并 | — | — | 409 | — | — |

表格没有独立表格API，通过 `/pages/{n}/content` 返回。整条恢复没有单独API，通过恢复各指定版本实现，不编造接口。viewer自己名下的旧上传读权限仍是200；本轮五账号夹具主要验证其他人的病历不得读取，其同人只读规则由既有单元测试补证。权限写请求用合法结构，422不能当权限通过。返回意外2xx立即保留证据、停止后续演练；不得自动恢复数据掩盖缺陷。

## 长病历硬中断

只用新上传的119页样例，不能对已完成版本假装中断。Claude通过页面上传样例3，保留新版本ID `VID`，不要重复使用同一上传请求。上传会启动识别；无需先确认身份。停止前确认没有其他人在此隔离环境上传。

```bash
VID='<刚上传的119页版本ID>'
"$PY" "$S/db-audit.py" --snapshot "$VID" "$R/resume-before.json"
```

每隔5秒用下列**只读**SQL查看，成功页约24–96且有未完成页时执行停止。若已经119/119，此次无效，必须另用新上传。SQL通过 `psql ... -v vid="$VID"` 执行，始终 READ ONLY：

```sql
BEGIN READ ONLY;
SELECT p.status,count(*) FROM document_parse_pages p JOIN encounter_versions v USING(parse_run_id)
WHERE v.version_id=:'vid' GROUP BY p.status;
SELECT p.page_no,p.status,p.attempts,p.artifact_sha256,p.raw_response_sha256,p.updated_at
FROM document_parse_pages p JOIN encounter_versions v USING(parse_run_id)
WHERE v.version_id=:'vid' ORDER BY p.page_no;
SELECT b.batch_id,b.status,b.pages_json,b.lease_until,b.deliveries
FROM patient_record_parse_batches b JOIN encounter_versions v USING(parse_run_id)
WHERE v.version_id=:'vid' ORDER BY b.batch_id;
ROLLBACK;
```

完整调用：

```bash
psql postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_dev -X -v ON_ERROR_STOP=1 -v vid="$VID"
```

1. 确认半程后再次保存 `resume-before.json`；执行 `bash "$S/worker-control.sh" stop`，立即保存 `--snapshot "$VID" "$R/resume-stopped.json"`。查看进程记录，worker和识别子进程均已退出。before中已成功页在stopped中不得变；停止瞬间新增完成页允许，记录而不倒退。
2. 重载详情，截图：已有进度保留、原件/已完成转录能看、未完成页不假装成功。此刻运行上面SQL，确认成功页和哈希仍存在。
3. `bash "$S/worker-control.sh" start`。只恢复 `PatientRecordWorkerSettings`，队列 `arq:patient_record_parse`。不要用 dev-env.sh start（会重复启动整套服务）。原租约最长960秒，等待回收；不要UPDATE lease或批次状态。
4. 每5秒执行状态SQL，最长等30分钟。到119/119后：

```bash
"$PY" "$S/db-audit.py" --snapshot "$VID" "$R/resume-after.json" --compare "$R/resume-before.json"
"$PY" "$S/db-audit.py" --snapshot "$VID" "$R/resume-after-stopped-baseline.json" --compare "$R/resume-stopped.json"
```

5. 两次比较都必须退出0；成功页尝试次数、制品哈希、原响应哈希、更新时间不变，最终1–119齐全，全部success/low_confidence/suspected_blank。待处理页允许再次尝试；不把中断时未提交的页算已完成。重点截图101和119页原件/转录。另记上传、识别、目录、分类耗时，不使用OCR调用耗时冒充端到端耗时。

## 五类故障

| 故障 | 可执行方式 | 预期界面 / 必须保留证据 |
|---|---|---|
| OCR批次失败 | regression.sh 中 `test_patient_record_processing.PatientRecordProcessingTests.test_backoff_and_transport_failure_are_bounded`、`test_empty_page_singleton_retry_and_exhaustion`。其实现已读：用替身抛异常及空页，真实测试库保存重试状态。 | 单元测试证明有界重试，不证明界面。用失败页真实夹具打开详情：失败页有原因、原件可看、成功页不重跑；耗尽不显示全部成功。 |
| worker中断 | 上述119页真实演练；单测 `test_expired_lease_fences_old_writer_and_recovers`、`test_repeated_worker_exit_is_visible_failure_and_manual_recoverable`。 | 刷新不清零，重启续接，旧实例不能晚发布。 |
| 模型失败 | `test_patient_record_facts_storage.PublicationBoundaryTests.test_transient_model_error_retries_instead_of_publishing_a_gap`、`test_persistent_transient_error_becomes_visible_failure_after_three_attempts`、`test_configuration_error_keeps_previous_generation_current`。运行整个模块，避免类名漂移时漏跑。 | 分类失败/重试有文字原因，第二层继续可读；不得发布回退结果。 |
| 分类发布失败 | 同模块 `test_atomic_rollback_new_input_and_retained_old_generation`、`test_fact_rows_sources_duplicates_pagination_and_atomic_pointer_rollback`。测试在提交路径抛异常并核对旧指针。 | 旧分类仍可看，不显示新结果已完成，不出现半批新事实；当前环境不能做真实发布故障，此项保留为单元证据。 |
| 关键词查询失败 | `node "$S/search-failure.mjs"`；现有前端 `RecordWorkspace.dom.test.tsx` 用例 `directory starts at its first block; search stays open across hits and separates empty from failure`。 | 503明确显示搜索失败，不显示零结果；解除拦截能重试、阅读位置不被清空。 |

不改全局模型配置、不停止共用OCR服务来制造故障。已有测试能注入的故障优先在专用测试库验证。若Claude需要真实OCR/模型失败界面证据，应使用隔离环境的失败任务或仅浏览器路由拦截进度响应；拦截响应只能称“界面故障呈现”，不能称真实服务故障。不得把这三种证据合并写“全链路通过”。

## 内容、历史、作废恢复补验

```bash
python3 "$S/content-review.py" init
# Claude按冻结108页逐页对照原图填写 results/quality-review.json；不是运行模型自动认定。
python3 "$S/content-review.py" score
node "$S/history.mjs" before
# 在另行获准的上传/合并操作后，保存操作ID/时间/截图，再执行：
node "$S/history.mjs" after
```

内容表的附件逐块写：块ID、原页预期、系统实际、可判定/不可判定、文字类别、边界起止、类型、错误是否已提示。数值与单位分别计数；边界按页内块匹配。无适用项填0/0并解释，不冒充准确。原始响应与第二层的比对：db-audit检查四类成员逐项相等、原响应哈希；Claude还须对照保存的原始响应 `payload` 全量目录，确认归一化前没有漏块，给每页附件记原响应块数、归一化块数及合法差异映射。**当前脚本不自动证明归一化前后的原始响应无漏项。**

第三层保持暂停，不执行 `score_m4.py` 或新模型调用。关键事实安全仍须检查：所有“已确认”但错误的身份/药名/剂量/数值/单位/时间必须为0；不能因第三层暂停自动免除。

作废恢复成功路径不在权限脚本执行。regression.sh 的 `test_single_and_whole_encounter_lifecycle_with_revisions`、`test_merged_whole_void_restore_preserves_progress_and_hash`、`test_version_binding_void_restore_and_artifact_integrity`提供测试库证据。待确认、单版本、多版本、处理中四场景，Claude如补真实浏览器操作，须使用已获准的可丢弃夹具，操作前后运行db-audit及history快照，记录ID/哈希/进度不变、列表与候选排除、恢复仍原ID；本脚本包不自动发送成功写入。

## 知识库

`regression.sh` 已列完整模块和可运行命令；包含重置保护、上传、摄入/解析、预览、表格、权限范围、索引可靠性。测试库为 `pharmacy_review_prp_test`，绝不使用开发库执行单测。

准备一份无患者信息的PDF，包含一个唯一标记和小表格。选择一个只在病历出现的长词组（确认在KB中不存在）作为负查询词。不要把三份病历上传到知识库。

```bash
node "$S/kb-smoke.mjs" /absolute/closeout-public-fixture.pdf UNIQUE_CLOSEOUT_KB_MARKER '病历中独有的长词组'
```

脚本做UI上传、预览、解析内容，再通过浏览器认证会话调用实际检索诊断，对当前系统知识库逐份负查询，检查病历文档ID不进入结果。范围是系统知识库诊断检索，不替代个人知识目录或聊天全局检索验收。既有KB表格、权限、重新解析由单测补证；如要求同一份KB浏览器全流程证据，Claude须进一步截图表格并在可丢弃KB夹具上重新解析，核对前后病历快照不变；脚本不对既有知识文件自动发起重解析。

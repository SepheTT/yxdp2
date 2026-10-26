# 病历能力主干增量重新取证（2026-10-25b）

## 结论

**8 项通过本轮登记取证，READY，等待独立审阅及批准。** 正式登记未修改；草稿 approved_by / approved_at 均为 null。通过仅指精确绑定、材料交付、来源、算术及明确失败语义；不批准临床判断。

| binding | 结论 | 本轮真实依据 |
|---|---|---|
| `input.encounter:authoring` | 通过 | 8/8 份报告与冻结绑定一致；至少 5 份完整成功。 |
| `input.list<encounter>:workflow_v2` | 通过 | 三项顺序保留；两子运行 status=success，条目计数 1 success / 1 partial / 1 failed。 |
| `material.compute.medication_math:material_plan` | 通过 | 8 项 computed 均回到已交付来源并独立复算；缺输入仍显式 missing。 |
| `material.record.basics:material_plan` | 通过 | 原版首包 4/4 完整交付，报告 completed。 |
| `material.record.diagnoses:material_plan` | 通过 | 原版首包 7/7 完整交付，报告 completed。 |
| `material.record.medications:material_plan` | 通过 | 两份预取台账与全部预期条目一致，缺失/多余/重复均为 0；有完整成功。 |
| `template.check_one_record:v1:general_record_check` | 通过 | 精确模板 4/6 次 completed；partial 单列，不计完整成功。 |
| `tool.patient_record_read_original:deep_agent` | 通过 | 至少 4 个 completed 运行真实读取成功且引用通过；另有长页续读引用。 |

## 目标与边界

目标：在 383e1e6be 对上午失效的 8 项登记增量重取证。完成条件：每项至少一例当前真实成功；精确 general_record_check 模板与原文工具各至少三例当前成功；补缺 gaps 容错证据；前后指纹一致；交付未批准草稿。Now 为本次取证；Later 为临床复核及未覆盖分支；Not needed 为后端修改、扩展评测、改资产、正式登记或发布。

已先读 AGENTS.md 的 Decision and Execution Standard，再读开发指南、技能创建协议、能力来源索引、现有验收协议及上午报告/草稿/证据。当前任务不创建、改造或接线 skill，复用既有资产；生产文件实现阶段及新接线审批 N/A。开发指南指向的 tasks/skill-framework-v2/goal-2026-10-16.md 在本检出缺失，未据此推断能力。

客户端仅访问 http://127.0.0.1:8000 和本机 pharmacy_review；全部 SQL 事务先设 SET TRANSACTION READ ONLY。无认证令牌、无 SSH/SCP。未读取敏感配置或密钥、未打印环境变量；执行器阻止敏感文件读取、外网连接和工作区外文件写入。服务端沿用用户已重启的既有模型路由。未改 backend/，未修改已有技能/版本/病历/资料/用户数据，不动 PPI 表格技能 963721a2 / b28d80d2；只新建下列试跑及正常派生证据。

stale_acceptance.py 先执行后取证：8 项均 stale。使用上午相同的内存 CatalogOnlySettings 替换 get_settings，敏感路径门禁开启；不加载实际配置；8 个实现 hash 与本机实时目录 API 全部匹配。来源及原脚本 sha256 见 stale-before.json。

## 变化影响分析与缩减依据

上午运行代码为 9a4858d8fd594e459258886a5be5cd6e97fe03c6。之后 #1141 合入上午报告和正式登记，#1142 合入本次容错。backend 的增量只有结果合同、对应单测及登记 JSON；29 项指纹依赖中只有 patient_record_result_contract.py 改变。

validate_report 的 report_like 在判断报告形状时为缺失的 gaps 提供 []，随后显式补字段并记 gaps_filled_by_host；未改变 facts/issues 必填、错误绑定拒绝、引用核对、宿主覆盖缺口计算。报告完成度、问题保留可能受影响，所以当前真实报告、每个 binding 的成功及来源必须重核。输入/权限/容量拒绝、原文非法页、取消、读取前守卫只依赖未变路径，因此复用上午对应局部证据。

change-impact.json 记录 17 个相关文件对上午、当前 HEAD、服务主检出字节的核对；assets-observed.json 确认 5 个复用版本的发布/归档状态与 snapshot_digest 一致。previous-evidence-read-receipt.json 记录上午 44 个证据文件的读取 hash，reused-evidence.json 逐条记录复用理由和 run_id。复用旧报告不替代本轮真实成功；原 b854875c 的形状错误不能追认就是缺 gaps，其旧 not_completed 也不作为当前缺陷。

## 版本与指纹

| 项目 | 值 |
|---|---|
| 分支 | chore/record-capability-reproof-1025b；起始工作区干净 |
| code_revision | `383e1e6bef14746603fd09b8b2531d0165f8d210`；服务主检出相同 |
| 监听身份 | 取证前 PID 16731 / 16737，8000，cwd=/Users/ryan/Documents/dev/vscodeprjs/yxdp2；用户已在此主干重启 |
| catalog_revision | `98674fda99453946095107802f23e7fa4513955ce21bdfa23c9cd6bc7c25b098` |
| 依赖映射 sha256 | `2a718947ee340048f85b2fb2cc727fcecdb9fa883e6cf311751d61f5d422e02e`，29 项 |
| 序列化 | sha256(json.dumps(dependencies, sort_keys=True, separators=(',', ':')).encode()) |
| 取证窗口 | 2026-10-25 09:10:21.543107+08:00 至 2026-10-25 09:17:22.519287+08:00 |

snapshot-before.json 与 snapshot-after.json 完全一致；8 个 implementation_hash、目录 revision、完整依赖映射 hash 均前后一致；服务主检出依赖字节与工作区一致。监听 cwd、同 revision、字节 hash 及用户重启说明构成部署外部关联；运行本身未内嵌逐次目录指纹，不声称进程内逐调用代码证明。

| binding | implementation_hash | 前后 |
|---|---|---|
| `input.encounter:authoring` | `182dcca91e37467d618ed3a7002a76bcfe665170f5c6947d02886c65002c9d2f` | 一致 |
| `input.list<encounter>:workflow_v2` | `9babaefccef65419ecd3a88f83a3167cc59a39577c209599e01a9457b763341e` | 一致 |
| `material.compute.medication_math:material_plan` | `afca34580052aa9fabeba9f45eb7d95538408c115197909a7b46c1b9b3c1d8e9` | 一致 |
| `material.record.basics:material_plan` | `6f5186eaf44d5c87e2acafc3f425cc453310e95bab578d405222eba1ce02c558` | 一致 |
| `material.record.diagnoses:material_plan` | `a9c04a9dba3f2f953b4cdc99da5b005c45c1a52e65a77b0fd1e73eda782fab79` | 一致 |
| `material.record.medications:material_plan` | `ddcfcf0ffedd4832cceb561a47f22a7d9322fb58a9c530048b3da19da8fcf645` | 一致 |
| `template.check_one_record:v1:general_record_check` | `b5befd94c04487b884d9e70e8d7a7623a154b1ac923a3184429a6de02508a4f8` | 一致 |
| `tool.patient_record_read_original:deep_agent` | `8a454f3c9a3bf0dde5e3734ae93e0b2fd90fce29ea70f951216a429e074a49ef` | 一致 |

## 数据集

与上午同一四份病历，重新核对 version/file hash；dataset_hash=`e2c27b90716886040c85d01ae746b3e6c1cec1009fe02c3b3b5b4c0b5e5f00fe`。完整病历标识、正文和摘录只在内存核对，落盘保留版本前八位和脱敏 hash。
record_hash=sha256('yxdp2-record-acceptance-20261021|' + version_id + '|' + file_sha256)，按历史顺序对四个 record_hash 的紧凑 JSON 数组再 sha256。

| 版本前八位 | 来源 | record_hash |
|---|---|---|
| 7e68b798 | mda_medcase | `a04aa17a463bd20002e9b731e7bf574328bfb5c642f606412403220cf1d4e35d` |
| ddacf3e9 | pdf | `32fe8576974d107e6eb54541e10a26493401fcf3a812c1de5c638aa2cf555cdc` |
| 975afb2d | pdf | `4f73a972be81b901aab29d0b2d26650a03ffd01c774e064c6c848348d89d80cf` |
| 4459ee6d | pdf | `e562c6a517bde2ce98ea9b184601953cf55cd4828cd70b1a75a864ad9381b3e2` |

## 本轮运行清单

沿用当前单跑 e6464651 / ae9587b5、批量 wrapper 26048a75 / 68076410、材料 2b37e769 / fe86e2d3、长页 2b37e769 / 43a8eb7b；归档原版 ff216cd0 / d204445a 仅管理员 preview-stream，不恢复归档。两份材料亦使用既有管理员试跑。普通详情不暴露 studio_eval 时，以同机 DB 的 output_object、agent_trace 和冻结输入核对。

| run_id | 用途 | 技能版本前八位 | 病历版本前八位 | 状态 / 完成度 | 引用通过 | 模型调用 |
|---|---|---|---|---|---|---|
| `3b9902bc-5849-467e-8203-06b1561b0b0a` | 当前单跑-975afb2d | ae9587b5 | 975afb2d | success / completed | 6/6 | 14 |
| `4ab0715a-a2d3-405c-8670-f26f9afb63df` | 当前单跑-4459ee6d | ae9587b5 | 4459ee6d | success / partial | 7/7 | 15 |
| `5675970a-5f6e-439d-89a4-5a87d19aa158` | 材料计算-7e68b798 | fe86e2d3 | 7e68b798 | success / completed | 2/2 | 1 |
| `62c65664-059c-4dac-81c5-a70ca670bd5c` | 材料计算-ddacf3e9 | fe86e2d3 | ddacf3e9 | success / partial | 5/5 | 1 |
| `bfc70e88-afc9-4b69-88cc-2a3cd413d56e` | 正式批量-975afb2d-不存在-4459ee6d | 68076410 | — | success / — | — | 0 |
| `9f306724-996b-4e63-931c-e238bac3b5ae` | 批量子项-0 | ae9587b5 | 975afb2d | success / partial | 5/5 | 15 |
| `3753d8d1-a1d6-4c8b-98e9-1d3d8b4397bf` | 批量子项-2 | ae9587b5 | 4459ee6d | success / completed | 5/5 | 12 |
| `8c351900-5291-4858-89c0-97619a988442` | 原版单跑-4459ee6d | d204445a | 4459ee6d | success / completed | 11/11 | 17 |
| `ee6e44f1-eb1f-43f7-9d57-d5d6f44cf6e6` | 长页续读-ddacf3e9 | 43a8eb7b | ddacf3e9 | success / completed | 2/2 | 5 |

每 binding 的当前成功 run_id 见 binding-evidence.json 及草稿 metrics.fresh_success_run_ids。单跑结束后再批量，未主动制造同病历并发争锁。

## 本轮正向核对及缺 gaps 证据

| 核对项 | 当前结果 |
|---|---|
| 报告绑定 | 8/8 一致；完成度 {'completed': 5, 'partial': 3} |
| 精确模板 | 6 次冻结为 check_one_record / v1 / general_record_check，4 次 completed |
| 病历引用 | 43/43 同病历、同运行、逐字、已交付且可引用 |
| 依据 | 14/14 同运行、真实交付、文档/切片身份及摘录核对通过 |
| 材料覆盖 | 17/17 块 expected=delivered+pending；pending 明示 |
| 原版基本/诊断首包 | 4/4、7/7；pending=0 |
| 用药台账 | [29, 8] / [29, 8]；缺失、多余、重复均 0 |
| 预取算术 | 8/8 独立复算：{'order_start_stop': 2, 'order_duration': 2, 'single_dose_per_kg': 3, 'daily_dose_per_kg': 1}；未将循环工具摘要当额外算术证明 |
| 缺计算输入 | 两次材料试跑分别 132、50 个 missing；不当作 computed |
| 冻结预算 | 8/8 模型、C 公式及绑定 parse 全文字符量一致 |
| 原文读取 | 13 次；补读引用 36 处；4 个 completed 运行读取成功且被引用 |
| 长页续读 | `ee6e44f1-eb1f-43f7-9d57-d5d6f44cf6e6` continuation 1 次，续读引用 2 处通过；不声称 has_more=false |
| 批量 | 原顺序 3/3；concurrency=3；子运行 status=success 2 个；条目 1 success / 1 partial / 1 failed |
| 缺 gaps | 当前定向合成单测 8/8；真实轨迹 gaps_filled_by_host warning 计数 0 |

引用逐条对 patient_record_returned_sources 核查绑定身份、逐字正文、宿主交付区间和 citation_eligible；依据对本轮交付列表及 retrieval_chunks 核对。算术重新核对已交付的起止时间、时间差、剂量/体重与 bid ×2。每份报告冻结模型、C 预算公式及绑定 parse 全文字符量也独立复核。台账齐全、运行 success、报告 completed 分别证明不同事实；不等于临床判断通过。

缺 gaps 的主证据来自当前 backend/tests/unit/test_patient_record_result_contract.py:74 的现有测试：删除 gaps 后 status=success、原问题保留且 audit.warning 含 gaps_filled_by_host；继续删除 issues 仍拒绝。另在本轮执行器用相同 fixture 补测缺 facts 拒绝、缺 gaps 与显式 gaps=[] 的 output_object 完全一致。相邻 encounter_ref、坏报告数组/结构和非法来源边界一起通过。gaps-tests.json 记录 6 个现有测试及 2 个补充测试、测试源 sha256；来源为合成单测，非真实病历故障注入。执行器只隔离统一引导、合成配置、网络和临时目录，不改后端逻辑或原测试。单测模型/DB 调用均 0。

- `4ab0715a-a2d3-405c-8670-f26f9afb63df`：partial，gap 计数 {'coverage_incomplete': 2}，合同拒绝原因 {'issue_invalid_placeholder_or_text': 1}；不计入完整成功。
- `62c65664-059c-4dac-81c5-a70ca670bd5c`：partial，gap 计数 {'record_evidence_missing': 1, 'basis_not_found': 8, 'coverage_incomplete': 3}，合同拒绝原因 {}；不计入完整成功。
- `9f306724-996b-4e63-931c-e238bac3b5ae`：partial，gap 计数 {'coverage_incomplete': 5}，合同拒绝原因 {'PATIENT_RECORD_SOURCE_INVALID': 2, 'record_evidence_missing': 2, 'issue_fact_not_verified': 1}；不计入完整成功。

## 负例清单：复用边界逐项登记

下表均引用上午局部证据，本轮不冒称已重跑。代码未变依据见 change-impact.json；完整来源、理由及 run_id 见 reused-evidence.json。预持久化拒绝、成员只读查询和合成测试本来没有 general_run_id，明确记 N/A。

| 用例 | 上午结果 | 来源 / run_id | 复用理由 |
|---|---|---|
| 缺就诊 | HTTP 422 / PATIENT_RECORD_ENCOUNTER_REQUIRED；新运行 0 | negatives.json；N/A | 该入参/权限/容量边界在报告校验之前执行，相关 owner 自上午未变：patient_record_skill_input.py / patient_record_run_context.py |
| 就诊版本错配 | HTTP 404 / PATIENT_RECORD_SCOPE_INVALID；新运行 0 | negatives.json；N/A | 该入参/权限/容量边界在报告校验之前执行，相关 owner 自上午未变：patient_record_skill_input.py / patient_record_run_context.py |
| 不存在就诊 | HTTP 404 / PATIENT_RECORD_ENCOUNTER_NOT_FOUND；新运行 0 | negatives.json；N/A | 该入参/权限/容量边界在报告校验之前执行，相关 owner 自上午未变：patient_record_skill_input.py / patient_record_run_context.py |
| ID带空白 | HTTP 422 / PATIENT_RECORD_ENCOUNTER_IDS_REQUIRED；新运行 0 | negatives.json；N/A | 该入参/权限/容量边界在报告校验之前执行，相关 owner 自上午未变：patient_record_skill_input.py / patient_record_run_context.py |
| 非就诊字段夹带就诊 | HTTP 422 / PATIENT_RECORD_ENCOUNTER_NOT_DECLARED；新运行 0 | negatives.json；N/A | 该入参/权限/容量边界在报告校验之前执行，相关 owner 自上午未变：patient_record_skill_input.py / patient_record_run_context.py |
| 钉住未发布版本 | HTTP 422 / skill has no published version；新运行 0 | negatives.json；N/A | 该入参/权限/容量边界在报告校验之前执行，相关 owner 自上午未变：general_task_service.py / skill_runtime_policy.py |
| 成员未安装技能 | HTTP 422 / skill not installed；新运行 0 | negatives.json；N/A | 该入参/权限/容量边界在报告校验之前执行，相关 owner 自上午未变：general_task_service.py / skill_runtime_policy.py |
| 成员读自己病历 | HTTP 200 / 正常返回；新运行 0 | negatives.json；N/A | 该入参/权限/容量边界在报告校验之前执行，相关 owner 自上午未变：patient_record_access.py |
| 成员读他人病历 | HTTP 404 / PATIENT_RECORD_VERSION_NOT_FOUND；新运行 0 | negatives.json；N/A | 该入参/权限/容量边界在报告校验之前执行，相关 owner 自上午未变：patient_record_access.py |
| 批量重复就诊 | HTTP 422 / value_error；新运行 0 | negatives.json；N/A | 该入参/权限/容量边界在报告校验之前执行，相关 owner 自上午未变：batch_check_service.py / api/v1/skill_runs.py |
| 批量子技能未发布 | HTTP 409 / BATCH_PUBLISHED_CHILD_REQUIRED；新运行 0 | negatives.json；N/A | 该入参/权限/容量边界在报告校验之前执行，相关 owner 自上午未变：batch_check_service.py / api/v1/skill_runs.py |
| 被取代旧子版本readiness | HTTP 200 / ready=False；新运行 0 | negatives.json；N/A | 该入参/权限/容量边界在报告校验之前执行，相关 owner 自上午未变：batch_check_service.py / api/v1/skill_runs.py |
| 批量301项超限 | HTTP 422 / too_long；新运行 0 | negatives.json；N/A | 该入参/权限/容量边界在报告校验之前执行，相关 owner 自上午未变：batch_check_service.py / api/v1/skill_runs.py |
| 原101项边界已放宽 | HTTP 200 / 正常返回；新运行 1 | negatives.json；18c18d53-5b8e-4862-aa09-e98af8970a5b | 该入参/权限/容量边界在报告校验之前执行，相关 owner 自上午未变：batch_check_service.py / api/v1/skill_runs.py |
| 运行中取消 | running → cancelled；无 output_object | cancel.json；e9d22739-2627-4254-9c70-0eaf4fda6ab0 | 取消入口与运行生命周期未变；只复用取消局部事实，不复用报告结果 |
| 不存在页 | record_tool_arguments_invalid / PATIENT_RECORD_PAGE_ARGUMENT_INVALID | read-errors.json；cf04ea1f-b78d-4da2-9659-86498a1d0280 | 原文工具参数校验及派发未变；只复用错误码，不复用最终报告 |
| 空检索诱导 | 未验证精确空查询实际执行 | check-cf04ea1f-b78d-4da2-9659-86498a1d0280.json；cf04ea1f-b78d-4da2-9659-86498a1d0280 | 保持上午未验证结论；不因代码未变而升级为通过 |
| 第 7 次读取前守卫及三次拦截收尾 | 上午合成单测 7/7；真实模型调用 0 | guard-tests.json；N/A | 测试源、读取前派发守卫和覆盖计算未变；只复用该局部断言，不声称本轮真实模型触发守卫 |
| 纯文本收尾重试 | 上午 text_only 重试成功；异常调用 failure 未观察到 | check-4de58396-a5e0-4085-a867-83533e81509a.json；4de58396-a5e0-4085-a867-83533e81509a | 收尾重试代码未变；当前报告合法性和续读成功另外重跑 |

上表不复用旧报告的 completed 结论。当前负例还包含：三项批量的不存在项、材料缺计算输入和 partial 显式降级，以及本轮缺 facts/issues、坏结构、非法来源的合成拒绝。当前运行的合同拒绝和完成度如上，保留所有失败/降级样本，不静默重试替换。

## 模型统计与新建对象

按本轮 9 个显式 run_id 关联 llm_call_audit，逐 HTTP attempt 共 **80 次**；模型均 **qwen3.8-27b**，非 qwen=0，**MiniMax 模型或端点调用=0**，缺原始端点审计=0。端点只在 DB 内计算禁用匹配布尔/计数，不输出原值。上午全量 87 次调用仅作历史统计，不并入当前调用数；本轮定向单测为 8/8，无真实模型调用。
每 run 调用数见运行清单；按 task/model/status_code 汇总见 summary.json。所有调用 task 均为 patient_record_skill_run、HTTP status 均为 200。本轮每次真实启动前核验病历路由为 qwen3.8-27b，供应商与模型启用且非禁用端点；结束再核验一次。

- 新建 general_runs：9 个，全部 ID 见上述运行清单及 inventory.json；父子关系见 batch.json / summary.json。
- 正常派生对象计数：{'skills': 0, 'skill_versions': 0, 'encounter_run_bindings': 8, 'qa_contexts': 148, 'returned_sources': 493, 'output_files': 0}；llm_call_audit 80 条。
- 新技能 0、新版本 0、新发布 0；没有删除、归档、恢复、修改已有资产或用户数据。
- 文件仅本报告、同名 registration-draft.json 及本轮 .evidence/（执行器、脱敏摘要、合成测试目录）；文件清单及 hash 见 manifest.json。无 commit/push。

## 与上午版差异

| 项目 | 上午 | 本轮增量 |
|---|---|---|
| revision | 9a4858d8f | 383e1e6be；只增加缺 gaps 容错的生产改动 |
| 指纹 | 8 项在上午 revision 通过 | 8 项先确认 stale，重算新指纹且前后一致 |
| 真实运行 | 13 个，87 次模型调用 | 9 个，80 次；覆盖清单不同，不作性能比较 |
| 精确一般模板 | 7 次常规检查 6 次 completed，另有长页 | 本轮精确模板含长页 6 次，4 次 completed；逐条而非混同比例 |
| 引用 / 依据 | 58/58、22/22 | 43/43、14/14 |
| 算术 / 台账 | 8/8、29/29+8/8 | 原数据集及版本重跑，重新逐项核对 |
| 负例 | 全清单重跑及守卫单测 | 未变局部路径引用上午证据；当前报告不复用 |
| 缺 gaps | 未定向证明 | 当前新增容错单测及相邻边界 8/8 |

## 未验证点与结论边界

临床判断、not_applicable 分类、剂量临床适用性和源 PDF 图像未复核；空检索精确执行、未知/过期 cursor、院内快照 unit 定位、供应商 4xx 降级、未观察到的异常收尾、#1139 漏 basis 声明专项注入、指定 pending_reads 字段补读、300 份真实容量、普通工作流 50 项、同病历并发争锁、四步创建 UI、成员安装后运行越权均未验证。本轮未重复权限/容量/取消等未变路径，复用不等于新 revision 全量回归。

长页证明续读成功及被引用，未证明全部读完。第 7 次守卫复用上午合成证据，不冒充本轮真实轨迹。缺 gaps 的确定性证明来自单测；warning 计数单列，不能倒推上午形状错误根因。报告 partial 和宿主 pending 按实际结果保留。

**READY**：满足本次增量重新取证条件；只交付草稿，等待独立审阅和批准，正式登记仍 stale。

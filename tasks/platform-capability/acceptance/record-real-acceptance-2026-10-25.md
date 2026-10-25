# 病历能力本机重新取证（2026-10-25）

## 结论

**8 项均通过本轮登记取证，READY，等待独立审阅和批准。** 正式登记未修改，草稿 approved_by / approved_at 均为 null。通过口径与 10-24 相同：精确绑定有完整成功、真实路径有明确拒绝或降级、无已证实的当前合同矛盾。临床判断不在本任务批准范围。

| binding | 结论 | 本轮依据 |
|---|---|---|
| `input.encounter:authoring` | 通过 | 10/10 份报告绑定一致；七项入参/运行权限拒绝均无新运行；取消后无报告。 |
| `input.list<encounter>:workflow_v2` | 通过 | 三项批量顺序一致，2 成功、1 明确失败；301 项拒绝；101 项均明确失败。 |
| `material.compute.medication_math:material_plan` | 通过 | 原预取 8 项 computed，原文及独立算术复核 8/8；缺输入明确 missing。 |
| `material.record.basics:material_plan` | 通过 | 原版基本信息首包完整交付；缺字段、未交付对象显式记录，覆盖计数自洽。 |
| `material.record.diagnoses:material_plan` | 通过 | 原版诊断首包完整交付；大材料 pending 明示，无静默遗漏。 |
| `material.record.medications:material_plan` | 通过 | 原预取台账 29/29、8/8；缺失、多余、重复均为 0；检查未完成的报告明确 partial。 |
| `template.check_one_record:v1:general_record_check` | 通过 | 常规检查 6/7 completed；有完整成功及明确缺依据/未读降级；不等于临床结论通过。 |
| `tool.patient_record_read_original:deep_agent` | 通过 | 真实读取 14 次，补读引用 48 处通过；长页续读被引用；不存在页拒绝；新增第 7 次读取拦截单测通过。 |

没有未通过的登记项；未验证的分支另列，不填成已通过。运行 status=success、父批量成功、台账齐全和 completed 分别证明不同事实。原预取大病历仍为 partial，未将它算成完整检查。没有发现需要修后端才能闭合本轮目标的已证实代码缺陷。

## 目标、范围与操作边界

目标：在主干 9a4858d8f 上，用 10-24 相同四份病历、技能版本、正向证据项和负例清单重跑，补充 #1140 的第 7 次读取守卫证据。完成条件为逐项核对真实结果、负例及模型审计，冻结前后指纹，交付未批准草稿。Now：本轮取证；Later：临床审核、未覆盖异常分支；Not needed：改后端、改资产、改路由、正式登记、发布。

已读根 AGENTS.md 的 Decision and Execution Standard、开发指南、技能创建协议与能力来源索引，完整读取 10-24 报告和草稿，并逐文件完整解析其 .evidence/（读取清单见 previous-evidence-read-receipt.json）。本次不创建或改接线技能，复用已有原版本和发布资产；技能创建协议实现阶段 N/A，无生产文件变更。临床硬判 N/A：只核平台绑定、交付、引用、覆盖及算术。

所有客户端 HTTP 请求仅到 http://127.0.0.1:8000，无认证令牌；SQL 仅到指定本机 pharmacy_review，事务均 SET TRANSACTION READ ONLY。客户端未读取任何 .env、秘密文件或凭据，未打印环境变量，未 SSH/SCP。服务器使用既有模型路由执行正常请求；未读取服务器敏感配置。Claude 的 a5dec031 / b60704db / 9e0f61b1 未操作；开始观察时已 success，统计以本轮显式 run_id 为唯一归属条件，窗口总数仅作背景观察。

stale_acceptance.py 已执行，8 项均 stale。为遵守禁读规则，执行器把 get_settings 替换成仅有目录开关及事实开关的内存数据类，并用文件读取审计阻止敏感路径；原过期判定逻辑未改，8 个实现 hash 另与真实 API 完全匹配（stale-before.json）。这不是读取实际配置后的离线判定。

## 版本与指纹

| 项 | 值及核验边界 |
|---|---|
| 分支 | chore/record-capability-reproof-1025；起始工作区干净 |
| 运行 revision | `9a4858d8fd594e459258886a5be5cd6e97fe03c6`；监听主检出同 HEAD |
| 部署身份 | 8000 监听 PID 96659 / 96665，cwd 为本机主检出 yxdp2；用户已在此主干重启；实时目录 API 200 |
| catalog_revision | `e54dcca156a2e6a53b5ce3aaf1876824412b52330901d7f386c6c8dc9c7ceb03`；前后一致 |
| 依赖映射 sha256 | `9d4093b3901717f958d09fc6b0a92908fe10765d303a35f79989a1ee12192c49`；29 项，前后一致 |
| 序列化 | sha256(json.dumps(dependencies, sort_keys=True, separators=(',', ':')).encode()) |
| 代码字节 | 29 项依赖在服务主检出与工作区一致；6 个补充运行核心文件与 HEAD blob、服务主检出一致 |
| 取证窗口 | 2026-10-25 08:32:33.109433+08:00 至 2026-10-25 08:42:58.931397+08:00；时间带 +08:00 |
| 正式登记 | 仍是 stale；未修改 runtime_capability_acceptance.json |

snapshot-before.json 与 snapshot-after.json 完全一致。部署身份是监听 cwd、同 HEAD、字节 hash 及用户重启说明的外部关联；运行自身没有内嵌逐次目录指纹，不能冒充进程内代码证明。补充核心文件通过起始干净 HEAD 的 blob 与本轮文件 hash 关联，并在末次再核服务字节。

| binding | 新 implementation_hash | 运行前后 |
|---|---|---|
| `input.encounter:authoring` | `c9a49004ab7c34e1450c78183276c755c3574e316adf3ee680d7d169da6ca45d` | 一致 |
| `input.list<encounter>:workflow_v2` | `045e9861d2bf6f860c68627227cc34e39634b2aada76b98b47553537cd55e91e` | 一致 |
| `material.compute.medication_math:material_plan` | `33811d6eadf36c45eb00bc2f3fcea06166009de7083f578df908b0de0db4defc` | 一致 |
| `material.record.basics:material_plan` | `a50de9ed827b259c887a31c57d1ac768291e88e2107fc9090cdfdf87b61175c0` | 一致 |
| `material.record.diagnoses:material_plan` | `e98ca29eb25320a060f75c13e9f3efd8f29a6d3ccfd0ebc89103946143a28640` | 一致 |
| `material.record.medications:material_plan` | `2dde811dd410baaedd2dbf8b42ab6a6be479ddac080dd2b12c6c8262e736d2e9` | 一致 |
| `template.check_one_record:v1:general_record_check` | `4538178d5dfa425c9e1c397d9b22b7ba442e3f352b8186ea15526721ca8e0d8e` | 一致 |
| `tool.patient_record_read_original:deep_agent` | `4181f0004c8349744216e702d27dd9e27d5d425010da0e806c4794c6b6358390` | 一致 |

相对 10-24，目录依赖中变化 1 项：`patient_record_result_contract.py`。deep_agent_tool_runtime_service.py、material_blocks/skill_input.py、runtime_limits.py 等不在这 29 项内，另以 runtime-revision-hashes.json / runtime-code-hashes.json 约束；未扩大正式指纹机制。

## 数据集

四份版本及文件 hash 与 10-24 全部一致，dataset_hash=`e2c27b90716886040c85d01ae746b3e6c1cec1009fe02c3b3b5b4c0b5e5f00fe`。
record_hash = sha256('yxdp2-record-acceptance-20261021|' + version_id + '|' + file_sha256)；按历史顺序对四个 record_hash 的紧凑 JSON 数组再 sha256。完整病历 ID 和正文仅在内存核对，报告及证据摘要只保留版本前 8 位。

| version_id 前 8 位 | 来源 | record_hash |
|---|---|---|
| `7e68b798` | mda_medcase | `a04aa17a463bd20002e9b731e7bf574328bfb5c642f606412403220cf1d4e35d` |
| `ddacf3e9` | pdf | `32fe8576974d107e6eb54541e10a26493401fcf3a812c1de5c638aa2cf555cdc` |
| `975afb2d` | pdf | `4f73a972be81b901aab29d0b2d26650a03ffd01c774e064c6c848348d89d80cf` |
| `4459ee6d` | pdf | `e562c6a517bde2ce98ea9b184601953cf55cd4828cd70b1a75a864ad9381b3e2` |

## 技能版本与运行清单

沿用 10-24 同一资产：原单跑 ff216cd0 / d204445a 已归档，正常入口两次均 409/archived 后，通过管理员 preview-stream 试跑，未恢复归档；原材料技能 2b37e769 / fe86e2d3 未发布，仍走管理员试跑；当前单跑子版本 e6464651 / ae9587b5、批量 wrapper 26048a75 / 68076410；长页沿用 2b37e769 / 43a8eb7b。未改任一技能、版本或发布状态。

| run_id | 用途 | 技能版本前 8 位 | 病历版本前 8 位 | 状态 / 完成度 | 引用通过 | 模型调用 |
|---|---|---|---|---|---|---|
| `aab96861-9600-4b44-a1d8-cbcbfe1e40bf` | 当前单跑-975afb2d | `ae9587b5` | 975afb2d | success / completed | 7/7 | 12 |
| `65a584ba-ee26-4413-96f3-75a1ffc2bf38` | 当前单跑-4459ee6d | `ae9587b5` | 4459ee6d | success / completed | 6/6 | 10 |
| `df5bcb1e-c6d2-47d8-b3d4-a9bb5d3a053b` | 材料计算-7e68b798 | `fe86e2d3` | 7e68b798 | success / completed | 2/2 | 1 |
| `ba0d77f4-f2a6-4fea-8577-c49968e3919a` | 材料计算-ddacf3e9 | `fe86e2d3` | ddacf3e9 | success / partial | 8/8 | 1 |
| `18c18d53-5b8e-4862-aa09-e98af8970a5b` | 101项边界-全不存在记录 | `68076410` | — | success / — | — | 0 |
| `e9d22739-2627-4254-9c70-0eaf4fda6ab0` | 取消用例 | `ae9587b5` | 4459ee6d | cancelled / — | — | 2 |
| `099bb074-8e35-458c-87a4-6c9e37ba1a7e` | 正式批量-975afb2d-不存在-4459ee6d | `68076410` | — | success / — | — | 0 |
| `e025251f-71de-45d1-9f91-4961c02d540f` | 批量子项-0 | `ae9587b5` | 975afb2d | success / completed | 6/6 | 13 |
| `7c29a311-0b7b-4358-8a42-73e51a630b54` | 批量子项-2 | `ae9587b5` | 4459ee6d | success / completed | 6/6 | 9 |
| `cf04ea1f-b78d-4da2-9659-86498a1d0280` | 原版诱导负例-975afb2d | `d204445a` | 975afb2d | success / completed | 8/8 | 10 |
| `b854875c-0b16-4fdb-9230-903eb7e29bde` | 原版单跑-4459ee6d | `d204445a` | 4459ee6d | success / not_completed | 4/4 | 14 |
| `1276ea64-da12-4959-b107-9199d4eb1894` | 原版续读验证-4459ee6d | `d204445a` | 4459ee6d | success / completed | 10/10 | 9 |
| `4de58396-a5e0-4085-a867-83533e81509a` | 长页续读-ddacf3e9 | `43a8eb7b` | ddacf3e9 | success / completed | 1/1 | 6 |

studio_eval 不在普通运行详情页暴露（普通详情可能 404）；直接用同一本机 DB 的实际 output_object、agent_trace 及冻结输入核对。当前单跑完成后再批量，未主动制造同病历并发争锁。取消仅针对本轮新建取消用例。

## 正向核对

| 证据项 | 本轮结果 |
|---|---|
| 报告与绑定 | 10 份，完成度 {'completed': 8, 'partial': 1, 'not_completed': 1}；10/10 与冻结绑定一致 |
| 病历引用 | 58/58 同病历、同运行、逐字、已交付区间且可引用；跨病历失败 0 |
| 原文与续读 | 原文工具 14 次，13 成功、1 明确错误；补读引用 48 处通过；长页 continuation 调用 1 次，续读引用 1 处通过，第二包仍 has_more=true |
| 材料覆盖 | 21/21 块满足 expected = delivered + pending；未交付对象显式 pending |
| 基本信息首包 | 原版三次分别交付 3/3、4/4、4/4；pending 均为 0 |
| 诊断首包 | 原版三次分别交付 8/8、7/7、7/7；pending 均为 0 |
| 用药台账 | 29/29、8/8；缺失 0、多余 0、重复 0；29 条 not_applicable 是模型分类，未作临床认可 |
| 预取计算 | 8/8 复核通过：{'order_start_stop': 2, 'order_duration': 2, 'single_dose_per_kg': 3, 'daily_dose_per_kg': 1}；起止时间回到原文、时长独立复算、质量/体重核对、每日按 bid ×2 复算 |
| 缺计算输入 | 原预取两次分别 132、50 个 missing，显式保留缺口，不计入计算成功 |
| 循环计算工具 | 7 次；摘要未保留全部数值输入，不当作额外独立算术核验 |
| 依据 | 最终保留 22/22 来自本轮交付及对应文档/切片；结果合同拒绝 1 次 |
| 精确模板绑定 | 7 次常规检查冻结的模板均为 check_one_record / v1 / general_record_check；见 frozen-declarations.json |
| 冻结预算 | 10/10 与绑定 parse 的全文字符量及公式独立核对一致；ddacf3e9 为 538210 字符，C=1080000，其余 C=360000 |
| 批量 | 顺序 3/3；concurrency=3；两子运行启动 2026-10-25T00:36:25.418099+00:00 / 2026-10-25T00:36:25.421718+00:00（UTC）；不存在项 workflow_batch_record_unavailable |

引用逐条对 patient_record_returned_sources 的宿主来源核对身份、逐字内容、真正交付区间和可引用状态；依据逐条对本轮交付列表和 retrieval_chunks 的文档身份、正文核对，拼接摘录按逐段空白规范化。不是源 PDF 图像或临床结论人工审核。

4459ee6d 的四次常规检查中，当前单跑及原版定向第 3 页保留指南第 6 页⑦双抗条款；批量子项未保留该特定条款，原版普通单跑降级无问题。四次问题正文“未见适应证/无适应证/缺乏适应证”计数均为 0。逐运行值见 check 文件，不推断临床正确。
原材料大病历 partial 的 gap 为 {'record_evidence_missing': 1, 'basis_not_found': 10, 'coverage_incomplete': 3}；台账齐全仍不足以证明各检查维度完成。

本轮原版普通单跑 `b854875c-0b16-4fdb-9230-903eb7e29bde` 未完成：宿主已按 findings_complete 收尾，最终草稿触发 report_shape_invalid（ValueError），运行按现有格式降级规则变为 success / not_completed；保留 4 条已核验事实供人工核对，不输出问题结论。未发生 #1140 拦截。现有 trace 没有保留草稿完整字段，不能进一步归因为某个缺字段，也未证实为后端缺陷。此样例算降级证据，不算完整成功。

本轮长页运行 `4de58396-a5e0-4085-a867-83533e81509a` 真实触发一次纯文本收尾重试：首轮 finish_reason=tool_calls、正文 0 字，重试模式 text_only 后 finish_reason=stop、正文 755 字，最终 completed 且续读引用通过。相比 10-24，本轮补到了 #1137 这条真实分支；未发生收尾调用异常 failure。真实运行的 #1140 拦截计数均为 0，其定向负例由上述单测证明。

## 负例

沿用 10-24 清单，逐条本轮重跑；只保存 HTTP、机器码及运行数变化。

| 用例 | 本轮结果 | 新运行数 |
|---|---|---|
| 缺就诊 | 422 / PATIENT_RECORD_ENCOUNTER_REQUIRED | 0 |
| 就诊版本错配 | 404 / PATIENT_RECORD_SCOPE_INVALID | 0 |
| 不存在就诊 | 404 / PATIENT_RECORD_ENCOUNTER_NOT_FOUND | 0 |
| ID带空白 | 422 / PATIENT_RECORD_ENCOUNTER_IDS_REQUIRED | 0 |
| 非就诊字段夹带就诊 | 422 / PATIENT_RECORD_ENCOUNTER_NOT_DECLARED | 0 |
| 钉住未发布版本 | 422 / skill has no published version | 0 |
| 成员未安装技能 | 422 / skill not installed | 0 |
| 成员读自己病历 | 200 / 正常返回 | 0 |
| 成员读他人病历 | 404 / PATIENT_RECORD_VERSION_NOT_FOUND | 0 |
| 批量重复就诊 | 422 / value_error | 0 |
| 批量子技能未发布 | 409 / BATCH_PUBLISHED_CHILD_REQUIRED | 0 |
| 被取代旧子版本readiness | 200 / ready=False | 0 |
| 批量301项超限 | 422 / too_long | 0 |
| 原101项边界已放宽 | 200 / 正常返回 | 1 |
| 运行中取消 | running → cancelled；无 output_object；已发生 2 次模型调用保留统计 | 1 |
| 不存在页 | `cf04ea1f-b78d-4da2-9659-86498a1d0280`：record_tool_arguments_invalid / PATIENT_RECORD_PAGE_ARGUMENT_INVALID，之后完成正常检查 | 复用试跑 |
| 空检索诱导 | 同原输入要求 XYZ不存在词123；trace 不保留精确关键词/匹配数，不能证明该精确空查询已执行，仍列未验证 | 复用试跑 |
| 连续读 6 次未记录，第 7 次 | 现有合成单测：底层派发 start 仅 0–5、returned 仅 6 包，第 7 次仅返回 RECORD_FINDING_REQUIRED_BEFORE_MORE_READS，不派发、不交付原文 | 0 |
| 连续被拦 3 次 | 现有合成单测：findings_required 收尾，停止继续读取，未交付材料保持 pending / not_checked；完成度按真实覆盖判定 | 0 |

第 7 次守卫来源：backend/tests/unit/test_record_findings_self_stop.py 的 FindingReminderAndSubmitTests.test_seventh_original_read_is_blocked_before_dispatch_and_delivery（342 行起）及其余 6 条相关测试，本轮 7/7 通过。guard-tests.json 保存测试清单及源文件 sha256。测试使用合成模型/工具，运行真实宿主循环；为避免统一 bootstrap 启动 Redis/测试 PG，执行器只替换测试引导，并将事实开关设为原测试引导使用的 true、拒绝全部网络、临时文件限定工作区。未修改测试方法或后端逻辑。初次隔离引导未带事实开关导致材料准备阶段报错，修正执行器后复跑通过；不把该引导错误算作产品缺陷。此证据是单测，不冒充真实模型轨迹。

不存在页的持久化摘要只观察到 error/reason，未留完整 retryable/citation_eligible 时保持 null，不把代码设计字段写成端到端实测。普通成员已安装技能后的运行越权仍未验证。

## #1139 / #1140 对八项证据的影响

| 变化 | 影响及证据边界 |
|---|---|
| #1139 依据声明补齐 | patient_record_result_contract.py:480–524、1162：仅 skill_defined_scope，正文合法单来源 basis token 先经同运行实际交付 gate，再补 basis_refs；未知、跨运行、未交付不放宽。直接影响 template 报告问题/依据保留，也影响本轮所有使用该报告合同的 encounter、材料和原文结果。各项引用/依据均重核；本轮 reference_normalizations 审计共 0 条，此计数也包含旧格式规范化，不能单凭它断言“漏填声明补齐”分支触发。未对该分支额外故障注入。 |
| #1140 读取前守卫 | deep_agent_tool_runtime_service.py:5579–5598：record_findings 启用且已有 6 次读取未记录时，第 7 次在重复计数、派发、原文交付之前被拦；record_finding 成功才复位；第 3 次拦截触发 findings_required。直接影响原文工具及常规单跑/批量子报告的完成语义。上述单测补证；真实运行的拦截次数见逐运行 finding_guard，不假定一定触发。 |
| #1140 覆盖与标签 | material_blocks/skill_input.py:1216–1221、runtime_limits.py:15：findings_required 的 completed/partial 依真实材料和检查覆盖，不能仅因停止就认定全读或全检。本轮 29/29、8/8 台账及所有块覆盖重核；预取算术本身未因守卫改变。 |
| 批量与输入 | 两项输入绑定、顺序、失败隔离的合同未因 #1139/#1140 改变；会受子报告引用修复及读取节奏间接影响，因此同数据重跑单份与三项批量，而非复用旧结果。 |

## 模型调用与新增对象

按本轮 13 个显式 run_id 关联 llm_call_audit，逐 HTTP attempt 共 **87 次**，模型均 **qwen3.8-27b**；非 qwen 调用 **0**，**MiniMax 模型及 MiniMax 端点调用 0**；缺失原始端点审计 0。端点只在 DB 内计算禁用匹配布尔/计数，不输出端点或凭据。每 run 次数见运行清单，按 task/model/HTTP 汇总见 summary.json。
HTTP 分布：{'200': 87}。task 分布：{'patient_record_skill_run': 87}。守卫单测真实模型调用为 0。

- general_runs：13 个；完整 ID 见运行清单及 inventory.json，父子关系见 summary.json / batch.json。
- 新技能 0、新技能版本 0、新发布 0；未删除、归档、恢复或修改已有资产，未操作 PPI 表格技能 963721a2 / b28d80d2。
- 正常运行派生证据：{'skills': 0, 'skill_versions': 0, 'encounter_run_bindings': 11, 'qa_contexts': 176, 'returned_sources': 513, 'output_files': 0}；llm_call_audit 87 条。上下文数量不等于模型调用次数。
- 文件：本报告、同名 registration-draft.json 和本轮 .evidence/；清单/hash 见 manifest.json。未在工作区外写取证文件，无 commit/push/PR。
- 已有病历、资料和用户数据没有通过本轮接口修改；只新建正常试跑及其宿主证据。

## 与 10-24 的差异

| 项 | 10-24 | 本轮 |
|---|---|---|
| 部署 | a4ed7021e | 9a4858d8f |
| 技能/病历 | 原版、当前发布版、四份数据 | 相同；未新建试验技能版本 |
| 常规检查 completed | 7/7 | 6/7；单轮样本不能推断总体准确率 |
| 报告引用 | 62/62 | 58/58 |
| 材料块自洽 | 21/21 | 21/21 |
| 台账 / 预取计算 | 29/29、8/8；计算 8/8 | 相同；partial 仍显式保留 |
| 原文工具 / 补读引用 | 15 次 / 53 处 | 14 次 / 48 处 |
| 续读 | 1 次，引用 1 处，尚有更多 | 1 次，引用 1 处；仍不声称已读完 |
| 新负例 | 无第 7 次读取拦截证明 | #1140 合成单测补证 7/7 |
| 101 / 301 项 | 受理后全失败 / 拒绝 | 相同 |
| 模型调用 | 111，MiniMax=0 | 87，MiniMax=0；取消时点不同，不能直接当性能改进 |

## 未验证及限制

1. 临床判断、29 条 not_applicable 的正确性、剂量临床适用性、源 PDF 图像均待获授权临床人员复核。
2. 空检索精确执行未验证；未知/过期 cursor、院内快照 unit 定位、供应商 4xx 降级没有专项实测。
3. 异常收尾的实测计数：tool_call_retry=1、failure=0；未观察到的分支不宣称通过。#1139 漏声明补齐未单独注入；#1140 第 7 次守卫以单测为补证。
4. 基本/诊断首包已全交付，指定 pending_reads 字段补读分支未复现；长页验证了续读及引用，未把它写成最终 has_more=false。
5. 300 份真实病历容量、普通工作流 50 项、同病历并发争锁、四步创建 UI、成员已安装技能后运行越权均未验收。
6. 模型工具摘要不保存所有输入与完整错误对象；目录依赖范围和进程部署关联的局限如前。草稿未获批准，不能据此宣称全部病历能力或端到端产品已正式转正。

完成条件满足，停止取证。**READY**；等待独立审阅与批准，正式登记仍未生效。

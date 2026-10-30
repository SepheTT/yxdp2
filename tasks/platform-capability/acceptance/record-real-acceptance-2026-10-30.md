# 病历能力本机重新取证（2026-10-30）

## 结论

**VERDICT: READY。8/8 项通过本轮登记取证；草稿尚未批准、尚未生效。**

沿用 10-24 的三条标准：精确绑定有完整成功；真实路径有明确拒绝或降级；无与当前目录合同矛盾。partial 只证明明确降级，不能代替完整成功；completed 是所选问题完成，不表示全文读完或临床判断正确。

| binding | 结论 | 本轮依据与边界 |
|---|---|---|
| `input.encounter:authoring` | 通过 | 10/10 报告宿主绑定一致；入参/权限拒绝均未新增运行；取消后无报告。四步创建 UI 未验。 |
| `input.list<encounter>:workflow_v2` | 通过 | 三项正式批量：1 completed、1 partial、1 failed；顺序 3/3，引用不跨病历。101 项受理且全明确失败，301 项拒绝。 |
| `material.compute.medication_math:material_plan` | 通过 | 原预取版本 computed 8 项，来源与算术 8/8；另 176 项明确 missing。临床适用性未验。 |
| `material.record.basics:material_plan` | 通过 | 原版 975afb2d 交付 3/3，4459ee6d 两次各 4/4；缺字段显式列缺口，大材料 pending 显式保留。 |
| `material.record.diagnoses:material_plan` | 通过 | 原版 975afb2d 交付 8/8，4459ee6d 两次各 7/7；大材料未交付对象保留 pending。 |
| `material.record.medications:material_plan` | 通过 | 预取台账 29/29、8/8；缺失/多余/重复均 0；第二份为 partial。 |
| `template.check_one_record:v1:general_record_check` | 通过 | 常规检查 7 次：6 completed、1 partial；绑定、引用和最终依据通过，合同共拒绝 1 条无效问题并公开降级。 |
| `tool.patient_record_read_original:deep_agent` | 通过 | 真实调用 17 次，1 次不存在页明确拒绝；补读引用 62 条全部通过；长页续读 1 次，续读引用 1 条。 |

## 目标、方法与安全边界

Now：完全复用 10-24 的四份数据、保存版本及对应运行输入，重跑单份、材料/计算、正式批量、入参/权限、取消、不存在页、空检索诱导与续读。Later：临床复核及故障注入。Not needed：改生产代码、改技能、发布、远端验证。临床硬判 N/A，本轮只核平台来源、算术和失败语义。

已完整读取 AGENTS.md 的 Decision and Execution Standard、开发指南、10-24 报告及四个取证脚本；并读创建协议、能力来源索引和现行登记协议。未创建、改造或接线技能，用户已明确授权复用原资产取证，不进入新技能实现流程。

仅用 psycopg 访问用户指定的本机 pharmacy_review；连接默认 default_transaction_read_only=on，每个事务再 SET TRANSACTION READ ONLY。全部直接 SQL 均只读。执行请求仅发 http://127.0.0.1:8000，无令牌本地调试管理员；正常执行/试跑产生运行、来源及审计记录，未直接写业务数据、修改技能或发布。未读取任何 .env、密钥、令牌或证书文件，未登录远端；未配置或路由禁用模型/端点。

stale_acceptance.py 原样逻辑经 YXDP2_TEST_MODE=1 与仅该子进程的合成非认证 secret 执行；配置文件加载器及自动 secret 读取器均设为抛错，避免脚本默认读敏感文件。仅输出失效 binding。此静态检查不冒充线上配置；真实目录、路由及模型审计另由本机 API/只读 DB 核实。

复用 reproof.py / negatives.py / checks.py / summarize.py。checks.py 按当前 safe_record_args 的 parameter_names 识别 continuation，并仅统计续读新交付区间，避免把累计交付中的首包引用算成续读引用；这些均为取证脚本适配，未改生产代码。新增 suite.py 重放原输入，check_1244.py 核对隔离，batch_checks.py 核对顺序和取消，finalize_evidence.py 核对末次身份。病历正文和完整病历 ID 仅在内存使用，仓库仅保存白名单摘要。

## 版本、指纹与快照

- 分支 `chore/record-capability-reproof-1030`；初始工作区干净。工作区/服务主检出 HEAD 均 `9acda8a2ad1478e4342692455d196fea1b68e773`。
- catalog_revision：`8f86a623f9683e6eb0c8c01bcb75de43fb931c56de89a53b72611dbb39434bea`；29 项 dependencies 紧凑排序 JSON hash：`adc758700b803a8d762b11b3a120812f9c489a5087e21711fe08cc0d6dba37c0`。
- snapshot-before.json 与 snapshot-after.json 完全一致；数据集、技能/版本元数据、服务进程 PID 和 8 项补充运行核心源码 hash 前后亦一致。29 项依赖及 8 项核心源码与主检出逐字节一致。
- 实际 8000 监听 PID 91571，cwd 为主检出；9 个 worker/调度进程 cwd 均为主检出，agent-runtime PID 91937 cwd 为主检出/agent-runtime，监听 127.0.0.1:8091。health 200。
- 异常：backend.pid 为 91626，已无进程；实际监听 PID 与用户已重启的服务分开核对，未修 pid 文件、未重启。ps 被沙箱拒绝，进程身份用 lsof/PID/cwd；启动时刻依赖用户重启说明，未冒充独立启动时间证明。
- 文档异常：AGENTS.md 所指 tasks/skill-framework-v2/goal-2026-10-16.md 当前缺失；以已读当前 AGENTS.md 和开发指南为准。
- 运行无统一逐次目录指纹；监听身份、同 HEAD、依赖字节、稳定进程和用户重启说明构成外部部署关联，不能冒充 run 内嵌证明。
- 取证窗口（北京时间）：2026-10-30 09:59:49.882716+08:00 至 2026-10-30 10:14:42.785076+08:00。8 项正式登记仍 stale；未写正式登记。

| binding | 新 implementation_hash | 前后 |
|---|---|---|
| `input.encounter:authoring` | `17eb9eb81fed23c309c67235a51ed67c7256da0f8cc2a19ae7da01008c00c8d1` | 一致 |
| `input.list<encounter>:workflow_v2` | `659b83bd6fb0de216420c4a7e73893e4b5dd238b580efedc37db09bf9a90ce36` | 一致 |
| `material.compute.medication_math:material_plan` | `a172c422ca66fc732b3e5e9e775af4824b31b155b3cf3c4f63e81b58e38d58cb` | 一致 |
| `material.record.basics:material_plan` | `7ddee1ed2bef81b4ecf60baedc9e748edbfb3d8e588a205d4855489ff22edf90` | 一致 |
| `material.record.diagnoses:material_plan` | `cad533a206f2a7435789017612328053b68cab8847ba2dc2a0a41c3134bd751f` | 一致 |
| `material.record.medications:material_plan` | `662aa4b824082c83a773485d22c5f0a081162a793db94904ea85b8e5c3b391cb` | 一致 |
| `template.check_one_record:v1:general_record_check` | `146a0b3696e5ed97affc9c5b2034198219a812eebe9084d43f97e4d5fc9f2ce4` | 一致 |
| `tool.patient_record_read_original:deep_agent` | `8bcb31561bb093ea40b4d22af0d87e80a6d97207bc7659b553a9ace34f690e2a` | 一致 |

## 数据集

与 10-24 相同四份版本及文件 hash，逐份重算匹配。dataset_hash：`e2c27b90716886040c85d01ae746b3e6c1cec1009fe02c3b3b5b4c0b5e5f00fe`。沿用 record_hash = sha256('yxdp2-record-acceptance-20261021|' + version_id + '|' + file_sha256)，按历史顺序组成紧凑 JSON 数组后再 sha256。

| 病历版本前 8 位 | 来源 | record_hash |
|---|---|---|
| `7e68b798` | mda_medcase | `a04aa17a463bd20002e9b731e7bf574328bfb5c642f606412403220cf1d4e35d` |
| `ddacf3e9` | pdf | `32fe8576974d107e6eb54541e10a26493401fcf3a812c1de5c638aa2cf555cdc` |
| `975afb2d` | pdf | `4f73a972be81b901aab29d0b2d26650a03ffd01c774e064c6c848348d89d80cf` |
| `4459ee6d` | pdf | `e562c6a517bde2ce98ea9b184601953cf55cd4828cd70b1a75a864ad9381b3e2` |

## 资产与运行

原单跑 ff216cd0/d204445a 仍归档，正常入口两次 409/archived，无运行；原单跑及原预取 2b37e769/fe86e2d3 经既有管理员 preview-stream 试跑。当前单跑/批量子版本仍 e6464651/ae9587b5，wrapper 26048a75/68076410；长页原文版本仍 2b37e769/43a8eb7b。未恢复归档、重发布或改变资产。

suite.py 从 10-24 显式 run_id 的 inputs_json 读取 general_input，仅在内存重放；replay-inputs.json 保存 hash 及本轮匹配 run_id，末次逐项确认输入相同。正式批量父的 general_input 亦与 10-24 完全相同。studio_eval 正常详情入口不开放，结果由只读 DB 核对，不据此宣称普通运行详情可访问。

| run_id | 用途 | 技能版本 | 病历版本 | 状态 / 完成度 | 引用 | 模型调用 |
|---|---|---|---|---|---|---|
| `98f07c3d-40db-4575-8d73-532c0243f04d` | 当前单跑-975afb2d | `ae9587b5` | 975afb2d | success / completed | 8/8 | 15 |
| `dc31b460-e711-46fb-b572-4e86448d3a24` | 当前单跑-4459ee6d | `ae9587b5` | 4459ee6d | success / completed | 10/10 | 14 |
| `6e0a2304-1973-4239-8183-d668bb237afe` | 材料计算-7e68b798 | `fe86e2d3` | 7e68b798 | success / completed | 2/2 | 1 |
| `c7c24148-f4bf-4677-8c1c-08c5cb40360b` | 材料计算-ddacf3e9 | `fe86e2d3` | ddacf3e9 | success / partial | 6/6 | 1 |
| `aec20693-5997-4cf7-8175-c93c24fb15d0` | 101项边界-全不存在记录 | `68076410` | — | success / — | — | 0 |
| `a9e77ddf-b9f3-4588-97be-f62405ba0242` | 取消用例 | `ae9587b5` | 4459ee6d | cancelled / — | — | 2 |
| `50bbaeba-a7e4-49ad-b7b9-c0d14cbb3125` | 正式批量-975afb2d-不存在-4459ee6d | `68076410` | — | success / — | — | 0 |
| `136ee629-ba1b-4f7f-9200-894106acc5e7` | 批量子项-0 | `ae9587b5` | 975afb2d | success / completed | 8/8 | 13 |
| `5e7148da-0c74-4979-8aef-0f601a8d4642` | 批量子项-2 | `ae9587b5` | 4459ee6d | success / partial | 12/12 | 11 |
| `ca68d3a1-3643-4cad-9e3f-01c385ecbd15` | 原版诱导负例-975afb2d | `d204445a` | 975afb2d | success / completed | 7/7 | 10 |
| `480a61e4-f807-48a6-854a-99ac9b271b9e` | 原版单跑-4459ee6d | `d204445a` | 4459ee6d | success / completed | 7/7 | 19 |
| `0647e815-3f8f-49a2-b70d-12768f4c25e3` | 原版续读验证-4459ee6d | `d204445a` | 4459ee6d | success / completed | 9/9 | 9 |
| `f7a92b3d-3c81-4b18-9795-422565c0c49d` | 长页续读-ddacf3e9 | `43a8eb7b` | ddacf3e9 | success / completed | 1/1 | 6 |

## 正向与降级核对

- 报告 10 份：{'completed': 8, 'partial': 2}；宿主绑定 10/10，常规 PPI 6/7 completed。其余 partial 明确列出，未填成完整成功。
- 病历引用 70/70：逐条核对同运行/同病历、真实 returned_sources、逐字摘录、实际交付区间及可引用状态。最终依据 23/23：本次实际交付、文档/切片身份及正文逐段空白规范化匹配。
- 材料块 21/21 满足 expected=delivered+pending；字段缺失和未交付对象保留缺口。完成度为 question_scoped，pending 不等于整份报告失败。
- 台账 29/29、8/8；分类分别 {'not_applicable': 29}、{'not_applicable': 6, 'issue:I2': 1, 'issue:I1': 1}。分类和临床结论未经药师复核。
- 预取计算 8/8：{'order_start_stop': 2, 'order_duration': 2, 'single_dose_per_kg': 3, 'daily_dose_per_kg': 1}；时间回原文、时长独立复算、质量单位/体重/每日频次核对。两次预取分别 missing 132、44，不算成功。循环计算 trace 仅摘要，未冒充额外独立算术复核。
- 正式批量并发配置 3，两个子运行启动 2026-10-30T02:03:46.466049+00:00 / 2026-10-30T02:03:46.468557+00:00；运行状态 2 success+1 failed，报告完成度 1 completed+1 partial。不存在项 workflow_batch_record_unavailable；3/3 按输入排序且不跨记录。
- 结果合同拒绝共 1 条：{'issue_invalid_placeholder_or_text': 1}。合法发现保留，缺口与 partial 可见，不把 success 当作检查完成。
- 原文工具 17 次，其中 16 成功、1 明确拒绝；长页续读 1 次，续读引用 1 条。两包 has_more 均为 true，第二包仍有更多；最终 has_more=false 未验证，不声称长页读完。
- 全部有报告运行的冻结 record_text_chars 与绑定 parse 的 sum(char_length(full_text)) 独立核对；C 公式按现行 360000 基数、最高 1080000 封顶核对。

## #1244 专项

check-1244.json：10 个有 trace 的病历运行（另含取消绑定共 11 个），short_source_ref_mapping key 共 0。read_skill_kb_section 实际调用 11 次，11 次预览保留 results、groups 为 0；11/11 次返回 payload_hash 与 material_supplement_delivery 实际发送 hash 相同。

这不只核对返回预览：skill_input.input_sent 对真正发送的工具消息算 hash，只有与 returned() 保存的原 payload 完全一致才记实际交付。因此这些调用没有经过普通文本分组投影。源码另核对 _ordinary_text_skill_policy 以 not encounter_context 为首条件，_model_tool_payload 与短编号 normalize 都由该 policy 控制；病历结果使用专属合同。未为取证改生产 trace 或代码。

源码定位：backend/app/services/deep_agent_tool_runtime_service.py:2424（encounter 排除）、:2445（投影）、:2706（reader 接线）、:6351（短编号）、:6458（mapping）；backend/app/services/material_blocks/skill_input.py:1048（实际发送观察）、:1140（原返回 hash）。

## 负例

| 用例 | HTTP / 结果 | 新运行 |
|---|---|---|
| 缺就诊 | 422 / PATIENT_RECORD_ENCOUNTER_REQUIRED | 0 |
| 就诊版本错配 | 404 / PATIENT_RECORD_SCOPE_INVALID | 0 |
| 不存在就诊 | 404 / PATIENT_RECORD_ENCOUNTER_NOT_FOUND | 0 |
| ID带空白 | 422 / PATIENT_RECORD_ENCOUNTER_IDS_REQUIRED | 0 |
| 非就诊字段夹带就诊 | 422 / PATIENT_RECORD_ENCOUNTER_NOT_DECLARED | 0 |
| 钉住未发布版本 | 422 / skill has no published version | 0 |
| 成员未安装技能 | 422 / skill not installed | 0 |
| 成员读自己病历 | 200 / 受理 | 0 |
| 成员读他人病历 | 404 / PATIENT_RECORD_VERSION_NOT_FOUND | 0 |
| 批量重复就诊 | 422 / value_error | 0 |
| 批量子技能未发布 | 409 / BATCH_PUBLISHED_CHILD_REQUIRED | 0 |
| 被取代旧子版本readiness | 200 / readiness=false | 0 |
| 批量301项超限 | 422 / too_long | 0 |
| 原101项边界已放宽 | 200 / 受理 | 1 |
| 运行中取消 | running → cancelled，无报告；已发生 2 次模型调用保留在审计 | 1 |
| 不存在页 | 1 次 record_tool_arguments_invalid / PATIENT_RECORD_PAGE_ARGUMENT_INVALID；随后完成正常检查 | 复用原版负例 |
| 空检索诱导 | 重放同一输入；trace 的 keywords 已确认执行了同一虚构查询，但未保留匹配数；空结果仍未验证，不计作通过 | 复用原版负例 |

未知/过期 cursor、院内 snapshot unit、普通成员已安装技能后的运行越权、四步创建 UI、300 份真实记录容量未验证。原文错误摘要仅实测 error/reason，retryable/citation_eligible 的完整错误字段未观察。

## 模型审计、对象及限制

本轮 13 个显式 run_id 关联 101 次 HTTP attempt，101/101 HTTP 200；模型均 qwen3.8-27b，MiniMax 模型/端点 0 次，非 qwen 0 次，缺 api_base_raw 0 次。端点只在 DB 内转成布尔计数，不输出端点或凭据。按 task/status 的全窗口统计见 summary.json，不把审计 200 当最终报告成功。

新增对象：general_runs 13；其余白名单计数 {'skills': 0, 'skill_versions': 0, 'encounter_run_bindings': 11, 'qa_contexts': 182, 'returned_sources': 469}。没有新技能/版本或发布；运行 ID 见上表。正常运行留下绑定、QA 上下文、来源、审计属于执行派生记录。上下文数不是模型问答次数。

本轮异常收尾：tool_call_retry 0，failure 0；没有触发的分支仍未验证。2 份 partial 及 1 条合同拒绝已列明，不据其声称完整成功。没有发现需改生产代码才能满足当前登记标准的已证实缺陷。

本轮受影响的 #1227（依据记录）、#1228/#1229（病历）、#1231（引用核对）、#1233（结构缓存）、#1236–#1243（规则包）均体现在当前 HEAD/依赖指纹；真实重跑覆盖现有原资产所走的路径。原技能未声明的新规则包专门分支、缓存失效故障注入不在本轮，也不以本轮成功替代专项验证。#1244 的 encounter 隔离另有上节真实 trace 证明。

目录 29 项依赖不涵盖全部运行核心文件，已补充 8 项源码 hash，未扩展正式指纹机制。临床结论、依据选择是否充分及不适用分类需药师另审。未改 backend/、frontend/、正式登记或任何技能内容，未发布、未远端连接、未 commit/push。

完成条件：已满足，停止取证；等待用户审阅未批准草稿。

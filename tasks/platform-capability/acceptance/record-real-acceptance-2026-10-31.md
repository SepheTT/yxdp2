# 病历能力本机重新取证（2026-10-31）

## 结论

**VERDICT: READY。8/8 项通过本轮登记取证；草稿尚未批准、尚未生效。**

沿用 10-30（继承 10-24）的三条标准：精确绑定有完整成功；真实路径有明确拒绝或降级；无与当前目录合同矛盾。partial 只证明明确降级，不能代替完整成功；completed 是所选问题完成，不表示全文读完或临床判断正确。

| binding | 结论 | 本轮依据与边界 |
|---|---|---|
| `input.encounter:authoring` | 通过 | 10/10 报告宿主绑定一致；入参/权限拒绝均未新增运行；取消后无报告。四步创建 UI 未验。 |
| `input.list<encounter>:workflow_v2` | 通过 | 三项正式批量：2 completed、0 partial、1 failed；顺序 3/3，引用不跨病历。101 项受理且全明确失败，301 项拒绝。 |
| `material.compute.medication_math:material_plan` | 通过 | 原预取版本 computed 8 项，来源与算术 8/8；另 176 项明确 missing。临床适用性未验。 |
| `material.record.basics:material_plan` | 通过 | 原版 975afb2d 交付 3/3，4459ee6d 两次各 4/4；缺字段显式列缺口，大材料 pending 显式保留。 |
| `material.record.diagnoses:material_plan` | 通过 | 原版 975afb2d 交付 8/8，4459ee6d 两次各 7/7；大材料未交付对象保留 pending。 |
| `material.record.medications:material_plan` | 通过 | 仅追加原输入预取各一次：7e68b798 completed、台账 29/29；ddacf3e9 partial、8/8；均缺失 0、多余 0、重复 0。已有一次精确绑定完整成功；两次旧 partial 保留。 |
| `template.check_one_record:v1:general_record_check` | 通过 | 常规检查 7 次：7 completed、0 partial；引用 49/49、最终依据 26/26，合同拒绝 0 条。 |
| `tool.patient_record_read_original:deep_agent` | 通过 | 真实调用 18 次，1 次工具错误（不存在页 1 次）；补读引用 42 条；长页续读 1 次，续读引用 1 条。 |

用药材料首轮未达标：两份原预取均 partial，原台账分类分别为 {'not_applicable': 28, 'not_checked': 1}、{'not_applicable': 6, 'issue:I1': 1, 'issue:I2': 1}。本次定向补证仅追加下面两次运行，以第一份 completed 且台账完整满足“至少一次精确绑定有完整成功”，未要求两份均 completed；partial 与所有缺口如实保留，其他 7 项不重跑。

## 目标、方法与安全边界

首轮 Now：完全复用 10-30 的四份数据、保存版本及对应运行输入，重跑单份、材料/计算、正式批量、入参/权限、取消、不存在页、空检索诱导与续读。定向续做 Now：仅 medications 的 7e68b798、ddacf3e9 各追加一次同脚本、同输入材料预取；不重跑其他 7 项。Later：临床复核及故障注入。Not needed：改生产代码、改技能、发布、远端验证。临床硬判 N/A，本轮只核平台来源、算术和失败语义。

已读取 AGENTS.md、开发指南、10-30 报告及九个取证脚本、创建协议、能力来源索引和现行登记协议。按用户明确授权复用原资产、原接线和原标准取证；本轮不创建或改造技能，不进入新技能实现流程。

仅用 psycopg 访问用户指定的本机 pharmacy_review；连接默认 default_transaction_read_only=on，每个事务再 SET TRANSACTION READ ONLY。全部直接 SQL 均只读。执行请求仅发 http://127.0.0.1:8000，无令牌本地调试管理员；正常执行/试跑产生运行、来源及审计记录，未直接写业务数据、修改技能或发布。未读取任何 .env、密钥、令牌或证书文件，未登录远端；未配置或路由禁用模型/端点。

stale_acceptance.py 原样逻辑经 YXDP2_TEST_MODE=1 与仅该子进程的合成非认证 secret 执行；配置文件加载器及自动 secret 读取器均设为抛错，避免脚本默认读敏感文件。仅输出失效 binding。此静态检查不冒充线上配置；真实目录、路由及模型审计另由本机 API/只读 DB 核实。

沿用 10-30 的 reproof.py / negatives.py / checks.py / summarize.py / suite.py / check_1244.py / batch_checks.py / finalize_evidence.py / deliver.py。保留续读区间去重算法与原验收阈值，适配日期、当前父子监听进程识别和报告中的动态实测值；汇总按显式运行 ID 与旧父链区分正式/排除运行，保留排除清单；规则引用的独立补核见下节；preflight.py 隔离 stale 检查并将本地指纹与 API 指纹逐项比较。病历正文和完整病历 ID 仅在内存使用，仓库仅保存白名单摘要。

## 版本、指纹与快照

- 主检出分支 main；HEAD `78e46eb5de97572950d342b9a556da7d98f10efb`。初始已有 4 个 tracked 修改及大量未跟踪文件；本轮仅新增 10-31 三类取证产物。既有 tracked 修改及正式登记文件逐字节保持不变。
- catalog_revision：`a62075c079a0976e5d2fb7c3239988fc70a8918373f024be80c9a0822a1df859`；29 项 dependencies 紧凑排序 JSON hash：`31eab0510554406886609d8a925a50eb0abb97c90632739b5039ae475a120a5f`。
- snapshot-before.json 与 snapshot-after.json 完全一致；数据集、技能/版本元数据、服务进程 PID 和 8 项补充运行核心源码 hash 前后亦一致。29 项依赖及 8 项核心源码与主检出逐字节一致。
- 8000 监听进程 [{'pid': 59318, 'ppid': 1, 'cwd': '/Users/ryan/Documents/dev/vscodeprjs/yxdp2'}, {'pid': 63696, 'ppid': 59318, 'cwd': '/Users/ryan/Documents/dev/vscodeprjs/yxdp2'}]；父 PID 与 backend.pid 相同；9 个 worker/调度进程 cwd 均为主检出，agent-runtime PID 59685 cwd 为主检出/agent-runtime。health 200。
- 异常：首个窗口编辑仓库内取证 Python 文件触发全仓库 WatchFiles 自动 reload，批量中断；该窗口全部排除登记，证据单列 attempt-1。已改用 /tmp 执行副本，正式窗口期间不再改仓库 Python 文件。未执行服务重启命令，但曾发生自动 reload，未把用户 01:03 的初始子进程冒充持续运行。
- 首窗口批量父/两个子运行的 cancel API 均受理，当时持久状态仍 running；随后观察到旧父产生 2 个新子运行。末次旧父 success、两个旧子 failed、两个新子 success，旧父 cancel 标记已清空；具体恢复/取消竞态未专项归因。全部首窗口及其后代排除登记，无直接 DB 改写。8000 父子共享 socket 的 PPID/cwd 和前后完整监听列表均独立比较；ps 被沙箱拒绝。
- 当前优先目标文档 tasks/skill-framework-v2/goal-2026-10-16.md 存在且已读，未沿用 10-30 的缺失结论。
- 运行无统一逐次目录指纹；监听身份、同 HEAD、依赖字节、稳定进程和用户重启说明构成外部部署关联，不能冒充 run 内嵌证明。
- 取证窗口（北京时间）：2026-10-31T01:17:45.924625+08:00 至 2026-10-31T01:26:51.255208+08:00。8 项正式登记仍 stale；未写正式登记。

| binding | 新 implementation_hash | 前后 |
|---|---|---|
| `input.encounter:authoring` | `2cbac7c56fce15c6ac0e688c7aea7970f86fdb8c1796c6c8dfa4850a1bf25af6` | 一致 |
| `input.list<encounter>:workflow_v2` | `1d17f4f331401412dba59d51d6b808664042e6cee95861f0ffc87cd6f5ea25d1` | 一致 |
| `material.compute.medication_math:material_plan` | `86f0175985f3a6edfa9954c397e3ffc7f0bfaec0d19af6e786c704dab3cd68d0` | 一致 |
| `material.record.basics:material_plan` | `5bcfa7ddbee1e69acd7abf78cc2627640309331f7eadf457ec57e8edb5575b0c` | 一致 |
| `material.record.diagnoses:material_plan` | `f05eaef533505cb912fc4499a8e96ea61db0b1e2d36e1892a4d2702ba7081118` | 一致 |
| `material.record.medications:material_plan` | `66cd250174b62507ccad637e3b1b5526ec4a4c1ccb81d55ed1d7cb82f756ed84` | 一致 |
| `template.check_one_record:v1:general_record_check` | `6e74089d777634aed95b4e63de2759d66f3a013b8043789c25d9bc1dd8bb9eee` | 一致 |
| `tool.patient_record_read_original:deep_agent` | `712e768720fe7987bdeaf3e8c0a8ac97eef1ed11b98121cc44a253073556f19d` | 一致 |

## 数据集

与 10-30 相同四份版本及文件 hash，逐份重算匹配。dataset_hash：`e2c27b90716886040c85d01ae746b3e6c1cec1009fe02c3b3b5b4c0b5e5f00fe`。沿用 record_hash = sha256('yxdp2-record-acceptance-20261021|' + version_id + '|' + file_sha256)，按历史顺序组成紧凑 JSON 数组后再 sha256。

| 病历版本前 8 位 | 来源 | record_hash |
|---|---|---|
| `7e68b798` | mda_medcase | `a04aa17a463bd20002e9b731e7bf574328bfb5c642f606412403220cf1d4e35d` |
| `ddacf3e9` | pdf | `32fe8576974d107e6eb54541e10a26493401fcf3a812c1de5c638aa2cf555cdc` |
| `975afb2d` | pdf | `4f73a972be81b901aab29d0b2d26650a03ffd01c774e064c6c848348d89d80cf` |
| `4459ee6d` | pdf | `e562c6a517bde2ce98ea9b184601953cf55cd4828cd70b1a75a864ad9381b3e2` |

## 资产与运行（首轮，旧运行全部保留）

原单跑 ff216cd0/d204445a 仍归档，正常入口两次 409/archived，无运行；原单跑及原预取 2b37e769/fe86e2d3 经既有管理员 preview-stream 试跑。当前单跑/批量子版本仍 e6464651/ae9587b5，wrapper 26048a75/68076410；长页原文版本仍 2b37e769/43a8eb7b。未恢复归档、重发布或改变资产。

suite.py 从 10-24 显式 run_id 的 inputs_json 读取 general_input，仅在内存重放；replay-inputs.json 保存 hash 及本轮匹配 run_id，末次逐项确认输入相同。末次还逐项确认全部输入 hash 与 10-30 相同，正式批量父的 general_input 也一致。studio_eval 正常详情入口不开放，结果由只读 DB 核对，不据此宣称普通运行详情可访问。

| run_id | 用途 | 技能版本 | 病历版本 | 状态 / 完成度 | 引用 | 模型调用 |
|---|---|---|---|---|---|---|
| `7b02ea5f-18ee-404a-9f17-aa9ef9561518` | 当前单跑-975afb2d | `ae9587b5` | 975afb2d | success / completed | 4/4 | 15 |
| `bd31478c-145f-4cc8-b7db-d24d7ebc2224` | 当前单跑-4459ee6d | `ae9587b5` | 4459ee6d | success / completed | 6/6 | 13 |
| `0bc48f06-149f-451e-8486-628e1d9dab6e` | 材料计算-7e68b798 | `fe86e2d3` | 7e68b798 | success / partial | 1/1 | 1 |
| `a8338ac7-9a69-44e3-b59f-4eb1bb91f794` | 材料计算-ddacf3e9 | `fe86e2d3` | ddacf3e9 | success / partial | 6/6 | 1 |
| `ef5f3c87-db8b-4a00-82e0-b5b37b11064e` | 101项边界-全不存在记录 | `68076410` | — | success / — | — | 0 |
| `64ca220b-c6b6-4a29-b5ed-bcf7e1acafdc` | 取消用例 | `ae9587b5` | 4459ee6d | cancelled / — | — | 2 |
| `595eab60-4bda-4d7e-beec-211dc05bab4b` | 正式批量-975afb2d-不存在-4459ee6d | `68076410` | — | success / — | — | 0 |
| `8e24f3c7-4aaf-4db4-a786-d10aea7e6517` | 批量子项-0 | `ae9587b5` | 975afb2d | success / completed | 4/4 | 14 |
| `a3e9ab84-a614-4726-8b6a-704889663348` | 批量子项-2 | `ae9587b5` | 4459ee6d | success / completed | 5/5 | 15 |
| `62996910-5bd8-4d1a-a216-af4624b2a21f` | 原版诱导负例-975afb2d | `d204445a` | 975afb2d | success / completed | 6/6 | 9 |
| `f2e7d64d-8fe9-4efc-8b0e-85ed60c90bec` | 原版单跑-4459ee6d | `d204445a` | 4459ee6d | success / completed | 8/8 | 17 |
| `b42acc38-cdf7-4f98-bd1d-392478509126` | 原版续读验证-4459ee6d | `d204445a` | 4459ee6d | success / completed | 8/8 | 20 |
| `78e9865f-9377-4d58-90e2-7477df050289` | 长页续读-ddacf3e9 | `43a8eb7b` | ddacf3e9 | success / completed | 1/1 | 6 |

## medications 定向补证（本次续做）

窗口（北京时间）：2026-10-31 01:42:39.471318+08:00 至 2026-10-31 01:44:59.824759+08:00。仅运行两次既有管理员 preview-stream；保存版本仍为 fe86e2d3，run_purpose 均 studio_eval。reproof.py 的 preview 与 checks.py 的核对逻辑沿用 10-30/10-31 的 /tmp 副本；输入取自原历史运行，并逐项核对 10-30、10-31 和新运行的 general_input hash 相等。未重跑另外 7 项。

| 新 run_id | 病历版本前缀 | 状态 / 完成度 | 台账 | 分类 |
|---|---|---|---|---|
| `8d906e3d-608a-448b-b105-d3bb04d039b8` | 7e68b798 | success / completed | 29/29；缺失 0、多余 0、重复 0 | {'not_applicable': 29} |
| `20ac99fe-37c8-4c9f-bb22-6853bbaafc55` | ddacf3e9 | success / partial | 8/8；缺失 0、多余 0、重复 0 | {'not_applicable': 6, 'issue:I3': 1, 'issue:I1': 1} |

判定严格沿用“至少一次 completed，且精确绑定、台账无缺失/多余/重复”。第一份 29 项全部 not_applicable，ledger_status=complete，宿主绑定及输入 hash 一致；病历引用 2/2 通过。第二份 ledger_status=partial，病历引用 5/5、依据 4/4 通过；两份合同拒绝均 0。分类和临床判断仍未经药师复核，completed 不等于全文或知识检索无缺口。

独立证据：[汇总](record-real-acceptance-2026-10-31.evidence/medications-warm-rerun/summary.json)、[输入身份](record-real-acceptance-2026-10-31.evidence/medications-warm-rerun/replay-inputs.json)、[检索缺口](record-real-acceptance-2026-10-31.evidence/medications-warm-rerun/retrieval-gap-observation.json)。本次 2 次模型 HTTP attempt 均 200，qwen3.8-27b，MiniMax 模型/端点 0；直接 DB 每个事务均 read-only。目录前后及原窗口快照相同，29 项依赖与 8 项核心源码 hash 未变，backend 父子监听及各 worker PID/cwd 前后完全一致，无 restart/reload。新增绑定 2、QA context 104、returned_sources 289，均为正常执行派生记录，未直接写业务数据。

旧证据及旧失败运行保留；草稿仅将 medications 的证据与状态按本次结果更新，其他 7 项验收指标不变。所有条目的共享 result_hash 随报告刷新，approved_by/approved_at 继续 null，正式登记文件未改。

## 异常

- 按此前只读诊断，knowledge.topic_search 从提交 0e53a440f 即已存在（backend/app/services/material_blocks/registry.py:87）；10-30 检索成功，无材料缺口，故不列入只保留缺口的 material_coverage.blocks，并非 #1249 新增。旧两份 10-31 预取各 2 条 retrieval_deadline_exceeded，默认检索 deadline 为 3.5s（document_retrieval_gateway.py:64）；此前诊断归因于服务 01:03 刚重启后的冷缓存。四次历史运行均 studio_eval、无 _reference_trial、冻结同 3 份资料，与 #1249 资料范围改动无关。本次又核对两次新运行，六次范围 hash 均相同；仅保存资料数量及 hash。
- 旧 7e68b798 的 not_checked 是模型把台账 ID 303256b2a437b2ebeddf3da1 写成 303256b2a40a231ef8d53da8，宿主在 material_blocks/runtime.py:235 补 not_checked；属模型偶发错误，非平台回归。两种 ID 在旧 trace 均存在，本次 trace 仅出现正确 ID，完整台账为 29/29。
- 热缓存补证仍观察到 retrieval_deadline_exceeded：第一份 2 条、第二份 1 条。第一份在其问题范围内 completed，第二份仍 partial；不得写成检索已修复或超时仅发生于冷启动。此前冷缓存诊断作为已有诊断保留，本次未做缓存实验，也未扩展修复或再次重跑。两次旧 partial 和本次第二份 partial 均作为已知现象保留。
- 执行后的汇总脚本把只读列名误写为 purpose，查询被拒绝；改用实际 run_purpose 仅补核这两个已存在运行，没有新增第三次执行。脚本始终在 /tmp，执行源码以 .py.txt 归档，避免开发后端自动 reload。

## 正向与降级核对（首轮统计，补证另列）

- 报告 10 份：{'completed': 8, 'partial': 2}；宿主绑定 10/10，常规 PPI 7/7 completed。其余 partial 明确列出，未填成完整成功。
- 病历引用 49/49：逐条核对同运行/同病历、真实 returned_sources、逐字摘录、实际交付区间及可引用状态。最终依据 26/26：本次实际交付、文档/切片身份及正文逐段空白规范化匹配。
- 材料块 23/23 满足 expected=delivered+pending；字段缺失和未交付对象保留缺口。常规检查完成度按问题范围判定；pending 不等于整份报告失败。
- 台账 29/29、8/8；分类分别 {'not_applicable': 28, 'not_checked': 1}、{'not_applicable': 6, 'issue:I1': 1, 'issue:I2': 1}。分类和临床结论未经药师复核。
- 预取计算 8/8：{'order_start_stop': 2, 'order_duration': 2, 'single_dose_per_kg': 3, 'daily_dose_per_kg': 1}；时间回原文、时长独立复算、质量单位/体重/每日频次核对。两次预取分别 missing 132、44，不算成功。循环计算 trace 仅摘要，未冒充额外独立算术复核。
- 正式批量并发配置 3，两个子运行启动 2026-10-30T17:20:12.113941+00:00 / 2026-10-30T17:20:12.116314+00:00；运行状态 2 success+1 failed，报告完成度 2 completed+0 partial。不存在项 workflow_batch_record_unavailable；3/3 按输入排序且不跨记录。
- 结果合同拒绝共 0 条：{}。合法发现保留，缺口与 partial 可见，不把 success 当作检查完成。
- 原文工具 18 次，其中 17 成功、1 明确拒绝；长页续读 1 次，续读引用 1 条。两包 has_more 均为 true，第二包仍有更多；最终 has_more=false 未验证，不声称长页读完。
- 全部有报告运行的冻结 record_text_chars 与绑定 parse 的 sum(char_length(full_text)) 独立核对；C 公式按现行 360000 基数、最高 1080000 封顶核对。

## #1244 专项

check-1244.json：10 个有 trace 的病历运行（另含取消绑定共 11 个），short_source_ref_mapping key 共 0。read_skill_kb_section 实际调用 10 次，10 次预览保留 results、groups 为 0；10/10 次返回 payload_hash 与 material_supplement_delivery 实际发送 hash 相同。

这不只核对返回预览：skill_input.input_sent 对真正发送的工具消息算 hash，只有与 returned() 保存的原 payload 完全一致才记实际交付。因此这些调用没有经过普通文本分组投影。源码另核对 _ordinary_text_skill_policy 以 not encounter_context 为首条件，_model_tool_payload 与短编号 normalize 都由该 policy 控制；病历结果使用专属合同。未为取证改生产 trace 或代码。

源码定位：backend/app/services/deep_agent_tool_runtime_service.py:2419（encounter 排除）、:2433（投影）、:2737（reader 接线）、:6513（mapping）；backend/app/services/material_blocks/skill_input.py:1045（实际发送观察）、:1139（原返回 hash）。

## 依据来源适配

原 10-30 checks.py 将所有 basis_ref 都当作 retrieval_chunks 查询，原始结果保留为 25/26。其中 1 条实际来自 read_skill_rules：document_id=skill_rule:绑定保存版本、chunk_id=section序号；按当前 skill_rules_tool.py 与 _basis_ref 合同不应查 KB 表。新增独立只读核对绑定版本章节原文、evidence_text_hash、逐段摘录、同运行来源、实际交付 source_ref 及返回/发送 payload_hash，1/1 全部通过，见 skill-rule-basis-check.json。KB 25/25，技能规则 1/1，合计 26/26；保留原检查结果，不将 source_ref 或回执存在本身当作原文通过。标准未降低。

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
| 空检索诱导 | 重放同一输入；本轮 1 次检索，但虚构关键词及精确空匹配数未独立证实；空结果不计作通过 | 复用原版负例 |

未知/过期 cursor、院内 snapshot unit、普通成员已安装技能后的运行越权、四步创建 UI、300 份真实记录容量未验证。原文错误摘要仅实测 error/reason，retryable/citation_eligible 的完整错误字段未观察。

## 模型审计、对象及限制

首轮 13 个显式 run_id 关联 113 次 HTTP attempt，其中 113 次 HTTP 200；模型审计见 summary.json，MiniMax 模型/端点 0 次，非 qwen 0 次，缺 api_base_raw 0 次。端点只在 DB 内转成布尔计数，不输出端点或凭据。按 task/status 的全窗口统计见 summary.json，不把审计 200 当最终报告成功。

正式取证窗口新增对象：general_runs 13；其余白名单计数 {'skills': 0, 'skill_versions': 0, 'encounter_run_bindings': 11, 'qa_contexts': 182, 'returned_sources': 477}。另有中断窗口及后代 11 个运行，见 attempt-1/summary-interrupted.json，全部排除登记指标。没有新技能/版本或发布；运行 ID 见上表。正常运行留下绑定、QA 上下文、来源、审计属于执行派生记录。上下文数不是模型问答次数。

首轮异常收尾：tool_call_retry 0，failure 0；没有触发的分支仍未验证。首轮 2 份 partial 及 0 条合同拒绝保留。定向补证新增 1 completed、1 partial；medications 已有完整成功，最终满足 原登记标准。首轮 summary.json 继续表示原 13 次运行，不覆写成补证结果。

本轮针对 #1249 合入 78e46eb5d 后的登记失效重新取证，涉及 read_skill_kb_section_tool.py、general_workflow_v2_executors.py、general_workflow_v2_service.py；依赖字节与当前目录均已更新。真实重跑覆盖原保存资产所走的路径；未声明的新规则包分支和缓存故障注入不在本轮，不以本轮成功替代专项验证。#1244 encounter 隔离另见实际发送 hash。

目录 29 项依赖不涵盖全部运行核心文件，已补充 8 项源码 hash，未扩展正式指纹机制。执行副本在 /tmp，变更相对仓库脚本的补丁保存在 execution-copy.patch.txt。临床结论、依据选择是否充分及不适用分类需药师另审。未改 backend/、frontend/、正式登记或任何技能内容，未发布、未远端连接、未 commit/push。

完成条件：已满足，停止取证；等待用户审阅未批准草稿。

**VERDICT: READY。8/8 项达标；登记草稿未写入正式登记。**

# 病历能力本机重新取证（2026-11-02）

[本轮汇总](record-real-acceptance-2026-11-02.evidence/round2/summary.json) · [逐项门槛](record-real-acceptance-2026-11-02.evidence/round2/delivery-verification.json) · [资产映射](record-real-acceptance-2026-11-02.evidence/round2/asset-replacements.json) · [首轮原报告](record-real-acceptance-2026-11-02.evidence/first-round-asset-expired/record-real-acceptance-2026-11-02.md)

## 逐项结论

沿用 10-31 的精确绑定完整成功、真实拒绝/降级、当前合同不矛盾三条标准。partial 仅证明降级；completed 不表示全文读完或临床正确。

| binding | 结论 | 数字与边界 |
|---|---|---|
| `input.encounter:authoring` | 通过 | 报告绑定 10/10；入参/权限持久化前拒绝 10 项，新增运行均 0；取消 cancelled、报告 0。 |
| `input.list<encounter>:workflow_v2` | 通过 | 正式批量 {'completed': 2}，不存在项 failed 1；顺序 3/3；101 项明确失败 101/101，301 项 HTTP 422。 |
| `material.compute.medication_math:material_plan` | 通过 | computed 8，独立来源/算术 8/8；missing 176 保留。 |
| `material.record.basics:material_plan` | 通过 | 三次原版基本信息交付 3/3（pending 0）、4/4（pending 0）、4/4（pending 0）；大材料缺口保留。 |
| `material.record.diagnoses:material_plan` | 通过 | 三次原版诊断交付 8/8（pending 0）、7/7（pending 0）、7/7（pending 0）；大材料 pending 保留。 |
| `material.record.medications:material_plan` | 通过 | 预取台账 29/29、8/8，缺失/多余/重复均 0；完成度 ['completed', 'partial']。 |
| `template.check_one_record:v1:general_record_check` | 通过 | 常规检查 7 次：{'completed': 7}；全部报告引用 64/64、最终依据 20/20；合同拒绝 0。 |
| `tool.patient_record_read_original:deep_agent` | 通过 | 原文工具 14 次、明确错误 1 次（不存在页 1 次）；补读引用 56；长页续读 1 次、续读引用 1。 |

## 首轮（资产失效）——排除登记

首轮 NOT READY 原报告、草稿及全部证据逐字节保存在 `first-round-asset-expired/`；证据目录根部的首轮文件亦保留。该轮 ae9587b5 两次 HTTP 422 / skill has no published version，均无 run_id；旧 wrapper 68076410 也已取消发布。首轮两个预取运行 `2473e28f`、`2a456acf` 仅作资产失效窗口记录，不计入本轮通过数字。审核方已决定这是资产换版，不归为平台回归；本轮按用户明确授权换版重做完整套件。

## 目标、方法与安全边界

Now：同四份数据、同历史 general_input、同标准，使用获授权发布版重做完整 8 项；只读核对当前结果合同。Later：临床复核、未触发故障分支。Not needed：生产修复、改技能或发布、重启、远端、扩大评测。判断型临床硬判 N/A；仅查平台来源、算术与失败语义。
已读 AGENTS.md、开发指南、10-31 报告、原套件、创建协议和能力来源索引。本次只复用已确认的原资产与接线，不创建或改造技能；用户本轮明确确认了换版范围。
所有直接 SQL 的 default_transaction_read_only 与 transaction_read_only 均逐连接验证为 on；passfile=/dev/null、sslmode=disable。不读 .env、密钥、令牌、证书或 ~/.ssh。请求仅发 http://127.0.0.1:8000，禁代理和重定向；正常执行产生派生运行记录。执行脚本只在 /tmp，仓库仅存 .py.txt 与白名单摘要，无病历正文或完整病历 ID。

## 版本、指纹与窗口

- 工作区/主检出 HEAD：`6e62e2a07e1d2ef41323ed302b7665266b44d0d2`。
- catalog_revision：`bf777f98da597572f0cfc893d1fdfb5baee3b80b6f06963e5efdbc39397de597`；29 项 dependencies_hash：`0f1c3feeda5babf8c87e9d1f532d2541354efd5ad891128db338327f39455986`。
- 实际窗口（北京时间）：2026-11-02T23:45:38.288631+08:00 至 2026-11-02T23:54:03.767707+08:00；取证批次名保留 2026-11-02。
- 前后目录、数据集、资产元数据、依赖字节、8 项补充源码和 11 个进程身份一致；无 restart/reload 观察。部署关联为 HEAD/监听 PID/cwd/源码字节的外部证明，不冒充 run 内嵌部署证明。
- 工作区初始仅有首轮三类未跟踪产物；未修改生产代码或正式登记。优先目标文档 tasks/skill-framework-v2/goal-2026-10-16.md 在此工作区仍缺失。
- stale 静态核验沿用隔离 test mode、合成非认证 secret，并禁止配置文件加载和自动 secret 读取；真实目录由本机 API 独立核对，不把隔离配置视为线上配置。

| binding | implementation_hash |
|---|---|
| `input.encounter:authoring` | `5f173f2976e21b412068df357f25934e4369bfa969bf499fd343e8a6ff868aaa` |
| `input.list<encounter>:workflow_v2` | `c45e992a1f0f590b6bf7984de452083fa2e803ed8ab6ef93acb9980c14303a85` |
| `material.compute.medication_math:material_plan` | `e3ee9327e9c632c6cd0af1f5218f067758ba43915f3b5d05e1dd59bdb2076bba` |
| `material.record.basics:material_plan` | `8892ce65a0fa5af5bdd0a890d7fad7ae6393e88a9732f3ad2559ac989c745b6e` |
| `material.record.diagnoses:material_plan` | `f4754b5a431c5f907b6ceb9f77cb2f6e4980868ebbdffcafc9836b0b401db77b` |
| `material.record.medications:material_plan` | `5ab629a4776ab87b5f8b6ca0067250dc2c378a0e3e377afc7dd6433991b8f2f4` |
| `template.check_one_record:v1:general_record_check` | `e80de8b3f1c8df8573a663d6ddad62e921a6bec3802685a79f666ac81df0149f` |
| `tool.patient_record_read_original:deep_agent` | `57b32e88a5ecbf00cd4646010fd2fbd922e3745aab601ce6894738fe3433262f` |

## 数据集

dataset_hash：`e2c27b90716886040c85d01ae746b3e6c1cec1009fe02c3b3b5b4c0b5e5f00fe`，与 10-31/首轮一致，未换数据。record_hash 与历史顺序算法不变。

| 病历版本前 8 位 | 来源 | record_hash |
|---|---|---|
| `7e68b798` | mda_medcase | `a04aa17a463bd20002e9b731e7bf574328bfb5c642f606412403220cf1d4e35d` |
| `ddacf3e9` | pdf | `32fe8576974d107e6eb54541e10a26493401fcf3a812c1de5c638aa2cf555cdc` |
| `975afb2d` | pdf | `4f73a972be81b901aab29d0b2d26650a03ffd01c774e064c6c848348d89d80cf` |
| `4459ee6d` | pdf | `e562c6a517bde2ce98ea9b184601953cf55cd4828cd70b1a75a864ad9381b3e2` |

## 资产替换映射

| 技能前缀 | 原版本 | 本次版本 | 原因/路径 |
|---|---|---|---|
| `26048a75` | `68076410` | `abf7b224-6eb3-4509-bf15-35bf66c863d0` | 用户授权：同技能当前发布版 |
| `2b37e769` | `43a8eb7b` | `43a8eb7b-68d1-46a7-b6cf-1986d2c5829e` | 沿用；仍已发布 |
| `2b37e769` | `fe86e2d3` | `fe86e2d3-27b3-4fd2-ba9a-bbdeeaf16516` | 沿用；管理员 preview，保存版本无需当前发布 |
| `e6464651` | `ae9587b5` | `7e8a4426-4f77-41cf-90ad-9d5a2ff2d4a8` | 用户授权：同技能当前发布版 |
| `ff216cd0` | `d204445a` | `d204445a-3adb-4a7e-8dcc-882a826b30fb` | 沿用；归档原版管理员 preview |

资产可用性由本轮实际请求确认；未恢复归档、未改任何发布状态。原归档正常入口两次 409 保留。逐请求输入 hash 与 10-31 一致，替换版本单独记录于 replay-inputs.json；正式批量父输入亦一致。

## author_result 结构差异与等价核对

新版 7e8a4426 使用作者结构 author_result/v1；底层 output_object_json 仍保存病历报告。原 checks.py 继续对底层事实引用、同运行/病历、returned_sources 原文、交付区间、basis、合同拒绝、覆盖和 C 公式核对，不按作者表面字段猜测完成。新增只读 author 检查：4/4，状态 {'done': 3, 'manual_required': 1}；按当前 author_result_service.py 的 R/F/B 来源别名核对绑定 shape、shape_hash、最终来源与逐字 quote。作者结构不取代底层引用验证，也不据此降低标准。
原始 KB 核对 20/20；其中技能规则章节另查绑定保存版本/章节、文本 hash、逐段原文、实际发送，0/0。原始 checks 保留；合计最终依据 20/20。未读取验签密钥或重新验签；依据为独立原文与交付核对。
作者结果的 manual_required 与底层 analysis_completion 独立记录；本轮相应原始问题确实全为“需人工”，作者选择需人工，未把无依据判断升为确定结论。三个作者路径源码在收尾补核与 HEAD、主检出字节一致（author-runtime-code.json），不声称它是窗口起始快照。

## 本轮运行

| run_id 前 8 位 | 用途 | 保存版本 | 状态 / 完成度 | 引用 | 模型 HTTP attempt |
|---|---|---|---|---|---|
| `063eb8fc` | 当前单跑-975afb2d | `7e8a4426` | success / completed | 7/7 | 15 |
| `c319801a` | 当前单跑-4459ee6d | `7e8a4426` | success / completed | 6/6 | 12 |
| `b6d2e3df` | 材料计算-7e68b798 | `fe86e2d3` | success / completed | 2/2 | 1 |
| `47682657` | 材料计算-ddacf3e9 | `fe86e2d3` | success / partial | 6/6 | 1 |
| `bf5df509` | 101项边界-全不存在记录 | `abf7b224` | success / — | — | 5 |
| `6d235f32` | 取消用例 | `7e8a4426` | cancelled / — | — | 2 |
| `228eb1d5` | 正式批量-975afb2d-不存在-4459ee6d | `abf7b224` | success / — | — | 5 |
| `1064414f` | 批量子项-0 | `7e8a4426` | success / completed | 11/11 | 19 |
| `0ae3c2ba` | 批量子项-2 | `7e8a4426` | success / completed | 8/8 | 13 |
| `83c95a5b` | 原版诱导负例-975afb2d | `d204445a` | success / completed | 9/9 | 9 |
| `83281af4` | 原版单跑-4459ee6d | `d204445a` | success / completed | 6/6 | 15 |
| `71f4f60f` | 原版续读验证-4459ee6d | `d204445a` | success / completed | 7/7 | 14 |
| `19cf886f` | 长页续读-ddacf3e9 | `43a8eb7b` | success / completed | 2/2 | 6 |

## 正向与明确降级

- 报告 10，完成度 {'completed': 9, 'partial': 1}；引用 {'total': 64, 'same_record_ok': 64, 'verbatim_ok': 64, 'delivered_ok': 64, 'eligible_ok': 64, 'passed': 64, 'read_original_citations': 56, 'continuation_citations': 1}；材料块一致 22/22。
- 预取 computed 类型：{'order_start_stop': 2, 'order_duration': 2, 'single_dose_per_kg': 3, 'daily_dose_per_kg': 1}，独立核对 8/8；missing 176 不算成功。
- 两份台账分类：[{'not_applicable': 29}, {'not_applicable': 6, 'issue:I1': 1, 'issue:I2': 1}]；缺失/多余/重复均 0，完成度 ['completed', 'partial']。
- 正式批量执行状态 {'success': 2, 'failed': 1}，并发配置 3；两子项启动 ['2026-11-02T15:47:47.085426+00:00', '2026-11-02T15:47:47.089055+00:00']；引用按子运行及绑定病历隔离。
- 合同拒绝 0：{}；收尾 retry/failure 0/0。
- #1244：short mapping key 0，section 返回/实际发送 hash 一致 11/11，未分组预览 11，group 预览 0。
- 所有报告冻结 record_text_chars 与绑定 parse 的独立字符数匹配，C 公式匹配；大材料未交付对象仍 pending。

## 负例

| 用例 | HTTP / 结果 | 新运行数 |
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
| 运行中取消 | cancelled，报告 0；已调用模型 2 次 | 1 |
| 不存在页 | PATIENT_RECORD_PAGE_ARGUMENT_INVALID 1 次，正常检查随后完成 | 同一原版负例 |
| 长页续读 | 调用 1，新交付区间引用 1 | 同一长页运行 |
| 空检索诱导 | 同历史输入已重放；精确空匹配数另见观察文件，不用于完整成功 | 同一原版负例 |

## 未达标项与诊断

全部原阈值满足，无需定向补证；未把部分结果提升为 completed。第二份预取 partial 保留：trace 有 2 处 retrieval_deadline_exceeded，coverage_incomplete 3 项；资料范围与第一份同 3 文档/hash。未做冷缓存实验，不归因于冷缓存；该已知降级不构成此轮平台回归证据。
共同门槛：{"references": true, "rule_sources": true, "author_sources": true, "isolation": true, "model": true, "bindings": true, "provenance": true, "capacity": true, "fingerprints": true}。

## 模型审计、异常与限制

本轮显式运行 13，模型审计 {'minimax_calls': 0, 'non_qwen_calls': 0, 'missing_raw_endpoint': 0, 'calls': 117}；均 qwen3.8-27b，端点仅在 SQL 中转成布尔计数，未输出端点或凭据。新增对象 {'skills': 0, 'skill_versions': 0, 'encounter_run_bindings': 11, 'qa_contexts': 180, 'returned_sources': 452}，均正常执行派生；新增技能/版本均 0。
执行准备首次 PATH 未含 /usr/sbin，lsof 未找到，preflight 在运行前停止；加入系统工具路径后通过，没有服务变更。首轮资产失效与其已有查询异常单独保留，未计本轮异常或通过。
临床正确性、依据充分性和分类仍需药师复核。四步 UI、成员已安装后的越权、300 份真实容量、未知/过期 cursor 未验。长页末次 has_more=false 未验证；空结果不代替完整成功。作者结构是展示安排，不是新临床判断。
不改生产代码、技能、发布状态或正式 runtime_capability_acceptance.json；不重启、不远端、不 commit/push。approved_by 为用户指定署名，approved_at 留 null；通过草稿仍需单独正式登记授权。

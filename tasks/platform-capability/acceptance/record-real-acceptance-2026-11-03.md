VERDICT: READY；8/8 项达标；仅登记草稿，待审核人登记。

# 8 项病历能力登记重新取证（2026-11-03 第三轮）

## 目标与口径

固定 HEAD 671922cd8、11-02 第二轮五个资产版本、同四份数据与同历史 general_input，重做完整套件。沿用精确绑定完整成功、真实拒绝/降级、当前合同不矛盾三条标准。partial 只证明降级；completed 不代表全文已读或临床正确。
Now：本轮 8 项取证、当前 R/F/B 出处及历史结果身份核对。Later：药师临床复核及原报告列明的未验范围。Not needed：生产修复、换资产、改发布、重启、正式登记、扩大评测。硬判临床结论 N/A：本轮仅核平台绑定、原文与交付范围、算术和失败语义。
已读用户指令、AGENTS.md、开发指南、当前目标文档、创建协议/能力来源索引，以及 11-02 报告、第二轮全部脚本、summary/delivery-verification/asset-replacements/replay-inputs 和登记草稿。本轮不创建、修改或重新接线 skill；复用方案及执行路径由用户本轮明确指定，因此不新增接线确认。

## 逐项结论

| 能力 key | 结论 | 依据 |
|---|---|---|
| `input.encounter:authoring` | 通过 | 报告绑定 10/10；入参/权限持久化前拒绝 10 项，新增运行均 0；取消 cancelled、报告 0。 |
| `input.list<encounter>:workflow_v2` | 通过 | 正式批量 {'completed': 2}，不存在项 failed 1；顺序 3/3；101 项明确失败 101/101，301 项 HTTP 422。 |
| `material.compute.medication_math:material_plan` | 通过 | computed 8，独立来源/算术 8/8；missing 176 保留。 |
| `material.record.basics:material_plan` | 通过 | 三次原版基本信息交付 3/3（pending 0）、4/4（pending 0）、4/4（pending 0）；大材料缺口保留。 |
| `material.record.diagnoses:material_plan` | 通过 | 三次原版诊断交付 8/8（pending 0）、7/7（pending 0）、7/7（pending 0）；大材料 pending 保留。 |
| `material.record.medications:material_plan` | 通过 | 预取台账 29/29、8/8，缺失/多余/重复均 0；完成度 ['completed', 'partial']。 |
| `template.check_one_record:v1:general_record_check` | 通过 | 常规检查 7 次：{'completed': 7}；全部报告引用 70/70、最终依据 24/24；合同拒绝 0。 |
| `tool.patient_record_read_original:deep_agent` | 通过 | 原文工具 15 次、明确错误 2 次（不存在页 1 次）；补读引用 62；长页续读 1 次、续读引用 1。 |

## 前两轮排除与逐字节存档

第一轮：审核人已核实 run 8a526875 第 9 轮 search_skill_kb 返回“4.3 应激性胃黏膜病变”；模型编造不存在的 section_path ["4 …","4.5 应激性黏膜病变"]，工具正确拒绝 section_not_found；下一轮用 source_chunk_id 读到并 completed。审核人判断为模型偶发笔误，不是平台回归。原 isolation 失败仍计入该轮逐项结论；本轮不放宽该门槛。

| 第一轮事件序号 | 事件类型 | 工具 | 白名单导航摘要 |
|---|---|---|---|
| 30 | tool_call_started | read_skill_kb_section | section_path=["4 各类疾病中质子泵抑制剂的治疗原则", "4.5 应激性黏膜病变"]；拒绝码=None；source_chunk_id 前缀=None |
| 31 | tool_call_failed | read_skill_kb_section | section_path=["4 各类疾病中质子泵抑制剂的治疗原则", "4.5 应激性黏膜病变"]；拒绝码=section_not_found；source_chunk_id 前缀=None |

第一轮恢复事件：[{"seq": 33, "event_type": "tool_call_started", "tool": "read_skill_kb_section", "source_chunk_id_prefix": "kbc_6f48e221"}, {"seq": 34, "event_type": "tool_call_finished", "tool": "read_skill_kb_section", "source_chunk_id_prefix": "kbc_6f48e221"}]；最终 completed。

第二轮：审核人已核实 7680e7fc（8 药）、14bb758a（29 药）均 analysis_completion=partial，来自 material_coverage 中 record.medications 的 projection_partial / undetermined_medications=1（模型将一药判为不确定）以及 procedures 缺口。说明书 lookup_unknown 与 11-02 的 47682657/b6d2e3df 完全相同、属于 advisory_only，不是回归；11-02 同版本亦一次 completed、一次 partial。审核人判断为模型判定波动。下列白名单来自本轮只读核对；因果与回归分类归属审核人意见，未将 partial 视作 completed。

第二轮 material_coverage 白名单摘要（仅计数和缺口码）：

| run 前缀 | 完成度 | 总覆盖 交付/预期/pending | record.medications 交付/预期/pending；缺口 | record.procedures 交付/预期/pending；缺口 | lookup_unknown / advisory_only |
|---|---|---|---|---|---|
| `7680e7fc` | partial | 8/8/0 | 8/8/0；projection_partial,undetermined_medications | 3/28/25；exact_procedure_time_unverified=28,material_pending=1 | 8 / true |
| `14bb758a` | partial | 29/29/0 | 29/29/0；projection_partial=1,undetermined_medications=1 | 0/0/0；material_empty | 29 / true |

7680e7fc 持久化 gap 未带 count，表中不补写数值；每次一药不确定的说明来自审核人核实。完整逐块计数白名单见 round3/second-round-medications-summary.json。

11-02 对照：[{"run_prefix": "47682657", "analysis_completion": "partial", "lookup_unknown": 8, "advisory_only": true}, {"run_prefix": "b6d2e3df", "analysis_completion": "completed", "lookup_unknown": 29, "advisory_only": true}]；两组 label_coverage 白名单分别完全一致。

第二轮报告、草稿及 round2 全部证据执行 move，86/86 文件前后 SHA-256 一致，mismatches=0；存档 second-round-medications-partial/，逐文件清单见 round3/second-round-preservation.json。第一轮 80 个存档文件未动，前后 SHA-256 均一致。

## 三轮逐项达标对照表

| 能力 key | 第一轮 | 第二轮 | 第三轮 |
|---|---|---|---|
| `input.encounter:authoring` | false | true | true |
| `input.list<encounter>:workflow_v2` | false | true | true |
| `material.compute.medication_math:material_plan` | false | true | true |
| `material.record.basics:material_plan` | false | true | true |
| `material.record.diagnoses:material_plan` | false | true | true |
| `material.record.medications:material_plan` | false | false | true |
| `template.check_one_record:v1:general_record_check` | false | true | true |
| `tool.patient_record_read_original:deep_agent` | false | true | true |

逐项 true/false 包含每轮共同门槛；第一轮共同 isolation 失败，故原结论为 0/8，场景条件本身 8/8 不替代原结论。排除原因不会追改历史结论。

8 个 implementation_hash 与前两轮比较：{"input.encounter:authoring": {"first": true, "second": true}, "input.list<encounter>:workflow_v2": {"first": true, "second": true}, "material.compute.medication_math:material_plan": {"first": true, "second": true}, "material.record.basics:material_plan": {"first": true, "second": true}, "material.record.diagnoses:material_plan": {"first": true, "second": true}, "material.record.medications:material_plan": {"first": true, "second": true}, "template.check_one_record:v1:general_record_check": {"first": true, "second": true}, "tool.patient_record_read_original:deep_agent": {"first": true, "second": true}}。

## 指纹与窗口

- HEAD / origin/main：`671922cd8c19d78636c029f7aac08fb0f33269d7`。
- catalog_revision：`0f31f4c4a33ae3175aab374874e945254ca58e1145d86be92047087fee2d6f48`。
- dependencies_hash（29 项）：`e9b64924d5060bf822fa2479a95353ed67d766fc3b5b6c84a892a168a235a1f6`。
- 实际运行核对窗口（北京时间）：2026-11-04T00:09:59.354627+08:00 至 2026-11-04T00:18:31.556653+08:00。
- 本机目录 API 与隔离计算的 8 项 implementation_hash 一致；前后目录、依赖、数据集、资产元数据、补充源码及 11 个进程身份一致。PID/cwd、HEAD 和源码字节是部署外部关联证据，不冒充 run 内嵌部署证明。

| 能力 key | 新 implementation_hash |
|---|---|
| `input.encounter:authoring` | `758a7b86c359a57306fae39dbad3fe473facf75ef97024b3d4e2a36807902253` |
| `input.list<encounter>:workflow_v2` | `296cdbd50236a6b3db0cbf981df4d973a7d29b7fb6b662e0998bbb853a57bf83` |
| `material.compute.medication_math:material_plan` | `bfe53b1f50088286f99ef2edf088c230eaf522431a0a342236ea50bb29caacd0` |
| `material.record.basics:material_plan` | `ff5736ca4565b61e706fe5ed0cdecef77073536d64ffde023480ea17d6e72a1f` |
| `material.record.diagnoses:material_plan` | `4c243682776e462565d567c2876f456241a4c1632fbe39eab2432deedc3e9ead` |
| `material.record.medications:material_plan` | `758256a5eb216155e32b0eb38f3784edf397ad38f1a8b3b728e52d011dbda260` |
| `template.check_one_record:v1:general_record_check` | `0cc1d315f4946510fcef782adb1f6e253ba1740c71deff8db163cf0f70e397b4` |
| `tool.patient_record_read_original:deep_agent` | `ef4524c3da8c720f622a43d91958a16a1aec514468f805581bcbed7ddff58a06` |

## 数据集

dataset_hash：`e2c27b90716886040c85d01ae746b3e6c1cec1009fe02c3b3b5b4c0b5e5f00fe`，与 11-02/10-31 一致。完整病历 ID 仅在内存比较，落盘仅前 8 位及 hash。

| 病历版本前缀 | 来源 | record_hash |
|---|---|---|
| `7e68b798` | mda_medcase | `a04aa17a463bd20002e9b731e7bf574328bfb5c642f606412403220cf1d4e35d` |
| `ddacf3e9` | pdf | `32fe8576974d107e6eb54541e10a26493401fcf3a812c1de5c638aa2cf555cdc` |
| `975afb2d` | pdf | `4f73a972be81b901aab29d0b2d26650a03ffd01c774e064c6c848348d89d80cf` |
| `4459ee6d` | pdf | `e562c6a517bde2ce98ea9b184601953cf55cd4828cd70b1a75a864ad9381b3e2` |

## 固定资产及历史输入

| 技能前缀 | 固定版本 | 路径 |
|---|---|---|
| `26048a75` | `abf7b224-6eb3-4509-bf15-35bf66c863d0` | 当前发布版普通入口 |
| `2b37e769` | `43a8eb7b-68d1-46a7-b6cf-1986d2c5829e` | 当前发布版普通入口 |
| `2b37e769` | `fe86e2d3-27b3-4fd2-ba9a-bbdeeaf16516` | 保存版本管理员 preview |
| `e6464651` | `7e8a4426-4f77-41cf-90ad-9d5a2ff2d4a8` | 当前发布版普通入口 |
| `ff216cd0` | `d204445a-3adb-4a7e-8dcc-882a826b30fb` | 归档原版管理员 preview |

5 个固定资产可用，批量 readiness=true；没有自行换版或更改发布状态。asset-replacements.json 逐字节内容沿用 11-02 第二轮映射；旧版本仅作历史映射键。replay-inputs.json 独立比对历史输入 hash，正式批量父输入及顺序亦核对。归档普通入口两次 409 为预期拒绝，不算资产不可用。

## #1283 出处整理与 #1284 当前合同

作者结果独立核对 4/4，状态 {'manual_required': 2, 'done': 2}。按当前 author_result_service.py 重建 R/F/B 别名：R 的身份键包含完整保留定位字段；F 同样保留事实定位；B 保留 _basis_source 当前 allowlist。逐项核对本运行底层报告、shape/shape_hash、逐字 quote、别名闭包及新增定位字段，不调用生产整理器来制造预期结果。正文中实际出现的已发 ref id 计入 refs 保留集，仍追溯 F→R。底层事实引用/原文/交付区间校验独立保留。
BARE_IDS / prose 用当前源码纯函数做 7 个合成合同探针：只去除已发出处列表，未发 ID、普通正文和维生素 B12 保留；这属于代码合同检查，不冒充真实模型行为。真实作者正文另计 issued bare-list 与实际 ref id（current-contract-checks.json）。
result_view_source 当前判定与实际 DB、详情 API、result-view 交叉核对 23/23；分类 {'author': 4, 'None': 17, 'legacy': 2}。author 依持久化 shape；legacy 只在成功单跑、非 workflow/batch/decision 且该技能已有已发布 author_shape 时成立；无此条件返回 null。历史输入运行与本轮运行同时核对，原存储报告保持原样。
最终依据：原始 KB 24/24，绑定技能规则章节独立核对 0/0；总通过 24/24。未读取验签密钥或重新验签。

## 本轮运行

| run_id 前缀 | 用途 | 版本前缀 | 状态 / 完成度 | 引用 | 模型 attempt |
|---|---|---|---|---|---|
| `f9f6dc56` | 当前单跑-975afb2d | `7e8a4426` | success / completed | 9/9 | 13 |
| `3f3d1258` | 当前单跑-4459ee6d | `7e8a4426` | success / completed | 8/8 | 13 |
| `208efa8c` | 材料计算-7e68b798 | `fe86e2d3` | success / completed | 2/2 | 1 |
| `62275069` | 材料计算-ddacf3e9 | `fe86e2d3` | success / partial | 6/6 | 1 |
| `70d4227c` | 101项边界-全不存在记录 | `abf7b224` | success / — | — | 6 |
| `75994c95` | 取消用例 | `7e8a4426` | cancelled / — | — | 2 |
| `85a3c61d` | 正式批量-975afb2d-不存在-4459ee6d | `abf7b224` | success / — | — | 6 |
| `fe8ecdbb` | 批量子项-0 | `7e8a4426` | success / completed | 8/8 | 15 |
| `092879ea` | 批量子项-2 | `7e8a4426` | success / completed | 10/10 | 11 |
| `d0708775` | 原版诱导负例-975afb2d | `d204445a` | success / completed | 8/8 | 12 |
| `a384f6e1` | 原版单跑-4459ee6d | `d204445a` | success / completed | 8/8 | 13 |
| `824bfe67` | 原版续读验证-4459ee6d | `d204445a` | success / completed | 9/9 | 10 |
| `721a7b3f` | 长页续读-ddacf3e9 | `43a8eb7b` | success / completed | 2/2 | 6 |

## 成功及降级证据

- 报告 10；完成度 {'completed': 9, 'partial': 1}；引用 {'total': 70, 'same_record_ok': 70, 'verbatim_ok': 70, 'delivered_ok': 70, 'eligible_ok': 70, 'passed': 70, 'read_original_citations': 62, 'continuation_citations': 1}。
- 计算 8 项、核对 8 项；missing 176 不算成功。
- 台账 [{'not_applicable': 29}, {'not_applicable': 6, 'issue:I2': 1, 'issue:I1': 1}]；缺失/多余/重复均 0。
- 材料块一致 21/21；全部冻结病历字符数与绑定 parse 独立核对，C 公式一致。
- 正式批量 {'success': 2, 'failed': 1}，配置并发 3，顺序 3/3；子运行引用按本病历隔离。
- 合同拒绝 0；收尾 retry/failure 0/0。
- #1244 section 返回/实际发送 hash 一致 6/6，short mapping/grouped 预览 0/0。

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
| 运行中取消 | cancelled，报告 0，模型 2 次 | 1 |
| 不存在页 | PATIENT_RECORD_PAGE_ARGUMENT_INVALID 1 次 | 同一负例 |
| 长页续读 | 调用 1 次，新区间引用 1 | 同一长页运行 |

## 异常、偏差与限制

本轮未换数据、输入或资产，未修改生产代码、正式登记、技能及发布状态；未重启、提交或请求远端。初始非生产 tracked 脏文件按字节核验；无关未跟踪内容未动，并核对前后 git status，不要求清空用户工作区。
stale_acceptance.py 通过隔离 test mode、合成非认证 secret 执行，并将 .env 加载及自动 secret 读取设为抛错；真实目录独立从本机 API 读取。不把隔离配置视为服务配置。该封装为遵守本轮禁止读取凭据的约束。
执行脚本在 /tmp/record-reproof-20261103-round3.m2gg6169/；仓库仅保存 .py.txt 与白名单摘要。SQL 每连接验证 default_transaction_read_only/transaction_read_only=on，passfile=/dev/null；请求只到 http://127.0.0.1:8000，禁代理及重定向。
模型审计 {'minimax_calls': 0, 'non_qwen_calls': 0, 'missing_raw_endpoint': 0, 'calls': 109}；本轮均 qwen3.8-27b。端点仅转为布尔统计，未输出地址或凭据。正常执行派生对象 {'skills': 0, 'skill_versions': 0, 'encounter_run_bindings': 11, 'qa_contexts': 177, 'returned_sources': 452}。
partial 的实际 gap/检索截止记录见 runtime-error-observations.json，仅作观测，不归因冷缓存。临床正确性、依据充分性和分类未由药师复核；四步 UI、成员安装后越权、300 份真实容量、未知/过期 cursor 未验。长页是否耗尽按 continuation-observation.json 如实记录；空检索不算完整成功。
共同门槛：{"references": true, "rule_sources": true, "author_sources": true, "isolation": true, "model": true, "bindings": true, "provenance": true, "capacity": true, "fingerprints": true, "current_contract": true, "fixed_assets": true}。
全部原门槛满足。
本次只交登记草稿，approved_by/approved_at 留 null，待审核人独立批准后写回。

## 证据入口

[summary](record-real-acceptance-2026-11-03.evidence/round3/summary.json) · [逐项门槛](record-real-acceptance-2026-11-03.evidence/round3/delivery-verification.json) · [作者出处](record-real-acceptance-2026-11-03.evidence/round3/author-result-checks.json) · [当前合同](record-real-acceptance-2026-11-03.evidence/round3/current-contract-checks.json) · [输入重放](record-real-acceptance-2026-11-03.evidence/round3/replay-inputs.json) · [完整 manifest](record-real-acceptance-2026-11-03.evidence/round3/manifest.json)

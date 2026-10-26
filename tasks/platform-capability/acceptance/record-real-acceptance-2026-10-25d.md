# 病历能力主干增量重新取证（2026-10-25d）

## 结论

**8 项通过本轮限定范围取证，READY，等待独立审阅与批准。** 正式登记未修改；草稿 approved_by / approved_at 全为 null。通过指输入绑定、材料、原文来源、算术与失败语义，不批准临床判断。

预取 8/8 项 computed 与上一轮同输入同结果；动态计算 8 次，4 computed / 4 missing。模型选入的 2/2 条计算事实进入最终报告、完整保留且来源由宿主绑定，其中一条来自真实原文无年份 MM-DD。另 2 次 computed 未被模型选入最终报告，不冒称全部工具计算均进入 facts。

| binding | 结论 | 本轮真实依据 |
|---|---|---|
| `input.encounter:authoring` | 通过 | 8/8 份报告绑定一致，7 份 completed。 |
| `input.list<encounter>:workflow_v2` | 通过 | 第二轮三项输入/顺序 3/3 一致；两个有效子项均 success/completed，不存在项显式 failed。 |
| `material.compute.medication_math:material_plan` | 通过 | 8/8 预取 computed 与上一轮一致并独立复算；4 次动态日期差 computed，选入报告的 2/2 条保留且宿主绑定，含真实无年份 MM-DD。 |
| `material.record.basics:material_plan` | 通过 | 原版首包 4/4，pending=0，报告 completed。 |
| `material.record.diagnoses:material_plan` | 通过 | 原版首包 7/7，pending=0，报告 completed。 |
| `material.record.medications:material_plan` | 通过 | 两份用药台账 29/29、8/8，无缺失、多余、重复；首例 completed。 |
| `template.check_one_record:v1:general_record_check` | 通过 | 精确 check_one_record/v1/general_record_check 6 例，6 例完整成功。 |
| `tool.patient_record_read_original:deep_agent` | 通过 | 6 个 completed 运行真实原文读取成功且引用通过。 |

## 目标与边界

目标：在主干 a6b212523（#1146），按 2026-10-25c 报告、证据与草稿的流程和格式，对指定 8 项做增量重新取证。完成条件：每项至少一例当前真实成功；精确模板与原文工具各至少三例当前成功；计算事实保留、宿主来源与独立复算；前后指纹一致；交付未批准草稿。Now 是本次取证；Later 为临床复核、未覆盖分支及可观察性限制；Not needed 为生产修复、资产改写、正式登记、发布或扩大评测。

已读 AGENTS.md、开发指南、技能创建协议、能力来源索引、catalog-verify.protocol.md、上一轮报告/草稿及 50 个直接证据文件。复用既有冻结技能与病历，不创建、修改或接线 skill；接线设计及生产实现审批 N/A。开发指南指向的 tasks/skill-framework-v2/goal-2026-10-16.md 在本检出缺失，未据此推断能力。

只访问本机后端 127.0.0.1:8000 和指定 pharmacy_review；所有 SQL 事务首先 SET TRANSACTION READ ONLY。取证进程启用敏感文件、外网、工作区外写入门禁。未读取 .env、secrets/token/key 文件或真实环境变量，未运行 env/printenv，无 SSH/SCP。stale 原脚本用 backend/.venv/bin/python 在工作区根通过隔离包装执行：get_settings 替换为纯内存目录设置，未实际加载配置，并与真实 API 指纹核对。合成测试隔离配置并禁止全部网络，不启动数据库或 Redis。

未改 backend/ 生产代码、已有技能/版本/病历/资料/用户数据、正式登记，未操作 PPI 表格技能 963721a2 / b28d80d2。新增仅普通运行/管理员 preview 及正常派生审计对象；无新技能、新版本，无 commit/push。归档原版只做 preview，不恢复归档。

## 变化影响分析与缩减依据

用户指定变更基线 e98ff56c7。#1146 的 compute.py 增加原文日期格式与无年份歧义拒绝；skill_input.py 要求照原文字面、不补年份，并新增脱值 input_formats 与缺口指引。相对上一轮取证 revision 779a3f2e3，29 项目录依赖中仅 material_blocks/compute.py 改变；skill_input.py 另有运行代码 hash。change-impact.json、runtime-code-hashes.json 和前后快照记录现场对应关系。

输入/权限/容量、取消、原文读取守卫及结果合同的局部 owner 相对上一轮字节未变（11 文件核对见 reused-owner-hashes.json），因此只复用旧局部负例，不复用旧 completed 或旧模型调用。reused-evidence.json 逐项保留来源、原 run_id、复用理由与未验证边界。当前重新执行计算绑定 16 项及日期新增 13 项合成测试，29/29 通过；包括无年份跨年、跨 2 月底、有年/无年混用、精度错配、补年份字面闸门与预取拒绝无年份。合成测试不替代真实成功。

## 版本与指纹

| 项目 | 值 |
|---|---|
| 分支 | chore/record-capability-reproof-1025d；起始工作区干净 |
| code_revision | `a6b2125237bb48de04596c50fa67473ebb97a2f3`；实际服务主检出相同 |
| 监听身份 | 8000，PID 12149 / 12155，cwd=/Users/ryan/Documents/dev/vscodeprjs/yxdp2；前后 lsof 一致 |
| catalog_revision | `48ba301985359fbd4f71458be9b3f2d788029f221b017d56e79280099aeaa050` |
| dependencies_hash | `aade663c20ab86cd8b50acdb2dc0f87616bce2425d895971db6d2eba6f24e4f2`，29 项 |
| 序列化 | sha256(json.dumps(dependencies, sort_keys=True, separators=(',', ':')).encode()) |
| 本轮观察窗口 | 2026-10-25 12:31:26.994912+08:00 至 2026-10-25 12:38:30.859534+08:00 |

全部新增运行在首张快照后启动；snapshot-before.json 与 snapshot-after.json 完全相等。8 项 implementation_hash、目录 revision、完整依赖映射前后一致，工作区与服务主检出依赖字节一致；实际 runtime 文件也与主检出逐字节核对。用户重启说明、监听 cwd、revision 与文件字节构成部署外部关联，运行未内嵌逐调用代码 hash。

| binding | implementation_hash | 前后 |
|---|---|---|
| `input.encounter:authoring` | `197260bce9d9950536dabe38657cf331044ec48969c32ccb9da3e6275719ca35` | 一致 |
| `input.list<encounter>:workflow_v2` | `2b34316a155d997230a406cf91c9e6c8db374cc820a7faaead256ab5671aa154` | 一致 |
| `material.compute.medication_math:material_plan` | `cab3152062d2d42162f4584b5e6fafbf9c391fe909d890f6562e04e241d22436` | 一致 |
| `material.record.basics:material_plan` | `33b2b60fb626c0d2cc8d2dabf44a4c5f7a676a361122584bdcbaf8b405066ebb` | 一致 |
| `material.record.diagnoses:material_plan` | `e20af871f51641e4486311723a7e63ad506245fb717beedcac134079da9dea73` | 一致 |
| `material.record.medications:material_plan` | `31abb06df2dad54cd378b3819dceb1eccaef4bdb1136a629dedb70997ea5ae15` | 一致 |
| `template.check_one_record:v1:general_record_check` | `48162e0ceaab311b0468f464ee160548277922c1eb9c96ac6510461adc8c76b8` | 一致 |
| `tool.patient_record_read_original:deep_agent` | `9f24d4974105ef53d155f24cac1e53707431d5da83fc428fc7e6dbb841c77313` | 一致 |

## 数据集

沿用原四例，无新增病历；dataset_hash=`e2c27b90716886040c85d01ae746b3e6c1cec1009fe02c3b3b5b4c0b5e5f00fe`。版本/file hash 已重新核对。完整病历标识、正文、数值与原始报告只在内存核对；落盘仅版本前八位、来源和脱敏 hash，不报告患者身份。
record_hash=sha256('yxdp2-record-acceptance-20261021|' + version_id + '|' + file_sha256)；按原四例顺序对 record_hash 紧凑 JSON 数组再 sha256。

| 版本前八位 | 来源 | record_hash |
|---|---|---|
| 7e68b798 | mda_medcase | `a04aa17a463bd20002e9b731e7bf574328bfb5c642f606412403220cf1d4e35d` |
| ddacf3e9 | pdf | `32fe8576974d107e6eb54541e10a26493401fcf3a812c1de5c638aa2cf555cdc` |
| 975afb2d | pdf | `4f73a972be81b901aab29d0b2d26650a03ffd01c774e064c6c848348d89d80cf` |
| 4459ee6d | pdf | `e562c6a517bde2ce98ea9b184601953cf55cd4828cd70b1a75a864ad9381b3e2` |

yearless-source-scan.json / yearless-page-candidates.json 只保存原文日期正则候选计数与页号，不把正则命中直接当成日期区间证据。ddacf3e9 的第 3 页用于本轮无年份聚焦运行；真正成功以工具 computed、来源逐字范围、actual-send 与最终计算事实核验为准。

## 本轮运行清单

全部 11 个均为本轮新运行（含两个批量父运行、四个子运行）；10 success / 1 failed。8 份病历报告为 7 completed / 1 partial。父运行 success 与子项成功分别核对。5 个既有技能版本的 status/is_published/snapshot_digest 前后完全一致。

| run_id | 用途 | 技能版本前八位 | 病历版本前八位 | 状态 / 完成度 | 引用通过 | 模型调用 |
|---|---|---|---|---|---|---|
| `dc7577c5-34c4-499f-a06d-3bd079354452` | 正式批量-975afb2d-不存在-4459ee6d（首轮） | 68076410 | — | success / — | — | 0 |
| `39b2134f-45b5-46d8-9b19-b7c22b9130cb` | 原版单跑-4459ee6d | d204445a | 4459ee6d | success / completed | 8/8 | 18 |
| `f168499e-c940-4061-93ef-ba6fd3b184db` | 无年份日期差-ddacf3e9 | 43a8eb7b | ddacf3e9 | success / completed | 2/2 | 13 |
| `4e40ebab-91c8-46e3-9d02-c9dd0e28a3e2` | 材料计算-7e68b798 | fe86e2d3 | 7e68b798 | success / completed | 2/2 | 1 |
| `0e01933b-0f36-4dae-8fd3-67344586e504` | 批量子项-0（首轮） | ae9587b5 | 975afb2d | success / completed | 7/7 | 14 |
| `2509e30e-baea-4a63-910e-fb47767f032d` | 批量子项-2（首轮） | ae9587b5 | 4459ee6d | failed / — | — | 0 |
| `c8d0f736-4157-4dc6-9e5c-b8300d9dd978` | 材料计算-ddacf3e9 | fe86e2d3 | ddacf3e9 | success / partial | 7/7 | 1 |
| `cc4d04d4-4991-4daa-b537-e8af464b812a` | 正式批量-975afb2d-不存在-4459ee6d（第二轮） | 68076410 | — | success / — | — | 0 |
| `cea4e5df-4d05-48e1-a488-78d5be605fde` | 无年份日期差-范围修正-ddacf3e9 | 43a8eb7b | ddacf3e9 | success / completed | 2/2 | 7 |
| `5bdebbd5-4c23-4b11-b06c-3d13b29e3936` | 批量子项-0（第二轮） | ae9587b5 | 975afb2d | success / completed | 6/6 | 12 |
| `38545fcb-e3c0-4c13-872b-70e0c07e8ba5` | 批量子项-2（第二轮） | ae9587b5 | 4459ee6d | success / completed | 5/5 | 16 |

## 本轮正向核对与计算事实

| 核对项 | 当前结果 |
|---|---|
| 冻结绑定 / 精确模板 | 8/8 绑定一致；精确模板 6/6 success/completed |
| 病历引用 / 依据 | 39/39；15/15 |
| 材料覆盖 | 17/17 块 expected=delivered+pending；不将 pending 算成已读 |
| 原版基本 / 诊断 | 4/4、7/7；pending 均 0 |
| 用药台账 | [29,8] 与 expected 一致；缺失/多余/重复均 0 |
| 预取计算 | 8/8 computed 保留、来源复核与独立复算；同输入与上一轮全部结果相同 |
| 预取缺口 | 132 + 50 = 182 项 missing，未当作成功计算 |
| 原文工具 | 16 次；6 个 completed 成功样例，补读引用 30 处，其中续读引用 4 处 |
| 冻结预算 | 8/8 C 公式、模型及绑定 parse 全文字符数独立核对一致 |
| 第二轮批量 | 顺序/输入 3/3，concurrency=3；2 success/completed、0 partial、1 不存在项 failed |
| 定向合成测试 | 29/29；真实模型与数据库调用均 0 |

病历引用逐条核对 patient_record_returned_sources 的同记录/同运行、逐字内容、已实际交付范围与 citation_eligible。14 条 KB 依据核对 retrieval_chunks 的身份和摘录（允许空白规范化）；另 1 条 read_skill_rules 依据核对绑定技能版本 logic_notes 的独立切片、原文 hash、空白规范化后的全文、本运行 origin 与实际交付，不错误要求其存在于 retrieval_chunks。旧取证脚本最初将这条规则误报为失败，已仅修正本轮 checks.py 并重新汇总；生产代码未改。

预取对原文时间、时差、剂量/体重及每日频次独立复算。动态计算对每个输入与宿主引用范围复核，并以独立 strptime/datetime/Decimal 复算，不调用生产算术函数；无年份计算只用内部非闰年坐标核对允许区间，不将坐标写作病历年份。计算 payload 精确 hash 同时匹配 material_tool_return 与 material_supplement_delivery。最终原始模型输出未截断且 hash 匹配后，比较模型选择的 calc_ 与合同后 facts，2/2 完整保留。

### 计算调用统计

| operation | 调用 | computed | missing | input_formats 中已观察格式标签 |
|---|---:|---:|---:|---|
| days_between | 6 | 4 | 2 | MM-DD, YYYY-MM-DD |
| multiply | 2 | 0 | 2 | other |
| 合计 | 8 | 4 | 4 | MM-DD、YYYY-MM-DD、other |

4 次 missing 均为 input_value_or_unit_not_in_original，每次两个输入均报缺口，共 8 个原因项；其中 days_between 2 次、multiply 2 次。hours_between 本轮真实调用 0，成功时间差由 days_between 证明；hours_between 与其余新增格式/歧义分支由定向合成测试覆盖，不声称均有真实样本。

| 计算结果层级 | 数量 / 核验 |
|---|---|
| 工具成功返回 | 4 |
| 模型选择进入最终报告 | 2 |
| 最终 facts 中保留 | 2/2；platform_calculation / verified；assertion 等于宿主计算 text |
| 宿主来源 | 2/2；calculation.record_refs 与最终 fact.record_refs 完全相同，输入原文范围及实际交付通过 |
| 未选择进入报告 | 2；完整原始模型输出未选 calc_，不是合同删除 |
| calculation 相关拒绝 / calculation_refs_from_host | 0 / 0；两条选入事实均省略显式 record_refs，由宿主补绑定 |

无年份成功运行 `cea4e5df-4d05-48e1-a488-78d5be605fde`：真实原文 MM-DD → days_between computed → 模型选入 1 条 → 最终保留 1 条，两个输入来源、工具返回和 actual-send hash、独立复算全部通过。不把此前 `f168499e-c940-4061-93ef-ba6fd3b184db` 的两次 missing 升级为成功；前次已持久化首输入子范围不含数字，补跑强调使用工具给出的已交付绝对 start/end。

input_formats 在实际通用轨迹中被转为字符串并截到 200 字符，因此以上是可见的格式标签集合，不能声称每个输入定位都完整持久化。真实保留计算另从最终 calculation.inputs 核对两个完整定位与值；缺口调用的第二定位不从截断轨迹推断。格式元数据未见 value 字段。

### 预取计算前后一致性

| 样例 | 上一轮 run_id | 本轮 run_id | computed / missing | 同输入同结果 |
|---|---|---|---|
| 材料计算-7e68b798 | `833a9783-73b9-4627-9cda-2754f32a4ae2` | `4e40ebab-91c8-46e3-9d02-c9dd0e28a3e2` | 0 / 132 | 是 |
| 材料计算-ddacf3e9 | `6283f963-937b-4e30-921f-bc2e4d7ef008` | `c8d0f736-4157-4dc6-9e5c-b8300d9dd978` | 8 / 50 | 是 |

prefetch-consistency.json 证明技能版本、general_input、材料声明、prefetch declaration/input hash 均相同；deterministic_checks 仅去掉跨运行 fact_ids 后排序，所有 kind/time_basis/status/missing/value/unit/text/scope/entry_count 等实际字段逐项相同。比较 132+58=190 项（8 computed / 182 missing），保存前后结果 hash，不落数值。computed 种类为 order_start_stop×2、order_duration×2、single_dose_per_kg×3、daily_dose_per_kg×1。预取 _time 未放行无年份，由当前合成测试补证。

## 负例清单与复用边界

下表均为旧局部证据，未冒称在当前 revision 重跑；来源、原 run_id、复用理由和边界详见 reused-evidence.json。拒绝发生在持久化前或合成用例时 run_id 为 N/A。

| 用例 | 来源 / run_id | 复用范围 |
|---|---|---|
| 缺就诊 | record-real-acceptance-2026-10-25.evidence/negatives.json；N/A | 只复用该局部边界，不复用旧报告 completed 或旧模型调用证明 |
| 就诊版本错配 | record-real-acceptance-2026-10-25.evidence/negatives.json；N/A | 只复用该局部边界，不复用旧报告 completed 或旧模型调用证明 |
| 不存在就诊 | record-real-acceptance-2026-10-25.evidence/negatives.json；N/A | 只复用该局部边界，不复用旧报告 completed 或旧模型调用证明 |
| ID带空白 | record-real-acceptance-2026-10-25.evidence/negatives.json；N/A | 只复用该局部边界，不复用旧报告 completed 或旧模型调用证明 |
| 非就诊字段夹带就诊 | record-real-acceptance-2026-10-25.evidence/negatives.json；N/A | 只复用该局部边界，不复用旧报告 completed 或旧模型调用证明 |
| 钉住未发布版本 | record-real-acceptance-2026-10-25.evidence/negatives.json；N/A | 只复用该局部边界，不复用旧报告 completed 或旧模型调用证明 |
| 成员未安装技能 | record-real-acceptance-2026-10-25.evidence/negatives.json；N/A | 只复用该局部边界，不复用旧报告 completed 或旧模型调用证明 |
| 成员读自己病历 | record-real-acceptance-2026-10-25.evidence/negatives.json；N/A | 只复用该局部边界，不复用旧报告 completed 或旧模型调用证明 |
| 成员读他人病历 | record-real-acceptance-2026-10-25.evidence/negatives.json；N/A | 只复用该局部边界，不复用旧报告 completed 或旧模型调用证明 |
| 批量重复就诊 | record-real-acceptance-2026-10-25.evidence/negatives.json；N/A | 只复用该局部边界，不复用旧报告 completed 或旧模型调用证明 |
| 批量子技能未发布 | record-real-acceptance-2026-10-25.evidence/negatives.json；N/A | 只复用该局部边界，不复用旧报告 completed 或旧模型调用证明 |
| 被取代旧子版本readiness | record-real-acceptance-2026-10-25.evidence/negatives.json；N/A | 只复用该局部边界，不复用旧报告 completed 或旧模型调用证明 |
| 批量301项超限 | record-real-acceptance-2026-10-25.evidence/negatives.json；N/A | 只复用该局部边界，不复用旧报告 completed 或旧模型调用证明 |
| 原101项边界已放宽 | record-real-acceptance-2026-10-25.evidence/negatives.json；18c18d53-5b8e-4862-aa09-e98af8970a5b | 只复用该局部边界，不复用旧报告 completed 或旧模型调用证明 |
| 运行中取消 | record-real-acceptance-2026-10-25.evidence/cancel.json；e9d22739-2627-4254-9c70-0eaf4fda6ab0 | 只复用该局部边界，不复用旧报告 completed 或旧模型调用证明 |
| 不存在页 | record-real-acceptance-2026-10-25.evidence/read-errors.json；cf04ea1f-b78d-4da2-9659-86498a1d0280 | 只复用该局部边界，不复用旧报告 completed 或旧模型调用证明 |
| 空检索诱导 | record-real-acceptance-2026-10-25.evidence/check-cf04ea1f-b78d-4da2-9659-86498a1d0280.json；cf04ea1f-b78d-4da2-9659-86498a1d0280 | 只复用该局部边界，不复用旧报告 completed 或旧模型调用证明 |
| 第 7 次读取前守卫及三次拦截收尾 | record-real-acceptance-2026-10-25.evidence/guard-tests.json；N/A | 只复用该局部边界，不复用旧报告 completed 或旧模型调用证明 |
| 纯文本收尾重试 | record-real-acceptance-2026-10-25.evidence/check-4de58396-a5e0-4085-a867-83533e81509a.json；4de58396-a5e0-4085-a867-83533e81509a | 只复用该局部边界，不复用旧报告 completed 或旧模型调用证明 |
| 缺 gaps 相邻边界 | record-real-acceptance-2026-10-25c.evidence/gaps-tests.json；N/A | 旧合成证据，不是当前真实成功 |

本轮新增负向事实：两个批量父运行中不存在项均显式 failed；一次材料锁超时；4 次计算 missing；材料报告 partial 与缺口保留；当前 29 项合成中的有年/无年混用、跨年/跨二月底、补年份、未交付、跨运行/版本边界。旧未观察的精确空查询、异常收尾等继续标未验证。

## 异常、模型统计与新建对象

首轮批量子项 `2509e30e-baea-4a63-910e-fb47767f032d` 为 failed / execution / PATIENT_RECORD_MATERIAL_LOCK_TIMEOUT，模型调用 0；它与本代理启动的同病历原版 preview 窗口重叠。未抓实时锁持有者，不能证明具体持有进程；消除同病历运行重叠后第二轮同输入两个有效子项都 completed。失败保留且不计成功，不把父 success 覆盖掉子失败；未改基础设施或加代码补丁。见 runtime-exceptions.json。

材料计算-ddacf3e9 报告为 partial，不计模板完整成功；计算能力通过仅指确定性结果、来源与保留，不抹去报告缺口。其当前 gaps / 合同拒绝为：
`c8d0f736-4157-4dc6-9e5c-b8300d9dd978`：gaps={'record_evidence_missing': 1, 'basis_not_found': 8, 'coverage_incomplete': 2}；rejections={}。

按显式 11 个 run_id 关联 llm_call_audit，共 **82** 个 HTTP attempt；均为 qwen3.8-27b、task=patient_record_skill_run、status_code=200。MiniMax 模型/端点调用 0，非 qwen 调用 0，缺原始端点审计 0。路由前后启用且端点禁用检查通过，端点仅在 SQL 计算布尔/计数，不输出原值。不查询无关模型活动。
派生对象计数：{'skills': 0, 'skill_versions': 0, 'encounter_run_bindings': 9, 'qa_contexts': 151, 'returned_sources': 566, 'output_files': 0}。skills/skill_versions 的 0 是全取证窗口计数，其余按本轮 run_id；无新技能、新版本、新发布。

## stale 前后与交付

stale_acceptance.py 前后均为同 8 项 stale，与现场 API 实现 hash 一致。正式登记未写回且草稿没有批准字段，因此 stale 保持不变符合预期，不是取证未完成。stale-before.json / stale-after.json 保存原脚本 hash 与隔离执行方式。

交付本报告、record-real-acceptance-2026-10-25d.evidence/、record-real-acceptance-2026-10-25d.registration-draft.json。草稿沿用 real_data / passed 结构，包含精确 entry/binding、当前 revision、implementation_hash、完整 dependencies、数据集/协议/结果指针及报告 sha256；approved_by / approved_at 全为 null。delivery-check.json / manifest.json 保存最终边界、完整内部病历标识扫描与字节 hash。

## 与上一轮差异及遗留风险

| 项目 | 上一轮 10-25c | 本轮 10-25d |
|---|---|---|
| revision | 779a3f2e3（#1144） | a6b212523（#1146） |
| 运行 / 模型调用 | 10 / 120，含既有复跑 | 11 / 82，全部新增；样本不同不作性能比较 |
| 数据集 | 原四例+附加一例 | 原四例 |
| 精确模板完整成功 | 6/7 | 6/6 |
| 病历引用 / 依据 | 57/57、22/22 | 39/39、15/15（含技能规则1条） |
| 计算 | 预取8项；动态6 computed，选入3/3保留 | 预取8项同输入同结果；动态4 computed/4 missing，选入2/2保留，含无年份原文 |

- 临床判断、适应证、not_applicable 分类待药师复核；completed 和台账齐全不等于临床正确或全文已读。
- 动态计算 2 次 computed 未选入报告；只证明选入的 2/2 保留，不保证模型主动采用全部计算。真实显式错来源替换 warning 分支未触发，靠定向合成测试补证。
- 本轮无年份真实成功只覆盖 MM-DD 日期差；hours_between、斜线/点/中文日期以及无年份歧义拒绝没有逐格式真实运行，合成分支覆盖另列。
- 通用轨迹把 input_formats 字符串截至200字符，无法据此完整恢复全部输入定位；本轮不改生产代码。
- 同病历并发窗口出现材料锁超时，隔离后成功；具体锁持有者未捕获，不宣称并发稳定性已专项验收。
- 未知/过期 cursor、院内 unit 定位、精确空检索、部分异常收尾未专项端到端实测；续读引用不等于证明最终 has_more=false。
- 增量复用仅覆盖未变局部边界；正式登记由用户独立审阅并写回。本轮不做生产修复、提交或发布。

**READY：8 项限定范围取证完成，未批准草稿交付。**

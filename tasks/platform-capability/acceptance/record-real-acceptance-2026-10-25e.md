# 病历能力主干增量重新取证（2026-10-25e）

## 结论

**8 项通过本轮限定范围取证，READY，等待独立审阅与批准。** 正式登记未修改；草稿 approved_by / approved_at 全为 null。通过指输入绑定、材料、原文来源、算术与失败语义，不批准临床判断。

预取 8/8 项 computed 与上一轮同输入同结果；动态计算 11 次，8 computed / 3 missing。模型选入 6 条，最终保留 6/6 条；其中 2 条有粘连日期时刻原文依据。另 2 次 computed 未被模型选入，不算合同删除。

| binding | 结论 | 本轮真实依据 |
|---|---|---|
| `input.encounter:authoring` | 通过 | 9/9 份报告绑定一致，7 份 completed。 |
| `input.list<encounter>:workflow_v2` | 通过 | 三项输入/顺序 3/3 一致；两个有效子项 success/completed，不存在项显式 failed。 |
| `material.compute.medication_math:material_plan` | 通过 | 预取 8/8 computed 同输入同结果并独立复算；动态 8 computed / 3 missing，选入 6/6 保留，含粘连原文。 |
| `material.record.basics:material_plan` | 通过 | 原版首包 4/4，pending=0，报告 completed。 |
| `material.record.diagnoses:material_plan` | 通过 | 原版首包 7/7，pending=0，报告 completed。 |
| `material.record.medications:material_plan` | 通过 | 两份台账 [29, 8] 与 expected 相等，无缺失、多余、重复；首例 completed。 |
| `template.check_one_record:v1:general_record_check` | 通过 | 精确模板 7 例，6 例完整成功。 |
| `tool.patient_record_read_original:deep_agent` | 通过 | 5 个 completed 运行原文读取成功且引用通过。 |

## 目标与边界

目标：在主干 6f3b8b8ab（#1148），按 2026-10-25d 报告、证据与草稿的流程和格式，对指定 8 项做增量重新取证。完成条件：每项至少一例当前真实成功；精确模板与原文工具各至少三例当前成功；计算事实保留、宿主来源与独立复算；前后指纹一致；交付未批准草稿。Now 为本次取证；Later 为临床复核及未覆盖分支；Not needed 为生产修复、资产改写、正式登记、发布或扩大评测。

已读 AGENTS.md、开发指南、技能创建协议、能力来源索引、catalog-verify.protocol.md、上一轮报告/草稿及 56 个直接证据文件。复用既有冻结技能与病历，不创建、修改或接线 skill；接线设计及生产实现审批 N/A。开发指南指向的 tasks/skill-framework-v2/goal-2026-10-16.md 本检出缺失。

只访问本机后端 127.0.0.1:8000 和指定 pharmacy_review；全部 SQL 事务首先 SET TRANSACTION READ ONLY。取证脚本进入后即用空白内存映射替换继承环境，拒绝敏感文件、外网和工作区外写入；未读取 .env、secrets/token/key 文件或真实环境变量，无 env/printenv、SSH/SCP。stale 原脚本用 backend/.venv/bin/python 在工作区根由隔离包装执行，get_settings 替换为纯内存目录开关，未调用实际配置加载，指纹另与真实 API 核对；合成测试拒绝全部网络并绕过统一测试数据库初始化。

未改 backend/ 生产代码、已有技能/版本/病历/资料/用户数据、正式登记，未操作 PPI 表格技能 963721a2 / b28d80d2；无 commit/push。新增仅普通运行、管理员 preview 及正常派生审计对象。归档原版和未发布材料版本只做 preview，不恢复或发布。

## 变化影响分析与缩减依据

#1148 相对用户指定 c1fe1ceea：compute.py 新增 datetime_written_in；仅 datetime 输入允许日期与时刻间任意或无空白、日期直接接时刻，保留数字边界；skill_input.calculate 仅 datetime 使用它，其他单位沿用原闸门。相对上一轮取证 revision a6b212523，29 项目录依赖只有 material_blocks/compute.py 改变，另有 skill_input.py 运行代码变化；见 change-impact.json 与 runtime-code-hashes.json。

11 个局部 owner 与上一轮字节一致，只复用其旧负例，不复用旧 completed 或旧模型调用。reused-evidence.json 保留原出处、run_id 与边界；reused-owner-hashes.json 记录当前核对。当前重跑计算绑定、日期格式/歧义与新增粘连/不借数字合成测试，31/31 通过，不能替代真实成功。

## 版本与指纹

| 项目 | 值 |
|---|---|
| 分支 | chore/record-capability-reproof-1025e；起始工作区干净 |
| code_revision | `6f3b8b8aba28323df009969dd213e4b42dcfd85c`；服务主检出相同 |
| 监听身份 | {"port": 8000, "pids": [38653, 38662], "cwd": {"38653": ["/Users/ryan/Documents/dev/vscodeprjs/yxdp2"], "38662": ["/Users/ryan/Documents/dev/vscodeprjs/yxdp2"]}}；前后相同 |
| catalog_revision | `92ecd12667213648ef5a8c1f423fabe76e97e52917a8bb8148cd0022f90a2261` |
| dependencies_hash | `9399d5ac4268d20a9661fdd99fba83fedb79e0247f50d56678494ceebed2c161`，29 项 |
| 序列化 | sha256(json.dumps(dependencies, sort_keys=True, separators=(',', ':')).encode()) |
| 本轮观察窗口 | 2026-10-25 13:04:08.145865+08:00 至 2026-10-25 13:12:45.993379+08:00 |

全部新增运行在首张快照后启动；snapshot-before.json 与 snapshot-after.json 完全相等。工作区和服务主检出依赖及实际 runtime 文件逐字节一致。用户重启说明、监听 cwd、revision 与文件字节构成部署外部关联，未内嵌逐调用代码 hash。

| binding | implementation_hash | 前后 |
|---|---|---|
| `input.encounter:authoring` | `7d0e94f3894a25187078dc737f26385b4fb136641462c9d5f399a8dcc6b64c6e` | 一致 |
| `input.list<encounter>:workflow_v2` | `098f29093a09e93679b6b165c04a034a712090db79d67c51c9c19280441bd007` | 一致 |
| `material.compute.medication_math:material_plan` | `fcd45dbc28f8bb436e24af7ab03d8960bfe423001220a2c600f213d697fe1cb1` | 一致 |
| `material.record.basics:material_plan` | `b4d93db8d3ce9e2dd8762b61e31ac629e46006aac8dbf1060f0ee68cd0b5c3a2` | 一致 |
| `material.record.diagnoses:material_plan` | `b39db8b9ade56ff4a53bc554a14e6d890855279d4d9771956e05508564d25053` | 一致 |
| `material.record.medications:material_plan` | `882b4f9d98f1b69e29794940fe8443feb23412f91d85dee4856b588f2e553581` | 一致 |
| `template.check_one_record:v1:general_record_check` | `bc1ab192c67ff3e6e46ef027f10389fa7a736de4701c0ad87a9f742dab878f0f` | 一致 |
| `tool.patient_record_read_original:deep_agent` | `cb7e63945ef6f225a422c5add513fed535fda1e012d9a5cd6059f59c43dcc05b` | 一致 |

## 数据集

沿用原四例；dataset_hash=`e2c27b90716886040c85d01ae746b3e6c1cec1009fe02c3b3b5b4c0b5e5f00fe`。版本/file hash 重新核对；完整病历标识、正文、数值和原始报告仅在内存核对，不报告患者身份。
record_hash=sha256('yxdp2-record-acceptance-20261021|' + version_id + '|' + file_sha256)；按原四例顺序对 record_hash 紧凑 JSON 数组再 sha256。

| 版本前八位 | 来源 | record_hash |
|---|---|---|
| 7e68b798 | mda_medcase | `a04aa17a463bd20002e9b731e7bf574328bfb5c642f606412403220cf1d4e35d` |
| ddacf3e9 | pdf | `32fe8576974d107e6eb54541e10a26493401fcf3a812c1de5c638aa2cf555cdc` |
| 975afb2d | pdf | `4f73a972be81b901aab29d0b2d26650a03ffd01c774e064c6c848348d89d80cf` |
| 4459ee6d | pdf | `e562c6a517bde2ce98ea9b184601953cf55cd4828cd70b1a75a864ad9381b3e2` |

## 本机粘连原文与真实运行

只读扫描 686546 条版本-原文单元关联行，正则 `\d{2}-\d{4}:\d{2}` 命中 78 处 / 55 行（未按独立临床事件去重）。78处均紧邻完整年份前缀，无年份粘连候选0，不声称本轮有无年份粘连真实成功。候选只落版本前八位、页号与计数，不落原文。原四例中 7e68b798 与 ddacf3e9 均有候选；首试 ddacf3e9 第25页计算missing，保留该失败；其后选7e68b798原文order_index=162，单单元内两项完整年份粘连日期时刻，未新增病历。正则候选本身不等于区间证据。

聚焦真实运行 `243dd335-acac-4332-ae00-00691f9f5bab`：状态 success / completed；计算 2 次，computed 2 / missing 0；模型选入 2，最终保留 2。对最终计算的每个 datetime 输入，独立核对来源原文及空白等价字面，保留全部数字；计算来源中确认存在日期时刻无空白粘连，不以 format 标签代替原文核对。两项输入均用空格分隔日期与时刻，原文直接粘连；按未变的旧_literal_field逐输入反事实核对均会拒绝（两事实合计4个输入位置），本轮实际computed，直接覆盖#1148的差异。见 glued-source-scan.json、targeted-request.json、targeted-request-2.json、calculation-proof.json。

## 本轮运行清单

全部 11 个为本轮新增运行；病历报告 9 份，完成度 {'completed': 7, 'partial': 2}。父运行成功与子项分别核对；5 个既有技能版本 status/is_published/snapshot_digest 前后不变。

| run_id | 用途 | 技能版本前八位 | 病历版本前八位 | 状态 / 完成度 | 引用通过 | 模型调用 |
|---|---|---|---|---|---|---|
| `c2b32ef6-ca80-468c-9c9e-350161804ed4` | 正式批量-975afb2d-不存在-4459ee6d（首轮） | 68076410 | — | success / — | — | 0 |
| `6a4f3293-e2a2-4970-a896-f0ada71461ef` | 材料计算-7e68b798 | fe86e2d3 | 7e68b798 | success / completed | 1/1 | 1 |
| `58cc9150-1745-4736-a34a-da529a74e9c9` | 材料计算-ddacf3e9 | fe86e2d3 | ddacf3e9 | success / partial | 6/6 | 1 |
| `27495846-b907-4adf-9425-cc619a1f537a` | 批量子项-0（首轮） | ae9587b5 | 975afb2d | success / partial | 6/6 | 13 |
| `e4f0670d-2948-415b-aa3e-23ea6a4feed4` | 批量子项-2（首轮） | ae9587b5 | 4459ee6d | success / completed | 9/9 | 13 |
| `d6594efc-6421-45c6-a8b3-16085d1f103f` | 原版单跑-4459ee6d | d204445a | 4459ee6d | success / completed | 10/10 | 17 |
| `241ce996-2888-4a41-902a-b8b483b89b15` | 粘连日期时刻-ddacf3e9 | 43a8eb7b | ddacf3e9 | success / completed | 2/2 | 17 |
| `480e2f46-9e1f-48aa-b9dd-ac01da5c390d` | 正式批量-975afb2d-不存在-4459ee6d（第二轮） | 68076410 | — | success / — | — | 0 |
| `68fad64d-5c90-4f7d-bdc5-c7a3c1eb6474` | 批量子项-0（第二轮） | ae9587b5 | 975afb2d | success / completed | 8/8 | 15 |
| `83d98b62-1611-4b90-ae16-79465edd7c69` | 批量子项-2（第二轮） | ae9587b5 | 4459ee6d | success / completed | 8/8 | 16 |
| `243dd335-acac-4332-ae00-00691f9f5bab` | 粘连日期时刻-单元定位-7e68b798 | 43a8eb7b | 7e68b798 | success / completed | 4/4 | 6 |

## 本轮正向核对与计算事实

| 核对项 | 当前结果 |
|---|---|
| 冻结绑定 / 精确模板 | 9/9 绑定一致；模板完整成功 6/7 |
| 病历引用 / 依据 | 54/54；18/18 |
| 材料覆盖 | 18/18 块 expected=delivered+pending；pending 不算已读 |
| 原版基本 / 诊断 | 4/4、7/7；pending 均0 |
| 用药台账 | [29, 8] 与 expected 一致；缺失/多余/重复均0 |
| 预取计算 | 8/8 computed，来源复核和独立复算；同输入同结果 |
| 预取缺口 | 132+50=182 项 missing，不当作成功计算 |
| 原文工具 | 16 次；5 个完整成功样例，补读引用 47 处，续读引用 0 处 |
| 冻结预算 | 9/9 C公式、模型和绑定parse全文字符数核对一致 |
| 正式批量 | 输入/顺序3/3，两个有效子项success/completed，不存在项failed |
| 定向合成测试 | 31/31；真实模型及数据库调用0 |

病历引用逐条核对 patient_record_returned_sources 的同记录、同运行、逐字内容、实际交付范围与 citation_eligible。KB 依据核对 retrieval_chunks 身份、摘录与实际交付；若有技能规则依据，独立切片并核对绑定版本、原文 hash 与本运行来源。

预取时间、时差、剂量/体重及每日频次独立复算。最终保留的动态计算以独立 strptime/datetime/Decimal 复算，不调用生产算术；无年份内部坐标不写作病历年份。模型最终原始输出未截断且 hash 一致后，比对其选择的 calc_ 和合同后 facts。计算 payload hash 同时匹配 tool_return 与 actual-send，宿主 record_refs 与最终 fact 逐条相等。

### 计算调用统计

| operation | 调用 | computed | missing | 可见 input_formats 标签 |
|---|---:|---:|---:|---|
| days_between | 5 | 5 | 0 | YYYY-MM-DD, YYYY-MM-DD HH:MM |
| hours_between | 3 | 1 | 2 | YYYY-MM-DD, YYYY-MM-DD HH:MM, YYYY-MM-DD HH:MM:SS |
| multiply | 3 | 2 | 1 | other |
| 合计 | 11 | 8 | 3 | YYYY-MM-DD, YYYY-MM-DD HH:MM, YYYY-MM-DD HH:MM:SS, other |

missing 原因项计数（一次调用可有多个原因）：`{'input_value_or_unit_not_in_original': 4, '日期或时刻格式无法核对': 1}`。逐调用见 calculation-proof.json；未调用的分支不声称真实成功。

| 计算结果层级 | 数量 / 核验 |
|---|---|
| 工具 computed | 8 |
| 模型选入 / 最终保留 | 6 / 6；全部选入保留=True |
| 含粘连原文的最终计算事实 | 2 |
| computed 未选择进入报告 | 2；不是合同删除 |
| calculation相关拒绝 / 宿主来源替换warning | 0 / 0；来源错配 0 |

每条保留计算事实均为 platform_calculation / verified，assertion 来自宿主 text，引用与计算来源相同，独立复算通过。input_formats 在通用轨迹中转字符串并最多200字符，因此只报告可见标签，不据此恢复缺口调用的所有定位；最终 calculation.inputs 另核完整输入与范围。

### 预取计算前后一致性

| 样例 | 上一轮 run_id | 本轮 run_id | computed / missing | 同输入同结果 |
|---|---|---|---|
| 材料计算-7e68b798 | `4e40ebab-91c8-46e3-9d02-c9dd0e28a3e2` | `6a4f3293-e2a2-4970-a896-f0ada71461ef` | 0 / 132 | 是 |
| 材料计算-ddacf3e9 | `c8d0f736-4157-4dc6-9e5c-b8300d9dd978` | `58cc9150-1745-4736-a34a-da529a74e9c9` | 8 / 50 | 是 |

同技能版本、general_input、材料声明、prefetch declaration/input hash；deterministic_checks 仅去掉跨运行 fact_ids 后排序逐字段比较。190 项全部相同（8 computed / 182 missing），不落数值。computed 种类：order_start_stop×2、order_duration×2、single_dose_per_kg×3、daily_dose_per_kg×1。预取仍不放行无年份；#1148 仅改变动态 datetime 字面闸门。

## 负例清单与复用边界

下表为旧局部证据，未冒称当前 revision 重跑；对应 owner 已现场核对未变。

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

本轮新增负向：批量不存在项显式failed；普通入口对未发布材料版本返回422；动态missing 3次，原因如上；partial与合同拒绝见各check文件，均不算完整成功。当前31项合成另覆盖无年份歧义、补年份、未交付、跨运行/版本和不借数字。旧未观察分支继续未验证。

## 异常、模型统计与新建对象

材料版本 fe86e2d3 的普通入口首试返回422 / skill has no published version，未生成run_id。现场 is_published=0，与上一轮状态一致，故改用既有管理员preview执行该冻结版本，保留相同general_input；未更改资产。拒绝详情见 launch-rejections.json。归档原版同样只preview。
首轮批量子项27495846…为partial，问题合同拒绝issue_invalid_placeholder_or_text×2；保留失败，同输入第二轮另核。材料计算报告完成度：[('6a4f3293-e2a2-4970-a896-f0ada71461ef', 'completed'), ('58cc9150-1745-4736-a34a-da529a74e9c9', 'partial')]。partial 的 gaps / 拒绝单列：

- `58cc9150-1745-4736-a34a-da529a74e9c9`：partial；gaps={'record_evidence_missing': 1, 'basis_not_found': 8, 'coverage_incomplete': 2}；rejections={}。
- `27495846-b907-4adf-9425-cc619a1f537a`：partial；gaps={'coverage_incomplete': 3, 'record_evidence_missing': 1, 'basis_not_found': 1}；rejections={'issue_invalid_placeholder_or_text': 2}。

按本轮显式run_id关联 llm_call_audit，共 99 次HTTP attempt；模型与状态分布见summary.json。MiniMax模型/端点调用0，非qwen调用0，缺原始端点审计0。路由前后已核；端点仅在SQL求布尔/计数，不输出原值。不查询无关模型活动。
派生对象：{'skills': 0, 'skill_versions': 0, 'encounter_run_bindings': 9, 'qa_contexts': 152, 'returned_sources': 500, 'output_files': 0}。skills/skill_versions为全窗口计数，其余按本轮run_id；无新增技能/版本。

## stale 前后与交付

stale_acceptance.py 前后均为同8项stale，并与现场API实现hash相等。正式登记未写回，草稿未批准，因此stale不变符合预期。stale-before.json / stale-after.json 保存原脚本hash和隔离执行方式。

交付本报告、record-real-acceptance-2026-10-25e.evidence/、record-real-acceptance-2026-10-25e.registration-draft.json。草稿沿用real_data/passed结构，含精确entry/binding、当前revision、implementation_hash、完整dependencies、数据集/协议/结果指针及报告sha256；approved_by/approved_at全null。delivery-check.json与manifest.json记录边界、内部标识扫描及字节hash。

## 与上一轮差异及遗留风险

| 项目 | 上一轮10-25d | 本轮10-25e |
|---|---|---|
| revision | a6b212523（#1146） | 6f3b8b8ab（#1148） |
| 运行/模型调用 | 11/82 | 11/99；样本不同不作性能比较 |
| 精确模板完整成功 | 6/6 | 6/7 |
| 动态计算 | 4computed/4missing；选入2/2保留 | 8computed/3missing；选入6/6保留，含粘连原文 |
| 预取计算 | 8computed/182missing | 同输入同结果全部一致 |

- 临床判断、适应证及not_applicable分类仍待药师；completed或台账齐全不等于临床正确或全文已读。
- 2次computed未选入报告；只保证模型选入的6/6保留，不保证主动采用所有计算；未选入两次仅有成功回执，未从最终facts独立复算。
- 粘连真实成功为完整年份日期时刻；无年份MM-DD粘连以及其余日期格式、跨年/跨二月底、精确借数字拒绝等由合成补证，不冒称均有真实运行。
- input_formats通用轨迹截断至200字符，缺口调用定位无法全部恢复；本轮不改生产代码。
- 本轮已验证院内unit单单元原文读取；未知/过期cursor、文书级分页、精确空检索及部分异常收尾未专项端到端实测；本轮续读调用0，旧续读证据仅局部复用。
- 旧局部证据只复用未变owner；部署版本通过外部关联，非逐调用内嵌hash；正式登记由用户审阅后写回。

**READY：8项限定范围取证完成，未批准草稿交付。**

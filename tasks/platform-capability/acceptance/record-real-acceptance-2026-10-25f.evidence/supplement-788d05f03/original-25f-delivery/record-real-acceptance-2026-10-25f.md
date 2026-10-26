# 病历能力主干增量重新取证（2026-10-25f）

**7/8项通过限定范围取证，NOT READY；等待独立审阅与批准。** 正式登记未改，草稿 approved_by/approved_at 均 null。通过指输入绑定、材料、原文来源、算术及失败语义，不批准临床判断。

## 每项结论

| binding | 结论 | 当前真实依据 |
|---|---|---|
| `input.encounter:authoring` | 通过 | 8/8 报告绑定一致；4 份 completed。 |
| `input.list<encounter>:workflow_v2` | 通过 | 三项输入/顺序一致；两个有效子项 success/completed，不存在项 failed。 |
| `material.compute.medication_math:material_plan` | 通过 | 预取8项computed来源及独立复算通过；同输入同结果；动态选入6条，保留6条。 |
| `material.record.basics:material_plan` | 通过 | 原版基本信息首包4/4，pending=0；报告completed。 |
| `material.record.diagnoses:material_plan` | 通过 | 原版诊断首包7/7，pending=0；报告completed。 |
| `material.record.medications:material_plan` | 待补证 | 3份台账完整，expected/actual分别为[(29, 29), (8, 8), (29, 29)]；0份completed。 |
| `template.check_one_record:v1:general_record_check` | 通过 | 精确模板5例；4例完整成功。 |
| `tool.patient_record_read_original:deep_agent` | 通过 | 4例completed报告有成功原文读取和已核对引用。 |

## 目标与边界

目标：在主干1a473bae3（含#1150–#1154）上沿用2026-10-25e的流程、格式、原四例及冻结资产，增量重取指定8项。完成条件沿用上一轮：每项至少一例当前真实成功，精确模板/原文工具各至少三例当前完整成功，计算事实保留、宿主来源及独立复算，前后指纹一致，交付未批准草稿。Now为本轮取证；Later为临床复核及未覆盖分支；Not needed为生产修复、资产改写、正式登记、发布和扩大评测。

已读AGENTS.md、开发指南、技能创建协议、能力来源索引、catalog-verify.protocol.md与上一轮报告/草稿及相关脚本、证据。复用实时目录和既有冻结资产；无新建、修改、迁移、接线skill，生产实现/接线审批N/A。现有指南指向的goal-2026-10-16.md在本检出缺失。

只访问127.0.0.1:8000及指定pharmacy_review。全部取证SQL先SET TRANSACTION READ ONLY；未读取敏感配置/凭据文件或真实环境变量，无env/printenv、SSH/SCP。脚本以空白内存环境替换继承映射，有敏感文件、网络和写入边界审计门禁。工作树缺backend/.venv，故在工作区根使用主检出backend/.venv/bin/python执行工作树证据脚本；未创建虚拟环境或改变服务。stale原脚本以隔离配置开关包装执行，未调用真实配置加载，hash另与实时API核对。合成测试禁止全部网络，绕过会初始化数据库的统一bootstrap。

未改backend/生产代码、任何已有技能/版本/病历/资料/用户数据、正式登记或PPI表格技能963721a2/b28d80d2；未commit/push。只新增本轮运行、preview及其正常派生审计对象和本轮交付文件。归档/未发布资产只preview。

## 变化影响与增量范围

上一轮revision为6f3b8b8aba28323df009969dd213e4b42dcfd85c；用户变化基线c72ad5668；本轮1a473bae3332c30c44df0605b1e5d2d9eb5f07f5。目录29项依赖中改变：["patient_record_result_contract.py", "user_table_review.py"]。另单独核对实际runtime/显示派生文件与服务主检出字节，见runtime-code-hashes.json。

#1150剔除无来源查无事实时保留仍有已核实事实的问题，标partial/需人工并替换占位。#1151/#1152新增record_finding拒绝码与重复拒绝诊断，保护收尾不豁免cut_short，finish缺口带reasons。#1151–#1154新增只读完成状态派生。本轮逐运行核对拒绝、停止、analysis_completion、coverage_incomplete reasons及指定GET接口的state/label；不将运行success、报告completed、显示完成状态合并。
当前定向合成测试157/157通过（149+8），真实模型/数据库调用0。#1150的查无事实边界由8项现有合成回归直接补证；真实观察到保留问题的审计次数0，不冒称所有合成边界均发生在真实运行。

旧负例按局部责任代码复用；结果合同及finish完成度已变的旧守卫/缺gaps/收尾证据不复用当前结果结论（excluded-old-evidence.json）。batch_check_service文件已变，现场diff确认创建/容量边界未变，复用仅限该局部，新增投影由本轮API证明。旧completed及旧模型调用不充当当前成功。

## 版本、部署与指纹

| 项目 | 值 |
|---|---|
| 分支/起始状态 | chore/record-capability-reproof-1025f；干净 |
| code_revision / service_revision | `1a473bae3332c30c44df0605b1e5d2d9eb5f07f5` / `1a473bae3332c30c44df0605b1e5d2d9eb5f07f5` |
| catalog_revision | `e47c73bbf3ba92a36001f09bee779ddc9547381251c6dacf8847d60a1b932ae7` |
| dependencies_hash | `4affe5f9afb2a56a62a2108a578ae30fc6a66e0323fa31cbd70fc7a427a898f5` |
| 窗口 | 2026-10-25 19:13:34.097491+08:00 至 2026-10-25 19:23:34.926346+08:00 |
| 监听身份 | {"cwd": {"35717": ["/Users/ryan/Documents/dev/vscodeprjs/yxdp2"], "35723": ["/Users/ryan/Documents/dev/vscodeprjs/yxdp2"]}, "pids": [35717, 35723], "port": 8000}；前后相同 |

snapshot-before/after完全一致；依赖序列化sha256(json.dumps(dependencies,sort_keys=True,separators=(',',':')).encode())。部署由用户重启说明、监听cwd、revision、主检出/工作树字节共同关联，未内嵌逐调用代码hash。

| binding | implementation_hash | 前后 |
|---|---|---|
| `input.encounter:authoring` | `3587fb1bf1c0f64620094ddc94a1a232e4b158a629b55b26209b4cae324265c6` | 一致 |
| `input.list<encounter>:workflow_v2` | `5cd50ac6df4eaf8326e3fec05a9b73e4897a58644a5ca749a6fd37a7330ebab0` | 一致 |
| `material.compute.medication_math:material_plan` | `457fc34e12dd50fb91ed06366e4a384b6b616353ef6bddf8f72c8de301760f04` | 一致 |
| `material.record.basics:material_plan` | `9a33dcb3fa3a7ca7732ebc1cf0e9db0e7fea485cd3cae99ea2953aa413ab1281` | 一致 |
| `material.record.diagnoses:material_plan` | `399240b664aa18bdb0011e6f43a98af3ddde8850b4d6de27ab81e3988aa50946` | 一致 |
| `material.record.medications:material_plan` | `f82eac054a1f964c0ee5f6cabd07fb0ce4b0cdd0b5477f52c603f04d4b3e7cca` | 一致 |
| `template.check_one_record:v1:general_record_check` | `b32ef8f2a211f161b84fca8379912c5df8e77f4420a8ccc9df60d5748c43fda1` | 一致 |
| `tool.patient_record_read_original:deep_agent` | `a6f0327ebc6bb733a109259e23cf661f691f43c3e59d3936654b3ce33e9d516f` | 一致 |

## 数据集

沿用原四例，dataset_hash=`e2c27b90716886040c85d01ae746b3e6c1cec1009fe02c3b3b5b4c0b5e5f00fe`；版本/file hash现场重核。完整标识、原文、数值和报告仅内存核对，不输出患者身份。record_hash=sha256('yxdp2-record-acceptance-20261021|'+version_id+'|'+file_sha256)，按原四例顺序对record_hash紧凑JSON数组再sha256。

| 版本前八位 | 来源 | record_hash |
|---|---|---|
| 7e68b798 | mda_medcase | `a04aa17a463bd20002e9b731e7bf574328bfb5c642f606412403220cf1d4e35d` |
| ddacf3e9 | pdf | `32fe8576974d107e6eb54541e10a26493401fcf3a812c1de5c638aa2cf555cdc` |
| 975afb2d | pdf | `4f73a972be81b901aab29d0b2d26650a03ffd01c774e064c6c848348d89d80cf` |
| 4459ee6d | pdf | `e562c6a517bde2ce98ea9b184601953cf55cd4828cd70b1a75a864ad9381b3e2` |

## 新增运行与逐次拒绝、停止、完成状态

本轮共9个新增运行，8份病历报告；analysis_completion分布{"completed": 4, "not_completed": 1, "partial": 3}。首轮和复跑全部保留，不以复跑覆盖失败。

| run_id | 用途/轮次 | 执行/报告完成度 | record_finding拒绝（error_code） | repeated_rejection | 停止原因 | GET HTTP；state/label |
|---|---|---|---|---|---|---|
| `94dbe293-71de-4d29-8f47-e2009fbbf19c` | 正式批量-975afb2d-不存在-4459ee6d / 1 | success / N/A | 0；{} | 0 | 无记录/正常返回 | 200；N/A（父工作流无检查报告） |
| `d029f1e3-40ef-49aa-9406-23f0985b1b6d` | 材料计算-7e68b798 / 1 | success / partial | 0；{} | 0 | 无记录/正常返回 | 404；N/A（preview不在正式视图） |
| `8bdf8e90-6360-45be-8539-8b82e1fddf2b` | 材料计算-ddacf3e9 / 1 | success / partial | 0；{} | 0 | 无记录/正常返回 | 404；N/A（preview不在正式视图） |
| `e533246b-8006-4ae2-83f7-1bdd560f9769` | 原版单跑-4459ee6d / 1 | success / not_completed | 1；{"finding_not_searched": 1} | 0 | findings_complete | 404；N/A（preview不在正式视图） |
| `67498e65-3355-47bd-8710-d94a205f55aa` | 粘连日期时刻-单元定位-7e68b798 / 1 | success / completed | 1；{"finding_quote_not_literal": 1} | 0 | findings_complete | 200；coverage_unknown / 结果已生成，覆盖范围待核对 |
| `94e70011-a422-4a7e-9fa9-1a634745c71c` | 批量子项-0 / 1 | success / completed | 2；{"finding_not_searched": 2} | 0 | findings_complete | 200；incomplete / 未完成 |
| `de8da807-7fa1-4897-88e2-e4075dcc57ab` | 批量子项-2 / 1 | success / completed | 0；{} | 0 | findings_complete | 200；coverage_unknown / 结果已生成，覆盖范围待核对 |
| `06d62e32-63e0-4228-a358-5b96c3975bfa` | 材料计算-7e68b798 / 2 | success / partial | 0；{} | 0 | 无记录/正常返回 | 404；N/A（preview不在正式视图） |
| `0bec5500-62d3-4d22-8143-0794cc220fea` | 原版单跑-4459ee6d / 2 | success / completed | 0；{} | 0 | findings_complete | 404；N/A（preview不在正式视图） |

record_finding：调用31，拒绝4，error_code分布{"finding_not_searched": 3, "finding_quote_not_literal": 1}；repeated_rejection次数0，涉及0个运行。按数字工具调用result_preview单计，与dispatch失败条数交叉核对，避免双计；不落quote/label/原文或diagnostic正文。
停止原因（每运行每原因去重）{"findings_complete": 5}；无原因不推断为某个停止码。findings_complete是正常收尾，不作为中断。GET派生state分布{"coverage_unknown": 2, "incomplete": 1}，HTTP分布{"200": 4, "404": 5}。全部GET前后原报告hash一致；result_completion未写回原报告。

## coverage_incomplete 与 reasons

coverage_incomplete共10条；reasons分布{"interrupted": 1}；未保存reasons的缺口9条。finish的汇总缺口与结果合同/材料形成的局部缺口分开；未保存不补造，不把空数组解释为无缺口。

| run_id | analysis_completion | gap数 | reasons分布 | 无reasons条数 |
|---|---|---:|---|---:|
| `d029f1e3-40ef-49aa-9406-23f0985b1b6d` | partial | 2 | {} | 2 |
| `8bdf8e90-6360-45be-8539-8b82e1fddf2b` | partial | 2 | {} | 2 |
| `e533246b-8006-4ae2-83f7-1bdd560f9769` | not_completed | 2 | {"interrupted": 1} | 1 |
| `67498e65-3355-47bd-8710-d94a205f55aa` | completed | 0 | {} | 0 |
| `94e70011-a422-4a7e-9fa9-1a634745c71c` | completed | 1 | {} | 1 |
| `de8da807-7fa1-4897-88e2-e4075dcc57ab` | completed | 0 | {} | 0 |
| `06d62e32-63e0-4228-a358-5b96c3975bfa` | partial | 2 | {} | 2 |
| `0bec5500-62d3-4d22-8143-0794cc220fea` | completed | 1 | {} | 1 |

仅因degraded_to_manual/class_confirmation形成的finish汇总缺口，检查其固定提示是否以“部分结论依据不足，已逐条降为需人工核对”开头；逐条布尔见check文件。未出现的原因分支由定向合成补证，不声称有真实运行。

## 正向核对与计算保留

| 核对 | 本轮结果 |
|---|---|
| 病历引用 | 49/49，逐字/同病历同运行/实际交付范围/可引用均核对 |
| 资料依据 | 13/13，身份、实际交付、摘录及技能规则hash独立核对 |
| 材料覆盖 | 22/22块expected=delivered+pending；pending不算已读 |
| 台账 | [(29, 29), (8, 8), (29, 29)]；无缺失/多余/重复 |
| 预算 | 8/8模型、C公式与绑定parse全文字符数现场核对 |
| 预取 | 原两输入8computed/182missing；本轮各次相同输入逐字段一致 |
| 动态计算 | 10次，8computed/2missing |
| 模型选入/最终保留 | 6/6；选入全部保留=True |
| 原文工具 | 9次；4例完整成功；补读引用40处 |
| 算术拒绝/来源错配 | 0 / 0 |

动态missing原因项计数{"input_value_or_unit_not_in_original": 3}；operation分布{"days_between": 5, "hours_between": 1, "multiply": 4}。1次computed在有效最终JSON中未选入，不算合同删除；另1次computed所在最终报告不可解析，选择状态无法判定（原版首跑），单列未知，不并入未选入或选入成功。每条最终计算事实以datetime/Decimal独立复算，宿主record_refs精确相等，计算payload hash匹配tool_return及actual-send，assertion来自宿主text；原始最终模型输出完整且hash一致后才比对选入与保留。

本轮直接复核原四例中7e68b798的order_index=162单单元，两个完整年份日期时刻原文粘连；不重扫全库，不复用上轮全库扫描计数充当本轮扫描。targeted-request-2.json只存定位符hash及脱敏输入。最终有2条含粘连原文计算，来源数字和空白等价字面已核；无年份粘连仍未取得真实成功。

## 预取一致性

| 样例 | 上轮run_id | 本轮run_id | computed/missing | 同输入同结果 |
|---|---|---|---|
| 材料计算-7e68b798 | `6a4f3293-e2a2-4970-a896-f0ada71461ef` | `d029f1e3-40ef-49aa-9406-23f0985b1b6d` | 0/132 | True |
| 材料计算-ddacf3e9 | `58cc9150-1745-4736-a34a-da529a74e9c9` | `8bdf8e90-6360-45be-8539-8b82e1fddf2b` | 8/50 | True |
| 材料计算-7e68b798 | `6a4f3293-e2a2-4970-a896-f0ada71461ef` | `06d62e32-63e0-4228-a358-5b96c3975bfa` | 0/132 | True |

相同skill_version、general_input、材料声明及prefetch输入hash；deterministic_checks仅去除跨运行fact_ids后排序逐字段比较，数值不落盘。8个computed种类为order_start_stop×2、order_duration×2、single_dose_per_kg×3、daily_dose_per_kg×1。partial的报告保留全部缺口，不能因计算正确改写为completed。

## 批量与负例

三项顺序/身份逐项对照提交输入，两个有效子项与不存在项分别核对。父success不代表所有子项成功。batch.json只记录状态、计数、顺序匹配及安全完成标签。旧局部负例如下；原文错误与合同拒绝见check文件。

| 用例 | 证据来源 | 复用边界 |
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

## 异常、模型与新建对象

用药材料partial的最短证据链：材料runtime的material_prefetch/model_delivery→台账形成→annotate_report按ledger_incomplete判partial。29项两次都存在1项十个维度not_checked，分别17/16条basis_not_found；8项报告虽然有2个问题，仍有多个维度未查。没有合同引用拒绝可用来解释这些台账缺口；不把依据缺口自动归咎检索故障或临床不合理。详情见medication-partial-diagnosis.json；不修改资产或生产代码。

- `d029f1e3-40ef-49aa-9406-23f0985b1b6d`：partial；合同拒绝{}；异常类型{}；停止[]；缺口{"basis_not_found": 17, "coverage_incomplete": 2, "record_evidence_missing": 1}。
- `8bdf8e90-6360-45be-8539-8b82e1fddf2b`：partial；合同拒绝{}；异常类型{}；停止[]；缺口{"basis_not_found": 8, "coverage_incomplete": 2, "record_evidence_missing": 1}。
- `e533246b-8006-4ae2-83f7-1bdd560f9769`：not_completed；合同拒绝{"malformed_json_wrapper": 1}；异常类型{"ValueError": 1}；停止["findings_complete"]；缺口{"coverage_incomplete": 2}。
- `06d62e32-63e0-4228-a358-5b96c3975bfa`：partial；合同拒绝{}；异常类型{}；停止[]；缺口{"basis_not_found": 16, "coverage_incomplete": 2, "record_evidence_missing": 1}。

本轮显式run_id关联模型调用81次HTTP attempt；全部qwen3.8-27b，禁用供应商/模型调用0，缺原始端点审计0。路由前后核对，端点只在SQL算布尔/计数，不输出原值，不查无关模型活动。新建派生对象{"encounter_run_bindings": 8, "output_files": 0, "qa_contexts": 219, "returned_sources": 456, "skill_versions": 0, "skills": 0}；技能/版本为窗口计数，其余按本轮run_id。

## stale前后与交付

stale_acceptance.py前后均同8项，现场实现hash与API一致。正式登记未写回、草稿未批准，stale维持8项符合预期；不是空输出。stale-before/after保存原脚本hash与隔离方法。
交付本报告、record-real-acceptance-2026-10-25f.evidence/、record-real-acceptance-2026-10-25f.registration-draft.json。报告/草稿/证据最终字节见manifest.json；delivery-check.json核对指纹、字段、内部标识与工作树边界。

## 遗留风险

- 临床判断、适应证、not_applicable分类仍需药师；台账齐全/报告completed不等于临床正确或全文已读。
- 正式GET对studio_eval返回404；该类运行没有可采集的state/label，明确N/A，没有以本地派生值冒充接口返回。父工作流不构成检查报告，state/label也可为空。
- 报告analysis_completion与只读result_completion各按真实字段记录；部分completed显示incomplete或coverage_unknown，完成分母/局部缺口仍待核对，不能把验收通过解释为所有检查已完成。
- 部分局部coverage_incomplete没有reasons；3份用药材料走material_blocks/runtime.py的run_record_agent/annotate_report，不是skill_input.finish（没有record_finding调用），该owner不产出reasons；另有结果合同局部缺口。仅skill_input.finish汇总新增字段，本轮不跨runtime修复、不猜补。未观察的repeated_rejection或停止原因只算合成覆盖。
- 用药材料29项样例两次均28项not_applicable/1项not_checked；8项样例也partial。沿用上一轮完整成功门槛，该binding pending；不通过改变资产或继续碰运气补成passed。预取missing和not_completed全部保留。原版首跑1次computed因最终JSON不可解析，模型选择状态未知。
- 粘连真实成功仅完整年份；无年份、其余格式/歧义和拒绝边界主要由合成补证。通用input_formats轨迹可能200字截断，不保证恢复所有missing输入定位。
- 未专项重跑文书级分页、未知/过期cursor、所有续读/异常收尾分支。部署关联非逐调用内嵌hash。
- 正式登记由用户独立审阅后写回；本轮不扩展到UI/导出浏览器验收或发布。

**NOT READY：7/8项限定范围取证；未批准草稿交付。**

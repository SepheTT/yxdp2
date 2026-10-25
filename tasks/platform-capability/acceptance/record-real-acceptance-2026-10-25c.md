# 病历能力主干增量重新取证（2026-10-25c）

## 结论

**8 项通过本轮限定范围登记取证，READY，等待独立审阅与批准。** 正式登记未修改；草稿 approved_by / approved_at 均为 null。通过指绑定、材料、来源、算术和失败语义，不批准临床判断。

**计算保留口径：** 8/8 项预取 computed 在 deterministic_checks 中保留并独立复算；模型实际选入的 3/3 条 calc_ 事实在最终 facts 中保留，来源等于宿主绑定，计算 payload hash 同时匹配工具返回与 actual-send，独立复算通过。全轮动态工具成功返回 6 次，其中 3 次未被模型选入最终报告，因此不能称“所有生成的计算都进入 facts”。两份批量子报告的完整原始模型输出未选择 calc_，合同无拒绝，不能归因为计算事实被合同删除。

| binding | 结论 | 本轮真实依据 |
|---|---|---|
| `input.encounter:authoring` | 通过 | 9/9 份报告与冻结病历绑定一致；7 份 completed。 |
| `input.list<encounter>:workflow_v2` | 通过 | 三项顺序和输入 3/3 一致；条目 2 success / 0 partial / 1 failed；两子报告 completed。 |
| `material.compute.medication_math:material_plan` | 通过 | 精确材料声明的 8/8 项 computed 保留并独立复算；补充真实 calc_ 3/3 模型选入事实保留、宿主绑定及实际交付通过。 |
| `material.record.basics:material_plan` | 通过 | 原版首包 4/4 完整交付，报告 completed。 |
| `material.record.diagnoses:material_plan` | 通过 | 原版首包 7/7 完整交付，报告 completed。 |
| `material.record.medications:material_plan` | 通过 | 台账 [29, 8] 与预期一致，缺失/多余/重复均 0；首例 completed。 |
| `template.check_one_record:v1:general_record_check` | 通过 | 冻结精确模板 7 例，6 例 success / completed。 |
| `tool.patient_record_read_original:deep_agent` | 通过 | 6 个 completed 运行真实读取成功且引用通过，另核到长页续读引用。 |

## 目标与边界

目标：在主干 779a3f2e3（#1144）按 2026-10-25b 的流程与格式，对失效的 8 项登记重新取证。完成条件：每项至少一例当前真实成功；精确模板及原文工具各至少三例当前成功；计算事实保留、宿主来源绑定及独立复算；前后指纹一致；只交付未批准草稿。Now 为本次增量取证；Later 为临床复核和未覆盖分支；Not needed 为后端修复、资产修改、新技能、正式登记、发布或扩大评测。

已读 AGENTS.md、开发指南、技能创建协议、能力来源索引、catalog-verify.protocol.md 以及上一轮报告/草稿/全部直接证据文件。当前不创建、修改或接线技能，沿用既有冻结资产；新接线设计与生产文件实现审批 N/A。指南指向的 tasks/skill-framework-v2/goal-2026-10-16.md 在本检出缺失，未据此推断能力。

仅访问本机 127.0.0.1:8000 和指定 pharmacy_review；所有 SQL 事务首先 SET TRANSACTION READ ONLY。未读取任何 .env、凭据/token/key 文件或真实环境变量，未运行 env/printenv，无 SSH/SCP。取证 Python 有敏感文件、外网和工作区外写入门禁；stale_acceptance.py 用 backend/.venv/bin/python，以纯内存 CatalogOnlySettings 替换配置加载后执行，未调用实际 get_settings。合成测试禁止全部网络、使用合成配置，不启动数据库或 Redis。

未改 backend/、正式登记、已有技能/版本/病历/资料/用户数据，未触碰 PPI 表格技能 963721a2 / b28d80d2。新启动仅正常试跑及其派生审计对象；4 个用户既有复跑只观察取证，未取消。无 commit/push。

## 变化影响分析与缩减依据

上一轮取证 revision 为 383e1e6be；#1143（020b84001）登记上一轮结果，#1144 相对其修改结果合同、material_blocks/skill_input.py、创作提示及对应单测。目录 29 项依赖中只有 patient_record_result_contract.py 改变。change-impact.json 记录当前 HEAD、服务主检出及上一轮逐文件字节对照；另记录相对 020b84001 的完整 backend 文件变动清单。

计算事实的 record_refs 取宿主绑定；模型显式不同来源只记 calculation_refs_from_host，仍通过原回执、范围和 actual-send 闸门。calculation_source_binding_mismatch 已移除；占位改为 <source_ref>，notes/gaps 明示已查无记载的去处。因此当前真实报告、引用、计算和每 binding 的成功均重新核验。输入/权限/容量拒绝、取消、原文非法页与读取前守卫的局部 owner 未变，仅复用对应旧局部证据，不复用旧 completed 或旧模型调用证明。

previous-evidence-read-receipt.json 记录上一轮 42 个直接证据文件的读取 hash；reused-evidence.json 逐项列来源、run_id、复用理由与边界。缺 gaps 相邻边界本轮合成测试 8/8；计算绑定定向测试 16/16，包含错误 ref/区间使用宿主绑定、未实际交付仍拒绝、跨运行/版本拒绝。测试不替代真实成功。

## 版本与指纹

| 项目 | 值 |
|---|---|
| 分支 | chore/record-capability-reproof-1025c；起始工作区干净 |
| code_revision | `779a3f2e3a2635be4af210d1ba811d8304cc62b6`；服务主检出相同 |
| 监听身份 | 8000，PID 69985 / 69991，cwd=/Users/ryan/Documents/dev/vscodeprjs/yxdp2；取证前后 lsof 一致 |
| catalog_revision | `a845d35e6446ad2c717aff33d29fbdc83edcea1ffaf3309dd0c9940efad1cc6b` |
| dependencies_hash | `8f6b8f9ab42504caeb5a6d65c0e9b032019384e3a39d7c7c520427cface7612a`，29 项 |
| 序列化 | sha256(json.dumps(dependencies, sort_keys=True, separators=(',', ':')).encode()) |
| 当前运行窗口 | 2026-10-25 11:09:23.641564+08:00 至 2026-10-25 11:15:31.093901+08:00 |
| 本代理观察起点 | 2026-10-25 11:10:21.344166+08:00；4 个用户复跑早于首张快照 |

snapshot-before.json 与 snapshot-after.json 完全相等；8 个实现 hash、目录 revision 和完整依赖映射前后一致，工作区与实际服务主检出依赖字节相同。用户已用当前主干重启、监听 cwd/revision/字节核对提供部署外部关联。用户复跑开始早于本代理快照，不能追溯声称其开始前本代理已冻结指纹；运行没有内嵌逐调用代码 hash。

| binding | implementation_hash | 前后 |
|---|---|---|
| `input.encounter:authoring` | `01635eb514af9c59d6ca92b6a470af0491e704b9c7c410d56a6896a4c1034b7a` | 一致 |
| `input.list<encounter>:workflow_v2` | `3f8113e85027534ad81ee3bac1593b934965be697b1c258833c9db01ced41c9c` | 一致 |
| `material.compute.medication_math:material_plan` | `0975a7ec460f9418fc6057b3d9613c0b03824c70dfc1f5762b17a0333124f8b5` | 一致 |
| `material.record.basics:material_plan` | `2e59ff6af20107ccb8ee56676de05bb1d5591d5407af211ec7574faf3bb9c4d6` | 一致 |
| `material.record.diagnoses:material_plan` | `15f858eb8aa60983138609c39503eb183f6cb327f914b31fe2da594981f8a2a7` | 一致 |
| `material.record.medications:material_plan` | `deede360afbcf0f8df8dc3c518d7d95773e79a5f0f673988fe16a28f5d0abdb1` | 一致 |
| `template.check_one_record:v1:general_record_check` | `6090b6fc7fc66fe97d7a266b184993cb0af86ade87692aa9f54450747c206dcc` | 一致 |
| `tool.patient_record_read_original:deep_agent` | `9e43ca1ea4e9679d282733f334c7336a44e2be34a20127e2f9b1287b0089974b` | 一致 |

## 数据集

原四例版本/file hash 重新核对；base_dataset_hash=`e2c27b90716886040c85d01ae746b3e6c1cec1009fe02c3b3b5b4c0b5e5f00fe`。用户复跑额外一份记录，合并数据集共 5 例，dataset_hash=`24edfcdd54c6261be8ad4cdf0b76ba02ee84b6503161e61cb952eb96bd481f49`。完整病历标识、正文、数值、原始报告只在内存核对，不输出或落盘；仅保留版本前八位、来源和脱敏 hash。
record_hash=sha256('yxdp2-record-acceptance-20261021|' + version_id + '|' + file_sha256)；按原四例顺序追加用户复跑附加记录，对 record_hash 紧凑 JSON 数组再 sha256。dataset.json 为原四例，observed-dataset.json 为五例合并摘要。

| 版本前八位 | 来源 | record_hash |
|---|---|---|
| 7e68b798 | mda_medcase | `a04aa17a463bd20002e9b731e7bf574328bfb5c642f606412403220cf1d4e35d` |
| ddacf3e9 | pdf | `32fe8576974d107e6eb54541e10a26493401fcf3a812c1de5c638aa2cf555cdc` |
| 975afb2d | pdf | `4f73a972be81b901aab29d0b2d26650a03ffd01c774e064c6c848348d89d80cf` |
| 4459ee6d | pdf | `e562c6a517bde2ce98ea9b184601953cf55cd4828cd70b1a75a864ad9381b3e2` |
| 6ea3cfa0 | pdf | `154ceeb24dad826e56be344c49e53e12a9aab5bddd398516348230fb8c989a92` |

## 本轮运行清单

复用既有材料、原版及批量资产，不改版本与发布/归档状态。材料和归档原版仅管理员 preview-stream，不恢复归档；普通详情不暴露 studio_eval 时以同机 DB 冻结输入、output_object、agent_trace 核对。5 个既有技能版本前后 status/is_published/snapshot_digest 完全一致。

| run_id | 用途 | 技能版本前八位 | 病历版本前八位 | 状态 / 完成度 | 引用通过 | 模型调用 |
|---|---|---|---|---|---|---|
| `0b8298a4-f7e6-427a-9af9-01f502cc80af` | 用户既有复跑-1 | 43a8eb7b | ddacf3e9 | success / partial | 9/9 | 18 |
| `b93a4770-fb96-4a93-9e52-25f0ac9226f0` | 用户既有复跑-2 | 43a8eb7b | ddacf3e9 | success / completed | 12/12 | 26 |
| `18456429-1a84-4900-a76a-be460c876791` | 用户既有复跑-3 | 43a8eb7b | 6ea3cfa0 | success / completed | 5/5 | 16 |
| `7ded0289-4b89-4948-b3fe-f43fa7a99440` | 用户既有复跑-4 | 43a8eb7b | 6ea3cfa0 | success / completed | 4/4 | 14 |
| `833a9783-73b9-4627-9cda-2754f32a4ae2` | 材料计算-7e68b798 | fe86e2d3 | 7e68b798 | success / completed | 2/2 | 1 |
| `15e0c6a0-13af-432c-9695-c8224f1b0ada` | 原版单跑-4459ee6d | d204445a | 4459ee6d | success / completed | 7/7 | 18 |
| `6283f963-937b-4e30-921f-bc2e4d7ef008` | 材料计算-ddacf3e9 | fe86e2d3 | ddacf3e9 | success / partial | 6/6 | 1 |
| `e306888f-b1ad-480e-8101-da4d7e6c0ee4` | 正式批量-975afb2d-不存在-4459ee6d | 68076410 | — | success / — | — | 0 |
| `ee88d3ac-eae4-4455-ba59-ab2e9aa5a07f` | 批量子项-0 | ae9587b5 | 975afb2d | success / completed | 6/6 | 13 |
| `0eb93b46-3ca8-433a-9c4a-2fadd5c040d7` | 批量子项-2 | ae9587b5 | 4459ee6d | success / completed | 6/6 | 13 |

本代理新增 6 个运行（含父运行与两个子运行），复用用户当前复跑 4 个，共 10 个；全部已终态 success。9 份病历报告为 7 completed / 2 partial。用户既有复跑模型调用 74 次，本代理新增运行 46 次；合计 120 次，不混入历史轮次。

## 本轮正向核对与计算事实

| 核对项 | 当前结果 |
|---|---|
| 绑定 / 模板 | 9/9 绑定一致；精确 check_one_record / v1 / general_record_check 7 例，6 例 completed |
| 病历引用 / 依据 | 57/57；22/22 |
| 材料覆盖 | 18/18 块 expected=delivered+pending；未读部分不声称覆盖 |
| 原版基本/诊断 | 首包 4/4、7/7；pending=0；报告 completed |
| 用药台账 | [29, 8] / [29, 8]，缺失/多余/重复均 0 |
| 预取计算 | 8/8 保留并独立复算；{'order_start_stop': 2, 'order_duration': 2, 'single_dose_per_kg': 3, 'daily_dose_per_kg': 1} |
| 缺计算输入 | 两份材料分别 132、50 项 missing，未当作成功计算 |
| 动态计算返回 / 模型选入 / 最终保留 | 6 / 3 / 3；选入的 3 条全部保留，另 3 次未选入最终模型报告 |
| calculation_refs_from_host | 0 次；3 条选入计算均未显式提供 record_refs，由宿主补绑定 |
| calculation 相关拒绝 | 0 次；calculation_source_binding_mismatch=0；全部拒绝原因另保留 |
| 原文工具 | 39 次调用、49 处补读引用，6 个 completed 成功样例；续读引用 9 处 |
| 冻结预算 | 9/9 C 公式、模型及绑定 parse 全文字符量独立核对一致 |
| 批量 | 顺序 3/3，concurrency=3；{'success': 2, 'not_applicable': 0, 'partial': 0, 'not_completed': 0, 'failed': 1, 'not_run': 0, 'total': 3, 'records_with_issues': 2, 'issue_count': 4, 'blocked_issue_count': 0, 'not_checked_count': 0, 'class_confirmation_count': 0, 'not_applicable_count': 0, 'checked_ok_count': 0, 'ledger_not_applicable': 2, 'counts_unknown': 1, 'scope_undetermined': 0}；不存在项显式失败 |
| 定向合成测试 | 计算绑定 16/16；缺 gaps 相邻边界 8/8；真实模型/数据库调用均 0 |

引用逐条对 patient_record_returned_sources 检查同记录/同运行、逐字、宿主交付区间及 citation_eligible；依据与实际交付列表和 retrieval_chunks 核对文档/切片身份及摘录。预取算术检查原文时间、时间差、剂量/体重及 bid ×2。动态计算对每个输入逐字及区间核对，datetime/Decimal 独立复算，不调用生产算术函数；计算对象精确 hash 同时匹配 material_tool_return 和 material_supplement_delivery。3/3 calculation.record_refs 与最终事实范围完全一致。详见 calculation-proof.json。

计算审计统计取根 patient_record_result_contract 的逐项 warnings/rejections；calculation 相关拒绝指 reason/code 含 calculation，未把全部非计算拒绝算入。最终原始模型报告在内存解析，检查未截断且 hash 一致，再对比模型引用的 calc_ ID 与最终 facts；批量子项均未引用 calc_，故不是合同丢失。真实轨迹未触发“显式写错来源”warning 分支，分支行为由定向合成测试证明。

partial 不计完整成功；两份 partial 的实际缺口/拒绝如下：
- `0b8298a4-f7e6-427a-9af9-01f502cc80af`：partial；gaps={'coverage_incomplete': 2, 'record_evidence_missing': 1, 'basis_not_found': 1}；合同拒绝={'issue_invalid_placeholder_or_text': 1}。
- `6283f963-937b-4e30-921f-bc2e4d7ef008`：partial；gaps={'record_evidence_missing': 1, 'basis_not_found': 8, 'coverage_incomplete': 2}；合同拒绝={}。

## 负例清单与复用边界

下表旧局部证据来自上一轮指向的原 2026-10-25 证据；均未冒称在当前 revision 重跑。reused-evidence.json 保留逐项原 run_id、来源和理由；拒绝在持久化前完成者 run_id 为 N/A。

| 用例 | 已观察结果 | 来源 / 复用范围 |
|---|---|
| 缺就诊 | HTTP 422 / PATIENT_RECORD_ENCOUNTER_REQUIRED | record-real-acceptance-2026-10-25.evidence/negatives.json；N/A；局部证据 |
| 就诊版本错配 | HTTP 404 / PATIENT_RECORD_SCOPE_INVALID | record-real-acceptance-2026-10-25.evidence/negatives.json；N/A；局部证据 |
| 不存在就诊 | HTTP 404 / PATIENT_RECORD_ENCOUNTER_NOT_FOUND | record-real-acceptance-2026-10-25.evidence/negatives.json；N/A；局部证据 |
| ID带空白 | HTTP 422 / PATIENT_RECORD_ENCOUNTER_IDS_REQUIRED | record-real-acceptance-2026-10-25.evidence/negatives.json；N/A；局部证据 |
| 非就诊字段夹带就诊 | HTTP 422 / PATIENT_RECORD_ENCOUNTER_NOT_DECLARED | record-real-acceptance-2026-10-25.evidence/negatives.json；N/A；局部证据 |
| 钉住未发布版本 | HTTP 422 / skill has no published version | record-real-acceptance-2026-10-25.evidence/negatives.json；N/A；局部证据 |
| 成员未安装技能 | HTTP 422 / skill not installed | record-real-acceptance-2026-10-25.evidence/negatives.json；N/A；局部证据 |
| 成员读自己病历 | HTTP 200 / 正常响应/readiness | record-real-acceptance-2026-10-25.evidence/negatives.json；N/A；局部证据 |
| 成员读他人病历 | HTTP 404 / PATIENT_RECORD_VERSION_NOT_FOUND | record-real-acceptance-2026-10-25.evidence/negatives.json；N/A；局部证据 |
| 批量重复就诊 | HTTP 422 / value_error | record-real-acceptance-2026-10-25.evidence/negatives.json；N/A；局部证据 |
| 批量子技能未发布 | HTTP 409 / BATCH_PUBLISHED_CHILD_REQUIRED | record-real-acceptance-2026-10-25.evidence/negatives.json；N/A；局部证据 |
| 被取代旧子版本readiness | HTTP 200 / 正常响应/readiness | record-real-acceptance-2026-10-25.evidence/negatives.json；N/A；局部证据 |
| 批量301项超限 | HTTP 422 / too_long | record-real-acceptance-2026-10-25.evidence/negatives.json；N/A；局部证据 |
| 原101项边界已放宽 | HTTP 200 / 正常响应/readiness | record-real-acceptance-2026-10-25.evidence/negatives.json；18c18d53-5b8e-4862-aa09-e98af8970a5b；局部证据 |
| 运行中取消 | running → cancelled；无 output_object | record-real-acceptance-2026-10-25.evidence/cancel.json；e9d22739-2627-4254-9c70-0eaf4fda6ab0；局部证据 |
| 不存在页 | record_tool_arguments_invalid / PATIENT_RECORD_PAGE_ARGUMENT_INVALID | record-real-acceptance-2026-10-25.evidence/read-errors.json；cf04ea1f-b78d-4da2-9659-86498a1d0280；局部证据 |
| 空检索诱导 | 未验证精确空查询实际执行 | record-real-acceptance-2026-10-25.evidence/check-cf04ea1f-b78d-4da2-9659-86498a1d0280.json；cf04ea1f-b78d-4da2-9659-86498a1d0280；局部证据 |
| 第 7 次读取前守卫及三次拦截收尾 | 上午合成单测 7/7；真实模型调用 0 | record-real-acceptance-2026-10-25.evidence/guard-tests.json；N/A；局部证据 |
| 纯文本收尾重试 | 上午 text_only 重试成功；异常调用 failure 未观察到 | record-real-acceptance-2026-10-25.evidence/check-4de58396-a5e0-4085-a867-83533e81509a.json；4de58396-a5e0-4085-a867-83533e81509a；局部证据 |
| 缺 gaps 相邻边界 | 本轮合成 8/8 | record-real-acceptance-2026-10-25c.evidence/gaps-tests.json；N/A；局部证据 |

本轮当前负例另有不存在的批量项、材料缺计算输入、两份 partial 显式降级及当前合成测试的错误来源/范围、未实际交付、跨运行/版本拒绝。空检索精确执行、异常调用收尾等旧未观察分支仍未验证，不因代码未变升级为通过。

## 模型统计与新建对象

按本轮显式 10 个 run_id 关联 llm_call_audit，共 **120** 个 HTTP attempt，模型均 **qwen3.8-27b**，task 均 patient_record_skill_run，status_code 均 200。MiniMax 模型/端点调用 **0**，非 qwen 调用 **0**，缺原始端点审计 **0**。端点仅在 DB 计算禁用布尔/计数，不输出原值；启动前及结束核验病历路由启用且非禁用端点。逐运行明细见 summary.json。
正常派生对象计数：{'skills': 0, 'skill_versions': 0, 'encounter_run_bindings': 9, 'qa_contexts': 187, 'returned_sources': 1546, 'output_files': 0}；无新技能、新版本、新发布。skills/skill_versions 的 0 是整个取证时间窗口计数，其余按显式 run_id。全部新运行 ID 见 inventory.json，父子关系见 batch.json。

## stale 前后与交付

stale_acceptance.py 前后均为同 8 项 stale，离线指纹与现场 API 匹配。正式登记没有写回，草稿没有批准字段，所以 stale 保持不变是预期结果，不是取证未完成。stale-before.json、stale-after.json 记录原脚本 sha256 与隔离执行方式。

交付：本报告、record-real-acceptance-2026-10-25c.evidence/、record-real-acceptance-2026-10-25c.registration-draft.json。草稿沿用 real_data / passed 记录结构，精确 entry/binding、revision、implementation_hash、完整 dependencies、数据集/协议/结果指针及报告 sha256；approved_by/approved_at 全为 null。delivery-check.json 和 manifest.json 为最终边界、隐私标识、hash 及清单核验。

## 与上一轮差异及遗留风险

| 项目 | 上一轮 | 本轮 |
|---|---|---|
| revision | 383e1e6be | 779a3f2e3（#1144） |
| 真实运行 / 模型调用 | 9 / 80 | 10 / 120（含用户已启动 4 例）；覆盖不同，不作性能比较 |
| 数据集 | 四例 | 原四例 + 用户复跑附加一例 |
| 精确模板完整成功 | 4/6 | 6/7 |
| 病历引用 / 依据 | 43/43、14/14 | 57/57、22/22 |
| 计算 | 8 项预取复算 | 8 项预取 + 3 条模型选入 calc_ 的保留/宿主绑定/复算 |

- 临床判断、缺适应证等业务结论及 not_applicable 分类未做药师复核。台账齐全与 completed 不等于临床正确或全文已读。
- 计算的选入事实 3/3 保留；全部工具生成 6 次中 3 次未选入最终模型报告，不能把“所有计算自动进入报告”登记为能力。当前真实模型未显式写错计算来源，warning 替换分支仅有合成证据。
- 两份 partial 与未读材料均保留；预取计算样本本身报告 partial，计算能力成功仅指 8 项算术和来源，不抹去其报告缺口。
- 用户复跑早于本代理首张指纹快照；部署关联依据用户重启说明及前后监听/revision/字节，不是逐调用代码指纹。
- 原文未知/过期 cursor、院内 unit 定位、精确空检索与部分异常收尾未专项实测；长页有续读引用，不宣称已读到 has_more=false。
- 增量负例按未变局部路径复用；不等于所有分支均在新 revision 重跑。正式登记仍需用户独立审阅及批准。

**READY：当前 8 项取证完成，未批准草稿已交付；不实施正式登记、提交或发布。**

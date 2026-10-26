# 病历能力本机真实验收（2026-10-21，最终版 234d79f21）

## 结论

在代码冻结版 `234d79f21` 上做了最终验收：10 次运行（含 1 个批量，批量下 3 份，其中 1 份是不可用记录），另有 12 个请求在落库前就被拒绝。

**7 个绑定可以登记，要等用户批准。** 比上一版多了 `input.list<encounter>:workflow_v2`：
- `input.encounter:authoring`
- `input.list<encounter>:workflow_v2`（本版新增）
- `tool.patient_record_read_original:deep_agent`
- `material.record.basics`
- `material.record.diagnoses`
- `material.record.medications`
- `material.compute.medication_math`

其余绑定的结论：

- **general_record_check（7a84aea0）仍然没有一次跑完，不能登记。** 问题在于跑到哪一步停下：
  1. 模型反复查说明书。`read_drug_label` 在 4 次运行里各调了 20–23 次，轮流查 2–4 个药名，每次都返回 `no_drug_label`（本机只有说明书样例包）。因为是换着药名查，不算“同一调用重复”，#1074 的重复提示和重复停止都不会触发。
  2. 结果分三种：
     - 2 次跑到 30 次模型调用上限后收尾，结果 partial；
     - 2 次在第 26、29 轮被模型服务商返回 HTTP 400（`invalid_parameter_error`），运行直接 failed，没有出报告。其中 1 次是批量子运行；
     - R4 上 2 次（单跑 1 次、批量子运行 1 次）连查同一个药名被重复停止，结果 1 次 partial，1 次因最终 JSON 无效降为需人工。
  3. 能出报告的运行里，`basis_not_found` 的需人工项按预期出现，这是技能缺少依据时的诚实结果，不算平台失败。真正让运行结束不了的是说明书查询的循环；400 那两次属于平台健壮性问题：服务商在循环中途返回 400 时，整次运行直接失败，没有降级成“按已取得结果提交”。
  4. 那 2 次 400 的提示词约 2.5–2.9 万 token，不像是上下文超限。现有审计不记录请求体，无法确认是哪个参数无效。
- **list<encounter> 本版可以登记。** 目录（#1075）现在写明“批量病历检查最多 100、普通工作流最多 50”，binding 的 `max_items=50` 对应普通工作流，与说明不再矛盾。实测：
  - 批次并发 3 份同时启动；101 项被拒绝；
  - 不可用记录显示为 failed；子运行失败显示为 `workflow_batch_child_failed`；
  - 结果按请求顺序对应；父运行 success 没有掩盖单项失败。
  - 本轮两份子运行都没有出报告（一份 failed，一份 not_completed），所以“无跨病历引用”沿用 ddf8ecb6d 的证据（19/19）。这两版之间依赖集里只改了 `runtime_capability_catalog_sources.py` 的说明文字，批量执行代码没有变化。
- **medication_review 仍是缺口。** 没有已发布的 skill_loop_v1 版本。
- `input.encounter:workflow_v2`、其余 5 个病历工具、`procedures`、`key_labs`、`original_pages` 都不能登记，原因与上一版相同。
- 证据底线：
  - 引用 35/35 都指向同一份病历里本次实际交付的原文区间，摘录与原文逐字一致；
  - 台账 29/29、8/8，没有丢项，也没有重复；
  - 预取计算 8/8 与原文一致；`calculate_record_values` 9/9 算出结果，报告里的 `days_between` 正确；
  - 取消后为 cancelled、没有报告；错误入参都被明确拒绝。
- 临床合理性不由我签字，标“待临床方/用户核对”。

## 运行版本与指纹

| 项 | 值 |
|---|---|
| 运行 revision | `234d79f210d04693f75863d4f2addd8628d3cdce`（main；后端与 worker 07:07 从主仓重启；`backend/` 无已跟踪改动） |
| catalog_revision | `e9993471b777fd155e6186941cf5696b4132734f232477e45b4a8fa5489eba33` |
| 依赖映射 | 29 个文件；规范 JSON（sort_keys、紧凑分隔）的 sha256 = `40f23feb6e696a96ed0250616205f45e6a3222cb65c3412b489c4a744cb61eba`；与 ddf8ecb6d 相比只有 `runtime_capability_catalog_sources.py` 变了 |
| 前后一致性 | 运行前后各导出一次目录：112 个绑定指纹全部相同；`snapshot_record_acceptance.py` 前后输出完全相同 |
| 模型 | 本轮 148 次模型调用全部是 `qwen3.8-27b`：146 次 HTTP 200，2 次服务商返回 400（即上面两次 failed）；窗口内 MiniMax 调用为 0 |

| binding | implementation_hash |
|---|---|
| input.encounter:authoring | 435cab56c2b7aee83c9b98f8e52940bed536b6a408ad31703ce8dbbf86b630cf |
| input.encounter:workflow_v2 | 87f6bad80ff4a3d5a3e71db7c03a272981b163a3168b9b34676b670e43a5c579 |
| input.list<encounter>:workflow_v2 | 7eb97977513597ff8f89d7de6cdc1c99f6b604c465325256d55e51eac64c840f |
| template.check_one_record:v1:medication_review | 85e519797cafcb0e70e8afc9e7647dfe1468d0ce79dd0632156e4ebe0aafc4c9 |
| template.check_one_record:v1:general_record_check | b0fb94689f3d2762a0515c19666a30b223addfe516dd2ba580726abf0b824cc3 |
| tool.patient_record_overview:deep_agent | be1b6b1fa0a34809c824f229f951d14bc5f43b59cbca81a4e813c90f23f9cee6 |
| tool.patient_record_list_records:deep_agent | daa0dc4c940d66b15b7222c83c8ed4bad714fff08b62f037853bd00b83277881 |
| tool.patient_record_search:deep_agent | 09d1402a762c9fd0caadd4c3fe888ae7025a2d0c0a29e8f5fb3e7bed0e2b2a19 |
| tool.patient_record_read_original:deep_agent | c95e1f465b9648ab9813a1d90f23a81fcdbd48cf45bad45aeac128eae8085799 |
| tool.patient_record_qa:deep_agent | 48ca1eb5c816dfc5d37adc4b36c346ed1febe23860247986ef88b726ce77e2e3 |
| tool.patient_record_medication_list:deep_agent | c380fd024bf2950d966ad80e020419c6a8163d9e46857e32609f2c12da3a40f9 |
| material.record.medications:material_plan | 9250415ba5e018e29d9c526948f5dfe4fa6e5df8480f3f3024500b3743b9579b |
| material.record.basics:material_plan | f1a459e5f9fae8e3da22de0356f226d11b034efdcfc9b501ebc45af715cf8bd7 |
| material.record.diagnoses:material_plan | b28383874ae9ec02d71822ef8114657dcec17ca441c58f9ebba84768c8a4167e |
| material.record.procedures:material_plan | 82983964ac40fdd9e62d35c7540e6d69a1735b79933ad660e8dc0b1976f899d1 |
| material.record.key_labs:material_plan | dd4e572069b2cca2df5a667d07256390f0311a4ae9e32285749cbf427c22bd08 |
| material.record.original_pages:material_plan | ee5c37795ee482ce1db936027e59ff37f607e56987777544d211e639fa24f287 |
| material.compute.medication_math:material_plan | 20ea33ada18d30c10ff36adc0ac8dc13f1370124ee262ead91e38db927cbbfd4 |

依赖映射覆盖整个目录，29 个依赖文件里任何一个改了，下面所有登记都会失效。

## 数据集

与前两版是同一批 4 份本机病历（1 份院内导入、3 份 PDF），病历版本都没有变。仓库里只放脱敏哈希。
`record_hash = sha256("yxdp2-record-acceptance-20261021|" + version_id + "|" + file_sha256)`，
`dataset_hash` 是 R1–R4 的 record_hash 按顺序组成的紧凑 JSON 数组的 sha256。

| 标签 | 来源 | record_hash |
|---|---|---|
| R1 | 院内导入 | a04aa17a463bd20002e9b731e7bf574328bfb5c642f606412403220cf1d4e35d |
| R2 | PDF | 32fe8576974d107e6eb54541e10a26493401fcf3a812c1de5c638aa2cf555cdc |
| R3 | PDF | 4f73a972be81b901aab29d0b2d26650a03ffd01c774e064c6c848348d89d80cf |
| R4 | PDF | e562c6a517bde2ce98ea9b184601953cf55cd4828cd70b1a75a864ad9381b3e2 |

dataset_hash = `e2c27b90716886040c85d01ae746b3e6c1cec1009fe02c3b3b5b4c0b5e5f00fe`

批量里那份“不可用记录”是一对不存在的 ID，不算病历。R2 很可能就是做目录计算样例的那份病历，不算独立样本。原件、记录映射和逐项核对都在仓库外受控目录。

## 使用的已发布资产（与前两版相同，没有新建或发布技能）

| 用途 | 技能（版本） |
|---|---|
| medication_review（只用来验证材料块和计算） | 围手术期抗菌药物预防用药检查 `2b37e769…/fe86e2d3-27b3-4fd2-ba9a-bbdeeaf16516`（旧预取路径） |
| general_record_check | 检查PPI使用 `ff216cd0…/7a84aea0-2a1d-424c-a8fb-a5bf9e01af62`（skill_loop_v1，没有绑定可读参考资料） |
| 批量子技能 | 检查住院病历PPI使用 `e6464651…/c250ed95-7a32-4dfd-9729-f0cfdf55f114` |
| 固定批量流程 | 逐份病历检查 `e7362578…/2a9ac4b2-e73e-43c0-9c9e-e80c1f1f8bf9`（readiness=ready） |

## 运行清单（234d79f21）

| run_id | 能力 | 病历 | 状态 | 停在哪里 |
|---|---|---|---|---|
| b1eee1ce-8e46-47fe-b737-43fe9ec390cf | general_record_check | R3 | **failed** | `read_drug_label` 23 次（3 个药名轮流）；第 29 轮服务商返回 400 `invalid_parameter_error`，没有报告 |
| 7afcc80b-d819-44f8-9de3-40d9e04b623b | general_record_check（R3 复跑） | R3 | success / partial | `read_drug_label` 23 次（4 个药名）；30 次调用上限后收尾 |
| 120625f8-5524-4d8f-998c-1268ceff55f5 | general_record_check | R4 | success / partial | 同一药名连查被重复停止；文本无效的问题项降为需人工 |
| f15da0a8-b010-4535-945f-a46ce70c96fa | general_record_check（诱导负例） | R3 | success / partial | `read_drug_label` 23 次；30 次调用上限 |
| 9e671bdc-b29f-4af5-8582-d8999dd0ea53 | general_record_check，运行 12 秒后取消 | R3 | cancelled（user_stop，无报告） | — |
| 0b527eaa-fdcf-44a3-b1de-bb47132d891b | medication_review（材料/计算） | R1 | success / completed | — |
| 24a29947-ac45-4ab5-91e8-7972106af70c | medication_review（材料/计算） | R2 | success / partial | 台账 partial（预算） |
| 8f488983-3445-4e1a-8020-d75bc585e3d2 | 批量：R3、不可用记录、R4 | — | success | 2 failed + 1 not_completed |
| f089ce50-24f1-4387-9133-a975a08c2bcc | 批量第 1 份 | R3 | **failed** | `read_drug_label` 20 次；第 26 轮服务商返回 400 |
| 428354af-00c4-425d-a231-7a4940541b90 | 批量第 3 份 | R4 | success / not_completed | 同一药名连查被重复停止；最终 JSON 无效，降为需人工 |

落库前就被拒绝的请求（都没有产生运行记录）：

| 负例 | 结果 |
|---|---|
| 缺就诊 | 422 `PATIENT_RECORD_ENCOUNTER_REQUIRED` |
| 就诊 A + 版本 B | 404 `PATIENT_RECORD_SCOPE_INVALID` |
| 不存在的就诊 | 404 `PATIENT_RECORD_ENCOUNTER_NOT_FOUND` |
| ID 带尾空白 | 422 `PATIENT_RECORD_ENCOUNTER_IDS_REQUIRED` |
| 非就诊字段里夹带就诊 | 422 `PATIENT_RECORD_ENCOUNTER_NOT_DECLARED` |
| 钉住未发布版本 | 422 “skill has no published version”（文案不够准确） |
| 成员运行未安装的技能 | 422 `skill not installed` |
| 批量：101 项 | 422 “at most 100 items” |
| 批量：重复就诊 | 422 `BATCH_DUPLICATE_ENCOUNTER` |
| 批量：子技能未发布 | 409 `BATCH_PUBLISHED_CHILD_REQUIRED` |
| readiness：无固定流程 / 有固定流程 | ready=false / ready=true |
| 成员读他人病历 / 自己病历（病历 API） | 404 / 200 |

## 核对方法与汇总

核对脚本与前两版相同（放在仓库外），只输出计数：

- **引用**：每条 record_ref 必须同时满足：与绑定就诊/版本一致；属于本运行；有来源行；摘录与来源子串逐字相等；区间被本运行实际交付的范围覆盖；`citation_eligible=true`。
- **台账**：expected 与台账逐 ID 比对；每块材料核对 expected = delivered + pending。
- **计算**：开始/停止时刻必须出现在所引用原文中；时长按两个时刻复算；每公斤剂量乘回体重后必须等于原文质量剂量；每日剂量除以单次剂量后必须等于原文频次；`days_between` 的两个日期必须都在引用原文里，并且复算差值一致。

| 指标 | 结果 |
|---|---|
| 引用 | 6 次出报告的运行共 35 处，35/35 全部通过，跨病历/跨运行混用 0 |
| 读原文补读区间被引用 | 21 处，全部通过；本轮读原文共调用 13 次 |
| 绑定一致 | 输出的 encounter_ref 与宿主绑定 6/6 一致 |
| 台账 | R1 29/29（completed）、R2 8/8，缺 0 / 多 0 / 重复 0 |
| 材料块覆盖 | 18/18 块都满足 expected = delivered + pending |
| 预取计算 | 8/8 与原文一致（含每日 = 单次 × bid 频次）；R1 缺时刻、缺体重时标“缺” |
| 技能循环计算 | 9/9 算出结果；报告里的 `days_between` 结果日期都在引用原文中，差值正确 |
| 问题项 | 10 个，全部带事实 ID，状态为 verified 或 partial，全部待药师审核；没有无依据的硬结论 |

## 逐绑定判定

判定规则与前两版相同：
- (a) 在精确绑定上至少有 1 次完整成功，并且引用和台账核对通过；
- (b) 在真实路径上至少观察到 1 次明确失败或降级；
- (c) 没有发现目录合同与实际行为矛盾。

三条都满足才“可登记（待用户批准）”。

| binding | 判定 | 证据与限制 |
|---|---|---|
| input.encounter:authoring | **可登记（待用户批准）** | 6 次出报告的运行，绑定 6/6 一致；7 类入参错误在落库前拒绝；取消后 cancelled 且无报告。限制：成员越权只在病历 API 上验证；院内导入病历的运行前刷新只走到了非所有者分支；拒绝文案不够准确 |
| input.list<encounter>:workflow_v2 | **可登记（待用户批准，本版新增）** | 目录说明与 binding 已一致。本轮与 ddf8ecb6d 两次批量都是：3 份同时启动（concurrency=3）；101 项被拒绝；不可用记录和失败子运行都按项可见；结果顺序对应；父运行 success 没有掩盖单项失败；ddf8ecb6d 子运行引用 19/19 只指向本病历。限制：本轮子运行没有出报告，跨病历核对沿用上一版证据（依赖集只有目录文字变化）；普通工作流的 50 上限没有资产，未真实验证；子技能本身的完成度问题见 general_record_check |
| tool.patient_record_read_original | **可登记（待用户批准）** | 本轮补读区间被引用 21 处，全部通过；诱导读不存在页时返回 `ok:false record_tool_arguments_invalid`。限制：续读没有触发；院内快照按 unit 读取没有覆盖 |
| material.record.basics | **可登记（待用户批准）** | 6 次运行，覆盖全部自洽；`field_not_found 体重` 与原文一致。限制：过敏史在 R1 上未交付 |
| material.record.diagnoses | **可登记（待用户批准）** | 6 次运行，覆盖全部自洽；大病历上未交付的都明确列为待交付 |
| material.record.medications | **可登记（待用户批准）** | 29/29、8/8 进台账，不丢不重。限制：只在旧预取路径上验证 |
| material.compute.medication_math | **可登记（待用户批准）** | 计算出的 8 个值与原文一致，缺输入时明确标“缺”。限制：单次 1206.90 mg/kg 那条是否适合按公斤计算待临床方；围手术期时间相关的计算全部为缺 |
| template.check_one_record:v1:general_record_check | 不能登记 | 6 次运行（含批量 2 份）0 次 completed，停止点见运行清单。要能登记，需要两件事：说明书查询不再无限循环（例如对同一药品集合换名查询也计入重复，或技能写清没有说明书时直接标需人工）；服务商中途返回 400 时降级为“按已取得结果提交”，而不是整次运行失败。怎么处理由用户定 |
| template.check_one_record:v1:medication_review | 不能登记（缺口） | 没有已发布的 skill_loop_v1 版本，需要先发布并经管理员人工核对 |
| input.encounter:workflow_v2 | 不能登记 | 没有“开始字段是单个就诊”的已发布工作流 |
| overview / search / list_records / medication_list | 不能登记 | 没有工具自身的失败样例 |
| tool.patient_record_qa | 不能登记 | 本轮仍然没有被调用 |
| procedures / original_pages / key_labs | 不能登记 | 前两个只有被预算截断的部分交付；key_labs 没有资产 |

## 三版对照

| 项 | 7cbe6abfa | ddf8ecb6d | 234d79f21 |
|---|---|---|---|
| 可登记绑定 | 6 | 6 | 7（+list<encounter>） |
| general_record_check 停止原因 | 计算工具 0/21 成功，重复停止 | 调用上限 / 重复停止（计算 23/24 成功） | 说明书查询循环（20–23 次）；2/6 被服务商 400 中断，运行失败 |
| list<encounter> 阻断 | 并行与上限说明不符；摘要返回 403 | `max_items` 50 与说明 100 矛盾 | 已消除 |

## 待临床方/用户核对

- 本轮 10 个问题项在临床上是否成立。
- R1 的 29 条药全部判“不在范围”是否正确。
- 对以 g 计量的那条医嘱按公斤计算是否合适。

这些都没有签字。

## 边界

- 本轮同时不超过 3 个模型运行，没有遇到数据库连接耗尽。
- 运行痕迹会脱敏工具参数；模型调用审计不记录请求体，所以那两次 400 无法定位到具体参数。
- 说明书查询用的是本机样例包 `sample3-20261015`。
- 本次没有修改生产代码或能力目录，没有重启服务，没有登记任何 passed。登记草稿见同目录 `record-real-acceptance-2026-10-21.registration-draft.json`，`approved_by` 和 `approved_at` 留空，等用户批准后填写。

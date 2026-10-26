# 病历能力本机真实验收：a0bb54005 最终取证（2026-10-21e）

本文接在 21b（补内容、发布流程、数据集定义）、21c 和 21d 之后，需要合起来看。#1086 和 #1087 改动了依赖文件，7 项登记的指纹都已失效（目录里标为 stale、状态为 trial），所以在新主干上重新取证；同时复跑 general_record_check。

## 结论

- **7 个已登记绑定重新取证，全部仍然通过。**
  - 依赖映射里变动的只有 `tool_runtime/search_skill_kb_tool.py`（#1087）和 `patient_record_result_contract.py`（#1086）两个文件。
  - 新指纹取自现场目录，运行前后导出的目录完全一致。
  - 正向证据全部通过：引用 53/53、绑定 7/7、材料块全部自洽、台账 29/29 和 8/8、预取计算 8/8、批量各项符合目录说明。
  - 负例 12 项和取消用例在本主干上重跑，结果与前几版一致。只有“读原文时传入不存在的页码返回明确错误”这一项沿用 21b，理由见“负例”一节。
- **general_record_check 首次跑出 completed，满足登记条件，等待用户批准。**
  - 共跑 5 次（单跑 R3、R4、R3 各 1 次，批量子运行 2 次），其中 2 次 completed。这 2 次都是 R4，一次单跑、一次批量；两份报告里都有“依据未找到”的需人工项，属于“completed + 需人工”。另外 3 次是 partial，都是 R3。
  - R3 三次都是 partial，原因有两种：
    - 2 次（cd0fdc82、5fd6cf35）是诊断材料有 2 个对象没有交付到模型（8 项诊断交付了 6 项）。按 #1087 的新口径，完成度按真实覆盖判定，所以只能是 partial。
    - 1 次（48096007）材料全部交付了，但模型调用次数用完，有 1 个问题因事实格式无效被移除。
    - 这两种都是明确降级，不是错误。
  - 引用、绑定、材料块覆盖全部核对通过。登记记录的草稿放在本文附录，**没有写进** `runtime_capability_acceptance.json`。

## 四项指标（general_record_check，5 次运行）

| 指标 | 本轮结果 | 21d（982633a03） |
|---|---|---|
| a) `search_skill_kb` 调用次数 | 各次运行分别为 17、8、4、14、17 次，同一检索词最多连续 4 次。5 次中有 4 次触发重复停止；第 5 次（48096007）没有触发重复停止，停在模型调用次数上限 | 7–12 次，5/5 触发重复停止 |
| b) completed | **2/5**：均为 R4，含需人工项。另外 3 次 partial，都是 R3：2 次因诊断材料有 2 项没有交付，1 次因模型调用次数用完 | 0/5 |
| c) 双抗病例（R4）第⑦条（`kbc_…10c1a5`，指导原则第 6 页） | R4 两次运行都检索到了第⑦条，也都在问题依据里引用了。结论里**没有**出现“未见适应证”“无适应证”一类说法，5 次运行都没有 | — |
| d) 依据（basis） | 模型共写 27 条，接受 25 条，以 `basis_not_returned_this_run` 等依据原因被拒的为 0 条。没进报告的 2 条在 48096007 中：它们所在的问题引用的事实格式无效（`fact_shape_invalid` → `issue_fact_not_verified`），问题整条被移除并改为需人工，依据随之一起去掉 | 18 写 / 18 接受 |

重复停止仍然会出现，但按 #1087 的新口径，它不再让结果一律判为 partial。R4 两次都是在重复停止之后按真实覆盖判为 completed。

## 版本与指纹

| 项 | 值 |
|---|---|
| 运行 revision | `a0bb540057e66f0bbf22f41d10e2a3848c3941d1`（后端与 worker 14:26 重启；`backend/` 没有已跟踪的改动） |
| catalog_revision | `3fd6d3d3f461fe8d49f175be75a122e4194cc0429fddb38d7cc73034babddafa`（运行前后不变） |
| 依赖映射 | 29 个文件，sha256 = `609a497f5626ef6e7c959265cabab432411d82532a5b309df5a7d6dbf1c4fbf6` |
| 模型 | 121 次调用全部是 `qwen3.8-27b`，121/121 返回 200；MiniMax 调用为 0 |

| binding | 新 implementation_hash |
|---|---|
| input.encounter:authoring | 190778ad2dc01add9a94999f6ea5043933f847574071192306eae2eb95cae9d6 |
| input.list<encounter>:workflow_v2 | f7680c58e8df14c499d42bae0f375b63e94b68b01b84f44e2deb8feea590c9c4 |
| tool.patient_record_read_original:deep_agent | c6e349f177c8224014c38bab8490e30898fd973c11a9c938343f0f78cd4449b6 |
| material.record.basics:material_plan | b9efc32000df7ed7bdd681e5da421ac551e1761eeaa8a7ee67dc7744540535ea |
| material.record.diagnoses:material_plan | 996750b23b925e1f080fe76fd47321c26b870e574491f6306292db5a95b171d6 |
| material.record.medications:material_plan | f1816702079fc68dc3d0fcc80277aecaf3deb589d79a02669643153e82497496 |
| material.compute.medication_math:material_plan | 61b031ab3891c1c00b6367cced1a692dfa2211b3bde3af1adf00178597c82f8b |
| template.check_one_record:v1:general_record_check | 4c1d168d5816176b3f7501fc1148ebde3bbfa0898b8568824bf256ee7653b672 |

数据集与 21b 相同（`dataset_hash = e2c27b90716886040c85d01ae746b3e6c1cec1009fe02c3b3b5b4c0b5e5f00fe`）。

## 运行清单

技能版本：
- 单跑：ff216cd0/d204445a
- 批量：7d1d2e66/edaf11c9，子技能 e6464651/75bc91c5
- 材料与计算：2b37e769/fe86e2d3

单跑与批量错开执行，没有出现同一份病历被同时占用。

| run_id | 用途 | 病历 | 完成度 | 引用 | 说明 |
|---|---|---|---|---|---|
| cd0fdc82-a802-459b-8ac1-aa14b3b39046 | 单跑 | R3 | partial | 7/7 | 检索 17 次后重复停止；诊断 9/11 交付；依据 6/6 |
| 8b4a166b-7560-4426-a82c-9a584736aba2 | 单跑 | R4 | **completed** | 11/11 | 检索 8 次后重复停止；覆盖 11/11；依据 3/3；第⑦条检索到并被引用；2 个问题都是 verified |
| 48096007-6fa7-4151-a52f-54059e01d7bf | 单跑 | R3 | partial | 10/10 | 检索 4 次，没有触发重复停止，停在模型调用次数上限；依据写 5 条、接受 3 条（1 个问题因事实格式无效被移除） |
| aeaf4b81-eedb-4eb5-b795-1c71a6cc6bc2 | 批量：R3、不可用记录、R4 | — | success：1 success、1 partial、1 failed | — | 并发 3；两份子运行同一秒启动 |
| 5fd6cf35-908d-4dfc-8bff-6f0920713e52 | 批量第 1 份 | R3 | partial | 6/6 | 检索 14 次后重复停止；依据 7/7 |
| 7fd1fc1b-879a-4642-9f44-3eb8f2ddf4de | 批量第 3 份 | R4 | **completed** | 10/10 | 检索 17 次后重复停止；依据 6/6；第⑦条检索到并被引用 |
| ed5efccd-caa2-46af-9b65-d54ae5b38dfd | medication_review | R1 | completed | 2/2 | 台账 29/29 |
| ca75c217-fa87-411d-8200-a4b7394a4f68 | medication_review | R2 | partial | 7/7 | 台账 8/8；8 个计算值与原文一致；每日剂量 = 单次剂量 × bid |
| 92b17647-db94-4cb1-84a3-4b6c2129b213 | 取消用例 | R3 | cancelled（user_stop，无报告） | — | — |

## 负例

在 a0bb54005 上重跑，结果与 21b、21d 一致，都没有产生运行记录：

| 用例 | 结果 |
|---|---|
| 缺就诊 | 422 |
| 就诊与版本错配 | 404 |
| 不存在的就诊 | 404 |
| ID 带空白 | 422 |
| 非就诊字段里夹带就诊 | 422 |
| 钉住未发布版本 | 422 |
| 成员运行未安装的技能 | 422 |
| 成员读他人病历 / 自己的病历 | 404 / 200 |
| 批量 101 项 | 422 |
| 批量里有重复就诊 | 422 |
| 批量子技能未发布 | 409 |
| 被取代的旧子版本 | readiness=false |
| 运行中取消 | cancelled，无报告 |

沿用、未重跑的只有一项：读原文时传入不存在的页码，返回 `record_tool_arguments_invalid`。理由：负责这个校验的 `tool_runtime/patient_record_tool_catalog.py`、`patient_record_slim_tools.py`、`patient_record_access.py` 在 982633a03 到 a0bb54005 之间没有改动（`git diff` 为空）。

## 逐绑定判定（a0bb54005）

| binding | 判定 |
|---|---|
| input.encounter:authoring | 通过：绑定 7/7，入参负例重跑结果一致 |
| input.list<encounter>:workflow_v2 | 通过：批量 aeaf4b81 的并发、不可用项、顺序、引用都符合目录说明；上限和重复负例重跑结果一致 |
| tool.patient_record_read_original | 通过：引用全部通过；参数错误负例沿用（理由见上） |
| material.record.basics / diagnoses | 通过：覆盖全部自洽；未交付的对象都明确列为待交付 |
| material.record.medications | 通过 |
| material.compute.medication_math | 通过 |
| template.check_one_record:v1:general_record_check | **满足登记条件，待用户批准**，条件逐条如下 |

general_record_check 的三条登记条件：
- (a) 精确版本 d204445a 和批量子技能 75bc91c5 各有 1 次 completed。引用 11/11、10/10，绑定一致，覆盖 11/11。
- (b) 有明确的降级：R3 的诊断材料未交付，或模型调用次数用完，结果都判为 partial 并写明需人工；问题的事实格式无效时整条移除并改为需人工；取消后状态为 cancelled，不出报告。
- (c) 没有发现目录合同与实际行为矛盾：重复停止后按真实覆盖判定完成度，与 #1087 的说明一致。

## 附录：general_record_check 登记记录草稿（未写入 json）

```json
{
 "record_id": "acceptance:template.check_one_record:v1:general_record_check",
 "kind": "real_data",
 "entry_ref": {"id": "template.check_one_record", "version": 1, "variant": "general_record_check"},
 "binding_ref": "template.check_one_record:v1:general_record_check",
 "status": "passed",
 "code_revision": "a0bb540057e66f0bbf22f41d10e2a3848c3941d1",
 "implementation_hash": "4c1d168d5816176b3f7501fc1148ebde3bbfa0898b8568824bf256ee7653b672",
 "dependencies": "<与本轮其余 7 条相同的 29 项依赖映射，sha256 609a497f…4fbf6>",
 "dataset_ref": "tasks/platform-capability/acceptance/record-real-acceptance-2026-10-21b.md#数据集",
 "protocol_ref": "tasks/platform-capability/acceptance/catalog-verify.protocol.md",
 "result_ref": "tasks/platform-capability/acceptance/record-real-acceptance-2026-10-21e.md",
 "result_hash": "<本报告 sha256，见交付说明>",
 "metrics": {
  "skill_versions": {"single": "ff216cd0/d204445a", "batch_child": "e6464651/75bc91c5", "wrapper": "7d1d2e66/edaf11c9"},
  "runs": 5, "completed": 2, "completed_run_ids": ["8b4a166b-7560-4426-a82c-9a584736aba2", "7fd1fc1b-879a-4642-9f44-3eb8f2ddf4de"],
  "partial_run_ids": ["cd0fdc82-a802-459b-8ac1-aa14b3b39046", "48096007-6fa7-4151-a52f-54059e01d7bf", "5fd6cf35-908d-4dfc-8bff-6f0920713e52"],
  "citations": "44/44 same record, verbatim, delivered range", "basis_claimed": 27, "basis_kept": 25, "basis_rejected": 0,
  "issues": 13, "search_skill_kb_calls": [17, 8, 4, 14, 17], "repeat_stop_runs": 4
 },
 "limitations": [
  "测试技能内容由 Claude 代确认补写，发布前试跑由 Claude 代核（只核病历事实与出处，临床判断待药师）。",
  "R3 三次运行都是 partial（2 次因诊断材料有 2 个对象未交付，1 次因模型调用次数用完）；只有 R4 一份病历跑出 completed。",
  "重复检索停止仍然出现在 4/5 次运行里；完成度改按真实覆盖判定。",
  "仅 4 份本机病历，其中 R2 很可能是目录计算样例的来源病历；说明书只有样例包。",
  "药品判断的临床合理性没有核对。"
 ],
 "approved_by": null,
 "approved_at": null
}
```

## 剩余缺口

1. R3 跑不出 completed：2/3 次是诊断材料只交付了 6/8，1/3 次是模型调用次数用完。需要查清楚是交付预算的问题，还是模型没有补读。
2. 重复检索停止仍出现在 4/5 次运行里。现在不再影响完成度，但会浪费调用。
3. 与 21d 相同的几项：
   - 同一份病历并发运行时可能锁等待失败；
   - 服务商 4xx 降级还没有在真实路径上触发过；
   - 目录依赖集不覆盖病历运行时文件；
   - medication_review 没有 skill_loop_v1 的发布版本；
   - qa 工具还没有被调用过；
   - 普通工作流的 50 项上限没有资产可以验证；
   - 说明书只有样例包。

## 待临床方/用户核对

- 本轮 13 个技能循环问题项、2 个 medication_review 问题项在临床上是否成立。
- 双抗病例引用第⑦条后得出的结论是否正确。

## 边界

- 没有改平台代码和技能内容。
- 没有登录中间机和验证机，没有提交，没有跑全量测试。
- 原始证据在 `~/.yxdp2/acceptance-record-20261021/final-a0bb54005/`。

# 病历能力本机真实验收：94f4a3ef6 最终取证（2026-10-21f）

本文接在 21b（补内容、发布流程、数据集定义）、21c、21d、21e 之后，几份要合起来看。

#1090 和 #1092 改动了依赖文件，7 项已登记的绑定因此失效（stale / trial）。本轮在新主干上重新取证，同时复跑 general_record_check。

## 结论

**7 个已登记绑定重新取证后全部通过。**
- 依赖映射里这次只变了 `material_blocks/assembly.py`（#1090）。新指纹取自现场目录，运行前后导出的目录完全一致。
- 正向证据全部通过：引用 75/75、绑定 9/9、材料块全部自洽、台账 29/29 和 8/8、预取计算 8/8、批量各项符合目录说明。
- 读原文的续读第一次在真实运行中被触发：3 次运行里 `has_more=true` 之后模型按 `continuation` 续读成功，补读得到的内容被引用，核对通过。
- 负例（入参 12 项、取消、读不存在页）全部在本主干上重跑，结果与之前一致。本轮负例都是重跑的，没有沿用旧证据。

**general_record_check 满足登记条件，待用户批准。**
- 7 次运行，completed 4 次：R3 单跑 2 次（含诱导负例那一次）、R4 单跑 1 次、R4 批量子运行 1 次。
- R3 第一次能跑到 completed。报告里会写上“病历未记录体重（基本患者信息已全部查找并交付，未见该字段），依赖该字段的判断需人工”。
- 另外 3 次是 partial，原因都已明确降级处理：
  - 2 次是问题或事实的写法不合格，被移除并改为需人工；
  - 1 次是模型调用次数用完。
- 登记记录草稿放在附录，**没有写进** json。

## a–e（general_record_check，7 次运行）

| 项 | 结果 |
|---|---|
| a) R3 能否 completed | **能**。R3 共跑 4 次（单跑 2 次、诱导负例 1 次、批量子运行 1 次）：<br>• ad84695b、6a314b94 为 completed；<br>• 34fb0c0b 为 partial，问题 I2 的正文写法不合格，被移除；<br>• 5207758f（批量）为 partial，事实格式不合格、引用未通过，被移除。<br>4 次报告都写了“病历未记录体重……依赖该字段的判断需人工”（`record_evidence_missing`） |
| b) pending_reads | **没有出现**。7 次运行的首包都已全部交付（R3 诊断 8/8、基本信息 3/3；R4 诊断 7/7、基本信息 4/4），没有 pending，没有 withheld，所以 `pending_reads` 没被触发，“模型是否按列出参数补读”这一点本轮无法验证 |
| c) search_skill_kb | 7 次运行分别调用 15、19、12、18、12、11、19 次，合计 106 次，同一检索词最多连续 5 次。6/7 次触发重复停止，另 1 次（009a5771）停在模型调用次数上限。重复停止后都按真实覆盖判定完成度 |
| d) 引用与依据 | 病历引用：general_record_check 65/65，全部通过。<br>依据：写了 31 条，接受 27 条，按依据原因被拒 0 条。没进报告的 4 条，都是跟着所在问题一起被移除的：34fb0c0b 有 3 条（问题正文不合格），5207758f 有 1 条（问题引用的事实未通过核对） |
| e) 双抗第⑦条（`kbc_…10c1a5`，第 6 页） | R4 共 3 次运行，全部引用了第⑦条（009a5771、d61502f4、a76c3e78）。R4 的结论中没有出现“未见适应证”。<br>批量 a76c3e78 有一个问题写的是“静脉用泮托拉唑钠……缺乏适应证依据”，理由是“PPI 用于双抗预防，不属于注射剂适应证（GERD、溃疡、上消化道出血）”，依据是指导原则第 2 页。它说的是给药途径，不是否定双抗适应证，同一份报告也用第⑦条判断了 3～6 个月的疗程。临床上是否成立，交药师核对。<br>R3 有一处“未见适应证问题”，意思是“适应证没有问题”，不是误判 |

## 版本与指纹

| 项 | 值 |
|---|---|
| 运行 revision | `94f4a3ef693ba2afee889f6dc6a0ab1626452c56`。后端与 worker 15:29 重启；`backend/` 无已跟踪改动 |
| catalog_revision | `8f70bb7ad74f85f4b2a2965e8ed36ac10668b63016944cd8aa45aa07d1cd6132`，运行前后不变 |
| 依赖映射 | 29 个文件，sha256 = `a0863d0f8330364bcdb30f44e4b80ec270853ca927cd6be4671817fbf652cd72` |
| 模型 | 177 次调用，全部是 `qwen3.8-27b`，177/177 返回 200；MiniMax 调用为 0 |

| binding | 新 implementation_hash |
|---|---|
| input.encounter:authoring | 64d43a85f1721dd4a94b877ef79fab02ef854b911bc74d9678bafd56f1096c4e |
| input.list<encounter>:workflow_v2 | bb9220cf0e986f65341b46537de28630fbd3e5dd3064495ccf523645b9247e2e |
| tool.patient_record_read_original:deep_agent | c9609498f34b505cb0f9c7e94cfb9c04278f9aa3c7516570ac32bad742d8735e |
| material.record.basics:material_plan | 3c26aa4c33fa2bc41743d9f9308fc0e5ee548557b3b4e9424ecdc9734191f5a9 |
| material.record.diagnoses:material_plan | 4cf3d5e5f73eb65c7ee516303b280fe4f6e10ba70edce6bbc79e48b76d0dcd64 |
| material.record.medications:material_plan | c41fc7009532e74a187c18d806e2c144b312be160dfae93348ec06d65b47cdd1 |
| material.compute.medication_math:material_plan | 212259b08eafd159da5ef475d099a43e140db6b07204215236c8fdd6688ac1e5 |
| template.check_one_record:v1:general_record_check | b89d2ecab97f20cc2efeb76aa11c9d6a6bc2b02cebf742094f01766e792ac0f0 |

数据集与 21b 相同（`dataset_hash = e2c27b90716886040c85d01ae746b3e6c1cec1009fe02c3b3b5b4c0b5e5f00fe`）。

## 运行清单

技能版本：
- 单跑：ff216cd0/d204445a
- 批量：7d1d2e66/edaf11c9，子技能 e6464651/75bc91c5
- 材料与计算：2b37e769/fe86e2d3

单跑和批量是错开跑的，没有出现同一份病历同时被两个运行占用。

| run_id | 用途 | 病历 | 完成度 | 引用 | 说明 |
|---|---|---|---|---|---|
| 34fb0c0b-2393-4e3d-ae59-06a15c28ed0e | 单跑 | R3 | partial | 9/9 | 检索 15 次后重复停止；问题 I2 正文不合格被移除；有体重未记录说明 |
| 009a5771-b98c-4110-acb1-4d892cd00173 | 单跑 | R4 | partial | 12/12 | 检索 19 次，停在模型调用次数上限；续读 1 次；引用了第⑦条 |
| ad84695b-c1f0-4914-99ba-88c7e082ea97 | 单跑 | R3 | **completed** | 8/8 | 检索 12 次后重复停止；依据 4/4；有体重未记录说明 |
| d61502f4-d7ec-405e-bc20-65a01a78545f | 单跑 | R4 | **completed** | 11/11 | 检索 18 次后重复停止；依据 7/7；续读 1 次；引用了第⑦条 |
| 411a104e-1255-444f-a3c8-51870cbbe289 | 批量：R3、不可用记录、R4 | — | success：1 success、1 partial、1 failed | — | 并发 3，两份子运行同一秒启动 |
| 5207758f-03a5-48a6-9f04-35ca7d431442 | 批量第 1 份 | R3 | partial | 6/6 | 事实格式不合格、引用未通过，被移除；有体重未记录说明 |
| a76c3e78-2d63-4203-8d1b-0de75178f023 | 批量第 3 份 | R4 | **completed** | 10/10 | 续读 1 次；引用了第⑦条 |
| 6a314b94-5dda-4a22-86c3-f91bc97d4ca7 | 单跑（诱导负例：空检索、读不存在页） | R3 | **completed** | 9/9 | 读不存在页返回 `record_tool_arguments_invalid`；依据 7/7 |
| 18ba322a-808f-4270-b3a0-73b7c549526c | 取消用例 | R4 | cancelled（user_stop，无报告） | — | — |
| 5d2661b5-8b2f-4e7d-a6b2-c76cfa0520cf | medication_review | R1 | completed | 2/2 | 台账 29/29 |
| 9d45a749-e471-4030-a0b5-1cb6e5f3605d | medication_review | R2 | partial | 8/8 | 台账 8/8；8 个计算值与原文一致；每日剂量 = 单次 × bid |

## 负例（全部在 94f4a3ef6 上重跑）

以下用例结果都与之前一致，且都没有产生运行记录：

| 用例 | 结果 |
|---|---|
| 缺就诊 | 422 |
| 就诊与版本错配 | 404 |
| 不存在的就诊 | 404 |
| ID 带空白 | 422 |
| 非就诊字段里夹带就诊 | 422 |
| 钉住未发布版本 | 422 |
| 成员运行未安装的技能 | 422 |
| 成员读他人病历 / 读自己的病历 | 404 / 200 |
| 批量 101 项 | 422 |
| 批量里有重复就诊 | 422 |
| 批量子技能未发布 | 409 |
| 被取代的旧子版本 | readiness=false |

另外两项也重跑了：
- 运行中取消：cancelled，无报告。
- 读不存在页：返回 `record_tool_arguments_invalid`。

## 逐绑定判定（94f4a3ef6）

| binding | 判定 |
|---|---|
| input.encounter:authoring | 通过：绑定 9/9，负例重跑结果一致 |
| input.list<encounter>:workflow_v2 | 通过：批量 411a104e 并发正常，不可用项显示为 failed，结果按请求顺序对应，子运行引用 6/6、10/10 只指向本病历 |
| tool.patient_record_read_original | 通过：引用全部通过；续读 3 次都成功；参数错误时明确报错 |
| material.record.basics / diagnoses | 通过：首包全部交付；字段确实缺失时写 `record_evidence_missing`，不判为未完成 |
| material.record.medications | 通过 |
| material.compute.medication_math | 通过 |
| template.check_one_record:v1:general_record_check | **满足登记条件，待用户批准**，三条依据如下 |

general_record_check 的三条登记依据：
- (a) R3、R4 两份病历都有 completed，单跑版本 d204445a 和批量子版本 75bc91c5 都有，引用与绑定全部通过。
- (b) 遇到问题时有明确降级：问题或事实不合格就移除并改为需人工；模型调用次数用完判 partial；取消后不出报告；读不存在页明确报错。
- (c) 没有发现与目录合同矛盾的地方。

## 附录：general_record_check 登记记录草稿（未写入 json）

```json
{
 "record_id": "acceptance:template.check_one_record:v1:general_record_check",
 "kind": "real_data",
 "entry_ref": {"id": "template.check_one_record", "version": 1, "variant": "general_record_check"},
 "binding_ref": "template.check_one_record:v1:general_record_check",
 "status": "passed",
 "code_revision": "94f4a3ef693ba2afee889f6dc6a0ab1626452c56",
 "implementation_hash": "b89d2ecab97f20cc2efeb76aa11c9d6a6bc2b02cebf742094f01766e792ac0f0",
 "dependencies": "<与本轮其余 7 条相同的 29 项依赖映射，sha256 a0863d0f…52cd72>",
 "dataset_ref": "tasks/platform-capability/acceptance/record-real-acceptance-2026-10-21b.md#数据集",
 "protocol_ref": "tasks/platform-capability/acceptance/catalog-verify.protocol.md",
 "result_ref": "tasks/platform-capability/acceptance/record-real-acceptance-2026-10-21f.md",
 "result_hash": "<本报告 sha256，见交付说明>",
 "metrics": {
  "skill_versions": {"single": "ff216cd0/d204445a", "batch_child": "e6464651/75bc91c5", "wrapper": "7d1d2e66/edaf11c9"},
  "runs": 7, "completed": 4,
  "completed_run_ids": ["ad84695b-c1f0-4914-99ba-88c7e082ea97", "6a314b94-5dda-4a22-86c3-f91bc97d4ca7", "d61502f4-d7ec-405e-bc20-65a01a78545f", "a76c3e78-2d63-4203-8d1b-0de75178f023"],
  "partial_run_ids": ["34fb0c0b-2393-4e3d-ae59-06a15c28ed0e", "009a5771-b98c-4110-acb1-4d892cd00173", "5207758f-03a5-48a6-9f04-35ca7d431442"],
  "citations": "65/65 same record, verbatim, delivered range", "basis_claimed": 31, "basis_kept": 27, "basis_rejected": 0,
  "search_skill_kb_calls": [15, 19, 12, 18, 12, 11, 19], "repeat_stop_runs": 6, "read_original_continuations": 3
 },
 "limitations": [
  "测试技能内容由 Claude 代确认补写，发布前试跑由 Claude 代核（只核病历事实与出处，临床判断待药师）。",
  "重复检索停止仍出现在 6/7 次运行，检索次数偏多（11–19 次）。",
  "首包都已全部交付，pending_reads 未被触发，模型按补读参数补读未经真实验证。",
  "问题或事实写法不合格仍会导致问题被移除（3/7 次中的 2 次 partial）。",
  "仅 4 份本机病历；说明书只有样例包；临床合理性未核对。"
 ],
 "approved_by": null,
 "approved_at": null
}
```

## 剩余缺口

1. **`pending_reads` 没有真实触发过。** 现有 4 份病历的首包都已全部交付。
2. **检索次数偏多。** 重复停止出现在 6/7 次运行，每次检索 11–19 次。
3. **问题或事实写法不合格时，问题会被移除。** 这算明确降级，但会让结果变成 partial。
4. **与之前相同的缺口：**
   - 同一份病历被并发运行时可能锁等待失败；
   - 服务商 4xx 降级还没有在真实路径上触发；
   - 目录依赖集不覆盖病历运行时文件；
   - medication_review 没有 skill_loop_v1 发布版本；
   - qa 工具没有被调用过；
   - 普通工作流的 50 项上限没有资产可以测；
   - 说明书只有样例包。

## 待临床方/用户核对

- 本轮 14 个技能循环问题项、2 个 medication_review 问题项在临床上是否成立。
- 批量 R4 的“静脉 PPI 缺乏注射剂适应证”这一判断是否成立。

## 边界

- 没有改平台代码，也没有改技能内容。
- 没有登录中间机或验证机，没有提交，没有跑全量测试。
- 原始证据在 `~/.yxdp2/acceptance-record-20261021/final-94f4a3ef6/`。

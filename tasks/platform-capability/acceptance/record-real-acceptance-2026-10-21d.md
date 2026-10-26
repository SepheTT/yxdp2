# 病历能力本机真实验收：982633a03 重新取证（2026-10-21d）

本文接在 21b（5ff8109cc，补内容、发布流程、数据集定义）和 21c（a9b8affdd，证据令牌修复后复跑）之后，三份要合起来看。本次只做一件事：#1082 改动了依赖文件，7 个已登记绑定的指纹随之变化，所以在新主干上重新取证。

## 结论

**7 个已登记绑定在 982633a03 上重新取证，全部仍然通过。**

- 依赖映射的 29 个文件中，只有 `patient_record_result_contract.py` 变了（#1082：计算事实的 `record_refs==[]` 现在按“没写”处理，自动展开实际输入的出处）。新指纹见下表，运行前后导出的目录一致，和现场一致。
- 正向证据全部通过：
  - 引用 50/50（来自同一份病历、摘录与原文逐字一致、在已交付区间内）
  - 绑定 7/7
  - 材料块覆盖全部自洽
  - 台账 29/29、8/8
  - 预取计算 8/8
  - 批量：并发 3，不可用记录显示为 failed，结果按请求顺序对应，子运行引用只指向本病历
- 负例在本主干上重跑了 12 项，结果与 21b 完全相同。取消、以及“读不存在页时返回明确错误”这两项沿用 21b/21c，理由见负例一节。
- **计算事实不再出现 `calculation_source_binding_mismatch`**：
  - 5 次技能循环运行中，计算工具调用 3 次，3 次都算出结果。
  - 报告保留了 2 个计算事实，各带 2 条出处，都是 verified。
  - 日期都能在引用原文中找到，按日期复算的天数差也一致。
  - 全部 5 次运行的结果合同拒绝项为 0。
- general_record_check 的情况与 21c 相同，仍然不能登记：5 次运行 0 次 completed，5 次都在 `search_skill_kb` 上触发重复停止。依据写了 18 条、接受了 18 条。

## 版本与指纹

| 项 | 值 |
|---|---|
| 运行 revision | `982633a033a4c75cea9b5392ec90386232fd9351`。后端与 worker 在 12:42 重启；`backend/` 没有已跟踪的改动 |
| catalog_revision | `c391559d3f19b15a403239982963599bb6794d1fdc7b46608dcf6a21ce6b0c26`，运行前后不变 |
| 依赖映射 | 29 个文件，sha256 = `b2f650f41ec90c50c9cddf8589f3dac12089c653934b4736fce7d0fb303cb14d`。与 21c 相比只有 `patient_record_result_contract.py` 变了 |
| 模型 | 103 次调用全部是 `qwen3.8-27b`，103/103 返回 200；MiniMax 调用为 0 |

新的 implementation_hash（现场目录导出；因为与已登记的旧值不符，这 7 个条目当前在目录中显示为 trial）：

| binding | implementation_hash |
|---|---|
| input.encounter:authoring | f70ed039357d45441f0689b966fe358f5f25b9d78ee46b7e1ddb237b93745acd |
| input.list<encounter>:workflow_v2 | 2c8d9165a37906155e6def60ba810c371840122c624a7d0f92a7eb558cf32f52 |
| tool.patient_record_read_original:deep_agent | c809c7814a8d78c9366f1928930c21063f13a9583eae05c0e7e2f214c0372214 |
| material.record.basics:material_plan | d396e7161a5dd8520e2a9ec239e9c677f419dbf1b784b7466237ab28850ea2e0 |
| material.record.diagnoses:material_plan | e402b56f802b79cf58f0b2e9709dcf5e808866c3cecc486b081309e48983aebe |
| material.record.medications:material_plan | 801ca13fc72537c7cb39f738f2d0670f22b8a76bbd2b5d6817317a60973fe165 |
| material.compute.medication_math:material_plan | 44834cd7b934405da337150f114a6e763f427a962608cfd2a4f94cb535ce46eb |

数据集与 21b 相同，同一批 4 份病历，`dataset_hash = e2c27b90716886040c85d01ae746b3e6c1cec1009fe02c3b3b5b4c0b5e5f00fe`，定义见 21b 的“数据集”一节。

## 运行清单

技能版本与 21c 相同：
- 单跑：ff216cd0/d204445a
- 批量：7d1d2e66/edaf11c9，子技能 e6464651/75bc91c5
- 材料与计算：2b37e769/fe86e2d3

单跑和批量错开执行，没有出现同一份病历同时被两个运行占用的情况。

| run_id | 用途 | 病历 | 完成度 | 引用核对 | 说明 |
|---|---|---|---|---|---|
| b326ff64-1ce9-445f-abf7-e372fdd1b64b | 单跑 | R3 | partial | 7/7 | 检索重复停止；依据 4/4 |
| 71c86c2b-fae4-4642-9931-b3e247daae94 | 单跑 | R4 | partial | 12/12 | 检索重复停止；依据 3/3；1 个 days_between 计算事实，verified |
| 883266b7-5584-49e2-8bbd-b142cd3bf5ea | 单跑 | R3 | partial | 7/7 | 检索重复停止；依据 5/5 |
| f84db110-8e87-45e1-9eb8-5e34511b463d | 批量：R3、不可用记录、R4 | — | success：2 partial + 1 failed（不可用记录） | — | 并发 3，两份子运行同一秒启动 |
| 1a229e38-3a0e-4c27-bdf2-065ed41c10ca | 批量第 1 份 | R3 | partial | 9/9 | 1 个 days_between 计算事实，verified |
| ac01cb30-77ec-45cd-aa93-b81d24d37340 | 批量第 3 份 | R4 | partial | 8/8 | — |
| 05c012bb-17ca-4f25-ba31-320e30000887 | medication_review | R1 | completed | 2/2 | 台账 29/29 |
| cbae9482-17fa-4b7d-9822-6867ad9585b1 | medication_review | R2 | partial | 5/5 | 台账 8/8；8 个计算值与原文一致，每日剂量 = 单次 × bid 频次 |

## 负例

**在 982633a03 上重跑**，结果与 21b 一致，且都没有产生运行记录：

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
| 批量重复就诊 | 422 |
| 批量子技能未发布 | 409 |
| 被取代的旧子版本 | readiness=false |

**沿用 21b/21c、未重跑：**
- 取消运行（cancelled、无报告）
- 读不存在页时返回 `record_tool_arguments_invalid`

理由：5ff8109cc 到 982633a03 之间，后端改动只有 4 处：
- `deep_agent_tool_runtime_service.py`：#1078，证据令牌的接线；
- `patient_record_result_contract.py`：#1082，计算事实的空出处处理；
- 表单编写相关的 3 个文件；
- `launch_contract_service.py`：这个文件的影响已经被上面重跑的入参负例覆盖。

取消流程和读原文工具的参数校验都不在这些改动里。

## 逐绑定判定（982633a03）

| binding | 判定 |
|---|---|
| input.encounter:authoring | 通过：绑定 7/7；入参负例重跑一致 |
| input.list<encounter>:workflow_v2 | 通过：批量 f84db110 的并发、不可用项、顺序、引用都符合目录说明；上限和重复就诊的负例重跑一致 |
| tool.patient_record_read_original | 通过：单跑与批量的引用全部通过；参数错误的负例沿用 21b/21c |
| material.record.basics / diagnoses | 通过 |
| material.record.medications | 通过 |
| material.compute.medication_math | 通过 |
| template.check_one_record:v1:general_record_check | 仍然不能登记：0 次 completed，原因是检索重复停止 |

## 剩余缺口

与 21c 相同，只少了“计算事实出处核对失败”一项，本次已不再出现：

1. 检索重复停止仍然挡住 completed。
2. 同一份病历被并发运行时，可能出现锁等待失败。
3. 服务商 4xx 降级还没有在真实路径上触发过。
4. 目录依赖集不覆盖病历运行时的文件。
5. medication_review 还没有 skill_loop_v1 的发布版本。
6. qa 工具还没有被调用过。
7. 普通工作流的 50 项上限没有资产可以验证。
8. 说明书数据只有样例包。

## 待临床方/用户核对

- 本次 10 个技能循环问题项、2 个 medication_review 问题项，临床上是否成立。
- 其余与 21b 相同。

## 边界

- 原始证据在 `~/.yxdp2/acceptance-record-20261021/final-982633a03/`。
- 本次没有改动平台代码或技能内容。没有登录中间机或验证机，没有提交，没有跑全量测试。

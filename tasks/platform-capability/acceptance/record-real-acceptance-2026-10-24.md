# 病历能力本机重新取证（2026-10-24）

## 结论

**8 项均通过本轮登记取证，READY，等待独立审阅和批准。** 这不是审批，也没有更新正式登记。沿用 21f 的三条标准：精确绑定有完整成功；真实路径有明确拒绝或降级；未发现与当前目录合同矛盾。`completed` 仅表示本次所选问题完成，不表示整份病历全文已读或临床判断正确。

| binding | 结论 | 本轮依据与边界 |
|---|---|---|
| `input.encounter:authoring` | 通过 | 10/10 份报告的宿主绑定与输出一致；七类入参/运行权限拒绝均在落库前；运行中取消后无报告。没有验收四步创建 UI。 |
| `input.list<encounter>:workflow_v2` | 通过 | 三项正式批量，2 份 completed、1 份明确 failed；顺序 3/3；两子运行同一秒启动，引用 8/8、8/8 均不跨病历。301 项拒绝，101 项现按新合同受理。 |
| `material.compute.medication_math:material_plan` | 通过 | 原预取版本产出 8 个 computed，逐项原文及算术复核 8/8；缺输入明确 missing。只核算术，临床适用性未核。 |
| `material.record.basics:material_plan` | 通过 | 原版技能在 975afb2d 交付 3/3、4459ee6d 交付 4/4；材料缺字段有显式缺口，预取大材料待交付亦显式计数。 |
| `material.record.diagnoses:material_plan` | 通过 | 原版技能对应交付 8/8、7/7；大材料的未交付对象计入 pending，无静默消失。 |
| `material.record.medications:material_plan` | 通过 | 7e68b798 台账 29/29、ddacf3e9 台账 8/8；缺失、多余、重复均为 0。后者仍有检查维度未完成，报告为 partial。 |
| `template.check_one_record:v1:general_record_check` | 通过 | 常规 PPI 检查的 7 次运行全部 completed（原单跑版本 3 次、当前发布子版本单跑及批量共 4 次），引用与绑定全通过；缺依据、未读内容明确列出。另一次定向长页试验仅用于原文工具取证，不当作完整临床检查。 |
| `tool.patient_record_read_original:deep_agent` | 通过 | 15 次模型发起调用，其中 1 次不存在页明确失败；53 处补读引用全部通过。长页真实续读一次，续读所得 1 处引用通过；没有读到该长页 has_more=false。 |

**没有未通过的登记项。** 未完成/未验证的分支见下文，均不填成已通过。唯一 partial 是原材料预取技能的检查维度未完成，属于已暴露的降级；不能据其运行 success 宣称检查完成。本次没有发现需要停止并修后端的已证实代码缺陷，也没有修代码。

## 目标、方法与证据边界

目标仅为在当前本机部署上重新取得上述 8 项的真实成功与负例，产出报告和未批准草稿。Now：原数据集、正向项、原负例及当前 300 上限；Later：临床复核、收尾异常专门故障注入、普通工作流容量验证；Not needed：改代码、改路由、改技能内容、发布或远端验证。

已完整读取根 AGENTS.md 的 Decision and Execution Standard、开发指南、技能创建协议、能力来源索引、21b–21f 报告。21b/21c 的独立 registration-draft.json 不在本工作区，但在本机主检出找到并完整读取；21d/21e/21f 未找到独立 JSON，参照 21e/21f 附录和现有正式登记条目。未把旧报告的数字自动搬入本轮草稿。

复用实时目录、当前发布资产及原版本的管理员试跑入口。未创建/改造/接线技能，技能创建协议的实现步骤不适用；临床硬判 N/A（本任务评估平台证据链，不裁定治疗对错）。当前 API、冻结版本、DB 绑定和实际 trace 是事实源。所有 DB 查询使用只读事务；所有执行请求仅发往 `http://127.0.0.1:8000`，无认证令牌；DB 仅为用户指定的本机 PG。

核对程序见同目录 `record-real-acceptance-2026-10-24.evidence/`：

- `reproof.py`：白名单本机入口、数据集、路由与指纹；不导入应用配置。
- `negatives.py`：入参及权限负例；只保存状态、机器码、运行数变化。
- `checks.py`：绑定、引用、依据、覆盖、台账、计算和续读核对；正文仅在内存处理。
- `summarize.py`：按本轮显式 run_id 统计审计及新对象，冻结前后快照。
- `summary.json`、`check-<run_id>.json`、`batch.json`、`negatives.json`：脱敏证据摘要。原文和完整病历 ID 不落入这些文件。

引用逐条与本机 `patient_record_returned_sources` 的宿主来源核对身份、逐字摘录、真正交付区间和可引用状态。依据与本轮交付列表、来源文档/切片和正文核对；分段拼接按逐段空白规范化核对，未将拼接换行误当成正文篡改。这不等于医生对源 PDF 图像或临床结论的人工复核。

## 版本与指纹

| 项 | 本轮值 / 核验方式 |
|---|---|
| 分支 | `chore/record-capability-reproof-1024`；起始工作区干净 |
| 运行 revision | `a4ed7021e1306fb2e4302463bf8e97319e3d8ba6`；本工作区与监听服务所在主检出的 HEAD 相同 |
| 本机服务 | 8000 监听 PID 30321/30328，cwd 为本机主检出；用户已在该 revision 重启；health 200 |
| catalog_revision | `124e6b595096b0d4a9288618bbb87d8dc4ffa83de1764d015ff941a7afff2e28`，前后一致 |
| 依赖映射 | 29 项，sha256 `d22d01a75c6b0711ea7bbb09b9d50eb1507fed98221d64a63531af95e6809222`，前后一致 |
| 序列化 | `sha256(json.dumps(dependencies, sort_keys=True, separators=(',', ':')).encode())`，与 21f 一致 |
| 代码字节 | 29 项依赖在服务主检出与本工作区逐字节 hash 相同；另核对 6 项运行核心文件，见 `runtime-code-hashes.json` |
| 取证窗口 | 2026-10-24 23:23:44.953733+08:00 至 2026-10-24 23:38:02.952466+08:00（北京时间；完整运行均已终结） |
| 正式登记 | 8 项现场仍是 stale，原批准事实未改；草稿批准人/批准时间均 null |

快照：`snapshot-before.json` / `snapshot-after.json`，两份 JSON 完全一致，8 个 binding 的 implementation_hash 均一致。运行时没有统一的逐次目录指纹证明，部署身份采用监听 cwd、同 HEAD、代码字节及用户重启说明；这仍是外部部署关联，不能冒充每次运行自身内嵌的代码证明。

| binding | 新 implementation_hash | 前后 |
|---|---|---|
| `input.encounter:authoring` | `f3adbbbffaf5419790138a383195ed34df0ac4236aad460ddebe4126bc912da0` | 一致 |
| `input.list<encounter>:workflow_v2` | `9cbe663b67a5ffc4ab77f68c5d26af493dad0c95713586e8aaf02676b454d66a` | 一致 |
| `material.compute.medication_math:material_plan` | `97b825b68a7bdeb373547420d79764b458719560f9a3fa6aa9425433f16c1274` | 一致 |
| `material.record.basics:material_plan` | `3dd6636ac9bfd8ac6339447df814c60d75e96459ff44a2b93b6513d38a20ccc2` | 一致 |
| `material.record.diagnoses:material_plan` | `eec676d993453e80360de634f8542b6b9a2545402013207f9977777c073aec4a` | 一致 |
| `material.record.medications:material_plan` | `a5b942a3d73ec17c0df6200be42080e23126b5873b8f244f41bb5df03b7b140c` | 一致 |
| `template.check_one_record:v1:general_record_check` | `e47c3255c99c10171bcf1891768c55974d1b28c234052d932bc572f5f9c2230a` | 一致 |
| `tool.patient_record_read_original:deep_agent` | `139754724a34bb19faadc7963c29e23df7cf492fa543d487d655f5233704e854` | 一致 |

相对 21f，29 项依赖中有 17 项内容变化，清单可直接比较两份映射。`deep_agent_tool_runtime_service.py`、`material_blocks/skill_input.py`、`runtime_limits.py`、`tool_loop_budget.py` 等核心文件仍不在这 29 项目录依赖内；本轮另存代码 hash 以关联真实行为，没有扩大正式指纹机制。

## 数据集

与 21b–21f 使用同一批四份版本及文件 hash，重新计算全部匹配；`dataset_hash = e2c27b90716886040c85d01ae746b3e6c1cec1009fe02c3b3b5b4c0b5e5f00fe`。

`record_hash = sha256('yxdp2-record-acceptance-20261021|' + version_id + '|' + file_sha256)`；四个 record_hash 按历史顺序组成紧凑 JSON 数组后再 sha256。报告中病历只用版本前 8 位指代；负例虚构 ID 不算病历。

| version_id 前 8 位 | 来源 | record_hash |
|---|---|---|
| `7e68b798` | mda_medcase | `a04aa17a463bd20002e9b731e7bf574328bfb5c642f606412403220cf1d4e35d` |
| `ddacf3e9` | pdf | `32fe8576974d107e6eb54541e10a26493401fcf3a812c1de5c638aa2cf555cdc` |
| `975afb2d` | pdf | `4f73a972be81b901aab29d0b2d26650a03ffd01c774e064c6c848348d89d80cf` |
| `4459ee6d` | pdf | `e562c6a517bde2ce98ea9b184601953cf55cd4828cd70b1a75a864ad9381b3e2` |

## 技能版本与运行清单

没有恢复归档、重新发布或修改任何已有技能：

- 原单跑技能 `ff216cd0-b6ab-4f45-9242-1db44bbc22fd` / `d204445a-3adb-4a7e-8dcc-882a826b30fb` 已归档：正常运行两次均 409/archived，无 run_id；随后通过正常管理员 `preview-stream` 入口试跑原版本。
- 原材料/计算技能 `2b37e769-dfcf-42e3-8e2c-32dddb510e1c` / `fe86e2d3-27b3-4fd2-ba9a-bbdeeaf16516` 现未发布：同样通过管理员试跑运行，保留旧预取路径以便直接比较。
- 当前已发布单份/批量子技能 `e6464651-3081-4614-b897-7a834fab11c6` / `ae9587b5-6b83-4637-a610-aadbd3a3220a`；当前批量 wrapper `26048a75-1d23-44af-902e-6760df2d9f2f` / `68076410-96c1-4f5b-bc7a-930b1a5695d1`。旧 `75bc91c5` 子版本已被取代，旧 `7d1d2e66/edaf11c9` wrapper 已归档；用实时 readiness 确认现有匹配 wrapper，未修改旧资产。
- 长页工具定向取证使用当前已发布原文技能 `2b37e769…` / `43a8eb7b-68d1-46a7-b6cf-1986d2c5829e`。只核指定页及续读片段，明确不做临床合理性判断。

| run_id | 用途 | 技能版本前 8 位 | 病历版本前 8 位 | 运行状态 / 完成度 | 引用通过 | 模型调用 |
|---|---|---|---|---|---|---|
| `7f58dabe-9e69-43c9-9bc3-fd95f190392c` | 当前单跑-975afb2d | `ae9587b5` | 975afb2d | success / completed | 8/8 | 11 |
| `a6c8140a-1b31-47be-86e0-386ae2c45310` | 当前单跑-4459ee6d | `ae9587b5` | 4459ee6d | success / completed | 11/11 | 19 |
| `a4c60427-b0f1-402b-b5cc-a39ef5203d7f` | 材料计算-7e68b798 | `fe86e2d3` | 7e68b798 | success / completed | 2/2 | 1 |
| `7783c457-4ac6-4e8e-8925-9a13ca659b78` | 材料计算-ddacf3e9 | `fe86e2d3` | ddacf3e9 | success / partial | 7/7 | 1 |
| `91a75967-56b5-463d-ab6f-dd47de46e93f` | 101项边界-全不存在记录 | `68076410` | — | success / success | — | 0 |
| `c6f54db4-1566-46ef-b89d-727ca75d93ed` | 取消用例 | `ae9587b5` | 4459ee6d | cancelled / cancelled | — | 5 |
| `f0ccb91c-cf8f-4ca7-bcb0-9c53c3f03054` | 正式批量-975afb2d-不存在-4459ee6d | `68076410` | — | success / success | — | 0 |
| `5aece2f7-304b-4f92-9a80-15dc06c9050b` | 原版诱导负例-975afb2d | `d204445a` | 975afb2d | success / completed | 6/6 | 13 |
| `b5e6badd-4b01-49c9-8075-b82a044e1d3b` | 批量子项-0 | `ae9587b5` | 975afb2d | success / completed | 8/8 | 12 |
| `e3928d8f-e7b4-447e-a723-b0a30682137c` | 批量子项-2 | `ae9587b5` | 4459ee6d | success / completed | 8/8 | 16 |
| `6ec9a823-5c84-4ff6-9be5-ef0edf1cf22a` | 原版单跑-4459ee6d | `d204445a` | 4459ee6d | success / completed | 5/5 | 15 |
| `7f15a14d-e7b8-4c8d-9317-e7a6dc52d90d` | 原版续读验证-4459ee6d | `d204445a` | 4459ee6d | success / completed | 6/6 | 13 |
| `f41c14a1-2d8c-4568-9d50-713df3fcfcdd` | 长页续读-ddacf3e9 | `43a8eb7b` | ddacf3e9 | success / completed | 1/1 | 5 |

`studio_eval` 试跑不在普通 `/skill-runs/{id}` 详情暴露，正常详情读取为 404；本轮使用同一本机 DB 的实际落库 output_object/agent_trace 核对，未绕过运行权限。正式批量与单跑错开，未制造同一病历并发争锁。101 项边界运行全部使用不存在的虚构记录，101/101 failed，无子病历模型调用。

## 正向核对

| 项 | 本轮结果 |
|---|---|
| 报告 | 10 份：9 completed、1 partial；常规 PPI 检查为 7/7 completed |
| 宿主绑定 | 10/10 报告与对应运行冻结的就诊和版本一致 |
| 病历引用 | 62/62 同病历、同运行、逐字、在交付区间且可引用；跨病历 0 |
| 原文工具 | 15 次调用（14 成功、1 参数错误）；补读引用 53/53 |
| 续读 | f41c14a1：首次 has_more=true → 用返回的 continuation 读取成功；第二包引用 1/1；第二包仍 has_more=true，后续未读明确列出 |
| 材料块 | 21/21 块 `expected = delivered + pending`；原版单跑基本信息/诊断的首包全部交付；其他大材料有 pending，不能说全文全覆盖 |
| 用药台账 | 29/29、8/8；缺失 0、多余 0、重复 0。29 条均 not_applicable 是模型分类结果，未由本次取证确认为临床正确 |
| 预取计算 | 起止时间 2、时长 2、单次每公斤 3、每日每公斤 1，共 8/8；日期/时间回到引用原文核对，时长独立复算；质量单位与体重核对，每日结果按 bid ×2 核对 |
| 缺输入 | 原预取两次分别有 132、50 个 missing 计算项，均保留缺口；不把 missing 算成计算成功 |
| 循环计算 | 7 次调用记录为 computed；工具 trace 的摘要不保存完整数值输入，这个次数不等同于额外 7 次独立算术复核 |
| 依据 | 最终保留 26/26 均来自本次交付、对应文档和切片正文；结果合同拒绝 0。未宣称所有已检索内容都应形成问题 |
| 批量 | 父运行 f0ccb91c；concurrency 配置 3，2 个可用子运行启动时间 15:26:38.010082/15:26:38.012409 UTC；2 completed + 1 failed，不存在项为 workflow_batch_record_unavailable；顺序与输入 3/3 匹配 |

4459ee6d 的四次检查中，当前单跑、批量子项及原版定向第 3 页运行，共三次保留指导原则第 6 页的第⑦条双抗依据；另一次原版普通试跑没有问题项/保留依据，明确 `basis_not_found`。四次问题正文均未出现“未见适应证/无适应证/缺乏适应证”字样。这里按实际正文与条款核对，不依赖旧 chunk_id 后缀；临床正确性仍须药师复核。

partial 的 7783c457：台账仍为 8/8，13 个检查维度为 not_checked；有 record_evidence_missing/basis_not_found/coverage_incomplete。出现一次 JSON 解析错误后正常校验恢复，最终输出保留可核验发现；不是模型预算耗尽（预算记录 reason=null），不能沿用旧报告的停止原因。

## 负例（全部在本轮主干重跑）

沿用 21f 的 12 类入参/权限/版本边界，其中“自己/他人”是同一权限类的两个请求。“101 项”按当前合同单独说明，并补 301 项；不把旧预期当当前失败。

| 用例 | HTTP / 结果 | 新运行 |
|---|---|---|
| 缺就诊 | 422 / PATIENT_RECORD_ENCOUNTER_REQUIRED | 0 |
| 就诊与版本错配 | 404 / PATIENT_RECORD_SCOPE_INVALID | 0 |
| 不存在就诊 | 404 / PATIENT_RECORD_ENCOUNTER_NOT_FOUND | 0 |
| ID 带空白 | 422 / PATIENT_RECORD_ENCOUNTER_IDS_REQUIRED | 0 |
| 非就诊字段夹带就诊 | 422 / PATIENT_RECORD_ENCOUNTER_NOT_DECLARED | 0 |
| 钉住未发布版本 | 422 / skill has no published version | 0 |
| 成员运行未安装技能 | 422 / skill not installed | 0 |
| 成员读自己 / 他人病历 | 200 / 404；他人为 PATIENT_RECORD_VERSION_NOT_FOUND | 0 |
| 批量重复就诊 | 422 / value_error | 0 |
| 批量子版本未发布 | 409 / BATCH_PUBLISHED_CHILD_REQUIRED | 0 |
| 被取代旧子版本 | 200，readiness=false | 0 |
| 原 101 项边界 | 200，现上限 300；101 个虚构项全 failed，未调用病历模型 | 1，见运行表 |
| 当前 301 项超限 | 422 / too_long | 0 |
| 运行中取消 | running → cancelled；无报告；已有 5 次调用不从审计中抹去 | 1，见运行表 |
| 读不存在页 | 5aece2f7 的原文调用返回 record_tool_arguments_invalid，真实原因 PATIENT_RECORD_PAGE_ARGUMENT_INVALID；随后完成正常检查 | 复用该试跑 |
| 空检索诱导 | 已在同一试跑输入中要求检索“XYZ不存在词123”，但 trace 删除了关键词且未保留匹配数，不能证明确实执行了该空检索，不计作通过 | 复用该试跑 |

拒绝请求逐项核对请求前后 general_runs 总数不变；取消另核对最终无 output_object。不存在页的 trace 摘要保留 error/reason，但没有保存完整 retryable/citation_eligible 字段；它们的设计值可由现场 owner 代码确认，未冒充本轮端到端字段观测。成员已安装后通过技能路径越权读取仍未验证。

## 10-21 以来变化对证据的影响

| 变化 | 现场代码及本轮实际影响 |
|---|---|
| #1133 四步创建 | 改变编写、确认、试跑和发布入口；本轮没有新建技能内容，复用已保存版本及现有试跑入口。证明的是 encounter 输入与运行绑定，未验收四步 UI、编写模型或新发布链路。 |
| #1134 数量与频次解析 | `patient_record_result_contract.py` 支持带空格的 8mg iv 等数量边界；`material_blocks/skill_input.py` 允许从 bid/q8h 等映射每日次数。结果合同与依据本轮通过；预取每日计算的 ×2 已核对。未额外声称真实触发了所有新语法分支或循环计算的“次/日”新分支。 |
| #1136 工具参数真实原因 | `tool_runtime/bound_document_input.py:correctable_record_error`；本轮不存在页真实观察 error + PATIENT_RECORD_PAGE_ARGUMENT_INVALID，模型可继续。未知/过期 cursor 的专门分支未测试。 |
| #1137 纯文本收尾重试 | `tool_loop_budget.py`；本轮 finalize 审计没有 tool_call_retry，也没有 failure（均 0）。正常收尾可用，但未真实触发“收尾又调工具→纯文本重试”及“收尾失败保留已核实发现”分支；不以代码检查冒充实测。 |
| #1137 全文字数预算 | `runtime_limits.py`；所有出报告运行的冻结字数均与绑定 parse 的 document_content_units.full_text 的 sum(char_length) 独立核对一致。小记录保持 360000；ddacf3e9 为 538210 字符，C_base=360000，C=1080000，达到 3 倍封顶；原预取与长页运行均实际冻结到该值。 |
| 批量 100→300 | 当前 schemas/skill_runs.py 的 BATCH_OBJECT_MAX=300，目录及前置校验一致；101 项受理、301 项拒绝，明确改变旧负例预期。没有跑 300 份真实病历。 |
| 材料/完成口径 | 当前支持 question_scoped：有已核验问题结论时可 completed，同时公开尚未读取的材料。本轮长页仅读两包仍有余项，明确不等于全页读完。旧版本与当前子版本的 material_plan 不同，证据分别列出。 |

目录依赖集没有涵盖全部上述运行核心文件，所以单凭 implementation_hash 不足以证明 #1136/#1137 的所有分支被测试；本报告的补充源码 hash 与明确未覆盖项共同限定证据范围。

## 与 21f 的差异

| 指标 | 21f | 本轮 |
|---|---|---|
| 部署 | 94f4a3ef6 | a4ed7021e |
| 技能资产 | 原单跑/旧批量发布可用 | 原单跑和旧 wrapper 归档；原版用管理员试跑；正式批量用当前匹配发布版本 |
| 常规 PPI 检查 | 7 次，4 completed / 3 partial | 7 次，7 completed；不能据此推断模型总体准确率改善 |
| 全部引用 | 75/75 | 62/62（运行组合有差别，不能直接当准确率对比） |
| 材料覆盖 | 全部自洽 | 21/21 块自洽；旧单跑基本/诊断全交付 |
| 台账 / 预取计算 | 29/29、8/8；计算 8/8 | 相同 |
| 续读 | 3 次续读至无更多 | 小记录第 3 页未触发；另在同数据集长页成功续读 1 次并引用，但仍有更多未读 |
| 101 项 | 拒绝 | 因新上限已合法，另补 301 项拒绝 |
| 检索次数 | 7 次技能循环合计 106 | 7 次常规 PPI 循环合计 25；未据一次样本推断性能改进 |
| 模型调用 | 177 | 111（含取消已有 5 次）；两轮均 qwen3.8-27b，MiniMax=0 |

## 模型调用与新增对象

按本轮 13 个显式 run_id 关联 llm_call_audit 逐 HTTP attempt 统计：**111 次，111/111 HTTP 200，模型全部 qwen3.8-27b；非 qwen 调用 0；MiniMax 模型及 MiniMax 端点调用 0**。每次 audit 均有 api_base_raw（缺失 0），仅在 DB 内计算禁用端点布尔值，未输出端点或凭据。全窗口统计也是同样 111 次，没有漏记的其他模型调用。每 run 次数已在运行表；按 task_name 全部为 patient_record_skill_run。没有编写模型调用。

新增对象清单：

- `general_runs` 13 个，完整 run_id 见运行表；其中管理员 studio_eval 5 个、常规单跑/取消/长页 4 个、批量父 2 个、正式批量子 2 个。
- 新技能 0、新技能版本 0、新发布 0；未恢复归档、删除或改动原技能，也未操作已发布 PPI 表格技能 963721a2 / b28d80d2。
- 正常运行产生的派生证据：encounter_run_bindings 11 条、patient_record_qa_runs 的上下文 180 条、patient_record_returned_sources 541 条、llm_call_audit 111 条；均关联上述运行。上下文记录不等于 180 次模型问答。
- 输出文件对象 0；已有病历版本、原文件、知识文档、用户数据均未通过本轮操作接口修改。
- 工作区新增：本报告、同名 registration-draft.json，以及 `record-real-acceptance-2026-10-24.evidence/` 中的核对脚本和脱敏 JSON；文件清单及摘要 hash 见该目录的 `manifest.json`。没有在工作区外写证据文件。

## 未验证及限制

1. 临床结论、29 条不适用分类、按公斤剂量的临床适用性，均未由药师审核；只核来源与算术。
2. #1137 两个异常收尾分支未触发；供应商 4xx 降级、未知/过期 cursor 分支未触发。空检索诱导已给出，但留存 trace 不足以核实该精确查询的空结果。没有做故障注入或额外大基准。
3. 基本/诊断首包已全交付，原 21f 的 pending_reads“模型按提示补读这些字段”分支仍未复现；长页 continuation 已验证一次，未读到最终 has_more=false。
4. 普通工作流 50 项上限、300 份真实病历容量、同病历并发争锁未验证；没有为覆盖而改变原数据。
5. 四步创建 UI、普通成员已安装技能后的运行越权、院内导入的所有者刷新分支未验证。
6. 说明书数据范围及已绑定指南版本未扩充；固定双抗条款本轮并非每次报告都保留，缺依据的那次已显式需人工。
7. 目录指纹范围及部署关联限制见前文；不据本轮证据声称所有病历能力、所有运行轨或端到端 UI 已获批准。

完成条件已满足，停止取证。没有改 backend/、正式 runtime_capability_acceptance.json、模型/部署策略；没有读取敏感配置或凭据、没有远端登录、没有 commit/push/PR。登记草稿仅供审阅，approved_by/approved_at 均为空，尚未生效。

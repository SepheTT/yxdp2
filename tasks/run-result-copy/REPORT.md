# 小修批次 B：运行进度与结果说法

工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-runcopy`；分支：`fix/run-result-copy`；起点：`b105c907b05d27f243198f94c01b2e5839e13365`（开始时与 origin/main 一致）。未提交，由 Claude 审核、提交。本批是用户授权第 1–4 条中的第 3、4 条。

## 结论与边界

运行中的对象现在单独显示“运行中”，不计入“未完成”；计数、筛选和导出使用同一个分类。a–g 已改成能说明现状和下一步的说法；h 已复现并收起一个直接展示列设置的入口，验证机当次入口仍需 Claude 对照原运行确认。判断内容、证据校验和业务规则未改。

完成条件：刚开始的两个对象显示“运行中 2、未完成 0”；运行中分类为 0 时不显示对应计数和筛选；终止后尚未完成的对象仍列未完成；完成后的报告没有运行中；a–h 触发条件和修改均可定位；相关回归与 tsc 通过，全量选测结果如实登记。

约束执行：没有调用真实模型，没有启动/重启业务服务，没有写本机业务库，没有连接两台测试机，没有改另一个搜索工作区。测试使用自建 `run_result_copy_test` 和测试脚本自建的 `yxdp2_suite_*_test`；测试基础设施按仓库原有流程使用隔离 Redis 和临时存储。没有 commit/push/merge/部署。没有浏览器截图，交给 Claude 合并后本机验证。

## 第 3 条：全部消费方与改法

原始因果链：`_raw_row` 将排队/运行转成 `state=running`，完成情况解释器转成 `processing`；`row_bucket` 将这两种未结束状态归入 `not_finished`；前端直接用该桶计数，刚开始即显示“未完成 2”。

全量搜索覆盖 `backend/app`、`backend/tests`、`frontend/src`、前端测试与 scripts，关键词为 `not_finished`、`BUCKET_LABELS`、`row_bucket`、`bucket`、`counts`、批量导出调用。与本桶有关的消费方如下；其他运行时自己的 check_items/checker 单项计数不是本对象桶，没有改动其判断方式。

| 消费方 | 处理 |
|---|---|
| `backend/app/services/skill_result_view_service.py`：`_raw_row/_row/_decorate_row_completion` | 明确 pending、queued、running、retrying、enqueueing、cancel_requested、cancelling 均未结束；表格完成情况读取子运行的实际状态，避免旧迭代回执造成进度与桶矛盾。 |
| 同文件 `BUCKET_LABELS/row_bucket/row_summary/project_batch_row` | 新增 running；未结束时优先于已产生的局部问题/人工项，显示运行中；已结束的原有问题/人工/未完成/正常优先级保留。 |
| 同文件 `batch_view` | counts 包含 running；unfinished 由 running 数量决定，筛选前计全批。 |
| 同文件 `_author_sheet/author_rows_xlsx/author_runs_workbook` | 单批 Excel 的“结果分类”复用 row_bucket，无独立枚举需要补；跨运行导出仍保持原列结构。 |
| `backend/app/services/decision_result_presentation.py`：`picked/decision_xlsx` | picked 动态读取 BUCKET_LABELS，新桶自动支持；规则结果 Excel 保留自己的判断列和人工确认语义，不重新推断。 |
| `backend/app/api/v1/skill_runs.py`：items/export | API 和筛选 Excel 均调用 batch_view/batch_rows/picked，自动取得同一 running 桶，权限和分页不变。 |
| `backend/app/services/skill_run_card_presentation.py` | 卡片仅成功后展示结果统计，因此仍只统计已结束的问题/人工/未完成；进度改为按 running 桶计未结束对象，与报告一致。 |
| `frontend/src/components/chat/ChatSkillRunCard.tsx` | 亲自核实只在成功后显示问题统计，运行时展示服务端 progress_label；没有第二份“运行中→未完成”映射，无需新增字段或计数。 |
| `backend/app/services/batch_report_service.py`：Word host accounting、报告快照 Excel | Word 复用 row_bucket；若传入运行中快照则明确记录运行中，避免丢计数；正式报告原有 terminal 门禁保留。 |
| 同文件 `assemble_decision_document` 及 `decision_runtime_service.batch_projection` | 使用“计算已完成/未完成”计数，正式报告在父批次结束后生成；不借本次修改改变计算或发布判断。终止后的活动子项已由 batch_rows 统一显示为未完成。 |
| `backend/app/services/skill_run_router_service.py`：`_batch_children_as_shown` | 跨运行导出先取得 batch_rows，与页内结果保持一致；无需单独改枚举。 |
| `backend/app/services/check_result_completion.py`：`ACTIVE/derive/batch_counts` | 补齐排队、停止请求等未结束状态；“处理中”统一显示“运行中”；原有 complete/incomplete/coverage_unknown 内部状态不变。 |
| `backend/app/services/batch_export_presentation.py`、`batch_check_export_service.py` | 使用完成情况解释器生成说明，不消费本对象桶；已核对未独立把 running 算未完成。 |
| `frontend/src/lib/api.ts` | BatchResultBucket 联合类型新增 running；counts 原为 Record，不强加新接口。 |
| `frontend/src/components/result-view/BatchResultTable.tsx`：overview/表格/筛选导出 | 计数及筛选 running>0 才显示；进度优先按同一 running 数计算，兼容旧接口完成情况字段；筛选/导出传原桶值。 |
| `frontend/src/components/decision-rules/DecisionBatchResults.tsx` | 复用 overview，并在旧下拉筛选中有运行中时提供此项。 |
| `UserTableReviewSummary.tsx/BatchCheckSummary.tsx` | 两个批量页面均复用 BatchResultTable/DecisionBatchResults，无需另加桶或控件。 |

终止情况：原有表格完成情况只在父任务 failed/cancelled 等结束时处理残留活动项，且 `_raw_row` 仍可能留下“运行中”。现在只在读取呈现时，将已结束父批次下仍活动的子项解释为“本批次已结束，这一份尚未完成”；存储的执行状态、结果和证据均不写回。测试覆盖 success/failed/cancelled/partial_failed/blocked/stopped、表格与病历两类批次，以及 Word/Excel 无“运行中”。原 PG fixture 的父任务 success、子项 running 不符合“仍在运行”案例，已将该 fixture 父任务设为 running，历史结果访问测试显式设回 success。

## 第 4 条：逐处含义、说法、复现路径

| 项 | 原句/原显示 | 实际含义与触发条件 | 改后 | 仅管理员 | Claude 走查位置 |
|---|---|---|---|---|---|
| a | 有内容的出处没有对上本次已核对的依据 | 作者结果整理发现引用为空/无效或必须有出处但不能核实，保留原有需人工状态。 | 部分内容未能找到对应的已核实原文，请人工核对。旧结果通过 attention_text 同样翻译。 | 否 | `/skill-runs/{runId}`，原报告 e69db8a5 对应完整编号；结果底部需人工原因；页内格子与段落提示同步改。 |
| b | 运行中有一条系统提示 | 非中文 warning 未被既有 attention 映射识别；不等于任务仍在运行。 | 已知警告明确原因和动作，如“本次没有查完全部必需内容，请核对未完成范围”；未恢复的格式异常说明结果可能不完整；未知警告如实提示“本次有一条提醒未能说明具体原因，请联系管理员查看详情；使用结果前请核对原文。” | 否；原始码仍在已有详细记录中 | 结果页“需要你看一下的/需人工核实”；已恢复格式异常和被完成情况重复解释的容量警告仍按原规则不打扰用户。 |
| c | 查看模型原始输出；这次没能整理成结果样子，下面是原始记录 | 已有作者结果下可查看整理前内容；organized=false 时整理失败，折叠区默认展开。 | 查看整理前的内容；这次没能整理成报告，下面是整理前的内容。 | 否 | 单份结果页最底部；失败分支仍默认展开，原内容未删除。 |
| d | 正在在病历里查找；正在其它；已做 N 次调用 | 正在执行的处理阶段，PROCESS_PHASES 与“正在”拼接造成病句。 | 正在查找病历内容；正在处理其他步骤。头部删去“调用”次数；阶段仍在执行过程可看。 | 否 | 运行中单份结果页头部；病历查找阶段与未知步骤各有 DOM 回归。 |
| e | 尚有10字未完成 | 容量记录中 known remaining 且 unit=chars，只能证明还有字符范围未处理，不能把“字”说成业务完成单位。 | 还有部分内容未处理完。其他条/项单位保留原有数量说明，10 等精确数字仍留 runtime_limits.hits.unfinished 供详细记录核对。 | 否 | 文字技能结果顶部容量提醒；展开处理限制记录可看剩余数字。 |
| f | 增强核验 · 已执行额外模型核查；未经独立核验，请核对原文 | verification=performed 仅证明存在额外核查步骤，不证明每段都获原文支持；publication_outcome 独立记录支持结果。 | 已做额外内容核查，具体核实范围见回答标记；尚未确认全部内容都有原文支持，请核对原文。完整组合见下表。 | 否 | `/chat` 增强核验回答头部、资料回答的核实标记；病历问答 PatientRecordAnswer 同步。 |
| g | 这项能力在当前代码上尚未重新验收；已批准·待重新验收 | acceptance_stale 来自实现指纹变化；服务端明确保留旧批准，不因此撤销能力开放，是内部重新测试状态。 | 程序更新后，这项能力还没有重新测试，请管理员安排验证。管理员状态标为“已批准·更新后待测试”。普通作者不显示该提醒；不改变 selectable/availability。 | 是 | 管理员打开能力清单、或创建病历能力且依赖 acceptance_stale；普通 member 重走同路径不出现该提醒。 |
| h | 流程分步结果直接显示 outputs_summary.mapping.preview 中的列设置字符串（含 column_mapping） | `exec_start_input` 原样输出 mapping→outputs_summary 截取 preview→WorkflowCardRunResults 的 NodeResult 将全部 output 预览作为结果直显。无卡片快照的历史/普通流程分支也渲染 start_input。专用 table_review_summary 已出现时会提前返回专用批量结果页，不经过此入口。 | 仅将 start_input 中明确包含 column_mapping 结构的列设置预览从普通结果摘要移出，保留在默认关闭的“查看本次表格的列设置”中；允许截断预览，普通同名输入不收起。其他结果摘要仍展示。 | 否 | 无卡片快照的表格流程结果、或出现通用流程分步结果时看开始步骤；测试构造真实 trace 字段验证 raw preview 只在关闭的 details 中。没有连接验证机，不能声称已确认当次运行走了这一入口；Claude 需对照原运行检查是否还有第二入口。 |

f 的显示组合：两项记录分别说明“做过什么”和“哪些内容已核实”，按下表逐项组合，不把 performed 写成“核验通过”。新增离线测试穷举 4×5 个组合（含字段缺失）。

| verification | 增强核验头部固定显示 |
|---|---|
| performed | 增强核验 · 已做额外内容核查，具体核实范围见回答标记 |
| incomplete | 增强核验 · 额外内容核查未完成，请核对原文 |
| unknown / 缺失 | 增强核验 · 尚未确认额外内容核查是否完成，请核对原文 |

| publication_outcome（与上表任意一行组合） | 回答内核实标记 |
|---|---|
| verified | 回答与所引原文已核对 |
| published_with_notice | 部分内容未核实（N 处），请核对原文；N 按已有受影响段落去重 |
| unverified_with_notice / 缺失 | 尚未确认全部内容都有原文支持，请核对原文 |
| withheld | 回答未通过原文核对，内容未发布 |

病历旧字段 semantic_review：passed/revised 显示“回答与所引原文已核对”；partial 显示部分未核实；rejected 显示未通过原文核对；revision_failed 显示修改未完成；error 显示内容核查未完成。published_with_notice/unverified_with_notice/withheld 优先使用上述发布结果提示，不被 passed 字段盖过；其余原有字段优先顺序保持。

## 同类搜索清单

| 状态 | 位置与说法 | 处理/原因 |
|---|---|---|
| 已改 | AuthorResult 格子、结果页段落的“出处没有对上本次已核对的依据” | 与 a 同一意思，统一说未能找到对应的已核实原文并要求人工核对。 |
| 已改 | RunExecutionLog 的“次调用”“模型思考/整理”“含模型每轮思路” | 改为“次处理”“分析和整理”“查看每一步的详细记录…含每轮分析说明”；记录和用时计算未改。 |
| 已改 | WorkflowCardRunResults 的“输入与输出为运行记录中的有界摘要” | 改为“这里只显示本次输入和结果的部分摘要”，仍说明完整结果到对应运行查看。 |
| 已改 | PatientRecordReport：“模型填写的原文字段未核实；这里展示宿主补齐的原文” | 改为“回答中所写的原文未能核实；这里展示从材料中补齐的原文。” |
| 已改 | CheckRunnerReport：“待人工核对：出处未对上” | 改为“未能找到对应原文，请人工核对。” |
| 已改 | PatientRecordReport 的“模型标注”“模型说明，不可引用”“模型分析（待药师审核）” | 改为“本次回答提示”“回答自述，不能作为引用依据”“分析结果（待人工审核）”；保留回答自述与已核实事实的区别，以及人工审核要求。“已阻断”改为“已被拦下”，不显示被拦下内容的规则未改。 |
| 已改 | DocumentSectionResult 的“无条目（模型声明）”及可读范围分支 | 改为“本次回答称没有条目”/“本次回答称可读范围内没有条目”，保留自述和范围限定；不声称原材料为空。“处理中”同步为“运行中”。 |
| 只列 | 病历问答“核验详情”中的“独立语义核验/语义核验通过/推理模式/模型名” | 已在折叠详情，含单独核查与无额外核查两种真实路径；本批只改默认头部。 |
| 只列 | RuntimeLimitNotice 详情的“冻结引用/模型容量”；结果列表管理筛选的“模型轮次/工具次数” | 详细排查字段与管理筛选，不是正文提示；不删除诊断信息。 |
| 只列 | RunExecutionTimelinePanel 的“模型/工具/产物/高级调试” | 此批当前结果页使用 RunExecutionLog；旧时间线仍被其他入口引用，替换其信息架构超出本次一句话修复。 |
| 保留 | 检查结果中的引用按钮、来源位置、错误码详情 | 不把“看不懂”当作删除可追溯信息的理由。 |

## 验证与交接

改前基线（未修改 HEAD b105c907b）：后端 author_result/skill_result_view/runtime_limit_visibility/batch_report 100 项通过；前端 batch/result/header/patient-answer 35 项通过。新增运行中分类回归在修改生产代码前运行，4 个测试方法共暴露 28 个断言失败，确认能捕获旧问题。其余相关测试通过起点提交的 `/tmp/run-copy-main-baseline` 临时快照补核：后端 183 项、前端 256 项均通过，未切换或改动当前工作区。

追加的病历提示、文书声明、完成情况组件原版测试另在完整起点快照核对，17 项通过；主基线前端去重共 273 项。中途精简快照因未包含 fixtures 阻断，改为完整快照后通过；不是产品失败。临时源码快照均清理，原始日志仍保留在 `/tmp/run-copy-*-baseline*.log`。

- 后端相关最终回归：`backend/.venv/bin/python -m unittest`，11 个相关模块，191 项通过。模型与沙箱调用由测试 stub/mock，业务库无访问。
- 前端相关最终回归：17 个离线测试文件，298 项通过（0 跳过）；涵盖批量筛选与导出、停止后的分类、格子/段落提示、进度头部、问答 20 种组合、管理员/member、列设置折叠、普通同名输入/截断预览反例、作者表单与原有真实报告组件。
- TypeScript：`cd frontend && npx tsc --noEmit --incremental false`，0 错误。
- `scripts/dev/test-affected.sh origin/main`：因修改 `frontend/src/lib/api.ts`，仓库策略自动退回全量，后端 1285 模块、前端 203 条命令（另加 tsc 与运行时产物一致性，共 205 条）。首轮 `/Users/ryan/.yxdp2/logs/tests/20261111-165223-affected-144da2`：16193 通过、154 跳过、1 失败；该失败是文案同步前已加载的 `test_ex007_saved_limits_are_identical_in_word_excel_and_page` 旧字数断言（仍要求正文显示字符数），已同步为正文大白话 + 详细记录精确字数双重断言，相关 191 项已重跑通过；前端 205 条均通过。最终轮 `/Users/ryan/.yxdp2/logs/tests/20261111-170552-affected-c964fd/summary.json`：**PASS，退出码 0**；后端 **16195 通过、154 跳过、零非隔离失败**；前端 **205/205 命令通过**，含 tsc 和运行时产物一致性；已知隔离项 2 通过、1 原有 error、1 原有 failure，均匹配原清单条件；problems 与 cleanup_errors 均为空。耗时 997.532 秒，未登记或跳过任何新增失败。
- `git diff --check`：通过。

仓库原有隔离项全部执行，未删或跳过；最终轮已核对与首轮相同：

| 隔离项 | 结果 |
|---|---|
| `unit.test_decision_runtime.DecisionRuntimeTests.test_table_batch_rules_are_explicitly_rejected_before_material_reads` | 原有 error：SimpleNamespace 缺 parent_run_id。 |
| `unit.test_run_completion_persistence.WriteBoundaryAudit.test_all_production_source_writes_use_explicit_projection_boundary` | 原有 failure：已知写入边界清单仍列 batch_report_service.py:85。 |
| `unit.test_record_per_object_fanout.FanoutEntriesPG.test_reference_revocation_keeps_child_parent_and_sibling_results` | 通过。 |
| `unit.test_table_check_items.TableItems.test_forged_quote_and_foreign_object_are_local` | 通过。 |

隔离条件沿用 `scripts/dev/test_quarantine.json`，本批未改隔离清单，也不申请把新失败登记为已知失败。

Now：Claude 审 diff、确认 h 原运行入口、合并后本机截图走查。Later：上表只列的栏目和详细诊断措辞。Not needed：换模型、运行模型试验、改技能、改证据校验、加平台协议/服务、修数据库、重跑业务任务、部署。

已有生成文件不就地改写：重新导出可取得新呈现；旧的已保存汇总 Word/Excel 要重新生成才反映新说法，本批不触发生成、不改业务数据。

回退：本批没有迁移或数据变更；Claude 可按本报告 diff 撤销本批修改，避免覆盖其他用户修改。自动结论率不适用：本批没有跑业务检查，未改变结论或转人工规则。真实模型调用 0；工具不提供本执行会话 token/额度精确读数，不编造用量。

FIX_READY

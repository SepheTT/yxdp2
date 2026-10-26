# 超长病历"读后忘前"：边读边记（方向 1）方案

状态：Claude 骨架（10-25）→ 待 Codex 核实补全 → Claude 复核 → 实现 → 真实验证
用户决定（10-25）：采用方向 1（边读边记、压缩时保留摘录、只允许按出处定点回查），不做"整页重新取回"。

## 1. 问题

单份病历全文超过单次请求输入上限（约 10 万 token 级）时，历史压缩把已读原文换成回执；模型看不到前面内容，回去重读，最终被重复保护叫停，收尾只剩最后几页，判"需人工"。
实例：中间机 ec708d04（PPI 3dc892a1，17.6 万字病历，not_completed，tool_call_repeated，retry text_only）；同一份病历 48a97717 completed。
中间机病历字数：中位 9.9 万，P90 43 万 —— 超上限不是少数。
本机可复现材料：record_text_chars=538210 的运行 7783c457 / 82324fd9（partial）与 f41c14a1 / 43b8ed02（completed）；521988、406129、375690 等。

## 2. 已有机制

[Codex 修订] 已逐项核实；原骨架省略了完整快照、交付门禁和正常收尾语义，容易把工作记录误当成报告。详细文件:行号见 6.2。

- `record_finding` 同 label 覆盖，**每次成功返回全部 label 的最新状态**，不是只返回最后一个发现。supported/contradicted 要求已实际交付的 source_ref 和逐字 quote；另有 not_found、out_of_record。quote/note 各最多 120 字，note 不进入模型可见快照。
- `compact_history` 保留最后一次成功的**完整发现清单**，旧快照缩成提示；只压缩实际发送过的原文，新返回尚未发送的原文保留。原文工具结果整体换为一条含 refs/continuation 的回执；这类回执并非每项都有 hash，嵌套原文的另一分支才带 chars/hash。
- 六次成功读取原文、期间没有成功保存发现时提醒；提醒不强制保存。重复保护按工具名和完整参数判断，普通分页和不同范围回查已有不同签名。
- `finish_findings` 只要求存在至少一个发现，不验证技能所有要求已覆盖；成功后以 findings_complete 正常关闭工具并收尾。报告仍独立生成和核验；仅报告整体降级时 `_manual_finding_facts` 才救回已核验引文，且不恢复临床结论。

## 3. 假设的缺口

[Codex 修订] G1–G5 保留为原假设编号，结论以 6.3 为准；本机六个样本不能支持“压缩 → 整页重读 → 重复保护 → partial”的原始因果链。第 1 节中间机实例未核实，不把它当成本机根因。

- G1：补读文案存在，但样本没有整页重复导致停止；未证实为根因。
- G2：单 label 单 quote 的结构限制属实，但成功写入后的同 label 覆盖为 0；多引用扩容暂缺必要性。
- G3：没有独立全局已读/未读清单；已有分散回执和续读位置。不能据此推断模型不知道读过哪里。
- G4：本机首次压缩均晚于首次成功保存发现，未发生“六次提醒前压掉未记录页”的已证实故障。
- G5：最新快照包含全部已存 label；正常收尾不是只剩最后几页。报告不由快照自动派生，仍可能产生结构错误。

## 4. 设计决策

[Codex 修订] 根据真实根因缩减范围；用户选定的“边读边记、不做整页取回”方向继续遵守，但已有能力不重复建设。具体决策、最小修法及边界见 6.4。

- D1：从 Now 砍掉，多引用累积列 Later；先用不同 label 记录不同线索，不新增摘录工具。
- D2：改写为复用已有 refs 回执和 continuation；不新增全局清单，不从局部交付推导全病历未读范围。
- D3：从 Now 砍掉；没有提醒晚于首次压缩的本机失败证据，不为此引入两阶段压缩或新阈值。
- D4：砍掉额外计数豁免；现有完整参数签名已区分分页/不同范围。工具也没有“source_ref + 字符 start/end”的入参，不能按假想接口设计。
- D5：保留为现有行为的验收不变量，零新增生产逻辑；验证完整快照仍可见、未完成如实呈现。
- 替代的最小 Now 候选：对**正文已明确写出、且本运行实际交付的单个 `{basis:ref}`**，复用现有报告引用归一化补齐本条 `basis_refs`，随后照常核验；不修改证据准入条件。它解决的是报告结构层问题，是否改为当前实现目标须用户拍板。

非目标：不换模型；不改技能内容或发布版本；不改已发布表格技能（963721a2 / b28d80d2）；不放宽引用核验；不改 completion 判定、旧版材料运行时、预算、模型路由或重复保护；不新增前端、工具、存储、全局进度协议；不做整页取回；不碰 MiniMax。

## 5. 验收

[Codex 修订] completed 不等于全病历读完，也不证明临床结论正确；原“全部 completed”不能单独作为成功标准。15–20 万字本机材料未查到，改用已确认的 521988 字版本；具体版本、次数、接口、断言和停止条件见 6.5–6.6。

先用无身份信息的合成重放复现并关闭 82324fd9 的引用声明遗漏，同时保留伪造/跨运行/未交付引用的拒绝。通过后再做七次候选真实运行，普通病历另做两次同输入基线，共九次；不启动大规模评测。本轮仅写计划，未运行单测、未发起新 LLM 运行。

## 6. Codex 核实补全区

### 6.1 范围、完成条件和证据口径

- 核实日期：2026-10-25。HEAD、当前本地 origin/main 均为 `c6f104733`，分支 `fix/record-read-notes`；开始时指定方案为唯一未跟踪文件。未 fetch、切分支、提交、推送或改运行状态。
- 本轮目标：用当前代码及六次真实落库轨迹判断原假设，形成可执行的最小方案；完成条件是机制有代码定位、六次统计可复查、设计逐项裁决、测试/验收可发起、未决问题单列。**本轮没有证明修复已通过。**
- 本机数据仅经 `psql -X` 访问，每包 SQL 均为 `BEGIN READ ONLY; ... ROLLBACK;`。未读取敏感配置文件或环境变量、未导入应用配置、未访问远端或调用模型。只报告计数、技术标识和来源前缀，不保存病历正文或身份信息。
- `general_runs.agent_trace_json` 是 TEXT，须先转 `jsonb`；`tool_steps` 是计数，不是另一个事件数组。`steps` 前段是宿主工具执行轨迹，后段追加 `RecordSkillInput.steps`（`deep_agent_tool_runtime_service.py:6107–6108`），**整个数组不是统一时间线**。不得用全数组索引当模型轮数。
- 原文执行次数仅数 `step` 为数字且 `tool=patient_record_read_original` 的事件；保存次数仅数 `step=record_finding` 的事件。不能把带同一 tool 名的 `material_tool_return`、`material_supplement_delivery` 再算一次。
- 原文返回和实际交付分开：`material_supplement_delivery.record_ranges` 是累计集合（`skill_input.py:1002–1004`），不能用相邻累计集合重复出现的 ref 推断重读。
- 为核对物理重读，补查 `patient_record_returned_sources` 与 `patient_record_qa_runs` 的非正文坐标。按内部 tool_call_id 分组，再以 returned_at 匹配紧接着结束的原文工具执行；五个新循环样本分别匹配 8/2/3/6/23 组，与原文执行数完全一致，组内最后回执到工具结束相差 5–144ms。只用其页、unit、区间统计，不输出内部调用 ID 或完整 source_ref。
- `source_ref` 每次 register 都生成新 UUID（`patient_record_qa_evidence.py:87–105`）；因此“同一 source_ref 被重新签发”不能表示物理重读。下表同时列同页再次调用与相同物理区间的重复，区分 continuation 和真正回查。
- `00_READ_FIRST_FOR_CODER_CLAUDE.md` 已读；其引用的 `tasks/skill-framework-v2/goal-2026-10-16.md` 在此 checkout 不存在。本轮依据现有开发指南和 AGENTS 约束，不补造该文档。

### 6.2 第 2 节逐项代码核实

以下路径均相对仓库根；行号对应本轮 HEAD。

| 机制 | 核实结果与定位 |
| --- | --- |
| 启用范围 | `backend/app/services/deep_agent_tool_runtime_service.py:4237–4266`：RecordSkillInput 且不走 check_items 时启用 findings；不是所有病历/文档/表格入口统一拥有此工具。 |
| 提示和工具声明 | `backend/app/services/material_blocks/skill_input.py:37–39,126–143,762–773`：边核实边保存、按清单收尾；工具明确工作记录不替代报告。label 最多60字，quote/note 最多120字，状态另有 out_of_record。 |
| 保存与逐字核验 | 同文件 `802–844`：supported/contradicted 必须有 ref+quote；ref 必须在 delivery.ranges，quote 必须落在已交付区间；not_found 必须有相关搜索。`834–841` 同 label 覆盖，但返回 self.findings.values() 的**全清单**，仅移除 note。尚无清单总条数/总字数上限，不能误写为已有总容量限制。 |
| 正常结束 | 同文件 `846–850` 只检查有无发现；宿主 `deep_agent_tool_runtime_service.py:5682–5696` 在 finish_findings 成功或连续三次 unchanged 时进入 findings_complete。该信号不等于所有技能要求已经核查。 |
| 压缩触发 | `skill_input.py:489–508,577–590`：达到 S×0.65 才普通尝试；候选净省至少20%，或必要分支（原请求+增量超限、候选可容纳）才写回。force 跳过0.65入口，仍有节省/必要性判断。`INPUT_PRESSURE=.65` 来自 `backend/app/services/structured_table_result_service.py:151`，不是 tool_loop_budget 自定义常量。 |
| 压缩保留/交付保护 | `skill_input.py:509–576`：已发送 payload hash 和上次请求形状双门禁，新 tool_call_id 的未发送返回不得压缩；最新成功 findings 快照完整保留，旧快照换“见最新发现清单”。原文工具整体回执保留 refs 和 continuation；嵌套 text/excerpt/content 的分支才记录 chars/hash。`583–588` 只改模型历史，宿主原文/交付范围不变。 |
| 模型可见与回执 | 同文件 `960–1004`：仅实际请求中的原文激活 delivery；回执不重新激活。各回执已有 ref/page/unit/start/end，缺的是集中进度视图，不是完全没有已读位置。 |
| 六次提醒 | `deep_agent_tool_runtime_service.py:5682–5707`：成功保存发现清零读取计数；成功原文读取每6次提醒；失败读取不计，失败保存不清零。提醒在本轮工具返回之后附加；`6` 是读次数，不是页数、字符数或模型轮数。 |
| 重复保护 | 同文件 `5485–5527`：单调用连续相同签名第2/3次提醒、第5次停止；`5573–5588`：另有重复失败保护；`5732–5757`：record findings 模式成功相同完整参数跨轮第3次提醒、第4次停止，同轮相同签名只计一次。不同参数的定点回查本来就分开。 |
| 单次/累计预算 | `backend/app/services/tool_loop_budget.py:95–109,168–204`：先 compactor 再判断 attempts/C/T/S；max_input 默认60000，但本批实际冻结 S=100000、C=1080000、T=1500，record_loop_budget 的 max_attempts=60。容量按序列化请求估算，不是用整份病历字数直接判超限。 |
| finalize | 同文件 `214–280`：force 压缩，再复制历史、追加收尾指令；超 S 才进一步压缩 tool 返回；关闭工具，若模型仍调用工具则 text_only 重试一次。`deep_agent_tool_runtime_service.py:6069–6096`：findings_complete 不按预算中断降级，仍调用 reader.finish 核验报告。 |
| 报告和发现的关系 | `skill_input.py:1129–1161,1163–1198`：正常报告独立 validate_report；仅整体降级时重新逐字核验保存发现、转成 needs_manual facts。`backend/app/services/patient_record_result_contract.py:601–629` 展示这些事实并明确不是临床结论。不是把所有 label 自动转成 issues。 |
| completion | `skill_input.py:1215–1240,1271–1283`：重复停止本身不必然 partial；有发现的 question_scoped 运行不欠所有默认对象的全文阅读；局部证据拒绝、实际预算中断、未完成台账等仍影响完成。completed/record_evidence_status/clinical_review_status 是不同维度。 |
| 读取接口实际能力 | `backend/app/services/tool_runtime/patient_record_tool_catalog.py:139–140`、`backend/app/services/patient_record_qa_contract.py:15–31`：有 source_ref、unit_id、start_unit_id/end_unit_id、continuation、match_context；**没有字符 start/end 入参**。`patient_record_slim_tools.py:197–232` 恢复分页位置；报告可用 subrange 不等于读取工具也接受它。 |

### 6.3 六次本机轨迹：统计与 G1–G5 结论

所有六次数据库 status 都是 success。以下“发现 a/b/c”依次为调用次数/成功次数/最终成功 label 数；不同 label 的失败尝试不计入已存快照。

| run 前缀 | 字符数 / 技能版本前缀 | 原文读取 | 发现 a/b/c | 压缩 | 边查边存提醒 / 重复提醒 / 重复停止 | 结束原因 | finalize 可见发现数（重建） | analysis_completion |
| --- | --- | ---: | --- | ---: | --- | --- | ---: | --- |
| 7783c457 | 538210 / fe86e2d3 | 0¹ | 0/0/0 | 0 | 0/0/0 | 旧材料运行完成，budget.reason=null | 不适用 | partial |
| 82324fd9 | 538210 / 43a8eb7b | 8 | 13/9/9 | 1 | 1/0/0 | finish_findings → findings_complete | 9 | partial |
| f41c14a1 | 538210 / 43a8eb7b | 2 | 1/1/1 | 0 | 0/0/0 | 同上 | 1 | completed |
| 43b8ed02 | 538210 / ae9587b5 | 3 | 1/1/1 | 0 | 0/1/0 | 同上 | 1（not_found，无quote） | completed |
| 63091596 | 521988 / ae9587b5 | 6 | 8/7/7 | 1 | 1/0/0 | 同上 | 7 | completed |
| 9d519cbd | 406129 / 43a8eb7b | 23 | 12/8/8 | 3 | 3/0/0 | 同上 | 8 | completed |

¹ 不是零交付：7783c457 走旧材料预取/报告路径，只有10个材料事件，没有数字 step 的工具循环，也没有 record_loop_budget、findings_complete 或 finalize。旧材料预算 attempts=1、outer_attempts=1、qa_calls=0。不能把它拿来证明 RecordSkillInput 的读后遗忘。

发现统计补充：82324fd9 尝试13个 label，成功9个；63091596 尝试8个、成功7个；9d519cbd 尝试8个、成功8个，4次失败后重试。六次**成功写入后的同 label 覆盖均为0**。

finalize 列是从成功保存事件、全清单返回的代码、最后交付与收尾无二次裁剪重建，并非数据库存了完整最终 prompt。五次新循环 `tool_loop_finalize.compressed_results=0`，无 failure、无 text_only retry；正常收尾原文和快照没有再被通用 finalizer 截短。未来单测要直接截获最终请求确认，而不是把重建结果写成逐字 prompt 实测。

**压缩时点**（按 adapter 自己的事件顺序统计；R=此前原文返回数，F=此前成功保存的不同 label 数）：

| run | 每次压缩时点；估算输入 before→after | 提醒时点 |
| --- | --- | --- |
| 82324fd9 | R8/F9；70735→56173，改写16条历史消息；在 finish_findings 返回前，发生于保存13次尝试之后 | 第6次成功读取后1次 |
| 63091596 | R6/F7；50725→39315，12条；低于65000，结合唯一 force 入口可定位为 finalize 强制尝试 | 第6次成功读取后1次 |
| 9d519cbd | R12/F1：65135→49217（12条）；R22/F7：98405→84849（16条）；R23/F8：85529→84234（2条，finalize） | 第6、12、18次读取后，共3次；reads_since_finding=6/12/6 |
| 其余三次 | 0 | 0 |

82324fd9 的最后收尾请求估算52517；9d519cbd 为84310；63091596 为39391。这些值与压缩后数值不同，因为工具列表/后续消息变化；不能将其差值认定为额外压缩事件。

**同页与物理区间重复**：新发回执 UUID 与物理位置不是同一概念；五个新循环没有记录 source_ref 直读参数，部分首读参数只留空白 args，页号由宿主来源坐标补证。不得把空白 args 当成“完全相同调用”。

| run | 实际读页号（×N为调用次数） | 同页额外调用 | 相同 unit/start/end 额外返回 | 解释 |
| --- | --- | ---: | ---: | --- |
| 7783c457 | 工具循环不适用 | 不适用 | 不适用 | 旧材料预取，不能与循环读取混算 |
| 82324fd9 | 3、4、5、11、13、59、61、2 | 0 | 0 | 无原文重读 |
| f41c14a1 | 74×2 | 1 | 0 | 第2次是 continuation，非重复取同段 |
| 43b8ed02 | 3、4、5 | 0 | 0 | 唯一重复提醒来自 patient_record_search，非原文翻页 |
| 63091596 | 3、4、12×2、66×2 | 2 | 0 | 两次都是 continuation |
| 9d519cbd | 1×3、2、3×2、4、8、10×3、11×3、17、19、26、27、28×2、29×2、30 | 9 | 66个物理单元区间 | 4次正常续读；5次按 start_unit_id/end_unit_id 的回查：页10两次、页11两次、页3一次；没有重复保护停止 |

**partial 与 completed 真正差在哪里：**

1. **7783c457：旧版材料缺口。** 材料块还欠 procedures 24/28、basics 2/6、diagnoses 77/83、original_pages 232/255；medications 有 projection_partial/undetermined_medications。`material_json_parse_error` 为 JSONDecodeError、position=0、length=7196，但后续 material_draft_check 成功、无局部拒绝，不能把该解析事件直接当最终失败。最终保留7事实、3问题、8条台账；`material_blocks/runtime.py:244–267` 根据材料缺口置 partial，非重复停止。应使用现有已发布新循环版本重新验证，**不回补旧运行时**。
2. **82324fd9：正文引用声明漏填。** 最终保留7事实、3问题，但原草稿第4条问题（issues[3]）被拒绝，唯一 rejection=`issue_invalid_placeholder_or_text`，degraded_items_to_manual=true。removed_issue 的 reasoning 有一个完整 `{basis:ref}`（前缀 `src6-3e5`），该问题 `basis_refs=[]`；这个 ref 确实已在本运行 material_supplement_delivery.basis_refs 中交付（累计22个来源）。`patient_record_result_contract.py:469–477` 要求正文 token 已列入当前问题声明，`1148–1172` 据此移除问题，`1291–1295` 标局部降级，`skill_input.py:1226,1277` 最终置 partial。这是当前可证的直接因果链。
3. 为排除只是猜测，本轮只提取 `_issue_text` 的纯函数 AST、在内存检查该 removed_issue 的四个字段，不导入应用：原结果 `[true,true,false,true]`；仅给该问题补入其正文已有的那一个 basis 声明后 `[true,true,true,true]`。**这只证明结构门禁被关闭，不等于全报告重放或临床审核通过。**
4. **f41c14a1：范围不同。** inputs.general_input 多了 focus_scope，input_text 长141字；82324fd9 无 focus_scope、19字。前者只读页74、存1发现、输出1事实0问题，不能声称相同检查更可靠或同范围完成。
5. **43b8ed02：技能不同、结论很窄。** PPI 版本 ae9587b5，1条 not_found，最终0事实0问题；完成只表示本次 scoped 收尾通过，尚未人工证实检索覆盖充分。
6. **63091596、9d519cbd：保存后压缩仍可完成。** 分别保留5事实/2问题和7事实/3问题；均无报告拒绝。两次 record_evidence_status 都为 partial，却 analysis_completion=completed，进一步说明“需人工/证据状态/执行完成”不能混作一个失败指标。

**G 裁决：**

| 假设 | 裁决 | 对设计的含义 |
| --- | --- | --- |
| G1 回执诱发整页重读循环 | 文案事实成立；本机因果链未证实，六次重复停止均0 | 不据此改重复阈值或建新摘录系统 |
| G2 跨页信息被同 label 覆盖 | 工具结构限制成立；样本成功覆盖0、丢失多处 quote 未证实 | D1 不进 Now；多线索已有不同 label 可用 |
| G3 不知道已读范围 | 缺集中视图属实；已有回执/continuation，模型认知和失败因果未证实 | D2 不新增集中进度协议 |
| G4 提醒晚于首次压缩 | 本机样本推翻该时序：首次压缩F分别9/7/1，均已有提醒或记录 | D3 不进 Now；这不证明其他超大页永远不会发生 |
| G5 收尾只剩最新单条发现/最后几页 | “最新单条”推翻；“完整快照+可见历史→模型独立报告”才是现状 | D5 用测试守住现状，不重复实现 |

性能参考（llm_call_audit 按 run_id 聚合，包含收尾；HTTP调用数不冒充模型逻辑轮数）：

| run | HTTP调用 | prompt总量（含缓存） | 去缓存输入 | 峰值prompt | 运行秒数 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 7783c457 | 1 | 44615 | 44615 | 44615 | 43.428 |
| 82324fd9 | 18 | 696516 | 198340 | 67106 | 173.042 |
| f41c14a1 | 5 | 62978 | 31490 | 15546 | 21.753 |
| 43b8ed02 | 13 | 241186 | 70818 | 26474 | 52.901 |
| 63091596 | 19 | 658557 | 134013 | 52143 | 102.191 |
| 9d519cbd | 46 | 2634286 | 351278 | 90171 | 184.726 |

去缓存输入=`sum(prompt_tokens-coalesce(cached_prompt_tokens,0))`。finalize 审计中的 cumulative_input_estimated 是收尾前值，不与上表混用。

安全复查核心统计的 SQL（另需按上述顺序核对压缩时点及来源坐标，不输出 label/正文）：

```sql
BEGIN READ ONLY;
WITH runs AS (
  SELECT run_id, output_object_json::jsonb AS o, agent_trace_json::jsonb AS t
  FROM general_runs
  WHERE run_id LIKE ANY(ARRAY['7783c457%','82324fd9%','f41c14a1%',
    '43b8ed02%','63091596%','9d519cbd%'])
)
SELECT left(run_id,8) AS run, o->>'analysis_completion' AS completion,
  count(*) FILTER (WHERE jsonb_typeof(s->'step')='number'
    AND s->>'tool'='patient_record_read_original') AS original_calls,
  count(*) FILTER (WHERE s->>'step'='record_finding') AS finding_calls,
  count(*) FILTER (WHERE s->>'step'='record_finding' AND s->>'ok'='true') AS finding_ok,
  count(DISTINCT s->>'label') FILTER (WHERE s->>'step'='record_finding'
    AND s->>'ok'='true') AS saved_labels,
  count(*) FILTER (WHERE s->>'step'='record_context_compaction') AS compactions,
  count(*) FILTER (WHERE s->>'step'='record_finding_reminder') AS reminders
FROM runs CROSS JOIN LATERAL jsonb_array_elements(t->'steps') s
GROUP BY run_id,o->>'analysis_completion' ORDER BY run;
ROLLBACK;
```

### 6.4 D1–D5：Now / Later / Not needed 与具体改动

| 项 | 决定 | 为什么现在这样选 / 延后后果 | 具体改动点 |
| --- | --- | --- | --- |
| D1 累积摘录 | **砍掉 Now；Later** | 没有成功覆盖或多处引文丢失证据；改 findings 形状还会牵动快照、校验、降级救回。延后不影响当前已证结构缺陷的修复 | 当前不改 `RecordSkillInput.record_finding` / `_install_tools` / `_manual_finding_facts`。若未来出现同 label 被覆盖且影响结论的复现，再单独设计，不能先新增摘录工具 |
| D2 摘录+已读清单 | **改写；复用现有能力** | 最新清单已保留，分散回执已有位置；添加全局未读范围需要完整分母与容量设计，当前没有必要性 | 当前不改生产文件；验收复查 `compact_history` 的 refs/continuation 和快照。回执措辞可列 Later，但不得写“应已记录”来冒充已保存事实，也不能要求不存在的字符范围读取 |
| D3 压缩前提醒 | **砍掉 Now；Later** | 首次压缩前已有保存/提醒；无证据支持降低6次阈值或增设字符阈值。两阶段提醒需再多一次请求，可能先超S/C/T | 当前不改宿主提醒段或 `ToolLoopBudget.stop_reason`。未来须先捕获“首压缩前0发现且原文确丢”的同范围失败样本 |
| D4 回查计数豁免 | **砍掉；Not needed** | 不同参数已有不同签名；9d519cbd 的5次回查完成，反而是现有机制有效的证据 | 不改 `call_signature`、completed_record_call_counts 或失败保护。继续限制完全相同调用，防止窄范围循环绕过保护 |
| D5 完整快照收尾 | **保留为验收；生产已实现** | 完整快照已有；当前错误来自生成报告，不是快照缺一条 | 不新增报告派生器。复用 `compact_history` + `ToolLoopBudget.finalize`；只在现有 `test_record_findings_self_stop.py` 增一个最终请求可见性测试，直接断言完整清单和引文仍在 |

**建议替代的最小修复 R1（待用户选择目标，本轮未实现）：**

- 目标冻结为：在 skill_defined_scope 病历报告中，**当前问题正文已有完整单个 `{basis:ref}`，该 ref 经现有门禁证实为本运行实际交付的参考原文时，漏填 basis_refs 不再导致该问题被作为占位符错误删除**。原文、判断、fact_ids 不变。合成重放应恢复第4条问题且不因这个遗漏变 partial；其他缺口仍照常保留。
- 唯一预计生产文件：`backend/app/services/patient_record_result_contract.py`，函数 `_normalize_issue_references` 及 `validate_report` 的现有调用处（480–511、1148–1154）。复用 `TOKEN`、`ISSUE_FIELDS`、现有 claims 去重和 reference_normalizations 审计；调用方提供现有 `_delivered_basis` 的核验能力/上下文。只补**本条正文明确出现、完整且核验成功**的单来源 token 声明；不从兄弟问题或其他交付来源猜引用，不自动补 fact_ids，不新增通用解析协议。
- 仍由原 `_delivered_basis` / `_basis_ref` 检查 origin_run_id、registry scope、channel、实际交付区间；最终 issue 校验照常执行。未知、伪造、跨运行、病历来源冒充参考来源、未发送来源不补声明，保持原拒绝/人工语义；不通过删 token 或空正文“修好”错误。
- 仅在原先已经做引用归一化的 skill_defined_scope 分支启用。旧报告路径、表格、文档、默认聊天不接线；合并型占位符仍沿用已有规则，不顺便扩展。
- 为何必须现在/影响指标：直接关闭82324fd9唯一报告拒绝，改变“已交付显式引用因重复声明遗漏而删除问题”的计数；不要求改变读取次数、提醒时点或模型策略。若不修，模型再次漏填声明仍可能 partial；这与容量不足是不同问题层。
- 预计文件合计：生产1个；测试 `backend/tests/unit/test_record_report_source_marker.py`、`backend/tests/unit/test_record_findings_self_stop.py` 两个。`skill_input.py`、`deep_agent_tool_runtime_service.py`、`tool_loop_budget.py` **预计零改动**。
- 退场清单：R1 扩展现有归一化，不建立第二条流程、工具或结果格式，无旧资产需要退场。不得因此保留/改造旧版材料运行路径。

### 6.5 测试清单与命令（计划，尚未运行）

新增到现有 `RecordReportSourceMarkerTests`，全部使用现有合成 reader/registry/delivery fixture，不复制病历正文：

| 新增测试名 | 核心断言 |
| --- | --- |
| `test_explicit_delivered_basis_token_fills_missing_issue_claim` | 合成82324fd9形状：4条问题，第4条 reasoning 引一个已发送 ref、basis_refs=[]；finish 后4条保留，无该结构 rejection、无该 removed_issue，完成不因该遗漏降级，记录归一化审计 |
| `test_basis_token_claims_merge_in_all_fields_without_mutating_draft` | 四字段参数化；重复token只补1份，已有声明保持，顺序稳定，正文不改，原draft深相等 |
| `test_undeclared_basis_token_requires_actual_same_run_reference_delivery` | forged/foreign/patient-ref/returned-but-unsent/缺交付窗口均不能补为已核验声明；保留原有拒绝，其他已核验问题保留；仅 minted 或工具返回不算发送 |
| `test_basis_token_does_not_repair_unknown_fact_or_malformed_placeholder` | 未知fact、半截token、空token、含空白token照常拒绝；不顺便修fact_ids，不借用兄弟问题依据 |
| `test_legacy_report_does_not_fill_undeclared_basis_token` | skill_defined_scope=false 保持原严格结果，不改变旧运行时 |

新增到 `test_record_findings_self_stop.py` 的 `FindingReminderAndSubmitTests`：

- `test_finalize_sees_all_saved_findings_after_repeated_compaction`：沿用现有 `run_rounds` 与历史 fixture，合成不同页的9个已逐字核验发现、压缩两次、finish_findings；截获最终 call_model 请求，断言9个label及每条quote/source_ref均存在、旧快照已缩减；工具已关闭、宿主原文与delivery范围不变。只验证D5已具备的行为，不实现D1。

现有重点回归（保留原断言，不为了新方案放松）：

- `RecordReportSourceMarkerTests` 的8类现有引用拼写/恶意引用/legacy测试，尤其 `test_unknown_or_broken_placeholders_still_remove_issue`、`test_forged_foreign_patient_and_unread_markers_never_become_basis`。
- `RecordFindingTests.test_compaction_preserves_latest_list_and_registered_original`、`test_quote_must_be_verbatim_and_inside_delivered_range`、`test_failed_closing_preserves_six_verified_quotes_as_manual_without_conclusions`。
- `FindingReminderAndSubmitTests.test_six_reads_remind_once_successful_finding_resets_then_six_remind_again`、`test_finish_findings_closes_tools_and_reports_without_stop_reason`。
- `NonConsecutiveRepeatTests.test_rotating_third_success_warns_fourth_stops_and_finalizes`；`QuestionScopedCompletionTests`；`RecordHistoryCompactionTests` 的未发送保护/真实短单元/20%写回/交付范围不变；`test_record_floor_adopt.py` 的兄弟问题不借依据。

从仓库根运行，第一条聚焦新修改和安全边界，第二条做相关容量/收尾回归：

```sh
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_record_report_source_marker \
  backend.tests.unit.test_record_findings_self_stop \
  backend.tests.unit.test_patient_record_result_contract \
  backend.tests.unit.test_record_floor_adopt -v

PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_record_history_compaction \
  backend.tests.unit.test_record_skill_input.RecordSkillInputTests \
  backend.tests.unit.test_skill_tool_loop_budget \
  backend.tests.unit.test_tool_loop_repeat_finalize \
  backend.tests.unit.test_record_repeat_stop_completion -v
```

本轮未执行上述命令：`backend/tests/__init__.py:13` 会导入 test_env；`backend/tests/support/test_env.py:175–255` 会读取环境、启动隔离Redis、连接/初始化测试库，不符合本轮“只读调研+只写方案”的执行边界。以上是未来实现阶段命令，不是已经通过的验证。测试只能用隔离 `_test` 数据库，不能把业务库只读连接拿给 unittest 的初始化器。若需继续保持本轮严格不读环境/不启动状态，须先提供经过核实的离线 harness，不能直接运行或声称通过。

### 6.6 真实验收计划（未来实现后，未发起）

**先后顺序和固定条件：**

1. 先完成R1的合成复现/正反例及相关回归，再进入真实运行。实际运行由用户另行授权；本轮无新模型调用、无重启、无部署。先确认本机8000服务实际加载候选提交，不能在本worktree改文件后默认主checkout服务已经生效。
2. 两个现有发布版本已在本机 skill_versions 核实 is_published=1、runtime_adapter=deep_agent、record_reading_contract=skill_loop_v1：PPI=`ae9587b5-6b83-4637-a610-aadbd3a3220a`（skill=`e6464651-3081-4614-b897-7a834fab11c6`）；围手术期=`43a8eb7b-68d1-46a7-b6cf-1986d2c5829e`（skill=`2b37e769-dfcf-42e3-8e2c-32dddb510e1c`）。不发布新技能、不改已发布内容。
3. 保持该批已核实的 qwen3.8-27b 路由与冻结S/C/T口径；执行前只验证允许读取的路由标识，不查凭据、不改全局模型。若路由不一致或命中禁用供应商，停止该次对比并报告，不静默切换。
4. 15–20万字样本：本机按 document_content_units.full_text 的 parse_run 汇总再关联 encounter_versions，未查到；既有 runtime_limits 样本也没有。不得捏造 version_id。用下表521988字材料替代；若必须覆盖15–20万字，需要用户另提供已有材料位置，导入新病历不在本轮范围。

| 技能 | 固定病历 version_id | 字符数 | 候选次数 | 对照及目的 |
| --- | --- | ---: | ---: | --- |
| PPI ae9587b5 | ddacf3e9-064b-402c-b8f9-b76336d43816 | 538210 | 2 | 原43b8ed02同版本、同范围输入；验证不能只凭1条not_found算临床覆盖合格 |
| PPI ae9587b5 | ece93700-48dc-49af-8465-513ee7f3af36 | 521988 | 2 | 原63091596同版本输入；已有压缩的成功对照 |
| 围手术期43a8eb7b | ddacf3e9-064b-402c-b8f9-b76336d43816 | 538210 | 1 | **原82324fd9完整输入，无新增focus_scope**；不用f41c14a1窄范围替代 |
| PPI ae9587b5 | b12725a2-ed53-40f7-a2e4-91d74d335726 | 98048 | 1 | 普通病历；本机版本active，改动前同输入基线另跑1次 |
| PPI ae9587b5 | e2825470-93fd-49a3-ada8-60b88c8041e0 | 86215 | 1 | 普通病历；本机版本active，改动前同输入基线另跑1次 |

候选共7次，普通病历基线2次，总9次。406129字/`6ea3cfa0-8ce0-48b3-a92b-de17d1631d59` 已有9d519cbd真回查成功，列作只读对照，不再增加一批运行。若R1合成复现不能闭合，先停，不用继续跑大病历“碰运气”。

**如何发起：**

- 已有长病历使用原运行详情中的“重跑”，对应 `POST /api/v1/skill-runs/{完整run_id}/rerun`，完整ID从前缀唯一匹配解析，不在报告披露更多数据。接口在 `backend/app/api/v1/skill_runs.py:374–385`；`skill_run_control_service.py:28–77,121–133` 复用冻结 inputs、原 skill_version_id 并校验内容指纹。对43b8ed02重跑2次、63091596重跑2次、82324fd9重跑1次。执行前确认版本/parse仍可用；409则报告环境/版本阻断，不改库绕过。
- 普通病历从 `POST /api/v1/skill-runs` 创建，明确 pin PPI版本（`skill_runs.py:91–121`，请求schema见 `backend/app/schemas/skill_runs.py:56–74`）。`general_input={"encounter":{"encounter_id":按version查得并仅置于请求,"version_id":上表固定值}}`；input_text与kb_scope沿用43b8ed02的安全冻结输入，不增加focus_scope。技能表单的encounter字段已经从历史输入schema和inputs确认；encounter_id只用于本机请求，不输出。
- 接口创建范例来源：`scripts/batch_check_acceptance.py:158–166`，它使用 skill_id/skill_version_id/general_input 调 `/skill-runs`。**本轮及真实验收都不直接运行该批处理脚本**（有固定样本及环境凭据依赖）；优先使用现有已登录页面的请求路径，不读取任何凭据文件/环境变量。
- 运行后用 `GET /api/v1/skill-runs/{run_id}` 查看终态、数据库只读核对 general_runs 和 llm_call_audit。先前两个普通病历基线与候选用完全相同技能版本、输入、KB范围和病历parse；任一不同则不比较性能。

**每次必须检查：**

- 技能版本与病历版本/parse、`_runtime_limits` 的 record_text_chars/S/C/T、status、analysis_completion、record_evidence_status、material_coverage.question_scoped/expected/pending，以及 gaps 中的 removed_issue。
- 按6.1口径数原文调用、成功/失败发现与不同label、压缩及其R/F时点、提醒、重复告警/停止；核对 finish_findings、tool_loop_finalize.reason/failure/retry、patient_record_final_model_output.finish_reason 和最终报告拒绝理由。
- 保存清单完整性通过单测截获最终请求确认；真实数据库若仍不存完整prompt，按代码与交付记录重建并注明，不把重建当直接实测。发现不自动等于报告必须包含的结论。
- R1的硬通过项：合成823形状第4条问题不因**已交付单来源token漏声明**被删；伪造/跨运行/未发送来源不得升格。真实运行无相同结构拒绝、无finalize失败、无tool_call_repeated停止；不能为达成completed而删缺口或改变完成条件。其他实质证据缺口仍需人工，不能强迫全部completed。
- 临床质量另核：逐项对照技能要求和实际交付原文/参考资料，检查漏项、误判、否认/时序；至少覆盖所有issues、removed_issue、所有not_found与关键跨页事实。输出只报核对数量、错误数量、页号及source_ref前缀，不报告身份信息。0事实0问题也必须抽核搜索覆盖，不能自动放行。
- 性能记录 audit调用数、总prompt、cached/uncached输入、峰值、duration_ms；按同版本同输入比较。普通病历去缓存输入或耗时增加超过20%时先标为回归信号并核对调用/范围差异，不据两例声称统计显著，也不自动扩大跑数。R1不新增模型请求，修复效果以结构正反例为主。

### 6.7 风险、未决问题与最终裁决

**需要用户拍板（仅此目标问题，不是本轮写方案的权限请求）：**

- 是否把下一轮实现目标改为R1“已交付显式引用的声明归一化”？它属于报告结构层，超出原“容量/读后忘前”根因假设，须按 AGENTS 的问题分层及范围增长规则确认后再实现。推荐R1；D1/D3不捆绑进入Now。若坚持专修中间机循环，应由用户提供脱敏的本机可读轨迹，再定修法；本轮禁止远端访问，未核实ec708d04/48a97717。

**其余风险/限制（不扩为当前实现）：**

- 六次是选定样本，不能外推没有读后遗忘；只能说当前partial证据不支持它。中间机字数分布、模型、版本及停因未验证。
- completed 依赖模型提交的scoped检查，平台没有技能条件的完整分母；对f41c14a1/43b8ed02尤其不能宣称全任务质量已通过。是否建立条件覆盖账本属于另一项需求，Later，不借本方案接入。
- R1若无条件从token补声明会改变未知占位符行为或把未交付来源洗成有效。必须仅补现有门禁通过的单来源token，并保留全部负例/legacy行为；如果实现必须改准入门禁，停止并重新评估。
- 已保存quote最多120字、单label覆盖、note不回传确有容量边界，但尚无它们导致这批失败的证据。多引用数组、全局进度、字符区间读取接口均Later，不在预计文件里。
- 现有敏感字段脱敏使部分首读参数不可恢复；物理坐标与宿主回执可补证页号/区间，但不能重建模型思路或全部原始tool arguments。不能把缺日志当0，也不能从累计delivery当重读。
- 当前代码、历史运行、服务加载版本是三类证据；本轮没有核实当前监听进程的代码身份，未来验收前必须核实。未运行单测或真实新任务，未宣称修复有效。

**裁决：核实补全 READY；原 D1–D5 整包实现 NOT READY。建议R1经目标确认后进入最小实现；D5保留为已有能力验收，D2复用现有回执，其余不进Now。**

## 7. Claude 复核与中间机证据（10-25，用户授权只读查询中间机）

### 7.1 中间机真实轨迹（PPI 版本 5245b7f8，与本机 ae9587b5 判断规则文本 md5 相同 303bdfec…）

| run | 原文读取 | 搜索 | record_finding | 压缩 | 边查边存提醒（reads_since_finding） | finish_findings | 结果 |
| --- | ---: | ---: | ---: | ---: | --- | ---: | --- |
| 6ed6919f（原始失败） | 26 | 2 | 0 | 2 | 6,12,18,24 | 0 | partial |
| 48a97717（重跑） | 30 | 5 | 0 | 4 | 6,12,18,24,30 | 0 | completed |
| ec708d04（重跑） | 42 | 2 | 0 | 5 | 6,12,18,24,30,36,42 | 0 | not_completed（tool_call_repeated，非连续重复第4次） |

ec708d04 读页顺序：1,2,3,4,7,15,16,19,21,22,5,6,8–14,17,18,20,23（全部 23 页已读），之后 21,22,19,16,15,7 → 压缩 → 15,16,19,21,22 → 压缩 → 15 → 重复停止。

### 7.2 结论

真实根因 = **模型完全不调用 record_finding**：三次运行 0 次记录，7 次提醒全部被忽略；病历的 PPI 命中页多（该技能本身要求"只读命中页"，命中页即 23 页），原文累积超过单次输入后被压缩成回执，模型手里没有任何笔记，只能回去重读，直到非连续重复保护停止。
本机样本没有复现，是因为本机长病历上 PPI 命中页少（43b8ed02 仅读 3 页）或模型恰好记录了。
Codex 6.4 的裁决（D1/D3/D4 不进 Now）基于本机样本，在中间机证据下需修正：**D3 改为硬门槛**，其余维持。

### 7.3 定稿设计（Now）

N1 记录门槛（替代"只提醒"）：record_findings_active 时，自上次成功 record_finding 以来已成功读取原文 6 次（现有 original_reads_since_finding 计数、现有第 6 次提醒保留）后，下一次 patient_record_read_original **不执行**，宿主直接返回可纠正结果：ok=false、error_code=RECORD_FINDING_REQUIRED_BEFORE_MORE_READS、notice="已连续读取原文6次未记录发现。先用 record_finding 记下已读原文中与检查条件相关的已核实事实（没有相关内容的条件记 not_found），记录成功后再继续读取。"
- 被拦的调用不计入 incomplete/completed 重复计数，不签发来源、不交付原文。
- 连续被拦 3 次（中间没有成功 record_finding）→ 进入现有 submit_only_finalize，停止原因 findings_required（新增枚举值，按现有停止原因流转与报告语义处理，未读部分如实为未核查）。
- 只作用于 patient_record_read_original；搜索、资料检索不受限。一次模型回合内多个读取调用时，按顺序计数，超出部分逐个被拦。
- 不改提醒阈值、不改压缩、不改 record_finding 形状（D1 仍 Later：若门槛上线后出现同 label 覆盖丢信息，再单独设计）。

N2 R1（依据漏填自动补声明）已单独 PR 合并，不在本分支。

### 7.4 验收

- 单测（test_record_findings_self_stop.py 现有 FindingReminderAndSubmitTests 风格）：第 7 次读被拦且未调用 dispatch；拦截返回不计入重复计数；成功 record_finding 后重新放行并清零；连续拦 3 次 → findings_required 收尾；findings 未启用（check_items 路径）不受影响；搜索不受影响。
- 相关回归：6.5 节两组命令。
- 本机真实：重跑 63091596、9d519cbd 同输入各 1 次 + 普通病历 1 次，确认不退化（completed、无新拒绝）。
- 两机部署后，中间机：PPI 5245b7f8 在 6ed6919f 那份病历上 3 次、345e9361 那份 1 次、围手术期 99e5a84b 在 23f80339 那份 1 次。通过线：record_finding>0、无 tool_call_repeated、completed，Claude 抽核结论与原文一致。

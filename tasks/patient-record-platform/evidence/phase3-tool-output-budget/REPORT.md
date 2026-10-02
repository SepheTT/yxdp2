实现完成；READY：本轮有预算的工具投影与离线验证。NOT READY：完整测试全绿和真实模型试跑验收。

目标是消除已验证的单次工具大返回和串行小块原文读取。未增加累计对话历史上限，未改引用验证、报告验证、权限或模型路由。基线 HEAD cbcc9a5b0e9517b7f6db035810bd035f3117a12a；branch feat/phase3-tool-output-budget。既有未跟踪任务 prompt 未修改。

预算按 len(json.dumps({"ok": true, **response}, ensure_ascii=False)) 计算，与当前 tool runtime 的序列化一致，包含 JSON 与宿主标识。概况 4,000 字符；分类、搜索、原文、问答、用药各 8,000 字符。分页器预留 700 字符宿主封装空间，封装完成后再检查硬上限。概况只负责文书目录/分类计数，故预算减半；其余给关键字段或可引用原文留更多空间。页码、页总数、has_more、next_cursor 与“第 N/M 页，还有更多”明确告知分页。

超长单条记录通过 json_fragment 显式分片：按 item_index/fragment_index 拼接 json_fragment 后 JSON 解析，恢复整条记录；metadata_fragment 同理恢复元数据。没有切掉字段后冒充完整行。翻页须保持筛选条件和 page_size；非法页起点报错。病历事实批次/目录仍由宿主既有绑定固定。

概况没有 detail rows、unit_ids、覆盖账本或完整 encounter 对象，只给文书 ID、类型、标题（冻结快照没有标题时为 null，不猜标题）、页范围、单元数量与八类计数。分类默认给 fact_id、quality、pages、关键 fields；fields 选择字段，query 不区分大小写匹配指定字段或默认 name；detail=true 给全部字段、normalized 和导航出处摘录，这些仍不可引用。用药默认关键临床值、entry_id、组、质量/问题，occurrences 仅次数/页号；参考分区仅计数，保留顶层参考/partial 警示；detail=true 可分页取原详情。搜索只给简短命中导航，没有 evidence receipt；按 page_no/unit_id 回读原文。

原文 page_no 合并该页全部存储的物理 unit，start_unit_id/end_unit_id 为含端点的连续范围；unit_id、source_ref 与旧 continuation 保留兼容。保留 view=all 的物理单元身份和字符偏移，避免 UI 合并表格改写 unit 文本。长单元按字符区间分段，并按真实 JSON 转义成本控制长度。每个实际交付区间独立 register(...citation_eligible=True)，原文在 items.text 中只发送一次；公开 source 只保留 receipt 身份、unit/页/representation、start/end、扫描标记等，完整 excerpt/hash/quality/原页 URL 留在原 receipt 表。调用预算检查、宿主 revalidate 成功后才 mark_returned，仅当前已交付 sources 激活。未送出的 unit 不注册回执；正例、伪造文字、越界区间、跨 unit 与跨 consumer 仍经原验证器。未改 patient_record_qa_evidence.py 或 patient_record_result_contract.py。

问答预算覆盖保存的完整结果；短结果保留原结构，长结果按 field/index 分页，超长值再分片。continuation+cursor 只读该 general_run 既有 QA 状态，并走原 start_run_context/revalidate 权限；不再次调用模型，也不增加新的存储或缓存。

Chat 继续调用原 patient_record_tools.execute_context_tool，保留完整概况/分类/搜索/原文和原 receipt 算法。共享 ToolInput 仅增加可选字段；本轮 hard cap 只作用于六个共享 catalog 工具。Chat 不获得本轮减量，既有长返回风险仍在。catalog 搜索导航不再 mint 候选来源、用药默认不再逐次列出处；模型需按页回读。原文响应不重复 table_rows/坐标/来源摘录，既有引用只需 source_ref 和字面原文，完整验证信息仍在服务端。

离线回放：主库 pharmacy_review 的只读 REPEATABLE READ 事务，SELECT-only；context、权限重校验和 receipt 持久化用内存替身，未伪称为 live 权限测试。引用/权限由单元和独立测试库既有回归验证。原文来自 encounter_fact_generations.snapshot_json，通过 page_reading_view(view=all) 保留固定转录；用药走实际 medication_list_for_scope；分类/搜索/计数使用实际 SQL 和算法。无主库写入或模型调用，无重启/提交，无其他 worktree 操作。测试使用既有隔离 *_test 数据库，不写主库。

三例 version：1=6ea3cfa0-8ce0-48b3-a92b-de17d1631d59；4=3ee31eea-2c07-4795-ab39-1b12b2ecb8c2；5=f5214368-dce2-46af-8822-84da1a5ef67a。119 条默认及后续翻页响应全部在预算内；概况最大 3,514，所有已回放工具最大 7,553 字符。

下表“前”为旧算法默认首响应；分类为 page_size=200 以对齐真实试跑的 168/39 条。旧响应统计为工具正文（未加小型 transport envelope），新统计包含 ok 与宿主 envelope，所以没有通过漏计新封装美化减量。后每个数字对应一次响应，合计是所有页的历史体量。前默认响应和后所有页覆盖不总相同，原文列尤其如此。

| 样例 | 工具/请求 | 前字符数 | 后各响应字符数 | 后全部页合计 |
|---|---|---:|---|---:|
| 1 | patient_record_overview | 140,274 | 3481 / 3241 | 6,722 |
| 1 | patient_record_medication_list | 50,549 | 7158 / 6356 | 13,514 |
| 1 | category:basic_info | 541,369 | 7539 / 7528 / 7532 / 4134 | 26,733 |
| 1 | category:diagnosis | 70,190 | 5797 | 5,797 |
| 1 | category:medication_order | 221,751 | 7386 / 7488 / 2496 | 17,370 |
| 1 | category:lab_result | 612,528 | 7371 / 7495 / 6259 | 21,125 |
| 1 | category:exam_report | 47,318 | 1855 | 1,855 |
| 1 | category:vital_sign | 46,149 | 4371 | 4,371 |
| 1 | category:procedure | 60,342 | 4723 | 4,723 |
| 1 | category:billing | 353,492 | 7472 / 7553 / 7524 / 7543 / 1718 | 31,810 |
| 1 | patient_record_search | 209,521 | 7502 / 7331 / 2616 | 17,449 |
| 1 | original:page:10 | 54,114 | 7305 / 7322 / 5790 | 20,417 |
| 1 | original:page:11 | 52,717 | 7301 / 7511 / 5172 | 19,984 |
| 1 | original:page:28 | 19,279 | 7422 | 7,422 |
| 1 | original:page:29 | 20,210 | 7375 / 1202 | 8,577 |
| 1 | original:page:30 | 18,173 | 6869 | 6,869 |
| 1 | patient_record_qa | — | 无已保存问答，未调用模型 | — |
| 4 | patient_record_overview | 199,143 | 3485 / 3514 / 3110 | 10,109 |
| 4 | patient_record_medication_list | 24,774 | 5901 | 5,901 |
| 4 | category:basic_info | 787,107 | 7488 / 7448 / 7545 / 7470 / 7501 / 7528 / 7478 / 7445 / 7483 / 7546 / 4253 | 79,185 |
| 4 | category:diagnosis | 160,795 | 7470 / 5227 | 12,697 |
| 4 | category:medication_order | 233,163 | 7430 / 7425 / 2638 | 17,493 |
| 4 | category:lab_result | 1,051,880 | 7534 / 7551 / 7381 / 7513 / 7461 / 7530 / 7382 / 7546 / 5167 | 65,065 |
| 4 | category:exam_report | 303,408 | 7495 / 6787 | 14,282 |
| 4 | category:vital_sign | 66,269 | 5631 | 5,631 |
| 4 | category:procedure | 60,012 | 4688 | 4,688 |
| 4 | category:billing | 391,624 | 7526 / 7525 / 7531 / 7440 / 6343 | 36,365 |
| 4 | patient_record_search | 377,759 | 7330 / 7307 / 7454 / 3400 | 25,491 |
| 4 | original:page:59 | 18,365 | 6965 | 6,965 |
| 4 | original:page:60 | 19,817 | 7178 / 1202 | 8,380 |
| 4 | original:page:61 | 20,214 | 7377 / 1202 | 8,579 |
| 4 | patient_record_qa | 47,895 | 3949 / 5743 / 6312 / 4216 / 5983 / 7279 / 6597 / 4107 / 7317 / 5028 | 56,531 |
| 5 | patient_record_overview | 97,458 | 3497 / 2978 | 6,475 |
| 5 | patient_record_medication_list | 33,351 | 7267 / 2610 | 9,877 |
| 5 | category:basic_info | 466,795 | 7430 / 7469 / 2743 | 17,642 |
| 5 | category:diagnosis | 197,581 | 7499 / 7509 / 2342 | 17,350 |
| 5 | category:medication_order | 190,953 | 7531 / 6609 | 14,140 |
| 5 | category:lab_result | 53,881 | 4150 | 4,150 |
| 5 | category:exam_report | 167,284 | 7252 | 7,252 |
| 5 | category:vital_sign | 77,903 | 6218 | 6,218 |
| 5 | category:procedure | 20,533 | 1952 | 1,952 |
| 5 | category:billing | 113,439 | 7422 / 3268 | 10,690 |
| 5 | patient_record_search | 223,740 | 7363 / 7377 / 4368 | 19,108 |
| 5 | original:page:15 | 39,736 | 7366 / 7544 | 14,910 |
| 5 | original:page:26 | 19,987 | 7263 / 1202 | 8,465 |
| 5 | original:page:27 | 18,450 | 7007 | 7,007 |
| 5 | patient_record_qa | — | 无已保存问答，未调用模型 | — |

样例1/5没有已保存 QA result，禁止真实模型条件下未完成这两例的真实问答 replay；问答分页用样例4已存回答（仅投影，不执行 QA 引擎）以及长答案/JSON 转义的离线合成单测。没有用合成结果冒充真实问答。

78d2c404 顺序估算：首轮概况/用药仍是历史证据推定，工具名与顺序未保存，不升级为已证实。旧首轮概况140,274+用药50,549+basic_info541,369+diagnosis70,190=802,382字符。新前四响应23,975字符（约减少97.0%），取完所有导航页52,766字符（约减少93.4%）。取回历史25个不同原文 unit 的响应合计33,060，总工具历史85,826字符；按页读10/11/28/29/30页则原文63,269，10次响应，总历史116,035字符，相比802,382约减少85.5%，但阅读范围更广。前四响应不是全量目录/分类已读的证明。

这些是工具历史体量，排除系统/skill 提示、用户输入、模型输出/工具参数；不是把每轮重复发出的整个 history 加起来的网络累计量，不换算 tokens，也不预测医院27B模型实际耗时。真实试跑由 Claude 合并/部署后执行；20+轮小块读取能减少多少模型往返仍需试跑验证。

测试均从 backend 运行，指定四组的命令为 PYTHONPATH=.. PYTHONPYCACHEPREFIX=/tmp/yxdp2-p3-pycache .venv/bin/python -m unittest discover -s tests -p '<pattern>' -v。patient_record 首轮缺仓库根导入路径，补 PYTHONPATH 后结果如下：

| 测试 | 实际结果 |
|---|---|
| test_patient_record*.py | 887 tests，9个子测试缺历史JSON错误，2 skipped |
| test_tool_runtime*.py | 202 tests，2个沙箱schema golden失败 |
| test_skill_run*.py | 153 tests，1个production skill_runs view消费者诊断失败 |
| test_general_authoring*.py | 297 tests，全通过 |
| 最后针对性回归 | 39 tests，全通过（含12个新增测试、既有catalog/用药/PG服务回归） |
| git diff --check | 通过 |

三项失败在 /tmp 中的 cbcc9a5b0 git archive 副本单独复现（无新 worktree、无 branch/state 变更）；9项缺历史文件错误也在该副本复现。没有修复无关 baseline 问题。新增覆盖预算/不丢不重/分页一致、超长字段重组、compact字段/筛选、药组与出现次数、整页/连续范围receipt、引用正反例、旧source_ref/continuation、JSON转义、Chat旧投影、问答翻页不再调用模型及consumer检查。

修改文件：
- backend/app/services/patient_record_output_budget.py（新增，统一字符预算/分页）
- backend/app/services/patient_record_slim_tools.py（新增，四个模型无关catalog投影/页原文）
- backend/app/services/patient_record_medication_tool.py（catalog紧凑用药投影/detail）
- backend/app/services/patient_record_qa_contract.py（可选筛选/详情/范围参数）
- backend/app/services/tool_runtime/patient_record_tool_catalog.py（接入、schema/描述、QA保存结果分页）
- backend/app/llm/prompts/tasks/general_capability_authoring_v1.md、backend/app/services/general_authoring_session_service.py（两处创建指南同步）
- backend/tests/unit/test_patient_record_output_budget.py（新增12项回归）
- backend/tests/unit/test_patient_record_tool_catalog.py、backend/tests/unit/test_patient_record_medication_tool.py（跟随公开紧凑receipt/出现次数契约更新断言）
- 当前证据目录 replay.py、replay-sizes.json、test-summary.json、REPORT.md（无病历正文，只有汇总体量与固定ID）

未做：option 2历史总上限、真实模型试跑/性能测量、样例1/5真实QA replay、缺历史JSON恢复、沙箱golden/路由诊断修复、服务重启、提交、合并、部署。

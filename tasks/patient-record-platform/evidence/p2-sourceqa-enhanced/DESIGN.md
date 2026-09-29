# 病历 Source QA enhanced 设计与实现边界（2026-09-28）

## 目标与完成条件

所有病历问题继续走资料问答；去掉逐行发布裁剪，保留原 Source QA 引用编号与名称机制；独立语义核验、一次修订与重新核验全部使用精确 qwen3.8-27b。落库与前端必须能区分实际通过、拒绝、修订、修订失败和执行失败。六步默认路径、病历隔离、v2 切片、预热及 30/300 秒环境变量不变。

本次观察：旧 publication 将正文逐行拆分，基于字面匹配及引用继承删行；普通 Source QA 的 finish 则直接发布已解析正文。因此问题根因是病历适配器新增的发布规则，并非切片索引。

## 原增强模式并不是 Source QA 的一个参数

- `backend/app/services/source_qa_service.py:610` 的 execute_source_qa 没有 enhanced 参数。检索后最多三次生成，含一次补查和一次格式／名称纠正；主调用 task_name 为 default_agent_turn_v1（:638），强制 qwen3.8-27b 且 thinking off/disabled（:641）。这属于普通 Source QA，不能当作 enhanced 的 thinking 依据。
- `backend/app/services/source_qa_service.py:523` finish 直接发布 answer.body；`:490` name_citation_outcome 在一次纠正无效后就地标注名称，**不删掉正文**。
- `backend/app/services/source_qa_contract.py:97` parse_answer 校验完整 JSON、大小、completeness、引用语法和已签发编号；answered 至少一个引用，并拒绝外部 Markdown 链接。所谓“只校验引用编号”仍沿用这些原生格式约束，不新增行级门禁。

## 原增强链路：步骤、失败与模型

| 步骤 | 现有实现与 task | thinking 与失败语义 |
| --- | --- | --- |
| 决策、检索／阅读编排、候选生成 | default_agent_turn_v1；`backend/app/services/agent_model_gateway_service.py:414` 解析绑定路由；`backend/app/services/agent_controlled_excerpt_tool_service.py:4682` 建立候选 | :420 读取 get_effective_qwen36_thinking_mode；不是固定 off。受控工具要求合法候选及来源身份 |
| 能否作答判断 | document_rag_answerability；`backend/app/services/document_dual_layer_rag_service.py:1128` legacy structured 调用；`:1853` run_dual_layer_rag 选择模式 | legacy 沿用 LLM 配置；qualified 模式使用专属 profile。evidence_only 分支 :1958 不调用 answerability，不能把它写成所有 enhanced 请求必经步骤 |
| 独立语义核验 | 与候选同一路由 default_agent_turn_v1；`backend/app/services/document_source_limited_explanation_service.py:812` 构建独立上下文，`:1229` 投影模型请求，`:1397` 校验返回 | 独立上下文只含问题、候选、已读证据及审核契约；不得混入完成审核历史。`:1432` 判断来源支持、任务完整性、适用边界和各段 verdict；未通过不能宣称已核验通过 |
| 修订与复核 | default_agent_turn_v1；`backend/app/services/agent_controlled_excerpt_tool_service.py:4698` 增量／完整候选修订；`:4712` 拒绝未变化候选 | 重新冻结完整候选再审核，不能只审核变化片段或复用旧候选通过结论 |
| 修订失败说明 | Host 确认 selection_invalid + agent_controlled_revision_no_progress；`backend/app/services/agent_runtime_chat_activity_service.py:92` | PR #572（本地提交 924927218）只增加真实终态失败原因展示，不放宽发布。:89 文案“回答未通过来源支持核验，后续修订未形成有效的新候选，本轮未发布答案。” |
| Chat 展示 | `backend/app/services/agent_runtime_chat_adapter.py:1063`，`frontend/src/components/chat/ChatView.tsx:3424` | 只有实际 review_hash 和 candidate_hash 存在才显示 performed；失败显示 incomplete，不能根据 mode 推断核验已执行 |

## 必须由 Claude 决定／提供的配置

禁止读数据库和 .env，因此本次只能核对代码，不能确认当前运行值。用户提供的 document_rag_answerability → deepseek-v4-flash、default_agent_turn_v1 无路由，作为外部事实记录，未自行连接核实。

1. 生成／审核／修订：`backend/app/services/system_settings_service.py:72` 的优先级是 task_modes → 全局 system_settings → 环境；`:64` 最后可返回 provider_default。源码没有这几个步骤固定的 thinking 值。现有病历 adapter 硬编码 off 不能作为增强模式依据。需要 Claude 提供明确值，或确认只沿用主系统动态配置，缺少明确配置则拒绝调用。
2. answerability：`backend/app/services/document_rag_answerability_runtime.py:48` profile 支持 provider_default/disabled 和明确 transport；`:172` 绑定精确路由及 qualification。不可把 deepseek 路由的 qualification profile 当作 qwen 已通过的资格。需明确病历使用 legacy 还是 qwen 的 qualified profile，并提供相应 thinking 决定。
接线还需解决的技术差异（工程责任，不额外要求用户批准）：结构契约：原 enhanced 候选 `document_source_limited_explanation_service.py:382` 最多 6 段，每段 1200 字／4 引用，全文 4000 字；普通 Source QA 正文允许 24000 bytes。直接把全文塞进一段会产生新的长度／引用上限门禁；逐行分段又会违背整段发布要求。建议增加**病历局部整篇候选适配**，复用原语义核验维度和失败语义，保留正文与局部 S 引用，不导入原结构化候选的裁剪／继承机制；实现时必须明确整篇适配与原 enhanced 原样调用的区别，不能静默新造简化审核并声称“已接入原 enhanced”。

## 模型固定与隔离接线方案（未实施）

病历专用 resolve_target 接受 default_agent_turn_v1 和 document_rag_answerability，每次从启用注册项中精确查找 model_name == qwen3.8-27b，唯一匹配、无 fallback；保留原 task_name 作为审计角色，另记录病历 source_context。各次调用前复查权限／传输授权与禁用模型、禁用端点。thinking 从上述经确认的对应角色配置读取，记录值和来源；不能通过切换为病历 task_name 丢失主系统 task thinking 设置。不要修改全局 task route，也不要经过默认会回落全局模型的调用入口。知识库入口不注入这个 resolver。

## 时限

原普通 Source QA `source_qa_service.py:622` 建立单次总 deadline；病历 `patient_record_sourceqa_reading.py:43` 允许环境覆盖 60–300 秒，默认仍为 180。检索 30 秒限制保留。

qualified answerability `document_rag_answerability_runtime.py:54` 最多 30 秒、两次尝试共用 deadline（:457），网络预留 0.5 秒。独立审核 `document_source_limited_explanation_service.py:53` max_output_tokens=16384、temperature=0；`:788` 重试次数依契约版本，部分版本两次。原增强不是“三次 Source QA 生成预算加一次审核”；生成、补查、格式纠正、answerability、审核、修订、复核可能超出原三次调用预算，无法保证 300 秒内成功。接线必须所有步骤共用同一个剩余总 deadline，不给每步重置 300 秒；不足则标注核验／修订未完成。300 秒是硬上限，不是成功保证，真实延时只能由 Claude 运行验收。

## Now / Later / Not needed

- Now：先完成已明确授权的发布门禁／旧测试清理、整篇正文评分、electronic runner 参数；先写测试，记录失败再修复。增强接线依赖上述 thinking／answerability 配置决定。
- Later：决定后补齐增强四路径、模型角色全覆盖测试，接线落库和前端共享增强状态展示；之后执行 24 × 2 真实验收。
- Not needed：全局路由调整、服务增设、六步改造、索引重建、扩大检索时限、MiniMax、真实模型调用、自动启动服务。

## 当前交付状态

增强接线尚未实施；现存 result.semantic_review=not_performed 保持诚实。不能将这一阶段修改部署为已完成的增强核验，也不能开始正式 48 次验收。

## 本阶段已实施与验证

- `backend/app/services/patient_record_sourceqa_service.py:46`：用原 parse_answer 重验候选，正文完整发布，名称标注不再删文；删除全部字面／逐行／继承 helper。
- `tasks/patient-record-platform/evaluation/phase2/prescore.py:17`：整个已发布正文是一个匹配单元，引用只保留来源，摘录不参与得分；answer_n 此时是正文单元数，不是提取事实数。
- `tasks/patient-record-platform/evidence/p2-sourceqa-trial/republish.py:29`：原生编号／格式检查和名称标注，失败不发布；明确没有语义核验。
- 删除 fix4/fix5/fix6 测试及 trial 中旧逐行裁剪测试；fix2 的切片／阅读测试保留，仅移除已废弃的发布／评分断言。
- `frontend/src/components/chat/PatientRecordAnswer.tsx:36`：引用展示文书名，仍诚实显示未独立语义核查。
- `tasks/patient-record-platform/evidence/p2m2/real/run-dev6.mjs:13`：electronic 精确选择 Q01–Q24。
- tests-before.log：先运行 6 项新测试，8 个失败断言（含子测试）。tests-after.log：79 项通过，包含 6 项隔离测试。
- frontend-tests.log：16 个既有病历测试入口 + PatientRecordAnswer 入口通过；node:test 汇总 55 项通过，另有脚本式断言。typecheck.log 为空且退出 0。
- 尚未实现／测试：增强通过、不通过、修订、修订失败四路径；所有增强模型角色固定；增强结果及各步 thinking、耗时落库与展示。

## 2026-09-28 enhanced-3 实施更新（覆盖以上暂停状态）

配置已由用户明确为 legacy + legacy，thinking=disabled。阻塞解除，完整接线见当前 RUN.md。

- `patient_record_sourceqa_enhanced.py`：复用 legacy answerability schema／重试／验证，注入独立病历传输；整段正文适配增强核验器，不使用其限制六段／四引用的候选构造器，也不裁剪内容。复用 WORKSET_REVIEWER_SYSTEM_PROMPT、_validated_review 与 review_allows_publication；JSON 回传并验证候选和证据 hash。初审和复审均无生成历史，修订单独接收前一审核。
- `patient_record_sourceqa_service.py`：两个原 task_name 都由病历 resolver 精确解析 qwen3.8-27b；thinking 与来源固定。finish 在原事务中保存增强回执及每次调用详情；不新增表。
- `source_qa_service.py`：仅增加显式可选 enhanced 适配器；KB 调用默认 None。共用检索／生成 deadline；原知识库路由及六步默认不变。
- `PatientRecordAnswer.tsx`：沿用已有折叠详情／来源展示方式，增加五种审核状态、修订原因与调用详情；不强行套用 DocumentGroundedAnswer 的文献 envelope。
- 验证：后端 95 项、前端病历 16 入口与答案组件、typecheck 通过。真实模型、DB 与浏览器验收由 Claude 按 RUN.md 执行。

# partial 标注后发布（选项 B）

目标：主系统增强资料问答和病历增强问答，在有效审核为 partial 时先修订一次；仍 partial 则保留正文，持久化问题并醒目标注。完成条件：离线发布/修订/回放/两类卡片测试通过；无效审核、整体无依据及越界继续不发布。

## 原始调用点（实施前行号）

- `backend/app/services/agent_controlled_excerpt_tool_service.py:4906`：answer_support=none 的 Host 状态通知例外。保留原函数，避免把无依据正文放行。
- `backend/app/services/agent_controlled_excerpt_tool_service.py:4931`：决定审核拒绝是否可修订。新判定非 verified 均应先走已有一次修订通道；修订后的有效 partial 交给发布器。
- `backend/app/services/document_source_limited_explanation_service.py:1498`：发布构造门禁。改用三态；只放行 verified/published_with_notice，仍完整执行来源、哈希、引用及 Host 校验。
- `backend/app/services/document_source_limited_explanation_service.py:1786`：发布回放校验。校验三态、问题列表及正文标注与审核一致，不能仅放宽生成端。
- `backend/app/services/patient_record_sourceqa_enhanced.py:195`：病历审核结果。verified 直接发布；partial 进入一次修订，重审 partial 标注发布；其他拒绝路径维持原状。
- 原函数定义 `backend/app/services/document_source_limited_explanation_service.py:1432` 保持语义及全部旧测试：它已允许 answer_support=partial 且全部段落 supported，不能把它等同于本次的新 verified。

## 判定与边界

审核结构、candidate/evidence hash、引用绑定先校验，异常不进入 partial。新三态只扩展独立语义审核；旧结构化 coverage 协议不扩展。

1. verified：原可发布，且无 support_assessment/answer_support/task_completeness partial；既有纯 Host 无结果通知保持原行为。
2. published_with_notice：source_integrity=host_revalidated，适用边界 within_source_scope/not_applicable；support_assessment complete/partial、task_completeness complete/partial、answer_support 缺省或 direct/partial；至少有 supported 段落，且上述三项至少一个 partial。unsupported/conflict/unknown 段落保留且就近标注。
3. withheld：整体 unsupported/conflict/unknown、answer_support none/unknown（纯 Host 通知例外）、task_completeness not_answered/unknown、越界、整体无 supported 内容，以及全部协议错误。

问题结构包含段落 ID、判定、原因、缺失依据。优先保留经过定位校验的 reviewer diagnostics；旧审核只给枚举时明确“审核未说明具体缺失依据”，不编造解释。正文标注不改写冻结候选。publication/receipt 同时存 publication_outcome、publication_issues，历史从持久化对象还原。

病历全文按空行分段，使用原文精确子串，不继承前段引用，不裁剪、删除或重写正文；每段独立提交审核。无空行的回答仍是一个段落。

Now：发布门禁、一次修订、两类卡片、持久化回放、离线回归。Later：Claude 真实环境验证。Not needed：检索、模型策略、技能、数据库结构、服务启停、大规模评测。

## 原始证据限制

`tasks/patient-record-platform/evidence/p2-sourceqa-enhanced/RESULTS.md:44` 的 6 次是所有未发布运行，包含审核格式无效和 answerability 格式无效；不能把 6 次全部算成 partial。此次不会将这些协议错误放行，也不重新读取金标或调用真实模型。

## 实施后调用点与兼容性

| 当前位置 | 新行为 |
|---|---|
| `backend/app/services/document_source_limited_explanation_service.py:1432` | 原函数不变；旧测试及旧发布对象回放仍保留原语义。 |
| `backend/app/services/document_source_limited_explanation_service.py:1452` | 新三态函数，仅接收已经校验的审核。旧 coverage 协议不扩展 partial。 |
| `backend/app/services/agent_controlled_excerpt_tool_service.py:4913` | answer_support=none 的 Host 固定状态通知仍由原函数判断；不允许用 partial 发布无依据正文。 |
| `backend/app/services/agent_controlled_excerpt_tool_service.py:4922` | 首轮 partial 进入已有一次修订；重审 partial 可继续到构造发布。 |
| `backend/app/services/agent_controlled_excerpt_tool_service.py:4944` | 非 verified 可触发已有修订；格式/引用错误仍由原校验及独立错误路径处理。 |
| `backend/app/services/document_source_limited_explanation_service.py:1555` | 发布门禁改用新三态；正文、来源、哈希、Host source-choice 检查继续执行。 |
| `backend/app/services/document_source_limited_explanation_service.py:1855` | 新对象按三态回放；旧对象保留旧门禁。 |
| `backend/app/services/document_source_limited_explanation_service.py:1902` | 重算问题列表，核对 outcome 和含警示的正文；移除标注不能通过回放校验。 |
| `backend/app/services/patient_record_sourceqa_enhanced.py:233` | 首轮只有 verified 直接发布，partial 必须先修订。 |
| `backend/app/services/patient_record_sourceqa_enhanced.py:256` | 修订后的有效 partial 原文保留、带问题发布；无效重审不得回退首轮候选。 |
| `backend/app/services/patient_record_sourceqa_enhanced.py:271` | 结果回执记录 outcome、问题列表、逐段原文。 |

新结果外层及工具回执也保存 outcome/issues：`backend/app/services/agent_controlled_excerpt_tool_service.py:2642`；提交前外层一致性检查：`backend/app/services/document_source_quote_publication_service.py:1441`。没有放宽整体 unsupported/conflict、unknown 或越界。

当前 decision/json 协议通过 `backend/app/services/document_source_limited_explanation_service.py:671` 派生整体判定：任意 conflict 会派生整体 conflict，因此仍不发布；显式审核整体为 partial 且某段 conflict 的协议，按 partial 规则保留该段并标注。不会把一个已经判为整体 conflict 的结果重命名为 partial。

## 展示与持久化

- Chat 独立答案卡片：`frontend/src/components/chat/DocumentGroundedAnswer.tsx:715`；普通 chat 内组合资料答案：同文件 `:421`。均渲染醒目区块及每个争议段落旁的标注；复制/流式 fallback 的 body_markdown 也包含标注。
- 病历答案卡片：`frontend/src/components/chat/PatientRecordAnswer.tsx:44`；逐段原文切片拼接等于原正文，包括前后空白，不继承前段引用。原正文保持不变，标注单独存储。
- 主系统历史类型守卫：`frontend/src/lib/document-grounded-chat.ts:530`，保留新字段并拒绝无问题列表的 partial 对象；旧历史对象不回填或改写。
- 病历沿用 `backend/app/services/patient_record_qa_store.py:131` 写 state_json 和 chat_messages.tool_result_json，`backend/app/services/patient_record_chat.py:146` 原样读回。取消/超时等未实际发布时在 `backend/app/services/patient_record_sourceqa_service.py:139` 归为 withheld，避免已审核但未提交的内容误记为发布。
- 支持段落仍只将审核绑定的引用作为 support 链接。partial 保留全部候选来源供查看，但不把争议段落的诊断引用当作已验证支持。
- 病历审核可返回带 segment_id 的 reason/missing_evidence；校验定位与内容后保存，修订输入也包含这些问题。主系统沿用现有 diagnostics；旧协议缺少具体解释时明确说明“审核未说明具体缺失依据”，不编造。

## 测试断言调整

原有“partial 拒绝”及“answer_support partial 首轮直接发布”的断言随新规则更新，其余拒绝条件保留。另修正 `test_document_grounded_chat_service.py` 一个旧源码字符串断言：当前 GET 已向普通 chat 的组合资料答案传递 document_feedback_user_id，不再限于单文档 session；未为此改变生产代码。

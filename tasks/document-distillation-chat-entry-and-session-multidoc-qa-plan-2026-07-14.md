# 蒸馏问答入口分离与会话级多文档问答计划

**日期：** 2026-07-14
**状态：** ready for review
**交付方式：** 一个分支、一个开发周期、一次性完成
**主线：** 已审核蒸馏知识 -> 正确入口 -> 单文档验收 / 多文档资料问答 -> 分来源证据

## 0. 目标与决策

本轮只解决两个相邻且必须一起处理的问题：

1. 普通 Chat 不应展示蒸馏验收入口，也不应让普通成员误入审核流程。
2. 普通成员可以临时选择若干篇已审核文档，在一个固定资料范围内统一问答，并看到按文档区分的结论与原文证据。

采用以下产品分工：

- **单文档蒸馏验收**：从管理端“文档蒸馏”工作台进入，只供管理员使用；保留遗漏、引用错误和逐回答反馈能力。
- **临时多文档资料问答**：从普通 Chat 输入区附近主动选择资料后创建新会话；这是知识消费，不是蒸馏审核。
- **长期稳定的多文档知识范围**：继续使用现有 Skill 文档绑定，不在本轮重复建设。

临时文档集合直接保存在现有 `chat_sessions.document_context_json` 中，并随会话持久化。本轮不增加集合表、集合管理页、命名、分享或复用能力。

## 1. 已核实的现状与根因

### 1.1 入口混淆

当前普通 Chat 会话页会：

- 对每个非文档会话加载 current 蒸馏文档；
- 在页面顶部常驻显示 `问已审核文档 / 选择文档`；
- 允许 `member` 创建 `context_type="distilled_document_validation"` 的会话。

这把“医生使用已审核知识”和“审核人员验证蒸馏结果”混成了一个入口。入口位置问题不是简单的样式问题，而是用户任务、权限语义和会话语义不一致。

### 1.2 可复用基础

现有代码已经提供本轮所需的基础：

- `chat_sessions.document_context_json` 可保存固定的文档问答上下文；
- 单文档上下文已经固定 `document_id/version_id/collection_id/run_id`；
- `build_approved_source_grounding_candidates(...)` 已实现 approved、support-only、non-stale、evidence-complete 消费门；
- `document_grounded_answer` 已结构化持久化，并有结论、原文证据、完整原文和逐消息反馈 UI；
- 文档版本生命周期已经支持 current、superseded、archive 和会话版本校验；
- Phase C 已提供长期多文档场景的 Skill KB 发布与绑定路径。

因此本轮不需要新检索引擎、数据库表或页面，只需纠正入口，并把单文档 approved 检索安全地扩展为会话级多文档循环。

## 2. 产品契约

### 2.1 普通 Chat

- 删除普通会话顶部的 `问已审核文档 / 选择文档` 常驻栏。
- 普通 Chat 不显示“蒸馏验证”“可能蒸馏遗漏”“修复案例”等审核语义。
- 仅在无 pinned Skill、无文档上下文的普通会话输入区附近提供一个紧凑的 `选择资料` 动作。
- 点击该动作才打开资料选择器；不使用大按钮、顶部工具条或新的页面。
- Skill Chat、单文档验收会话、临时资料问答会话和其他固定上下文会话不显示该入口。

`选择资料` 是普通知识消费入口，不是蒸馏审核入口。普通成员看到它不等于拥有蒸馏审核权。

### 2.2 单文档蒸馏验收

- 在现有 `/document-distillation` 的 current 文档版本操作区增加一个紧凑的 `在 Chat 中验收` 动作。
- 该动作仅管理员可见，调用管理员权限的单文档验收会话接口。
- 创建后仍复用 `/chat/{session_id}`，不新建 Chat 页面。
- 会话顶部只显示固定文档名称、版本、检索限制和 `返回蒸馏工作台`；不再提供文档下拉框。
- 保留现有单文档 raw-gap 定位、逐回答点赞/点踩、问题类型和 remediation 流程。
- 任何普通成员都不能通过普通 Chat 入口创建蒸馏验收会话。

### 2.3 临时多文档资料问答

- 普通成员可在资料选择器中选择 1 至 5 篇 current 蒸馏文档。
- 点击 `用这些资料开始问答` 后新建独立会话；不把当前普通会话原地改造成资料会话。
- 客户端只提交 `document_ids`，不能提交或覆盖 `version_id`、`collection_id`、`run_id` 或审核状态。
- 服务端解析并固定每篇文档的 current 版本与 collection，保存为不可变会话快照。
- 重开历史会话时，从 `document_context_json` 恢复相同资料集合与版本。
- 会话顶部显示已选资料数量、文档名称和“此会话固定使用创建时版本”。
- 本轮不提供会话内增删资料；需要改变集合时重新创建会话。

会话上下文使用独立类型：

```json
{
  "context_type": "distilled_document_set_qa",
  "documents": [
    {
      "document_id": "...",
      "document_title": "...",
      "version_id": "...",
      "version_number": 1,
      "collection_id": "...",
      "run_id": "...",
      "source_manifest_id": "...",
      "collection_content_hash": "..."
    }
  ]
}
```

服务端应对文档 ID 去重、稳定排序并限制数量。空集合、超过 5 篇、非 current、无 approved consumable knowledge 或绑定/hash 漂移均 fail closed。

### 2.4 访问边界

本轮有意不建设逐文档 ACL、集合分享和跨用户集合权限。

- 仍保留平台登录、`member` 角色和 Chat 会话所有者校验；这些基础安全门不能删除。
- `member` 可以列出 current 文档并创建临时资料问答会话。
- 只有 `admin` 可以创建单文档蒸馏验收会话、查看 raw-gap 和提交蒸馏 remediation 反馈。
- closeout 必须明确：逐文档访问控制和正式医院权限模型未被证明。

## 3. 多文档回答与证据契约

### 3.1 检索

对会话中每篇文档分别调用现有 approved source-grounding 检索：

- 每篇文档最多取 3 条；
- 全局最多返回 10 条；
- 文档组按会话快照顺序稳定输出；
- 组内保持现有检索顺序；
- 一篇文档的结果不能挤掉其他已命中文档的全部结果。

只允许正式消费门通过的知识进入回答：

- `review_status=approved`；
- `max_execution_class=support_only`；
- item 与 collection 均非 stale/archived；
- source refs 与 capsule 完整、approved、hash 可重算；
- `can_emit_hard_finding=false`。

临时多文档问答不搜索 raw structural blocks，不产生 `possible_distillation_gap`，也不把未审核原文作为定位提示。未审内容只属于管理员单文档验收流程。

### 3.2 回答结构

新增多文档结构化答案状态：

- `covered_by_approved_multi_document_knowledge`
- `not_found_in_selected_documents`

回答 payload 至少包含：

```json
{
  "answer_status": "covered_by_approved_multi_document_knowledge",
  "searched_document_count": 4,
  "matched_document_count": 2,
  "document_groups": [
    {
      "document_id": "...",
      "document_title": "...",
      "version_id": "...",
      "version_number": 1,
      "knowledge_citations": []
    }
  ],
  "comparison_status": "multiple_sources_not_automatically_reconciled",
  "can_emit_hard_finding": false
}
```

每条 citation 必须保留：

- document/version identity；
- item identity；
- claim text；
- page/paragraph/source chunk locator；
- verified quote text 与 quote hash；
- deterministic source key。

完整已审核 quote 直接从持久化 answer payload 展开；本轮不增加任意文档浏览 endpoint。

### 3.3 多来源差异与冲突安全

本轮不声称自动判断临床冲突，也不调用 LLM 将不同指南融合成单一结论。

- 一篇文档命中：显示该文档的结论与证据。
- 两篇及以上文档命中：始终按文档分组保留各自结论和证据，不自动覆盖、去条件或合并。
- 多来源命中时显示固定提示：

> 不同文档的适用人群、发布时间和建议条件可能不同。系统未自动合并或消除差异，请结合各来源原文判断。

- UI 可以标记 `多来源结果` 或 `可能存在来源差异`，但不得宣称 `已检测到冲突` 或给出自动裁决结论。
- 即使多个 claim 看起来相同，也保留各自来源，不通过文字相似度折叠证据。

这是有意的 fail-closed 设计：第一版保证冲突不会被静默揉平，而不是假装已有可靠的冲突分类器。

### 3.4 未命中

所有文档均无 approved 命中时：

- 只能说“在所选资料的已审核知识中未检索到足够依据”；
- 必须保留 `absence_proven=false`；
- 提示用户换一种说法或调整资料范围；
- 不得说“这些文档没有相关内容”；
- 不展示 raw locator、正式 citation 或虚构的来源差异。

## 4. 实现任务

### T0. 固化上下文与 API 契约

后端涉及：

- `backend/app/api/v1/document_distillation.py`
- `backend/app/services/document_distillation_lifecycle_service.py`
- `backend/app/api/v1/chat.py`

工作：

1. 将现有单文档 current chat endpoint 明确为管理员验收入口，并收紧到 `admin`。
2. 新增一个 `member` 临时资料问答会话 endpoint，只接受 `document_ids`。
3. 服务端解析 current 版本、collection、run 和 content hash，生成确定性、稳定排序的 `distilled_document_set_qa` 快照。
4. 增加多文档 pinned-context 校验；任一版本 superseded/archived、collection 漂移或 hash 不一致时，整次回答返回 409，不部分使用剩余文档。
5. 保持 session owner 校验，禁止客户端伪造版本或 collection。
6. 保持现有 `_document_context(...)` 只识别 `distilled_document_validation`；并列新增只识别 `distilled_document_set_qa` 的上下文 recognizer。不得通过放宽现有 recognizer 来复用分流，否则会把多文档问答接入单文档 raw-gap 和 remediation 门。

不新增数据库表或迁移。

### T1. 纠正单文档验收入口

前端涉及：

- `frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx`
- `frontend/src/components/document-distillation/DocumentVersionPanel.tsx`
- `frontend/src/lib/api.ts`

工作：

1. 删除普通 Chat 顶部常驻的 `问已审核文档 / 选择文档`。
2. 从 `/document-distillation` 的 current 版本面板创建验收会话并跳转现有 Chat 路由。
3. 验收会话顶部只显示固定文档/版本、限制说明和返回工作台入口。
4. 保留现有 document-grounded answer 证据 UI 和逐消息 remediation 反馈。
5. 非管理员无法看到或调用验收入口。

### T2. 增加会话级多文档 approved 问答

后端涉及：

- `backend/app/services/document_grounded_chat_service.py`
- `backend/app/api/v1/chat.py`

工作：

1. 新增 `build_multi_document_grounded_answer(...)`，只循环复用现有 approved candidate builder。
2. 不读取 `run_dir`、structural packet 或 raw block。
3. 为每个结果附加 document/version identity，并让 source key 同时绑定版本、item 与 source ref。
4. 生成稳定、按文档分组的结构化 payload 和兼容性 Markdown fallback。
5. 复用现有消息持久化和 streaming data part，新增明确的 multi-document answer 类型。
6. 多来源时只给出差异提示，不执行 LLM 综合、冲突裁决或 clinical recommendation 合并。
7. 新增独立的 multi-document turn handler。现有 `_handle_document_grounded_turn(...)` 继续只服务单文档验收；multi-document handler 不接受 `run_dir`，不调用 `search_run_structural_blocks(...)`，也不创建 remediation case。

### T3. 增加轻量资料选择和多来源展示

前端涉及：

- `frontend/src/components/chat/ChatInputArea.tsx`
- `frontend/src/components/chat/ChatView.tsx`
- `frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx`
- 一个聚焦的资料选择器组件
- 一个聚焦的多文档回答组件，或对现有 `DocumentGroundedAnswer` 的小范围扩展

工作：

1. 在普通、无 pinned Skill、无文档上下文的 Chat 输入区增加一个紧凑 `选择资料` 图标动作。
2. 使用对话框列出 current 文档，支持搜索、checkbox、已选数量与 1 至 5 篇限制。
3. 提交后创建新会话并跳转，不改变当前会话历史。
4. 资料会话顶部显示固定集合摘要；不提供审核状态、raw-gap 或 remediation 控件。
5. 多文档回答按来源显示文档标题、版本、结论和完整已审核原文；复用现有 evidence 展开交互。
6. 两个以上来源命中时显示清晰但克制的多来源差异提示。
7. 普通问答中不显示逐消息蒸馏问题类型；单文档验收中继续显示。

UI 保持紧凑：不新增页面、不放顶部大选择栏、不做按钮墙、不嵌套卡片。资料入口是次级动作，发送仍是输入区唯一主动作。

### T4. 模式隔离与兼容

把现有单一 `documentMode` 语义拆清，而不是让两个流程共用全部审核行为：

- `normal`：普通 Chat；
- `single_document_validation`：管理员验收，可看 raw-gap 和提交 remediation；
- `multi_document_qa`：普通资料消费，只看 approved evidence。

模式可以由上下文类型派生，不要求建设新的全局状态系统。

后端分流必须采用并列识别器和并列 handler：

- `_document_context(...)` 仍只认 `distilled_document_validation`；
- 新 recognizer 只认 `distilled_document_set_qa`；
- Chat dispatch 根据互斥的 context type 进入对应 handler；
- `document_feedback_user_id` 及 document-remediation API 只由单文档 validation recognizer 开启，多文档问答必须得到 `None`/禁用状态。

不得把 `_document_context(...)` 改成“任一文档上下文”通用识别器。这是本轮最重要的实现护栏之一。

必须保证：

- Skill Chat、默认 Agent、文件 Chat 与普通消息渲染路径不进入多文档 builder；
- pinned Skill 与资料问答上下文互斥；
- generic ArtifactPanel 不把多文档 answer 当普通 artifact 打开；
- 历史单文档 structured answer 与 Markdown fallback 继续可读；
- 新模式不改变 Skill KB 绑定和 Phase C 消费路径。

### T5. 测试与真实 UI 验收

#### 后端

- 普通成员不能创建单文档蒸馏验收会话；管理员可以。
- 临时资料 endpoint 只接受 1 至 5 个唯一 document IDs，拒绝客户端版本/collection 注入。
- 会话快照固定 current 版本并可从历史恢复。
- 任一固定版本 superseded/archived/hash drift 时整次问答 fail closed。
- 多文档检索只返回 approved consumable items；pending/rejected/stale/raw/bad-hash 全部排除。
- 两篇命中文档均保留自己的结论、版本、item、locator、quote 与 hash。
- 多来源 payload 有差异提示，但不宣称冲突已被检测或解决。
- 无命中保留 `absence_proven=false`。
- builder 不读取 raw artifacts、不调用 LLM、不写 DB、不写 rule/Skill/index。
- 单文档 recognizer 不识别 multi-document context；multi-document recognizer 不识别 validation context。
- multi-document dispatch 命中独立 handler，且不会调用单文档 handler、raw search 或 remediation service。
- 历史加载时 multi-document 会话不获得 `document_feedback_user_id`，显式调用 document-feedback API 返回 fail-closed 错误。
- 单文档验收、feedback/remediation、Phase C Skill 消费回归保持通过。

#### 前端

- 普通 Chat 不再出现 `问已审核文档 / 选择文档` 顶部栏。
- `/document-distillation` current 版本有且只有一个紧凑的 `在 Chat 中验收` 动作。
- `选择资料` 只出现在可创建普通资料问答的输入区；Skill/验收/资料会话不重复显示。
- 文档选择器限制 1 至 5 篇，提交后创建新会话。
- 重载资料会话后，所选文档和版本摘要保持不变。
- 多文档回答按文档分组，完整 quote 可查看，来源不会被视觉上合并。
- 多来源提示可见；单来源时不制造冲突警报。
- 多文档资料问答不显示蒸馏 remediation 问题类型；单文档验收继续显示。
- 普通 Chat、Skill Chat、默认 Agent、文件 Chat、历史单文档消息无行为回归。
- TypeScript、聚焦测试和 production build 通过。

#### 浏览器验收

- 桌面和移动宽度检查普通 Chat、单文档验收、多文档资料问答三种模式。
- 检查长中文文档名、5 篇选择、证据全文展开、来源分组、差异提示和输入区不重叠。
- 使用事务回滚或测试数据库中的两篇 source-safe fixture 文档证明 mechanics；不因本地只有一篇真实 current 临床文档而伪造第二份真实临床验收。

## 5. 明确不做

- 不做命名文档集合、集合管理页、收藏、分享或跨会话复用。
- 不做逐文档 ACL、组织权限或正式医院访问模型。
- 不做自动版本迁移；版本变化后重新创建会话。
- 不做 LLM 跨文档总结、自动冲突分类或临床冲突裁决。
- 不做语义检索、embedding、向量库、GraphRAG 或新检索框架。
- 不改蒸馏、人工审核、repair、Skill KB 发布或 Skill 绑定逻辑。
- 不让 raw block、未审知识或 possible-gap 内容进入普通多文档问答。
- 不新增页面、数据库表、知识模型或文档浏览器。
- 不在本轮进行检索精准度评测或 blind holdout；需要做准确率评测时必须先取得用户明确批准。

## 6. Hard Stops

出现以下任一情况即停止并判未完成：

- 普通 Chat 仍显示蒸馏验收入口或 remediation 审核语义；
- 普通成员可创建 `distilled_document_validation` 会话；
- 客户端可指定或覆盖 version/collection/run；
- 多文档问答消费 raw、pending、rejected、stale 或 evidence-incomplete 内容；
- 不同文档的结论被合并后失去各自来源、版本或引用；
- UI 声称系统已检测、解决或仲裁临床冲突；
- superseded/archived 文档仍可继续回答；
- 无命中被描述成“文档没有”；
- 多文档资料会话触发蒸馏 remediation 或自动修改知识；
- 通过放宽 `_document_context(...)` 让 multi-document context 进入单文档 handler、raw-gap 或 feedback 门；
- 引入新表、新页面、新检索引擎、embedding 或权限平台；
- 普通 Chat、Skill Chat、默认 Agent或文件 Chat 回归。

## 7. 一次性开发边界与 Exit

本计划适合一次性开发，因为它只包含：

- 删除一个错误的全局入口；
- 在现有工作台增加一个正确的验收入口；
- 增加一个只接受 document IDs 的会话创建 endpoint；
- 增加一个多文档 approved 检索循环；
- 增加一个轻量资料选择器和一个按来源分组的展示；
- 不含 schema migration、检索研究、权限平台或新页面。

完成标准：

1. 普通 Chat 与蒸馏验收入口彻底分离。
2. 管理员能从工作台进入固定单文档验收会话。
3. 普通成员能选择 1 至 5 篇已审核文档并创建持久化的资料问答会话。
4. 回答只消费 approved evidence，并按文档/版本保留完整引用。
5. 多来源结果不被静默融合，始终显示来源差异提示。
6. 未命中、版本漂移、证据不完整均 fail closed。
7. 单文档验收反馈、Phase C Skill 消费和其他 Chat 模式无回归。
8. 聚焦后端/前端测试、TypeScript、production build 和桌面/移动浏览器验收通过。

本轮完成后，临时多文档问答的 mechanics 即可用于内部试用；它不证明跨文档临床综合质量、检索准确率或正式权限就绪。

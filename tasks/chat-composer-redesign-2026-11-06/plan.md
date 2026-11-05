# 对话页输入区重设计（方案 A）实现方案

日期：2026-11-06。状态：待确认的实现方案，未实施、未提交。

本次工作的交付物只有本文件。代码依据取自当前工作区；行号均为本次核实时的行号。没有读取环境文件、密钥或令牌，没有 SSH，没有启动、停止服务或发起模型运行。数据库仅通过本机 PostgreSQL 的 `BEGIN READ ONLY` 查询技能元数据；没有查询患者内容。下文“已有”表示代码能力存在，不表示本轮已完成真实运行或浏览器验收。

## 1. 目标、完成条件与非目标

### 1.1 一个目标

让用户在对话输入区完成“说任务 → 确认技能 → 按技能要求放材料 → 显式发送 → 查看原运行的进度与报告”。普通资料问答仍走原问答链；材料处理复用技能运行页的执行链。

完成条件：

1. 新任务页面、对话中输入区、菜单和四类状态符合已确认设计；选技能、添加材料均不覆盖用户文字。
2. 同一技能版本、同一材料版本、同一表单值，从对话与运行页生成相同的业务请求体并进入同一后端创建函数；对话只额外提供宿主校验的会话来源信息。
3. 一份病历走单份运行；多份病历走已有批量入口；表格仍须预览并确认列对应和分组；缺必填材料不能发送。
4. 运行与会话卡片原子关联；重复点击、响应丢失后的重试不重复创建运行；刷新只读取原 `run_id`。检查类卡片显示可核实的统计、前两条问题、完整报告和已有导出操作。
5. 沿用运行页的权限、版本冻结、防漏、引用核对和续跑语义。用户能从卡片进入完整报告验证这些事实。

已观察的因果链：聊天附件只有平铺文件 ID，选技能依赖文字前缀，病历选择器会切换会话类型；这些输入不能表达运行页的命名字段与病历资源。直接给 `run_skill` 加一个病历 ID 不能补齐字段校验、批量与报告持久化，因而本期不采用这条路径。

### 1.2 Now / Later / Not needed

| 分类 | 内容及边界 |
|---|---|
| Now | 设计①—④；⑤的推荐确认、材料清单、复用正式运行、持久进度/结果卡。覆盖运行页当前可运行的 `general` 技能、通用工作流、病历与表格准备分支。 |
| Later／本期不做 | 对技能结果继续追问：本期没有把正式报告及其证据绑定注入 Pi 对话的合同；卡片不设“继续问此结果”，不把报告正文送入普通聊天。 |
| Later／本期不做 | 给任意自然语言保证推荐 1–3 个技能：库存或权限可能没有匹配项；只能在有可用匹配时展示 1–3 张，没有时明确告知并提供技能菜单。 |
| Later／本期不做 | 对任意技能保证“问题数/需人工数/未查完数”和 Excel：生成文稿等技能没有检查台账，有些结果没有可用导出格式；显示“不适用/未提供统计”和真实产物下载，不生成虚假 0。 |
| Later／本期不做 | 任意病历技能都支持多份、或多份病历共用任意补充文件：已有批量必须有匹配的已发布 wrapper，且只接受限定的共享输入。不可运行时说明原因，允许改为单份。 |
| Later／本期不做 | `case_workspace`、专用固定技能聊天、编辑器在普通输入区内嵌运行：运行页本身有专用入口，普通 `/skill-runs` 当前拒绝非 general adapter；保持明确的“打开运行页”入口。 |
| Not needed | 新运行时、新队列、新推送服务、业务专用技能规则、猜文件内容或自动填多个文件槽、修改模型默认路由、批量重发模型请求、自动发布/安装/开启技能“对话自动选用”。 |
| Not needed | 重做完整报告、导出格式或证据校验器；本期卡片只是原报告的受权展示。 |

“全部功能可实现”的口径是：上述 Now 均有下述复用依据或明确新增设计；不把 Later 伪装成已有能力。技能业务内容、硬判范围、规则资产改造均为 N/A：本任务接产品入口，不创建或修改任何技能。

## 2. 现状核实表

路径缩写仅为压缩表格：`FE=frontend/src`，`BE=backend/app`。`文件:行号`均指代码，不以旧计划代替依据。

| 设计点 | 当前代码／数据依据 | 结论与本期动作 |
|---|---|---|
| ① 空页标题、图标、居中输入框 | `FE/components/chat/NewTaskComposer.tsx:362-415`：标题/大图标在居中区域，输入框在外部底部；`ChatWelcome.tsx:30-53` 是另一处空会话欢迎内容。 | **需新增布局**：把标题与同一个输入框放进居中容器；标题“今天要做什么？”，提示“例如：比较两份指南的建议；检查一份病历；整理上传文件的要点”。小屏允许滚动，展开材料清单后向上生长。同步去掉普通空会话的大图标；保留 pinned 专用欢迎说明。 |
| ① 三个可点入口 | `NewTaskComposer.tsx:449-475` 资料库选择；`ChatInputArea.tsx:199-212` 打开文件与文档选择；`PatientRecordPicker.tsx:32-38` 当前选病历立即绑定/新建会话。 | **已有选择能力，需新增事件接线**：“问资料”打开资料库选择并仅在输入为空时填例子；“处理一份病历”打开材料选择；“处理上传的文件”打开本机选择。病历材料选择不得调用旧 `choose()` 的绑定/导航副作用。 |
| ① 新任务模型小字 | `NewTaskComposer.tsx:128-148,262-268` 已读取模型并随创建会话提交；`ChatInputArea.tsx:417-440` 当前在工具菜单选择模型。 | **已有 API，需调整 UI**：模型选择挪至框外右下小字；创建阶段禁用。业务技能模型仍由技能运行链决定，不把聊天模型强加给技能。 |
| ② 附件标签与状态 | `ChatInputArea.tsx:54-69,234-305` 有上传/解析/错误状态与移除；`ReferencedFileChips.tsx:7-18,33-66` 有 `is_searchable/storage_status`，图标为 emoji。 | **已有数据，需重排**：标签放进输入框边框内，统一 lucide；绿色可检索、黄色解析中、红色已丢失，均配文字。临时 PDF 只有快速文本时标“可读取”，不能伪称已建索引；`fast_text_unavailable` 保留真实原因。病历标签为新增草稿资源状态。 |
| ② 核验小开关 | `SourceQaModeControl.tsx:2-17`；`NewTaskComposer.tsx:237,412-413`；`ChatView.tsx:1055,2661-2663`；`BE/schemas/chat.py:43` 接受 `source_qa/enhanced`。 | **已有参数，需换组件**：工具栏“核验 标准｜加强”，严格映射 `source_qa/enhanced`；选技能/材料任务时显示“本次按技能要求处理材料”；功能未开放的账号不显示开关。不能误接 KB 的 `fast_answer/evidence_first`。 |
| ② 抽取结构化事实 | `ChatInputArea.tsx:214-220,308-316` 当前按钮依赖 `groundedExtractionSkill`，点击会改写文字。 | **需删除按钮并替换提示**：“需要结构化结果，可在‘技能’中选择合适技能。”不假定所有文件都有可用抽取技能；不自动运行。 |
| ③ 添加菜单、固定资料对话 | `ChatInputArea.tsx:342-398`；`FE/app/(reviewer)/chat/[sessionId]/page.tsx:233-238,338-346` 调 `createDocumentSetChatSession`；`DocumentSetPickerDialog.tsx:42-80,113-119` 限 1–5 份、受控分支 2–3 份；`FE/lib/api.ts:11025-11035`。 | **已有，需收纳和补空页调用**：“上传本机文件／从资料库选／选病历／分隔线／只在几份资料里问答”。最后一项明确新开固定资料对话，保持原选择上限、权限、错误和受控分支。 |
| ③ 技能菜单信息与选中行为 | `ChatInputArea.tsx:190-195,444-493` 显示版本、日期、内部编号并生成前缀；`NewTaskComposer.tsx:435-438`、`ChatView.tsx:2126-2132` 覆盖输入；`FE/lib/api.ts:686-737` 有名称、类别、版本、launch contract，但没有可靠的一句用途类型字段。 | **需新增公开用途投影、材料摘要和独立选中状态**。只显示名称、一句用途、类别、需要什么材料；用途取发布展示说明/运行配置 description；材料取同版本运行配置。缺说明明说“用途未填写”，不由前端猜。 |
| ③ 会话菜单 | `ChatView.tsx:2383-2431`：标题旁默认技能、执行记录菜单；`SkillContextBadge.tsx:54-74` 调现有默认技能 PATCH；`ChatInputArea.tsx:503-525` 输入区更多只负责清空；`BE/api/v1/chat.py:2008-2024` 已有模型锁定门禁。 | **已有能力，需收纳**：右上会话菜单统一放锁定模型信息、默认技能选择器、执行记录、清空上下文；默认技能选择器移为菜单触发的弹层，避免嵌套 dropdown。会话文件入口保留原能力。 |
| ④ 生成中停止 | `ChatInputArea.tsx:154,529-565` 按 submitted/streaming 显示停止；`ChatView.tsx:2707-2726` 调 `executeChatStop`；正式报告 `SkillRunDetailPage.tsx:175` 使用 `RunControls`。 | **已有，需区分对象**：普通生成停止原 chat run；材料任务停止卡片所属正式 run。停止本机 SSE 不等于任务已取消。 |
| ④ 固定资料范围标签 | `page.tsx:254-295` 有历史提示/顶部资料条；`ChatView.tsx:2750-2752` 输入框还有范围说明；`document_composable_chat_service.py:85-94` 固定来源校验。 | **已有范围，需换展示**：顶部资料条和重复输入说明合成输入框内“范围：xxx（固定版本）”标签；绑定范围不能用 × 暗中扩大检索范围，换范围仍新开会话。 |
| ④ 历史版本禁问 | `page.tsx:217-218,254,311-313`：算出 superseded 并显示警告，却只将 legacy 传为 readOnly；`ChatView.tsx:1479,1734-1761` 发送函数没有 readOnly 守卫；`BE/services/document_distillation_lifecycle_service.py:1178-1188`、`BE/api/v1/chat.py:3233-3254` 已校验版本。 | **需补真实门禁**：后端返回 composer policy，前端替换输入区并阻止点击/回车/首轮重放/重试；服务端继续拒绝失效版本。最新版本按钮复用 `createCurrentDocumentChatSession`（`api.ts:11019-11022`）。不是只加文案。 |
| ④ 新任务创建中整体禁用 | `NewTaskComposer.tsx:51,158-162,215-218,259-278` 有阶段和锁；但 `ChatInputArea.tsx:329-338` textarea 无 disabled，菜单只看 chat busy。 | **需新增 `disabled` 总开关**，覆盖文字、文件 input、移除、快捷入口、技能/核验/模型及弹层确认；保留已创建任务交接恢复按钮。 |
| ⑤-1 查技能与用户选择 | `BE/services/tool_runtime/orchestration_tools.py:19-26,1262-1307,1490-1580`；`FE/components/chat/capabilitySelection.ts:21-45,85-100`；`agentActivity.ts:34-65`；当前有两处渲染：`ChatView.tsx:3093-3139`、`AssistantTurnCard.tsx:399-448`。 | **已有发现、结构化候选和刷新恢复，需扩展为材料准备**：当前点击会 append 执行或开专用任务（`ChatView.tsx:1219-1241`），不能直接当新交互使用；两处共用新的推荐卡组件，点击“用这个”只选技能和展开清单。 |
| ⑤-1 自动选用开关 | `BE/services/default_agent_capability_service.py:186-224` 判断 opt-in；`orchestration_tools.py:1737-1753` 可在唯一且允许自动选择时执行；本机只读 SQL：已发布版本 22，`default_agent_auto_select_enabled=true` 为 **0**。 | **已核实本机库存，非跨机事实**。0 不是“永远不会自动执行”的保证；需本入口的宿主确认策略，见 §3.6。不得改全局开关或批量更改技能。 |
| ⑤-2 运行页材料真源 | `UnifiedSkillRunPage.tsx:34-60,211-225` 调 `getSkillRunConfigV2` 并渲染 `input_schema.fields`；`BE/services/skill_run_service.py:549-575` 工作流字段从编译图投影；返回合同在 `:502-516`。 | **已有配置，需抽出共享表单/校验**；launch contract 负责运行级约束，不是完整命名槽位列表，不能只靠它生成清单。 |
| ⑤-2 病历版本、多选 | `RecordPicker.tsx:14-23,89-114,156-164`；`UnifiedSkillRunPage.tsx:149-150,172-184`；`FE/lib/api.ts:11373-11377` 当前上限 300；`BE/schemas/skill_runs.py:84-97` 校验数量与重复就诊。 | **已有正式选择器，聊天需接入**。单份 encounter 技能的多选由正式批量包装器逐份运行；工作流的 `encounter` 和 `list<encounter>` 分别保持单份/列表语义。 |
| ⑤-2 文件命名槽位 | `UnifiedSkillRunPage.tsx:59-60,132-168,210,218`；`workflow-v2-run-form.ts:127-178` 有槽位上传/组装，但只接 `File[]`，带入已存 file ID 目前只支持一个。 | **需扩展共享文件选择类型**，统一本地上传与已有 ID；一个槽直接归入、多个槽逐文件下拉指定，单文件槽不允许静默截断多文件。 |
| ⑤-2 默认技能 | `SkillContextBadge.tsx:41-49`；`BE/api/v1/chat.py:1427-1449,4592-4609` 当前 default 可直接冻结并进入聊天技能执行；`BE/core/database_pg.py:8143` 已有 `chat_sessions.default_skill_id`。 | **已有偏好字段，需改新入口消费方式**：默认技能用于预选清单，不表示材料齐备或自动运行许可；不新增第二个默认技能字段。 |
| ⑤-3 普通 run_skill 与病历 QA 的边界 | `orchestration_tools.py:1072-1079,2010-2034` 传 input_text/runtime_file_ids，没有 general_input/encounter；`PatientRecordChat.tsx:75-103,135-148` 只有病历查询/读取操作；`PatientRecordPicker.tsx:35-36` 创建 patient_record 会话。 | **已确认缺口**。本期不扩展这两条链做技能处理；普通材料任务走 §3.3 的正式 API。独立 PatientRecordChat 保留只读病历问答定位。 |
| ⑤-3 正式创建、批量与表格 | `FE/lib/api.ts:9558-9564,11375-11377,11403`；`BE/api/v1/skill_runs.py:91-121,136-140,660-685`；`BE/services/batch_check_service.py:693-738`。 | **已有执行路径，需增加会话来源参数和原子挂接**。不能用多个普通聊天回合模拟批量。 |
| ⑤-3 结果、防漏、续跑、导出 | `RunResultRenderer.tsx:60-70,100-135` 按结果合同渲染；`BE/services/check_result_completion.py:206-247,381-403` 已区分运行成功和覆盖；`BE/api/v1/skill_runs.py:452-470` 续跑；`runResultActions.ts:30-37` 统一导出及批量回退。 | **已有，需新增小卡投影**；完整报告继续原页面，不复制校验/导出逻辑，不承诺所有运行均可续跑或导出。 |
| ⑤-3 会话持久化 | `BE/core/database_pg.py:3338-3400,4246-4293` 有 general_runs、chat_messages 和消息去重；`BE/services/chat_service.py:587-675` 支持锁序号和 `commit=False`；`chat_message_adapter.py:396-405,611-647` 会合并相邻同角色消息。 | **需新增关联表与专用消息投影**。只在 React state 放卡不能满足刷新；把卡伪装成普通 assistant 文本会污染上下文且可能被合并。 |

### 2.1 实时库存核实范围

已查询当前本机库的 `skills/skill_versions` 中状态、发布标记、执行协议、自动选用标记，以及 `input_schema_json.fields` 的 key/type；没有读取完整技能正文、连接配置或业务记录。本机存在 encounter+focus_scope 的单份技能、对应病历批量 wrapper、file+mapping 的表格 wrapper，以及文字输入技能。查询成功，不属于“沙箱连接未核实”。

可复核的只读计数 SQL：

```sql
BEGIN READ ONLY;
SELECT count(*) AS published_versions,
       count(*) FILTER (WHERE coalesce(sv.default_agent_auto_select_enabled, false)) AS auto_select_enabled
FROM skill_versions sv JOIN skills s ON s.skill_id = sv.skill_id
WHERE s.status = 'published' AND sv.is_published = 1;
COMMIT;
```

本轮未查中间机、未跑真实模型、未做浏览器验收；本机库存不证明指定普通账号有运行权限。运行时仍查 `can_run` 和批量 readiness。

## 3. 关键技术决策与具体新增内容

### 3.1 输入区用显式状态，不再解析文字前缀

**需新增** `FE/components/chat/composer-state.ts`，作为 NewTaskComposer 与 ChatView 的共同草稿模型：

```ts
type ComposerSkill = {
  skillId: string;
  versionId: string; // 来自 run-config 的 selected_version_id，必须是已发布版本
  source: 'menu' | 'recommendation' | 'session_default' | 'publish_handoff';
  selectionSourceTurnId?: string;
};
type MaterialFile = {
  fileId?: string;
  localFile?: File;
  name: string;
  sizeBytes?: number;
  status: 'uploading' | 'parsing' | 'readable' | 'searchable' | 'missing' | 'failed';
  source: 'upload' | 'library';
  slotKey?: string;
};
type RecordMaterial = {
  encounter_id: string; version_id: string; label: string;
  status: 'ready' | 'preparing' | 'unavailable'; reason?: string;
};
type ComposerDraft = {
  text: string;
  skill: ComposerSkill | null;
  values: Record<string, string | boolean>;
  files: MaterialFile[];
  pendingRecords: RecordMaterial[]; // 选技能之前的病历；不发送给 Pi
  recordsByField: Record<string, RecordMaterial[]>;
  dismissSessionDefault: boolean;
};
```

选技能只更新 skill/config，不调用 `setInput(prompt)`。切换技能保留原文字和已选资源，清空旧槽位映射，重新做类型匹配；不将一个技能的字段值按同名字段自动复制到另一技能。取消技能保留文字和文件；病历回到 pendingRecords，提供“推荐技能／打开病历问答”，不能把资源对象偷偷塞进普通聊天。病历状态用已有版本状态、`patientRecordRunReady`（`run-preselection.ts:33-37`）核实，标签写“可处理／准备中／不可用”，不把病历假标成已加入检索索引。

未选技能的材料任务发送仅是推荐请求：材料草稿保留到用户选技能/取消，不能套用旧发送成功即清空全部附件的逻辑；病历 ID/正文不进入 Pi，最多发送“已选病历”这一类型提示。没有文字时先在输入区展示可编辑提示“请推荐能处理所选病历的技能”，发送该可见提示。选定技能且材料完整后允许空文字发送；新任务标题取技能名称，skill_run_request 的空原文仍如实保存，展示层补“使用此技能处理所选材料”的操作说明，不能因旧 canSubmit 要求 input/file 而挡住只有病历的运行。

`ChatInputArea` 新增 `disabled`、`verificationControl`、`materialChecklist`、`scopeTags` 等展示插槽，并将 `onSkillSelect(prompt,id)` 改为 `onSkillSelect(skillId)`。不把配置加载与业务请求逻辑放进基础输入组件。

默认技能关系：

- `default_skill_id` 继续只存会话偏好；选择本次技能优先于默认。进入空草稿时，默认技能加载 run-config 并展开同一清单，版本以这次配置解析结果固定，不能随技能发布自动替换正在填写的表单。
- “取消技能”仅令当前草稿 `dismissSessionDefault=true`，不是 PATCH 清除会话默认；永久清除通过会话菜单完成。下次新草稿可以再次预选默认技能。
- 新输入区普通消息携带 §3.6 的 `composer_skill_mode='prepare'`。Host 在该模式下不把 default 直接变成 run_skill 调用，因此取消当前技能不会被后台默认技能重新接管。
- 不可用默认技能显示原因和“移除本次选择／清除会话默认”；不静默切换其他技能。viewer 仍不能借默认技能获得 member 的运行权。

### 3.2 材料清单：与运行页共享字段、校验和准备函数

**取数**：用 `getSkillRunConfigV2(skillId, versionId?)` → `GET /api/v1/skills/{skillId}/run-config-v2?version_id=...`，读取 **该次运行配置** 的 `input_schema.fields`、`launch_contract`、`workflow_format`、`table_review_profile/table_batch_entry`、`can_run`。调用实现见 `FE/lib/api.ts:9507-9513`、后端端点 `BE/api/v1/skill_run.py:52-68`、服务 `BE/services/skill_run_service.py:353-367,438-516`。不能从技能名称或菜单摘要反推输入。

| 直接复用 | 需要抽取／扩展及调用方 |
|---|---|
| `GeneralInputFields.tsx:11-26,34-57` 的 `RunValueInput/RunInputSections/GeneralInputFields` | 从 `UnifiedSkillRunPage.tsx:48-112,211-235` 抽出 `SkillRunMaterialForm.tsx`；运行页保留页面壳，聊天包一层“材料清单”。保留 `decision_input/ui_section`、字段说明和可选费用语义。 |
| `RecordPicker/RecordSelectionSummary`（`RecordPicker.tsx:21-23,156-164`） | 已选技能时直接复用，保留多选、筛选和上限。未选技能的“选病历”新增**无绑定副作用的选择模式**，复用 PatientRecordPicker 的列表/版本读取（`:15-29`），签名增加 `mode?: 'bind_chat' \| 'select_material'`、`onSelect?: (resources: BatchResource[]) => void`，回传草稿，不调用 `bindPatientRecord/newPatientRecordChat`。一份病历快捷入口默认单选；选技能后调用 `run-preselection.ts:18-41` 的 `hydrateRunPreselection` 核实已选固定版本并补齐 SelectedRecord，不能换成最新版本。随后可用正式 RecordPicker 扩为批量。 |
| `workflow-v2-run-form.ts:31-57,92-118,127-178` | 扩展文件参数到 `MaterialFile[]`，消除现有仅一个 carriedFileId 的特殊分支；每个 key 独立组装。工作流 start-input 的标量、encounter、list<encounter> 维持原类型。 |
| `SupplementaryFilesControl`（运行页 `:24,170,183,225`） | 单份病历沿用病人材料/参考资料角色及关联确认，不把普通附件当补充资料自动塞入。没有命名文件项时，只有用户显式选择“作为补充资料”才进入此控件；多份时禁用并解释限制。 |
| `TableReviewPrepare`（运行页 `:204-207`） | 内嵌到材料清单，保留 inspect → mapping → preview → material_hash 确认；复用 preselectedFileId 接已上传文件，不能略过准备直接 start。 |
| `prepareRecordInputs`（`FE/lib/patient-record-refresh.ts:3-18`）及 `RecordRefreshNotice` | 从 submit 抽为共享提交前步骤；出现 updated 时停止提交、保留草稿，要求重新核对版本；failed 时沿用正式页的“使用原读取版本”提示，不假称已更新。 |

**需新增** `FE/components/skill-run/skill-run-launch.ts`，两个入口共同调用：

```ts
type MaterialValidation = { missing: string[]; errors: string[]; ready: boolean };
type PreparedLaunch =
  | { kind: 'general'; payload: SkillRunCreatePayload }
  | { kind: 'record_batch'; payload: BatchCheckCreatePayload }
  | { kind: 'table'; payload: TableReviewStartPayload };
validateSkillMaterials(config: SkillRunConfigV2, draft: SkillMaterialDraft): MaterialValidation;
prepareSkillLaunch(config: SkillRunConfigV2, draft: SkillMaterialDraft): Promise<PreparedLaunch>;
launchPreparedSkillRun(launch: PreparedLaunch, chatOrigin?: ChatRunOrigin): Promise<{run_id: string}>;
```

`SkillMaterialDraft` 的定义集中在该模块，包含 values、按 key 的文件与固定版本病历、preparedTable、supplementary。`BatchCheckCreatePayload/TableReviewStartPayload` 从当前 `api.ts` 内联签名抽成导出类型；这些类型、函数均是**需新增**，不是声称现已存在。

校验规则具体化：

1. 病历只按输入类型匹配。非工作流仅一个 encounter 项可接多份，随后走批量 wrapper；原生工作流单 encounter 只接一份，list<encounter> 保持列表。若存在多个病历项，用户必须在对应项内选择，不能猜用途。
2. 只有一个文件槽时文件自动归入；多个文件槽时每个标签显示“用于：下拉”。`file` 槽第二个文件应报错，不能沿用 `workflowV2UploadPlan` 的 `slice(0,1)` 静默丢弃；`list<file>` 可多个。无命名槽但合同 accepts/requires_upload 的，显示合同定义的“输入文件”项。
3. 只按文件扩展名、大小、数量和显式槽位匹配；不根据文件名/内容判定哪个是病历、指南或药品。将 PDF 作为原始文件交给文件型技能，不等于自动导入病历中心。
4. 必填、枚举、数字有效性、文件限制、病历就绪、上传中/丢失、表格未确认、批量 readiness 一并参与 `ready`。框下显示“还缺：病历、参考文件……”或具体错误；按钮禁用与提交函数使用同一个验证结果。
5. 已有文件 ID 必须查真实元数据并通过 `_resolve_runtime_files`（`BE/services/general_task_service.py:1413-1513`），再用版本合同校验（`:323-341`）；这两步分别证明权限/物理文件和类型限制，不能相互替代。把所有命名文件 ID 汇总去重进 input_files，同时在 general_input 保持 key→ID/ID[]，不得漏传或重复消费。
6. 已存文件元数据不足以校验大小/状态时，复用 **已有** `getLibraryFile(fileId)` → `GET /api/v1/library/files/{file_id}`（`FE/lib/api.ts:8475-8484`、`BE/api/v1/library.py:1615-1628`）。它校验可见性并刷新 storage 状态；大小、状态投影在 `BE/services/library_file_service.py:613,628`。两个入口共用读取结果和前端合同校验，元数据失败就禁发并允许重试；真正创建仍由后端文件/合同 owner 复验。不新增材料验证 API，不调用模型。
7. 本地技能材料上传继续 `uploadCaseFiles` → `/library/files/upload`（`api.ts:2906-2913`）；普通聊天附件保持原上传/解析路径。用户先传聊天文件再选技能时复用 ID 并复验，不重复上传、不依赖临时附件的“已解析”布尔值来证明技能运行可用。
8. 一句自然语言不自动填进任意命名字段。无 schema 使用 input_text；有唯一文字项可提供显式“将输入文字用于此项”，多个文字项由用户填；关注范围同理。没有文字项时，输入区标“任务备注”，只记录在会话卡请求，不当作技能规则。这样不丢用户文字，也不偷偷改变正式页的输入语义。

当前运行页多数必填检查在点击 submit 后才抛错（`UnifiedSkillRunPage.tsx:123-171,231`）；B 批必须让**两个入口**都用抽出的校验结果，不能复制一套更严格的聊天规则后宣称同一套。

### 3.3 ⑤-3 的实际启动分支与请求体

正式页现有顺序是 table → flow/一般输入 → 预刷新 → 单份/病历批量（`UnifiedSkillRunPage.tsx:113-187`）。抽取时保持该顺序：

| 分支 | 实际前端 API → 后端端点／函数 | 请求体与保留行为 |
|---|---|---|
| 普通 general、文件、单份 encounter、原生工作流 | `createUnifiedSkillRun`（`api.ts:9558-9564`）→ `POST /api/v1/skill-runs`（`BE/api/v1/skill_runs.py:91-121`）→ `create_skill_run`（`skill_run_router_service.py:554-569`）→ `_create_general_skill_run/create_general_task`（`:291-355`）。 | `{skill_id,skill_version_id,general_input?,input_text?,input_files?,supplementary_files?,runtime_options:{safe_mode:false,options:{}}}`。病历槽为 `{encounter_id,version_id}`，工作流列表槽为该对象数组；命名文件槽为 ID/ID[]。版本明确 pin，不降为最新。 |
| 非工作流 encounter 技能选多份 | `createBatchCheck`（`api.ts:11375-11377`）→ `POST /api/v1/skill-runs/batch-check`（`skill_runs.py:136-140`）→ `batch_check_service.create_batch`（`:722-738`）。 | `{skill_id:子技能,skill_version_id:子版本,encounters:[{encounter_id,version_id}],focus,general_input:仅decision_input}`，trial=false。服务器选匹配的已发布 wrapper，原子冻结各 child 和台账（`:100-194`）；没有 wrapper 就不能承诺批量。先用 readiness API 查可用性，不在此创建/发布 wrapper。 |
| 表格准备分支 | `startTableReview`（`api.ts:11403`）→ `POST /api/v1/skill-runs/table-review/start`（`skill_runs.py:660-685`）→ 同一个 `create_skill_run`。 | `{skill_id,skill_version_id,file_id,mapping,material_hash}`。若 config.table_batch_entry 指向另一个已发布能力，按正式页使用该目标 ID/版本。后端重新 preview，比对 material_hash，随后组装 `general_input={file,mapping:JSON字符串}`、`input_files=[file_id]`、`options.table_material_hash`。 |

后端请求模型依据：`BE/schemas/skill_runs.py:56-97`；表格签名在 `BE/api/v1/skill_runs.py:606-619`。不能以 `run_skill(input_text,files)` 替代上面任一分支。

**推荐方案：扩展这三个现有启动 API，以同事务附加会话卡片，不新增聊天执行器。**

**备选一：**新增 `/chat/sessions/{id}/skill-runs` 聚合启动端点，内部仍调三条相同服务。可以实现，但会多一处维护分支、表格 preview 与错误映射；当前没有必要。以后若公开 API 需要统一入口再讨论。

**备选二：**前端先创建正式 run，再 POST 关联会话。改动较少，但在两个请求之间刷新/断网会出现“运行已花费、会话没有卡”及重试重复运行；不能满足本期刷新和防重验收，不采用。

**备选三：**扩展 Pi run_skill 支持整个运行表单和批量。这会同时改工具合同、Host 选择、同步 child 执行和结果发布，超出输入区所需最小范围，本期不做。

### 3.4 会话挂接、幂等与数据库迁移

**需新增请求类型**（`BE/schemas/skill_runs.py` 与 `FE/lib/api.ts`）：

```ts
type ChatRunOrigin = {
  session_id: string;
  client_request_id: string; // UUID，同一个“发送”及其重试保持不变
  user_text: string;        // 用户原文，允许为空但不得超过现有输入长度限制
  selection_source_turn_id?: string;
};
// SkillRunCreateRequest、BatchCheckCreateRequest、TableReviewStartRequest
// 均新增 chat_origin?: ChatRunOrigin，旧客户端省略时行为不变。
```

后端新增 `chat_skill_run_service.py`：

```python
validate_chat_origin(conn, origin, *, actor, requested_skill_id, requested_version_id) -> VerifiedChatRunOrigin
lock_and_replay_chat_launch(conn, verified, *, request_hash) -> dict | None
attach_run_messages(conn, verified, *, run_id, request_hash, launch_kind, requested_skill_id, requested_version_id) -> dict
project_chat_run_card(conn, run_id, *, current_user) -> dict
```

Verified 类型只能由宿主构造。验证会话归属、状态 open、普通 chat/pi_v1、非受控文档绑定/固定范围/病历 QA/knowledge_query/pinned_skill；验证 member、技能发布和实际运行权。推荐来源要校验 `selection_source_turn_id` 属于此会话且包含所选精确版本，不能接受客户端自报的推荐身份。手动菜单无该字段，照常按正式页权限校验。卡片关联不是授权凭证。

**需新增一张窄表**，在 `BE/core/database_pg.py` 同时加 SQLAlchemy Table 和幂等启动迁移；不只修改 create_all 的新库定义。DDL 的目标形态：

```sql
CREATE TABLE IF NOT EXISTS chat_skill_run_links (
  link_id varchar PRIMARY KEY,
  session_id varchar NOT NULL REFERENCES chat_sessions(session_id) ON DELETE CASCADE,
  client_request_id varchar NOT NULL,
  request_hash varchar(64) NOT NULL,
  run_id varchar NOT NULL REFERENCES general_runs(run_id) ON DELETE RESTRICT,
  user_message_id varchar NOT NULL REFERENCES chat_messages(message_id) ON DELETE CASCADE,
  card_message_id varchar NOT NULL REFERENCES chat_messages(message_id) ON DELETE CASCADE,
  requested_skill_id varchar NOT NULL REFERENCES skills(skill_id),
  requested_version_id varchar NOT NULL REFERENCES skill_versions(skill_version_id),
  launch_kind varchar NOT NULL CHECK (launch_kind IN ('general','record_batch','table')),
  created_by varchar NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(session_id,client_request_id),
  UNIQUE(run_id),
  UNIQUE(user_message_id),
  UNIQUE(card_message_id)
);
CREATE INDEX IF NOT EXISTS idx_chat_skill_run_links_session
  ON chat_skill_run_links(session_id,created_at,link_id);
```

requested ID/版本记录用户点的能力；run 的真实技能可能是病历/表格 wrapper，两者不能混写。物理 run 不随会话清空级联删除；表里也不复制整份病历、报告或进度快照。

原子创建的具体调用点：

1. 三个 API 收 `chat_origin`，把验证后的宿主对象以显式参数传给原创建服务；不能塞进可自由覆盖的 `runtime_options.options`。`create_batch` 选 wrapper 后仍保留 requested 子技能身份；表格 start 校验完成后将来源传入同一 create_skill_run。
2. `_create_general_task_internal` 当前在 INSERT/freeze 后先 commit，再 `_EXECUTOR.submit`（`general_task_service.py:1252-1320`）。在这个**首次持久化提交前**增加共享挂接步骤：完成原有材料准备后锁会话行，查询 link 幂等记录，才进入 INSERT/freeze。相同 request_id/hash 返回原 run，不 INSERT、不 enqueue；相同 ID 不同 hash 返回 409。
3. 将上述持久化区段抽为一个函数，锁/幂等检查在 `freeze_run` 进入前，避免 replay 返回时触发一个未创建 run 的 bind。INSERT、现有病历 binding/批量 freeze、两条 chat 消息和 link 在同一事务。复用 `append_message(commit=False)` 的 seq/计数逻辑（`chat_service.py:587-675`）。本区段禁止内部提前 commit；校验失败全部 rollback。已有 queued 事件与后台提交继续原方式。
4. `request_hash` 使用规范化后的业务请求、请求目标、user_text、会话身份计算；不含当前状态或客户端展示文案。网络重试持有原 ID；修改材料后是新发送、新 ID。幂等 replay 仍先验当前权限，再返回 run 引用。
5. 写入 user `message_type='skill_run_request'`，content 为原始文字；assistant `message_type='skill_run_card'`，content 为安全固定文案，`artifact_json` 只含 `{schema:'chat_skill_run_card/v1',run_id,link_id}`。不写假的 tool_call、工具回执、证据或 CompletionReceipt。
6. 不添加新的 runtime_origin/run_purpose：正式 run 仍为 production_review/internal；正式视图按该 purpose 收录（`BE/core/database_pg.py:8300-8304`），如此沿用运行记录、恢复、权限和导出。会话执行记录的 `_fetch_runs_for_session`（`BE/api/v1/chat.py:5019-5034`）新增精确 JOIN link 分支，与原聊天运行按 run_id 合并去重；不为新卡把自由 options 当关联真源，也不依赖模糊 LIKE。停止始终走正式 run API。

迁移不改现有行、不回填历史 run，不删除用户数据。幂等、失败回滚和断线测试是 C 的合并门槛。不是实现后再补的加固。

**新任务首轮**：普通问答继续现有 `first-turn.ts` 交接（`:15-29,64-68`）。选技能发送时先校验并准备材料 → 创建普通会话 → 直接调用共享 launch，携带该会话 ID，成功后导航并从持久消息恢复卡；不再把这一发送写成普通 PendingFirstTurn 请求给 Pi。创建成功但启动未接受时，保留会话 ID、业务请求与 client_request_id，重试只重试原 launch，不再新建会话；临时保存在单独的 skill-launch pending 键，成功即删除。恢复 POST 仍需用户已发出的同一请求和服务器幂等判断，刷新完成页只 GET。浏览器存储不可用时在当前页保留草稿并显示恢复错误，不清空输入。

### 3.5 结果卡、刷新、导出与权限

**需新增** `ChatSkillRunCard.tsx`、后端只读摘要投影及消息类型：

```ts
type ChatSkillRunCard = {
  schema: 'chat_skill_run_card/v1';
  link_id: string; run_id: string;
  title: string; status: string;
  result_kind: 'check' | 'document' | 'other';
  counts: {
    issues: number | null; manual: number | null; unfinished: number | null;
    unit: 'item' | 'record' | 'object'; coverage_known: boolean;
  } | null;
  issues_preview: {title: string; report_href: string}[]; // 最多两条
  progress_label: string;
  report_href: string;
  can_export: boolean; can_cancel: boolean; can_continue: boolean;
};
```

- `GET /chat/sessions/{id}` 的 `build_session_ui_messages` 新增受权 link lookup，`core_to_ui_messages` 为两种消息类型建立合并边界，卡片投影为 ApiChatMessage 的可选 `skillRunCard`；`toInitialMessages` 已用对象展开保留字段（`api.ts:7713-7719`），只需扩展类型并补恢复测试，不另写转换器。卡片在 MessageItem 入口直接渲染，不经 Markdown、AssistantTurnCard 的证据答案合并或普通产物自动打开逻辑。
- **需新增** `GET /api/v1/chat/sessions/{session_id}/skill-runs/{run_id}/card` → 上述 DTO，轮询仅活动卡片，终态停止；返回 private/no-store。先验会话归属与 link，再调用正式详情/summary 的权限入口，不直接读 output_object_json 展示。权限撤销则只显示“当前无权查看此运行”，不缓存问题文本，禁用导出/报告动作。
- 统计复用 `result_completion`、正式结果 presentation。单份 `check_items/v1` 的项数取核验后条目的 completion_state/conclusion_code，未查完取明确 not_checked/host_missing 条目，不能把 `pending[]` 的长度当未查项数（其中含停止/覆盖说明，见 `check_result_completion.py:226-247`）。病历旧合同/表格旧合同遵循各自已有投影。
- 批量沿用 `batch_check_service.summary`（`:628-690`）和 `skill_result_view_service.batch_view`（`:569-592`）：明确标“份/对象”与“项”，同一行不混单位。无法给精确条目数时可显示“有问题 X 份／需人工 Y 份／未完成 Z 份”；覆盖未知单列“覆盖未确认”，不能并成“全查完”。前两条问题从已受权、已降级处理的报告条目按报告顺序取；不能从 LLM 原文重新抽取。
- 新增 `skill_run_card_presentation.py` 只适配已存在的报告种类、完成状态与问题预览，不改密封报告、不重新校验证据或调用模型。通用文本/文稿 counts=null，显示“此类任务不提供检查项统计”；没有问题结构时无预览。result_completion 为 coverage_unknown 时显示真实状态，不能以 status=success 推出零问题。
- 完整报告直接 `/skill-runs/{run_id}`。导出调用 `exportRunExcel(runId,batchResultKind(detail))`（`runResultActions.ts:5-8,30-37`）；结果产物复用 `RunArtifactDownload`（`RunResultRenderer.tsx:152-165`）。没有可导出结果显示原因，不新建格式转换服务。导出权限依然由原端点复验。
- 停止正式任务调用既有 `/skill-runs/{run_id}/cancel` 服务链（`skill_run_router_service.py:777-833`），不误调普通 chat stop；续跑通过完整报告原 `RunControls` 和 continue 分支。本期卡片可提供“去报告继续”，不建立新的续跑协议。后端重启的恢复能力沿用现状：批量 janitor（`general_task_service.py:721-772`）、冻结 child 重试（`encounter_skill_run_launch.py:112-141`）；不承诺所有单次 general job 自动无损恢复。

对现有系统的影响：

| 范围 | 必须处理的影响 |
|---|---|
| chat 消息与 Pi | 卡片/任务请求为宿主 UI 消息，不创建 Pi turn，不补写 Node 历史。`build_core_messages_for_llm`（`chat_message_adapter.py:720-756`）显式跳过两类消息；普通请求构造也不能把卡片 DTO 发成用户上下文。不让“本期不支持追问”变成暗中把旧报告喂给模型。用户仍可发新的无关普通问题，界面提示结果追问暂不支持。 |
| 推荐选择状态 | 点击推荐后仍保留原推荐消息，清单保存精确候选版本。正式 launch 不再次调用 `dispatchCapabilitySelection` 去运行一次 child；服务器以 selection_source_turn_id 验证来源。刷新后不会自动点选或自动补跑。 |
| 内容发布 | 不改 skill_version、launch_contract、已冻结依赖、发布门禁、自动选用标记或包格式。新 link/卡片属于本环境运行记录，不加入内容发布包。两机仍各自通过现有内容发布获得相同技能及 wrapper，不能假定运行 ID、会话 ID 或病历 ID 可跨机使用。 |
| 清空／删除 | 关联表的消息/会话 FK 随投影清理，general_runs 留在运行中心。新增正式运行不属于 Pi turn，现有 reset/delete 只清 Pi 与 chat 投影（`agent_session_lifecycle_service.py:457-488`），需在接受 reset/delete 时检查本会话活动 link：有活动正式任务则返回明确 409“请先停止本会话任务”；停止确认终态后可清空，不能遗留隐形后台任务。复用接受生命周期操作时已有会话行锁（`:56-67`），活动检查与设置 resetting/deleting 同事务；launch 在相同锁下重查 open，封住并发空窗。批量删除同样检查，不能绕开。无需为此另建生命周期服务。 |
| 模型 | 会话菜单显示普通对话模型及锁定状态；技能卡显示实际运行模型时从原审计读取。技能 API 不追加聊天 model_override；不改注册表/默认部署策略。 |
| 权限 | UI 显隐不能代替服务端。运行入口要求 member；病历、文件、技能安装/分发权限都复用正式 owner；chat_first 的既有病历限制保留。会话归属、运行读取、病历即时权限均须满足，不能因 admin 能读会话就自动展示患者报告。 |

### 3.6 推荐卡：保留发现，确认后准备，不能自动执行

1. 本输入区普通发送新增 `composer_skill_mode?: Literal['prepare']`（`BE/schemas/chat.py`、`FE/lib/api.ts`）。API 将它冻结进现有 Host dispatch/audit 上下文；只对此模式实施“发现可推荐，技能不可隐式执行”。缺省值维持其他入口合同，不修改数据库全局选用策略。该字段不是客户端授权，反而收紧执行。
2. 在此模式下，`default_skill_id` 仅前端预选清单；Host 不走 `chat.py:4592-4609` 的默认直接执行，也不调用 `initial_selected_skill_call`（`agent_runtime_phase6_host_service.py:174-197`）替用户开跑。错误携带 `requested_skill_id` 的旧普通消息返回 `skill_materials_required` 与安全的配置入口，不偷跑。
3. 复用 list_skills 的完整可用候选发现、权限和版本复验。对处理任务由现有 Default Agent 使用 list_skills/request_skill_selection；普通事实问答仍遵从核验开关。病历/文件快捷入口在未选技能时记录“材料任务意图”，使这次请求走发现链；没有匹配时返回缺口，不能让 source_qa 吞掉材料处理需求。**需新增**该意图的显式请求值 `composer_intent?: 'material_task'`，并在 Host 仅作为路由/提示使用，不能作为病历数据通道。
4. `run_skill` 在 prepare 模式下一律不能隐式启动；即使管理员日后开启 auto-select，也返回现有结构化 selection 控制。`request_skill_selection` 当前会拒绝对 auto candidate 再确认（`orchestration_tools.py:1559-1568`），这里必须只对 prepare 模式解除该拒绝，保留其他模式原策略。宿主兜底选择与模型主动 selection 都限制输出为最多 3 个，不能只在前端 slice 而仍宣称服务器选项一致。
5. 不把完整库存裁成 3 个再判无匹配。先沿用发现的完整可用集合与权限复验，再让模型从已交付 ID 中选 1–3 个；若 Host 被迫兜底而有超过 3 个，使用现有发现顺序选前 3 并标“更多技能可在菜单选择”。这只是推荐展示，不影响正式运行授权或库存完整性。
6. `orchestration_tools._selection_candidate`（`:641-667`）需增加 `category`、`material_requirements`。新增 `skill_material_requirements_service.py`，签名 `material_requirements(conn, *, skill_id, version_id, current_user) -> dict`；复用 get_run_config_v2 的投影 owner 按候选精确版本返回 `{description, category, fields:[{label,type,required,multiple}], file_constraints, chat_prepare_supported}`；不把 internal key、完整配置、路径或规则正文送到菜单。手动菜单取同一投影；前端 SkillItem 补用途字段类型。仅查元数据，不调用模型补摘要。`chat_prepare_supported=false` 的专用能力提供“打开运行页”，不显示会误导为内嵌运行的“用这个”；本期材料推荐优先选能在清单中准备的候选。
7. `agentActivity.ts` 扩展解析；新增 `SkillRecommendationCards.tsx`，替换 ChatView 与 AssistantTurnCard 两套按钮。每张显示名称、用途、类别、材料要求和“用这个”；点击读取该版本 run-config，成功后更新草稿并展开清单，原文字完全不动。取消不发生任何 run。
8. ordinal 解析可保留作老选择消息兼容，但在新 prepare 模式中回复编号也只能选中并展开清单，不能直接执行；入口文案只引导点击“用这个”。旧 content_source=previous_answer/artifact 的转换工作不纳入新材料任务，保持原专用行为，不能假称已绑定到本期清单。

### 3.7 展示状态与历史版本门禁

**需新增** `ComposerPolicy` 作为 GET session 的可选字段，不加表：`{can_send:boolean,reason_code?:string,reason?:string,latest_target?:{kind:'distilled_document',document_id:string}|{kind:'document_set',document_ids:string[]}}`。新增服务签名 `get_composer_policy(conn, session, *, current_user) -> dict`，由后端调用当前固定版本校验的只读部分生成，不能把所有异常当“有新版”。无权限、失效、服务读取失败分别显示原因；没有可用当前版本时按钮禁用。

前端统一状态优先级：历史不可发送/生命周期异常 → 创建或启动中整体禁用 → 普通生成/正式运行中停止 → 技能材料未齐 → 固定范围标签 → 普通可发送。`canSubmit`、onSubmit、onKeyDown、首轮恢复、重试和推荐确认都查同一政策。后端接收消息/正式 chat_origin 时再次验证，覆盖页面打开后版本变化的竞态。

历史版本的本期范围是**现有后端已拒绝的蒸馏文档旧版本与失效固定资料集合**；单文档创建使用 `createCurrentDocumentChatSession`，集合使用原 createDocumentSetChatSession 重新固定当前版本。病历问答允许读取固定历史病历是另一个现有合同（`PatientRecordChat.tsx:118-145`），本期不擅自禁止；若要求所有历史病历也禁问，见 §6 的用户决定项。

## 4. 四个可独立审查、依次合并的小批次

顺序 A → B → C → D。每批可单独合并/验证/撤回，不表示没有依赖。B 抽出表单后，聊天材料启动能力以 Host 响应新增布尔值 `chat_skill_launch_supported` 显式宣告；新任务从已有 `GET /chat/models` / ChatModelCatalog 读取（`BE/api/v1/chat.py:4936-4951`、`FE/lib/api.ts:7569-7576`），已有会话从 session GET 读取。C 完成迁移、消息渲染、Host 门禁后才返回 true。旧 Host 不带字段时不露出未接完的发送功能，也不展示“开发中”技术说明。过渡期仍可明确打开原技能运行页，C 同批删除过渡分支。

### A. 布局、标签与菜单收纳

**改动文件**：`FE/components/chat/NewTaskComposer.tsx`、`ChatInputArea.tsx`、`ChatView.tsx`、`ChatWelcome.tsx`、`ReferencedFileChips.tsx`、`SkillContextBadge.tsx`、`FE/app/(reviewer)/chat/[sessionId]/page.tsx`、`FE/lib/api.ts`；新增 `ComposerVerificationControl.tsx`、`ChatSessionMenu.tsx`、`composer-state.ts`；删除旧 `SourceQaModeControl.tsx`。历史 policy 的只读投影放 `BE/services/chat_composer_policy_service.py`，接 `BE/api/v1/chat.py` 的 session GET/接收门禁。材料要求摘要可先直接缓存 getSkillRunConfigV2 的公开字段，D 再换批量投影，不能造静态材料说明。

**验收（普通 member，浏览器）**：

1. 打开新任务，标题/输入框整体居中，无大图标和“回答模式”整条；三个入口分别打开对应选择/填例子，已有文字不变；选择模型显示在右下小字。
2. 在旧会话输入一句文字后选技能，文字逐字保持；继续编辑文字，选中技能不丢失。未进入 C 前走原可用的显式技能入口，不声称已能病历运行。
3. 上传文件、引用一个可检索文件、查看一个失效引用的测试记录：标签在框内，有文字状态、lucide 和可访问的移除按钮；移除一项不影响其它项。
4. 核验标准/加强发送后请求参数分别为 source_qa/enhanced；任务处理只显示说明。生成中显示停止，点后验证对应运行终态。
5. 右上找到锁定模型、默认技能、执行记录、清空；输入框不再有“…”或工具菜单模型。清空仍走原生命周期流程。
6. 选固定资料新开会话，输入框有范围标签、顶部重复条消失；历史蒸馏会话输入区为原因与最新版本按钮，回车/重试均不发请求；用最新版本新开后可发送。
7. 慢网络点击新任务发送：文字、添加、移除、模型和技能全部不可再操作，失败后草稿保留；只生成一个会话。

**需补测试**：更新 `ChatInputArea.test.tsx`、`ChatView.skill-menu.dom.test.tsx`、`ChatView.first-send.dom.test.tsx`、`ChatWelcome.dom.test.tsx`；补键盘/disabled/文字不变/历史禁发 DOM；后端 policy 的 current/superseded/不可访问/读取失败与发送竞态单测。复用现有 pinned-stream、停止测试，不跑新大基准。

**回滚**：撤回本批代码；policy 为加法响应，旧前端忽略。无数据库迁移。不得为回滚删除任何文件资产或会话。

**两机影响**：前后端同版本部署，历史按钮按各机当前文档创建；不改 Node、模型、内容包和数据库数据。部署操作本轮未授权。

### B. 共享材料清单与运行页表单抽取

**改动文件**：`FE/components/skill-run/UnifiedSkillRunPage.tsx`、`GeneralInputFields.tsx`、`workflow-v2-run-form.ts`、`RecordPicker.tsx`、`TableReviewPrepare.tsx`、`FE/components/chat/PatientRecordPicker.tsx`、`NewTaskComposer.tsx`、`ChatView.tsx`、`FE/lib/api.ts`；新增 `SkillRunMaterialForm.tsx`、`skill-run-launch.ts`、`FE/components/chat/SkillMaterialChecklist.tsx`。复用原文件元数据 GET；B 不加后端端点或数据库字段，不改技能资产。

**验收（普通 member）**：

1. 运行页选择一个已发布文字/文件技能，与抽取前字段一致，必填未齐禁用并列缺项；填写完成走同一正式运行。
2. 单份病历选择保留版本；切多份时明确逐份运行/数量上限，并验证 readiness 不通过时无法发送。没有补充材料共享能力时解释原因，不丢材料。
3. 一个文件项自动归入；多文件项逐文件选用途；单文件槽放两份时阻止，不能只运行第一份。测试库不存在多槽技能时以受控测试配置验证组件，不发布测试技能充数。
4. 打开表格技能，必须确认列对应/分组并预览才可运行；修改表格设置后旧 material_hash 失效。原生工作流按图投影显示资源/标量字段。
5. 在聊天材料清单的集成测试中选、取消、换技能均保留用户文字；未启用 chat_skill_launch_supported 时普通用户仍进入现有正式运行页，不暴露半成品发送。

**需补测试**：共享 validate/prepare 的同输入同 payload 参数化测试；文件槽 ID/File 混合、0/1/多槽、缺元数据、类型/数量、病历 single/list、updated 阻断、supplementary 关联确认、table hash；更新 `GeneralInputFields.dom.test.tsx`、`UnifiedSkillRunPage.workflowV2.dom.test.tsx`；复用文件元数据 GET 的权限测试，补共享表单遇到 404/丢失/状态变化的阻断测试。无需真实模型验证表单抽取。

**回滚**：撤回共享表单接入，正式页恢复原组件实现；未创建新的业务数据。C 已上线后不得单独撤 B，应先关闭/撤回 C 的聊天入口。

**两机影响**：仅前端应用代码，复用现有 API；库中 input_schema/launch_contract 不迁移。两机的 batch wrapper 可用性各自实时查；不能把本机 readiness 结果打包带过去。

### C. 对话发起正式运行与持久卡（核心）

**改动文件**：`BE/schemas/skill_runs.py`、`schemas/chat.py`、`api/v1/skill_runs.py`、`api/v1/chat.py`、`services/skill_run_router_service.py`、`general_task_service.py`、`batch_check_service.py`、`chat_service.py`、`chat_message_adapter.py`、`agent_session_lifecycle_service.py`、`core/database_pg.py`；新增 `chat_skill_run_service.py`、`skill_run_card_presentation.py`。前端改 NewTaskComposer、ChatView、capabilitySelection、api.ts/消息恢复类型，新增 `ChatSkillRunCard.tsx`。Host prepare 模式的无隐式执行守卫在本批先接上；推荐卡丰富展示放 D。表格 start 校验抽为 API 和共享创建都调用的函数，不能复制整段 preview 代码。

**验收（普通 member，浏览器）**：

1. 在普通会话选一个可运行病历技能，选一份固定版本，填齐字段发送。留在当前会话显示原 run 卡；完整报告显示同一版本、操作者、技能版本和相同材料。运行页填写同输入时业务请求体一致。
2. 多选两份走一次 batch-check，卡显示逐份进度。到完整报告查看每份恰好一个台账结果或明确失败；失败/未查完从原报告续跑，成功份不重做，对话卡随后反映原 run 状态。
3. 文件多槽与表格准备分别发起运行；核对请求 general_input 命名槽和 input_files 的集合一致，表格未确认不可 start，预览状态变化返回 409 并保留草稿。
4. 发送后刷新、退出再进入，仍只有一张原 run 卡；模拟启动响应丢失，点击原重试仍为同一个 run。失败与 coverage_unknown 不显示“全查完/无问题”。
5. 检查类卡统计与报告同单位一致，前两条问题能在报告找到；导出使用已有按钮逻辑，文件内容与报告一致。非检查类卡显示不提供统计和真实产物入口。
6. 运行中停止，验证的是 `/skill-runs/{id}` 终态；运行未停止时清空/删除返回明确提示，停止终态后可清空，会话卡移除，运行中心仍可查看原报告。
7. 用户 B 访问用户 A 卡片/运行，及已撤销病历权限的用户再次刷新：无患者问题泄漏、不能导出；原始链接不可冒充授权。普通聊天、固定资料 QA、PatientRecordChat 均各走原链。
8. 新任务直接选择技能并发送后不创建 Pi child；选默认技能先展开清单，取消本次默认后普通问答不会被后台 default 接管。普通问题可继续发送，但不能引用本期正式报告做追问。

**需补测试**：真实 PostgreSQL 事务/并发测试验证同 ID 同请求单 run、异请求 409、消息失败→run rollback、run freeze 失败→无卡、commit 后断线重试、重启/执行提交失败可见；不能只 mock 事务证明原子性。消息 adapter 双向边界、toInitialMessages 保留、LLM history 排除两类消息、会话 reset/delete 和 bulk-delete 活动任务守卫、权限撤销、正式导出路由、各 launch 分支参数一致性测试；补停止 run ID 目标 DOM 测试。实施后再做上述少量真实单份/两份/文件浏览器验收，本方案未将其记为已通过。

**回滚**：先停止接收新 chat_origin／让 Host 宣告不支持聊天启动；保留卡片只读展示和原运行入口，等待活动运行结束，再回退前端启动 UI。保留加法表、消息识别与授权读取的小兼容层，不能让旧前端把卡片渲染成普通回答。只有无卡片数据的新环境可整批回退代码；已有数据的环境不得盲退到完全不认识消息类型的版本。不 DROP 表、不删除正式运行；这项兼容层的退场条件是明确的数据迁移另行授权。

**两机影响**：两机均先迁移 schema、部署可读取卡片的后端和前端，再开该机入口；部署程序检查 schema/响应能力，旧 Host 缺字段时关闭入口。无需新基础设施或 Node 协议；应用内部 Host prepare 门禁需与 Python 代码同批发布。每机独立验证文件物理存在、技能/wrapper 发布、病历权限与材料版本；内容包不能携带会话/运行。迁移是加法，内容发布不替代代码迁移。

### D. 推荐技能卡与公开材料要求

**改动文件**：`BE/services/tool_runtime/orchestration_tools.py`、`default_agent_capability_service.py` 的调用参数分支、`agent_runtime_phase6_host_service.py`、`api/v1/chat.py`/schemas；新增 `skill_material_requirements_service.py`；手动菜单需要的 skill/capability 公开投影调用此摘要。前端 `agentActivity.ts`、`capabilitySelection.ts`、`ChatView.tsx`、`AssistantTurnCard.tsx`、`api.ts`，新增共享 `SkillRecommendationCards.tsx`。不改已发布技能的自动选用标记。

**验收（普通 member）**：

1. 不选技能，描述一个库存中有匹配的材料任务：显示 1–3 张名称/用途/类别/材料明确的卡；未点“用这个”前没有正式 run。普通资料事实问答不强制弹技能卡。
2. 输入框先写好补充要求，再点“用这个”：文字完全保留、精确技能版本被选中、材料清单展开；必填未齐仍不可发；补齐发送走 C，不再产生第二个 child run。
3. 用无匹配任务/无运行权账号验证无候选提示；不能冒出未安装、草稿、失效版本或编造材料要求。
4. 刷新推荐消息能恢复卡；推荐后技能发布变化或权限撤销，点击返回明确失效原因，不静默换最新版。返回技能菜单可重新选择。
5. 测试配置下即使候选标记 can_auto_select=true，prepare 模式仍只推荐；不改生产技能开关来完成测试。新卡和旧 selection 两个渲染入口行为一致。

**需补测试**：扩展 `ChatView.capabilitySelection.test.ts`、`agentActivity.test.ts` 和 AssistantTurnCard DOM；工具端 manual prepare 的 0/1/3/>3 候选、auto enabled、Host 兜底、版本变更、只选不执行测试；断言所有推荐显示材料要求来自同版本 run-config；默认技能/ordinal 不绕过清单。最多选少数现场技能做真实推荐验收，不开启大规模模型评测。

**回滚**：回退公开推荐卡呈现和 prepare 模式的推荐丰富字段，保留 C 的宿主“不得隐式执行”底线；无元数据时允许从技能菜单显式选择。不能用打开 auto-select 作为回滚。

**两机影响**：发布 Python Host 与前端投影代码，不改技能资产；中间机库存未核实，可能 0 个匹配，必须如实显示。没有跨机推荐缓存或新的网络服务。

## 5. 退场清单：随替代批次删除，避免新旧入口并存

以下调用关系已用当前 `frontend/src` 符号检索核实；测试引用随对应批修改。共享 owner 有其他调用方时只删除被替代分支，不能删通用能力。

| 旧能力／删除点 | 当前调用方与同批替代 |
|---|---|
| `SourceQaModeControl.tsx` 整条 | 生产调用只有 `NewTaskComposer.tsx:412`、`ChatView.tsx:2662`；A 替成工具栏内核验控件后删文件和 import。source_qa 参数/偏好数据不删。 |
| 新任务大图标和普通欢迎大图标 | `NewTaskComposer.tsx:367-375`、`ChatWelcome.tsx:30-53`；A 删除装饰与旧普通文案，pinned 的输入合同说明仍有用途，保留其专用渲染。 |
| 输入框“…”与清空菜单 | `ChatInputArea.tsx:503-525`，ChatInputArea 生产调用方仅 NewTaskComposer、ChatView；A 删除，清空交由 ChatSessionMenu；空任务无历史不显示清空。移除 MoreHorizontal/Eraser/DropdownMenu 等不再用的 import/props。 |
| 工具菜单内模型区与“插入能力提示” | `ChatInputArea.tsx:174-195,401-499`；A 删除模型选择区/编号/版本日期展示，技能菜单单独显示公开信息，模型分别在空页小字/会话菜单。 |
| 能力前缀改写与反向解析 | A 同批删 `ChatInputArea.tsx:194` 构造前缀、`NewTaskComposer.tsx:437`、`ChatView.tsx:2129-2130` 的 setInput；删 `ChatView.tsx:1800,1820-1822,2702` 的 startsWith/slice/编辑即取消判断。改为独立选中 ID；不能只去掉可见前缀而留下发送依赖。 |
| grounded extraction 快捷按钮及 prefix prompt | `ChatInputArea.tsx:214-220,308-316`；A 换提示后删除组件 prop 和 ChatView 的仅用于此按钮的解析代码；若某段筛选在其他非按钮调用中仍用，则只删该 prop 通道。技能本身和运行入口不删。 |
| 重复顶部固定资料条、输入框范围说明 | `page.tsx:254-295` 和 `ChatView.tsx:2751`；A 统一为标签/不可发送状态；保留实际 document_context 和后端校验，不移动或抹掉证据来源。 |
| 标量 carriedFileId/carriedFileKey 和复制的 submit 校验 | `UnifiedSkillRunPage.tsx:58-60,123-171,210`；B 换统一按槽文件集合/共享 launch 后同批移除。runAgainHref 对文件的现有入口（`runResultActions.ts:10-23`）仍存在，须接入新集合后才能删旧分支。 |
| 聊天任务使用旧病历选择副作用 | NewTaskComposer `:414-416`、ChatView `:2375-2376,2699`；B/C 的材料入口改用无绑定模式。`PatientRecordChat.tsx:149` 和原病历 QA 新会话仍调用 PatientRecordPicker，因此不能删整个组件或绑定 API。 |
| 聊天选材料技能后仍 append requested_skill_id 执行 | `ChatView.tsx:1830-1832`、`NewTaskComposer.tsx:232-251` 的材料任务交接；C 替换为共享正式 launch 后删此类任务的旧发送分支。固定技能聊天、artifact 编辑等未被本期替代的专用调用保留，并写测试隔离。 |
| 两套候选按钮与编号展示 | `ChatView.tsx:3093-3139`、`AssistantTurnCard.tsx:399-448`；D 都改为 SkillRecommendationCards 后删除旧 JSX；`capabilitySelectionCandidateLabel` 生产还被两处使用，不能先删一处就宣称无调用方。ordinal 兼容解析如保留，必须遵循“只选择不启动”。 |
| 顶部独立默认技能 badge | `SkillContextBadge` 生产调用只有 ChatView `:2391`；A 将选择器放会话菜单弹层后删顶部独立触发区，复用 PATCH 和保存逻辑；不删 default_skill_id 或另存一套偏好。 |
| 过渡运行页跳转入口／半成品能力宣告 | B 未开放聊天启动时的明确跳转分支，在 C 对已支持的 general 分支上线后同批删除；case/pinned 等本期明确不支持的专用入口继续保留，原因见 §1.2。 |

新增 `chat_skill_run_links`、新消息类型没有被替代的旧数据，不回填或删除历史消息。回滚时保留的只读兼容层有具体数据保护原因，不能当作继续保留旧执行能力的理由。

## 6. 真实风险、边界与需用户决定

| 项目 | 现有证据／处理方式 | 是否需要用户决定 |
|---|---|---|
| “每次都有 1–3 张卡”不成立 | 无匹配、无权限是合法状态；本机 0 个 auto-select 与有匹配可推荐是不同事实。显示 0 候选及缺口，不能捏造技能。 | **需确认此验收边界**：有匹配时 1–3，无匹配如实提示；技术上无法保证任意任务都有匹配技能。 |
| 所有技能统一三项检查统计/导出不成立 | 正式报告本身有 check/author/文稿等多种合同；`RunResultRenderer.tsx:60-135`、`runResultActions.ts:30-37` 并非一个统一检查结果。 | **需确认此展示边界**：检查类显示有来源的统计；其他类“不适用/未提供”，保留报告/真实产物。若坚持所有技能都有同样统计，需要改技能输出合同，超出本期。 |
| 所有历史版本禁问的范围 | 旧蒸馏文档已被后端拒绝；固定历史病历 QA 仍允许读取原版本，见 `PatientRecordChat.tsx:118-145`。 | **需用户决定是否扩大到历史病历**。推荐本期修复已有禁问政策的 UI/发送漏洞，保持病历固定版本合同；不得暗中扩大禁问。 |
| 批量不是任意技能自动获得 | `batch_check_service.py:693-738` 要求已发布匹配 wrapper，非 decision 共享材料有正式页限制。 | 不需新架构决策；本期显示 readiness 和具体限制。不自动创建或发布 wrapper。新增业务共享材料需求另立任务。 |
| 三 API 原子挂接触及正式创建的提交边界 | 当前内部先 commit 再后台 submit（`general_task_service.py:1300-1320`）。只在请求结束后补关联无法恢复。 | C 必须做事务和并发测试；若未通过，C 为 **NOT READY**，不能降为易重复运行的前端双请求方案。 |
| 清空/删除与活动正式任务 | 新任务不属于 Pi turn，旧生命周期不认识它。 | 本方案固定采用“先停止再清空/删除”，成本为一个活动 link 检查与已有停止入口，无新服务；若要求清空后后台继续，需要另定可发现性和权限语义。 |
| 两机状态不同 | 只核实本机 22 个已发布版本/0 auto-select，未核实中间机、文件物理路径或普通用户权利。 | 部署验收各机独立进行；不能以本机 SQL 替代中间机现场验证。本轮禁止 SSH，未越界核实。 |
| 模型不一定主动调用发现工具 | 现有结构化工具保证可验证候选，不保证模型对每个模糊任务正确理解。 | 材料快捷入口提供明确 intent，并由 Host 拦截隐式 run；纯自然语言无匹配/不确定时询问或让用户开技能菜单。无证据支持“自然语言推荐必成功率100%”。 |

接线协议依据 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md`：本方案已经明确主轨、取数真源、库存、接线与验证；业务判断规则/规则资产变更为 N/A。**当前只交付方案，未获得实施授权；确认本方案及上述三个展示/政策边界后，才进入生产文件修改。**本轮没有执行计划中的测试，不把代码阅读、SQL 核实写成运行验收已通过。

结论：**方案可实施；推荐按 A → B → C → D 执行。** 本轮交付的是方案，不是上线就绪证明。强制门槛是同执行链、明确材料映射、原子持久关联、权限复验和真实覆盖语义；未满足时不得把 C 标为 READY。

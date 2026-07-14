# 文档蒸馏反馈到局部修复 UX 闭环计划

**日期：** 2026-07-14

**基线：** `origin/main@3868cd24`

**分支：** `codex/document-distillation-repair-ux-plan`

**主线：** 文档蒸馏 -> 人工审核 -> Chat / Skill 带原文引用消费 -> 逐回答反馈 -> 精确局部修复 -> 独立复核 -> 安全生效

## 0. 决策

本期一次性完成现有“反馈已记录、底层 repair API 已存在、但引用修复和遗漏补充难以操作”的产品闭环。

采用最短且仍然安全的路径：

1. 反馈先分诊，避免把检索、回答表达或误报错误地变成知识修改；
2. 知识修复必须绑定一个明确知识项，遗漏补充除外；
3. 前端只提交可信证据选择 ID，服务端从当前版本的审核知识或结构化原文重新解析引用；
4. 在现有文档蒸馏工作台内提供专注修复工作区，不新增页面；
5. 创建人提交草案，另一名管理员对每个 revision 一次执行“批准并启用”；后台复用现有审核、暂存、审批、激活服务；整条反馈只在管理员显式点击“完成此反馈”后关闭；
6. 已发布到 Skill 的版本在修复提交时先原子失效旧投影，再自动刷新；未发布版本不得被自动发布；
7. 局部修复无可靠原文时停止，转为重新蒸馏，不允许凭空补知识。

本期不是重新设计知识平台，也不是自动修复系统。

## 1. 为什么这是下一步主线

现有主链已经具备：

- 单文档与会话级多文档 Chat；
- approved / support-only / non-stale / evidence-complete 消费门；
- 每条回答的可撤销点赞、点踩和问题类型；
- `document_distillation_remediation_cases` 反馈记录；
- correction / citation / omission 的 repair revision、独立审核、暂存、知识审批和原子激活服务；
- 版本内容哈希、Skill KB 投影、关键词与混合检索。

真实缺口位于反馈之后：

- 当前工作台把“通过草案 -> 暂存待审 -> 去知识审核 -> 返回激活”的内部状态机暴露给用户；
- 当前草案输入框不能选择准确目标知识项，也不能从原文中选择可信证据；
- 客户端可以直接提交 `source_refs`，服务端只验证 quote hash 自洽，不能证明文本来自当前原文；
- 错误知识没有“无替代项直接撤回”的正式路径；
- repair 激活会改变 collection/version hash，但已发布 Skill 投影可能继续提供旧内容，直到人工重新发布；
- 当前反馈没有持久化区分“知识需修复”“检索/回答问题”“需重新蒸馏”“无需处理”。

不修这些问题，反馈只是存档，无法可靠回到有效知识；继续扩检索、GraphRAG 或自动修复都不是主线最短路径。

## 2. 已核实的现有能力

| 能力 | 现有实现 | 本期处理 |
|---|---|---|
| 逐回答反馈与撤销 | `document_chat_message_feedback`、`set_document_message_feedback(...)` | 保持不变 |
| Remediation case | `document_distillation_remediation_cases` | 增加结构化分诊动作，不新建 case 表 |
| Repair revision | `document_distillation_repair_revisions` | 扩展 typed proposal、retraction 和一键复核编排 |
| 独立复核 | `decide_repair_revision(...)` 禁止创建人批准 | 保持并提升到一键批准生效入口 |
| Repair 暂存 | `stage_repair_revision(...)` | 作为后台 building block，不再暴露给日常 UI |
| 知识与 capsule 审批 | `apply_knowledge_item_review_decisions(...)` | 在一键复核事务内复用 |
| 原子替换 | `activate_repair_revision(...)` | 复用并增加 target drift、retraction 和投影失效 |
| 原文结构检索 | `search_run_structural_blocks(...)`、scope-driven structural artifacts | 只允许服务端解析可信证据选择 |
| 完整已审引用 | `knowledge_items.source_refs_json`、Chat source detail | 复用，不要求用户重新搜索 |
| 版本绑定 | `distilled_document_versions`、`validate_pinned_context(...)` | 增加 content-hash 会话快照 |
| Skill 投影 | `project_current_version_to_skill_kb(...)` | 仅刷新已经发布的版本，不自动发布 |
| 投影失效 | `_set_projected_version_searchable(...)` | 提升为 repair 可复用的安全服务边界 |

## 3. 用户与职责

### 3.1 医生 / 测试者

- 只在具体回答下点赞、点踩、选择问题类型和补充说明；
- 可以取消或改正自己的反馈；
- 不看候选知识、repair revision、结构块 ID、hash、暂存或激活控件；
- 反馈永远不能直接修改知识。

### 3.2 修复创建人（管理员）

- 分诊反馈；
- 选择准确知识结论；
- 选择修复模板；
- 编辑新结论并从可信原文中选择证据；
- 提交不可变草案；
- 不能批准自己的草案。

### 3.3 独立复核人（另一名管理员）

- 查看问题、回答、修改前后差异和完整原文；
- 退回修改，或对当前 revision 一次“批准并启用”；
- 不需要理解 staged、capsule review、activation 等内部阶段。

任一管理员只能在所有已发现的问题均处理完毕后显式“完成此反馈”；启用单个 revision 不代表整条反馈已经处理完成。

## 4. 产品流程

### 4.1 第一步：反馈分诊

打开 case 后先显示：

- 用户问题；
- 当时的系统回答；
- 用户反馈类型与说明；
- 回答引用的知识结论和原文；
- 文档标题与版本；
- 当前版本是否仍然有效。

管理员必须选择一个处理方向：

| UI 选项 | `triage_action` | Case 状态 | 是否修改知识 |
|---|---|---|---|
| 修复知识 | `knowledge_repair` | `deferred_for_repair` | 后续独立复核后才修改 |
| 检索或回答表现问题 | `retrieval_followup` | `triaged` | 否 |
| 需要重新蒸馏 | `redistill` | `triaged` | 否，不自动创建 run |
| 反馈无效 / 无需处理 | `no_action` | `dismissed` | 否 |

原始 `case_type` 是报告者意见，必须保留；`triage_action` 是管理员判断，不得覆盖原始报告。

`blocked` 继续表示安全阻断或缺少可靠证据，不拿它代替产品分诊类别。

分诊是 repair 的持续授权，不是创建草案时的一次性提示：

- 只有 `triage_action=knowledge_repair` 且 `status=deferred_for_repair` 的 case 可以创建、批准、暂存或激活 repair；
- 报告者取消点踩、管理员改为 retrieval/redistill/no-action、case dismissed/resolved 后，所有尚未 activated 的 revision 立即冻结，只保留审计，不得继续写知识；
- dismissed / resolved case 不允许普通分诊 API 重新打开；报告者重新点踩会创建新的 case；
- 管理员将 knowledge repair 改成其他方向后，即使之后通过受控流程重新判断为 knowledge repair，也必须创建新 revision，旧 revision 不得复活。
- 激活单个 revision 不自动 resolve 整个 case，也不修改 case `updated_at`；同一反馈的其他 revision 继续使用原 triage token；
- 报告者在部分 revision 已激活后取消反馈，只冻结尚未激活的 revision，不自动回滚已经通过独立复核并生效的知识。需要撤销已生效知识时必须创建新的 retraction / correction revision。

### 4.2 第二步：选择修复对象

当选择“修复知识”时：

- 按回答中的自然语言结论展示关联知识项；
- correction、citation、retraction 必须显式选择一个 `target_item_id`；
- 即使 case 只有一个 item，也只允许 UI 预选，不允许服务端静默取列表第一项；
- omission 必须没有 target item；
- 一个 repair revision 只处理一个知识项；
- 一个回答涉及多个错误时，用“再处理一个问题”分别创建 revision，不做多项批量修改。

### 4.3 第三步：选择修复模板

UI 使用业务语言，不显示内部 repair 类型：

| UI 文案 | `repair_type` | 行为 |
|---|---|---|
| 修正知识 | `claim_correction` | 可修改 claim，必须重新确认至少一条证据 |
| 更换原文依据 | `citation_replacement` | claim 只读，只替换证据 |
| 补充遗漏知识 | `omission` | 新建 claim 和证据，无 target item |
| 移除这条知识 | `retraction` | 无 replacement，独立复核后将旧 item 标为 stale |

`claim_correction` 允许同时更换证据，避免为了一个完整修复创建两个 revision。

### 4.4 第四步：编辑与原文核对

修复创建人只提交：

- repair type；
- target item ID（如适用）；
- 新 claim（如适用）；
- 业务化知识类别与可选主题（仅 omission 时）；
- 证据选择 ID；
- 修复说明。

不接受客户端提交的完整 `source_refs`、`quote_text`、`quote_hash`、owner 或 locator 字段。

correction、citation 和 retraction 的 item type / subject 一律从 target item 复制；omission 只允许选择业务化知识类别（一般推荐、剂量、用法、适用或禁忌条件、定义、政策限制、证据摘要、其他）和可选主题文字。服务端将其映射到现有 `ALLOWED_ITEM_TYPES` 与 canonical `subject_json`。UI 不展示或接收原始 item type 枚举、JSON 编辑器或 executable 能力设置；所有局部修复仍为 `support_only`。

可信证据选择仅有两种：

1. 当前 collection 中已审 item 的某条 source ref：`item_id + ref_index`；
2. 当前 run 的 role-homogeneous structural block：`structural_block_id`。

服务端重新解析并生成 canonical source refs：

- 当前 run、collection、version 必须与 case 一致；
- approved ref 必须仍属于同一 collection；
- structural block 必须存在于当前结构制品；
- structural block 使用 allow-list，仅允许现有 `DIRECT_SOURCE_ROLES={recommendation, explanatory_body, definition, table_candidate}`；其中 `table_candidate` 只有在选中记录带已有 exact cell provenance 时才能成为证据，普通候选表块仍然拒绝；
- 未知 role、bibliography、header、footer、目录、作者信息、问题标题、excluded、needs-structure-review block 一律拒绝；不得通过不断扩 deny-list 放行未知角色；
- 复用 `search_run_structural_blocks(...)` 的页边距掩码规则，页眉页脚文本不能因 role 缺失进入候选；
- `quote_text` 从可信制品复制，`quote_hash` 在服务端重算；
- locator、owner、paragraph、source type 在服务端生成；
- 结构块过长或不是安全同质段落时停止，转重新蒸馏或结构修订；本期不做任意鼠标划词。

### 4.5 第五步：独立复核并启用

创建人提交后，revision 为 `awaiting_review`，proposal 不可原地修改；任何语义变化都创建新的 deterministic revision。

独立复核人只有两个动作：

- `退回修改`：必须填写原因，revision 记为 rejected；创建人可以“基于此创建新草案”；
- `批准并启用`：一个面向用户的动作，后台在同一知识事务内复用现有 building blocks。

correction / citation / omission 的后台顺序：

1. 锁 case、revision、version、collection、target item；
2. 在锁内断言 case 仍为 `triage_action=knowledge_repair` 且 `status=deferred_for_repair`，并校验 case triage token 未变化；
3. 再次校验 target item hash、source refs hash、当前版本和 proposal hash；
4. 记录独立复核批准；
5. 暂存 replacement item 与 capsules；
6. 用同一复核人的身份调用现有知识审批服务，批准 replacement 与 capsules；
7. 若该版本已有 Skill 投影，在事务中先把 `kb_documents` 与 `retrieval_chunks` 标为不可检索；
8. 原子 stale 旧 item、启用 replacement、更新 collection/version content hash；
9. revision 变为 activated；case 保持 `deferred_for_repair`，`updated_at` 不变；
10. commit。

retraction 的后台顺序：

1. 锁内重验 case 仍授权 knowledge repair，且 triage token 未变化；
2. 重验 target item 是同 collection 的 active approved item；
3. 重验 target item hash、source refs hash 和当前版本；
4. 记录独立复核批准；
5. 若已有 Skill 投影，先原子失效；
6. 将 target item 标为 stale，不创建 replacement 或 capsules；
7. 更新 collection/version content hash；
8. revision activated；case 保持 `deferred_for_repair`，`updated_at` 不变；
9. commit。

任一步失败都回滚完整知识事务，不留下 staged、半审批或双 active item。

所有 repair 写路径采用同一共享 guard，不只保护新 UI 入口：`decide(approved)`、`stage`、`activate` 和 `approve-and-activate` 都必须调用锁内 `_require_repairable_case(...)`。旧兼容 API 不能绕过 case 分诊授权。`decision=rejected` 可以为审计收尾，不得产生知识写入。

固定锁顺序为 `case -> revision -> version -> collection -> target/replacement items（按 item_id 排序）-> capsules（按 capsule_id 排序）`。编排服务不得让被调用的 building block 以相反顺序重复抢锁；需要时拆出“已持锁”内部函数，避免同 collection 并发 repair 死锁。

#### 4.5.1 显式完成反馈

知识 revision 的激活与 case 的完成是两个不同事实，不得靠“当前没有兄弟 revision”自动推断操作者已经处理完全部问题。

管理员在确认该回答涉及的所有问题均已处理后，显式点击 `完成此反馈`。服务端锁定 case 后仅在以下条件全部成立时置为 `resolved`：

- `triage_action=knowledge_repair` 且 `status=deferred_for_repair`；
- 至少存在一个 `activated` repair revision；
- 不存在 `draft`、`awaiting_review`、`approved` 或 `staged` revision；
- 当前 version 仍为 current，case/run/collection 绑定未漂移。

存在未完成 revision 时返回 409，不允许关闭。全部 revision 都是 rejected/failed 且没有 activated revision 时，不能伪装成 resolved；管理员应改分诊为 no-action、retrieval follow-up 或 redistill。

`完成此反馈` 更新 case status / updated_at，从而冻结任何遗漏的旧 token。它不修改知识、不刷新投影，也不承担第二次知识审批。

### 4.6 第六步：刷新已有 Skill 投影

知识事务提交后：

- 若该版本此前没有投影：保持 `not_published`，绝不因 repair 自动发布；
- 若此前已有投影：在新事务中调用现有 `project_current_version_to_skill_kb(..., apply=True)`；
- PG FTS 和 Qdrant 都成功：显示“Skill 已更新（混合检索）”；
- PG FTS 成功但当前 embedding 不可用：显示“Skill 已更新（关键词检索）”；
- 投影整体失败或当前版本已无 consumable item：保持不可检索，显示“知识已生效，Skill 暂不可用”，提供“重试发布”动作；
- 绑定继续指向同一个 deterministic projected doc ID，不自动迁移或新增绑定。

绝不能在刷新失败时继续提供旧投影。

### 4.7 旧 Chat 会话

当前 Chat context 只固定 version ID 等字段，没有固定创建会话时的 `collection_content_hash`。本期补齐：

- `resolve_chat_context(...)` 写入 `collection_content_hash`；
- 多文档 context 的每篇文档也写入该 hash；
- `validate_pinned_context(...)` 要求 context hash 与当前 version hash 相等；
- repair 激活改变 hash 后，旧单文档与多文档会话 fail closed；
- `validate_pinned_context(...)` 遇到缺失或不相等的 context hash 都必须 fail closed；不得为了兼容旧会话而跳过缺失字段；
- UI 用大白话提示“文档知识已更新，请创建新会话”，不显示 drift/hash；
- 普通 Chat、Skill Chat、默认 Agent 和文件 Chat 不受影响。

旧的、缺少该字段的蒸馏文档会话在本期上线后提示重新创建，不静默继续混用新旧知识。

## 5. 数据与服务契约

### 5.1 Expand-only 数据变更

只扩展现有表，不新建表：

```text
document_distillation_remediation_cases.triage_action nullable
  CHECK NULL OR IN (
    'knowledge_repair',
    'retrieval_followup',
    'redistill',
    'no_action'
  )
```

迁移必须幂等，既有 case 保持 `triage_action=NULL`，按“待分诊”展示。

既有 repair revision 没有 `case_triage_token`，只能保留为审计记录，不能继续批准、暂存或激活。管理员必须先重新分诊 case，再基于当前内容创建新 revision；不得批量回填 token 或用兼容分支跳过校验。

不新增通用工单、原文片段或工作流表。

### 5.2 Repair proposal canonical identity

服务端 canonical proposal 至少包含：

```text
case_id
case_triage_token
repair_type
target_item_id
target_stable_item_key
target_item_hash
target_source_refs_hash
claim_text
item_type
subject
canonical source_refs
evidence selection provenance
```

proposal hash 不含时间、reviewer、mutable status 或投影结果。

`case_triage_token` 在创建 revision 时由 `case_id + triage_action + status + case.updated_at` 计算并写入 canonical proposal。所有批准、暂存和激活入口在 case 行锁内重算并比较。反馈撤销或任何分诊变化都会改变 token，使旧 revision 永久失效；即使 triage action 后来被改回，也不能复活旧草案。

启用 revision 不修改 case status / `updated_at`，因此同一 case 的既有 revision 可继续使用原 token，管理员也可在启用第一个 revision 后再创建第二个。只有改分诊、撤回反馈或显式“完成此反馈”会改变 case token。

omission 的 stable key 使用：

```text
sha256(
  source_manifest_id
  + ordered canonical source-ref identities
  + item_type
  + canonical subject
  + canonical claim text
)
```

目标：相同 omission 草案幂等；同一段落中的两个不同知识结论不发生 stable-key 碰撞。语义近似去重不在本期，提交前只做 exact identity 冲突提示和 fail-closed 检查。

### 5.3 服务函数

新增或收敛为以下服务边界：

- `load_remediation_repair_context(...)`
  - 返回问题、回答、反馈、目标 item 候选、完整已审引用、关联 raw block 和可选搜索结果；
  - 只用于 admin 工作台；
- `triage_remediation_case(...)`
  - 保留原 case type，写 triage action 与状态；
  - retrieval/redistill/no-action 路径不得创建 revision；
- `_require_repairable_case(...)`
  - 锁定并重读 case；
  - 校验 knowledge-repair action、deferred status 与 triage token；
  - 被所有批准、暂存和激活路径复用；
- `resolve_repair_evidence_selections(...)`
  - 从选择 ID 生成 canonical source refs；
  - 是 repair source provenance 的唯一入口；
- `create_typed_repair_revision(...)`
  - 强制目标项规则、可信证据规则和 target drift snapshot；
- `approve_and_activate_repair_revision(...)`
  - 编排现有 decision、stage、knowledge review、activate；
  - 支持 retraction；
  - 禁止创建人批准；
  - 只把当前 revision 置为 activated，不修改 case status / `updated_at`；
- `resolve_remediation_case_after_repairs(...)`
  - 锁定 case 并校验 knowledge-repair / deferred 状态、当前 version 和 run / collection 绑定；
  - 要求至少一个 activated revision，且不存在 draft / awaiting_review / approved / staged revision；
  - 仅将 case 置为 resolved 并更新 `updated_at`，不修改知识或投影；
- `refresh_existing_skill_projection_after_repair(...)`
  - 仅刷新先前存在的投影；
  - 不把投影失败回滚成旧知识继续可检索。

旧的 stage / activate API 可继续作为兼容 building blocks，但日常 UI 不再直接调用。

## 6. API

所有新端点沿用 `require_role("admin")`、run ID 路径约束和现有错误 envelope。

```http
GET   /api/v1/document-distillation/runs/{run_id}/remediation-cases/{case_id}/repair-context?q=
PATCH /api/v1/document-distillation/runs/{run_id}/remediation-cases/{case_id}/triage
POST  /api/v1/document-distillation/runs/{run_id}/remediation-cases/{case_id}/repair-revisions
POST  /api/v1/document-distillation/runs/{run_id}/remediation-cases/{case_id}/resolve
POST  /api/v1/document-distillation/runs/{run_id}/repair-revisions/{revision_id}/approve-and-activate
POST  /api/v1/document-distillation/runs/{run_id}/repair-revisions/{revision_id}/reject
```

### 6.1 Typed proposal request

```json
{
  "repair_type": "claim_correction",
  "target_item_id": "...",
  "claim_text": "...",
  "knowledge_category": null,
  "topic": null,
  "evidence_selections": [
    {"kind": "approved_ref", "item_id": "...", "ref_index": 0},
    {"kind": "structural_block", "structural_block_id": "..."}
  ],
  "note": "..."
}
```

Pydantic 使用 `extra="forbid"`。请求体出现 `quote_text`、`quote_hash`、任意 source ref 对象或路径字段时返回 400。

`knowledge_category` 与 `topic` 只允许 omission 使用；其他 repair type 出现这两个字段时返回 400。药物相互作用类遗漏在本期映射为 support-only recommendation，不尝试构造可执行 DDI projection。

### 6.2 Error semantics

- 400：请求结构、repair type、evidence selection 或目标规则错误；
- 403：路径 / run / source selector 越界；
- 404：case、item、block、revision 不存在；
- 409：版本已变化、target drift、proposal drift、创建人自审、revision 状态冲突；
- 409：case 已撤回、改分诊、关闭或 triage token 变化，错误码 `remediation_case_no_longer_repairable`；
- 409：完成 case 时仍有非终态 revision，错误码 `remediation_case_has_unfinished_repairs`；
- 409：完成 case 时没有任何 activated revision，错误码 `remediation_case_has_no_activated_repair`；
- repair 已生效但投影刷新失败：返回 200，明确 `knowledge_status=activated` 与 `projection_status=failed`，不可伪装为全部失败或全部成功。

## 7. UI / UX

### 7.1 页面边界

- 继续使用现有 `/document-distillation`；
- 不新增路由或独立工单页面；
- 替换当前底部扁平“知识修复”列表；
- 修复工作区是工作台内的全宽 band / panes，不放进窄抽屉或多层卡片。

### 7.2 桌面布局

```text
┌──────────────┬────────────────────────────┬──────────────────────────────┐
│ 反馈队列     │ 问题与修复内容             │ 原文依据                     │
│              │                            │                              │
│ 待处理       │ 用户问题 / 当时回答        │ 当前引用完整段落             │
│ 待复核       │ 选择处理方向               │ 相关原文候选                 │
│ 待重蒸馏     │ 选择目标结论与修复模板     │ 搜索当前文档                 │
│ 已完成       │ 修改前后差异 / 修复说明    │ 已选择证据与精确高亮         │
└──────────────┴────────────────────────────┴──────────────────────────────┘
```

- 左侧队列固定紧凑宽度；
- 中间是任务与 proposal；
- 右侧是可滚动的完整原文；
- 小屏使用“修复内容 / 原文依据”两个 tab，不允许文字或按钮溢出；
- 不做 hero、大卡片、按钮墙或嵌套卡片。

### 7.3 Progressive disclosure

界面不一次显示所有控件：

- 分诊前只显示反馈上下文和四个处理方向；
- 选择“修复知识”后才显示目标结论；
- 选择 repair template 后只显示该模板需要的字段；
- retraction 不显示证据搜索；
- citation replacement 的 claim 只读；
- omission 不显示旧知识选择；
- review 状态只显示不可编辑的 before / after / evidence。

### 7.4 原文证据体验

- 完整 role-homogeneous 段落默认可见，不依赖 hover；
- 精确引用高亮，文档、页码、章节紧凑显示；
- 长段落在固定滚动区展示完整内容，不用省略号替代证据；
- 选择使用 checkbox 或熟悉的 selection control，不把段落做成巨大按钮；
- 当前引用与候选引用在 citation replacement 中并排对比；
- 不向操作者显示 block ID、hash、capsule、stale、projection hash 等内部术语。

### 7.5 主操作

每个状态恰好一个 primary action：

- 待处理：`继续处理` / `提交修复草案`；
- 创建人看待复核 revision：只显示“等待另一位管理员复核”，不渲染不可用的批准按钮；
- 独立复核人：`批准并启用`；
- 启用一个 revision 后：case 仍显示“修复处理中”；可用 secondary action `再处理一个问题` 创建同一 case 的新 revision；
- 至少一个 revision 已启用且没有非终态 revision：`完成此反馈`；
- 已生效但投影失败：唯一 primary action 为 `重试发布 Skill`；若 case 已满足完成条件，`完成此反馈` 降为 secondary action，关闭 case 不得表述为 Skill 已恢复；
- 退回使用 secondary action `退回修改`，要求原因。

状态文案仅使用：

- 待处理；
- 草案待复核；
- 修复处理中；
- 待重新蒸馏；
- 已生效；
- 已关闭。

不显示 `awaiting_review`、`staged`、`pending activation` 等后台状态。

case 被反馈撤回或改分诊后，复核区立即替换为只读提示：`该反馈已经撤回或改为其他处理方式，这份草案不能再启用。` 不渲染批准动作；revision 保留为审计记录。

不得在 revision 启用后自动将 case 显示为“已关闭”。`已生效` 是 revision / 知识状态；`已关闭` 只表示管理员已显式完成整条反馈。

### 7.6 关键异常文案

- 版本变化：`这条反馈基于旧版本，请在当前版本重新核对。`
- 证据不足：`没有找到可以核验的原文依据，不能提交局部修复。`
- 会话过期：`文档知识已更新，请创建新会话后继续提问。`
- 投影失败：`知识修复已生效，Skill 暂不可用。修复后可重试发布。`
- 未曾发布：`知识修复已生效；该版本尚未发布到 Skill。`

## 8. 实施任务

### T0. 基线与数据迁移

- 记录 `origin/main`、相关表计数、active item、current version、投影状态和 rule 计数；
- 为 remediation case 增加 idempotent `triage_action` 列和 CHECK；
- 现有行保持可读，NULL 显示待分诊；
- 不迁移或伪造既有 case 的管理员判断。

### T1. Repair context 与可信证据解析

- 实现 repair-context service / endpoint；
- 返回关联问题、回答、目标知识、完整已审 refs 和结构块搜索；
- 实现 selector -> canonical source ref；
- 使用 `DIRECT_SOURCE_ROLES` allow-list 锁定 evidence-eligible roles，并复用页边距掩码；
- 禁止客户端 source ref、任意 quote、路径和 bibliography 证据；
- 对 structural artifacts 缺失或漂移 fail closed。

### T2. Typed repair 与 retraction

- 将 create API 收敛为 typed request；
- 强制 target item 规则，不再 fallback 到第一个 item；
- proposal 中记录 target item/source-ref hashes；
- 修正 omission stable-key 公式；
- 增加 retraction，无 replacement item/capsule；
- 保持 deterministic revision / item / capsule IDs 和幂等语义。

### T3. 分诊与一键复核编排

- 实现 `triage_remediation_case(...)`；
- retrieval / redistill / no-action 路径断言知识零写入；
- 实现共享 `_require_repairable_case(...)` 与 triage token；
- 实现 `approve_and_activate_repair_revision(...)`；
- 复用现有 repair decision、stage、knowledge review、activation；
- 修改现有 activation：只完成当前 revision，不自动 resolve case，不改 case `updated_at`；
- 实现 `resolve_remediation_case_after_repairs(...)` 及显式完成端点；
- 完成前要求至少一个 activated revision 且没有非终态 revision，不符合时 409 且零知识写入；
- 创建人自审、target drift、version drift、quote drift 全部 409 且零残留；
- 反馈撤销、改分诊或关闭后，所有新旧 repair 写入口均 409 且零残留；
- 固定 case -> revision -> version -> collection -> items -> capsules 的锁顺序；
- 退回 revision 保持不可变，创建新 revision 才能修改。

### T4. 版本会话与 Skill 投影一致性

- 将 `collection_content_hash` 写入单文档和多文档 Chat context；
- 修复后旧会话 fail closed，缺少 hash 的旧 context 同样 fail closed；
- knowledge transaction 内失效已有投影；
- commit 后只刷新已存在投影；
- 区分 hybrid、lexical-only、failed、not-published；
- 投影失败不能恢复旧投影，也不能回滚已正确生效的知识修复。

### T5. 工作台 UX

- 把 monolithic page 中当前“知识修复”平铺区拆为小组件；
- 实现队列、分诊、目标选择、repair editor、evidence browser 和 read-only review；
- 实现三栏 / 小屏 tab 布局；
- 完整原文默认可读，精确引用高亮；
- 每个状态恰好一个 primary action；
- 单个 revision 启用后保持 case 为“修复处理中”，提供“再处理一个问题”和条件满足后的“完成此反馈”；
- 不把 revision “已生效”与 case “已关闭”混为一个状态；
- 投影失败与 case 完成条件同时成立时，只有“重试发布 Skill”是 primary，“完成此反馈”为 secondary；
- 创建人不显示批准控件；
- 不显示技术 ID 和后台状态机。

### T6. 自动化测试与视觉验收

- 完成第 9 节测试；
- 用 Playwright 或现有前端截图方式检查 1440x900、1024x768、390x844；
- 核查没有按钮墙、文字溢出、重叠、hover-only 证据或卡片嵌套；
- 普通 Chat、Skill Chat、默认 Agent、文件 Chat 截图和行为不变。

### T7. 一次真实 local-only 验收与 closeout

- 在抗癫痫 current version 上使用 local-only 原文走一条 correction / citation repair；
- 用测试数据或事务回滚分别证明 omission 与 retraction；
- 独立管理员身份完成批准并启用；
- 启用后验证 case 仍为 `deferred_for_repair`、token 不变、可继续创建同案 revision；
- 在没有非终态 revision 后显式“完成此反馈”，再验证 case 变为 resolved；
- 验证旧 item 不可消费、新 item 可消费、Chat 新会话可见；
- 若先前已投影，验证 Skill 不提供旧文本并刷新为 hybrid 或 lexical-only；
- 不运行新的检索精准度评测，除非用户另行明确批准；
- committed closeout 只写计数、ID/hash 前缀、状态和 source-safe 元数据，不写原文、绝对路径、provider URL 或 secret。

## 9. 测试门

### 9.1 Backend

- 原始 case type 保留，triage action 可独立变更；
- retrieval / answer、redistill、no-action 分诊均不创建 revision、不写 knowledge；
- case 从 knowledge repair 改分诊或被报告者撤回后，pending revision 的 approve/stage/activate/approve-and-activate 全部失败且零写入；
- triage action 改走再改回也不能复活旧 revision；
- 缺少 `case_triage_token` 的 legacy revision 不能继续写知识；
- 同一 case 有两个在途 revision 时，启用 A 后 case 仍为 deferred、`updated_at` / token 不变，B 仍可批准并启用；
- 启用 A 时即使尚未创建第二个 revision，case 也不自动关闭，之后仍可为同一反馈创建 B；
- 存在 draft / awaiting_review / approved / staged revision 时，“完成此反馈”必须 409 且不修改 case / knowledge；
- 至少一个 revision activated 且无非终态 revision 时，显式完成才将 case 置 resolved；
- 全部 revision 为 rejected / failed 且无 activated revision 时不得 resolve case；
- 一个 revision 已激活、另一个仍在途时报告者撤回反馈：已激活知识保持生效，在途 revision 冻结且不得写知识；
- 多 item case 不显式指定 target 必须失败；
- correction / citation / retraction 目标必须是同 collection 的 active approved item；
- omission 必须无 target；
- 客户端提交 quote/source-ref 字段被拒；
- approved ref selector 和 structural block selector 均由服务端重建 hash；
- bibliography、header/footer、excluded 和不安全结构块被拒；
- 未知 source role、目录和 needs-structure-review block 默认被拒；
- 同一 proposal 幂等；语义变化创建新 revision；
- 同一段落的两个不同 omission claim 不发生 stable-key 碰撞；
- 创建人批准失败且事务零写入；
- 独立审核一次完成 revision approval、replacement staging、capsule/item approval 和 activation；
- 中途任一步失败不留下半审批或双 active item；
- retraction 不创建 replacement，并使旧 item 不可消费；
- target item/source refs/version/proposal 漂移全部 fail closed；
- 已投影版本在 repair commit 时旧 PG projection 立即不可搜索；
- 刷新成功恢复 hybrid 或 lexical-only；刷新失败保持不可检索；
- 未投影版本不被自动发布；
- 修复后旧单文档和多文档 context 被拒，新会话正常；
- 缺少 `collection_content_hash` 的旧 document context 被拒；
- 普通 Chat、Skill Chat、默认 Agent、文件 Chat 不受 context-hash 门影响；
- rule assets、rule collections、skill bindings 数量不变。

### 9.2 Frontend

- 分诊前不显示 repair editor；
- correction/citation/retraction 必须选择一个自然语言结论；
- omission 不显示目标项；
- 每种模板只渲染需要的字段；
- 完整证据段落存在且无 quote truncation；
- creator 看不到 approve primary action；
- reviewer 恰好看到一个 primary action；
- revision 启用后显示“修复处理中”，不自动显示“已关闭”；
- 无非终态 revision 时显示单一 primary action“完成此反馈”，仍有在途 revision 时不显示该动作；
- “再处理一个问题”是 secondary action，不与 primary action 形成按钮墙；
- 投影失败且 case 可完成时仍恰好只有一个 primary action，完成 case 不会隐藏或美化 Skill 失败状态；
- UI 不出现 `staged`、`capsule`、`stable_item_key`、hash 或结构块 ID；
- projection 四态文案准确；
- outdated / insufficient evidence / session drift 使用业务文案；
- 既有 document-grounded Chat 逐消息反馈、取消和证据卡回归通过。

### 9.3 Required commands

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=backend \
  backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_document_distillation_repair_service \
  backend.tests.unit.test_document_distillation_lifecycle_service \
  backend.tests.unit.test_document_distillation_skill_projection_service \
  backend.tests.unit.test_document_grounded_chat_service \
  backend.tests.unit.test_document_distillation_api -v

cd frontend
./node_modules/.bin/tsx src/lib/document-distillation-workbench.test.ts
./node_modules/.bin/tsx src/lib/document-distillation-lifecycle.test.ts
./node_modules/.bin/tsx src/lib/document-grounded-chat.test.ts
./node_modules/.bin/tsc --noEmit
npm run build

git diff --check
```

测试模块名以当前仓库实际文件为准；若拆分新增 focused repair-workspace 测试，必须同时保留上述既有回归。

## 10. Non-Goals

- 不新增独立 repair 页面或通用工单系统；
- 不自动调用 LLM 生成、审核或启用修复；
- 不根据反馈数量自动重新蒸馏；
- 不做整篇文档编辑器、PDF 标注器或任意划词工具；
- 不重写 PDF/OCR/结构切分引擎；
- 不调整 Chat / Skill 检索公式、embedding、reranker 或精准度门；
- 不做跨文档冲突修复；
- 不把多文档 Chat、Skill 或默认 Agent 的反馈直接接入本期 repair；
- 不新增临床签核、hard finding、rule publish 或 runtime rule mutation；
- 不解决 omission 的语义级全局去重；
- 不将局部 repair 包装成整篇重新审核或临床发布。

## 11. Hard Stops

出现任一情况立即停止，不得以“后续人工会发现”放行：

- 前端可提交任意 quote/source ref 并进入 approved knowledge；
- bibliography、作者信息、参考文献、页眉页脚或不安全结构块可被选为证据；
- case 有多个 item 时服务端静默取第一个；
- case 被撤回、改分诊或关闭后，旧 revision 仍可通过任一兼容 API 写知识；
- 缺少 triage token 的 legacy revision 被兼容逻辑放行；
- 启用一个 revision 自动将整个 case 置为 resolved；
- case 仍有非终态 revision，或没有任何 activated revision 时仍可“完成此反馈”；
- 为了关闭 case 而自动 reject / fail 尚未处理的 revision；
- 创建人可以批准自己的 revision；
- 一个 revision 同时修改多个知识项；
- 没有可靠证据仍能 correction、citation 或 omission；
- retraction 通过普通 `blocked` 状态伪装，旧知识仍可消费；
- UI 继续要求用户手动执行 approve -> stage -> knowledge review -> activate；
- repair commit 后 Skill 仍可检索旧 projection；
- projection 刷新失败被包装为全部成功；
- 旧 Chat 会话在知识变更后静默混用新旧内容；
- retrieval / answer 问题被自动修改成知识 repair；
- 自动重蒸馏、自动模型修复或检索调参被带入本期；
- 普通 Chat、Skill Chat、默认 Agent或文件 Chat 的路由/渲染发生回归；
- committed 报告包含原文、描述性 section、绝对路径、API base 或 secret。

## 12. Exit Criteria

本期仅在以下条件全部满足时完成：

1. 管理员能在现有工作台内把反馈分到四个清晰方向；
2. 非知识问题不产生任何知识写入；
3. correction、citation、omission、retraction 四条路径均可操作；
4. repair 只能使用服务端从当前版本解析的可信证据；
5. 一个 revision 只处理一个明确知识项；
6. case 撤回、改分诊或关闭后，任何在途 revision 都不能继续写知识；
7. 同一 case 的多个 revision 可被逐个创建、独立复核和启用，先启用一个不会冻结其余修复；
8. 启用 revision 不自动完成 case；只有至少一个 revision 已启用且无在途 revision 时，管理员才能显式“完成此反馈”；
9. 创建人提交、另一名管理员一次批准并启用，独立性真实生效；
10. 后台复用现有 staged review / capsule review / activation，不在 UI 暴露内部状态机；
11. retraction 能在无 replacement 时安全停止旧知识消费；
12. repair 激活更新 collection/version hash，旧文档 Chat 会话 fail closed；
13. 已存在 Skill 投影不会继续提供旧知识；刷新失败时安全不可用或诚实降级；
14. 未发布版本不会被 repair 自动发布到 Skill；
15. 完整原文默认可见，引用可核对，界面没有按钮墙和技术术语；
16. 所有 required tests、tsc、production build 和 diff check 通过；
17. closeout 明确本期不证明整篇蒸馏完整性、检索精准度、跨文档修复、临床签核或医院生产就绪。

## 13. 本期之后

只有真实使用中出现明确需求时再分别规划：

- 将 Skill / 多文档 / 默认 Agent 的反馈安全绑定回来源文档；
- 受控的 AI 修复建议预填（仍不得自动提交、审核或启用）；
- 重新蒸馏任务队列与版本升级体验；
- 语义级 omission 去重；
- 经用户明确批准后的检索精准度评测。

这些都不是本期开发前置。

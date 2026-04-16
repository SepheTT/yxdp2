# Skill 平台能力开放与 UI 补齐计划（2026-04-04）

## 1. 背景与目标

这份计划基于当前代码现状整理，目标不是“发明新能力”，而是把平台已经具备、但尚未通过创建页 / 编辑器 / 运行页放开的能力分批开放出来，并避免引入“可配置但不生效”的假入口。

本期聚焦三类事情：

1. 打开已经是后端真源的配置能力
2. 补齐已经部分存在、但缺少运行页闭环的能力
3. 明确哪些字段当前应暂缓，不要过早表单化

核心原则：

- 优先做“后端已支持、前端只差入口”的能力
- 对“后端尚未完整承接”的能力，只做只读提示或暂缓，不做误导性可编辑入口
- 保存时必须 merge 完整 `skill_config`，不能覆盖未开放字段

## 2. 当前能力盘点结论

### 2.1 已经是平台真能力，但没放开

- `skill_scope`
- `capability_type`
- `required_case_views`
- `required_assets`
- `derived_views.optional_views`
- `derived_views.required_local_views`

这些能力都已被后端 schema / normalize / runtime 消费链路支持，不应继续停留在“隐藏能力”状态。

### 2.2 已有部分 UI，但闭环没做完

- `needs_rule_selector`
- `needs_kb_selector`
- `needs_data_source`
- case path `rule_scope`
- case path `kb_scope`
- 普通编辑器里的 `data_source` 资源管理

这些能力里，优先级最高的是 case path `rule selector`，因为后端已经能承接 `rule_scope.collection_ids`。

### 2.3 当前不建议直接开放

- `ui_manifest`
- `evidence_policy`
- `clinical_domains`

这些字段虽然已存在于 `skill_config` normalize 流程中，但当前缺少稳定且明确的产品消费方。此时开放 UI 容易制造“可改但不生效”的假能力。

## 3. 总体推进顺序

推荐顺序：

1. Phase 1：开放 Skill 元数据真源
2. Phase 2：新增统一 `Skill Config` 面板
3. Phase 3：补齐资源管理中的 `data_source` 入口
4. Phase 4：补 case path 运行页闭环，优先 `rule selector`
5. Phase 5：明确暂缓项，不做伪配置入口

原因：

- `skill_scope` / `capability_type` 是所有 case/general 分流和运行页展示的源头
- `required_case_views` / `required_assets` / `derived_views` 是 skill 依赖声明层，必须先于运行页 selector 完整开放
- `rule selector` 是当前最接近“补 UI 即可真正生效”的运行页能力
- `kb selector` 和 general path selector 尚未完全闭环，不适合先把 UI 做成可交互

## 4. Phase 1：开放 Skill 元数据真源

### 4.1 目标

让普通 Prompt 新建页与现有 Skill 编辑页都能显式管理：

- `skill_scope`
- `capability_type`

### 4.2 关键改动

#### 前端 API / 类型

修改：

- `frontend/src/lib/api.ts`

新增或扩展：

- `CreateSkillPayload` 支持：
  - `skill_scope?: "case" | "general"`
  - `capability_type?: string | null`
- `updateSkillMeta()` payload 支持：
  - `skill_scope?: "case" | "general"`
  - `capability_type?: string | null`

#### 后端 PATCH 能力补齐（必做）

修改：

- `backend/app/api/v1/skill_test.py`

当前 `PATCH /skill-editor/{skillId}` 只接受：

- `skill_name`
- `skill_category`

本期必须扩展为同时支持：

- `skill_scope`
- `capability_type`

具体要求：

- `UpdateSkillRequest` 增加：
  - `skill_scope: Optional[Literal["case", "general"]]`
  - `capability_type: Optional[str]`
- PATCH handler 中把这两个字段纳入 `UPDATE skills SET ...`
- `skill_scope` 更新时需沿用现有 normalize / infer 语义：
  - 输入若为显式 `case/general`，按显式值保存
  - 非法值直接 422
- `capability_type` 更新时沿用 `normalize_capability_type()` 的语义

说明：

- `POST /skills` 的后端 schema `CreateSkillRequest` 已支持 `skill_scope` / `capability_type`
- 因此创建链路本期主要缺前端 `CreateSkillPayload` 类型与创建页传参
- 不是必须改 `POST /skills` endpoint 本身

#### Prompt 新建页

修改：

- `frontend/src/app/(admin)/skill-studio/prompt/page.tsx`

新增“基础配置”区：

- `skill_scope` 下拉：
  - `case`
  - `general`
- `capability_type` 输入框

默认策略：

- 若 `execution_profile === "general_flexible"`，默认 `skill_scope = "general"`
- 若未来允许在新建页切换 profile，则：
  - `medical_strict -> case`
  - `general_flexible -> general`
- 若用户手动改 `skill_scope`，以后续用户选择为准，不再被 profile 强制改写

创建 skill 时：

- `createSkill()` payload 显式带上 `skill_scope`
- `createSkill()` payload 显式带上 `capability_type`

#### Skill 编辑页

修改：

- `frontend/src/components/skill-editor/SkillEditorPage.tsx`
- 可能需要同步 `EditorHeader.tsx`

新增“Skill 基础信息”编辑区：

- `skill_name`
- `skill_scope`
- `capability_type`

保存策略：

- 名称、scope、capability_type 走 `updateSkillMeta()`
- 版本配置继续走 `createSkillVersion()`
- 避免把 meta 字段误塞进 version payload

保存顺序必须明确为串行：

1. 先 `await updateSkillMeta(...)`
2. 再 `await createSkillVersion(...)`

不能并行，也不能倒序。

原因：

- `createSkillVersion()` 内部的 `normalize_skill_config(skill_scope, ...)` 读取的是 `skills` 表当前最新的 `skill_scope`
- 如果用户同时修改了 `skill_scope` 和 `skill_config`
- 而保存顺序写成“先 POST version，再 PATCH meta”
- 则 normalize 会基于旧 scope 执行，产生与 UI 预期不一致的结果

本期要求：

- 只要 `skill_scope` / `capability_type` / `skill_name` 任一发生变化，先保存 meta
- meta 保存成功后，才允许创建新 version

#### capability_type 输入形态

默认采用：

- 可输入的 combobox / suggestion 输入框

而不是纯自由文本输入框。

原因：

- 后端当前不做枚举校验，只有截断 normalize
- 但运行时规则匹配会使用 `capability_type`
- 完全自由输入容易产生拼写错误，导致规则集匹配不到

建议数据源：

- 优先从现有规则集 / 规则卡中出现过的 `capability_type` 去重生成建议列表
- 若当前没有稳定列表接口，先允许自由输入，但保留 suggestion 扩展位

### 4.3 验收标准

- 新建 Prompt skill 时可显式创建 `case` skill
- 新建 Prompt skill 时可显式设置 `capability_type`
- 编辑已有 skill 时能修改 `skill_scope` 与 `capability_type`
- 修改后 reload，运行页和编辑器均能读到最新值

## 5. Phase 2：新增统一 Skill Config 面板

### 5.1 目标

把现在还未开放的 `skill_config` 真能力集中放到一个独立面板中，和 `RunContractPanel` 区分开：

- `RunContractPanel` 负责“运行契约”
- 新 `SkillConfigPanel` 负责“依赖声明层”

### 5.2 新面板内容

建议新增组件：

- `frontend/src/components/skill-editor/SkillConfigPanel.tsx`

面板分三组。

#### A. 病例底座依赖

字段：

- `required_case_views`

UI：

- 多选 checkbox

候选项固定：

- `patient_facts`
- `clinical_typing`
- `missing_critical_info`

规则：

- `general` scope 下隐藏
- `general` scope 保存时强制为空数组
- `case` scope 下可编辑

#### B. 资源依赖

字段：

- `required_assets`

UI：

- 多选 checkbox

候选项固定：

- `reference_kb`
- `rule_assets`
- `data_source`

规则：

- 仅声明 skill 运行时依赖哪些资源类型
- 不代表用户运行时一定必须手选
- 不自动同步强改 `run_contract`

说明文案必须明确区分两层语义：

- `required_assets`：skill 依赖什么资源类型
- `run_contract.*selector`：运行页是否需要展示选择器

#### C. 草案增强 / 派生视图

字段：

- `derived_views.enabled`
- `derived_views.optional_views`
- `derived_views.required_local_views`

UI：

- 总开关
- `optional_views` 多选
- `required_local_views` 多选

候选项固定：

- `medication_timeline_draft`
- `risk_event_draft`
- `clinical_phase_draft`

规则：

- `persistence` 固定为 `run_local`，不开放编辑
- 同一 view 不允许同时出现在 optional 和 required 中
- 冲突处理：若用户把某项加入 required_local_views，则自动从 optional_views 中移除
- 关闭 `enabled` 时，不清空已选项，但保存结果以 `enabled=false` 提交
- reducer 必须保证双向互斥：
  - 更新 `required_local_views` 时移除 `optional_views` 中的重复项
  - 更新 `optional_views` 时也要移除 `required_local_views` 中的重复项

### 5.3 状态模型改造

修改：

- `frontend/src/components/skill-editor/types.ts`
- `frontend/src/components/skill-editor/useSkillEditorState.ts`

要求：

- `EditorDraft` 中显式保留：
  - `required_case_views`
  - `required_assets`
  - `derived_views`
  - `run_contract`
  - `_rawSkillConfig`
- 从 `SkillVersion.skill_config` hydrate draft 时，要把已开放字段拆出来
- 保存时必须 merge 回完整 `skill_config`
- 未开放字段必须透传保留，尤其不能丢：
  - `ui_manifest`
  - `evidence_policy`
  - `clinical_domains`
  - 其它 passthrough 字段

`versionToEditorDraft()` 的 hydration 默认值也必须写死：

- `required_case_views`
  - 从 `rawSkillConfig.required_case_views` 读取
  - 非数组或缺失时默认为 `[]`
- `required_assets`
  - 从 `rawSkillConfig.required_assets` 读取
  - 非数组或缺失时默认为 `[]`
- `derived_views`
  - 从 `rawSkillConfig.derived_views` 读取
  - 缺失时默认结构必须完整，至少包含：
    - `enabled: false`
    - `optional_views: []`
    - `required_local_views: []`
    - `persistence: "run_local"`
- `run_contract`
  - 继续按当前布尔字段展开
  - 缺失字段按 `false` 处理

`editorDraftToPayload()` 的目标结构必须显式写死为：

```ts
skill_config: {
  ...draft._rawSkillConfig,
  run_contract: { ...draft.run_contract },
  required_case_views: draft.required_case_views,
  required_assets: draft.required_assets,
  derived_views: draft.derived_views,
}
```

原因：

- 当前实现只覆盖 `run_contract`
- 若 Phase 2 新增字段不显式 merge，会出现 silent overwrite
- 用户修改后保存成功，但 reload 时会被 `_rawSkillConfig` 中旧值覆盖回去
- spread 顺序不能反：
  - 必须先 `...draft._rawSkillConfig`
  - 再显式覆盖 `run_contract` / `required_case_views` / `required_assets` / `derived_views`

建议新增 reducer action：

- `SET_REQUIRED_CASE_VIEWS`
- `SET_REQUIRED_ASSETS`
- `SET_DERIVED_VIEWS`

如果实现更顺手，也可以用一个 `SET_SKILL_CONFIG_PARTIAL`，但必须保证 reducer 可读性，避免所有逻辑都退化成大对象覆盖。

### 5.4 页面集成

修改：

- `frontend/src/components/skill-editor/SkillEditorPage.tsx`

右侧配置区建议顺序：

1. Skill 基础信息
2. `RunContractPanel`
3. `SkillConfigPanel`
4. 测试运行

如果布局拥挤，也可改为：

- `RunContractPanel` 与 `SkillConfigPanel` 合并为一个“运行与依赖配置”卡片，分两个小节

#### skill_scope 切换联动规则

这是本期必须显式处理的高风险路径。

原因：

- 后端 `normalize_skill_config(skill_scope, ...)` 会根据 `skill_scope` 强制改写部分字段
- 例如：
  - `general -> required_case_views = []`
  - `general -> run_contract.needs_case = false`
  - `general -> run_contract.supports_case_upload = false`
  - `case -> run_contract.needs_case = true`

前端不能让用户在 UI 中看到一套值、保存后被后端静默改成另一套值。

处理策略：

- 当 `skill_scope` 从 `general` 切到 `case` 时：
  - 立即把 draft 中 `run_contract` 调整为 case 合法态
  - 至少保证 `needs_case = true`
  - 其它字段按 `createDefaultRunContract("case")` 与当前值 merge
- 当 `skill_scope` 从 `case` 切到 `general` 时：
  - 立即把 `required_case_views` 清空
  - 立即把 `run_contract` 调整为 general 合法态
  - 至少保证：
    - `needs_case = false`
    - `supports_case_upload = false`
- 若不想自动改值，则必须在 UI 中明确提示“保存后这些字段会被按 scope 归一化”

本计划默认采用前者：

- 前端立即联动更新 draft，避免保存前后值不一致

### 5.5 验收标准

- case skill 可配置 `required_case_views`
- general skill 不显示 `required_case_views`
- 可配置 `required_assets`
- 可配置 `derived_views`
- reload 后 round-trip 正常
- 保存不会覆盖 `skill_config` 中未开放字段

## 6. Phase 3：补齐资源管理中的 data_source 入口

### 6.1 目标

让普通编辑器不再落后于 AI Create 流程，至少具备“能看懂 data_source，且能管理其入口”的体验。

### 6.2 当前限制

现有普通资源面板：

- `reference` / `sample` 可绑定
- `data_source` 只读展示已有数据表
- 没有新增入口

而 AI Create 已支持：

- `reference`
- `data_source`
- `sample`

### 6.3 推荐实现策略

优先采用分两步策略，降低一次性改造风险。

#### Step A：先补能力识别与入口占位

修改：

- `frontend/src/components/skill-editor/SkillResourcePanel.tsx`

增加 data_source 管理动作区：

- 若已有稳定导入链路：
  - 显示“添加数据源”
- 若当前尚无可复用导入 API：
  - 显示“去 AI Create / 专用导入入口配置”

目标不是先把上传流程全复制进普通编辑器，而是先避免“资源面板里完全没有 data_source 管理语义”。

#### Step B：统一导入体验

若后端已存在稳定的数据源导入接口，则：

- 复用 `EnhancedFilePicker`
- 支持选择/上传：
  - CSV
  - TSV
  - XLSX
- 成功后刷新“数据表”列表

明确约束：

- `data_source` 不走 `skill_kb_bindings`
- `data_source` 仍然使用 `skill_data_tables` 这条链路

Step B 的触发标准必须明确：

- 当存在一个可被普通编辑器直接调用、且能把 CSV / TSV / XLSX 导入为 `skill_data_tables` 的稳定 API 后，再把完整导入流迁入普通编辑器
- 在此之前，Step A 只能作为临时过渡方案，不能视为终态

### 6.4 验收标准

- 普通编辑器中能明确看出 `data_source` 是一类一等资源
- 若已有导入能力，可在资源面板完成新增
- 若导入能力暂未统一，用户至少能通过明确入口进入正确流程，而不是被困在只读列表中

## 7. Phase 4：运行页闭环，优先 case path

### 7.1 Phase 4A：case path 规则集选择器

### 目标

打通第一个真正可用的运行时 selector 闭环。

### 修改范围

- `frontend/src/components/skill-run/UnifiedSkillRunPage.tsx`
- 必须新增：
  - 规则集列表 API
  - 简单选择组件
  - payload 类型扩展

### 显示条件

仅在以下条件全部满足时显示：

- `config.skill_scope === "case"`
- `run_contract.needs_rule_selector === true`

### 提交行为

提交 payload 时写入：

- `rule_scope.collection_ids`

前端 API 与类型必须同步补齐：

- `frontend/src/lib/api.ts`

新增：

- 规则集列表类型，例如：
  - `RuleCollectionOption`
- 规则集列表请求函数，例如：
  - `listRuleCollections(params)`

规则集数据源默认采用现有后端接口：

- `GET /rule-assets/collections`

当前阶段不要求先新增后端 filter 参数，前端先基于返回结果做过滤：

- 只保留 `scope === "case"` 的 collection
- 若当前 skill 有 `capability_type`，优先显示：
  - `collection.capability_type === 当前 capability_type`
  - 或 `collection.capability_type` 为空的通用 collection

若后续 collection 数量增长导致前端过滤成本或体验不可接受，再单独立项为后端增加 filter 参数。

确保运行页提交类型已支持：

- `SkillRunCreatePayload.rule_scope?: { collection_ids?: string[] }`

`UnifiedSkillRunPage.tsx` 中需要新增：

- 选中的规则集状态
- 规则集列表加载逻辑
- `buildCasePayload()` 中合入 `rule_scope`

### 默认策略

若用户未选择任何规则集：

- 默认允许提交
- 后端按现有 capability_type 默认规则解析兜底

原因：

- 这与当前后端 `resolve_rule_assets()` 的默认能力更匹配
- 可以避免把运行页做成“未选规则集就完全不可运行”

### 验收标准

- case skill 且 `needs_rule_selector=true` 时能看到规则集选择区
- 选中规则集后提交 payload 带 `rule_scope.collection_ids`
- 不选规则集仍可运行，并由后端默认兜底

### 7.2 Phase 4B：case path 知识库选择器

### 目标

本阶段不做真正可用的 selector，只做说明态。

### 原因

当前后端仍按 `skill_kb_bindings` 解析 `reference_kb`，`kb_scope.collection_ids` 还只是请求快照，并未真正用于 enforcement。

### UI 行为

当满足：

- `config.skill_scope === "case"`
- `run_contract.needs_kb_selector === true`

显示：

- 当前 skill 需要知识库
- 当前版本主要仍按 skill 已绑定知识库运行
- 后续版本才会支持按 collection 精确选择

明确不做：

- 可交互的 collection selector
- 会让用户误以为已生效的 dropdown/multi-select

### 7.3 Phase 4C：general path selector

本计划明确排除：

- `kb_scope`
- `rule_scope`
- `data_source_scope`

在 general `/skill-runs` 运行页的交互式 selector

原因：

- 后端当前明确不支持这几类 runtime scope
- 现在做 UI 会制造错误预期

## 8. Phase 5：暂缓项管理

以下字段当前不纳入可编辑 UI：

- `ui_manifest`
- `evidence_policy`
- `clinical_domains`

处理原则：

- 在 state 层和保存逻辑中完整保留
- 不在编辑器中开放表单控件
- 如有需要，可在调试面板中只读展示原始 JSON，但不作为常规用户入口

只有在出现明确消费方后再开放：

- `ui_manifest`
  - 运行页或技能卡片开始真正消费 display_name / badges / empty_state_hint
- `evidence_policy`
  - 推理链路开始稳定消费 priority 顺序
- `clinical_domains`
  - 出现基于 domain 的平台侧检索、推荐或过滤逻辑

## 9. 推荐 PR 切分

### PR-1：Skill 元数据入口开放

范围：

- `frontend/src/lib/api.ts`
- `frontend/src/app/(admin)/skill-studio/prompt/page.tsx`
- `frontend/src/components/skill-editor/SkillEditorPage.tsx`
- `backend/app/api/v1/skill_test.py` 中 `UpdateSkillRequest` 扩展与 PATCH handler 更新（必做）

交付：

- 可创建/编辑 `skill_scope`
- 可创建/编辑 `capability_type`

### PR-2a：Skill Config 类型与状态层

范围：

- `types.ts`
- `useSkillEditorState.ts`

交付：

- `EditorDraft` 扩展：
  - `required_case_views`
  - `required_assets`
  - `derived_views`
- `versionToEditorDraft()` hydration
- `editorDraftToPayload()` merge
- reducer actions
- `skill_scope` 切换时的状态联动

### PR-2b：Skill Config 面板与页面集成

范围：

- 新增 `SkillConfigPanel.tsx`
- `SkillEditorPage.tsx`

交付：

- `required_case_views`
- `required_assets`
- `derived_views`

### PR-3：普通编辑器中的 data_source 入口

范围：

- `SkillResourcePanel.tsx`
- 如需复用则包含 `EnhancedFilePicker.tsx`

交付：

- data_source 资源语义在普通编辑器中可见
- 至少有明确管理入口

### PR-4：case path rule selector

范围：

- `UnifiedSkillRunPage.tsx`
- `frontend/src/lib/api.ts` 中新增 `listRuleCollections()`
- 规则集列表类型与 payload 类型扩展

交付：

- 运行页规则集选择器
- payload 中带 `rule_scope.collection_ids`

### PR-5：case path kb selector 说明态

范围：

- `UnifiedSkillRunPage.tsx`

交付：

- 显示“需要 KB，但当前仍以 skill 绑定 KB 为主”的说明态

## 10. 测试计划

### 10.1 前端类型与 API 测试

- `CreateSkillPayload` 可传 `skill_scope`
- `CreateSkillPayload` 可传 `capability_type`
- `updateSkillMeta` 可传 `skill_scope`
- `updateSkillMeta` 可传 `capability_type`

### 10.2 编辑器状态测试

- `version -> draft` 能正确 hydrate：
  - `required_case_views`
  - `required_assets`
  - `derived_views`
- `draft -> payload` 能正确 merge 回完整 `skill_config`
- 未开放字段不会丢失
- `general` scope 下 `required_case_views` 为空
- `derived_views.required_local_views` 与 `optional_views` 冲突时自动去重
- `skill_scope` 从 `general -> case` 时：
  - `run_contract.needs_case` 立即联动为 `true`
  - `required_case_views` 进入可编辑态
- `skill_scope` 从 `case -> general` 时：
  - `required_case_views` 被清空
  - `run_contract.needs_case` 立即联动为 `false`
  - `supports_case_upload` 立即联动为 `false`

### 10.3 UI 组件测试

- `SkillConfigPanel`
  - case scope 显示病例底座依赖
  - general scope 隐藏病例底座依赖
  - 可编辑资源依赖
  - 可编辑派生视图
- `UnifiedSkillRunPage`
  - case skill + `needs_rule_selector` 时显示规则集选择器
  - 选中规则集后 payload 包含 `rule_scope.collection_ids`
  - `needs_kb_selector` 时仅显示说明，不显示伪 selector
  - general skill 不显示 case selector

### 10.4 手动验收

#### 场景 A：新建病历质控 skill

- 新建 Prompt skill
- 设置：
  - `skill_scope = case`
  - `capability_type = chart_qc`
- 在 `Skill Config` 中选择：
  - `required_case_views = ["patient_facts", "clinical_typing", "missing_critical_info"]`
  - `required_assets = ["rule_assets", "reference_kb"]`
  - `derived_views.enabled = true`
  - `optional_views = ["clinical_phase_draft"]`
- 保存并 reload，配置完整保留

#### 场景 B：新建 general data_source skill

- 新建 Prompt skill
- 设置：
  - `skill_scope = general`
  - `capability_type = directory_query`
- `required_case_views` 不显示
- `required_assets` 可选 `data_source`
- 资源面板可见数据表管理入口

#### 场景 C：运行 case skill

- 运行页显示依赖摘要
- 若 `needs_rule_selector=true`，可选择规则集
- 提交后 run 创建成功

#### 场景 D：运行 case skill 且 `needs_kb_selector=true`

- 运行页显示说明态
- 不出现可交互但不生效的 KB selector

#### 场景 E：skill_scope 切换

- 打开一个已有 `general` skill
- 切换到 `case`
- 确认：
  - `RunContractPanel` 中 `needs_case` 已联动更新
  - `required_case_views` 区域出现且可编辑
- 保存后 reload，值保持一致

- 打开一个已有 `case` skill
- 切换到 `general`
- 确认：
  - `required_case_views` 被清空并隐藏
  - `supports_case_upload` 不再处于 case 态
- 保存后 reload，值保持一致

## 11. 风险与边界

### 风险 1：把 `required_assets` 和 `run_contract` 混成一层语义

规避：

- UI 文案必须区分：
  - “Skill 依赖哪些资源”
  - “运行时是否需要用户选择”

### 风险 2：开放字段时覆盖未开放字段

规避：

- 始终保留 `_rawSkillConfig`
- 保存时 merge，而不是重建整棵 `skill_config`

### 风险 3：把 `needs_kb_selector` 做成假交互

规避：

- 在后端真正 enforcement 前，只做说明态

### 风险 4：普通编辑器强行复制 AI Create 的 data_source 导入流程

规避：

- 先做能力可见性和入口统一
- 确认稳定导入 API 后再完整迁移

## 12. 默认决策

- `skill_scope` / `capability_type` 本期必须开放
- `required_case_views` / `required_assets` / `derived_views` 本期必须开放
- case path `rule selector` 本期开放
- case path `kb selector` 本期不做假交互，只做说明态
- general path selector 本期明确不做
- `skill_scope` 切换时前端立即联动 draft，不依赖保存后由后端静默归一化
- `ui_manifest` / `evidence_policy` / `clinical_domains` 本期不开放编辑 UI，但保存时必须完整保留

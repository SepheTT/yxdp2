# Skill 类型实现计划（v7）— 统一双入口 + 标准导入 + 文档输出展示

## 本轮范围

这份方案分两层：
1. **全局层**：冻结 skill 的统一双入口模型，让 skill 既可以直接点击图标启动，也可以在对话中调用
2. **本轮交付层**：优先落地 `job` 型 skill 所需能力，包括：
   - **类型二：病历质控标准导入**，把外部标准文件导入为 chart skill 的 `reasoning_units / checkpoints`
   - **类型三/四：summary / education 输出展示**，把运行期已经产出的 `platform_document_outputs` 接到 review detail 页

本轮明确**不做**：
- Excel / PDF 直读导入
- 确定性规则引擎
- Word / PDF 导出
- 文档模板系统
- 统一 `skill_session` 后端实体
- skill 类型显式建模（如 `skill_kind`）

---

## 冻结决策

### D0：业务 skill 类型与交互模式分离

**决策**：不要把“脑卒中用药点评 / 病历质控 / 监护计划 / 翻译 / PPT 创作”直接建模成系统级 UI 类型；系统只新增一个轻量的前端启动契约 `launch_contract`，并明确 skill 统一支持“双入口”。

新增 UI 合约：

```typescript
type LaunchContract =
  | {
      mode: "job";
      entry_label: string;
      result_surface: "review_detail" | "artifact_preview";
      supports_inline_edit: boolean;
      export_formats: string[];
      history_mode: "runs";
    }
  | {
      mode: "chat";
      entry_label: string;
      result_surface: "chat_session";
      supports_inline_edit: false;
      export_formats: [];
      history_mode: "session";
    }
  | {
      mode: "workspace";
      entry_label: string;
      result_surface: "workspace_editor";
      supports_inline_edit: true;
      export_formats: string[];
      history_mode: "session";
    };
```

合法组合矩阵：
- `job -> review_detail | artifact_preview`
- `chat -> chat_session`
- `workspace -> workspace_editor`

非法组合处理：
- 后端 metadata 校验时直接 reject
- 老 skill 推断出的 contract 若出现非法组合，回退为 `job + review_detail` 并记录 warning

字段说明：
- `supports_inline_edit`、`export_formats`：v1 为保留字段，本轮仅 `workspace` 和部分 `job + artifact_preview` 读取；其他场景前端忽略
- `history_mode="runs"`：每次启动产生独立 run，适用于点评、质控、文档生成
- `history_mode="session"`：围绕同一会话或工作台连续操作，适用于 chat、workspace

映射规则：
- 脑卒中用药点评：`job + review_detail`
- 病历质控：`job + review_detail`
- 监护计划生成：`job + artifact_preview`
- 翻译：`chat + chat_session`
- PPT / DOCX 反复修改：`workspace + workspace_editor`

双入口约定：
- **直达入口**：从“技能中心 / 我的技能”点击 skill 卡片主 CTA，直接进入该 skill 的主工作界面
- **对话入口**：从 chat 中选择或触发 skill，由 chat 负责发起，但最终仍落到该 skill 的主工作界面

对话入口下的行为：
- `job`：chat 中显示运行卡片，点击进入 run / result 页面
- `chat`：直接在 chat 中继续完成
- `workspace`：chat 中显示“已打开工作台”，跳转到文件工作台

这样做的原因：
- 业务种类会继续扩展，但交互形态高度收敛
- 直接按“4 种 skill 类型”做系统分支，后续会不断膨胀
- 当前代码里已经分别存在 run page、chat、artifact/workspace 能力，差的是统一入口和契约，而不是新的运行引擎
- chat 很适合做统一调度入口，但不适合承接所有 skill 的完整工作过程

### D1：Skill 类型仍是隐式模式，不新增 `skill_kind`

**决策**：4 种 skill 类型继续由 authoring preset + runtime pattern 组合表达，不引入新的系统级强类型字段。

理由：
- 当前 `capability_type`、`execution_profile`、`reasoning_schema` 已经承担了运行路由职责
- 4 种类型的差异主要在 authoring 和结果呈现，不在底层 runtime 引擎
- 现在引入强类型会把创建入口、列表筛选、发布校验都做成硬分支，复杂度过早上升

识别方式维持为：
- 类型一（用药点评）：`reasoning_units` 中以 `review` unit 为主，checkpoint 来源为手工/草稿生成
- 类型二（规则质控）：`reasoning_units` 中以 `review` unit 为主，checkpoint 来源为标准导入
- 类型三/四（文档输出）：`reasoning_units` 中包含 `summary` / `education` unit
- 对话型 / 文件工作台型：由 `launch_contract.mode` 决定入口形态，不靠 `skill_kind` 决定

后续升级触发条件：
- 若 `launch_contract` 推断规则超过 3 层条件分支
- 或同一 skill 在 2 个以上入口推断不一致
- 或新增类型使“隐式推断”需要跨 3 个以上字段联判

满足上述任一条件时，下一阶段考虑引入显式 `skill_kind`

### D2：类型二的执行仍是 platform reasoning，不是确定性规则引擎

**决策**：标准导入只改变 checkpoint 的创建方式，不改变运行时执行路径。导入后的 skill 仍由 `run_reasoning_units` 执行。

这意味着：
- 导入标准的本质是 **authoring 便捷化**，不是新的引擎
- 判定结果仍有 LLM 波动，参见 `tasks/reasoning-unit-stability-issues.md`
- “规则引擎”“自动判定器”这类文案本轮不使用，统一使用“标准导入”“质控标准导入”
- 前端展示 imported 质控结果时，要增加“LLM 辅助判定”标识，避免用户误认为是确定性规则命中

### D3：导入源改为“结构化 Markdown 优先，JSON 兼容”

**决策**：本轮导入层不再把输入源写死为 JSON。

支持两种输入源：
- **Markdown DSL v1**：主路径，面向人工维护
- **JSON v1**：兼容路径，面向已有结构化数据

后端统一先解析为一个中间结构，再进入 preview / confirm：

```typescript
type NormalizedImportPayload = {
  standard_name: string;
  source_format: "markdown" | "json";
  categories: Array<{
    category: string;
    explicit_roles?: string[];
    checkpoints: Array<{
      id: string;
      check: string;
      severity: string;
      rule_ref?: string;
      reference?: string;
      source_line_no?: number;
    }>;
  }>;
};
```

前端行为：
- 上传 `.md` 或 `.json`
- 前端读取文件文本后，将 `source_format + content + file_name` 发给 preview / confirm API
- 不使用 multipart，不在后端引入新的文件暂存流程

### D4：Checkpoint Schema v1.1 + unit 级导入元数据

checkpoint 扩展为：

```typescript
type Checkpoint = {
  id: string;
  check: string;
  severity: string;
  source: "inline" | "library" | "imported";
  rule_ref: string;
  reference?: string;
};
```

新增 unit 级导入元数据：

```typescript
type ReasoningUnitImportMeta = {
  import_kind: "quality_standard";
  standard_name: string;
  standard_key: string;
  import_batch_id: string;
  source_format: "markdown" | "json";
  category: string;
  replace_key: string;
};
```

约定：
- `source="imported"` 表示该 checkpoint 来自标准导入
- `rule_ref` 继续用于 citation registry 直连
- `reference` 表示条款位置，如“第三章第一节第2条”
- `import_meta` 挂在 unit 上，不在每个 checkpoint 上重复存 `standard_name`
- `standard_key` 为 `standard_name` 归一化后的 slug/key，去掉换行与保留分隔符
- `replace_key = "quality_standard::{standard_key}::{category}"`，用于后续“替换该标准”

checkpoint ID 规则：
- 优先沿用源规则编号，即 `rule_ref`
- 若 `rule_ref` 为空，则按 `imported_{category}_{index}` 自动生成
- 生成前先做规范化：去空格、统一大小写、替换非法字符
- 若与当前 schema 冲突，则追加稳定后缀，如 `__2`
- preview 必须返回 `id_conflicts` 与 `id_renamed`

### D5：重复导入 / 替换语义必须基于 `import_meta`，不能只靠名称猜测

**决策**：preview / confirm 的“追加 / 替换”判断依据是 unit 上的 `import_meta.replace_key`，不是单纯字符串模糊匹配。

规则：
- `append`：保留现有 unit，新导入 unit 追加进入 schema
- `replace_standard`：删除所有 `import_meta.standard_name == 当前 standard_name` 的 imported units，再写入新导入 units
- `replace_category`：只替换 `replace_key` 相同的 imported units

本轮 UI 只暴露两种用户可见选项：
- 追加
- 替换该标准

实现时：
- preview 返回是否存在同标准 imported units
- confirm 必须显式传 `conflict_strategy`
- 默认不做 silent replace

实现约束：
- replace 的实现方式是：**基于当前版本构建新的完整 reasoning_schema，再调用 `create_skill_version()` 创建新的 draft 版本**
- 绝不原地修改当前版本，也不删除旧版本
- published 版本始终保持可回看

### D6：category 到文书依赖的映射，要和当前 `section_schema` 联动校验

**决策**：保留静态中文类别别名表，但真正写入 `section_selectors` 时，必须与当前 skill 的 `section_schema` 做交集。

静态别名表：

```python
CATEGORY_ROLE_ALIASES = {
    "入院记录": ["admission_record", "history_and_physical"],
    "首次病程记录": ["initial_progress_note"],
    "日常病程记录": ["daily_progress_note"],
    "查房记录": ["attending_round_note"],
    "上级医师查房记录": ["attending_round_note"],
    "出院记录": ["discharge_summary"],
    "手术记录": ["procedure_note"],
    "医嘱单": ["orders"],
    "病案首页": ["cover_sheet", "administrative_summary"],
    "知情同意书": ["consent_form"],
    "护理记录": ["nursing_note"],
    "会诊记录": ["consultation_note"],
    "检查检验报告": ["diagnostic_report"],
}
```

导入时逻辑：
- 先拿到当前 skill 最新版本的 `section_schema`
- 提取其中真实可用的 `semantic_roles`
- `section_selectors` 只写入“别名表命中”且“当前 schema 真实存在”的角色
- 若 category 有别名但当前 schema 没有这些角色：
  - unit 仍创建
  - `section_selectors=[]`
  - preview 标 warning：`当前切分方案未覆盖该文书类型，请导入后手动补充；运行时将退化为读取全部病历文本，可能影响判定精度`
- 若 category 完全未知：
  - 同样创建 unit，`section_selectors=[]`
  - preview 标 warning：`未识别的文书类型；运行时将退化为读取全部病历文本，可能影响判定精度`

这样可以避免运行期因为 role 映射不到当前 `section_schema` 而回退成“整份病历全读”。

### D7：`rule_ref` / `reference` 必须透传到 runtime finding

**决策**：导入标准的 `rule_ref` 不能只存在于 authoring schema 中，必须传到 runtime finding，才能命中现有 citation registry shortcut。

具体要求：
- `run_reasoning_units` 在构造 finding 时，从 checkpoint 复制：
  - `rule_ref`
  - `reference`
  - `source`
- `_validate_completion -> _make_completion_finding` 这条补偿路径也必须复制：
  - `rule_ref`
  - `reference`
  - `source`
- `trigger_conditions[0]` 里也写入：
  - `rule_ref`
  - `reference`
  - `source`

目标：
- `retrieve_evidence` 可以沿用现有 `rule_ref direct match` 逻辑
- review detail 和报告后续也能看到 imported rule 的条款来源

说明：
- 当前 platform findings 在 `bind_evidence` 中仍是“KB evidence 补充而非强 gate”
- 本轮只做 evidence shortcut 打通，不改变 platform path 的总 gate 策略
- `rule_ref direct match` 依赖 skill 关联的 KB 已建立对应 `rule_citation_registry`
- 若 KB 中没有这些条款原文，即使 `rule_ref` 已透传，也不会命中 citation shortcut
- 此时系统退化为常规 KB 检索
- 本轮不要求“导入 checkpoint 时自动导入 citation registry”

### D8：`platform_document_outputs` API 返回 raw wrapper，不重新发明扁平 DTO

**决策**：review detail 接口直接返回运行期真实存储的 raw wrapper 结构，不新增二次变形 DTO。

返回结构冻结为：

```typescript
type PlatformDocumentOutput = {
  unit_name: string;
  unit_type: "summary" | "education";
  review_type: string;
  unit_idx: number;
  output: {
    title?: string;
    summary?: string;
    body?: string;
    key_points?: string[];
    safety_warnings?: string[];
    source_quotes?: string[];
    sections?: Array<{
      heading?: string;
      content?: string;
      evidence_quote?: string;
    }>;
    [key: string]: any;
  } | null;
  error?: string;
};
```

理由：
- 这就是 `run_reasoning_units` 当前真实写入 `analysis_result_json` 的结构
- `UnifiedSkillRunPage` 已经能读到 `analysis_result.platform_document_outputs`
- 直接复用 raw wrapper，比在 review detail 再造一层 DTO 更稳

**shared-safe 行为**：
- `platform_document_outputs` 在 shared-safe 视图下返回空列表
- 同时在 `to_shared_safe_detail()` 中明确清空该字段，避免遗漏

### D9：所有 skill 支持双入口，但只有一个主工作界面

**决策**：每个 skill 都支持两种进入方式：
- 直达入口
- 对话入口

但每个 skill 只有一个主工作界面，由 `launch_contract.mode` 决定。

直达入口跳转规则：
- `mode=job`：进入 `/skills/{skillId}/run`
- `mode=chat`：进入 `/chat/new?skill_id={skillId}`
- `mode=workspace`：进入 `/skills/{skillId}/workspace`

页面壳层：
- `job`：复用 `UnifiedSkillRunPage` 作为主壳层
- `chat`：复用现有 chat session
- `workspace`：复用 artifact / deep-agent 文件编辑能力，形成“文件工作台”

本轮目标：
- 先把 `launch_contract` 冻结并接到技能卡片跳转
- `job` 模式完整落地
- chat 入口本轮只冻结 contract 和分流目标，不改造完整 chat 内交互
- `workspace` 本轮只要求基础路由，不要求完成全部工作台细节

本轮最小交付：
- 技能卡片按 `launch_contract` 直达
- metadata API 返回合法 contract
- chat 侧暂不做完整的 mode 分流 UI，只保留后续接入点

---

## 全局约束

### 权限模型

- 只有 `skill owner`、具备编辑权限的协作者、admin 可以导入标准并创建 draft 版本
- viewer 只能预览 skill，不可导入标准

### 并发与一致性

- 导入始终生成新 draft 版本，因此不会破坏已发布版本
- preview 返回 `base_version_id`
- confirm 必须携带 `base_version_id`
- confirm 不依赖“当前最新版本”做比较，而是**直接以 `base_version_id` 指向的版本作为合并基线**
- 若 `base_version_id` 不存在或已删除，则返回错误并要求用户重新 preview
- 即使 preview 之后有人又创建了更新版本，confirm 仍基于用户看到的那一版构建新 draft，避免时间排序竞争

### 大小限制

- 单次导入上限：
  - `<= 50` 个 units
  - `<= 200` 个 checkpoints
  - 原始文件 `<= 1MB`
- 超限时 preview 直接返回错误，不进入 confirm

### 回滚路径

- 导入只会生成未发布 draft 版本
- 若导入结果不满意，直接删除该 draft 版本或不发布即可回滚
- 已发布版本与历史版本保持不变

---

## Markdown DSL v1 约定

### 推荐格式

```md
# 标准名称：山东省病历书写与管理基本规范 2020 版

## 入院记录
- [不合理] 规则0038｜主诉缺失
  引用：第三章第一节第2条
- [严重不合理] 规则0041｜现病史缺关键时间线
  引用：第三章第一节第5条

## 日常病程记录
- [需关注] 规则0102｜病程记录未体现病情变化
  引用：第四章第3条
```

### 解析规则

- `# 标准名称：...`：优先作为 `standard_name`
- `## 类别名`：一个 category，对应一个 imported review unit；为空则直接报格式错误
- `- [严重程度] 规则编号｜检查内容`：
  - `规则编号` 可选；缺失时 `rule_ref=""`
  - `｜` 或 `|` 前内容写入 `rule_ref`
  - `｜` 或 `|` 后内容写入 `check`
- 下一行若形如 `引用：...`，写入 `reference`
- `引用：...` 必须紧跟在 checkpoint 行后面，中间若有空行则忽略
- 合法 severity：
  - `不合理`
  - `严重不合理`
  - `需关注`
- severity 别名可归一化：
  - `严重`、`critical` -> `严重不合理`
  - `建议优化`、`提示`、`建议`、`medium` -> `需关注`
- 无法识别的 severity 直接报格式错误，不做静默降级
- 默认支持 `UTF-8` 与 `UTF-8 BOM`
- `GBK/GB18030` 作为 best-effort fallback；仍无法解码时返回“编码不支持，请转成 UTF-8 后重试”
- 不支持多级嵌套列表
- 不支持从自由 prose 自动抽取规则；不满足 DSL 的 markdown 在 preview 阶段直接报格式错误

severity 规范化约定：
- authoring / import / draft 生成统一使用：
  - `严重不合理`
  - `不合理`
  - `需关注`
- `_severity_to_risk` 映射保持：
  - `严重不合理` -> `high`
  - `不合理` -> `medium`
  - `需关注` -> `low`

---

## Phase 0：统一双入口

### 后端

在 `run-config-v2` 或等价 skill metadata 接口中返回 `launch_contract`。

兼容策略：
- 新 skill：authoring 时显式写入 `launch_contract`
- 老 skill：后端按已有字段推断默认值
  - 有 `summary / education` 且非 chat/workspace：默认 `job`
  - `runtime_mode=chat` 或同类能力：默认 `chat`
  - `runtime_mode=artifact_editor` / deep-agent 文件编辑类：默认 `workspace`

推断伪代码：

```python
if explicit_launch_contract:
    return validate(explicit_launch_contract)
if runtime_mode in {"chat"}:
    return chat_contract()
if runtime_mode in {"artifact_editor", "deep_agent_workspace"}:
    return workspace_contract()
if reasoning_schema contains summary/education units:
    return job_contract(result_surface="artifact_preview")
return job_contract(result_surface="review_detail")
```

### 前端

技能中心 / 我的技能页统一按 `launch_contract` 渲染卡片：
- 主按钮文案取 `entry_label`
- 卡片次级标签显示交互模式：
  - `分析生成`
  - `对话`
  - `文件工作台`
- 点击卡片主 CTA 直接进入 skill，不经过聊天总入口

chat 侧补一层 skill 发起能力：
- 本轮不做完整 mode 分流 UI
- 只在 contract 层预留“chat 可发起 skill”的能力
- 后续接入时：
  - `job`：显示运行卡片并跳转 run/result
  - `chat`：直接在 chat 中继续
  - `workspace`：显示“已打开工作台”并跳转 workspace

### 结果面约束

`job` 模式下的结果面只允许两种：
- `review_detail`
- `artifact_preview`

说明：
- 医疗点评、病历质控这类结构化审核结果继续走 `review_detail`
- 监护计划、宣教、总结类文档走 `artifact_preview`
- 不把所有东西都塞进聊天，也不把所有结果都退化成 artifact 面板

---

## Phase 1：标准导入解析层 + Preview

### 后端

新增统一导入入口：

**`POST /api/v1/chart-studio/{skill_id}/import-checkpoints`**

请求体：

```json
{
  "mode": "preview",
  "source_format": "markdown",
  "file_name": "shandong-chart-qc.md",
  "content": "# 标准名称：...\\n## 入院记录\\n- [不合理] 规则0038｜主诉缺失",
  "conflict_strategy": "append"
}
```

行为：
- 读取当前 skill 最新版本的：
  - `reasoning_schema_json`
  - `section_schema_json`
- 把输入源解析为 `NormalizedImportPayload`
- 执行 category-role 映射 + 当前 schema 交集校验
- 检查冲突并生成 preview

preview 返回：

```json
{
  "preview": {
    "base_version_id": "ver_current",
    "standard_name": "山东省病历书写与管理基本规范 2020 版",
    "source_format": "markdown",
    "units_to_create": 5,
    "checkpoints_to_create": 42,
    "existing_standard": true,
    "affected_unit_ids": ["unit_abc", "unit_def"],
    "id_conflicts": ["QC-001", "QC-015"],
    "id_renamed": {"QC-001": "imported_QC-001"},
    "unit_name_conflicts": {"入院记录": "入院记录（导入）"},
    "unmapped_categories": ["输血记录"],
    "warnings": [
      "输血记录：当前切分方案未覆盖该文书类型，请导入后手动补充"
    ]
  }
}
```

说明：
- `affected_unit_ids` 仅用于前端展示“哪些已有 imported units 会被替换/覆盖”，confirm 本身不直接依赖它

错误场景：
- markdown 不满足 DSL
- json 结构不满足 schema
- `standard_name` 缺失且无法从文件中推断
- 没有解析出任何 checkpoint
- 文件编码不支持
- 超过单次导入上限

### 前端

`ChartSkillWorkbenchV2.tsx` 在“技能概要”区域增加“导入质控标准”按钮。

导入对话框流程：
1. 选择文件（`.md` / `.json`）
2. 前端读取文本，自动推断 `source_format`
3. 调 preview API
4. 展示：
   - 标准名称
   - 将新增多少 units / checkpoints
   - 是否命中已有同标准导入
   - rename / warning / unmapped category
   - 冲突 ID 用 warning 样式展示，并明确显示重命名后的 ID
5. 用户选择“追加”或“替换该标准”
6. 调 confirm API

---

## Phase 2：Confirm 写入 draft 版本

### 后端

confirm 仍走同一 API：

```json
{
  "mode": "confirm",
  "base_version_id": "ver_current",
  "source_format": "markdown",
  "file_name": "shandong-chart-qc.md",
  "content": "...",
  "conflict_strategy": "replace_standard"
}
```

写入逻辑：
- 读取 `base_version_id` 指向的 skill version 作为唯一合并基线
- 若该版本不存在，则返回错误，要求重新 preview
- 按 `conflict_strategy` 合并 imported units
- 后端生成新的 `import_batch_id`（UUID），写入本次导入的所有 imported units
- 为每个导入 unit 写入 `import_meta`
- 每个导入 checkpoint 写入：
  - `source="imported"`
  - `rule_ref`
  - `reference`
- 通过 `create_skill_version()` 生成新的 **未发布 draft 版本**
- 不直接修改已发布版本

confirm 返回：

```json
{
  "imported": {
    "base_version_id": "ver_current",
    "version_id": "ver_xxx",
    "units_created": 5,
    "checkpoints_created": 42,
    "units_replaced": 5,
    "id_renamed": {"QC-001": "imported_QC-001"}
  }
}
```

### 前端

confirm 成功后：
- 刷新 authoring 数据
- 保留 toast 摘要
- 自动展开 reasoning unit 列表
- 不自动发布

---

## Phase 3：runtime 透传 + review detail 展示

### 3.1 Checkpoint 展示

前端：
- `frontend/src/components/reasoning-unit/types.ts`
  - `Checkpoint.reference?: string`
  - `Checkpoint.source` 增加 `"imported"`
- `ReasoningCheckpointTab.tsx`
  - source=imported 时显示“导入”标签
  - `reference` 非空时显示条款引用

### 3.2 runtime finding 透传

后端：
- `run_reasoning_units` 构造 review finding 时，从 checkpoint 复制：
  - `rule_ref`
  - `reference`
  - `source`
- `_validate_completion -> _make_completion_finding` 这条补偿路径也同步复制上述字段
- `trigger_conditions[0]` 也复制上述字段

这样 `retrieve_evidence` 可以继续复用已有 `rule_ref direct match`。

### 3.3 review detail 接口返回 `platform_document_outputs`

后端：
- `get_review_detail()` 从 `analysis_result_json` 读取 `platform_document_outputs`
- detail 顶层新增：
  - `platform_document_outputs: list[dict]`
- `to_shared_safe_detail()` 中清空该字段

实施 checklist：
- `get_review_detail()` 添加 `platform_document_outputs`
- `to_shared_safe_detail()` 同步添加 `detail.pop("platform_document_outputs", None)`
- 以上两处必须在同一个 commit 中完成，避免 shared-safe 泄露

前端：
- `frontend/src/lib/api.ts` 的 `ReviewDetail` 增加 raw wrapper 类型
- 新增 `PlatformDocumentSection` 组件
- `frontend/src/app/(reviewer)/reviews/[runId]/page.tsx`
  - 新增“文档输出”独立 section，并在页面目录/锚点中可直达
  - 位置在“完整分析报告”之后
  - 仅当 `platform_document_outputs.length > 0` 时展示

渲染规则：
- `error` 非空：显示 warning 卡片
- `summary`：专业文档样式
- `education`：通俗说明样式
- `output.sections[].content` 走 markdown 渲染
- 本轮只读，不支持在 review detail 中编辑
- imported review finding 旁展示“LLM 辅助判定”标签

---

## 实施顺序

1. **Phase 0a**（0.5 天）
   - `launch_contract` 合约
   - 合法组合校验
   - 老 skill 默认回退逻辑
2. **Phase 0b**（1 天）
   - 技能卡片 CTA 与直达路由
   - 保留 chat 发起接入点，但不做完整 chat 分流 UI
3. **Phase 1**（1-1.5 天）
   - 导入解析层
   - Markdown DSL v1
   - preview API
4. **Phase 2**（1.5-2 天）
   - confirm 合并逻辑
   - `import_meta`
   - `base_version_id` 基线版本读取
   - draft version 写入
   - 前端导入对话框
5. **Phase 3**（1-1.5 天）
   - checkpoint UI 扩展
   - runtime `rule_ref/reference/source` 透传
   - review detail 展示 `platform_document_outputs`

总计：**5-6 天**

---

## 验证矩阵

| 场景 | 验证方式 |
|------|----------|
| skill 卡片按 `launch_contract.mode` 正确跳转 | 手工 |
| `launch_contract` 非法组合被 reject 或安全回退 | 单测 |
| 旧 skill 未配置 `launch_contract` 时正确回退为默认入口 | 单测 |
| 推断逻辑跑全量现有 skill，覆盖率与误判率可审计 | 手工 |
| Markdown preview — 正常文件 | 单测 |
| Markdown preview — DSL 错误 | 单测 |
| Markdown preview — BOM 文件 | 单测 |
| Markdown preview — GBK 文件 | 单测 |
| JSON preview — 正常文件 | 单测 |
| preview — checkpoint ID 冲突并 rename | 单测 |
| preview — category 未映射到当前 section_schema | 单测 |
| preview — 超过导入上限 | 单测 |
| confirm — append | 单测 |
| confirm — replace_standard | 单测 |
| confirm — 使用 `base_version_id` 指向的版本作为合并基线 | 单测 |
| confirm — `base_version_id` 不存在时返回错误 | 单测 |
| confirm — 新 draft version 生成、已发布版本不变 | 单测 |
| replace_standard 后旧版本仍可查看 | 单测 |
| imported checkpoint 的 `rule_ref/reference/source` 透传到 finding | 单测 |
| imported checkpoint 漏答时，completion finding 仍透传 `rule_ref/reference/source` | 单测 |
| imported checkpoint 的 `rule_ref` 命中 citation registry shortcut | 单测 |
| 导入后立即运行 skill，端到端验证 evidence shortcut | 手工 |
| review detail 返回 raw `platform_document_outputs` | 单测 |
| shared-safe detail 清空 `platform_document_outputs` | 单测 |
| review detail 展示 summary 文档 | 手工 |
| review detail 展示 education 文档 | 手工 |
| 混合 skill（imported review + summary unit）运行 | 手工 |

---

## 实现状态备注（2026-04-09）

以下是方案落地时与 v7 文本的偏差，仅供参考：

### 已落地

- `launch_contract` 推断逻辑：`backend/app/services/launch_contract_service.py`
- `GET /skills` 列表接口已批量返回 `launch_contract`（通过 `list_skills()` 中扩展的 CTE 查询，无 N+1）
- workbench "导入标准"按钮 + 预览/确认对话框：`ChartSkillWorkbenchV2.tsx`
- `confirm` 的 `base_version_id` 校验：SQL 同时匹配 `skill_version_id` AND `skill_id`
- `merge_imported_units` 中 unit_id / unit_name / checkpoint_id 均做稳定去重
- `rule_ref/reference/source` 在 `_parse_review_response` 和 `_make_completion_finding` 的 4 个调用点全部透传
- review detail 从 `trigger_conditions[0]` 提取 `source` 字段，前端据此展示"LLM 辅助判定"
- `platform_document_outputs` 进 review detail + `to_shared_safe_detail()` 同步清空

### `launch_contract_json` 数据库列

方案中提到显式存储 `launch_contract`，但当前所有 skill 走推断，未建列。推断逻辑在 `launch_contract_service.infer_launch_contract()` 中，先检查 `version.get("launch_contract_json")`（字段不存在时安全返回 None），再 fallback 到 `runtime_mode` / `reasoning_schema` 推断。将来需要用户显式设置 contract 时再加列。

### GBK 端到端限制

`checkpoint_import_service.decode_content()` 支持 UTF-8 / BOM / GBK fallback。但当前 import API 接收 `content: string`（JSON body），浏览器 `file.text()` 默认 UTF-8。真正的 GBK 文件需要用户先转码，或改为 multipart 传原始 bytes。**本轮不做 multipart**，这是已知的实现限制。

### workspace 页面状态

`/skills/{id}/workspace` 页面尚未创建。当前无任何 skill 的 `runtime_mode` 为 `artifact_editor` 或 `deep_agent_workspace`，因此不会触发 workspace 推断。前端 SkillCard 在 `mode=workspace` 时按钮 disabled 并提示"即将支持"，不会把用户带到 404。

### chat 完整 mode 分流 UI

chat 发起 skill 后的完整 mode 分流（job 显示运行卡片、workspace 跳转等）本轮未做。chat 侧仍使用现有 `run_skill` 工具流。`launch_contract` 已冻结，后续接入时可直接读取。

### 联调验证覆盖（2026-04-09 第 4 轮）

通过 `test_import_chain_integration.py` 使用 FastAPI TestClient + mocked DB 完成了以下端到端链路验证：
- preview → confirm → schema 字段完整性（source/rule_ref/reference/import_meta）
- double append 无重复 unit_id / checkpoint_id
- replace_standard 清除旧 imported units
- cross-skill base_version_id 被拒绝
- finding 构建透传 imported 字段（正常路径 + completion 路径）
- shared-safe 清空 platform_document_outputs

---

## 后续任务（不在本轮）

- `workspace` 模式完整工作台（文件树、版本历史、二次编辑指令）+ 对应页面
- `chat` / `workspace` 的统一会话模型
- chat 发起 skill 后的完整 mode 分流 UI
- `launch_contract_json` DB 列 + authoring UI 显式设置
- Excel 导入（PoC）
- PDF 标准抽取（PoC）
- Markdown 自由文本到 DSL 的 AI 辅助整理
- 文档导出 Word / PDF
- 文档模板系统
- 确定性规则引擎
- GBK/GB18030 端到端：import API 改 multipart

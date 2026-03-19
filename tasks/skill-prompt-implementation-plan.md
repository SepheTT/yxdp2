# Skill Prompt 元规范 — 实施计划（v11）

> 状态：**评审后修订，待实施**
> 创建时间：2026-03-19
> 修订时间：2026-03-19（v11：基于十轮代码评审修正）
> 来源文档：`skill-design-patterns-plan.md`、`skill-design-patterns-rationale.md`、`reviewer-pattern-checklist-impl.md`、`skill-prompt-meta-specification.md`
> 讨论轮次：5 轮 + 10 轮评审修正

---

## 一、项目目标

将 5 种 Skill 设计模式（Tool Wrapper / Generator / Reviewer / Inversion / Pipeline）从"文档里的概念"变成系统中实际运行的**元规范**——在 Skill 创建、编译、运行的各环节自动引导 prompt 结构，收窄 LLM 自由度，提升 Skill 质量和一致性。

**核心原则**：不改医学链路（已有 Reviewer + Pipeline 能力），只增强通用 Skill 侧。

---

## 二、已锁定的设计决策

| # | 决策项 | 结论 | 轮次 |
|---|--------|------|------|
| 1 | Pattern 字段存储位置 | `output_schema_json.skill_meta`（与现有 `model_config` 等合并存储） | R1 |
| 2 | 通用 Skill 编译优化 | 轻量元数据提取（规则引擎优先 → LLM fallback） | R2-3 |
| 3 | 元规范注入方式 | 独立文件（用 `prompt_loader` 加载）+ Studio prompt 短引用 | R2→R6修 |
| 4 | 规则引擎检测策略 | 保守（宁可漏检；排除 code fence 和 blockquote 内容） | R3→R6修 |
| 5 | 组合 pattern 存储格式 | 数组 `["pipeline", "reviewer"]` | R3 |
| 6 | 门控指令语言 | 中英双版 | R3 |
| 7 | 自检清单 | 5 条 pattern-specific | R3 |
| 8 | Studio prompt 织入点 | 2 处短引用 + loader 加载手册（不贴全文） | R3→R6修 |
| 9 | 检测与注入解耦 | 运行时注入仅 `declared_patterns` 非空时触发（opt-in）。`pattern_source` 为纯信息字段，不参与注入判断 | R5→R7修 |
| 10 | 导入 Skill 策略 | 导入链路也跑规则引擎存储；原作者无声明则 `declared_patterns` 为空，不触发注入 | R5 |
| 11 | Inversion 降级 | Inversion 仅限 authoring 引导，不进 runtime 注入（需多轮状态支持） | R6 |
| 12 | Studio 产物对齐 | LLM 产出 `prompt_template` + `patterns` 判定，不产出 SKILL.md frontmatter | R6 |
| 13 | 注入指令柔性化 | 运行时注入使用"软提示"而非硬编码格式；作者 prompt 优先级高于注入段 | R6 |
| 14 | 注入工具名修正 | 使用 `search_skill_kb` / `read_reference_file`；仅实际可用时才在注入段中引用 | R6→R7修 |
| 15 | 全链路写入 | `skill_meta` 需覆盖 5 条写入路径（见第三+四节）；仅 `general_flexible` 触发 | R6→R9修 |
| 16 | 工具可用性传参 | `_build_system_prompt` 接收 `available_tools: set[str]` 而非 `has_kb_bindings: bool`，注入段仅引用实际暴露的工具 | R7 |
| 17 | patterns 参数契约 | 允许值枚举 + `[]` 表示显式清除 + 非法值静默忽略（见第四节） | R7 |
| 18 | declared_patterns 归一化 | 存储和注入前统一按 Pipeline > Reviewer > Generator > Tool Wrapper 排序，消除顺序不稳定 | R8 |
| 19 | deep_agent 传空集合 | deep_agent 不暴露 default runtime tools，传 `available_tools=frozenset()` | R8 |

---

## 三、`output_schema_json` 存储结构

### 与现有字段合并

`output_schema_json` 已被 Studio 用于存储 `model_config`。`skill_meta` 作为**平级字段合并写入**，不覆盖已有内容：

```json
{
  "source": "prompt_editor",
  "model_config": { "model_name": "qwen3-32b", "temperature": 0.7 },
  "skill_meta": {
    "declared_patterns": ["reviewer"],
    "detected_patterns": ["reviewer", "tool-wrapper"],
    "pattern_source": "frontmatter+rule_engine",
    "detected_at": "2026-03-19T10:00:00Z"
  }
}
```

### 字段定义

| 字段 | 类型 | 说明 |
|------|------|------|
| `declared_patterns` | `string[]` | 作者主动声明的 pattern。**运行时注入的唯一判据**：非空即注入。来源可以是 frontmatter、Studio 工具参数、或其他显式声明方式 |
| `detected_patterns` | `string[]` | 规则引擎自动检测出的全部 pattern（含 declared）。仅用于 UI 提示和筛选 |
| `pattern_source` | `string` | **纯信息字段，不参与注入判断**。用于调试和追溯。枚举值见下表 |
| `detected_at` | `string` | ISO 8601 时间戳 |

#### `pattern_source` 枚举值

`pattern_source` 由 `source_type`（声明来源渠道）和规则引擎结果自动拼接。`source_type` 接受任意字符串，当前使用的值为 `"frontmatter"` / `"studio"` / `"api"`。

| 值 | 含义 | 典型场景 |
|---|------|---------|
| `"frontmatter"` | 仅来自 SKILL.md frontmatter | Markdown 导入、GitHub 导入（无额外检测） |
| `"studio"` | 仅来自 Studio 工具参数 | `create_skill_from_chat` / `update_skill_prompt`（无额外检测） |
| `"api"` | 仅来自公开 API 传入 | InlineSkillEditor / 直接 API 调用（无额外检测） |
| `"frontmatter+rule_engine"` | frontmatter 声明 + 规则引擎额外检测 | Markdown 导入且引擎补充发现 |
| `"studio+rule_engine"` | Studio 声明 + 规则引擎额外检测 | Studio 创建且引擎补充发现 |
| `"api+rule_engine"` | API 传入 + 规则引擎额外检测 | InlineSkillEditor 传入且引擎补充发现 |
| `"rule_engine"` | 仅规则引擎检测（无显式声明） | GitHub 导入 / 未传 patterns 的 API 调用 |
| `"none"` | 无任何检测结果 | 极简 Skill |

### Frontmatter 规范

单值写法（系统自动转为 `["reviewer"]`）：
```yaml
metadata:
  patterns: reviewer
```

数组写法（直接采用）：
```yaml
metadata:
  patterns: [pipeline, reviewer]
```

接受 `string | string[]`，存储时统一为 `string[]`。

### `declared_patterns` 的来源汇总（5 条路径全覆盖）

| # | 创建路径 | `declared_patterns` 来自哪里 |
|---|---------|---------------------------|
| 1 | Markdown 导入 | frontmatter `metadata.patterns`（由 `_create_general_skill()` 从 `parse_result.frontmatter` 提取） |
| 2 | Studio 创建 | `create_skill_from_chat` 工具的 `patterns` 参数 |
| 3 | Studio 更新 | `update_skill_prompt` 工具的 `patterns` 参数（未传则沿用上一版本的 `declared_patterns`） |
| 4 | 公开 API 版本创建 | `output_schema.skill_meta.declared_patterns`（如调用方传入）；未传则为空 |
| 5 | GitHub/ClawHub 导入 | frontmatter `metadata.patterns`（原作者通常不写，所以为空） |

### 检测与声明的合并逻辑

```
1. 获取 declared_patterns（见上方来源汇总表）：
   - 路径 1/5（Markdown/GitHub 导入）：解析 frontmatter metadata.patterns
   - 路径 2/3（Studio 创建/更新）：从工具参数 patterns 读取
   - 路径 4（公开 API）：从 output_schema.skill_meta.declared_patterns 读取
2. 规则引擎 detect_patterns(frontmatter, body) → engine_patterns（始终运行；frontmatter 用于字段信号如 output-template/references，body 预处理后用于结构信号如 Step 标题）
3. detected_patterns = 去重合并(declared_patterns + engine_patterns)，按优先级排序
4. pattern_source = 根据来源组合确定（见枚举表）
5. declared_patterns 和 detected_patterns 均按固定优先级归一化排序：Pipeline > Reviewer > Generator > Tool Wrapper（Inversion 可出现在 detected 中但不参与运行时注入）
6. 运行时注入只看 declared_patterns（非空即注入，不看 pattern_source），按归一化顺序遍历注入
```

### 写入时机（5 条路径，全覆盖）

| # | 路径 | 入口函数 | 写入位置 | 合并策略 |
|---|------|---------|---------|---------|
| 1 | **Markdown 导入** | `_create_general_skill()` 调用 `normalize_skill_meta()` → 传 `skill_meta` 给 `_create_general_version()` 写入 | `output_schema_json` | 见下方路径 1 说明 |
| 2 | **Studio 创建** | `skill_studio.py` L1137 附近创建 handler | `output_schema` payload | 与 `model_config` 合并写入 |
| 3 | **Studio 更新** | `skill_studio.py` L1399 附近更新 handler | 已有 `existing_output_schema` 上合并 | 保留 `model_config`，更新 `skill_meta` |
| 4 | **公开 API 版本创建** | `skills.py:171` `create_skill_version_item` + `skills.py:180` `save_and_publish_version` → 均调用 `skill_service.create_skill_version()` | `output_schema` payload | 对传入的 `output_schema` 执行规则引擎，合并 `skill_meta`（见下方说明） |
| 5 | **GitHub/ClawHub 导入/刷新** | `github_import_service` 的 `import_skill_from_github()` + `refresh_from_source()` | `skill_versions` INSERT | 新建，初始化 `skill_meta` |

#### 路径 1 详细说明：Markdown 导入

当前调用链：`create_skill_from_markdown()` → `parse_skill_md()` 返回 `parse_result` → `_create_general_skill(conn, ..., parse_result, ...)` → `_create_general_version(conn, skill_id, overrides, stored_path, full_content)`。

问题：`_create_general_version()` 目前只接收 `overrides`（从 `parse_result.overrides` 来）和 `full_content`，拿不到 `parse_result.frontmatter` 中的 `metadata.patterns`。

**锁死的实现决策**：由 `_create_general_skill()` 先算好 `skill_meta`，再作为显式参数传给 `_create_general_version()`。`_create_general_version()` 不需要知道 frontmatter/body/declared_raw——它只接收一个最终的 `skill_meta: dict | None`。

```
_create_general_skill() 中：
  1. 从 parse_result.frontmatter 提取 declared_raw：
     fm = parse_result.frontmatter or {}
     metadata = fm.get("metadata", {})
     declared_raw = metadata.get("patterns")  # string | list | None

  2. 调用统一 helper 构造 skill_meta：
     skill_meta = normalize_skill_meta(
         declared_raw=declared_raw,
         frontmatter=fm,
         body=parse_result.body,
         source_type="frontmatter",
     )

  3. 将 skill_meta 作为显式参数传给 _create_general_version()：
     _create_general_version(conn, skill_id, overrides, stored_path, full_content, skill_meta=skill_meta)

_create_general_version() 中：
  - 新增可选参数 skill_meta: dict | None = None
  - 如果 skill_meta 非 None，写入 output_schema_json = {"skill_meta": skill_meta}
  - 不调用 normalize_skill_meta()，不解析 frontmatter（这些都在上游完成）
```

**不做的事**：
- 不把 `declared_raw` / `frontmatter` / `body` 传给 `_create_general_version()`（它不需要知道这些细节）
- 不把 `skill_meta` 混进 `overrides`（overrides 是给 skill/version 表字段用的）
- 不在 `_create_general_version()` 里重新解析 frontmatter

#### 路径 4 详细说明：`skills.py` 公开 API + InlineSkillEditor

`skills.py` 暴露两个公开端点：
- `POST /{skill_id}/versions`（创建草稿版本）
- `POST /{skill_id}/versions/save-and-publish`（原子创建+发布，InlineSkillEditor 使用）

两者均调用 `skill_service.create_skill_version(conn, skill_id, payload.model_dump())`。

当前 `create_skill_version()` 直接将 `payload.output_schema` JSON 序列化写入 DB，不做特殊处理。改动方案：

```python
# skill_service.py create_skill_version() 中
output_schema = payload.get("output_schema", {})

# ──── 门控：仅 general_flexible 触发 skill_meta 逻辑 ────
skill_row = fetch_one(conn, "SELECT execution_profile FROM skills WHERE skill_id=%s", [skill_id])
if skill_row and skill_row["execution_profile"] == "general_flexible":
    logic_notes = payload.get("logic_notes", "")
    raw_meta = output_schema.get("skill_meta", {})
    declared_raw = raw_meta.get("declared_patterns") if raw_meta else None

    # 统一走 normalize_skill_meta()，不直接信任任何传入值
    # 公开 API 无 frontmatter 概念，传 {}
    skill_meta = normalize_skill_meta(declared_raw, frontmatter={}, body=logic_notes, source_type="api")
    output_schema = {**output_schema, "skill_meta": skill_meta}
# medical_strict 走这里时不触发任何 skill_meta 逻辑，output_schema 原样写入
```

**关键设计**：

1. **`execution_profile` 门控**：`create_skill_version()` 同时被通用 Skill 和医学 Skill 复用（`skill_service.py:616`、`:944`）。门控确保 `medical_strict` 不被误伤（核心约束 #1）。

2. **不直接信任调用方传入的 `skill_meta`**：公开 API 的 `output_schema: dict` 是任意字典，调用方可能传入未排序、含非法值、`pattern_source` 错误的 `skill_meta`。仅提取 `declared_patterns` 作为 `declared_raw` 传入 `normalize_skill_meta()`，其余字段（`detected_patterns`、`pattern_source`、`detected_at`）全部由 helper 重算。

3. **所有 5 条路径统一且仅通过 `normalize_skill_meta()` 构造 `skill_meta`**（见 4.4 节）。任何路径不得自行拼装 `skill_meta` 字典。

这样无论是 Studio、InlineSkillEditor、直接 API 调用还是未来新增的入口，只要经过 `normalize_skill_meta()`，持久化的 `skill_meta` 就一定是合法、排序、来源正确的。

**`CreateSkillVersionRequest` 不需要改 schema**——`output_schema: dict` 本身就接受任意结构。校验在服务层统一完成。

---

## 四、Studio 产物对齐（修正 P1-2）

### 问题

Studio 的 `create_skill_from_chat` / `update_skill_prompt` 工具接收 `prompt_template`（纯 prompt 文本），不是 SKILL.md（frontmatter + body）。元规范不能引导 LLM 生成 frontmatter 并塞进 `prompt_template`。

### 解决方案

**Studio LLM 的产出是 `prompt_template` + `patterns` 判定**，不是 SKILL.md。

#### 4.1 `patterns` 参数的 JSON Schema 定义

```json
"patterns": {
  "type": "array",
  "items": {
    "type": "string",
    "enum": ["tool-wrapper", "generator", "reviewer", "inversion", "pipeline"]
  },
  "description": "技能的设计模式。pipeline/reviewer/generator/tool-wrapper 传入后将启用对应的运行时软提示增强；inversion 仅记录为元数据用于 authoring 引导，不触发运行时注入。传入空数组 [] 表示显式清除已有声明。不传则保持不变。"
}
```

**语义规则：**
- `patterns: ["reviewer"]` → 设置 `declared_patterns = ["reviewer"]`
- `patterns: []` → 显式清除，设置 `declared_patterns = []`（关闭运行时注入）
- 不传 `patterns` 参数 → 不改变已有 `declared_patterns`（仅 update 路径有意义）
- 非法值（如 `"foo"`）→ 静默忽略该值，只保留合法枚举值

#### 4.2 `preview_skill` 工具扩展

`preview_skill`（`skill_studio.py:451`）当前接收 `skill_name`、`prompt_template`、`clinical_intent`、`input_fields`、`sample_inputs`，不包含 `patterns`。

新增可选参数 `patterns`：

```json
{
  "skill_name": "string (required)",
  "prompt_template": "string (required)",
  "patterns": ["reviewer"],          // ← 新增，可选
  ...其他现有参数不变
}
```

handler 实现侧（`skill_studio.py` L1103 附近的预览 handler）：
- 在预览结果中结构化展示 `patterns`，让用户在确认前明确看到"将启用 Reviewer 运行时增强"
- 预览阶段不写 DB，仅展示
- 用户确认后，`create_skill_from_chat` 直接传入相同的 `patterns` 值

**目的**：模式判定是影响运行时行为的关键决策，不应只存在于非结构化的对话上下文中。预览阶段结构化展示后，`create` 阶段的 `patterns` 有明确的锚点，不依赖模型记忆前文。

#### 4.3 `create_skill_from_chat` 工具扩展

新增可选参数 `patterns`：

```json
{
  "skill_name": "string (required)",
  "prompt_template": "string (required)",
  "patterns": ["reviewer"],          // ← 新增，可选
  "clinical_intent": "string",
  ...其他现有参数不变
}
```

handler 实现侧（`skill_studio.py` L1137 附近的创建 handler）：
- 提取 `patterns` 参数作为 `declared_raw`，`prompt_template` 作为 `body`
- 调用 `normalize_skill_meta(declared_raw, frontmatter={}, body=body, source_type="studio")`
- 将返回的 `skill_meta` 合并入 `output_schema`（与 `model_config` 共存）
- **不自行过滤/排序/设 `pattern_source`**——全部由 `normalize_skill_meta()` 处理

#### 4.4 `update_skill_prompt` 工具扩展

新增可选参数 `patterns`：

```json
{
  "prompt_template": "string (optional)",
  "patterns": ["reviewer"],          // ← 新增，可选
  ...其他现有参数不变
}
```

handler 实现侧（`skill_studio.py` L1399 附近的更新 handler）：
- 如果 `patterns` 和 `prompt_template` 都未传 → **不调用 `normalize_skill_meta()`**，沿用 `existing_output_schema` 中的 `skill_meta` 原样
- 否则：
  - `declared_raw` = 工具参数 `patterns`（未传则从 `existing_output_schema.skill_meta.declared_patterns` 取）
  - `body` = `prompt_template`（未传则从 `latest` 版本的 `logic_notes` 取）
  - 调用 `normalize_skill_meta(declared_raw, frontmatter={}, body=body, source_type="studio")`
  - 将返回的 `skill_meta` 合并入 `existing_output_schema`
- **不自行过滤/排序/设 `pattern_source`**——全部由 `normalize_skill_meta()` 处理
- 与已有 `output_schema_json`（含 `model_config`）合并，不覆盖

#### 4.5 `normalize_skill_meta()` — 所有写入路径的唯一入口

所有 5 条写入路径（包括 Studio 创建/更新）构造 `skill_meta` 时**必须且只需调用 `normalize_skill_meta()`**。任何路径不得自行拼装 `skill_meta` 字典。

**唯一归属模块**：`backend/app/skills_runtime/skillmd_parser.py`

将 `normalize_skill_meta()`、`detect_patterns()`（规则引擎）、`_normalize_pattern_list()` 全部定义在 `skillmd_parser.py` 中。理由：
- `skillmd_parser.py` 已负责 SKILL.md frontmatter 解析，pattern 检测是其自然延伸
- 所有调用方（`skill_service.py`、`skill_studio.py`、`github_import_service.py`）均通过 `from app.skills_runtime.skillmd_parser import normalize_skill_meta` 引入
- GitHub 导入路径有自己的 `_parse_frontmatter()`，但 pattern 相关逻辑不在那里重复——导入路径在解析完 frontmatter 后提取 `metadata.patterns`，再传给 `normalize_skill_meta()`

```python
VALID_PATTERNS = frozenset({"pipeline", "reviewer", "generator", "tool-wrapper", "inversion"})
PATTERN_PRIORITY = ["pipeline", "reviewer", "generator", "tool-wrapper", "inversion"]


def normalize_skill_meta(
    declared_raw: str | list[str] | None,  # string | array | None，统一 coerce 为 list
    frontmatter: dict | None,              # 解析后的 frontmatter dict（用于 Generator/Tool Wrapper 的信号检测）
    body: str,                             # frontmatter 之后的纯 prompt 文本（用于结构检测）
    source_type: str,                      # "frontmatter" | "studio" | "api"
) -> dict:
    """
    所有写入路径的唯一 skill_meta 构造入口。
    职责：coerce declared 类型、过滤非法值、归一化排序、跑规则引擎、合并 detected、重算 pattern_source/detected_at。
    """
    # 0. 统一 coerce declared_raw 为 list（处理 frontmatter 单值 string 场景）
    if declared_raw is None:
        declared_raw = []
    elif isinstance(declared_raw, str):
        declared_raw = [declared_raw]
    # 此时 declared_raw 保证为 list[str]

    # 1. 过滤非法值 + 归一化排序
    declared = _normalize_pattern_list(declared_raw)

    # 2. 跑规则引擎（接收 frontmatter + body，不是 full_content）
    engine_patterns = detect_patterns(frontmatter or {}, body)
    engine_patterns = _normalize_pattern_list(engine_patterns)

    # 3. detected = 去重合并(declared + engine)，保持归一化排序
    detected = _normalize_pattern_list(list(set(declared + engine_patterns)))

    # 4. 重算 pattern_source
    has_declared = len(declared) > 0
    has_engine_extra = any(p not in declared for p in engine_patterns)
    if has_declared and has_engine_extra:
        pattern_source = f"{source_type}+rule_engine"
    elif has_declared:
        pattern_source = source_type
    elif len(engine_patterns) > 0:
        pattern_source = "rule_engine"
    else:
        pattern_source = "none"

    return {
        "declared_patterns": declared,
        "detected_patterns": detected,
        "pattern_source": pattern_source,
        "detected_at": datetime.utcnow().isoformat() + "Z",
    }


def detect_patterns(frontmatter: dict, body: str) -> list[str]:
    """
    规则引擎：基于 frontmatter 字段信号 + body 结构信号检测 pattern。
    - frontmatter 信号：output-template/output-format（Generator）、references（Tool Wrapper）
    - body 信号：Step 标题（Pipeline）、编号列表+审查关键词（Reviewer）等
    - body 在检测前预处理（排除 code fence / blockquote / inline code）
    """
    ...  # 检测逻辑见第五节


def _normalize_pattern_list(raw: list) -> list[str]:
    """过滤非法值 + 按固定优先级排序。接受任意 list，内部只保留合法 string。"""
    valid = [p for p in raw if isinstance(p, str) and p in VALID_PATTERNS]
    return sorted(set(valid), key=lambda p: PATTERN_PRIORITY.index(p))
```

**为什么 helper 接收 `frontmatter` + `body` 而非 `full_content`**：

规则引擎的检测信号分两类：
1. **frontmatter 字段信号**：Generator 的 `output-template` / `output-format`（第五节 Generator 检测规则信号 A），Tool Wrapper 的 `references`（第五节 Tool Wrapper 检测规则信号 A）——这些在 frontmatter dict 中，不在 body 里
2. **body 结构信号**：Pipeline 的 Step 标题、Reviewer 的编号列表+关键词等——这些在 body 中，且需要预处理排除 code fence

如果传 `full_content`（含 frontmatter YAML 原文），helper 必须重新解析 frontmatter 才能拿到字段信号——而调用方已经解析过了，白做一遍。如果传 `body`（不含 frontmatter），则丢掉了字段信号。所以显式接收两个输入是正确的分离。

#### 4.6 各路径如何调用 `normalize_skill_meta()`

| 路径 | `declared_raw` | `frontmatter` | `body` | `source_type` |
|------|---------------|---------------|--------|---------------|
| Markdown 导入 | `parse_result.frontmatter["metadata"]["patterns"]`（str\|list\|None） | `parse_result.frontmatter` | `parse_result.body` | `"frontmatter"` |
| Studio 创建 | 工具参数 `patterns`（list\|None） | `{}`（Studio 无 frontmatter） | `prompt_template` | `"studio"` |
| Studio 更新 | 工具参数 `patterns`（未传则沿用旧 `declared_patterns`） | `{}`（Studio 无 frontmatter） | `prompt_template`（未传则沿用旧 `logic_notes`） | `"studio"` |
| 公开 API | `output_schema.skill_meta.declared_patterns`（如有） | `{}`（API 无 frontmatter） | `logic_notes` | `"api"` |
| GitHub 导入/刷新 | `_parse_frontmatter()` 结果中的 `metadata.patterns` | `_parse_frontmatter()` 结果 | frontmatter 之后的 body | `"frontmatter"` |

**说明**：
- Studio / 公开 API 路径没有 frontmatter 概念，传 `frontmatter={}`。此时 Generator 的 `output-template` 信号和 Tool Wrapper 的 `references` 信号不会命中（因为没有 frontmatter 字段），规则引擎只依赖 body 结构信号。这是正确的——Studio 创建的 Skill 如果需要这些 frontmatter 信号，应在 `declared_raw` 中显式声明对应 pattern。
- 所有路径不自行过滤/排序/设 `pattern_source`——全部由 `normalize_skill_meta()` 处理。

#### 4.7 update 路径的特殊场景

| 操作 | declared_raw | logic_notes | 结果 |
|------|-------------|-------------|------|
| 传 `patterns: ["reviewer"]`，改 prompt | `["reviewer"]` | 新 prompt | 重新检测+合并 |
| 传 `patterns: []`，不改 prompt | `[]` | 沿用旧 logic_notes | `declared=[]`，`detected` 可能非空（引擎检测），`pattern_source="rule_engine"` 或 `"none"` |
| 不传 patterns，改 prompt | 沿用旧 declared | 新 prompt | 重新检测+合并 |
| 不传 patterns，不改 prompt | 沿用旧 declared | 沿用旧 logic_notes | **不调用 `normalize_skill_meta()`，不刷新 `skill_meta`**（无实质变化） |

**关键场景**（所有走 `normalize_skill_meta()` 的场景，`detected` 都是 `dedupe(declared + engine_patterns)` 基于当次 `logic_notes` 重新计算的结果，不沿用旧值）：

| 操作 | declared | engine 检测结果 | detected（= declared ∪ engine） | pattern_source | detected_at |
|------|----------|----------------|-------------------------------|---------------|-------------|
| Studio 创建，传 `patterns: ["reviewer"]` | `["reviewer"]` | 引擎也检测到 `["reviewer"]` | `["reviewer"]` | `"studio"` | 新时间 |
| Studio 更新，传 `patterns: []` 清除，不改 prompt | `[]` | 对旧 logic_notes 重新跑引擎，假设检测到 `["reviewer"]` | `["reviewer"]`（纯引擎结果，不含已清除的声明） | `"rule_engine"` | 新时间 |
| Studio 更新，传 `patterns: ["pipeline"]`，改了 prompt | `["pipeline"]` | 对新 prompt 重新跑引擎，假设检测到 `["reviewer"]` | `["pipeline", "reviewer"]` | `"studio+rule_engine"` | 新时间 |
| Studio 更新，不传 patterns，不改 prompt | — | — | — | — | **不调用 helper，不刷新**（无实质变化） |

#### 4.8 Studio 元规范中的对应调整

元规范引导 Studio LLM 的行为从"生成 SKILL.md"改为：

```
识别出 pattern 后：
1. 在调用 create_skill_from_chat 时传入 patterns 参数
2. 按 pattern 骨架组织 prompt_template 的内容结构
3. prompt_template 不包含 YAML frontmatter，只包含纯 prompt 文本
```

---

## 五、规则引擎检测逻辑

### 策略：保守 + 排除干扰区域

**预处理**：检测前先从 body 中剔除以下区域：
- code fence 内容（` ``` ` 包裹的块）
- blockquote 内容（`>` 开头的行）
- 行内代码（`` ` `` 包裹的内容）

**关键词匹配**：英文关键词统一转小写后匹配（case-insensitive）。

### 检测优先级

```
1. 解析 frontmatter metadata.patterns → declared_patterns
2. 规则引擎 detect_patterns(frontmatter, body) 检测 → engine_patterns（始终运行；frontmatter 用于字段信号，body 预处理后用于结构信号）
3. 合并去重，按优先级排序：Pipeline > Reviewer > Generator > Tool Wrapper
4. Inversion 仅检测和存储，不进入运行时注入
```

**注意**：规则引擎始终运行（即使 frontmatter 已声明），因为 `detected_patterns` 用于 UI 和筛选。

### 各 Pattern 检测规则

#### Pipeline（结构特征极强，单信号触发）

```
触发条件：预处理后 body 中匹配 r"(?mi)^#{1,3}\s*(Step|步骤)\s*\d+" 的标题 ≥ 2 个
注意：(?i) 确保 Step/STEP/step 均匹配
```

#### Reviewer（需要双信号）

```
信号 A：编号列表 r"(?m)^\s*\d+[.、]\s*.+" ≥ 3 条
信号 B：审查类关键词（检查|审查|核验|审计|review|checklist|check），case-insensitive
信号 C：分级关键词（error|warning|info|严重|高风险|中风险|低风险|severity），case-insensitive

触发条件：A + (B 或 C) 同时命中
```

#### Generator（frontmatter 优先）

```
信号 A：frontmatter 有 output-template 或 output-format 字段
信号 B：body 出现"按以下模板"/"按照以下格式"/"严格按照以下"/"template"（case-insensitive）
信号 C：body 中 ≥ 3 个 "## " 标题且不含 Step/步骤

触发条件：A 命中即触发；否则 B + C 同时命中
```

#### Inversion（检测但不注入）

```
信号 A：Phase 结构 r"(?mi)^#{1,3}\s*(Phase|阶段)\s*\d+"
信号 B：问题列表 r"(?mi)^\s*(Q\d+|问题\s*\d+)[：:.]"
信号 C：门控关键词（先确认|先收集|在执行前|before executing|do not start），case-insensitive

触发条件：(A 或 B) + C 同时命中
存储：写入 detected_patterns
运行时：不注入（当前 skill 运行时为单次无状态，无法支持多轮采访 → gating → resume）
```

#### Tool Wrapper（frontmatter 优先）

```
信号 A：frontmatter 有 references 字段
信号 B：body 出现"search_skill_kb"/"查询知识库"/"检索知识库"（注意工具名是 search_skill_kb 不是 search_knowledge_base）
信号 C：body 出现"按需加载"/"需要时查询"/"when needed, search"

触发条件：A 命中即触发；否则 B + C 同时命中
```

### LLM Fallback（远期，暂不实现）

规则引擎未命中时，可选调用轻量 LLM 分析 body 文本提取 pattern。当前阶段不实现。

---

## 六、元规范文件设计

### 文件位置与加载方式

```
backend/app/llm/prompts/meta/skill_pattern_spec.md
```

通过已有 `prompt_loader.py` 加载：

```python
from app.llm.prompt_loader import load_prompt
spec = load_prompt("meta", "skill_pattern_spec")  # 有 LRU 缓存
```

**单一事实源**：所有引用该内容的地方（Studio prompt、编译 prompt、文档）都通过 loader 加载同一个文件，不复制粘贴。

### 内容结构

```
## Skill Prompt 设计模式参考
  ↓
第一步：Pattern 识别（信号表 + 关键词）
  ↓
第二步：按 Pattern 构建 prompt_template 骨架（4 个运行时模式 + Inversion 仅 authoring 参考）
  ↓
第三步：产出物格式（prompt_template 纯文本 + patterns 参数，不是 SKILL.md frontmatter）
  ↓
自检清单（5 条）
```

### 元规范内容的关键修正

与 v1 相比的差异：

1. **产出物是 `prompt_template` + `patterns` 参数**，不是 SKILL.md frontmatter + body
2. **工具名使用 `search_skill_kb` 和 `read_reference_file`**（不是 `search_knowledge_base`）
3. **Inversion 仅作为 authoring 参考**，标注"当前运行时不支持多轮状态，建议在 prompt 中写明需要收集的信息，由用户在单次输入中提供"
4. **Tool Wrapper 的工具引用是条件性的**："如果技能绑定了知识库文档，可使用 search_skill_kb / read_reference_file 按需检索"

### 自检清单（5 条）

```
□ pattern 已识别（Studio 通过 patterns 参数传入；手动创建通过 frontmatter 声明）
□ 知识外置到 KB（prompt 中不包含大段知识文本）
□ 输出有明确约束（模板/字段/分组/格式——由 prompt 正文定义，不依赖系统注入）
□ 多步骤有显式顺序和检查点（Pipeline 模式）
□ 工具引用使用正确名称（search_skill_kb / read_reference_file）
```

---

## 七、Studio Prompt 织入设计

### 设计原则

1. **不贴全文**：不把 1500 token 的手册直接塞进 `_STUDIO_SYSTEM_PROMPT`
2. **用 loader 按需加载**：在 Studio API 的 system prompt 拼装逻辑中，用 `load_prompt("meta", "skill_pattern_spec")` 加载
3. **Studio prompt 中只放短引用**：告诉 LLM "参考以下设计模式参考手册"，然后拼入 loader 加载的内容

### 织入点 A：阶段 1 步骤 1.1 之后（~L100）

新增步骤 1.1b——Pattern 识别。约 5-8 行，直接写入 `_STUDIO_SYSTEM_PROMPT`：

```
步骤 1.1b：识别设计模式
根据用户描述的核心功能，参考下方「设计模式参考手册」判断最适合的设计模式。
将识别结果告知用户，如："这听起来适合 Reviewer 模式——我会按审查类技能的最佳结构来帮你构建。"
如果匹配多个模式，说明组合方式。
注意：当调用 create_skill_from_chat 时，将识别出的 pattern 通过 patterns 参数传入。
```

### 织入点 B：阶段 2 Prompt 编写规则（~L179-200）

追加 2 行指针：

```
编写 prompt_template 时，根据步骤 1.1b 识别的 Pattern 组织内容结构。
prompt_template 是纯文本指令，不要包含 YAML frontmatter。
```

### 织入点 C：Studio system prompt 拼装时动态追加

不是硬编码在 `_STUDIO_SYSTEM_PROMPT` 字符串里，而是在 API 构造最终 system prompt 时拼入：

```python
# skill_studio.py 中构造 system prompt 的位置
system_prompt = _STUDIO_SYSTEM_PROMPT + "\n\n" + load_prompt("meta", "skill_pattern_spec")
```

这样元规范更新只需改 `.md` 文件，不用动 Python 代码。

### Token 增量与优化策略

**V1 实现**（当前计划）：
- 织入点 A + B：~150 tokens（写入 `_STUDIO_SYSTEM_PROMPT`）
- 织入点 C（loader 加载全文）：~1200 tokens
- **总计：~1350 tokens**
- loader 解决了单一事实源问题，但没有解决 token 压力——每次 Studio 对话都会携带完整手册

**V2 优化**（远期，如 token 压力成为实际问题）：
- 将 `skill_pattern_spec.md` 拆分为独立的 per-pattern 文件：`meta/pattern_reviewer.md`、`meta/pattern_pipeline.md` 等
- Studio 在步骤 1.1b 识别出 pattern 后，只加载对应的 pattern 文件（如识别为 Reviewer 则只加载 `pattern_reviewer.md`）
- 需要改 loader 拼装逻辑为两阶段：先加载 pattern 识别段（固定），再按结果加载具体 pattern 段（动态）
- 预估效果：从 ~1200 tokens 降至 ~300-500 tokens（仅相关 pattern）

当前 Studio system prompt 约 4000-5000 tokens，增加 1350 tokens（~27%）在 8K-32K 上下文窗口中可接受，V2 优化留到有实测 token 压力时再做。

---

## 八、运行时 Pattern 行为注入

### 注入位置

`general_task_service.py` → `_build_system_prompt()` 函数尾部。

### 核心原则

1. **仅 `declared_patterns` 非空时触发注入**（opt-in，不看 `pattern_source`）
2. **注入段是"软提示"**，不硬编码输出格式，作者 prompt 优先
3. **工具引用仅引用实际暴露的工具**——通过 `available_tools: set[str]` 传入，不用布尔值猜测
4. **Inversion 不进入运行时注入**（当前 skill runtime 为单次无状态）

### 注入逻辑

```python
def _build_system_prompt(
    version: dict,
    *,
    available_tools: frozenset[str] = frozenset(),
) -> str:
    base = ...  # 现有逻辑不变

    # 新增：读取 declared_patterns，仅 opt-in 时注入
    declared = _get_declared_patterns(version)
    for p in declared:
        instruction = _build_pattern_instruction(p, available_tools=available_tools)
        if instruction:
            base += "\n\n" + instruction
    return base
```

**`available_tools`** 是调用方在构建完工具列表后传入的工具名集合。真实运行时中 `search_skill_kb` 和 `read_reference_file` 有不同的暴露条件：

| 工具名 | 暴露条件（`general_task_service.py`） |
|--------|-------------------------------------|
| `search_skill_kb` | `list_bound_doc_ids_for_skills(require_searchable=True)` 返回非空（L759） |
| `read_reference_file` | `skill_kb_bindings` 中有 `binding_role IS NULL OR 'reference'` 的记录（L811） |
| `query_data_table` | 存在绑定的 data table（L733） |

注入段只引用 `available_tools` 中实际存在的工具名，不引用不存在的。

### 调用链改动

当前 `_build_system_prompt` 的调用点和改动：

| 调用位置 | 文件:行 | 当前状态 | 改动 |
|---------|--------|---------|------|
| default 模式主路径 | `general_task_service.py:1159` | 调用前已执行 `_build_skill_runtime_tools()` 拿到工具列表（OpenAI tool dict 格式） | 提取工具名集合 `frozenset(t["function"]["name"] for t in tools)`，传入 `available_tools` |
| deep_agent 模式路径 | `general_task_service.py:1287` | 不调用 `_build_skill_runtime_tools()`，走 `_execute_deep_agent()` 分支 | **传入 `available_tools=frozenset()`（空集合）**。deep_agent 使用沙盒执行，不暴露 default runtime tools（`search_skill_kb`、`read_reference_file` 等）。因此 Tool Wrapper 注入段不会出现在 deep_agent 的 system prompt 中 |
| 测试：`test_general_engine.py:179` | 旧签名调用 | 更新为传入 `available_tools=frozenset()` 或携带工具名的集合 |
| 测试：`test_skill_editor_backend.py:60` | 旧签名调用 | 同上 |

### 各 Pattern 注入内容（柔性化）

#### Reviewer

```
## 审查模式参考
当前技能用于审查/检查类任务。以下建议可帮助你更系统地执行：
- 如果 prompt 中定义了检查清单，建议逐条核验并给出判定和依据
- 如果有严重性分级，建议按级别分组输出结果
- 如果 prompt 未指定输出格式，可参考：逐条列出 → 按严重性分组 → 末尾总评
{仅当 "search_skill_kb" in available_tools 时追加}
- 可使用 search_skill_kb 检索绑定的审查规范
{仅当 "read_reference_file" in available_tools 时追加}
- 可使用 read_reference_file 读取绑定的参考文件
```

#### Pipeline

```
## 流程模式参考
当前技能包含多步骤流程。以下建议可帮助你更可靠地执行：
- 建议按 prompt 中定义的步骤顺序执行
- 如果某步骤有检查点/成功条件，建议在该步骤完成后验证
- 如果某步骤失败，建议停留修复而非跳过
- 输出时建议标注当前步骤，方便用户追踪进度
```

#### Generator

```
## 模板输出参考
当前技能需要结构化输出。以下建议可帮助你保持输出一致性：
- 如果 prompt 中定义了输出模板，建议按模板结构组织输出
- 建议覆盖模板中的每个字段/章节
- 保持多次运行间的输出结构一致
```

#### Tool Wrapper（仅当有 KB 工具可用时注入）

仅当 `"search_skill_kb" in available_tools or "read_reference_file" in available_tools` 时才注入此段：

```
## 知识检索参考
当前技能绑定了知识库文档。以下建议可帮助你更准确地回答：
{仅当 "search_skill_kb" in available_tools}
- 建议使用 search_skill_kb 检索相关内容，而非仅凭自身知识回答
{仅当 "read_reference_file" in available_tools}
- 可使用 read_reference_file 直接读取绑定的参考文件
- 回答时建议注明信息来源
- 如果检索不到相关内容，建议明确告知用户
```

#### Inversion — 不注入

当前 skill runtime 为单次无状态调用，无法支持"先提问 → 用户回答 → 再执行"的多轮 gating。Inversion 仅作为 authoring 引导（帮助作者在 prompt 中写明需要用户提供哪些信息），不在运行时注入。

远期需要 chat 编排层 + 状态持久化后才能实现真正的 Inversion runtime。

---

## 九、全链路写入分析

### 5 条写入路径

| # | 路径 | 入口 | 当前 `output_schema_json` 状态 | 改动 |
|---|------|------|-------------------------------|------|
| 1 | **Markdown 导入** | `skill_service._create_general_skill()` 算好 `skill_meta` → 传给 `_create_general_version(skill_meta=...)` 写入 | 空或无 | `_create_general_skill()` 调用 `normalize_skill_meta()` 构造，`_create_general_version()` 只接收并写入 |
| 2 | **Studio 创建** | `skill_studio.py` L1137 附近创建 handler | `{source, model_config}` | 合并 `skill_meta`，保留 `model_config` |
| 3 | **Studio 更新** | `skill_studio.py` L1399 附近更新 handler | 从 `latest` 复制的 `existing_output_schema` | 合并更新 `skill_meta`，保留其他字段 |
| 4 | **公开 API 版本创建** | `skills.py:171` + `skills.py:180` → `skill_service.create_skill_version()` | 调用方传入的 `output_schema`（可能无 `skill_meta`） | 在 `create_skill_version()` 中自动补充 `skill_meta` |
| 5 | **GitHub/ClawHub 导入/刷新** | `github_import_service` 两处 | 空 | 初始化 `skill_meta` |

### 合并策略（关键：不覆盖 `model_config`）

```python
def _merge_skill_meta(existing_schema: dict, skill_meta: dict) -> dict:
    """将 skill_meta 合并入 output_schema，保留其他字段。"""
    result = dict(existing_schema)  # 浅拷贝
    result["skill_meta"] = skill_meta
    return result
```

Studio 更新路径已有 `existing_output_schema` 保留机制（`skill_studio.py:1434`），在此基础上 merge `skill_meta` 即可。

### GitHub/ClawHub 导入路径

```
import_skill_from_github() Phase B:
  1. 读取 SKILL.md 内容（已有逻辑）
  2. 解析 frontmatter（已有 _parse_frontmatter）
  3. 【新增】调用规则引擎检测 pattern
  4. 【新增】构造 skill_meta，写入 output_schema_json
  5. 写入 skill_versions（已有逻辑，在 INSERT 中加入 output_schema_json）
```

`refresh_from_source()` 同理。

---

## 十、实施文件地图

| 文件 | 改动类型 | 内容 | 预估行数 |
|------|---------|------|---------|
| `backend/app/llm/prompts/meta/skill_pattern_spec.md` | **新建** | 元规范（单一事实源） | ~80 行 |
| `backend/app/api/v1/skill_studio.py` | 改 prompt + 改代码 | 织入点 A/B（prompt）+ loader 拼装 + `preview_skill` / `create_skill_from_chat` / `update_skill_prompt` 三个工具新增 `patterns` 参数 + preview handler 结构化展示 + create/update handler 调用 `normalize_skill_meta()` 写入 `skill_meta` | ~100 行 |
| `backend/app/skills_runtime/skillmd_parser.py` | 改代码 | 解析 `metadata.patterns`（string\|string[]）+ 规则引擎（含 code fence 排除）+ `normalize_skill_meta()` / `detect_patterns()` / `_normalize_pattern_list()` 三个共享 helper（**所有写入路径的唯一 skill_meta 构造入口**） | ~100 行 |
| `backend/app/services/skill_service.py` | 改代码 | `_create_general_skill` 调用 `normalize_skill_meta()` 算好 `skill_meta` 传给 `_create_general_version(skill_meta=...)`；`_create_general_version` 新增 `skill_meta` 参数并写入 `output_schema_json`；`create_skill_version` 在 `general_flexible` 门控下自动补 `skill_meta` | ~40 行 |
| `backend/app/services/github_import_service.py` | 改代码 | 导入/刷新时调用规则引擎 + 写入 `output_schema_json.skill_meta` | ~25 行 |
| `backend/app/services/general_task_service.py` | 改代码 | `_build_system_prompt` 读取 `declared_patterns` + 条件注入 + `available_tools` 参数；两处调用点传入工具名集合 | ~70 行 |

**总改动：~355 行**

### 受影响的测试文件

| 测试文件 | 需要更新的原因 |
|---------|--------------|
| `test_general_engine.py:171` | `TestBuildSystemPrompt` — 签名变更（新增 `available_tools`）；新增 pattern 注入/不注入断言 |
| `test_general_engine.py:208` | `TestDefaultToolLoop` — 验证工具名集合提取逻辑 |
| `test_skill_editor_backend.py:55` | `TestBuildSystemPrompt` — 签名变更；验证 `logic_notes` 优先级在 pattern 注入后仍正确 |
| `test_skill_studio_api.py:310` | `TestUpdateSkillPrompt` — 验证 `skill_meta` 在 update 时合并保留 `model_config`；验证 `patterns: []` 清除语义 |
| **新增** `test_skill_studio_api.py` 补充 | `TestPreviewSkill` — 验证 `preview_skill` 接收 `patterns` 参数 + 预览结果结构化包含 patterns 判定 |
| `test_skillmd_parser.py:79` | 现有 frontmatter 解析测试 — 需要同步更新以覆盖 `metadata.patterns` 字段的 string/array/缺失三种情况 |
| **新增** `test_pattern_detection.py` | 规则引擎单元测试：各 pattern 命中/未命中/code fence 排除/case-insensitive/多 pattern 组合 |
| **新增** `test_skill_meta_persistence.py` | 5 条写入路径的 `skill_meta` 持久化验证；`patterns: []` 清除语义；非法值过滤 |

---

## 十一、实施阶段

### Phase 1：元规范 + Studio 引导（纯 Prompt 层）

| 步骤 | 做什么 | 验证方式 |
|------|--------|---------|
| ① | 新建 `skill_pattern_spec.md`（元规范文件） | 人工 review |
| ② | `skill_studio.py`：织入点 A/B + loader 拼装 | Studio AI 对话创建时观察 LLM 是否识别 pattern 并引导 |

### Phase 2：规则引擎 + 全链路存储

| 步骤 | 做什么 | 验证方式 |
|------|--------|---------|
| ③ | `skillmd_parser.py`：`metadata.patterns` 解析 + 规则引擎（含预处理） | `test_pattern_detection.py` 单元测试 |
| ④ | `skill_studio.py`：`preview_skill` / `create_skill_from_chat` / `update_skill_prompt` 三个工具增加 `patterns` 参数；preview handler 结构化展示；create/update handler 调用 `normalize_skill_meta()` 写入 `skill_meta` | Studio 预览展示 patterns → 创建后查 DB → 更新后 `model_config` 未丢失 |
| ⑤ | `skill_service.py`：`_create_general_skill` 调用 `normalize_skill_meta()` 算好 `skill_meta` 传给 `_create_general_version(skill_meta=...)`；`_create_general_version` 新增 `skill_meta` 参数写入 DB；`create_skill_version` 在 `general_flexible` 门控下自动补 `skill_meta` | 导入 SKILL.md / InlineSkillEditor 保存后查 DB |
| ⑥ | `github_import_service.py`：导入/刷新路径写入 `skill_meta` | 导入 GitHub Skill 后查 DB |
| ⑦ | `test_skill_meta_persistence.py`：全链路持久化测试（覆盖 5 条路径） | CI 通过 |

### Phase 3：运行时 opt-in 软注入

| 步骤 | 做什么 | 验证方式 |
|------|--------|---------|
| ⑧ | `general_task_service.py`：读取 `declared_patterns` + 条件注入 + `available_tools` 传参（default 模式传工具名集合，deep_agent 传空集合） | 见门禁清单 |
| ⑨ | 更新已有测试 + 新增注入测试 | CI 通过 |

### 门禁清单

**Phase 1**
- [ ] `skill_pattern_spec.md` 内容中工具名为 `search_skill_kb` / `read_reference_file`
- [ ] `skill_pattern_spec.md` 中 Inversion 标注为 "authoring-only"
- [ ] Studio AI 对话创建能识别 pattern 并引导用户
- [ ] Studio LLM 调用 `create_skill_from_chat` 时传入 `patterns` 参数（而非生成 frontmatter）

**Phase 2**
- [ ] 规则引擎排除 code fence / blockquote 内容后检测
- [ ] 英文关键词 case-insensitive 匹配
- [ ] 5 条写入路径均正确写入 `skill_meta`（Markdown 导入 / Studio 创建 / Studio 更新 / 公开 API / GitHub 导入）
- [ ] `create_skill_version()` 中 `medical_strict` 不触发 `skill_meta` 逻辑（门控验证）
- [ ] 调用方传入的 `skill_meta` 经过 `normalize_skill_meta()` 校验后再存储（不直接信任）
- [ ] `declared_patterns` 和 `detected_patterns` 存储前按 Pipeline > Reviewer > Generator > Tool Wrapper 归一化排序
- [ ] Studio 更新路径保留已有 `model_config` 不被覆盖
- [ ] 无 pattern 的旧 Skill → 无 `skill_meta` 字段，行为不变

**Phase 3**
- [ ] `declared_patterns` 非空 → 运行时追加对应软提示
- [ ] `declared_patterns` 为空但 `detected_patterns` 非空 → 运行时**不**追加（不看 `pattern_source`）
- [ ] Tool Wrapper 注入仅在 `available_tools` 包含 `search_skill_kb` 或 `read_reference_file` 时出现
- [ ] Reviewer 注入中的工具引用只引用 `available_tools` 中实际存在的工具
- [ ] 注入段使用"建议"而非"必须"措辞，不覆盖作者 prompt 中的自定义格式
- [ ] Inversion 不出现在运行时注入中
- [ ] `_build_system_prompt` default 调用点（L1159）传入实际工具名集合
- [ ] `_build_system_prompt` deep_agent 调用点（L1287）传入 `frozenset()`（空集合）
- [ ] Studio update 路径：`patterns: []` 清除后 `pattern_source` 重算为 `"rule_engine"` 或 `"none"`（不残留 `"studio"`）
- [ ] 已有测试 `TestBuildSystemPrompt`、`test_skillmd_parser` 通过（签名变更 + 旧行为未被破坏）

---

## 十二、关键约束

1. **不影响医学 Skill**：`medical_strict` 走原有编译验证链路，元规范只作用于 `general_flexible`
2. **向后兼容**：所有新增字段可选，旧 Skill 不受影响
3. **保守检测**：排除 code fence / blockquote；英文 case-insensitive；宁可漏检不误判
4. **不改用户 prompt**：规则引擎只提取 metadata，不修改 prompt 内容
5. **opt-in 注入**：运行时行为指令仅在 `declared_patterns` 非空时注入。`pattern_source` 不参与注入判断
6. **软提示而非硬规则**：注入段使用"建议"/"参考"措辞，作者 prompt 中的格式定义优先级更高
7. **不干预导入 Skill**：GitHub/ClawHub 导入的 Skill 原作者不写 `metadata.patterns`，`declared_patterns` 为空，不触发注入
8. **工具名正确**：运行时是 `search_skill_kb` 和 `read_reference_file`，不是 `search_knowledge_base`
9. **工具引用精确匹配**：注入段仅引用 `available_tools` 集合中实际存在的工具名，不引用未暴露的工具
10. **`patterns: []` 语义明确**：空数组表示显式清除已有声明，关闭运行时注入；不传参数表示保持不变
11. **Inversion 仅 authoring**：当前 skill runtime 为单次无状态，Inversion 不进入 Phase 3，远期需 chat 编排 + 状态持久化
12. **单一事实源**：元规范文件通过 `prompt_loader` 加载，不手动复制到其他位置
13. **合并不覆盖**：`output_schema_json` 写入 `skill_meta` 时必须保留已有的 `model_config` 等字段
14. **helper 统一归属**：`normalize_skill_meta()` / `detect_patterns()` / `_normalize_pattern_list()` 全部定义在 `skillmd_parser.py`，所有写入路径统一 import，不重复实现

---

## 附录 A：评审修正记录

### 第一轮评审修正（v1 → v2）

| 评审点 | 原计划问题 | 修正 |
|--------|-----------|------|
| P1-1 主创建路径遗漏 | 只覆盖 `_create_general_version` | 扩展到 4 条写入路径（第四+九节） |
| P1-2 Studio 产物不对齐 | 引导 LLM 生成 SKILL.md frontmatter | 改为生成 `prompt_template` + `patterns` 参数（第四节） |
| P1-3 工具名错误 | 使用 `search_knowledge_base` | 改为 `search_skill_kb` / `read_reference_file`，且条件注入（第八节） |
| P1-4 Inversion 不可行 | 当作运行时注入 | 降级为 authoring-only（第八节 + 决策 #11） |
| P2-1 数据契约不完整 | frontmatter 单值 vs 数组 | 定义 `declared_patterns` + `detected_patterns` 双字段 + 合并逻辑（第三节） |
| P2-2 注入过于硬编码 | "严格按以下流程"/"必须" | 改为"建议"/"参考"软提示（第八节 + 决策 #13） |
| P2-3 规则引擎不够保守 | 无 code fence 排除 | 增加预处理（排除 code fence/blockquote）+ case-insensitive（第五节） |
| P2-4 实施地图缺面 | 缺导入路径和测试 | 补全 GitHub 导入 + 5 个受影响测试文件（第十节） |
| P3 单一事实源缺失 | 手贴全文到 Studio prompt | 改用 `prompt_loader` 加载 + Studio prompt 只放短引用（第六+七节） |

### 第二轮评审修正（v2 → v3）

| 评审点 | v2 遗留问题 | 修正 |
|--------|-----------|------|
| P1 `pattern_source` 契约不一致 | 决策表写 `pattern_source=="frontmatter"` 门控，正文用 `declared_patterns`，且不覆盖 Studio 来源 | 统一为 `declared_patterns` 非空即注入（决策 #9 修正）；`pattern_source` 降为纯信息字段，补全 `"studio"` / `"studio+rule_engine"` 枚举值；`declared_patterns` 来源汇总表（第三节） |
| P1 `has_kb_bindings: bool` 过粗 | 单布尔值无法区分 `search_skill_kb` 和 `read_reference_file` 各自的暴露条件 | 改为 `available_tools: frozenset[str]`（决策 #16）；注入段按工具名逐个检查是否在集合中（第八节） |
| P2 调用链改动不落地 | 知道要改签名但没说每个调用点怎么改 | 补全调用链改动表（第八节）：两个调用点 + 两个测试文件 |
| P2 loader 不解决 token 压力 | 用 loader 加载全文只解决了维护问题 | 承认 token 增量，明确 V1 可接受；V2 远期优化方案：拆分 per-pattern 文件按需加载（第七节） |
| P2 `patterns` 参数契约不完整 | 缺 JSON Schema、空数组语义、非法值处理 | 新增完整 JSON Schema（含 enum 约束）；定义 `[]` = 显式清除、不传 = 保持不变、非法值静默忽略（第四节 4.1） |
| P2 frontmatter 示例 YAML 无效 | 同一 block 重复 `patterns` 键 | 拆分为两个独立 YAML 示例（第三节） |
| P3 函数名引用不准确 | `_execute_create_skill_from_chat()` 可能搜不到 | 改为引用 `skill_studio.py L1137 附近的创建 handler`（第四节） |
| P3 测试地图缺 `test_skillmd_parser.py` | parser 改了但旧测试未列入 | 补入受影响测试文件表（第十节） |

### 第三轮评审修正（v3 → v4）

| 评审点 | v3 遗留问题 | 修正 |
|--------|-----------|------|
| P1 `skills.py` 公开 API 未覆盖 | "全链路"只有 4 条路径，遗漏 `skills.py:171` / `:180` + InlineSkillEditor | 扩展到 5 条写入路径（第三节写入时机表 + 路径 4 详细说明）；`create_skill_version()` 中自动补充 `skill_meta` |
| P1 deep_agent `available_tools` 不闭合 | 写"同上"但 deep_agent 不调用 `_build_skill_runtime_tools()` | 调用链表明确：deep_agent 传 `frozenset()`（空集合），因其使用沙盒执行不暴露 default runtime tools |
| P2 update 路径缺 `pattern_source` / `detected_at` 重算规则 | `patterns: []` 清空后元数据可能自相矛盾 | 新增第四节 4.4：`_compute_skill_meta()` 函数，每次写入基于最终状态重算；4 种场景示例表 |
| P2 `declared_patterns` 顺序不稳定 | Studio 传入的数组顺序未规范化 | 决策 #18：存储和注入前统一按 Pipeline > Reviewer > Generator > Tool Wrapper 排序；合并逻辑中增加排序步骤 |
| P3 Phase 3 `has_kb_bindings` 残留 | 步骤 ⑧ 仍写旧参数名 | 改为 `available_tools` |
| P3 JSON Schema description 中 inversion 误导 | 说"启用运行时增强"但 inversion 不注入 | 改为"inversion 仅记录为元数据用于 authoring 引导，不触发运行时注入" |

### 第四轮评审修正（v4 → v5）

| 评审点 | v4 遗留问题 | 修正 |
|--------|-----------|------|
| P1 路径 4 缺 `execution_profile` 门控 | `create_skill_version()` 被医学路径复用，自动补 `skill_meta` 会误伤 `medical_strict` | 加入 `execution_profile == "general_flexible"` 门控（路径 4 说明）|
| P1 调用方传入的 `skill_meta` 绕过校验 | "直接使用不覆盖"跳过归一化/排序/来源重算 | 新增 `normalize_skill_meta()` 统一入口——所有路径（含调用方传入）都必须经过校验；`detected_patterns` 从 `logic_notes` 重新检测，不信任调用方 |
| P3 两处"4 条写入路径"残留 | 决策表 #15 和测试说明仍写旧值 | 全部更新为"5 条" |

### 第五轮评审修正（v5 → v6）

| 评审点 | v5 遗留问题 | 修正 |
|--------|-----------|------|
| P1 `pattern_source` 枚举缺 `"api"` | 路径 4 传 `source_type="api"` 但枚举表无此值；`_compute_skill_meta()` 注释只接受 `"frontmatter"\|"studio"` | 枚举表补全 `"api"` / `"api+rule_engine"`；`source_type` 改为接受任意字符串，由拼接逻辑自动生成合法 `pattern_source` |
| P1 `normalize_skill_meta()` 未将 declared 合并入 detected | 前文定义 `detected_patterns = 去重合并(declared + engine)`，但旧 helper 只传 engine 给 `_compute_skill_meta()` | 重写为单一 `normalize_skill_meta()` 函数，内部显式执行 `detected = dedupe(declared + engine_patterns)` |
| P2 Studio 路径仍有独立校验逻辑 | handler 描述中自行过滤/排序/设 `pattern_source`，与"统一走 `normalize_skill_meta()`"原则矛盾 | Studio 创建/更新章节（4.2/4.3）重写为"仅提取 `declared_raw` 和 `logic_notes`，传入 `normalize_skill_meta()`，不自行处理"；新增 4.5 节各路径调用参数对照表 |

### 第六轮评审修正（v6 → v7）

| 评审点 | v6 遗留问题 | 修正 |
|--------|-----------|------|
| P1 `patterns: []` 清除场景示例的 detected 写错 | 写"沿用旧 detected_patterns"，但 helper 是每次从 logic_notes 重新计算 | 关键场景表重写：所有走 helper 的场景 detected = `dedupe(declared ∪ engine)`，基于当次 logic_notes 重新计算，不沿用旧值 |
| P2 `preview_skill` 未纳入 patterns 契约 | 模式判定在预览阶段无结构化展示，用户无法确认 | 新增 4.2 节：`preview_skill` 加入 `patterns` 可选参数 + 预览结果结构化展示 |
| P2 `available_tools` 提取表达式与真实数据结构不一致 | 写 `{t.name for t in tools}` 但实际是 OpenAI tool dict | 改为 `frozenset(t["function"]["name"] for t in tools)` |
| P3 helper 归属模块未锁死 | 未指定 `normalize_skill_meta()` 等 helper 放在哪个模块 | 明确归属 `skillmd_parser.py`（4.5 节 + 文件地图更新）；所有调用方统一 import，GitHub 导入不重复实现 |

### 第七轮评审修正（v7 → v8）

| 评审点 | v7 遗留问题 | 修正 |
|--------|-----------|------|
| P1 Markdown 导入路径 declared_raw 传递方式未锁死 | `_create_general_version()` 拿不到 `parse_result.frontmatter` 中的 `metadata.patterns` | 新增路径 1 详细说明：由 `_create_general_skill()` 从 `parse_result.frontmatter` 提取 `declared_raw` 显式传参；不混入 overrides，不重解析 |
| P2 `preview_skill` 未落入文件地图/步骤/测试 | 正文 4.2 要求了但文件地图、Phase 步骤、测试清单遗漏 | 文件地图 skill_studio.py 描述补入 `preview_skill`；Phase 2 步骤 ④ 明确列出三个工具；测试清单新增 `TestPreviewSkill` |
| P3 来源汇总表缺公开 API 路径 | `declared_patterns` 来源表和合并逻辑步骤 1 只写了 Markdown/GitHub/Studio | 来源表扩展为 5 行（补入路径 4 公开 API）；合并逻辑步骤 1 补入"路径 4：从 output_schema.skill_meta.declared_patterns 读取" |

### 第八轮评审修正（v8 → v9）

| 评审点 | v8 遗留问题 | 修正 |
|--------|-----------|------|
| P1 `declared_raw` 类型未 coerce | helper 签名 `list[str] \| None`，frontmatter 单值 `"reviewer"` 传入后会被当 iterable 逐字符处理 | 签名改为 `str \| list[str] \| None`，helper 最前面统一 coerce 为 list；`_normalize_pattern_list` 也加 `isinstance(p, str)` 防御 |
| P1 body vs full_content 矛盾 | 路径 1 说传 `full_content`，表说传 `body`，但规则引擎既需 body 结构信号又需 frontmatter 字段信号 | helper 改为显式接收 `frontmatter: dict` + `body: str` 两个输入；规则引擎函数改为 `detect_patterns(frontmatter, body)`；4.6 表全列更新 |
| P3 关键约束编号 10 重复 | 两个 10. | 重新编号 10-14 |

### 第九轮评审修正（v9 → v10）

| 评审点 | v9 遗留问题 | 修正 |
|--------|-----------|------|
| P1 Markdown 导入路径参数传递仍未锁死 | `_create_general_version()` 拿不到 `frontmatter` 和 `body`，implementer 需自己决定 | 锁死方案：`_create_general_skill()` 先调用 `normalize_skill_meta()` 算好 `skill_meta`，再作为 `skill_meta: dict \| None` 显式参数传给 `_create_general_version()`；后者只负责写入，不调 helper 不解析 |
| P2 Studio 创建 handler 残留旧签名 | 写 `normalize_skill_meta(declared_raw, logic_notes, source_type)` | 改为 `normalize_skill_meta(declared_raw, frontmatter={}, body=body, source_type="studio")` |
| P2 旧函数名 `detect_patterns_from_text` 残留 | 4.5 节和文件地图仍用旧名 | 全局替换为 `detect_patterns()`；检测优先级段落同步改为 `detect_patterns(frontmatter, body)` 描述 |

### 第十轮评审修正（v10 → v11）

| 评审点 | v10 遗留问题 | 修正 |
|--------|-----------|------|
| P1 高层合并逻辑步骤 2 仍写"检测 body/logic_notes" | 与 `detect_patterns(frontmatter, body)` 契约不一致 | 改为 `detect_patterns(frontmatter, body) → engine_patterns`，标注 frontmatter 用于字段信号、body 用于结构信号 |
| P1 路径 1 在总表/文件地图/Phase 步骤中残留旧落点 | 第三节总表写"入口是 _create_general_version()"；第十节文件地图写"_create_general_version 调用规则引擎"；Phase ⑤ 写"传 declared_raw 给 _create_general_version" | 三处统一改为：`_create_general_skill()` 调用 `normalize_skill_meta()` 算好 → `_create_general_version(skill_meta=...)` 只写入 |

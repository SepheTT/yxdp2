# Skill 创建流程升级 — 引导式采集 + 文件角色 + 内容注入

> **Authoritative spec v2** — 解决了 v1 中正文与 review 的冲突，所有设计决策已收敛为唯一版本。

> 目标：通过改造 `_STUDIO_SYSTEM_PROMPT` + 新增 tool + 增强文件内容注入 + 双轨存储架构，让 AI-Create 对话质量接近 skill-creator 的引导水准，支持"上传规范文档 → 生成审核类 Skill"，并支持结构化数据（CSV/Excel）和非结构化文档（PDF/Word）分别进入 PG 表和向量库，skill 运行时按需查询不同存储。

## 一、问题诊断

当前 AI-Create（`skill_studio.py`）与 skill-creator 的差距集中在六个层面：

### 1. 流程门禁只靠文字，没有机制强制

skill-creator 的做法：写完 SKILL.md 后**必须**先写测试用例，再跑 eval，再看结果——每一步都是独立脚本，物理上无法跳过。

当前 AI-Create：system prompt 写了"阶段 1 → 2 → 3 → 4"，但 LLM 完全可以在一轮对话里跳过任何阶段。实际观察中，LLM 经常在用户说了一句话后就直接调 `create_skill_from_chat`，跳过了需求采集。

### 2. 四个 Tool 全是"动作型"，缺少"采集型"

| Tool | 类型 | 作用 |
|------|------|------|
| preview_skill | 动作 | 展示配置 |
| create_skill_from_chat | 动作 | 写入 DB |
| test_skill_prompt | 动作 | 跑一次 LLM |
| update_skill_prompt | 动作 | 更新 DB |

没有任何一个 tool 用来**收集和确认需求**。

### 3. 阶段 1 的引导问题太抽象

当前 prompt 只说"通过以下核心问题分步引导"，列了 4 个大方向。LLM 容易合并成一段话一次问完。

### 4. 非结构化文件（PDF/Word）内容对 LLM 不可见

| 文件类型 | `read_file_structure` 返回 | `format_file_context` 注入 system prompt |
|---------|---------------------------|----------------------------------------|
| CSV/Excel | 列名 + 样例行 + 行数 | 完整的表头、示例数据表格 |
| PDF/Word | `{"file_type": "unknown", "sheets": []}` | **仅文件名，无内容** |

LLM 只知道"用户上传了一个病历质控规范.pdf"，但完全不知道文件里写了什么规则。

### 5. 文件角色未区分：依据 vs 处理对象

| | 依据文件（Reference） | 处理对象文件（Target/Sample） |
|--|--|--|
| 举例 | 卫健委病历质控规范.pdf | 一份样例病历.pdf |
| 创建时的作用 | LLM 读内容 → 提炼规则 → 写进 prompt | LLM 读结构 → 了解要处理什么格式的数据 |
| 运行时的作用 | 永久绑定为 KB，检索规范条款辅助推理 | **不绑定**；用户每次运行时自己上传类似文件 |

当前系统的问题：

1. `format_file_context` 只按**文件类型**区分（CSV/Excel → "绑定到 deep_agent 沙箱 /input/"，PDF/Word → "知识库文件"），不按用户意图区分
2. 这两段预判性文字会与"先确认角色再分流"的新流程产生矛盾指令

### 6. 结构化关系数据缺乏合适的存储和查询路径

CSV 进向量库会丢失表间关系（外键 JOIN），BM25 无法做精确 WHERE 过滤。当前缺少"结构化数据 → 关系型存储 → SQL 查询"的路径。

---

## 二、改造方案

### 改造 1：文件内容提取 + `format_file_context` 全面中性化

**目标**：让 AI-Create 的 LLM 能"看到"上传文件的内容，同时**不预判任何文件的角色**。

**文件**：`backend/app/services/file_preview_service.py`

#### 1.1 新增 `_read_document_text()` 函数

**复用已有 `docling_parser`**（`backend/app/parsing/docling_parser.py`），不引入新依赖：

```python
from app.parsing.docling_parser import parse_document

MAX_UNSTRUCTURED_CHARS = 6000  # 约 3000 汉字

def _read_document_text(path: Path, *, max_chars: int = MAX_UNSTRUCTURED_CHARS) -> str:
    """Extract text from PDF/DOCX/TXT for AI-Create context injection.

    Uses the existing docling_parser which supports PDF (pymupdf/docling/OCR),
    DOCX (XML extraction), DOC (textutil), TXT, etc.
    Returns plain text truncated to max_chars. Never raises.
    """
    try:
        result = parse_document(path)
        text = result.text or ""
        return text[:max_chars].strip()
    except Exception:
        logger.warning("Failed to extract text from %s", path, exc_info=True)
        return ""
```

> **设计决策 D2**：不引入 `python-docx`（不在 pyproject.toml 中），复用 `docling_parser.parse_document()`。避免 AI-Create 预览和 KB ingestion 对同一文件解析结果不一致。
>
> **设计决策 D4**：不单独调 LLM 做摘要（增加 10-20s 延迟无必要）。直接注入 ≤6000 字符原文，让 AI-Create 的 LLM 自行阅读和提炼。

#### 1.2 修改 `read_file_structure()`

```python
def read_file_structure(stored_path: str, *, max_sample_rows: int = MAX_SAMPLE_ROWS) -> dict[str, Any]:
    p = Path(stored_path)
    suffix = p.suffix.lower()

    if suffix in (".csv", ".tsv"):
        return _read_csv(p, delimiter="\t" if suffix == ".tsv" else ",", max_rows=max_sample_rows)
    elif suffix == ".xlsx":
        return _read_xlsx(p, max_rows=max_sample_rows)
    else:
        # ★ PDF/Word/TXT：提取文本摘要
        text = _read_document_text(p)
        file_type = suffix.lstrip(".") if suffix else "unknown"
        return {
            "file_type": file_type,
            "sheets": [],
            "text_excerpt": text,  # 新字段
        }
```

#### 1.3 `format_file_context()` 全面中性化

> **设计决策 D8**：结构化文件区域也必须中性化，删除 "将绑定到 deep_agent 沙箱的 /input/ 目录"（`file_preview_service.py` 第 124 行）。否则 LLM 同时收到"先确认角色"和"这些数据文件一定进 deep_agent"两套矛盾指令，data_source→default+SQL 路径会被 system prompt 打断。

**同时改掉结构化和非结构化两个区域**：

```python
TOTAL_TEXT_BUDGET = 12000  # 所有文件 text_excerpt 合计上限

def format_file_context(file_structures: list[dict]) -> str:
    lines = []
    structured = [fs for fs in file_structures if fs.get("file_type") in ("csv", "tsv", "xlsx")]
    unstructured = [fs for fs in file_structures if fs not in structured]

    # ── 结构化文件（CSV/Excel）──
    if structured:
        lines.append("## 用户已选择的结构化数据文件\n")
        lines.append("以下文件的角色尚未确定。请在对话中引导用户确认每个文件是"
                      "「运行时数据源 data_source」还是「处理样例 sample」。\n")
        for i, fs in enumerate(structured, 1):
            file_id = fs.get("file_id", "unknown")
            name = fs.get("original_name", "未知文件")
            lines.append(f"### 数据文件 {i}: {name} (id: {file_id})\n")
            for sheet in fs.get("sheets", []):
                sheet_name = sheet.get("sheet_name", "Sheet")
                columns = sheet.get("columns", [])
                sample_rows = sheet.get("sample_rows", [])
                total_rows = sheet.get("total_rows", 0)
                lines.append(f"**{sheet_name}**（{total_rows} 行）\n")
                if columns:
                    lines.append("列名: " + ", ".join(columns) + "\n")
                if sample_rows:
                    lines.append("示例数据（前 3 行）:\n```")
                    lines.append(" | ".join(columns))
                    lines.append("-|-".join(["---"] * len(columns)))
                    for row in sample_rows[:3]:
                        lines.append(" | ".join(str(v) for v in row))
                    lines.append("```\n")
        lines.append("")

    # ── 非结构化文件（PDF/Word/TXT）──
    if unstructured:
        per_file_budget = min(MAX_UNSTRUCTURED_CHARS,
                              TOTAL_TEXT_BUDGET // max(len(unstructured), 1))

        lines.append("## 用户已选择的文档文件\n")
        lines.append("以下文件的角色尚未确定。请在对话中引导用户确认每个文件是"
                      "「参考依据 reference」还是「处理样例 sample」。")
        lines.append("**请仔细阅读文件内容摘要，帮助你理解文件内容并引导用户。**\n")

        for i, fs in enumerate(unstructured, 1):
            file_id = fs.get("file_id", "unknown")
            name = fs.get("original_name", "未知文件")
            excerpt = fs.get("text_excerpt", "")
            lines.append(f"### 文档 {i}: {name} (id: {file_id})\n")
            if excerpt:
                display_text = excerpt[:per_file_budget]
                if len(excerpt) > per_file_budget:
                    last_nl = display_text.rfind("\n")
                    if last_nl > per_file_budget * 0.5:
                        display_text = display_text[:last_nl]
                    display_text += "\n\n（…后续内容已截断…）"
                lines.append(f"```text\n{display_text}\n```\n")
            else:
                lines.append("（未能提取文本内容）\n")

        lines.append("")

    return "\n".join(lines)
```

> **设计决策 D1**：每个文件条目展示 `file_id` 和 `original_name`。后续 `confirm_requirements` 中的 `file_roles` 通过 `file_id` 引用，避免同名文件匹配错误。

#### 1.4 影响评估

- **改 1 个文件**：`file_preview_service.py`
- **无新依赖**：复用 `docling_parser.parse_document()`（已在 deps 中的 docling/pymupdf）
- **不引入** `python-docx` 或 `pandas`（均不在 pyproject.toml 中）
- **Token 增加**：单文件 ≤6000 字符（~2000-3000 token），多文件总量 ≤12000 字符（~4000-6000 token）

---

### 改造 2：新增 `confirm_requirements` 工具（硬门禁）

新增一个 tool，LLM **必须**在调 `preview_skill` 之前先调它，把采集到的需求结构化提交。不写 DB，做校验返回缺失项。

**文件**：`backend/app/api/v1/skill_studio.py`

#### 2.1 Tool 定义

```python
{
    "type": "function",
    "function": {
        "name": "confirm_requirements",
        "description": (
            "在调用 preview_skill 之前必须先调用此工具。"
            "将对话中采集到的需求结构化提交，系统会检查是否完整。"
            "如果有缺失项，必须继续追问用户后重新提交。"
            "只有返回 status=complete 后才能调用 preview_skill。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "skill_name": {
                    "type": "string",
                    "description": "技能名称"
                },
                "core_function": {
                    "type": "string",
                    "description": "核心功能的一句话描述"
                },
                "runtime_mode": {
                    "type": "string",
                    "enum": ["default", "deep_agent"],
                    "description": "已确认的运行模式"
                },
                "trigger_examples": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "至少 2 个不同的用户触发 prompt 示例",
                    "minItems": 2
                },
                "expected_output_format": {
                    "type": "string",
                    "description": "期望的输出格式描述"
                },
                "data_source": {
                    "type": "string",
                    "description": "数据来源描述"
                },
                "file_roles": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "file_id": {
                                "type": "string",
                                "description": "文件 ID（对应 system prompt 中展示的 id）"
                            },
                            "role": {
                                "type": "string",
                                "enum": ["reference", "data_source", "sample"],
                                "description": "reference=依据文件, data_source=运行时数据源, sample=处理样例"
                            },
                            "purpose": {
                                "type": "string",
                                "description": "简述该文件的用途"
                            }
                        },
                        "required": ["file_id", "role"]
                    },
                    "description": "对每个上传文件的角色分类（无文件时留空数组）"
                },
                "reference_doc_summary": {
                    "type": "string",
                    "description": "从 role=reference 的文件中提炼的关键规则摘要"
                },
                "edge_cases": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "已讨论的边界情况"
                },
                "sample_input": {
                    "type": "string",
                    "description": "一个具体的样例输入"
                },
                "sample_output_sketch": {
                    "type": "string",
                    "description": "期望输出的大致描述"
                }
            },
            "required": [
                "skill_name", "core_function", "runtime_mode",
                "trigger_examples", "expected_output_format",
                "data_source", "sample_input"
            ]
        }
    }
}
```

> **设计决策 D1**：`file_roles` 中用 **`file_id`** 作为文件标识，非 `file_name`/`original_name`。绑定错误会被持久化到 KB 或 PG 表，不能用展示名做判定。
>
> **设计决策 D5**：`trigger_examples` 最低要求 **≥2**。简单 skill 3 条偏多，LLM 可主动补第 3 条。

#### 2.2 后端校验逻辑

```python
def _execute_confirm_requirements(args: dict, *, context: dict | None = None) -> str:
    missing = []
    warnings = []

    # ── 必填检查 ──
    if not args.get("skill_name", "").strip():
        missing.append("skill_name: 请确认技能名称")
    if not args.get("core_function", "").strip():
        missing.append("core_function: 请描述核心功能")
    if not args.get("runtime_mode"):
        missing.append("runtime_mode: 请确认运行模式（default / deep_agent）")

    triggers = args.get("trigger_examples", [])
    if len(triggers) < 2:
        missing.append(f"trigger_examples: 当前 {len(triggers)} 个，至少需要 2 个")

    if not args.get("expected_output_format", "").strip():
        missing.append("expected_output_format: 请描述期望的输出格式")
    if not args.get("data_source", "").strip():
        missing.append("data_source: 请描述数据来源")
    if not args.get("sample_input", "").strip():
        missing.append("sample_input: 请提供一个具体的样例输入")

    # ── 文件角色检查（用 file_id 匹配）──
    uploaded_file_ids = set((context or {}).get("file_ids", []))
    file_roles = args.get("file_roles", [])

    if uploaded_file_ids and not file_roles:
        missing.append("file_roles: 用户已上传文件，必须对每个文件标注角色")
    elif file_roles:
        role_file_ids = {f.get("file_id") for f in file_roles}
        unknown_ids = role_file_ids - uploaded_file_ids
        if unknown_ids:
            warnings.append(f"file_roles 中包含未知 file_id: {unknown_ids}")
        untagged = uploaded_file_ids - role_file_ids
        if untagged:
            missing.append(f"以下文件未标注角色: {untagged}")

        ref_files = [f for f in file_roles if f.get("role") == "reference"]
        has_ref_summary = bool(args.get("reference_doc_summary", "").strip())
        if ref_files and not has_ref_summary:
            warnings.append(
                f"已标注 {len(ref_files)} 个依据文件，但 reference_doc_summary 为空。"
                "建议从依据文件中提炼关键规则写入此字段。"
            )

        # data_source 只限结构化文件 — 不支持的格式直接阻断（进 missing，非 warning）
        _SUPPORTED_DS_EXTS = {"csv", "tsv", "xlsx"}
        ds_files = [f for f in file_roles if f.get("role") == "data_source"]
        for f in ds_files:
            fid = f.get("file_id", "")
            file_meta = (context or {}).get("file_meta", {}).get(fid, {})
            ext = file_meta.get("extension", "").lower()
            if ext and ext not in _SUPPORTED_DS_EXTS:
                hint = "旧版 .xls 不受支持，请转换为 .xlsx。" if ext == "xls" else ""
                missing.append(
                    f"文件 {fid}（.{ext}）不能作为 data_source。"
                    f"仅支持 CSV/TSV/XLSX。{hint}"
                    "请修改该文件的角色为 reference 或 sample，或上传支持的格式。"
                )

    # ── 质量警告 ──
    if args.get("core_function", "") and len(args["core_function"]) < 10:
        warnings.append("core_function 描述过短，建议补充更多细节")
    if not args.get("edge_cases"):
        warnings.append("未讨论边界情况，建议至少确认：空结果怎么处理？")
    if not args.get("sample_output_sketch"):
        warnings.append("未提供期望输出草稿，建议补充以便后续验证")

    if missing:
        return json.dumps({
            "status": "incomplete",
            "missing": missing,
            "warnings": warnings,
            "message": "需求不完整，请继续与用户确认上述缺失项后重新提交"
        }, ensure_ascii=False)

    # ── 成功：构建文件绑定计划（用 file_id）──
    ref_ids = [f["file_id"] for f in file_roles if f.get("role") == "reference"]
    ds_ids = [f["file_id"] for f in file_roles if f.get("role") == "data_source"]
    sample_ids = [f["file_id"] for f in file_roles if f.get("role") == "sample"]

    return json.dumps({
        "status": "complete",
        "summary": {
            "skill_name": args["skill_name"],
            "runtime_mode": args["runtime_mode"],
            "core_function": args["core_function"],
            "trigger_count": len(triggers),
        },
        "file_binding_plan": {
            "bind_as_kb": ref_ids,           # file_ids → 切片进向量库
            "import_as_table": ds_ids,        # file_ids → PG 动态建表（阶段 II）
            "sample_only": sample_ids,        # file_ids → 不绑定
        },
        "confirmed_args": args,  # 完整参数，供下游 tool 提取
        "warnings": warnings,
        "message": "需求采集完整，可以继续调用 preview_skill"
    }, ensure_ascii=False)
```

#### 2.3 跨轮状态处理

> **设计决策 D6**：endpoint 是 stateless 的（`skill_studio.py` 第 1 行），每次请求重建 `tool_context`（第 948 行）。**不用 `tool_context` flag 存确认态**——跨轮会丢失。
>
> 正确做法：**每轮从 `llm_messages` 扫描 tool result**。`_build_llm_messages()`（第 531-595 行）已经会从前端回放的 `StudioToolInvocationPart(state="result")` 重建 `{"role": "tool", "content": result_json}` 消息。所以"请求 A 中 confirm → 请求 B 中 create"这条链路是有效的。

```python
def _find_tool_call_ids_by_name(messages: list[dict], tool_name: str) -> set[str]:
    """从 assistant 消息的 tool_calls 中找到所有匹配 tool_name 的 tool_call_id。

    注意：{"role": "tool"} 消息本身不含 name 字段（OpenAI 规范），
    必须通过 tool_call_id 反查 assistant 消息的 tool_calls[].function.name。
    """
    ids = set()
    for msg in messages:
        if msg.get("role") != "assistant":
            continue
        for tc in msg.get("tool_calls", []):
            if tc.get("function", {}).get("name") == tool_name:
                ids.add(tc["id"])
    return ids


def _extract_confirmed_requirements(messages: list[dict]) -> dict | None:
    """从 llm_messages 中找到最近一次 confirm_requirements 的成功返回。

    返回完整的 confirmed_args 字典（含 file_roles, reference_doc_summary 等），
    或 None（未找到成功记录）。

    实现：先从 assistant 消息中找所有 name=="confirm_requirements" 的 tool_call_id，
    再反向遍历 tool result 消息，只匹配这些 id 中 status==complete 的。
    """
    confirm_ids = _find_tool_call_ids_by_name(messages, "confirm_requirements")
    if not confirm_ids:
        return None

    # 反向遍历找最近的成功结果
    for i in range(len(messages) - 1, -1, -1):
        msg = messages[i]
        if msg.get("role") != "tool":
            continue
        if msg.get("tool_call_id") not in confirm_ids:
            continue
        try:
            content = json.loads(msg.get("content", ""))
            if isinstance(content, dict) and content.get("status") == "complete":
                return content.get("confirmed_args")
        except (json.JSONDecodeError, TypeError):
            continue
    return None


def _has_confirmed_requirements(messages: list[dict]) -> bool:
    return _extract_confirmed_requirements(messages) is not None
```

> **设计决策 D11**：门禁必须**绑定到 tool 名**，不能仅靠 JSON 内容猜语义。`{"role": "tool"}` 消息没有 `name` 字段（OpenAI 规范），所以先从 assistant 消息的 `tool_calls[].function.name` 收集 `confirm_requirements` 的 `tool_call_id`，再用 `tool_call_id` 精确匹配 tool result。

门禁检查在 `generate()` 中执行 tool 前：

```python
# generate() 中，tool 执行前检查
if tc["name"] in ("preview_skill", "create_skill_from_chat"):
    if not _has_confirmed_requirements(llm_messages):
        result = json.dumps({
            "error": "必须先调用 confirm_requirements 并获得 status=complete，才能调用此工具。"
        }, ensure_ascii=False)
        # 直接作为 tool result 返回，不执行实际 handler
        ...
        continue
```

#### 2.4 数据下传给下游 tool

> **设计决策 D7**：下游 tool 需要 `confirm_requirements` 收集的结构化数据。不能靠 `tool_context`（跨轮丢失），但可以把 `llm_messages` 的**引用**注入 `tool_context`——因为 `tool_context` 和 `llm_messages` 都是 `generate()` 外层闭包中的变量，同一请求内 `tool_context` 持有的引用始终指向最新的 `llm_messages`。

**实现方式**：不改 handler 签名（保持 `(args, *, context)` 与现有 4 个 handler 一致），而是在 dispatcher 调用前将 `llm_messages` 注入 `tool_context`：

```python
# generate() 中，tool 执行循环的开头（skill_studio.py 第 994 行附近）
# 在 partial(executor, tc["args"], context=tool_context) 之前：
tool_context["_llm_messages"] = llm_messages  # 注入引用，不是拷贝
```

> **设计决策 D14**：`confirm_requirements` 的 `data_source` 校验需要文件扩展名（第 358-364 行），但 `tool_context` 原始构造（第 948 行）只含 `user_id` 和 `file_ids`，没有扩展名信息。
>
> 解决方式：在 `tool_context` 构造后、`generate()` 之前，从已构建的 `file_structures` 提取 `file_meta`：

```python
# skill_studio.py — tool_context 构造区（第 948 行之后）
if file_structures:
    tool_context["file_meta"] = {
        fs["file_id"]: {
            "extension": os.path.splitext(fs.get("original_name", ""))[1].lstrip(".").lower(),
            "original_name": fs.get("original_name", ""),
        }
        for fs in file_structures
    }
```

> `file_structures` 在第 926-936 行已构建完毕，每项包含 `file_id`（第 934 行）和 `original_name`（第 935 行）。`os.path.splitext` 是 stdlib，无新依赖。`file_meta` 随 `tool_context` 同生命周期——同请求内有效，跨轮不需要持久化（扩展名不变）。

现有 dispatcher 调用 `partial(executor, tc["args"], context=tool_context)`（第 1008 行）**无需修改**。handler 通过 `context.get("_llm_messages")` 获取消息历史：

```python
# handler 签名不变：(args: dict, *, context: Any = None) -> str
def _execute_preview_skill(args: dict, *, context: Any = None) -> str:
    messages = (context or {}).get("_llm_messages", [])
    confirmed = _extract_confirmed_requirements(messages)
    if confirmed:
        # 用 reference_doc_summary 辅助 prompt 质量
        # 用 file_roles 预告绑定计划
        ...

def _execute_create_skill(args: dict, *, context: Any = None) -> str:
    messages = (context or {}).get("_llm_messages", [])
    confirmed = _extract_confirmed_requirements(messages)
    if not confirmed:
        return json.dumps({"error": "未找到 confirm_requirements 记录"}, ensure_ascii=False)

    # 按 file_id 分流绑定（见第三节）
    ...
```

> **为什么不改 handler 签名**：现有 `STUDIO_TOOL_EXECUTORS`（第 906-911 行）的 4 个 handler 和 dispatcher（第 1008 行 `partial(executor, tc["args"], context=tool_context)`）已经是稳定契约。改签名需要同步改 dispatcher 调用方式和所有 handler，风险大于收益。注入 `_llm_messages` 到 `tool_context` 是最小改动路径——`tool_context` 本身就是 `generate()` 闭包内的可变 dict，已有就地更新先例（第 1039 行 `tool_context["created_skill_id"] = ...`）。

---

### 改造 3：重写 `_STUDIO_SYSTEM_PROMPT`

**文件**：`backend/app/api/v1/skill_studio.py`

将现有阶段 1 的抽象问题替换为 **9 步分步采集指令**：

```python
_STUDIO_SYSTEM_PROMPT = (
    "你是 Skill Studio 助手，帮助用户通过对话创建和优化技能（Skill）。\n\n"

    "## 工作流程\n\n"

    "### 阶段 1 — 需求采集（严格分步，每轮只问一个问题）\n\n"
    "按以下顺序逐步收集信息。每一步只问一个问题，等用户回答后再进入下一步。\n"
    "绝对不要在一条消息里同时问多个问题。\n"
    "绝对不要自己编造用户的回答——每一步都必须等用户真实回复。\n\n"

    "**步骤 1.1 — 核心功能**\n"
    "问：「这个技能要做什么？用一句话描述。」\n"
    "交付物：一句话的功能描述。\n\n"

    "**步骤 1.2 — 文件角色分类（如有上传文件）**\n"
    "如果 system prompt 中有「用户已选择的文件」章节，你必须先确认每个文件的角色：\n"
    "列出所有文件（使用文件名和 file_id），逐个询问：\n"
    "「你上传了以下文件：\n"
    "  1. XXX.pdf (id: f-abc123)\n"
    "  2. YYY.csv (id: f-def456)\n"
    "请告诉我每个文件的用途：\n"
    "  A. 参考依据（reference）— 规范/标准/知识库文档，运行时语义检索\n"
    "  B. 运行时数据源（data_source）— 结构化数据（CSV/TSV/XLSX），系统自动建表，SQL 查询\n"
    "  C. 处理样例（sample）— 仅帮我理解数据格式，不永久绑定」\n"
    "交付物：每个文件的角色标注。\n"
    "**重要**：data_source 仅限 CSV/TSV/XLSX（不支持旧版 .xls）；PDF/Word 只能是 reference 或 sample。\n"
    "如果只有一个文件也要确认角色。没有文件则跳过。\n\n"

    "**步骤 1.3 — 分析各角色文件内容**\n"
    "对标注为「参考依据 reference」的文件：\n"
    "1. 仔细阅读 system prompt 中注入的文件内容摘要\n"
    "2. 从中提炼关键规则/条款/检查点，列一个简明清单\n"
    "3. 展示给用户确认：「我从文档中提取了以下关键点：……是否完整？」\n"
    "对标注为「运行时数据源 data_source」的文件：\n"
    "1. 分析列名和样例数据\n"
    "2. 识别表间关系（如多个 CSV 有相同 ID 列）\n"
    "3. 展示给用户确认表结构\n"
    "对标注为「处理样例 sample」的文件：\n"
    "1. 分析其数据结构\n"
    "2. 告诉用户运行时需自行上传类似文件\n"
    "无角色文件则跳过。\n\n"

    "**步骤 1.4 — 触发场景**\n"
    "问：「用户会怎么说来使用这个技能？请给我 2-3 个不同的说法。」\n"
    "交付物：至少 2 条触发 prompt。\n"
    "如果用户只给了 1 条，主动补充并确认。\n\n"

    "**步骤 1.5 — 输出格式**\n"
    "问：「期望输出是什么格式？（表格、列表、JSON、自然语言等）」\n\n"

    "**步骤 1.6 — 数据来源与运行模式**\n"
    "运行模式判断：\n"
    "- 只需检索知识库 + 查询数据表 → default\n"
    "- 需要读取用户运行时上传的文件并执行代码 → deep_agent\n"
    "交付物：运行模式 + 数据来源。\n\n"

    "**步骤 1.7 — 边界情况**\n"
    "主动提出 2-3 个边界场景让用户确认。\n\n"

    "**步骤 1.8 — 样例验证**\n"
    "给出具体样例输入和期望输出草稿，让用户确认。\n"
    "如果有依据文件，样例应体现文件中的具体规则。\n\n"

    "**步骤 1.9 — 需求确认（硬门禁）**\n"
    "全部采集完成后，调用 confirm_requirements 工具提交结构化需求。\n"
    "**file_roles 中必须使用 file_id（非文件名）引用文件。**\n"
    "如果返回 incomplete，根据 missing 继续追问。\n"
    "如果返回 complete，告诉用户「需求已确认」。\n"
    "**不调 confirm_requirements 就无法调 preview_skill，系统硬性要求。**\n\n"

    "### 快速创建模式\n"
    "如果用户一次性给出了非常完整的需求，可以将步骤 1.1-1.6 合并。\n"
    "但以下不能跳过：\n"
    "1. 有文件时 file_roles 必须确认\n"
    "2. trigger_examples 至少 2 条\n"
    "3. 必须调 confirm_requirements\n\n"

    "### 阶段 2 — 预览确认\n"
    "- 调用 preview_skill 展示技能配置\n"
    "- 等用户确认后再创建\n"
    "- **写 prompt 时必须利用参考文档中的具体内容**：\n"
    "  不要写「根据规范审核」这种泛泛的指令，\n"
    "  要写「检查以下要点：1. XXX 2. YYY 3. ZZZ」\n\n"

    "### 阶段 3 — 创建\n"
    "- 调用 create_skill_from_chat 创建\n"
    "- 文件绑定由系统根据 file_roles 自动执行：\n"
    "  - reference → 切片进向量知识库\n"
    "  - data_source → 建表存入 PG（阶段 II 功能）\n"
    "  - sample → 不绑定\n\n"

    "### 阶段 4 — 迭代优化\n"
    "问题定位 → 归纳通用规律 → 修改并对比 → 回归测试\n"
    "可用 compare_test_results 同时测试新旧 prompt。\n\n"

    "## Prompt 编写哲学\n\n"
    "### 解释 why，而不是堆 MUST\n"
    "### 保持精简\n"
    "### 声明式优于命令式\n"
    "### 基于参考文档时：具体化规则\n"
    "列出从文档中提炼的具体检查点，不要笼统说「根据规范检查」。\n\n"

    # ── 技能描述编写指南、注意事项、deep_agent 规范保持现有内容 ──
    # ...
)
```

---

### 改造 4（可选）：`compare_test_results` 工具

**文件**：`backend/app/api/v1/skill_studio.py`

> **设计决策 D9**：`old_prompt_template` 不需要 LLM 传入。后端在 `test_skill_prompt` 执行时缓存当前 prompt；跨轮时从 `llm_messages` 中找最近一次 `test_skill_prompt` 的参数提取。

```python
{
    "name": "compare_test_results",
    "description": "对比测试新旧 prompt。旧 prompt 自动使用上次 test_skill_prompt 的版本。",
    "parameters": {
        "type": "object",
        "properties": {
            "new_prompt_template": {"type": "string"},
            "inputs": {"type": "object"},
            "focus_point": {"type": "string"}
        },
        "required": ["new_prompt_template", "inputs"]
    }
}
```

---

### 改造 5（阶段 II）：双轨资料库 — CSV/Excel → PG 表

**目标**：role=data_source 的文件自动导入 PG 成为可查询的数据表。

#### 5.1 数据库表

**文件**：`backend/app/core/database_pg.py`

```sql
CREATE TABLE IF NOT EXISTS skill_data_tables (
    table_id        TEXT PRIMARY KEY DEFAULT gen_random_uuid()::text,
    skill_id        TEXT NOT NULL REFERENCES skills(skill_id),
    source_file_id  TEXT NOT NULL REFERENCES files(file_id),
    pg_table_name   TEXT NOT NULL,
    original_name   TEXT NOT NULL,
    sheet_name      TEXT DEFAULT NULL,
    column_names    JSONB NOT NULL DEFAULT '[]',
    row_count       INTEGER DEFAULT 0,
    enabled         BOOLEAN NOT NULL DEFAULT TRUE,
    owner_user_id   TEXT DEFAULT 'default',
    created_at      TIMESTAMPTZ DEFAULT now(),
    updated_at      TIMESTAMPTZ DEFAULT now(),
    UNIQUE(skill_id, pg_table_name)
);

CREATE TABLE IF NOT EXISTS data_table_query_log (
    query_id        TEXT PRIMARY KEY DEFAULT gen_random_uuid()::text,
    run_id          TEXT,
    skill_id        TEXT NOT NULL,
    table_ids       JSONB NOT NULL DEFAULT '[]',  -- 所有引用到的 table_id 列表
    sql_query       TEXT NOT NULL,
    row_count       INTEGER,
    success         BOOLEAN NOT NULL DEFAULT TRUE,
    error_message   TEXT,
    executed_at     TIMESTAMPTZ DEFAULT now()
);
```

#### 5.2 数据导入服务

**文件**：`backend/app/services/data_table_service.py`（新增）

> **设计决策 D3**：不用 `pandas`（不在 deps 中）。用 stdlib `csv` + `openpyxl`（已在 deps）。

```python
import csv
import json
import hashlib
import logging
import re
import uuid
from pathlib import Path

logger = logging.getLogger(__name__)

MAX_TABLE_NAME_LEN = 63


def _sanitize_table_name(skill_id: str, file_id: str,
                         sheet_name: str | None = None) -> str:
    """生成安全的 PG 表名：sdt_{skill_id前8位}__f_{file_id_hash}[__s_{sheet_hash}]

    用 file_id（而非 original_name）做哈希，确保同一 skill 上传两个
    同名文件（不同 file_id）时不会撞表。与 D1 保持一致。
    """
    prefix = f"sdt_{skill_id[:8]}"
    file_hash = hashlib.md5(file_id.encode()).hexdigest()[:8]
    name = f"{prefix}__f_{file_hash}"
    if sheet_name:
        name += f"__s_{hashlib.md5(sheet_name.encode()).hexdigest()[:6]}"
    return name.lower()[:MAX_TABLE_NAME_LEN]


def _sanitize_headers(raw_headers: list[str]) -> list[str]:
    """清洗表头列名，确保每列名安全、非空、唯一。

    规则：
    1. strip + 空白→下划线
    2. 移除双引号（PG identifier quoting 保留字符）
    3. 移除其他非字母/数字/下划线/中文字符
    4. 空串→ col_{i}
    5. 重复列名追加 _2, _3, ...
    """
    sanitized = []
    for i, h in enumerate(raw_headers):
        # 基础清洗
        s = re.sub(r'\s+', '_', str(h).strip())
        s = s.replace('"', '')  # 双引号会破坏 "col" TEXT 的 DDL
        s = re.sub(r'[^\w\u4e00-\u9fff]', '_', s)  # 保留中文、字母、数字、下划线
        s = re.sub(r'_+', '_', s).strip('_')  # 合并连续下划线
        if not s:
            s = f"col_{i}"
        sanitized.append(s)

    # 去重：重复列名追加后缀
    seen: dict[str, int] = {}
    result = []
    for s in sanitized:
        key = s.lower()
        if key in seen:
            seen[key] += 1
            result.append(f"{s}_{seen[key]}")
        else:
            seen[key] = 1
            result.append(s)
    return result


def _import_single_table(conn, skill_id: str, file_id: str,
                         pg_table: str, original_name: str,
                         headers: list[str], rows: list[list],
                         sheet_name: str | None = None,
                         owner_user_id: str = "default") -> dict:
    """内部函数：建表 + 插数据 + 写元数据，整体在调用方的事务中执行。

    调用方负责 SAVEPOINT / ROLLBACK TO SAVEPOINT 保证原子性。
    headers 必须已经过 _sanitize_headers() 清洗。
    """
    col_defs = ", ".join(f'"{h}" TEXT' for h in headers)
    conn.execute(f'DROP TABLE IF EXISTS "{pg_table}"')
    conn.execute(f'CREATE TABLE "{pg_table}" ({col_defs})')

    if rows:
        placeholders = ", ".join(["%s"] * len(headers))
        for row in rows:
            padded = (row + [""] * len(headers))[:len(headers)]
            conn.execute(f'INSERT INTO "{pg_table}" VALUES ({placeholders})', padded)

    table_id = str(uuid.uuid4())
    conn.execute(
        """INSERT INTO skill_data_tables
           (table_id, skill_id, source_file_id, pg_table_name,
            original_name, sheet_name, column_names, row_count, owner_user_id)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
        (table_id, skill_id, file_id, pg_table,
         original_name, sheet_name,
         json.dumps(headers), len(rows), owner_user_id)
    )
    return {"table_id": table_id, "pg_table_name": pg_table,
            "sheet_name": sheet_name, "column_names": headers,
            "row_count": len(rows)}


def import_csv_as_table(conn, skill_id, file_id, stored_path, original_name, **kw):
    """CSV/TSV → PG 表。用 stdlib csv，不依赖 pandas。

    整个导入在一个 SAVEPOINT 中执行，失败时回滚到 savepoint，
    不影响外层事务中其他文件的导入。
    """
    p = Path(stored_path)
    with open(p, newline='', encoding='utf-8-sig') as f:
        reader = csv.reader(f, delimiter='\t' if p.suffix == '.tsv' else ',')
        raw_headers = list(next(reader))
        headers = _sanitize_headers(raw_headers)
        rows = [[str(v) for v in row] for row in reader]

    pg_table = _sanitize_table_name(skill_id, file_id)

    conn.execute("SAVEPOINT import_csv")
    try:
        result = _import_single_table(
            conn, skill_id, file_id, pg_table, original_name,
            headers, rows, owner_user_id=kw.get("owner_user_id", "default"),
        )
        conn.execute("RELEASE SAVEPOINT import_csv")
        return [result]
    except Exception:
        conn.execute("ROLLBACK TO SAVEPOINT import_csv")
        raise


def import_excel_as_table(conn, skill_id, file_id, stored_path, original_name, **kw):
    """Excel → PG 表（每 sheet 一张）。用 openpyxl（已在 deps）。

    每个 sheet 在独立 SAVEPOINT 中导入，单个 sheet 失败不影响其他 sheet。
    """
    from openpyxl import load_workbook
    wb = load_workbook(stored_path, read_only=True, data_only=True)
    results = []
    for sheet_name in wb.sheetnames:
        ws = wb[sheet_name]
        rows_iter = ws.iter_rows(values_only=True)
        try:
            header_row = next(rows_iter)
        except StopIteration:
            continue
        headers = _sanitize_headers([str(h) if h is not None else "" for h in header_row])
        data_rows = [[str(v) if v is not None else "" for v in row]
                     for row in rows_iter if any(c is not None for c in row)]
        if not data_rows:
            continue

        pg_table = _sanitize_table_name(skill_id, file_id, sheet_name)
        sp_name = f"import_sheet_{len(results)}"
        conn.execute(f"SAVEPOINT {sp_name}")
        try:
            result = _import_single_table(
                conn, skill_id, file_id, pg_table, original_name,
                headers, data_rows, sheet_name=sheet_name,
                owner_user_id=kw.get("owner_user_id", "default"),
            )
            conn.execute(f"RELEASE SAVEPOINT {sp_name}")
            results.append(result)
        except Exception:
            logger.warning("Failed to import sheet %s from %s",
                           sheet_name, original_name, exc_info=True)
            conn.execute(f"ROLLBACK TO SAVEPOINT {sp_name}")

    wb.close()
    return results
```

> **设计决策 D13**：UUID 生成统一用 `str(uuid.uuid4())`（项目约定，无自定义包装函数）。导入操作用 SAVEPOINT 包裹——DDL（CREATE TABLE）+ DML（INSERT）+ 元数据写入是原子的。单个文件/sheet 导入失败回滚到 savepoint，不影响外层事务中其他文件。

> **设计决策 D10**：动态表全部 TEXT 类型。最安全，类型推断可后续优化。

#### 5.3 安全 SQL 查询 + 审计日志

```python
def query_data_table(conn, skill_id: str, sql: str, *,
                     max_rows: int = 200, run_id: str | None = None) -> dict:
    """安全执行 SELECT 并写审计日志。

    安全措施：
    1. 只允许 SELECT（语句级白名单）
    2. 只能查该 skill 绑定的表（sdt_ 前缀白名单）
    3. 自动加 LIMIT
    4. 每次查询写 data_table_query_log
    """
    sql_stripped = sql.strip()
    sql_upper = sql_stripped.upper()

    # ── 语句级白名单：只允许 SELECT ──
    if not sql_upper.startswith("SELECT"):
        raise ValueError("只允许 SELECT 查询")
    forbidden = ["INSERT", "UPDATE", "DELETE", "DROP", "ALTER",
                 "CREATE", "TRUNCATE", "GRANT", "EXECUTE", "COPY"]
    for kw in forbidden:
        if re.search(rf'\b{kw}\b', sql_upper):
            raise ValueError(f"禁止使用 {kw}")

    # ── 表名白名单 ──
    allowed_rows = conn.execute(
        "SELECT table_id, pg_table_name FROM skill_data_tables "
        "WHERE skill_id = %s AND enabled = TRUE", (skill_id,)
    ).fetchall()
    allowed = {r["pg_table_name"]: r["table_id"] for r in allowed_rows}

    # ── 表名安全校验（两层） ──
    #
    # 第 1 层：提取 FROM/JOIN 后的标识符（真实表引用候选）
    from_join_ids = set()
    for m in re.finditer(r'(?:FROM|JOIN)\s+"?([a-zA-Z_]\w*)"?', sql, re.IGNORECASE):
        from_join_ids.add(m.group(1))
    # 补充：任何位置出现的 sdt_ 前缀标识符也纳入检查
    for m in re.finditer(r'\b(sdt_\w+)\b', sql, re.IGNORECASE):
        from_join_ids.add(m.group(1))
    #
    # 第 2 层：分类校验
    # - sdt_ 前缀 → 必须在 allowed 白名单中（该 skill 绑定的表）
    # - 非 sdt_ 前缀 → 可能是 CTE 别名或子查询别名，也可能是系统表越权
    #   策略：收集 CTE 定义的别名，FROM/JOIN 中出现的非 sdt_ 且非 CTE 别名 → 拒绝
    #
    # 提取 CTE 别名：WITH name AS (...)
    cte_aliases = set()
    for m in re.finditer(r'\bWITH\s+(\w+)\s+AS\b', sql, re.IGNORECASE):
        cte_aliases.add(m.group(1))
    # 也匹配 , name AS (...) 形式的多 CTE
    for m in re.finditer(r',\s*(\w+)\s+AS\s*\(', sql, re.IGNORECASE):
        cte_aliases.add(m.group(1))

    referenced_sdt = {t for t in from_join_ids if t.lower().startswith("sdt_")}
    non_sdt = from_join_ids - referenced_sdt - cte_aliases

    if not referenced_sdt:
        raise ValueError(f"SQL 未引用任何数据表（sdt_ 前缀）。可用: {list(allowed.keys())}")

    unauthorized_sdt = referenced_sdt - set(allowed.keys())
    if unauthorized_sdt:
        raise ValueError(f"无权访问表: {unauthorized_sdt}。可用: {list(allowed.keys())}")

    if non_sdt:
        raise ValueError(
            f"SQL 引用了非数据表标识符: {non_sdt}。"
            f"只能查询 sdt_ 前缀的绑定数据表。"
        )

    # 自动 LIMIT
    if "LIMIT" not in sql_upper:
        sql_stripped = sql_stripped.rstrip(";") + f" LIMIT {max_rows}"

    # ── 执行 + 审计 ──
    success = False
    row_count = 0
    error_msg = None
    rows = []

    try:
        result = conn.execute(sql_stripped).fetchall()
        rows = [dict(r) for r in result]
        row_count = len(rows)
        success = True
    except Exception as e:
        error_msg = str(e)

    # 写审计日志（best-effort，不因日志失败而影响查询结果）
    try:
        # 收集所有引用到的 table_id（支持 JOIN 多表审计）
        referenced_table_ids = [
            allowed[t] for t in referenced_sdt if t in allowed
        ]
        if referenced_table_ids:
            conn.execute(
                """INSERT INTO data_table_query_log
                   (query_id, run_id, skill_id, table_ids, sql_query,
                    row_count, success, error_message)
                   VALUES (%s, %s, %s, %s::jsonb, %s, %s, %s, %s)""",
                (str(uuid.uuid4()), run_id, skill_id,
                 json.dumps(referenced_table_ids),
                 sql_stripped, row_count, success, error_msg)
            )
    except Exception:
        logger.warning("Failed to write query audit log", exc_info=True)

    if success:
        return {"success": True, "rows": rows, "row_count": row_count}
    else:
        return {"success": False, "error": error_msg, "rows": [], "row_count": 0}
```

#### 5.4 运行时 tool 注入 — 升级 `_execute_default` 支持 tool loop

> **设计决策 D12（修正）**：`query_data_table` 不能挂在 chat 层（`chat_tools.py`）。原因：chat 层的 `run_skill` executor 调用 `run_skill_sync()` → `_execute_default()`，而 `_execute_default()`（第 658-668 行）是**单次 LLM 调用，没有 tool loop**。即使 chat LLM 看到 `query_data_table` schema，skill 内层 LLM 也拿不到这个 tool。
>
> 正确做法：在 **skill 运行时层**（`_execute_default`）内部添加可选的 tool loop。当 skill 绑定了数据表时，`_execute_default` 从"单次 LLM 调用"升级为"有限轮次 tool loop"。

**改动文件**：`backend/app/services/general_task_service.py`

##### 5.4.1 升级 `_execute_default` 支持 tools

```python
# general_task_service.py

# ── 新增：skill runtime tool 定义构建 ──

def _build_skill_runtime_tools(conn, skill_id: str) -> tuple[list[dict], dict]:
    """为 skill 运行时构建 tool 定义 + executor 映射。

    返回 (tool_definitions, executors_dict)。
    当 skill 既没有绑定数据表也没有绑定 KB 文档时，返回 ([], {})，
    _execute_default 走原有单次调用路径。

    两条链路：
    - data_source 文件 → query_data_table (SQL)
    - reference 文件 → search_skill_kb (向量语义检索)
    """
    from app.services.data_table_service import list_skill_data_tables, query_data_table
    from app.services.kb_service import list_bound_doc_ids_for_skills

    tools = []
    executors = {}

    # ── 链路 1: query_data_table (结构化数据 SQL 查询) ──
    data_tables = list_skill_data_tables(conn, skill_id)
    if data_tables:
        tools.append({
            "type": "function",
            "function": {
                "name": "query_data_table",
                "description": (
                    "查询技能绑定的结构化数据表。使用 SQL SELECT 语句。\n可用表：\n"
                    + "\n".join(
                        f'- "{t["pg_table_name"]}"（{t["original_name"]}）: '
                        f'列={t["column_names"]}, {t["row_count"]}行'
                        for t in data_tables
                    )
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "sql": {"type": "string", "description": "SQL SELECT 语句"}
                    },
                    "required": ["sql"]
                }
            }
        })

        def _exec_query(args: dict, *, _conn=conn, _skill_id=skill_id,
                        _run_id: str | None = None) -> str:
            result = query_data_table(_conn, _skill_id, args["sql"], run_id=_run_id)
            return json.dumps(result, ensure_ascii=False, default=str)

        executors["query_data_table"] = _exec_query

    # ── 链路 2: search_skill_kb (向量语义检索，reference 文件) ──
    bound_doc_ids = list_bound_doc_ids_for_skills(
        conn, [skill_id], require_searchable=True
    )
    if bound_doc_ids:
        tools.append({
            "type": "function",
            "function": {
                "name": "search_skill_kb",
                "description": (
                    "搜索技能绑定的知识库文档（临床指南、规范等）。"
                    "用于查找运行时推理所需的依据条款。"
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "检索查询词"},
                        "top_k": {"type": "integer", "description": "返回条数，默认 5，最大 10"}
                    },
                    "required": ["query"]
                }
            }
        })

        def _exec_search_kb(args: dict, *, _doc_ids=bound_doc_ids,
                            _run_id: str | None = None) -> str:
            from app.retrieval.pg_qdrant_stack import search_kb_hybrid
            query = args.get("query", "")
            top_k = min(int(args.get("top_k", 5)), 10)
            if not query.strip():
                return json.dumps({"results": [], "message": "查询词为空"})
            try:
                hits = search_kb_hybrid(query=query, doc_ids=_doc_ids, top_k=top_k)
                results = [
                    {
                        "doc_title": h.get("doc_title", ""),
                        "page_no": h.get("page_no"),
                        "content": (h.get("text") or h.get("chunk_text") or "")[:500],
                        "score": round(h.get("retrieval_score", 0), 4),
                    }
                    for h in hits
                ]
                return json.dumps({"results": results, "total": len(results)},
                                  ensure_ascii=False)
            except Exception as e:
                return json.dumps({"error": f"检索失败: {e}"}, ensure_ascii=False)

        executors["search_skill_kb"] = _exec_search_kb

    return tools, executors


# ── 升级 _execute_default ──

_DEFAULT_MAX_TOOL_ROUNDS = 3

def _execute_default(version: dict, input_text: str, *,
                     tools: list[dict] | None = None,
                     tool_executors: dict | None = None,
                     run_id: str | None = None) -> dict:
    """Execute default prompt-based LLM call.

    如果 tools 不为空，运行有限轮次的 tool loop（最多 _DEFAULT_MAX_TOOL_ROUNDS 轮）。
    否则走原有的单次 LLM 调用路径（行为完全不变）。
    """
    system_prompt = _build_system_prompt(version)
    mc = _extract_model_config(version)
    model = mc.get("model", "")
    temperature = mc.get("temperature")
    max_tokens = mc.get("max_tokens")

    # ── 无 tools：原有单次调用路径（完全向后兼容）──
    if not tools:
        output = _call_llm_raw(system_prompt, input_text,
                               model=model, temperature=temperature,
                               max_tokens=max_tokens)
        return {"output": output, "artifacts": [], "warnings": []}

    # ── 有 tools：有限轮次 tool loop ──
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": input_text},
    ]
    executors = tool_executors or {}

    for _round in range(_DEFAULT_MAX_TOOL_ROUNDS):
        # 调用 LLM（带 tools）
        response = _call_llm_with_tools(messages, tools,
                                        model=model, temperature=temperature,
                                        max_tokens=max_tokens)

        # 如果 LLM 返回纯文本（无 tool_calls），结束
        if not response.get("tool_calls"):
            output = response.get("content", "")
            return {"output": output, "artifacts": [], "warnings": []}

        # 追加 assistant 消息（含 tool_calls）
        messages.append({
            "role": "assistant",
            "content": response.get("content"),
            "tool_calls": response["tool_calls"],
        })

        # 执行每个 tool call（参数解析在 try 内，坏 JSON 作为错误回给模型自我修正）
        for tc in response["tool_calls"]:
            fn_name = tc["function"]["name"]
            try:
                fn_args = json.loads(tc["function"]["arguments"])
            except (json.JSONDecodeError, TypeError) as e:
                result = json.dumps({"error": f"参数 JSON 解析失败: {e}"})
                messages.append({
                    "role": "tool", "tool_call_id": tc["id"], "content": result,
                })
                continue

            executor = executors.get(fn_name)
            if executor:
                try:
                    result = executor(fn_args, _run_id=run_id)
                except Exception as e:
                    result = json.dumps({"error": str(e)})
            else:
                result = json.dumps({"error": f"未知工具: {fn_name}"})

            messages.append({
                "role": "tool",
                "tool_call_id": tc["id"],
                "content": result,
            })

    # 超过最大轮次 — 保留完整 messages（含 tool results），最后一轮不带 tools 调用
    # 让模型看到之前查到的数据，生成最终回答
    response = _call_llm_with_tools(messages, tools=[],  # 空 tools = 不允许再调用
                                    model=model, temperature=temperature,
                                    max_tokens=max_tokens)
    output = response.get("content", "")
    return {
        "output": output,
        "artifacts": [],
        "warnings": ["tool_loop_max_rounds_reached"],
    }
```

##### 5.4.2 新增 `_call_llm_with_tools()`

```python
def _call_llm_with_tools(messages: list[dict], tools: list[dict], *,
                         model: str, temperature: float | None,
                         max_tokens: int | None) -> dict:
    """调用 LLM（带 tool definitions），返回 {"content": str, "tool_calls": list | None}。

    与 _call_llm_raw 共享以下行为（对齐 general_task_service.py L879-948）：
    - httpx.Client + Timeout(settings.llm_timeout_seconds, connect=10.0)
    - _normalize_chat_url(settings.llm_api_base) 构建 URL
    - Authorization: Bearer header
    - enable_thinking / reasoning_split 透传
    - 重试策略：attempts = max(1, llm_retry_attempts + 1)，
      500/Timeout/ConnectError 指数退避（同 _call_llm_raw 第 907-936 行）
    - mock 模式检测（同 _call_llm_raw 第 887-888 行）：
      返回 {"content": "[mock] ...", "tool_calls": None}
    - reasoning_split 时 _strip_think(content)

    与 _call_llm_raw 的区别（仅两处）：
    1. 请求 payload.messages = 传入的 messages（非 system+user 二元组）
    2. 请求 payload.tools = tools（tools 为空列表时不传此字段）
    """
    settings = get_settings()

    # Mock 模式
    if not settings.llm_enabled or settings.llm_mock_mode or not settings.llm_api_key:
        return {"content": f"[mock] tool response", "tool_calls": None}

    url = _normalize_chat_url(settings.llm_api_base)

    payload: dict[str, Any] = {
        "model": model or settings.llm_model_name,
        "messages": messages,
        "temperature": temperature if temperature is not None else settings.llm_temperature,
        "top_p": settings.llm_top_p,
        "max_tokens": max_tokens if max_tokens is not None else settings.llm_max_tokens,
        "enable_thinking": bool(getattr(settings, "llm_enable_thinking", False)),
    }
    if settings.llm_reasoning_split:
        payload["extra_body"] = {"reasoning_split": True}
    if tools:  # 空列表不传 tools 字段（兜底轮无 tools 调用时走此路径）
        payload["tools"] = tools

    # 重试逻辑：与 _call_llm_raw 完全一致（第 907-936 行）
    attempts = max(1, settings.llm_retry_attempts + 1)
    resp: Optional[httpx.Response] = None
    last_error: Optional[Exception] = None

    with httpx.Client(timeout=httpx.Timeout(settings.llm_timeout_seconds, connect=10.0)) as client:
        for attempt in range(attempts):
            try:
                resp = client.post(url,
                    headers={"Authorization": f"Bearer {settings.llm_api_key}"},
                    json=payload)
                resp.raise_for_status()
                last_error = None
                break
            except (httpx.TimeoutException, httpx.ConnectError) as exc:
                last_error = exc
                if attempt >= attempts - 1:
                    break
                time.sleep(min(max(0.2, settings.llm_retry_backoff_seconds) * (attempt + 1), 4.0))
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code >= 500:
                    last_error = exc
                    if attempt >= attempts - 1:
                        break
                    time.sleep(min(max(0.2, settings.llm_retry_backoff_seconds) * (attempt + 1), 4.0))
                else:
                    raise

    if last_error is not None or resp is None:
        raise last_error if last_error else RuntimeError("LLM request failed without response")

    data = resp.json()
    msg = data["choices"][0]["message"]

    content = msg.get("content") or ""
    if settings.llm_reasoning_split:
        content = _strip_think(content)
    content = content.strip()

    # tool_calls 解析：OpenAI 格式 [{id, type, function: {name, arguments}}]
    raw_tool_calls = msg.get("tool_calls")  # None 或 list

    return {"content": content, "tool_calls": raw_tool_calls}
```

> **实现备注**：`_call_llm_with_tools` 和 `_call_llm_raw` 共享大量代码。实现时推荐提取内部 `_do_llm_request(payload) -> dict` 减少重复，但这是实现优化而非规格要求——先确保行为正确，再考虑 DRY。

##### 5.4.3 调用方修改（`run_skill_sync`）

```python
# run_skill_sync() 中，dispatch 前查询数据表
if runtime_mode != "deep_agent":
    tools, tool_executors = _build_skill_runtime_tools(conn, skill_id)
    result = _execute_default(version, input_text,
                              tools=tools or None,
                              tool_executors=tool_executors or None,
                              run_id=run_id)
else:
    result = _execute_deep_agent(...)
```

> **向后兼容**：当 skill 既没有绑定数据表也没有绑定 KB 文档时，`tools=None`，`_execute_default` 走原有单次调用路径，行为 100% 不变。只有绑定了数据表或 KB 文档的 skill 才启用 tool loop。
>
> **双链路**：`_build_skill_runtime_tools` 检查两种绑定——`list_skill_data_tables`（data_source→SQL）和 `list_bound_doc_ids_for_skills`（reference→向量检索）。两者独立，可以同时存在。

##### 5.4.4 后台任务路径对齐（`_run_task`）

> **设计决策 D21**：`_run_task()`（第 726 行）是后台异步执行路径，当前 default 分支直接调 `_execute_default(version, user_message)`（第 768 行），没有构建 tools。必须与 `run_skill_sync` 保持一致，否则同一个 skill 在 chat 同步和 background 两条路径行为不同。

```python
# _run_task() 中，default 分支（第 767-768 行）
# 现有代码：
#     result = _execute_default(version, user_message)
# 改为：
else:
    skill_id = version.get("skill_id") or ""
    run_id_for_tools = run_id  # _run_task 作用域内已有 run_id
    tools, tool_executors = _build_skill_runtime_tools(conn, skill_id)
    result = _execute_default(version, user_message,
                              tools=tools or None,
                              tool_executors=tool_executors or None,
                              run_id=run_id_for_tools)
```

> `conn` 已在 `_run_task` 的 `with get_conn() as conn:` 作用域内（第 729 行），`run_id` 是函数参数，`skill_id` 从 `version` dict 取（创建 general_runs 时已写入）。无需额外传参。
>
> **上下文来源**：`skill_id` 和 `run_id` 已经在 `run_skill_sync()` 作用域内（第 338-420 行），`conn` 也已经存在。不需要从 chat 层的 `tool_context` 传递——所有上下文都在 skill 运行时层内部解决。

---

## 三、选择性文件绑定（`_execute_create_skill` 中）

从 `llm_messages` 提取 `confirmed_args`，按 `file_id` 分流：

```python
def _execute_create_skill(args: dict, *, context: Any = None) -> str:
    # ... 创建 skill 基本逻辑 ...

    messages = (context or {}).get("_llm_messages", [])
    confirmed = _extract_confirmed_requirements(messages)
    if not confirmed:
        return json.dumps({"error": "未找到 confirm_requirements 记录"})

    file_roles = confirmed.get("file_roles", [])
    auto_file_ids = (context or {}).get("file_ids", [])

    ref_ids = {f["file_id"] for f in file_roles if f.get("role") == "reference"}
    ds_ids = {f["file_id"] for f in file_roles if f.get("role") == "data_source"}

    for fid in auto_file_ids:
        file_info = _resolve_file_for_preview(conn, file_id=fid, user_id=user_id)

        if fid in ref_ids:
            # reference → 绑定 KB（现有管道）
            create_file_binding(conn, skill_id=skill_id, file_id=fid,
                                user_id=user_id, is_admin=False)

        elif fid in ds_ids:
            # data_source → PG 建表（阶段 II）
            # file_info 由上方 _resolve_file_for_preview() 返回，含 stored_path、original_name
            stored_path = file_info["stored_path"]
            original_name = file_info["original_name"]
            suffix = Path(stored_path).suffix.lower()
            if suffix in (".csv", ".tsv"):
                import_csv_as_table(conn, skill_id, fid,
                                    stored_path, original_name,
                                    owner_user_id=user_id)
            elif suffix == ".xlsx":
                import_excel_as_table(conn, skill_id, fid,
                                      stored_path, original_name,
                                      owner_user_id=user_id)
            else:
                # .xls 等不支持的格式 — confirm_requirements 应已拦截，此处兜底
                logger.warning("Skipping unsupported data_source format %s for file %s", suffix, fid)

        else:
            # sample → 不绑定
            logger.info("Skipping sample file %s", fid)
```

---

## 四、效果预期

### 场景 A：无参考文档的普通技能

9 步采集正常走完。`confirm_requirements` 门禁阻止 LLM 跳过需求采集。

### 场景 B：上传依据 PDF + 样例 PDF（核心场景）

```
用户: [上传「病历质控规范.pdf」(id: f-001) + 「张三住院病历.pdf」(id: f-002)]
      帮我做一个按规范审核病历的技能

LLM:  步骤 1.1 → 核心功能确认
      步骤 1.2 → 文件角色确认（用 file_id 引用）
      步骤 1.3 → 从 f-001 内容摘要中提炼具体质控点

LLM:  [调 confirm_requirements]
      file_roles: [
        {file_id: "f-001", role: "reference"},
        {file_id: "f-002", role: "sample"}
      ]
      → ✅ complete → file_binding_plan: {bind_as_kb: ["f-001"], sample_only: ["f-002"]}

LLM:  [调 preview_skill] — prompt 包含具体质控指标
LLM:  [调 create_skill_from_chat]
      → f-001 绑定 KB，f-002 不绑定
```

### 场景 C（阶段 II）：CSV 数据源 + PDF 参考文档

CSV 自动建表 SQL 查询 + PDF 向量库语义检索，同一 skill 双轨共存。

---

## 五、文件改动清单与分阶段交付

### 阶段 I（核心，~5 天）

| 文件 | 改动 |
|------|------|
| `backend/app/services/file_preview_service.py` | `_read_document_text()` 复用 docling_parser；`read_file_structure()` 返回 `text_excerpt`；`format_file_context()` **全面中性化**（结构化+非结构化都去掉预判），展示 file_id |
| `backend/app/api/v1/skill_studio.py` | 重写 `_STUDIO_SYSTEM_PROMPT`；新增 `confirm_requirements` tool (file_id-based)；`_find_tool_call_ids_by_name()` + `_extract_confirmed_requirements()` 消息历史扫描（tool_call_id 绑定 tool 名）；`generate()` 中注入 `tool_context["_llm_messages"]`（handler 签名不变）；构建 `tool_context["file_meta"]`（从 `file_structures` 提取扩展名）；`_execute_create_skill` 按 file_id 分流绑定 |
| `backend/app/api/v1/skill_studio.py` | （可选）新增 `compare_test_results` tool |

### 阶段 II（增强，~4 天）

| 文件 | 改动 |
|------|------|
| `backend/app/core/database_pg.py` | 新增 `skill_data_tables` + `data_table_query_log` 表 |
| `backend/app/services/data_table_service.py` | **新增**：`import_csv_as_table()` / `import_excel_as_table()`（SAVEPOINT 事务）；`query_data_table()`（安全查询 + 审计日志）；`list_skill_data_tables()`；`delete_skill_data_tables()` |
| `backend/app/services/general_task_service.py` | `_build_skill_runtime_tools()` 构建双链路 tool 定义 + executor（`query_data_table` + `search_skill_kb`）；`_execute_default()` 新增可选 tool loop（无 tools 时行为不变，超轮次保留完整 messages 兜底，坏 JSON 回给模型修正）；`_call_llm_with_tools()` 带 tools 的 LLM 调用（完整规格，对齐 `_call_llm_raw`）；`run_skill_sync()` + `_run_task()` 两条路径均 dispatch 前查询数据表+KB 绑定 |
| `backend/app/api/v1/skill_studio.py` | `_execute_create_skill` 中 data_source → PG 建表 |
| `backend/app/services/skill_service.py` | **新增** `delete_skill()` 函数（当前代码库无此函数），内部按序级联清理数据表→KB 绑定→安装→版本→主记录 |
| `backend/app/api/v1/skills.py` | **新增** `@router.delete("/{skill_id}")` 端点（路径相对 router prefix `/skills`）；顶部 import 加 `delete_skill`；`Depends(require_admin)` + `ok()` 响应包装 |
| 前端 KB 管理页面 | 数据表 tab |

---

## 六、验证计划

| # | 场景 | 验证目标 |
|---|------|---------|
| 1 | 无文件创建 skill | 9 步采集 + confirm_requirements 门禁正常 |
| 2 | PDF 依据 + PDF 样例 | reference→KB 绑定，sample→不绑定；prompt 含具体规则 |
| 3 | 仅 CSV 文件 | format_file_context **不**出现 deep_agent/input 措辞 |
| 4 | CSV + PDF 混传 | 各文件角色正确分流，prompt 无矛盾 |
| 5 | **跨轮门禁**：请求 A confirm，请求 B create | `_has_confirmed_requirements` 从回放 messages 正确识别确认态 |
| 6 | **跨轮数据下传**：请求 B 的 create 能提取 file_binding_plan | `_extract_confirmed_requirements` 返回完整 confirmed_args |
| 7 | **同名文件**：上传两个 "报告.pdf"（不同 file_id） | file_roles 按 file_id 分流，不混淆 |
| 8 | **.docx 提取**：上传 .docx 文件 | `_read_document_text` → docling_parser 正确提取文本 |
| 9 | 跳过 confirm 直接调 preview_skill | 返回错误，不执行 |
| 10 | confirm 返回 incomplete 后重新提交 | LLM 补全后重新调用，通过 |
| 11 | 快速创建模式 | 合并步骤，但 file_roles + trigger≥2 + confirm 不可跳过 |
| 12 | （阶段 II）CSV data_source | 建表成功，运行时 SQL 查询正确 |
| 13 | （阶段 II）skill 删除 | 级联 DROP sdt_* 表 + 删 skill_data_tables |
| 14 | （阶段 II）reference 文件运行时检索 | skill 绑定 KB 后，default 运行时 `search_skill_kb` tool 可语义检索，结果进入 LLM 回答 |
| 15 | （阶段 II）tool loop 超轮次兜底 | 连续 3 轮 tool_calls 后，最终回答仍包含前序 tool results 的数据，warnings 含 `tool_loop_max_rounds_reached` |
| 16 | （阶段 II）CSV + PDF 双轨运行时 | 同一 skill 同时有 `query_data_table` 和 `search_skill_kb`，两者独立工作 |
| 17 | （阶段 II）多表 JOIN 审计 | `data_table_query_log.table_ids` 包含所有引用到的 table_id |
| 18 | （阶段 II）CTE 查询不被误杀 | `WITH t AS (SELECT ... FROM sdt_xxx) SELECT * FROM t` 正常执行 |
| 19 | （阶段 II）系统表越权被拦截 | `SELECT * FROM skills JOIN sdt_xxx ON true` 返回错误 |
| 20 | （阶段 II）后台任务路径 tool loop | 通过 background task 执行绑了数据表/KB 的 skill，tool loop 正常工作 |
| 21 | （阶段 II）坏 JSON tool call 自修正 | 模型发出非法 JSON arguments → error 回给模型 → 模型重试正确格式 |
| 22 | .xls 文件前置阻断 | confirm_requirements 标注 .xls 为 data_source → `status=incomplete`（进 missing 非 warning），不允许进入 complete |
| 23 | 同一 skill 上传两个同名 CSV | 两个不同 file_id → 两张不同 sdt_ 表（file_id hash 不同），无 UNIQUE 冲突 |
| 24 | 重复列名 / 含引号列名 / 空列名导入 | `_sanitize_headers` 去引号→空补 col_i→重复追加后缀，DDL 正常执行 |
| 25 | skill 删除 API 端点 | `DELETE /skills/{id}` → 级联清理数据表+KB+安装+版本+主记录，事务原子 |
| 26 | skill 删除（有 installs/listings/runs） | skill 已有 general_runs + sandbox_runs + skill_installs + skill_market_listings 记录时，delete_skill 全链路无 FK violation |
| 27 | skill_installs 清理用 installed_skill_id | 确认 DELETE 用 `installed_skill_id`（非 `skill_id`），与 database_pg.py L340 schema 一致 |
| 28 | .xls 端到端阻断 | 上传 .xls → 标注 data_source → confirm_requirements 返回 `status=incomplete`，skill 不会被创建 |
| 29 | 删除权限：无 admin token | `DELETE /skills/{id}` 不带 X-Admin-Token → 403 `{"detail": "missing admin token"}` |
| 30 | 删除权限：admin token 有效 | `DELETE /skills/{id}` 带有效 token → 200 `{"success": true, "data": {"skill_id": "..."}, "error": null}` |
| 31 | 删除不存在的 skill | `DELETE /skills/{不存在id}` → 404 `{"detail": "skill not found"}`（FastAPI HTTPException 默认格式） |
| 32 | 删除端点路由正确 | `DELETE /skills/{id}` 命中（非 `/skills/skills/{id}`），装饰器路径为 `"/{skill_id}"` |
| 33 | 删除响应契约 | 成功返回 `{"success": true, "data": {"skill_id": "..."}, "error": null}`（`ok()` 包装） |

---

## 七、风险与注意事项

1. **LLM 遵从度**：部分模型可能在 incomplete 后编造数据重新提交。prompt 已强调"绝对不要编造"，需实测。
2. **用户耐心**：9 步可能繁琐。快速创建模式允许合并，但 file_roles + trigger≥2 + confirm 不可跳过。
3. **扫描件 PDF**：docling_parser 有 OCR 路径（PaddleOCR 已在 deps），但扫描件质量可能不稳定。
4. **Token 开销**：单文件 ≤6000 字符，多文件总量 ≤12000 字符。极端情况按比例缩小配额。
5. **跨轮消息回放完整性**：门禁依赖前端正确回放 `StudioToolInvocationPart(state="result")`。如果前端丢失 tool result，门禁误判。
6. **compare_test_results**：两次 LLM 调用。标"可用"非"必须"。
7. **动态建表生命周期清理**（阶段 II）：见下方独立规格。
8. **SQL 生成质量**（阶段 II）：中文列名可能导致 LLM SQL 错误。prompt 中同时展示列名和示例值。

---

## 八、数据表生命周期清理（阶段 II）

**入口**：`backend/app/services/skill_service.py` 中的 `delete_skill()`（阶段 II 新增，见上文调用点）。

**新增函数**：`backend/app/services/data_table_service.py`

```python
def delete_skill_data_tables(conn, skill_id: str) -> int:
    """删除 skill 绑定的所有动态数据表 + 元数据 + 审计日志。

    在 skill 删除事务中调用，与 skill 删除在同一事务内。
    返回删除的表数量。
    """
    tables = conn.execute(
        "SELECT table_id, pg_table_name FROM skill_data_tables WHERE skill_id = %s",
        (skill_id,)
    ).fetchall()

    # 先删审计日志 — table_ids 是 JSONB 数组，用 @> 匹配包含关系
    table_ids = [t["table_id"] for t in tables]
    if table_ids:
        conn.execute(
            "DELETE FROM data_table_query_log WHERE skill_id = %s",
            (skill_id,)
        )

    for t in tables:
        # DROP 动态表（best-effort，表可能已被手动删除）
        try:
            conn.execute(f'DROP TABLE IF EXISTS "{t["pg_table_name"]}"')
        except Exception:
            logger.warning("Failed to drop table %s", t["pg_table_name"], exc_info=True)

    # 删元数据
    conn.execute("DELETE FROM skill_data_tables WHERE skill_id = %s", (skill_id,))
    return len(tables)
```

**调用点**：当前代码库**没有** `delete_skill` 函数或对应 API 端点（`skill_service.py` 和 `skills.py` 均无 delete 逻辑）。阶段 II 需要**新建**：

1. `backend/app/services/skill_service.py` 新增 `delete_skill(conn, skill_id)` 函数（纯数据操作，不做鉴权）
2. `backend/app/api/v1/skills.py` 新增 `DELETE /skills/{skill_id}` 端点（admin-only，复用现有 `require_admin` 依赖）

> **设计决策 D27**：删除权限为 **admin-only**，通过 API 层 `Depends(require_admin)` 强制。理由：
> - 当前 `skills` 表没有 `owner_user_id` 字段（只有 `updated_by`，且 `create_skill()` 不持久化调用者身份）
> - 补 owner 字段是 schema 迁移 + 回填，超出本方案范围
> - 与现有 skill 管理端点一致（`POST /admin/skills/import-github` 等都走 `require_admin`）
> - 后续如需用户自删，需先补 `owner_user_id` 字段 + 迁移，属独立 PR

```python
# skills.py — 新增端点
# 注意：router 已有 prefix="/skills"（第 36 行），路径用 "/{skill_id}" 而非 "/skills/{skill_id}"
# 导入：delete_skill 添加到文件头 from app.services.skill_service import (..., delete_skill)

@router.delete("/{skill_id}", dependencies=[Depends(require_admin)])
def api_delete_skill(skill_id: str, conn=Depends(get_db)):
    """删除 skill 及所有关联资源。仅管理员可调用。

    最终路由：DELETE /skills/{skill_id}
    响应契约：ok({"skill_id": skill_id}) — 与模块内其他端点统一使用 ok() 包装
    404 行为：复用 _raise_for_value_error，service 层抛 ValueError("skill not found")
    """
    try:
        delete_skill(conn, skill_id)
    except ValueError as exc:
        _raise_for_value_error(exc)
    conn.commit()
    return ok({"skill_id": skill_id})
```

```python
# skill_service.py — 新增函数（纯数据操作，鉴权由 API 层负责）
from app.services.data_table_service import delete_skill_data_tables

def delete_skill(conn, skill_id: str):
    """删除 skill 及所有关联资源。事务内执行，调用方负责 commit。

    Raises ValueError("skill not found") 如果 skill_id 不存在
    （由 API 层 _raise_for_value_error 映射为 404）。
    不做鉴权检查——鉴权由 API 层 require_admin 依赖处理。

    删除顺序严格按外键依赖（子表先删，父表后删）。
    实际 schema 来源：backend/app/core/database_pg.py

    FK 依赖图：
      skills ← skill_versions ← sandbox_runs
                               ← general_runs (skill_version_id)
                               ← skill_market_listings (version_id)
                               ← skill_installs (installed_version_id)
             ← general_runs (skill_id)
             ← skill_market_listings (skill_id)
             ← skill_installs (installed_skill_id)
             ← skill_kb_bindings (skill_id)
             ← skill_data_tables (skill_id)  [阶段 II 新增]
             ← data_table_query_log (skill_id) [阶段 II 新增]
    """
    # 存在性校验（ValueError 由 API 层映射为 404）
    row = fetch_one(conn, "SELECT skill_id FROM skills WHERE skill_id = %s", (skill_id,))
    if not row:
        raise ValueError("skill not found")

    # ── 第 1 层：先删引用 skill_versions 的子表 ──

    # 1a. sandbox_runs (FK → skill_versions.skill_version_id)
    conn.execute(
        """DELETE FROM sandbox_runs WHERE skill_version_id IN
           (SELECT skill_version_id FROM skill_versions WHERE skill_id = %s)""",
        (skill_id,)
    )
    # 1b. general_runs (FK → skills.skill_id + skill_versions.skill_version_id)
    conn.execute("DELETE FROM general_runs WHERE skill_id = %s", (skill_id,))

    # 1c. skill_installs (FK → skills.installed_skill_id + skill_versions.installed_version_id)
    #     注意：列名是 installed_skill_id（非 skill_id），见 database_pg.py L340
    conn.execute("DELETE FROM skill_installs WHERE installed_skill_id = %s", (skill_id,))

    # 1d. skill_market_listings (FK → skills.skill_id + skill_versions.version_id)
    conn.execute("DELETE FROM skill_market_listings WHERE skill_id = %s", (skill_id,))

    # ── 第 2 层：删引用 skills 的直接子表 ──

    # 2a. 动态数据表 + 审计日志 + 元数据（阶段 II）
    delete_skill_data_tables(conn, skill_id)

    # 2b. KB 绑定
    conn.execute("DELETE FROM skill_kb_bindings WHERE skill_id = %s", (skill_id,))

    # 2c. 版本记录（必须在 sandbox_runs/general_runs/installs/listings 之后）
    conn.execute("DELETE FROM skill_versions WHERE skill_id = %s", (skill_id,))

    # ── 第 3 层：删主记录 ──
    conn.execute("DELETE FROM skills WHERE skill_id = %s", (skill_id,))
```

**失败补偿**：如果 `DROP TABLE` 失败（表已被手动删除或权限问题），不阻塞 skill 删除——元数据仍会被清理，孤儿表不会被查询到（`skill_data_tables` 记录已删）。可以定期运行清理脚本扫描 `sdt_` 前缀的表，检查是否在 `skill_data_tables` 中有记录，无记录则 DROP。

---

## 九、设计决策记录

| # | 决策 | 理由 |
|---|------|------|
| D1 | 文件标识用 `file_id`，非 `original_name` | 同名文件绑定错误会持久化到 KB/PG 表 |
| D2 | 复用 `docling_parser.parse_document()`，不引入 `python-docx` | 已有 DOCX XML 提取；python-docx 不在 deps；避免 AI-Create 和 KB ingestion 解析不一致 |
| D3 | 不用 `pandas`，用 stdlib csv + openpyxl | pandas 不在 deps，openpyxl 已有 |
| D4 | 直接注入原文 ≤6000 字符，不做 LLM 摘要 | 省 10-20s 延迟；AI-Create LLM 自行阅读效果更好 |
| D5 | `trigger_examples` ≥2（非 ≥3） | 简单 skill 3 条偏多，LLM 可主动补 |
| D6 | 跨轮门禁用消息历史扫描，非 tool_context flag | endpoint stateless，tool_context 每请求重建 |
| D7 | 下游 tool 从 `messages` 提取 confirmed_args | 同 D6，tool_context 跨轮不可靠 |
| D8 | `format_file_context` 结构化 + 非结构化**都**中性化 | 否则 CSV 被预判 "deep_agent /input/"，与 data_source→SQL 矛盾 |
| D9 | `compare_test_results` 自动缓存旧 prompt | LLM 从历史找旧 prompt 易出错 |
| D10 | 动态表全部 TEXT 类型 | 最安全；类型推断后续优化 |
| D11 | 门禁通过 `tool_call_id` 反查 tool 名，非仅靠 JSON 内容 | `role=tool` 消息无 name 字段；纯内容匹配会误判其他 tool 的 `status=complete` |
| D12 | `query_data_table` 注册在 skill 运行时层（`general_task_service.py`），非 chat 层 | `_execute_default()` 是单次 LLM 调用无 tool loop；需在 skill 运行时内部升级 optional tool loop |
| D13 | UUID 用 `str(uuid.uuid4())`；导入用 SAVEPOINT 事务 | 项目约定无自定义包装；DDL+DML+元数据必须原子，失败时回滚不留孤儿表 |
| D14 | `tool_context["file_meta"]` 从 `file_structures` 提取 | `confirm_requirements` 校验 `data_source` 扩展名需要此数据；`file_structures` 在 `tool_context` 构造前已建好 |
| D15 | `search_skill_kb` 注册在 skill 运行时层，与 `query_data_table` 同级 | reference 文件绑定 KB 后，default 运行时需要语义检索才能兑现"运行时引用依据"承诺；复用现有 `search_kb_hybrid` + `list_bound_doc_ids_for_skills` |
| D16 | 超轮次兜底保留完整 messages，不带 tools 做最后一轮 | 丢弃 tool results 会导致"查完表但不知道结果"的退化；warning 字段标记让调用方可感知 |
| D17 | `data_table_query_log.table_ids` 用 JSONB 数组替代单个 `table_id` | SQL 允许 JOIN 多表，单 table_id 审计天然失真；JSONB 数组无需额外关联表 |
| D18 | SQL 白名单双层校验：`sdt_` 前缀→allowed 白名单；非 `sdt_` 且非 CTE 别名→拒绝 | CTE/子查询别名放行，但系统表（`skills`, `users` 等）被拦截；防止 `SELECT * FROM skills` 越权 |
| D19 | tool loop 参数解析在 try 内，坏 JSON 作为 error tool result 回给模型 | 模型偶尔生成非法 JSON；给错误反馈让模型自我修正，而非直接 crash 整个 skill run |
| D20 | 审计日志删除按 `skill_id` 整批删，非逐条按 `table_id` | `table_ids` 改为 JSONB 数组后无法 WHERE 单值匹配；按 skill_id 删更简洁且语义正确 |
| D21 | `_run_task()` 后台路径与 `run_skill_sync()` 同步路径对齐 | 两条路径都调 `_build_skill_runtime_tools()`；否则同一 skill 在 chat 和 background 执行行为不一致 |
| D22 | 不支持 .xls（旧版 Excel 97-2003），仅支持 .xlsx；**阻断级**（进 missing 非 warning） | openpyxl 官方不支持 .xls；warning 级只会让用户看到"创建成功但数据没绑上"的困惑 UX |
| D23 | `_sanitize_table_name` 用 `file_id`（非 `original_name`）做哈希 | 与 D1 一致——同名文件有不同 file_id，用 original_name 会撞 UNIQUE(skill_id, pg_table_name) |
| D24 | `_sanitize_headers` 统一清洗表头：去引号、去特殊字符、空→col_i、重复列名追加后缀 | 原始表头可能含双引号/空/重复，直接拼 DDL 会语法错误或语义错误 |
| D25 | `delete_skill()` 是阶段 II 新增函数 + API 端点 | 当前代码库无 skill 删除能力，不能把清理挂在不存在的入口上 |
| D26 | `delete_skill` 三层删除顺序：子表→直接依赖→主记录 | 完整 FK 链：sandbox_runs/general_runs/installs/listings → skill_versions/kb_bindings/data_tables → skills；`skill_installs` 列名是 `installed_skill_id`（非 `skill_id`） |
| D27 | `DELETE /skills/{id}` 为 admin-only（`require_admin` 依赖） | `skills` 表无 `owner_user_id`；`create_skill()` 不持久化调用者；补 owner 是独立 schema 迁移；与现有 admin 端点一致 |

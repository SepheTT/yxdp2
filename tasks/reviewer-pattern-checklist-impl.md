# 通用 Skill Reviewer 模式 Checklist 实现方案

> 创建时间：2026-03-18
> 关联文档：`tasks/skill-design-patterns-plan.md`、`tasks/skill-design-patterns-rationale.md`

---

## 背景

医学链路已有完整的 Reviewer 模式——`rule_templates` 就是 checklist，`findings` 按 `risk_level` 分级输出。通用 Skill 侧缺少此能力，需要复用这个思路。

分两个阶段实现。

---

## 阶段一：短期靠 prompt + KB 绑定（0 代码改动）

现在就能做。Skill 作者在 SKILL.md 的 prompt 里**直接写 checklist**：

```markdown
---
name: code-reviewer
pharma-profile: general_flexible
---
你是一个代码审查助手。按以下清单逐条检查用户提交的代码：

## 检查清单
1. 函数是否有类型注解 → severity: warning
2. 是否有 SQL 拼接（注入风险）→ severity: error
3. 异常处理是否过于宽泛（bare except）→ severity: warning
4. 是否有硬编码密码/密钥 → severity: error
5. 函数长度是否超过 50 行 → severity: info

## 输出格式
对每条规则输出：
- 规则编号 + 描述
- pass / fail
- 失败时：具体位置 + 原因 + 修复建议
最后按 error → warning → info 分组汇总，给出总分（1-10）。
```

**优点**：零改动，立即可用，效果已经比"你帮我看看有什么问题"好一个量级。

**局限**：checklist 硬编码在 SKILL.md 里，换一套规则就要改 Skill。

---

## 阶段二：中期靠 KB 绑定动态加载 checklist（需改代码）

把 checklist 从 SKILL.md 抽出来，变成**绑定的 KB 文档**。同一个 Reviewer Skill 绑定不同 checklist 就能变成不同的审查工具。

### 用户视角流程

```
1. Skill 作者创建 Skill（general_flexible, pattern: reviewer）

2. 上传 checklist 文档到 KB
   例如："Python代码审查规范.md"（内含 20 条规则）

3. 在 KB 管理页面把文档绑定到 Skill
   （复用现有 skill_kb_bindings 机制）

4. SKILL.md 只写"怎么检查"，不写"检查什么"：
   ---
   name: code-reviewer
   pharma-profile: general_flexible
   metadata:
     pattern: reviewer
   ---
   ## 执行流程
   Step 1: 加载绑定的审查规范
   Step 2: 逐条对照规范检查用户输入
   Step 3: 按 error/warning/info 分级输出

5. 运行时系统自动追加 Reviewer 行为指令
```

### 运行时效果

```
用户调用 code-reviewer Skill，输入一段代码
    ↓
系统检测 pattern=reviewer
    ↓
自动追加 prompt："先加载绑定的审查规范，逐条核验，按严重性分组输出"
    ↓
LLM 调用 read_reference_file / search_knowledge_base
    → 拿到"Python代码审查规范.md"的 20 条规则
    ↓
LLM 逐条检查用户代码
    ↓
输出：
  ## Errors (must fix)
  - [Rule 2] SQL 拼接 → line 15: f"SELECT * FROM {table}" → 改用参数化查询
  - [Rule 4] 硬编码密钥 → line 3: API_KEY = "sk-..." → 改用环境变量

  ## Warnings (should fix)
  - [Rule 1] 缺少类型注解 → def process(data) → def process(data: dict) -> list

  ## Info (consider)
  - [Rule 5] 函数过长 → process() 62 行 → 建议拆分

  ## Score: 4/10
```

### 需要改的文件

| 文件 | 改动 | 说明 |
|------|------|------|
| `backend/app/skills_runtime/skillmd_parser.py` | 解析 `metadata.pattern` 字段 | 从 frontmatter 提取，存入 parsed result |
| `backend/app/services/skill_service.py` | 导入时把 pattern 存入 `compiled_dsl_json.compile_meta` | 在 `_create_general_skill()` 路径中 |
| `backend/app/services/general_task_service.py` | `_build_system_prompt` 根据 pattern 注入行为指令 | 核心改动 |

### 核心改动：`_build_system_prompt` 增加 pattern 感知

```python
# general_task_service.py

def _build_system_prompt(version: dict) -> str:
    base = ...  # 现有逻辑不变

    # 新增：根据 pattern 注入行为指令
    pattern = _get_pattern(version)
    if pattern == "reviewer":
        base += (
            "\n\n## 审查模式\n"
            "你正在执行 Reviewer 模式。请：\n"
            "1. 先用 read_reference_file 或 search_knowledge_base 加载绑定的审查规范\n"
            "2. 逐条对照规范检查输入内容\n"
            "3. 每条规则输出：规则描述 + pass/fail + 原因\n"
            "4. 按严重性分组（error → warning → info）输出汇总\n"
        )
    return base


def _get_pattern(version: dict) -> str | None:
    """从 compiled_dsl_json.compile_meta 中提取 pattern。"""
    dsl = version.get("compiled_dsl_json")
    if not dsl:
        return None
    if isinstance(dsl, str):
        import json
        try:
            dsl = json.loads(dsl)
        except (json.JSONDecodeError, TypeError):
            return None
    meta = dsl.get("compile_meta", {})
    return meta.get("pattern")
```

### 不需要改的

| 组件 | 原因 |
|------|------|
| **数据库** | pattern 存在已有的 `compiled_dsl_json` JSON 字段里，无需加列 |
| **KB 绑定机制** | 已有 `skill_kb_bindings` 表 + 绑定 API，直接复用 |
| **通用 Skill 工具** | `read_reference_file` / `search_knowledge_base` 已存在 |
| **前端（非必须）** | Skill Studio 加个 pattern 下拉框即可，不加也能用 |

### 扩展性

同一个 Reviewer Skill 框架，绑定不同 checklist 文档即可变成不同审查工具：

| 绑定的 KB 文档 | 变成什么 |
|---------------|---------|
| Python代码审查规范.md | Python 代码审查 |
| OWASP-Top-10.md | 安全漏洞审计 |
| API文档质量标准.md | API 文档质量检查 |
| 合同条款审查清单.md | 法务合同审查 |
| 药品说明书审查规范.md | 说明书合规审查 |

Skill 本身不用改，只换绑定文档。

### 预估工作量

- 阶段一：0（现在就能让 Skill 作者这样写 SKILL.md）
- 阶段二：1-2 天（3 个文件，核心逻辑约 30 行）

### 阶段二门禁

- [ ] `skillmd_parser.py` 正确解析 `metadata.pattern` 字段
- [ ] `_create_general_skill()` 将 pattern 存入 `compile_meta`
- [ ] `_build_system_prompt()` 检测到 pattern=reviewer → 追加审查指令
- [ ] 无 pattern 字段的 Skill → 不追加任何内容（向后兼容）
- [ ] Reviewer Skill + 绑定 KB → LLM 成功加载 checklist 并逐条输出
- [ ] Reviewer Skill 无绑定 KB → LLM 用 SKILL.md 内的 inline checklist

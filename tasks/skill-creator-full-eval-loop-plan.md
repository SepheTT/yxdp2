# 方案 B：完整 Skill Eval 循环实施计划

> 目标：在现有 general_flexible Skill 平台上，接入类 skill-creator 的"自动化测试 → 评分 → 人工审评 → LLM 改进 → 迭代"闭环。

## 一、背景与现状

### 已有能力（不需要改动）

| 能力 | 对应代码 | 状态 |
|------|---------|------|
| SKILL.md 标准格式 | `skillmd_parser.py` | 已完成 |
| Bundle 支持（scripts/references/assets） | `github_import_service.py` + `compatibility_scanner.py` | 已完成 |
| 4 条创建路径（直接/Markdown/URL/AI-Create） | `skills.py` + `skill_studio.py` | 已完成 |
| General Skill 执行（default + deep_agent） | `general_task_service.py` | 已完成 |
| 沙箱执行 + 文件挂载 | `general_agent_runtime_service.py` + Docker | 已完成 |
| 异步任务执行 | `ThreadPoolExecutor`（general_task_service） + ARQ Worker | 已完成 |

### 缺失能力（本方案要补）

1. **Eval 测试用例管理** — 无法为一个 skill 定义一组测试输入和期望输出
2. **自动化对比测试** — 无法并行跑 with-skill / without-skill 做对比
3. **结构化评分** — 无法用 LLM 自动判断"输出是否满足预期"
4. **人工审评界面** — 无法让用户逐个查看测试结果并写反馈
5. **LLM 自动改进** — 无法根据反馈自动改写 SKILL.md / prompt_template
6. **迭代历史追踪** — 无法记录每轮改进的效果变化

## 二、架构设计

### 执行流程

```
用户配置测试用例
       ↓
触发评测（POST /skills/{id}/evals/run）
       ↓
┌──────────────────────────────────────┐
│  skill_eval_service.py               │
│                                      │
│  for each test_case:                 │
│    ├─ submit with-skill task ──→ ThreadPoolExecutor │
│    └─ submit without-skill task ──→ ThreadPoolExecutor │
│                                      │
│  等待所有任务完成                      │
│  收集结果 → skill_eval_runs 表         │
└──────────────────────────────────────┘
       ↓
LLM 评分（grading）
       ↓
前端展示对比结果
       ↓
用户写反馈 → skill_eval_feedback 表
       ↓
LLM 自动改进 → 新 skill_version
       ↓
下一轮迭代（iteration+1）
```

### 核心设计决策

**Q: 为什么用 `general_task_service.run_skill_sync()` 而不是 ARQ？**
A: general_task_service 已有完整的执行链路（prompt 渲染、KB 检索、deep_agent 沙箱、审计记录）。用 ARQ 需要重建这些能力。ThreadPoolExecutor 已经能并行 4 个任务，eval 场景够用。

**Q: without-skill 的 baseline 怎么跑？**
A: 构造一个 "bare LLM" 调用——相同的 user input，但 system_prompt 只用通用的 "You are a helpful assistant."，不注入 skill 的 prompt_template 和 KB context。通过 `_call_llm_raw()` 直接调用。

**Q: 评分怎么做？**
A: 每个测试用例可以定义 N 个 assertions（如"输出包含联系人姓名"、"使用了表关联而非单表查询"）。用 LLM（`_call_llm_raw_messages`）做 grader：给它 assertion + 实际输出，让它判断 pass/fail 并给出 evidence。

## 三、数据库表设计

### 新增 5 张表

```sql
-- 1. 测试用例
CREATE TABLE skill_eval_cases (
    case_id       TEXT PRIMARY KEY,
    skill_id      TEXT NOT NULL REFERENCES skills(skill_id),
    case_name     TEXT NOT NULL,            -- 简短描述，如 "查询感染防控联系人"
    input_text    TEXT NOT NULL,            -- 模拟用户输入
    input_files   TEXT,                     -- JSON array of file_ids（可选）
    expected_output TEXT,                   -- 期望输出的自然语言描述
    assertions    TEXT,                     -- JSON array: [{"text": "...", "weight": 1.0}]
    is_active     BOOLEAN DEFAULT TRUE,
    created_at    TEXT NOT NULL,
    updated_at    TEXT
);

-- 2. 迭代轮次
CREATE TABLE skill_eval_iterations (
    iteration_id    TEXT PRIMARY KEY,
    skill_id        TEXT NOT NULL REFERENCES skills(skill_id),
    version_id      TEXT NOT NULL,          -- 本轮测试的 skill_version_id
    iteration_number INTEGER NOT NULL,      -- 1, 2, 3...
    status          TEXT NOT NULL DEFAULT 'pending',  -- pending/running/grading/review/completed
    summary_json    TEXT,                   -- {pass_rate, avg_score, total_cases, ...}
    created_at      TEXT NOT NULL,
    completed_at    TEXT
);

-- 3. 单次运行结果
CREATE TABLE skill_eval_runs (
    eval_run_id   TEXT PRIMARY KEY,
    iteration_id  TEXT NOT NULL REFERENCES skill_eval_iterations(iteration_id),
    case_id       TEXT NOT NULL REFERENCES skill_eval_cases(case_id),
    run_type      TEXT NOT NULL,            -- 'with_skill' | 'without_skill'
    general_run_id TEXT,                    -- 关联 general_runs 审计记录
    output_text   TEXT,                     -- LLM 实际输出
    artifacts_json TEXT,                    -- deep_agent 产出的文件
    duration_ms   INTEGER,
    tokens_used   INTEGER,
    error_text    TEXT,
    created_at    TEXT NOT NULL
);

-- 4. 评分结果
CREATE TABLE skill_eval_gradings (
    grading_id    TEXT PRIMARY KEY,
    eval_run_id   TEXT NOT NULL REFERENCES skill_eval_runs(eval_run_id),
    assertions_json TEXT NOT NULL,          -- [{text, passed, evidence}]
    pass_rate     REAL,                     -- 0.0 ~ 1.0
    claims_json   TEXT,                     -- 额外发现的 claims
    graded_at     TEXT NOT NULL
);

-- 5. 用户反馈
CREATE TABLE skill_eval_feedback (
    feedback_id   TEXT PRIMARY KEY,
    iteration_id  TEXT NOT NULL REFERENCES skill_eval_iterations(iteration_id),
    case_id       TEXT NOT NULL REFERENCES skill_eval_cases(case_id),
    feedback_text TEXT NOT NULL DEFAULT '', -- 空 = 满意
    submitted_at  TEXT NOT NULL
);
```

## 四、后端实现

### 4.1 新增 Service: `skill_eval_service.py`

核心函数：

```python
# ─── 测试用例 CRUD ────────────────────────────
def create_eval_case(conn, skill_id, payload) -> dict
def list_eval_cases(conn, skill_id) -> list[dict]
def update_eval_case(conn, case_id, payload) -> dict
def delete_eval_case(conn, case_id) -> None

# ─── 评测执行 ─────────────────────────────────
def run_eval_iteration(conn, skill_id, version_id) -> dict
    """
    1. 创建 iteration 记录
    2. 加载该 version 的 skill 配置
    3. 对每个 active case:
       a. 提交 with_skill 任务（调 run_skill_sync）
       b. 提交 without_skill 任务（调 _call_llm_raw）
    4. 收集所有结果写入 skill_eval_runs
    5. 触发 grading
    6. 返回 iteration_id
    """

# ─── 评分 ─────────────────────────────────────
def grade_iteration(conn, iteration_id) -> None
    """
    对每个 with_skill run:
      1. 读取 case 的 assertions
      2. 构造 grader prompt（assertion + 实际输出）
      3. 调 _call_llm_raw_messages 获取评分
      4. 解析结果写入 skill_eval_gradings
    汇总 pass_rate → 更新 iteration summary
    """

# ─── 反馈与改进 ───────────────────────────────
def submit_feedback(conn, iteration_id, feedbacks: list[dict]) -> None
def improve_skill(conn, skill_id, iteration_id) -> dict
    """
    1. 读取当前 version 的 SKILL.md / prompt_template
    2. 读取所有 case 的评分结果 + 用户反馈
    3. 构造 improvement prompt（当前 prompt + 失败案例 + 反馈）
    4. 调 LLM 生成改进后的 prompt
    5. 调 create_skill_version 保存为新版本
    6. 返回新 version_id
    """

# ─── 查询 ─────────────────────────────────────
def get_iteration_detail(conn, iteration_id) -> dict
def list_iterations(conn, skill_id) -> list[dict]
def get_benchmark(conn, skill_id) -> dict  # 跨迭代汇总
```

### 4.2 Grader Prompt 设计

```python
GRADER_SYSTEM_PROMPT = """你是一个评分器。给定一组断言（assertions）和一段实际输出，
逐条判断每个断言是否通过。

规则：
- PASS：输出中有明确证据支持该断言
- FAIL：无证据，或证据与断言矛盾
- 给出具体的 evidence（引用原文）
- 不要部分通过，每个断言非 PASS 即 FAIL

输出格式（严格 JSON）：
{
  "results": [
    {"text": "断言原文", "passed": true/false, "evidence": "引用的证据"}
  ]
}
"""
```

### 4.3 Improver Prompt 设计

```python
IMPROVER_SYSTEM_PROMPT = """你是一个 Skill 优化专家。根据测试结果和用户反馈，改进 Skill 的 prompt。

当前 prompt：
{current_prompt}

测试结果摘要：
{test_summary}

用户反馈：
{feedback_summary}

改进原则：
1. 从失败案例中概括通用规律，不要只修特例
2. 保持 prompt 精简，删掉无效内容
3. 解释 why 而不是堆 MUST
4. 不要让 prompt 膨胀到超过原来的 2 倍长度

请输出改进后的完整 prompt，用 <improved_prompt> 标签包裹。
"""
```

### 4.4 新增 API 端点

```python
# backend/app/api/v1/skill_eval.py

router = APIRouter(prefix="/skills/{skill_id}/evals", tags=["skill-eval"])

@router.get("/cases")           # 列出测试用例
@router.post("/cases")          # 创建测试用例
@router.put("/cases/{case_id}") # 更新测试用例
@router.delete("/cases/{case_id}")  # 删除测试用例

@router.post("/run")            # 触发一轮评测
@router.get("/iterations")      # 列出所有迭代
@router.get("/iterations/{iteration_id}")  # 某轮详情（含 runs + gradings）

@router.post("/iterations/{iteration_id}/feedback")  # 提交反馈
@router.post("/iterations/{iteration_id}/improve")   # 触发 LLM 改进

@router.get("/benchmark")       # 跨迭代 benchmark 数据
```

## 五、前端实现

### 5.1 新增页面

#### 页面 1：评测配置页 `/skill-studio/eval/[skillId]`

```
┌─────────────────────────────────────────────────┐
│  ← 返回 Skill 详情            [开始评测]         │
├─────────────────────────────────────────────────┤
│                                                 │
│  测试用例列表                                    │
│  ┌───────────────────────────────────────────┐  │
│  │ #1 查询感染防控联系人        [编辑] [删除]  │  │
│  │    输入: "帮我查一下负责感染防控的..."      │  │
│  │    期望: 包含联系人姓名和电话              │  │
│  │    断言: ✓包含姓名 ✓包含电话 ✓做了表关联   │  │
│  ├───────────────────────────────────────────┤  │
│  │ #2 列出三甲医院地址          [编辑] [删除]  │  │
│  │    输入: "列出所有三级甲等医院的地址"      │  │
│  │    ...                                    │  │
│  └───────────────────────────────────────────┘  │
│                                                 │
│  [+ 添加测试用例]                                │
│                                                 │
│  迭代历史                                        │
│  ┌───────────────────────────────────────────┐  │
│  │ 轮次  版本        通过率    状态    操作    │  │
│  │ #3    v3-improve  85%     completed [查看] │  │
│  │ #2    v2-improve  60%     completed [查看] │  │
│  │ #1    v1-draft    40%     completed [查看] │  │
│  └───────────────────────────────────────────┘  │
└─────────────────────────────────────────────────┘
```

#### 页面 2：评测结果对比页 `/skill-studio/eval/[skillId]/iterations/[iterationId]`

```
┌─────────────────────────────────────────────────┐
│  ← 返回评测    测试用例 [< 1/3 >]    [提交反馈]  │
├──────────────────────┬──────────────────────────┤
│                      │                          │
│  With Skill          │  Without Skill           │
│  ──────────          │  ──────────              │
│  [skill 版本的输出]   │  [裸 LLM 的输出]          │
│                      │                          │
│                      │                          │
├──────────────────────┴──────────────────────────┤
│                                                 │
│  评分结果                                        │
│  ✅ 包含联系人姓名 — "输出第3行: 张三..."        │
│  ✅ 包含电话号码 — "输出第3行: 138xxxx"          │
│  ❌ 使用了表关联 — "仅查询了单表，未做 JOIN"      │
│                                                 │
│  上一轮输出（折叠）  ▶                            │
│                                                 │
│  反馈                                            │
│  ┌───────────────────────────────────────────┐  │
│  │ 查出来了但没显示机构名称...                  │  │
│  └───────────────────────────────────────────┘  │
└─────────────────────────────────────────────────┘
```

#### 页面 3：Benchmark 汇总页 `/skill-studio/eval/[skillId]/benchmark`

```
┌─────────────────────────────────────────────────┐
│  通过率趋势                                      │
│  100% ┤                                          │
│   80% ┤                    ●───●                 │
│   60% ┤           ●───●                          │
│   40% ┤  ●───●                                   │
│   20% ┤                                          │
│    0% ┼────┼────┼────┼────┼                      │
│       #1   #2   #3   #4                          │
├─────────────────────────────────────────────────┤
│  各用例明细                                      │
│  ┌──────────────┬──────┬──────┬──────┬──────┐   │
│  │ 测试用例      │ #1   │ #2   │ #3   │ #4   │   │
│  ├──────────────┼──────┼──────┼──────┼──────┤   │
│  │ 查联系人      │ 1/3  │ 2/3  │ 3/3  │ 3/3  │   │
│  │ 列出三甲地址  │ 0/2  │ 1/2  │ 1/2  │ 2/2  │   │
│  │ 交叉职责查询  │ 0/3  │ 0/3  │ 2/3  │ 2/3  │   │
│  └──────────────┴──────┴──────┴──────┴──────┘   │
├─────────────────────────────────────────────────┤
│  耗时 & Token                                    │
│  平均响应: 3.2s → 2.8s → 2.5s → 2.4s            │
│  平均 token: 1200 → 980 → 850 → 820             │
└─────────────────────────────────────────────────┘
```

### 5.2 改造现有页面

**Skill 详情页** `/skills/[skillId]`：
- 新增 "评测" Tab 或卡片
- 显示最近一次迭代的通过率
- "进入评测" 按钮跳转到评测配置页

**AI-Create 页** `/skill-studio/ai-create`：
- Skill 创建成功后，弹出提示："是否配置自动化测试用例？"
- 点击后跳转评测配置页

### 5.3 前端类型定义

```typescript
// lib/api.ts 新增

interface EvalCase {
  case_id: string;
  case_name: string;
  input_text: string;
  expected_output: string;
  assertions: { text: string; weight: number }[];
}

interface EvalIteration {
  iteration_id: string;
  iteration_number: number;
  version_id: string;
  status: 'pending' | 'running' | 'grading' | 'review' | 'completed';
  summary: {
    total_cases: number;
    pass_rate: number;
    avg_duration_ms: number;
  };
}

interface EvalRun {
  eval_run_id: string;
  case_id: string;
  run_type: 'with_skill' | 'without_skill';
  output_text: string;
  duration_ms: number;
  grading?: {
    assertions: { text: string; passed: boolean; evidence: string }[];
    pass_rate: number;
  };
}

interface EvalFeedback {
  case_id: string;
  feedback_text: string;
}
```

## 六、与理想 skill-creator 的差距总结

| 环节 | 理想版 | 本方案 | 差距 | 影响 |
|------|--------|--------|------|------|
| Skill 创建 | Claude 对话 + SKILL.md | 4 条创建路径 | 无 | 无 |
| Bundle 支持 | scripts/references/assets | GitHub 导入已支持 | 无 | 无 |
| 并行测试 | 独立 subagent | ThreadPoolExecutor + run_skill_sync | 小 | 灵活性略低但功能等价 |
| 评分 | 独立 grader agent 读 transcript | LLM 调用判断 assertion | 小 | 少了过程诊断，但结论判断准确 |
| 评审界面 | 独立 HTML（generate_review.py） | 集成在 Next.js 前端 | 形式不同 | 用户体验更好 |
| 反馈收集 | feedback.json 文件 | DB 表 + API | 形式不同 | 更可靠 |
| LLM 改进 | Anthropic API + extended thinking | 本地 LLM + _call_llm_raw_messages | 小 | 取决于模型能力 |
| 脚本自动提炼 | 观察重复 → 固化 | 未实现 | 中 | deep_agent 场景可后续补 |
| 描述优化 | claude -p 测触发率 | 跳过 | 大但不适用 | BM25 匹配不需要此能力 |

## 七、工作量估算

| 模块 | 内容 | 预估 |
|------|------|------|
| DB Migration | 5 张新表 | 0.5 天 |
| skill_eval_service.py | eval CRUD + 执行 + 评分 + 改进 | 3-4 天 |
| skill_eval API | 8 个端点 | 1.5 天 |
| 前端：评测配置页 | 用例 CRUD + 迭代列表 | 2-3 天 |
| 前端：结果对比页 | with/without 对比 + 评分 + 反馈 | 3-4 天 |
| 前端：Benchmark 页 | 趋势图 + 明细表 | 1-2 天 |
| 现有页面改造 | Skill 详情 + AI-Create 入口 | 1 天 |
| 联调测试 | 端到端跑通 | 2-3 天 |
| **总计** | | **15-18 天** |

## 八、实施顺序建议

1. **Week 1**：DB 表 + skill_eval_service（执行 + 评分） + API
2. **Week 2**：前端评测配置页 + 结果对比页
3. **Week 3**：LLM 改进 + Benchmark 页 + 联调
4. **Week 3-4**：现有页面入口 + 优化迭代体验

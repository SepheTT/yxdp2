# Skill 自动进化体系 实施计划

> 目标：让 skill 从"人工编写 → 人工发布"走向"数据驱动 → 辅助进化 → 人工审批"。
> 核心原则：**不自动改任何 skill，所有变更走人工 review + publish 流程。** 系统只负责收集信号、发现 pattern、生成建议。

---

## 架构全景

```
┌──────────────────────────────────────────────────────────┐
│  层 6：生态自组织（v3+）                                   │
│  skill 链发现 / 路由优化 / 市场反馈闭环                     │
├──────────────────────────────────────────────────────────┤
│  层 5：知识协同进化                                       │
│  5a. evidence 缺口发现  ← Phase 1                        │
│  5b. KB 更新影响分析                                      │
│  5c. 知识新鲜度追踪                                       │
├──────────────────────────────────────────────────────────┤
│  层 4：群体智慧沉淀                                       │
│  4a. 跨用户修正聚类                                       │
│  4b. 最佳实践提取                                         │
│  4c. 场景聚类（拆分建议）                                  │
├──────────────────────────────────────────────────────────┤
│  层 3：LLM 辅助改进                                       │
│  prompt 修改建议 / 规则草稿 / 人工 review                  │
├──────────────────────────────────────────────────────────┤
│  层 2：定期分析报告                                       │
│  编辑率 / 失败 pattern / evidence 命中率 / 趋势            │
├──────────────────────────────────────────────────────────┤
│  层 1：被动收集  ← Phase 1                                │
│  用户反馈 / 执行 trace 持久化 / artifact 编辑 diff          │
└──────────────────────────────────────────────────────────┘
```

---

## Phase 1：层 1（被动收集）+ 层 5a（evidence 缺口发现）

### 目标

零改变用户体验，只做数据积累和离线分析。Phase 1 完成后，管理员能看到：
1. 每个 skill 的用户满意度趋势
2. 哪些 skill 的输出被用户频繁修改
3. 哪些规则总是找不到 evidence

### 1.1 数据模型变更

#### 新表：`skill_run_feedback`

```sql
CREATE TABLE IF NOT EXISTS skill_run_feedback (
    feedback_id     VARCHAR PRIMARY KEY,
    run_id          VARCHAR NOT NULL REFERENCES general_runs(run_id) ON DELETE CASCADE,
    skill_id        VARCHAR NOT NULL,
    user_id         VARCHAR NOT NULL,
    score           INTEGER NOT NULL,       -- 1~5 (1=差 3=一般 5=好)
    feedback_text   TEXT,                   -- 可选的文字反馈
    feedback_tags   TEXT,                   -- JSON array: ["结果不准确", "缺少依据", "格式问题", ...]
    created_at      VARCHAR NOT NULL,
    UNIQUE(run_id, user_id)                 -- 一个用户对一次 run 只能反馈一次
);
CREATE INDEX IF NOT EXISTS idx_skill_run_feedback_skill ON skill_run_feedback(skill_id);
CREATE INDEX IF NOT EXISTS idx_skill_run_feedback_created ON skill_run_feedback(created_at);
```

设计说明：
- 与现有 `skill_eval_feedback` 分离——eval 是"评测迭代的反馈"，这里是"真实执行的反馈"
- `feedback_tags` 预定义枚举 + 允许自由文本，既能聚合统计又不限制表达
- `score` 是 1-5 而非 boolean，能区分"还行但可以更好"和"完全错误"

#### `general_runs` 新增列

```sql
ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS evidence_hit_summary_json TEXT;
```

说明：在 review pipeline 的 `finalize_run` 节点，把 `per_rule_evidence` 的命中统计快照写到 run 上。
结构：
```json
{
  "total_rules": 12,
  "rules_with_evidence": 9,
  "rules_without_evidence": 3,
  "missing_rules": ["rule_id_1", "rule_id_2", "rule_id_3"],
  "avg_evidence_count_per_rule": 2.3,
  "avg_top_score": 0.72
}
```

现状：`per_rule_evidence` 只存在于 GraphState 里，run 结束后丢失。
这个列让 evidence 命中率可以离线聚合，不需要重跑 pipeline。

### 1.2 后端服务

#### 新建：`backend/app/services/skill_evolution_service.py`

```python
# ─── 反馈收集 ────────────────────────────────────────────

def submit_run_feedback(
    conn, *, run_id: str, skill_id: str, user_id: str,
    score: int, feedback_text: str = "", feedback_tags: list[str] = [],
) -> dict:
    """用户对一次 skill 执行结果的反馈。1-5 分 + 可选标签 + 可选文字。"""

def get_run_feedback(conn, run_id: str) -> Optional[dict]:
    """获取某次 run 的用户反馈。"""


# ─── Evidence 缺口分析 ────────────────────────────────────

def compute_evidence_gap_report(
    conn, *, skill_id: str, days: int = 30, min_runs: int = 5,
) -> dict:
    """聚合一个 skill 近 N 天的 evidence 命中数据。
    
    Returns:
      {
        "skill_id": "...",
        "skill_name": "...",
        "period_days": 30,
        "total_runs": 47,
        "avg_evidence_hit_rate": 0.75,   # rules_with_evidence / total_rules
        "chronic_missing_rules": [       # 超过 50% 的 run 都缺 evidence 的规则
          {"rule_id": "...", "miss_rate": 0.82, "rule_label": "..."},
        ],
        "evidence_quality_trend": [      # 按周的 avg_top_score 趋势
          {"week": "2026-W15", "avg_hit_rate": 0.73, "avg_top_score": 0.71},
        ],
      }
    """

def compute_evidence_gap_report_all(
    conn, *, days: int = 30, min_runs: int = 5,
) -> list[dict]:
    """所有 published skill 的 evidence 缺口报告汇总。"""


# ─── Skill 健康仪表盘数据 ─────────────────────────────────

def compute_skill_health_snapshot(
    conn, *, skill_id: str, days: int = 30,
) -> dict:
    """单个 skill 的综合健康快照。
    
    Returns:
      {
        "skill_id": "...",
        "skill_name": "...",
        "period_days": 30,
        "execution_stats": {
          "total_runs": 47,
          "success_rate": 0.94,
          "avg_duration_ms": 12300,
          "p95_duration_ms": 28000,
        },
        "feedback_stats": {
          "total_feedbacks": 23,
          "avg_score": 3.8,
          "score_distribution": {1: 1, 2: 2, 3: 5, 4: 8, 5: 7},
          "top_tags": [
            {"tag": "结果不准确", "count": 4},
            {"tag": "缺少依据", "count": 3},
          ],
        },
        "artifact_edit_stats": {          # 来源：session_artifacts + artifact_versions
          "total_artifacts": 35,
          "artifacts_with_user_edits": 12,
          "edit_rate": 0.34,              # 34% 的输出被用户修改了
        },
        "evidence_gap": { ... },          # compute_evidence_gap_report 的结果
      }
    """
```

### 1.3 Pipeline 改动：持久化 evidence 命中摘要

**文件：** `backend/app/graph/nodes/finalize_run.py`

在 `finalize_run` 中，run 写入 DB 之前，从 `state["per_rule_evidence"]` 提取摘要：

```python
def _build_evidence_hit_summary(state: GraphState) -> Optional[dict]:
    per_rule = state.get("per_rule_evidence") or {}
    gated_rules = state.get("gated_rules") or []
    if not gated_rules:
        return None
    
    total = len(gated_rules)
    with_evidence = sum(1 for r in gated_rules if per_rule.get(r.get("rule_id")))
    missing = [
        {"rule_id": r.get("rule_id"), "rule_label": r.get("label") or r.get("rule_id")}
        for r in gated_rules
        if not per_rule.get(r.get("rule_id"))
    ]
    scores = [
        max((c.get("_adjusted_score") or c.get("retrieval_score") or 0)
            for c in chunks)
        for chunks in per_rule.values()
        if chunks
    ]
    return {
        "total_rules": total,
        "rules_with_evidence": with_evidence,
        "rules_without_evidence": total - with_evidence,
        "missing_rules": missing,
        "avg_evidence_count_per_rule": round(
            sum(len(v) for v in per_rule.values()) / max(total, 1), 2
        ),
        "avg_top_score": round(sum(scores) / max(len(scores), 1), 3) if scores else None,
    }
```

写到 `general_runs.evidence_hit_summary_json`。

注意：这个改动只影响 review pipeline（`engine_profile='medical_strict'`），不影响 chat skill（`general_flexible`）。chat skill 走 `run_skill_sync` 不经过 LangGraph pipeline，没有 `per_rule_evidence`。

### 1.4 API 端点

```
POST /api/v1/skill-evolution/runs/{run_id}/feedback
  Body: { score: 1-5, feedback_text?: string, feedback_tags?: string[] }
  Response: { feedback_id, run_id, score, created_at }
  权限：run owner 或 admin

GET  /api/v1/skill-evolution/skills/{skill_id}/health
  Query: days=30
  Response: compute_skill_health_snapshot() 结果
  权限：skill owner 或 admin

GET  /api/v1/skill-evolution/evidence-gaps
  Query: days=30, min_runs=5
  Response: { gaps: [ compute_evidence_gap_report() per skill ] }
  权限：admin

GET  /api/v1/skill-evolution/skills/{skill_id}/evidence-gaps
  Query: days=30, min_runs=5
  Response: compute_evidence_gap_report() 结果
  权限：skill owner 或 admin
```

### 1.5 前端

#### 反馈入口（最小改动）

在 run_skill 执行完成后的 `ToolInvocationCard` 结果区域，增加一排反馈按钮：

```
┌─────────────────────────────────────────────┐
│  技能输出内容...                              │
│                                             │
│  ──────────────────────────────────────────  │
│  对这次执行满意吗？                            │
│  ⭐⭐⭐⭐⭐   [提交反馈]                      │
│  □ 结果不准确  □ 缺少依据  □ 格式问题  □ 其他  │
└─────────────────────────────────────────────┘
```

位置：`frontend/src/components/chat/ChatView.tsx` 的 `ToolInvocationCard` 组件内，
在 `parsedResult` 存在且 `inv.state === "result"` 时渲染。

只渲染在 `run_skill` 工具结果之后，不影响其他工具。

#### Evidence 缺口看板

新增管理页面 `/admin/skill-health`（或集成到现有 `/admin/skills` 页面的 tab 中）。

数据来源：`GET /skill-evolution/evidence-gaps` + `GET /skill-evolution/skills/{id}/health`

显示内容：
- 各 skill 的健康得分卡片（执行量、成功率、平均反馈分、编辑率）
- Evidence 缺口列表：哪些 skill 的哪些规则经常找不到 evidence
- 点击某条规则 → 展示"最近 N 次 miss 的具体 run_id"，方便管理员决定是补 KB 还是改规则

### 1.6 验收标准

- [ ] `skill_run_feedback` 表创建成功，DDL 幂等
- [ ] `general_runs.evidence_hit_summary_json` 在 review pipeline run 结束后自动填充
- [ ] chat 内 run_skill 结果旁显示反馈按钮，提交后写入 `skill_run_feedback`
- [ ] 重复提交同一 run_id 更新而非报错（UPSERT）
- [ ] `GET /skill-evolution/skills/{id}/health` 返回完整的健康快照（含反馈统计 + 编辑率 + evidence 缺口）
- [ ] `GET /skill-evolution/evidence-gaps` 返回所有 published skill 的 evidence 缺口汇总
- [ ] admin 页面可视化 evidence 缺口（规则级别 miss_rate 排序）
- [ ] 单元测试：`_build_evidence_hit_summary` 覆盖 0 rules / 部分命中 / 全部命中 / 无 per_rule_evidence 场景
- [ ] 单元测试：`compute_evidence_gap_report` 的聚合逻辑
- [ ] 单元测试：反馈 API 权限（owner 可提交、非 owner 403、admin 可提交）

### 1.7 预估工作量

| 模块 | 工作量 |
|------|--------|
| DDL + schema | 0.5 天 |
| `finalize_run` evidence 摘要持久化 | 0.5 天 |
| `skill_evolution_service.py` | 1.5 天 |
| API 端点 | 0.5 天 |
| 前端反馈组件 | 1 天 |
| 前端 evidence 缺口看板 | 1.5 天 |
| 单元测试 | 1 天 |
| **合计** | **~6.5 天** |

---

## Phase 2：层 2（定期分析报告）+ 层 4a（跨用户修正聚类）

### 前置条件

- Phase 1 上线且运行 ≥ 2 周
- `skill_run_feedback` 有 ≥ 50 条记录
- `evidence_hit_summary_json` 有 ≥ 100 条 run 记录

### 2.1 定期报告系统

利用现有 `scheduled_task_service` + arq worker 基础设施，新增一个系统级定期任务。

#### 新建：`backend/app/services/skill_health_report_service.py`

```python
def generate_weekly_health_report(conn) -> dict:
    """生成所有 published skill 的周报。
    
    输出结构：
    {
      "report_id": "rpt_...",
      "period": "2026-W15",
      "generated_at": "2026-04-12T08:00:00Z",
      "skills": [
        {
          "skill_id": "...",
          "skill_name": "...",
          "health_score": 82,          # 0-100 综合评分
          "execution_count": 47,
          "avg_feedback_score": 3.8,
          "artifact_edit_rate": 0.34,
          "evidence_hit_rate": 0.75,
          "trend": "declining",         # stable | improving | declining
          "alerts": [
            "编辑率从上周 22% 上升到 34%（+55%）",
            "规则 rule_x 连续 3 周 evidence 命中率 < 20%",
          ],
          "chronic_evidence_gaps": [ ... ],
        },
      ],
      "system_alerts": [
        "3 个 skill 的 evidence 缺口率 > 50%，建议检查 KB 覆盖度",
      ],
    }
    """
```

#### 新表：`skill_health_reports`

```sql
CREATE TABLE IF NOT EXISTS skill_health_reports (
    report_id       VARCHAR PRIMARY KEY,
    period_label    VARCHAR NOT NULL,        -- "2026-W15"
    report_json     TEXT NOT NULL,           -- 完整报告 JSON
    created_at      VARCHAR NOT NULL,
    UNIQUE(period_label)
);
```

#### 触发方式

两种：
1. **系统 scheduled_task**：周一 8:00 自动跑（创建一个 system 级别的 scheduled_task，trigger_type=cron）
2. **手动 API**：`POST /skill-evolution/reports/generate`（admin only，用于调试）

### 2.2 跨用户修正聚类

当同一个 skill 被多个用户修正了同一类输出时，说明 skill 有系统性偏差。

#### 数据源

```sql
-- 找到被多个用户修正过的 skill 输出 pattern
SELECT
    sa.session_id,
    gr.skill_id,
    gr.run_id,
    av.content_text AS user_edited_content,
    av_sys.content_text AS system_original_content  -- content_ref → resolve
FROM artifact_versions av
JOIN session_artifacts sa ON sa.artifact_id = av.artifact_id
JOIN general_runs gr ON gr.run_id = sa.source_run_id
JOIN artifact_versions av_sys
  ON av_sys.artifact_id = av.artifact_id AND av_sys.version_number = 1
WHERE av.edit_source = 'user_edit'
  AND sa.source_type = 'job_run'
  AND gr.skill_id = %s
  AND av.created_at > %s
ORDER BY av.created_at DESC
```

对每个 skill，取所有 `user_edit` 版本的 diff，用 LLM 做聚类/摘要：

```python
def analyze_user_corrections(
    conn, *, skill_id: str, days: int = 30, max_samples: int = 50,
) -> dict:
    """分析用户修正 pattern。
    
    Returns:
      {
        "skill_id": "...",
        "total_corrections": 23,
        "correction_clusters": [
          {
            "pattern": "用户经常把「异常」改成「正常可接受」",
            "frequency": 8,
            "sample_diffs": [ ... ],
            "suggested_action": "考虑在 prompt 中增加对 X 情况的豁免规则",
          },
        ],
      }
    """
```

注意：聚类分析依赖 LLM 调用，有成本。只在报告生成时执行，不在用户路径上。

### 2.3 验收标准

- [ ] 周报自动生成并持久化
- [ ] 报告含 health_score（综合评分）、trend（趋势）、alerts（预警）
- [ ] 跨用户修正聚类能发现 ≥ 2 个不同用户做了相同方向修正的 pattern
- [ ] admin 页面可查看历史周报 + 趋势图
- [ ] 单元测试：health_score 计算公式覆盖各种边界

### 2.4 预估工作量

| 模块 | 工作量 |
|------|--------|
| `skill_health_report_service.py` | 2 天 |
| 跨用户修正聚类 | 2 天 |
| 周报 scheduled_task + API | 1 天 |
| 前端报告查看页面 | 2 天 |
| 单元测试 | 1 天 |
| **合计** | **~8 天** |

---

## Phase 3：层 3（LLM 辅助改进）

### 前置条件

- Phase 2 运行 ≥ 4 周
- 有足够的反馈 + 修正聚类数据

### 3.1 改进建议生成

**基于现有 `skill_eval_service.improve_skill()` 的 IMPROVER_SYSTEM_PROMPT 模式扩展。**

区别：
- `skill_eval_service` 是基于评测用例的 prompt 改进
- 这里是基于**真实执行 + 用户反馈 + 修正聚类**的改进

```python
def generate_improvement_suggestions(
    conn, *, skill_id: str,
) -> dict:
    """基于最近一期周报 + 用户反馈 + 修正聚类，生成 prompt 改进建议。
    
    注入 LLM 的上下文：
    - 当前 skill 的 logic_notes / reasoning_schema
    - 最近一期 health report（含 evidence 缺口、编辑率）
    - 最近 top 5 低分反馈（含反馈文本 + 对应 run 的输出摘要）
    - 修正聚类结果（用户做了哪些系统性修改）
    
    Returns:
      {
        "skill_id": "...",
        "suggestions": [
          {
            "type": "prompt_revision",
            "target": "logic_notes 第 3 段",
            "current": "对于每日一次的用药频次...",
            "suggested": "对于每日一次的用药频次...（新增：但对于 X 类药物，每日一次属于常规剂量，不应标记为异常）",
            "reason": "8 位用户在近 30 天内修正了此类判断",
            "confidence": "high",
          },
          {
            "type": "new_rule",
            "suggested": "建议新增规则：...",
            "reason": "evidence 缺口分析发现...",
            "confidence": "medium",
          },
        ],
        "generated_at": "...",
      }
    """
```

### 3.2 展示与审批流程

在 Skill Studio 的版本管理页面增加一个 tab：**"AI 改进建议"**

```
┌────────────────────────────────────────────────────┐
│  Skill Studio > 病历质控 > AI 改进建议               │
├────────────────────────────────────────────────────┤
│                                                    │
│  📊 基于最近 30 天执行数据生成（47 次执行、23 条反馈） │
│                                                    │
│  建议 1: [高置信度] prompt 修正                      │
│  ┌──────────────────────────────────────────────┐  │
│  │  当前：对于每日一次的用药频次...                 │  │
│  │  建议：对于每日一次的用药频次...（新增豁免规则）  │  │
│  │  原因：8 位用户修正了同类判断                    │  │
│  │                                              │  │
│  │  [采纳并编辑]  [忽略]  [查看相关 run]           │  │
│  └──────────────────────────────────────────────┘  │
│                                                    │
│  建议 2: [中置信度] 新增规则                        │
│  ┌──────────────────────────────────────────────┐  │
│  │  建议：增加 XX 相互作用检查规则                  │  │
│  │  原因：evidence 缺口分析发现...                 │  │
│  │  [采纳并编辑]  [忽略]                          │  │
│  └──────────────────────────────────────────────┘  │
│                                                    │
│  [一键生成改进版本草稿]                              │
└────────────────────────────────────────────────────┘
```

"采纳并编辑" → 进入现有 skill version 编辑流程 → review → publish。
现有 `skill_service.create_skill_version()` + `publish_version()` 完全可以复用。

### 3.3 预估工作量

| 模块 | 工作量 |
|------|--------|
| `generate_improvement_suggestions` 服务 | 3 天 |
| LLM prompt 工程 + 调优 | 2 天 |
| Skill Studio 建议 tab UI | 3 天 |
| "采纳并编辑" → 版本编辑流程集成 | 1 天 |
| **合计** | **~9 天** |

---

## Phase 4：层 4b-c（最佳实践 + 场景聚类）+ 层 5b-c（知识协同进化）

### 4b. 最佳实践提取

某些用户对某类输入总是产出高质量结果（低编辑率 + 高反馈分）。
提取他们的输入模式，作为"推荐用法"。

```python
def extract_best_practices(conn, *, skill_id: str, days: int = 60) -> dict:
    """找到高质量 run 的共同特征。

    Returns:
      {
        "skill_id": "...",
        "total_runs_analyzed": 200,
        "high_quality_runs": 45,      # score >= 4 且无 user_edit
        "common_patterns": [
          {
            "pattern": "输入文本包含结构化的患者基本信息",
            "example_inputs": ["...", "..."],
            "quality_uplift": "+23% vs 平均",
          },
        ],
        "recommended_input_template": "建议输入格式：...",
      }
    """
```

展示位置：Skill 卡片详情页 / chat 提示词 / skill run 页面的输入引导。

### 4c. 场景聚类

```python
def discover_usage_segments(conn, *, skill_id: str, days: int = 60) -> dict:
    """发现一个 skill 实际上被用在了哪些不同场景。

    方法：对最近 N 次 run 的 input_text 做 embedding 聚类。

    Returns:
      {
        "clusters": [
          {"label": "门诊处方审核", "count": 120, "avg_score": 4.1},
          {"label": "住院医嘱审核", "count": 65, "avg_score": 3.2},
          {"label": "中药方剂审核", "count": 15, "avg_score": 2.8},
        ],
        "recommendation": "中药方剂审核场景质量显著低于其他场景，建议拆分为独立 skill",
      }
    """
```

### 5b. KB 更新影响分析

```python
def analyze_kb_update_impact(
    conn, *, doc_id: str,
) -> dict:
    """新增/更新一篇 KB 文档后，分析对现有 skill 的潜在影响。

    方法：对文档内容做关键词 + 语义匹配，找到可能引用该文档的 skill 规则。

    Returns:
      {
        "doc_id": "...",
        "doc_title": "2025版临床用药指南",
        "affected_skills": [
          {
            "skill_id": "...",
            "skill_name": "...",
            "affected_rules": ["rule_x", "rule_y"],
            "match_type": "keyword" | "semantic",
            "recommendation": "建议 review 规则 rule_x 中关于 X 的判断是否仍然有效",
          },
        ],
      }
    """
```

触发时机：在 `kb_service.create_kb_document()` 完成索引后，异步触发分析。

### 5c. 知识新鲜度追踪

```sql
ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS source_publication_date VARCHAR;
ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS freshness_status VARCHAR DEFAULT 'current';
  -- 'current' | 'potentially_outdated' | 'superseded'
ALTER TABLE kb_documents ADD COLUMN IF NOT EXISTS freshness_note TEXT;
```

定期扫描（或 admin 手动标记）：哪些文档已经有更新版本发布。
在 evidence 引用时标注"此 evidence 来源于 2023 年版指南，2025 版已更新"。

### 预估工作量

| 模块 | 工作量 |
|------|--------|
| 4b 最佳实践提取 | 3 天 |
| 4c 场景聚类 | 3 天 |
| 5b KB 影响分析 | 3 天 |
| 5c 知识新鲜度 | 2 天 |
| 前端展示 | 4 天 |
| **合计** | **~15 天** |

---

## Phase 5：层 6（生态自组织）

### 远期方向（v3+，此处只记录思路，不做详细设计）

**6a. Skill 链自动发现**

从 `chat_messages` 分析用户行为序列：
- "80% 的用户跑完 skill A 后紧接着跑 skill B" → 建议组合模板
- 在 chat 内完成 skill A 后，自动提示"是否继续用 B 处理？"

**6b. 路由优化**

把 `execute_run_skill` 的 auto-match（目前是 `resolve_general_skill` 关键词匹配）升级为基于执行历史的推荐：
- "这段输入文本和过去 skill X 的成功执行最相似" → 优先推荐 X

**6c. 市场反馈闭环**

`skill_market_listings` + run 数据 → 在 market 页面展示 skill 的使用统计和评分：
- 安装量、执行次数、平均反馈分、最近活跃度

---

## 总体路线图

```
2026-04
  Phase 1 编码（6.5 天）
    ├── DDL + evidence 摘要持久化
    ├── 反馈收集 API + 前端按钮
    ├── evidence 缺口分析服务
    └── admin evidence 看板

2026-05
  Phase 1 运行 + 数据积累
  
2026-06
  Phase 2 编码（8 天）
    ├── 周报系统 + 健康评分
    ├── 跨用户修正聚类
    └── admin 报告查看页

2026-07-08
  Phase 3 编码（9 天）
    ├── LLM 改进建议生成
    ├── Skill Studio 建议 tab
    └── 采纳 → 编辑 → 发布流程

2026-09+
  Phase 4（15 天）
    ├── 最佳实践 / 场景聚类
    └── KB 协同进化

2026-Q4+
  Phase 5 — 视用户量和 skill 数量决定
```

---

## 与现有系统的关系

| 现有模块 | 本方案如何复用 |
|---------|--------------|
| `skill_eval_service` | Phase 3 的 LLM 改进建议复用 `IMPROVER_SYSTEM_PROMPT` 模式 |
| `session_artifact_service` | Phase 1 的编辑率统计基于 `artifact_versions.edit_source` |
| `skill_service.create_skill_version` | Phase 3 的"采纳建议"走现有版本创建流程 |
| `skill_service.publish_version` | Phase 3 的人工审批走现有发布流程 |
| `scheduled_task_service` + arq | Phase 2 的周报生成走现有定时任务基建 |
| `chat_artifact_metrics` | Phase 1 的反馈指标走现有 metrics 基建 |
| `pre_retrieve_kb` | Phase 1 的 evidence 摘要从 GraphState 提取 |
| `finalize_run` | Phase 1 的 evidence 摘要在这里持久化 |

## 不做的事

- **不自动修改 skill prompt**——所有修改走人工 review + publish
- **不自动绑定/解绑 KB 文档**——只生成建议
- **不给 skill 打"质量分"然后下线低分 skill**——只提供数据，人决策
- **不在用户执行路径上加额外 LLM 调用**——所有分析都是离线/异步

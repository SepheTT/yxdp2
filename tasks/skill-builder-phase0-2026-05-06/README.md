# Skill Builder Phase 0 验证包

日期：2026-05-06

对应主方案：

- `tasks/low-code-clinical-skill-builder-v1-plan-2026-05-06.md`

## 0. Phase 0 目标

Phase 0 不写正式产品代码，不改 runtime，不改数据库。

它的目标是把 workflow archetype 从“方向草图”推进到可以开 Phase 1 / Phase 2 / Phase 3a 的接口契约。

本包回答 6 个问题：

1. 六类 archetype 的最小 schema 是否足以表达真实临床场景？
2. 五个复杂代表案例 + 一个 `linear_artifact` 对照案例能否被配置成合法 JSON？
3. Domain Editor 要让医生编辑什么，不让医生编辑什么？
4. Compiler 如何从 archetype_config 生成 `review_artifact`？
5. AI Draft 失败或 validator 失败时，用户怎么退回手工配置？
6. 混合场景什么时候进入 `composite_clinical_workflow` backlog？

## 1. 本包文件

| 文件 | 用途 |
|---|---|
| `schema-contract-v0.1.md` | 人类可读的 schema contract 草案 |
| `schemas/archetype-config.schema.json` | 可机器校验的草案 JSON Schema |
| `patient-facts-mapping.md` | Phase 0 data_path 到 V0 patient_facts 的映射表 |
| `cases/inpatient-medication-record-linear-artifact.json` | V0 住院药历 blueprint 翻译成 linear_artifact 的案例 |
| `cases/ppi-sup-decision-tree.json` | PPI/SUP 决策树案例 |
| `cases/centralized-procurement-weighted-scoring.json` | 集采综合评价评分案例 |
| `cases/medication-reconciliation-diff-engine.json` | 入出院用药重整案例 |
| `cases/treatment-stage-multi-axis-analysis.json` | 治疗阶段总结多轴线案例 |
| `cases/picu-24h-iterative-loop.json` | PICU 24h 监护闭环案例 |
| `drafts/composite-clinical-workflow-draft.json` | Phase 8 composite schema 边界草案 |
| `editor-sketches.md` | 每个 archetype 的 Domain Editor 草图 |
| `expression-builder-sketch.md` | decision_tree 条件表达式编辑器草图 |
| `compiler-flows.md` | 每个 archetype 的 compiler 纸面流程 |
| `runtime-integration.md` | V1 archetype runtime 与 V0 LangGraph artifact path 的接入决策 |
| `fallback-ux.md` | AI Draft / validator 失败时的 UX 路径 |
| `archetype-versioning.md` | archetype version 策略 |
| `composite-backlog-template.json` | composite backlog 记录模板 |
| `claude-review-prompt.md` | 交给 Claude 的 Phase 0 review 提示词 |

## 2. 当前结论

Phase 0 暂定结论：

- `linear_artifact`：沿用 V0 artifact blueprint 能跑。
- `decision_tree`：必须显式区分 `top_level_criteria` 与 `criterion_ids`，禁止 dangling reference。
- `weighted_scoring`：必须有 `scoring_rule`，不能只有权重。
- `diff_engine`：必须有 `match_strategy` 与 `equivalence_rules`，否则用药重整会退化成表面 diff。
- `multi_axis_analysis`：必须有 `cross_axis_summary.output_schema` 与 `missing_action_detection`。
- `iterative_loop`：必须显式声明 trigger 的 baseline，不能让 compiler 猜。
- `composite_clinical_workflow`：不进 Phase 1-3；混合场景进入 backlog，满足条件后单独 Phase 8。
- `data_path`：必须显式标注 `availability`，否则 Phase 3a 会把不可解析字段误当可运行字段。

## 3. Phase 0 验收

Phase 0 可结束的最低条件：

1. 6 个 `cases/*.json` 和 1 个 `drafts/*.json` 都能被 `schemas/archetype-config.schema.json` 校验为合法 JSON。
2. 每个案例都有对应 Editor 草图和 Compiler 流程。
3. 每个复杂 archetype 都声明了 `local_extensions.applies_to` 的合法枚举。
4. `decision_tree` 没有 dangling `criterion_ids`。
5. `iterative_loop` 每个 trigger 都有明确 baseline。
6. `composite_backlog` 模板能记录混合场景和 Phase 8 启动证据。
7. `patient-facts-mapping.md` 已明确每个代表案例字段是 `direct / derived / requires_text_scan / missing_structured`。

## 4. 非目标

Phase 0 不做：

- 不生成真实 skill。
- 不接入前端。
- 不接入 LangGraph。
- 不新增数据库表。
- 不承诺 AI Draft 能从扫描流程图自动起草。
- 不承诺医生在线编辑体验已经可用。

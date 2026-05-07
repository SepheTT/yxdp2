# Claude Review Prompt: Skill Builder Phase 0

请对以下 Phase 0 验证包做严苛、独立、工程 + 产品架构双视角 review。

## 待 review 文件

目录：

`tasks/skill-builder-phase0-2026-05-06/`

重点文件：

- `README.md`
- `schema-contract-v0.1.md`
- `schemas/archetype-config.schema.json`
- `cases/*.json`
- `drafts/*.json`
- `patient-facts-mapping.md`
- `editor-sketches.md`
- `expression-builder-sketch.md`
- `compiler-flows.md`
- `runtime-integration.md`
- `fallback-ux.md`
- `archetype-versioning.md`
- `composite-backlog-template.json`

背景文件：

- `tasks/low-code-clinical-skill-builder-v1-plan-2026-05-06.md`
- `tasks/skill-builder-archetype-redesign-discussion-2026-05-06.md`
- `tasks/low-code-clinical-skill-builder-discussion-summary-2026-05-06.md`

## Review 目标

不要评价“要不要做 Skill Builder”，这个方向已经确定。

请重点回答：

1. Phase 0 是否足以防止 archetype schema 定错？
2. 五个复杂案例 JSON 是否能真实表达对应 PPTX 场景？
3. 新增 linear_artifact 案例是否足以支撑 Phase 1？
4. `patient-facts-mapping.md` 是否真实反映了当前 V0 extraction 能力？
5. `decision_tree` 的 `criteria / criterion_ids / evidence_groups` 是否自洽？
6. `weighted_scoring` 是否足以表达条件评分和人工权重？
7. `diff_engine` 是否避免了表面字符串 diff？
8. `multi_axis_analysis` 是否表达了跨轴综合和缺失项识别？
9. `iterative_loop` 是否表达了触发、反馈、状态转移和退出条件？
10. `runtime-integration.md` 是否足以指导 Phase 1 第一周开发？
11. `expression-builder-sketch.md` 是否足以降低 Phase 3a UX 风险？
12. composite schema draft + backlog 治理是否足以避免“PM 心情启动 Phase 8”？

## 输出格式

```text
总体判断
P0
P1
P2
P3
已经做对、不应改回去
Phase 0 是否可以冻结
Phase 1 是否可以启动
```

## 约束

- 不要建议回到 Coze/Dify 式自由节点画布。
- 不要建议 V1 做任意 composite。
- 不要建议 V1 做自动 AHP 推导。
- 不要建议从扫描流程图可靠自动起草。
- 可以挑战 schema、案例、Editor、compiler、versioning、fallback。

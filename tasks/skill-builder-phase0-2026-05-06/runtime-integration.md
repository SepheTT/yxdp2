# Runtime Integration 决策

状态：Phase 0 草案

## 1. 结论

V1 新增一个逻辑 runtime handler：

```text
generate_artifact_from_archetype
```

第一阶段不一定新增物理 LangGraph 节点；可以复用 V0 节点 `generate_artifact_from_blueprint`，在节点内部根据 `builder_version` 分流。

推荐演进：

```text
V0/Phase 1:
  generate_artifact_from_blueprint
    ├─ hardcoded blueprint path
    └─ archetype_v1 linear_artifact path

Phase 3a+:
  generate_artifact_from_archetype
    ├─ decision_tree
    ├─ weighted_scoring
    ├─ diff_engine
    ├─ multi_axis_analysis
    └─ iterative_loop
```

## 2. 与现有 `_select_skill_path` 的关系

当前代码事实：

- `backend/app/graph/workflow.py::_select_skill_path`
- 当 `output_object_types_json == ["review_artifact"]` 且有 selected skill 时，路由到 `generate_artifact_from_blueprint`

V1 保持这个路由不变：

```text
derive_skill_views
→ _select_skill_path
→ artifact
→ generate_artifact_from_blueprint / generate_artifact_from_archetype
→ finalize
```

也就是说，Skill Builder 不新增新的顶层 workflow path；它只是让 artifact path 支持更多 `builder_version / archetype`。

## 3. V0 hardcoded blueprint 边界

V0 hardcoded blueprint 的特征：

```json
{
  "blueprint_id": "inpatient_medication_record",
  "blueprint_version": 1,
  "artifact_kind": "inpatient_medication_record",
  "sections": []
}
```

V1 archetype config 的特征：

```json
{
  "builder_version": "archetype_v1",
  "archetype": "linear_artifact",
  "archetype_version": 1,
  "archetype_config": {}
}
```

分流规则：

| 输入 | handler |
|---|---|
| 有 `builder_version=archetype_v1` | archetype compiler |
| 无 `builder_version`，有 V0 `artifact_blueprint.sections` | V0 blueprint compiler |
| 两者都没有 | blocked artifact，错误码 `artifact_blueprint_missing` |

## 4. load_skill_version 责任

`load_skill_version` 只负责把 skill version 的输出契约放入 state：

- `artifact_blueprint`
- `authoring_bundle_json`
- `output_object_types_json`
- `skill_meta_bundle`

它不负责执行 archetype compiler。

## 5. generate_artifact 节点责任

artifact 节点负责：

1. ensure `case_skill_run_id`
2. 读取 V0 blueprint 或 V1 archetype config
3. 调用对应 compiler
4. 生成 `review_artifact.content_json`
5. 写入 `review_artifact`

失败策略：

- 配置缺失或 validator 失败：写 blocked artifact draft 或让 workflow blocked，具体由 Phase 1 实现决定。
- 不允许 fallback 到普通 findings 路径。

## 6. Phase 1 最小实现建议

Phase 1 只需要：

- 支持 `archetype_v1 + linear_artifact`
- 继续复用 V0 `generate_artifact_from_blueprint`
- 不引入 `decision_tree` runtime
- 不扩 LangGraph 总体拓扑

Phase 3a 再决定是否拆出物理节点 `generate_artifact_from_archetype`。

## 7. `requires_text_scan` 决策

Phase 0 收尾拍板：`requires_text_scan` 不先扩展全局 `extract_patient_facts`，而是在 archetype compiler 内部通过受限 value resolver 实现。

原因：

- 不影响 V0 hardcoded artifact 和现有审查型 skill。
- Phase 3a 可以先验证 decision_tree editor / compiler，不把 extractor schema 升级绑成前置。
- text-scan 字段的命中片段可以直接写入 artifact warnings/evidence，便于医生人工确认。

升级规则：

- 同一字段被两个以上 archetype 复用，或进入两个以上试点 published skill，再提升为 `extract_patient_facts` 的结构化字段。
- 提升后仍保留旧 compiler resolver 作为兼容 fallback，直到对应 archetype_version 下线。

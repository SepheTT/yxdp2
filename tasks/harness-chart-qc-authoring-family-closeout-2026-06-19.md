# Chart-QC Authoring Family Closeout

日期: 2026-06-19
分支: `codex/harness-authoring-platform-7pack`
范围: Checkpoint 6 / Chart-QC authoring family

## 交付

- `docs/skill-authoring/CHART_QC_AUTHORING.md`
- `docs/skill-authoring/CAPABILITIES.md`
- `docs/skill-authoring/DATA_SOURCES.md`
- `docs/skill-authoring/README.md`
- `docs/skill-authoring/ledger.yaml`
- `backend/tests/unit/test_skill_authoring_docs.py`

## 口径

这刀只做 family boundary, 不发布新的 Chart-QC skill, 不跑真实病例, 不碰 PHI。

结论:

- PPI 是 `deep_agent_bundle + tool_runtime_v1` 家族。
- 新 Chart-QC 应优先走 `clinical_method_bundle + clinical_case` 家族。
- `bingli-zhikong-new` 是 historical deep-agent anchor, 可参考 workflow, 但不是新建 Chart-QC 的默认起点。

## Chart-QC 最小构件

- `section_schema`
- `facts_contract`
- `report_template`
- `authoring_meta`
- synthetic fixture / regression manifest

## 验收

新增文档测试锁定:

- Chart-QC capability 不再被列为纯 future-needed。
- 文档必须提到 `clinical_method_bundle`, `section_schema`,
  `facts_contract`, `report_template`。
- 文档必须明确不要从 PPI 的 `search_skill_kb` authoring path 起步。

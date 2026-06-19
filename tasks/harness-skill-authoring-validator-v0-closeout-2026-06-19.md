# Skill Authoring Validator v0 Closeout

日期: 2026-06-19
分支: `codex/harness-authoring-platform-7pack`
范围: Checkpoint 3 / sanity checker + materialize seam field-survival check

## 交付

- `docs/skill-authoring/validator/validate_skill_package.py`
- `backend/tests/unit/test_skill_authoring_validator.py`

## 口径

这是 validator v0 / sanity checker, 不是医学正确性校验器。

它验证:

- `skill.pkg.json` 可读。
- `deep_agent_bundle + tool_runtime_v1` 基本字段存在。
- `tool_runtime_tools` 可被 `normalize_tool_runtime_tools` 接受。
- `references/output_contract.md` 存在。
- `references/required_checks.json` 如果存在, 必须是 `required_checks_v1` 和 `mode: observe`。
- search_skill_kb skill 应写明 token-only evidence 口径。

它不验证:

- 医学正确性。
- 真实 LLM 输出质量。
- 发布到 dev DB。
- 完整 production publish/snapshot。

## Materialize Seam Evidence

新增单测使用真实 `search-kb-evidence-token-demo-v1` bundle 走
`materialize_local_skill_package` seam, 断言 `tool_runtime_tools` 从真实
`skill.pkg.json` 穿到 `create_skill_from_markdown(overrides=...)`。

这覆盖了历史上最容易漂移的导入/materialize 字段穿透面的一部分。它
不是完整 import -> DB -> publish/snapshot round-trip；DB 边界在该单测中
是 mock 的。

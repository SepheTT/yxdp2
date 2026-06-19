# Search KB + Evidence Token Worked Example Closeout

日期: 2026-06-19
分支: `codex/harness-authoring-platform-7pack`
范围: Checkpoint 2 / search_skill_kb + Evidence Token real example

## 交付

- `storage/skill-templates/search-kb-evidence-token-demo-v1/`
- `docs/skill-authoring/SEARCH_KB_EVIDENCE_TOKEN_WALKTHROUGH.md`
- updated `docs/skill-authoring/README.md`
- updated `docs/skill-authoring/CAPABILITIES.md`
- updated `docs/skill-authoring/DATA_SOURCES.md`
- updated `docs/skill-authoring/ledger.yaml`
- `backend/tests/unit/test_search_kb_evidence_token_demo_bundle.py`

## 关键口径

这刀补上了第一刀刻意留下的缺口: 平台推荐证据路径现在有一个最小真实 worked example。

新样例声明:

```json
{
  "tool_runtime_tools": ["search_skill_kb"]
}
```

并要求最终 `/output/result.json` 的 `evidence[]` 只写 `evidence_token_id`。平台 Evidence Token finalizer 负责展开 `quote_text`, `doc_title`, page 和 provenance。

PPI v2 的 bundle-local SQLite path 仍然有效, 但现在它是 frozen/offline bundle-assets 场景的 fallback, 不是新平台-KB skill 的默认路径。

## 验证

新增测试覆盖:

- 示例 manifest 可被 `normalize_tool_runtime_tools` 规范化。
- 示例 prompt/output contract 明确 token-only evidence。
- `_build_tool_runtime_tool_set` 在声明 `search_skill_kb` 且 evidence-token flag 开启时初始化 ledger。
- `search_skill_kb` dispatch payload 带 `evidence_token_id`。
- 示例 token-only fixture 可被 `validate_result_json_evidence_contract_content` 展开为平台来源字段。

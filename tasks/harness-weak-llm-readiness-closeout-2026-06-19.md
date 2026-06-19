# Weak LLM Readiness Closeout

日期: 2026-06-19
分支: `codex/harness-authoring-platform-7pack`
范围: Checkpoint 5 / weak LLM execution stability evaluation

## 交付

- `docs/skill-authoring/WEAK_LLM_EXECUTION.md`
- `docs/skill-authoring/validator/evaluate_weak_llm_readiness.py`
- `backend/tests/unit/test_skill_authoring_weak_llm_readiness.py`
- `docs/skill-authoring/CAPABILITIES.md`
- `docs/skill-authoring/README.md`
- `docs/skill-authoring/ledger.yaml`

## 口径

这刀只做 static readiness, 不调用真实弱模型, 不读 PHI, 不声称临床判断正确。

它检查强模型写出来的 skill 是否给弱模型留下足够稳定的执行脚手架:

- `/output/result.json` 明确。
- `references/output_contract.md` 存在。
- 上传文件 skill 明确 `/input` 路径。
- `search_skill_kb` skill 明确 `evidence_token_id`。
- script-heavy skill 应考虑 required checks。
- 高 `max_steps` 只告警, 不阻断。

## 验收

新增测试覆盖:

- search-kb evidence-token demo static ready。
- PPI v2 static ready, 但提示 high step budget。
- 需要上传文件但没有 `/input` 指引的包会被拒。

## 后续

真实弱模型稳定性仍需要 model-specific runtime smoke / eval。这个静态检查只解决
authoring 层的成功路径, 不替代真实执行评测。

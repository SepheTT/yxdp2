# Harness Skill Authoring Contract Closeout

日期: 2026-06-19
分支: `codex/harness-authoring-platform-7pack`
范围: Checkpoint 1 / authoring docs + capability map

## 交付

- `docs/skill-authoring/README.md`
- `docs/skill-authoring/CAPABILITIES.md`
- `docs/skill-authoring/DATA_SOURCES.md`
- `docs/skill-authoring/PPI_V2_WALKTHROUGH.md`
- `docs/skill-authoring/ledger.yaml`
- `backend/tests/unit/test_skill_authoring_docs.py`

## 关键口径

本刀只改善 strong-LLM authoring map。它不改善弱 LLM 院内执行稳定性, 不提供 validator, 不新增 runtime 能力, 不做真实 PHI, 不做 ECL 退场。

PPI v2 的 bundle-local SQLite path 是今天可执行的 KB 证据默认路径, 但必须带 caveat。它不是平台长期推荐的集中式证据治理路径。

平台证据治理方向是 `search_skill_kb + Evidence Token`, 但当前缺真实 worked example。这个缺口进入下一 checkpoint。

## 防腐测试

新增测试锁定:

- `ledger.yaml` 可解析且 id 唯一。
- CAPABILITIES 的 `status` 和 `recommendation` 只能使用声明枚举。
- CAPABILITIES 的每个 anchor 使用文件 + symbol, 不使用裸行号。
- 每个 anchor 文件存在, symbol 能 grep 到。
- 文档声明的 host tools 不超过 `SUPPORTED_TOOL_RUNTIME_HOST_TOOLS`。

## 下一步

Checkpoint 2 应补一个真实 `search_skill_kb + Evidence Token` worked example。没有这个样例之前, 不应写完整 authoring validator。

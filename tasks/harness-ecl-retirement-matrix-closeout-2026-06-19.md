# ECL Retirement Matrix Closeout

日期: 2026-06-19
分支: `codex/harness-authoring-platform-7pack`
范围: Checkpoint 7 / ECL retirement matrix

## 交付

- `docs/skill-authoring/ECL_RETIREMENT_MATRIX.md`
- `docs/skill-authoring/CAPABILITIES.md`
- `docs/skill-authoring/README.md`
- `docs/skill-authoring/ledger.yaml`
- `backend/tests/unit/test_skill_authoring_docs.py`

## 结论

不批准全局退掉 ECL。

可以逐项退:

- `search_skill_kb + Evidence Token` 的 tokenized `/output/result.json`
  路径上, quote/ref/source 字段伪造风险已经由平台 token finalizer 结构性覆盖。

不能直接退:

- finding 完全无 evidence。
- 真实 quote 是否语义支撑 conclusion。
- 阴性/缺失推断。
- case facts as evidence。
- 非 token evidence source。
- Chart-QC checklist coverage。

## 验收

新增机器可读 matrix 和测试锁定:

- `global_decision == keep_ecl_available`。
- quote/ref forgery 只在 tokenized result.json path 下可退。
- required-check 是 observe-only, 不是 blocker。
- semantic support 和 finding-without-evidence 明确仍不被 harness 覆盖。

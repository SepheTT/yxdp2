# Document Chat Retrieval Facet Gate Cycle 2

**Date:** 2026-07-12
**Status:** implementation cycle following cycle-1 not-go review
**Parent evidence:** cycle-1 commit `5d5bd2f0`, strict `29/30`, `go_qualified=false`

## Objective

Close the single documented raw-channel formula gap without changing cycle-1 weights, floors, windows, role priors, penalties, approved retrieval, header masking, or safety gates.

## Frozen rule

Define the raw action-facet set before measurement:

```text
剂量, 方案, 调整, 加量, 速度, 监测, 治疗, 用药, 使用, 路径, 时机,
评估, 选择, 避免, 减少, 增加, 处理, 说明, 关注, 检查
```

A raw candidate may be admitted only when its matched clinical anchors contain at least one topic/entity facet: a matched anchor whose primary term is not in the action-facet set and not in the existing low-value context set.

The same topic/entity requirement is mandatory for `locator_quality=direct`.

Cycle-1 case 25 becomes a visible regression case, not a holdout.

## New discipline holdout

Freeze eight new source-safe cases before implementation measurement:

- three cross-topic negatives sharing action words;
- three in-document positive gaps with explicit topic facets;
- one approved paraphrase;
- one additional cross-topic negative.

This is a discipline-based holdout, not blind evaluation. Once measured, no facet-set, analyzer, floor, weighting, or ranking changes are allowed in this cycle.

## Non-goals

- no approved-channel changes;
- no threshold or score changes;
- no new tokenizer, model, embedding, or vector index;
- no persistent artifact mutation;
- no DB mutation;
- no remediation or UI work.

## Go gates

1. Original 30 cases: `30/30` strict, negatives `6/6`.
2. New cycle-2 holdout: `8/8` strict.
3. Original eighteen gap cases remain gap with first direct locator.
4. Approved cases remain `6/6` with mandatory item IDs.
5. Persistent artifact and DB fingerprints remain unchanged.
6. Existing backend and frontend regression suites remain green.

Any miss produces `not_go_qualified`; do not tune after holdout.

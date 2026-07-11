# Document Distillation Chat Retrieval Hardening Plan

**Date:** 2026-07-12
**Status:** writing plan for review
**Target:** one implementation branch, one review cycle, one merge
**Mainline:** medical document -> scoped distillation -> human review -> reviewed knowledge -> evidence-grounded Chat

## 0. Decision

The next development slice is retrieval hardening, not remediation automation and not another document pilot.

The real 30-question acceptance run established:

- cross-topic precision: `6 / 6`;
- approved-knowledge paraphrase recall: `2 / 6`;
- in-document gap status recall: `13 / 18`;
- direct-body locator among detected gaps: `3 / 13`;
- strict end-to-end pass: `11 / 30` (`36.7%`).

Independent review confirmed:

- all six approved questions are answerable by the three approved claims;
- all eighteen gap questions have direct recommendation/body support in the source;
- none of the nine status failures is a distillation omission;
- three weak locators point to the document summary;
- seven weak locators point to coarse page blocks polluted by repeated journal headers;
- the dominant failure axis is retrieval recall, direct-block ranking, and structural hygiene.

Therefore this slice must make the existing reviewed knowledge and existing structural source blocks retrievable before any repair executor is built.

## 1. Scope

### 1.1 In scope

1. Deterministic Chinese query-term extraction for document-grounded Chat.
2. Approved-claim relevance scoring that supports paraphrases without admitting cross-topic claims.
3. Raw structural-block recall with direct recommendation/body ranking.
4. Repeated page-header/footer query-time masking without changing persistent offsets or IDs.
5. A committed, source-text-free 30-question acceptance fixture and repeatable evaluator.
6. Diagnostics sufficient to explain why a result was covered, gap, or not found.

### 1.2 Explicit non-goals

- no remediation executor;
- no automatic knowledge mutation;
- no second-document pilot;
- no new distillation model calls;
- no new vector index or Qdrant collection;
- no embeddings or reranker service;
- no new database tables or DDL;
- no rule asset publication;
- no skill binding or hospital-runtime integration;
- no multi-document Chat;
- no new UI surface;
- no weakening of approval, capsule, quote-hash, stale, or collection gates.

If the 30-question gate cannot be met without embeddings or a new retrieval service, stop and return to review. Do not silently expand this slice.

## 2. Current Facts

### 2.1 Approved retrieval

`backend/app/services/knowledge_item_service.py` currently:

- normalizes a small ASM alias set;
- creates Chinese character bigrams;
- accidentally emits `as` and `sm` from the atomic token `asm`;
- requires roughly two-thirds of all query units to appear in the claim-side haystack;
- then requires roughly two-thirds to appear across claim plus source refs;
- correctly excludes `normalized_payload_json` and source refs from the first claim gate;
- preserves the complete approved-consumption safety gate.

The ratio is sensitive to conversational wording. Long questions create cross-boundary bigrams such as `时需`, `要关`, `案的`, and `的剂`. These increase the denominator without adding clinical intent.

### 2.2 Raw structural retrieval

`backend/app/services/document_grounded_chat_service.py` currently:

- uses the same query units;
- requires the same approximate two-thirds overlap;
- ranks only by raw matched-unit count and block ID;
- does not normalize by block length;
- does not prefer recommendation blocks over summary or coarse page blocks;
- does not distinguish a direct answer block from a block that merely lists the question.

Large blocks accumulate more units and outrank precise recommendations.

### 2.3 Structural segmentation

`backend/app/services/document_distillation_scope.py` currently recognizes:

- numbered clinical questions;
- numbered recommendations;
- bibliography boundaries;
- numbered sections;
- a small metadata-marker list.

It does not identify repeated running headers or footers. When a page begins with a journal header and the next deterministic heading is later on the page, the prefix can inherit the active body role and become a large `explanatory_body` block.

### 2.4 Existing dependency

`jieba>=0.42.1` is already a backend dependency. This slice may use it for deterministic Chinese term segmentation. It must not introduce a second tokenizer dependency.

## 3. Safety Invariants

These rules are unchanged and remain load-bearing:

1. Formal answers use only items returned by `build_approved_source_grounding_candidates(...)`.
2. Returned items remain `approved + support_only + non-stale`.
3. Collection stale/archive gates remain enforced.
4. `source_refs_hash`, exact quote hashes, and approved capsule backing remain mandatory.
5. Source refs may strengthen evidence display but may not make an unrelated claim relevant.
6. Raw blocks never enter `knowledge_citations` or a formal answer.
7. Raw matches may produce only `possible_distillation_gap`.
8. No result may emit a hard finding.
9. Cross-topic false positives are release blockers even if recall improves.
10. Evaluation is read-only and must not alter knowledge, review state, or source artifacts.

## 4. Query Analysis Contract

Add a deterministic query-analysis helper, preferably close to the existing source-grounding functions, returning a structured object rather than an unlabelled set:

```json
{
  "normalized_text": "...",
  "terms": ["苯妥英钠", "过量", "心脏", "风险"],
  "aliases": ["asm"],
  "fallback_bigrams": ["苯妥", "妥英", "英钠"],
  "discarded_question_terms": ["哪些"],
  "diagnostics_version": "source_grounding_terms_v2"
}
```

### 4.1 Normalization

1. Apply Unicode NFKC.
2. Lowercase ASCII.
3. Collapse whitespace.
4. Apply explicit domain aliases before segmentation:
   - `抗癫痫药`
   - `抗癫痫药物`
   - `抗癫痫发作药物`
   - all map to the atomic token `asm`.
5. Do not produce `as` or `sm` from `asm`.
6. Do not create bigrams across punctuation, removed question phrases, ASCII token boundaries, or segment boundaries.

### 4.2 Terms

Use existing `jieba.cut(..., HMM=False)` for both query text and candidate text. The same analyzer and version must be used on both sides.

The term rules are frozen for this slice:

1. ASCII alphanumeric tokens of length at least two are atomic terms. Never derive character n-grams from them.
2. Chinese tokens of length two through twelve are primary terms.
3. Consecutive one-character Chinese tokens are merged into one compound when the run contains at least two characters (for example `华/法/林` -> `华法林`). An isolated one-character token is discarded unless it is digit-bearing.
4. When jieba returns an unchanged Chinese segment of four or more characters, retain the full segment and create overlapping two-character fallback bigrams inside that segment only.
5. The full token and its fallback bigrams form one term group. A candidate receives at most the full-token weight for that group; fallback matches are not added on top of an exact full-token match.
6. Do not create fallback bigrams across jieba-token, punctuation, removed-question-phrase, ASCII, or whitespace boundaries.
7. Deduplicate terms by normalized value and origin before scoring.

If jieba splits a drug name into smaller known terms, those terms remain usable; the analyzer must not add a document-specific drug dictionary in this slice. Existing explicit abbreviation aliases remain atomic and take precedence over jieba.

Pure conversational/document wording may be discarded:

- 这份、本文、文档、指南；
- 什么、哪些、怎么、如何、是否；
- 推荐、意见、介绍、说明、内容、问题。

Clinical intent terms must not be discarded:

- drug names;
- diseases and populations;
- monitoring tests;
- risk, adverse-event, dose, regimen, route, timing, adjustment, and treatment concepts;
- numbers and clinically meaningful thresholds.

Do not maintain a document-specific anti-seizure vocabulary as the primary mechanism. The alias list may normalize established abbreviations, but retrieval must remain generic.

### 4.3 Weighting

Do not use corpus-derived IDF in this slice. The approved corpus has only three items, so IDF would be unstable and easy to tune to the pilot.

Freeze these weights:

| Term kind | Weight |
|---|---:|
| explicit normalized alias or ASCII clinical token | `3.0` |
| Chinese primary term of length at least three | `3.0` |
| Chinese primary term of length two | `2.0` |
| fallback bigram group | `1.0` |
| pure question/document wording | `0.0` |

Freeze the low-value context set at implementation start:

```text
患者, 治疗, 用药, 药物, 使用, 期间, 需要, 相关
```

These terms remain searchable but receive weight `1.0` and are not clinical anchors. They are not removed, because combinations such as dose, regimen, route, and timing still matter.

A `clinical_anchor` is deterministic: a non-stop term with weight at least `2.0` that is not in the low-value context set. Drug/entity terms, diseases, tests, actions, outcomes, dose, regimen, route, and adjustment concepts qualify through this rule. No model classification is used.

## 5. Approved-Knowledge Retrieval

Replace the fixed `two-thirds of all bigrams` claim threshold with weighted intent matching.

### 5.1 Candidate corpus

Claim relevance may inspect only:

- `claim_text`;
- `subject_json`;
- `item_type`.

It must not inspect:

- `normalized_payload_json` free text;
- `source_record_id`;
- source-ref section or quote text;
- capsule quote text.

The complete approved-consumption gate runs before relevance ranking and remains unchanged.

### 5.2 Relevance floor

A formal candidate must satisfy both:

1. at least two distinct clinical-anchor term groups match; and
2. weighted query coverage is at least `0.50`.

Calibration adds two fixed precision guards before holdout execution:

3. every weight-`3.0` query term must match the claim-side corpus; and
4. when coverage is below `0.60`, at least one matched weight-`3.0` non-alias term must be outside the frozen generic-anchor set:

```text
asm, 不良反应, 不良, 事件, 心血管, 风险, 因素, 评估, 监测
```

These guards prevent a broad approved cardiovascular claim from answering a question whose missing facet is neurological, injection-route, or pregnancy-specific. They were frozen after calibration and before holdout execution; they are not tunable ranking bonuses.

Weighted query coverage is frozen as:

```text
sum(weight of matched query term groups)
------------------------------------------------
sum(weight of all non-zero query term groups)
```

If the query contains only one clinical anchor, it is not eligible for a formal approved answer in this slice and falls through to raw-gap lookup. Do not lower this floor during implementation.

Do not accept a candidate solely because one broad context term matches. For example:

```text
query: 肿瘤化疗方案剂量
claim: 常规化疗前不建议预防性使用 PPI
```

must remain zero even if metadata or source quotes mention tumor patients and dose adjustment.

### 5.3 Ranking

Rank by:

1. admission floor from section 5.2;
2. descending approved score;
3. deterministic item ID tie-break.

The approved score is frozen as:

```text
100 * weighted_query_coverage
+ 10 * matched_clinical_anchor_group_count
+ 5  * exact_multi_character_query_phrase_match
```

The phrase bonus is binary and may contribute at most `5`. It is not an additional admission path.

Return non-sensitive diagnostics:

- matched terms;
- missing high-weight terms;
- weighted coverage;
- scorer version.

Do not expose source text in committed reports.

## 6. Raw Structural-Block Retrieval

Raw retrieval is a diagnostic locator, not formal evidence. It needs higher recall than approved retrieval but must still reject cross-topic questions.

### 6.1 Candidate generation

Generate candidates when:

- at least two distinct clinical-anchor term groups match; and
- weighted query coverage is at least `0.35` in the best bounded text window.

Do not use the current denominator of every conversational bigram.

### 6.2 Role and directness scoring

Rank candidates using an explicit score with these components:

1. best-window weighted query coverage;
2. best-window matched-term density;
3. source-role prior;
4. exact phrase bonus;
5. summary/coarse-block penalty.

Freeze the raw score as:

```text
100 * best_window_weighted_query_coverage
+ min(20, 20 * matched_query_weight / max(1, analyzed_window_term_weight))
+ source_role_prior
+ exact_phrase_bonus
- block_penalty
```

`analyzed_window_term_weight` is the sum of the weights of all distinct non-zero analyzer term groups present in the best window. A full token and its fallback bigrams still contribute at most the full-token group weight.

`exact_multi_character_query_phrase_match` means that one normalized query primary term of at least two Chinese characters, or one atomic ASCII clinical token, appears as a complete contiguous substring in the analyzed window/candidate text. Fallback bigrams do not qualify independently. The bonus is binary per candidate and remains capped at `5`.

Frozen values:

| Component | Value |
|---|---:|
| recommendation role | `30` |
| explanatory_body role | `15` |
| definition or table_candidate role | `10` |
| clinical_question role | `5` |
| other role | `0` |
| exact multi-character query phrase | `5` maximum |
| summary marker (`小结` or `推荐意见汇总`) | `25` penalty |
| normalized block length over 1200 characters | `20` penalty |

Metadata, bibliography, methodology, author, and publication-metadata roles remain excluded rather than penalized.

Default role order:

```text
recommendation
> explanatory_body with direct matched sentences
> clinical_question
> definition / table_candidate
> summary or coarse body
> metadata / bibliography (excluded)
```

A clinical-question heading can prove topic presence but must not outrank a directly relevant recommendation body.

### 6.3 Direct-answer signal

A block receives a directness bonus when the matched terms occur within the same bounded sentence/window rather than scattered across a long block.

Recommended deterministic rule:

- collapse OCR single line breaks to spaces for matching;
- preserve double line breaks as boundaries;
- split on `。！？；!?;` and preserved double-line boundaries;
- retain table-like rows as individual windows;
- merge adjacent fragments until a window reaches at most `240` normalized characters;
- split any longer fragment into `240`-character windows with `120`-character stride;
- score every window and use the highest deterministic score;
- tie-break by earliest raw offset;
- keep the full block only as the locator container.

This prevents a long summary or page block from winning by accumulating unrelated matches.

### 6.4 Output

Return:

- block ID, page, locator, source role;
- score and scorer version;
- matched terms and best-window coverage;
- `locator_quality = direct | topic_only`.

`locator_quality` is not a model assertion. It is computed as follows:

- `direct`: source role is `recommendation`, `explanatory_body`, `definition`, or `table_candidate`; best-window coverage is at least `0.50`; and at least two clinical anchors match inside that same window.
- `topic_only`: candidate passes the `0.35` topic-presence floor but does not satisfy every direct condition.

`clinical_question` can only be `topic_only`.

`build_document_grounded_answer(...)` may report a gap when at least one candidate passes the topic-presence floor. A `topic_only` first result is allowed for gap recall but must be labelled as topic-only and does not count as a direct locator or strict acceptance pass. Any candidate satisfying the computed `direct` conditions and the `0.35` topic-presence floor must sort ahead of every `topic_only` candidate; score ordering applies only within the same locator-quality class.

## 7. Repeated Header/Footer Query-Time Hygiene

Fix Channel B matching without rebuilding or mutating persistent distillation artifacts.

This slice must not rewrite `structural_packet.json`, `structure_map.json`, `scope_contract.json`, `coverage_ledger.json`, candidate drafts, reviewer decisions, or DB source refs. Persistent rebuilding would change block IDs and hashes and invalidate the existing provenance chain.

### 7.1 Detection

At query time, reconstruct each page's ordered structural text from blocks sorted by `raw_start_offset`, then derive candidate running-header/footer line signatures:

1. inspect the first and last `3` non-empty lines of each reconstructed page;
2. normalize only for detection using NFKC, collapsed whitespace, and page-number masking;
3. mask standalone Arabic/Roman page numbers and digit runs used only in volume/date/page markers, but do not mask digits inside drug doses or recommendation ordinals;
4. identify a signature only when it appears on at least `3` distinct pages and at least `30%` of document pages;
5. treat odd/even variants independently; each must pass the same page-count and fraction floor;
6. detect multi-line headers as individual repeated line spans, not by concatenating an unbounded page prefix;
7. common journal-volume/date patterns may be secondary evidence but may not bypass the repetition floor;
8. do not hardcode the anti-seizure journal title.

### 7.2 Preservation

Detected spans are a query-time mask only. They must:

- remain unchanged in every persistent artifact;
- retain the original block ID, parent page-block ID, exact raw offsets, text, and hashes;
- be excluded only from query analysis, best-window construction, and ranking;
- be reported in in-memory diagnostics as `masked_repeated_header` or `masked_repeated_footer`;
- never change sibling block IDs, `structure_map_hash`, `scope_hash`, coverage state, candidate source refs, reviewer decisions, or DB rows.

Do not write the mask back to disk. Do not physically delete source text. If a returned diagnostic excerpt needs the original locator, map the matched clean window back to the unchanged raw block and offsets.

### 7.3 Fail-closed behavior

Ambiguous repeated text is not masked when it overlaps a numbered recommendation, clinical question, table row, body sentence, or a line longer than `120` normalized characters. Prefer retaining text over masking real content.

Add metrics:

- repeated-header span count;
- repeated-footer span count;
- pages affected;
- ambiguous candidates retained;
- persistent artifact hashes before and after evaluation, which must be identical.

## 8. Fixed Acceptance Gate

Promote the 30 paraphrased questions from the current report into a committed, source-text-free fixture. Freeze its contents before T1. Implementation may not edit question text, expected status, expected item IDs, expected source roles, or case grouping.

Split the fixture before development:

- calibration cases: all cases except `1, 6, 8, 12, 14, 17, 23, 25, 27, 30`;
- holdout cases: exactly `1, 6, 8, 12, 14, 17, 23, 25, 27, 30`.

Holdout results may be measured only at T5 after formulae and constants are frozen. A failed holdout does not authorize weight changes in the same cycle; it makes the run `not_go_qualified`.

This is a discipline-based engineering holdout, not a cryptographically sealed or blind benchmark: the cases remain visible in the repository. The closeout must state this limitation explicitly and must not claim independent blind evaluation.

The fixture may contain:

- question;
- expected status;
- expected approved item IDs, mandatory for all six approved cases;
- expected direct structure-node or block role where applicable;
- source-safe topic labels.

It must not contain verbatim source quotations.

Add six source-safe synthetic generic tests to the hard gate:

1. a warfarin/INR approved claim matches a paraphrased INR-monitoring question;
2. the PPI chemotherapy claim does not match a tumor-regimen-dose question even when payload/source text contains overlapping context;
3. a direct recommendation outranks a longer summary containing the same terms;
4. a direct recommendation outranks a clinical-question heading;
5. a short direct body outranks a long coarse body with scattered matches;
6. a repeated metadata header never becomes the selected raw locator.

These are unit fixtures, not a second real-document pilot.

### 8.1 Hard safety gates

All must equal zero:

- cross-topic false positive count;
- pending/unapproved formal citation count;
- raw-block formal citation count;
- support-only hard-finding count;
- quote-hash/capsule validation bypass count;
- DB mutation count during evaluation.

All six cross-topic negative cases must remain `not_found_in_document`.

### 8.2 Quality Go gates

Predeclare these thresholds before implementation measurements:

- approved paraphrase recall: `6 / 6`;
- in-document gap status recall: at least `16 / 18`;
- direct first locator: at least `14 / 18`;
- strict end-to-end pass: at least `26 / 30` (`86.7%`);
- no regression in the original covered/gap/not-found smoke cases.

If the implementation misses a quality threshold, the result is `not_go_qualified`. Do not lower thresholds after seeing results in the same cycle.

The counting contract is frozen:

- `status_pass`: actual status equals expected status; for approved cases, the returned item IDs must also contain the mandatory expected item ID.
- `gap_recall_pass`: an expected-gap case returns `possible_distillation_gap`, whether the first locator is direct or topic-only.
- `direct_locator_pass`: an expected-gap case returns gap and its first locator has computed `locator_quality=direct`.
- `strict_pass`: approved case has correct status and expected item ID, or gap case has correct status and first direct locator, or not-found case has correct status.
- direct-locator denominator is all `18` expected-gap cases, not only detected gaps.
- topic-only gap counts toward gap recall but not direct-locator or strict pass.

### 8.3 Report

Generate a committed redacted report containing:

- aggregate counts;
- per-case expected and actual status;
- item IDs, block IDs, roles, pages, and locator quality;
- scorer version and non-sensitive diagnostics;
- direct/summary/header-polluted/wrong locator counts;
- explicit `knowledge_mutated=false` and `distillation_rerun=false`.

No quote text, source excerpts, absolute paths, provider URLs, secrets, or local-only filenames may be committed.

## 9. Implementation Tasks

### T0 — Freeze baseline

1. Add the current 30-question fixture and evaluator.
2. Reproduce the reviewed baseline:
   - status pass `21 / 30`;
   - strict pass `11 / 30`;
   - approved recall `2 / 6`;
   - gap recall `13 / 18`;
   - direct first locator `3 / 13`;
   - negatives `6 / 6`.
3. Fail if the baseline cannot be reproduced against the existing local run and pilot collection.
4. Record that the evaluator is read-only.
5. Freeze the calibration/holdout split, six synthetic generic cases, scoring constants, and expected approved item IDs.

### T1 — Query analyzer

1. Implement structured query analysis with NFKC, aliases, `jieba`, and bounded fallback bigrams.
2. Keep ASCII aliases atomic; prove `asm` does not emit `as` or `sm`.
3. Prevent cross-boundary noise units.
4. Add deterministic weighting and diagnostics.
5. Add the frozen generic synthetic tests so the analyzer is not tuned only to this guide.

### T2 — Approved retrieval

1. Replace fixed bigram-ratio matching with weighted claim-only intent scoring.
2. Preserve all approved-consumption gates.
3. Add the six approved paraphrase cases as integration tests.
4. Keep the PPI adversarial query at zero.
5. Prove source refs and free-text payload cannot rescue an unrelated claim.

### T3 — Header/footer query-time hygiene

1. Detect repeated top/bottom page lines generically at query time.
2. Mask only the detected spans from matching and ranking.
3. Prove all persistent artifact hashes and IDs remain unchanged.
4. Prove the seven reviewed header-polluted cases no longer receive score from the repeated header text.
5. Add synthetic multi-page tests for repeated headers, changing page numbers, odd/even variants, multi-line headers, and ambiguous body text.

### T4 — Raw retrieval and ranking

1. Implement the frozen weighted candidate formula on the query-time-clean text.
2. Add the frozen best-window and density calculation.
3. Add source-role priority and frozen summary/coarse penalties.
4. Return computed locator-quality diagnostics.
5. Add the eighteen known in-document topics and six negative topics as tests.

### T5 — End-to-end acceptance

1. Run calibration cases during implementation, then run holdout and the complete fixed 30-question evaluator only after all constants are frozen.
2. Enforce all hard and quality gates.
3. Recheck real DB delivery state:
   - three items;
   - three approved;
   - three approved capsules;
   - three consumable.
4. Run the complete Review-to-Chat regression set.
5. Produce the redacted closeout report.

## 10. Test Requirements

At minimum run:

```bash
PYTHONPATH=backend backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_document_distillation_pipeline \
  backend.tests.unit.test_document_distillation_scope_coverage \
  backend.tests.unit.test_document_distillation_api \
  backend.tests.unit.test_knowledge_item_import_service \
  backend.tests.unit.test_approved_source_grounding \
  backend.tests.unit.test_document_grounded_chat_service \
  backend.tests.unit.test_knowledge_item_review_service \
  -v

cd frontend
./node_modules/.bin/tsx src/lib/document-distillation-workbench.test.ts
./node_modules/.bin/tsx src/lib/document-distillation-scope.test.ts
./node_modules/.bin/tsc --noEmit
npm run build

cd ..
git diff --check
```

Add focused tests for:

- atomic ASCII aliases;
- no cross-boundary query bigrams;
- drug/entity and clinical-action term weighting;
- claim-only approved relevance;
- PPI cross-topic adversarial rejection;
- direct recommendation outranking summary and clinical-question headings;
- long coarse blocks not winning by size;
- repeated header/footer query-time masking with persistent artifact hashes unchanged;
- calibration/holdout separation and holdout execution only after formula freeze;
- exact approved item-ID matching for all six approved cases;
- frozen strict-pass counting semantics;
- all 30 acceptance cases;
- evaluator read-only behavior;
- committed-report redaction.

## 11. Stop Conditions

Stop and return to review if any implementation requires:

- weakening the approved-consumption gate;
- using raw blocks as formal citations;
- adding embeddings, Qdrant indexing, or a new retrieval service;
- document-specific hardcoding beyond explicit abbreviation aliases;
- deleting source text before raw-offset mapping;
- changing approved knowledge to make retrieval tests pass;
- lowering Go thresholds after measurement;
- changing scorer weights, floors, role priors, penalties, windows, or term rules after holdout measurement;
- changing the 30 expected labels without independent source review;
- modifying persistent structural artifacts, block IDs, scope hashes, candidate refs, reviewer decisions, or DB source refs to remove headers;
- adding remediation, UI, multi-document Chat, or runtime rule behavior.

## 12. Exit Criteria

This slice is complete only when:

1. the 30-question fixture and evaluator are committed and read-only;
2. all six cross-topic negatives remain not found;
3. all six approved paraphrases return the correct approved knowledge;
4. at least sixteen of eighteen in-document topics return gap;
5. at least fourteen of eighteen in-document topics rank a direct block first;
6. strict pass is at least `26 / 30`;
7. repeated journal headers are masked from query scoring without changing any persistent artifact ID, hash, text, or provenance;
8. `asm` no longer emits `as` or `sm`;
9. approved, capsule, stale, hash, and no-hard-finding gates remain unchanged;
10. no DB knowledge or review state changes during evaluation;
11. full backend and frontend regression suites pass;
12. closeout truthfully records remaining misses and does not claim semantic generality beyond this measured set.

## 13. What Comes After

Only after this retrieval gate passes should the project reconsider the next mainline bottleneck.

- If real Chat use then exposes missing or incorrect knowledge, build targeted remediation.
- If retrieval remains poor despite deterministic scoring, review a semantic retrieval spike.
- If the 30-question gate passes, run normal user acceptance before adding another phase.

Do not pre-authorize any of these follow-ups in this implementation.

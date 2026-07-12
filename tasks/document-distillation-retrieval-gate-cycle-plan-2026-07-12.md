# Document Distillation Retrieval Gate Cycle Plan

Status: draft for adversarial review  
Baseline: `origin/main@b88c5125`  
Scope: one retrieval-only cycle before a constrained Phase B  
Primary source: existing non-PPI anti-seizure guideline run  

## 0. Decision and purpose

Phase A is officially closed with an honest mixed result:

- `repair_loop_ready=true`;
- `retrieval_context_ready=false` (`5/6` frozen holdout);
- `native_table_evidence_ready=false` (the real non-PPI document had no eligible representative multi-row table);
- `single_document_internal_beta_ready=false`.

The uncommitted `codex/document-distillation-phase-a-closeout` experiment is not a release candidate. It changed retrieval facets after measurement, iterated over multiple viewed holdouts, weakened thresholds, corrected a label after seeing output, and added a table-boundary fallback outside the approved `find_tables()` mechanism. It must not be committed, merged, or used as evidence that Phase A passed. It may remain locally as failure-analysis evidence.

This cycle addresses exactly one remaining prerequisite for useful document consumption: reliable document-grounded retrieval on the existing non-PPI run. It does not attempt to turn Phase A all-green.

If this cycle passes its newly frozen holdout, Phase B may begin in a constrained scope that excludes native-table-derived knowledge. Native table evidence remains `deferred/not_proven` and becomes an independent adapter spike when a suitable non-PPI PDF with a real clinical multi-row table is available.

## 1. Why this is the next mainline step

The mainline is:

```text
document -> distillation -> reviewed knowledge -> grounded retrieval/chat/skills
```

The repair loop already works. Phase B's document/version lifecycle is useful only if reviewed knowledge can be retrieved without cross-disease or cross-context false positives. Retrieval is therefore the only current blocker worth resolving before Phase B. Table parsing is not on the critical path because the current non-PPI source has no representative table and Phase B can explicitly exclude table-derived items.

## 2. Non-goals

This cycle does not:

- modify PDF/OCR or table extraction;
- add `_three_line_table_candidates` or any inferred table-boundary fallback;
- use the PPI PDF to claim non-PPI generality;
- change repair revisions, staging, review, DB schema, rule assets, skill binding, or runtime hard findings;
- add LlamaIndex, LlamaParse, LiteParse, GraphRAG, another vector DB, or a model-based query router;
- build Phase B document/version APIs or UI;
- bulk ingest documents;
- repeatedly create holdouts until one passes;
- claim clinical validation or broad retrieval generality.

## 3. Evidence classes

### 3.1 Development and regression evidence

All previously viewed questions are development/regression evidence and can never again be called holdout:

- the original 30-question acceptance fixture;
- cycle-2 cases `101-108`;
- Phase A cases `201-206`, including the failed approved-answer paraphrase;
- case `25` and case `101`;
- every question or expected label created in the rejected Phase A final-closeout worktree;
- any question used while choosing aliases, facet classes, thresholds, weights, or ranking behavior.

The implementation may inspect and optimize against this complete development set. The final regression suite must preserve all previously correct behavior and close the Phase A `5/6` failure.

### 3.2 New holdout evidence

There is exactly one new holdout fixture for this cycle. It must be source-safe and independently authored from the document's already known scope without copying copyrighted source passages. The plaintext fixture and labels are held outside the implementation repository/worktree by a holdout custodian until Checkpoint C.

Before retrieval code changes begin:

1. create the fixture and expected outcomes in a custodian-controlled local-only directory that the implementation agent cannot read;
2. include mandatory approved item IDs for covered questions and allowed locator roles for gap questions;
3. contain at least `24` independently adjudicated cases: at least `6` covered, `8` gap, and `10` negative cases;
4. include at least four paraphrases using clinically valid synonyms or constructions absent from every development/regression question;
5. include at least six paired-contrast negatives: each negative shares the same action and clinical target with a covered/gap positive but changes only a hard disease, population, drug/class, procedure, or treatment-context group;
6. include at least two short and two multi-constraint questions in each applicable status class so the fixture is not a single wording template;
7. require two independent pre-seal reviewers to agree on every expected status, mandatory item ID, and locator requirement; disputed cases are removed or resolved before sealing, never after measurement;
8. require the author and reviewers to attest that they did not mirror development-set wording and did not consult retrieval outputs while authoring or adjudicating;
9. predeclare exact Go thresholds;
10. compute a SHA-256 commitment over the canonical plaintext fixture and labels;
11. commit only the hash commitment, aggregate class counts, thresholds, authorship attestations, and schema metadata to the implementation branch; do not commit or copy plaintext questions/labels;
12. store the sealed plaintext fixture outside every implementation worktree until Checkpoint C.

The holdout author, both pre-seal reviewers, and the custodian must not be the agent/session that implements the retrieval formula. The custodian must not disclose the plaintext fixture to the implementation agent before Checkpoint B. The implementation agent must not read the plaintext fixture, expected labels, mandatory IDs, or locator requirements before Checkpoint B is committed. It may see only the commitment hash, schema version, aggregate class counts, and frozen thresholds. The evaluator/custodian reveals the plaintext fixture only after formula freeze and verifies that its canonical hash matches the committed commitment before running it.

This is a hash-committed, independently authored engineering holdout with process-enforced secrecy from the implementation agent. It is not a cryptographically isolated clinical benchmark because the custodian and host owner can technically access the local file; the closeout must state this limitation explicitly.

No second replacement holdout is allowed in this cycle. A wrong expected label alleged after measurement must be adjudicated by a third independent reviewer who did not author, pre-review, implement, or evaluate the cycle and who receives the source/label question without the model result. If that reviewer confirms the label is wrong, this cycle is invalid and requires a separately reviewed future cycle; it does not authorize editing the fixture and rerunning this cycle. If the reviewer confirms the original label, the measured miss stands as No-Go. Two post-measurement invalidations across retrieval cycles are themselves a benchmark-process No-Go and require redesigning the evaluation process before another cycle. Pre-seal dual adjudication remains the primary mechanism for preventing one arguable label from becoming a post-measurement excuse.

## 4. Retrieval contract to implement

### 4.1 Preserve the safety boundary

Do not weaken these existing invariants:

- formal answers use only approved, support-only, non-stale, evidence-complete knowledge;
- raw structural blocks can produce only `possible_distillation_gap`;
- raw text never becomes a formal citation or hard finding;
- approved retrieval does not use source quote text or free-form payload text to rescue an irrelevant claim;
- document-absent context returns `not_found_in_document`;
- persistent structural artifacts and DB rows remain unchanged by evaluation.

### 4.2 Fix the known failure class, not one sentence

The current raw gate uses `required_context_coverage >= 0.60`, but the context groups are derived from generic non-action anchors without a sufficiently explicit clinical-facet contract. The rejected closeout proved that ad hoc additions to `RAW_ACTION_FACETS` are not an acceptable solution.

Implement a deterministic query-context representation with explicit general-purpose groups:

- disease/condition;
- population;
- drug or drug class;
- procedure/intervention;
- treatment context;
- clinical target/outcome/adverse effect;
- action/operation;
- low-value wording.

Rules:

1. Alias alternatives within one group use OR semantics and count once.
2. Distinct hard-context groups use AND semantics.
3. Disease, population, drug/class, procedure, and treatment-context groups are hard when the query contains them.
4. Target/outcome groups contribute to relevance but cannot substitute for a missing hard-context group.
5. Action groups never satisfy the required topic/entity gate by themselves.
6. A hard group absent from the selected document returns `not_found_in_document` without selecting a raw candidate.
7. A hard group present in the document but absent from a candidate rejects that candidate while allowing other candidates to compete.
8. `required_context_coverage` is computed from matched normalized groups, not raw token counts, and is emitted in diagnostics.
9. The implementation must remain document-agnostic: no anti-seizure, PPI, tumor, case-number, or fixture-specific branch.

Prefer a small typed internal representation and deterministic tests over a growing flat stop-word/facet list. No LLM call, embedding lookup, or vector search is added to the retrieval gate in this cycle.

This deterministic-only constraint is an experiment boundary, not a claim that aliases can solve paraphrase recall generally. A No-Go caused by genuinely novel paraphrases is valid architecture evidence. It must trigger a separately planned comparison of deterministic matching against a bounded, offline-precomputed semantic-retrieval option; it must not trigger alias additions or embedding work inside this cycle.

### 4.3 Approved-answer paraphrase recall

The Phase A `5/6` miss was an approved-answer paraphrase. Fixing cross-context precision alone is insufficient.

For approved candidates:

- retain the complete approved-consumption gate;
- keep claim relevance restricted to `claim_text`, `item_type`, and `subject_json`;
- support deterministic alias/group matching needed by the development cases;
- do not permit `normalized_payload_json`, source quotes, or section text to satisfy claim relevance;
- require the mandatory approved item ID on every covered regression/holdout question.

Any recall improvement must pass the cross-context negatives. A covered answer with the wrong approved item is a strict failure.

## 5. Freeze protocol

This cycle has three irreversible checkpoints.

### Checkpoint A: holdout sealed outside the implementation workspace

The custodian creates and seals the plaintext fixture before retrieval implementation changes. The implementation branch contains no holdout questions or labels. Commit only a commitment manifest recording:

- canonical fixture SHA-256, without its local path or plaintext;
- expected status counts;
- counts of mandatory-item and locator-constrained cases, without their values;
- exact Go thresholds;
- author and two reviewer identities/session IDs plus independence/non-mirroring attestations;
- minimum-size and paired-contrast checks;
- `holdout_measured=false`.

The implementation branch and worktree must pass a guard proving that no plaintext holdout fixture or expected-label payload exists. Merely placing it on another readable Git branch is insufficient; it must remain outside the repository/worktrees under custodian control.

### Checkpoint B: formula frozen

After development/regression tests pass and before any holdout execution, write and commit `retrieval_formula_freeze.json` containing:

- scorer/analyzer version;
- hashes of every retrieval source file;
- normalized alias/facet-group definitions;
- thresholds, weights, role priors, penalties, windows, and direct-locator rules;
- development fixture hashes and results;
- holdout fixture hash from Checkpoint A;
- `formula_frozen=true` and timestamp;
- `holdout_measured=false`.

After Checkpoint B, no change is allowed to analyzer behavior, aliases, facets, thresholds, scoring, ranking, expected labels, holdout questions, or Go thresholds.

### Checkpoint C: one measurement

After Checkpoint B is committed, the custodian supplies the sealed fixture directly to the evaluator without first adding it to the implementation branch. The evaluator verifies its canonical SHA-256 against Checkpoint A and then runs once. It must append or produce an immutable measurement receipt containing:

- formula-freeze commit SHA;
- fixture SHA-256;
- evaluator code SHA-256;
- per-case result and aggregate metrics;
- `cross_context_precision_ready`, derived from all negative and paired-contrast gates;
- `novel_paraphrase_recall_ready`, derived from the sealed novel-paraphrase subset;
- `approved_retrieval_ready` and `raw_gap_retrieval_ready`, derived from their item-ID/status/locator gates;
- a deterministic `failed_capability_gates` list so an overall No-Go distinguishes precision failure from paraphrase-recall failure;
- persistent-artifact hashes before and after;
- DB counts before and after;
- `formula_changed_after_holdout=false`;
- final Go/No-Go.

The overall result remains the conjunction of all frozen gates. Capability fields are diagnostic attribution only; they must not average, override, or soften the `100%` Go requirements.

Rerunning solely to reproduce the same frozen result is allowed, but no code, formula, fixture, label, or threshold may change between runs. Any such change invalidates this cycle rather than starting a hidden sub-cycle.

## 6. Go/No-Go gates

Predeclare these exact gates in the fixture and freeze manifest:

### Development/regression gates

- original 30 questions: `30/30` strict;
- cycle-2 fixture: `8/8` strict;
- Phase A fixture: `6/6` strict, including its approved-answer paraphrase;
- case `25`: `not_found_in_document`;
- case `101`: `not_found_in_document`;
- all prior approved questions return their mandatory approved item IDs;
- all prior gap questions preserve a direct first locator;
- no prior negative becomes covered or gap.

### New holdout gates

- strict accuracy: `100%`;
- novel-paraphrase subset strict accuracy: `100%`;
- covered-answer mandatory item-ID accuracy: `100%`;
- covered status recall: `100%`;
- gap status recall: `100%`;
- direct first locator for expected gaps: `100%`;
- negative precision: `100%`;
- paired-contrast negative precision: `100%`;
- raw-to-formal-citation violations: `0`;
- hard-finding violations: `0`.

There is no recall tolerance in the Go decision. Novel-paraphrase recall is a load-bearing capability under test, so a paraphrase miss must produce No-Go and may trigger the separately planned semantic-architecture comparison described below. The larger fixture, paired contrasts, two pre-seal reviewers, and third-reviewer dispute procedure improve measurement quality; they do not turn a failed capability into Go. Do not lower thresholds after seeing results.

### Side-effect gates

- structural packet, structure map, scope contract, and coverage ledger hashes unchanged;
- knowledge items, capsules, review statuses, rule assets, and rule collections unchanged;
- no source JSON/PDF modification;
- evaluator is read-only;
- committed reports contain no source text, quote/claim excerpts, absolute local paths, provider URLs, credentials, or descriptive copyrighted section titles.

## 7. Tasks

### T0. Preserve the official baseline

- Base the implementation branch on `origin/main@b88c5125` or its clean descendant.
- Do not cherry-pick or copy code/artifacts from `codex/document-distillation-phase-a-closeout`.
- Record the official Phase A gate values in the new closeout.

### T1. Seal the holdout

- Have an independent author, two independent reviewers, and a separate custodian create/adjudicate/seal the single source-safe holdout outside the repository and implementation worktrees; none may be the implementation agent/session.
- Add a custodian-side fixture validator that rejects duplicate questions, development-set wording overlap, missing expectations, missing mandatory IDs/roles, inadequate class size, missing paired contrasts, and changed Go thresholds.
- Commit only the hash commitment and non-content metadata before retrieval implementation.
- Add an implementation-side guard proving no plaintext holdout fixture/labels are present in the branch or worktree.

### T2. Build the development matrix

- Combine all previously viewed fixtures and rejected-experiment questions into one explicit development/regression manifest.
- Record every case's provenance as `development`, `regression`, or `rejected_experiment`; none may be labeled holdout.
- Reproduce the official Phase A `5/6` baseline before modifying retrieval.

### T3. Implement deterministic clinical context groups

- Add the typed context-group analysis and diagnostics.
- Apply it consistently to approved and raw retrieval without weakening their distinct safety roles.
- Remove only superseded ad hoc logic; avoid parallel scoring paths.
- Add unit tests for alias OR, hard-context AND, action-only rejection, document-absent context, candidate mismatch, and approved paraphrase recall.

### T4. Run development/regression only

- Reach every development/regression gate.
- Add adversarial tests for cross-disease, cross-population, cross-drug/class, and cross-procedure questions.
- Verify no persistent or DB mutation.
- Do not inspect holdout outputs.

### T5. Freeze the formula

- Write and commit `retrieval_formula_freeze.json` with all required hashes/constants/results.
- Add a guard command that refuses holdout evaluation if source, revealed fixture, evaluator, or formula hashes differ from their commitments.

### T6. Measure once

- Execute the new holdout through the production `build_document_grounded_answer` path.
- Reveal the fixture directly from custodian storage to the evaluator only after the formula-freeze commit exists; do not first commit it to the implementation branch.
- Produce source-safe JSON/Markdown closeout artifacts.
- Preserve every failed case if No-Go; do not repair it in this cycle.

### T7. Decide Phase B eligibility

If all retrieval gates pass:

- set `retrieval_context_ready=true`;
- keep `native_table_evidence_ready=false` and `native_table_evidence_status=deferred_not_proven`;
- keep `repair_loop_ready=true`;
- set `constrained_phase_b_ready=true` only for non-table-derived, reviewed support-only knowledge;
- explicitly prohibit Phase B from claiming table evidence support.
- exclude documents whose in-scope table nodes prevent the coverage ledger from becoming review-ready; Phase B must not silently skip or accept blocked table content.

If any retrieval gate fails:

- keep `retrieval_context_ready=false` and `constrained_phase_b_ready=false`;
- commit the honest No-Go evidence if useful;
- stop. Do not open cycle N+1 automatically.

## 8. Required tests and commands

At minimum:

```bash
PYTHONPATH=backend backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_document_grounded_chat_service \
  backend.tests.unit.test_document_distillation_pipeline \
  backend.tests.unit.test_document_distillation_repair_service \
  backend.tests.unit.test_document_retrieval_gate_cycle \
  -v
```

`backend/tests/unit/test_document_retrieval_gate_cycle.py` is a required new evaluator/freeze-discipline test module. The other three paths exist at the baseline. Do not rename, omit, or replace this command with an empty discovery pattern.

Also run:

```bash
PYTHONPATH=backend backend/.venv/bin/python -m unittest discover \
  -s backend/tests/unit -p 'test_document_distillation*.py' -v

git diff --check
```

The evaluator test must inject:

- plaintext holdout content present in the implementation worktree before formula freeze;
- a revealed fixture whose canonical hash differs from the Checkpoint A commitment;
- a changed holdout fixture after sealing;
- a changed retrieval constant after formula freeze;
- an edited expected label;
- a post-measurement label dispute resolved by a non-independent reviewer or with the model result exposed;
- a second post-measurement cycle invalidation without benchmark-process redesign;
- a second measurement after a formula change;
- a cross-context false positive;
- a missing mandatory approved item ID;
- a gap result whose first locator is not direct;
- a report containing forbidden source text/path/provider/secret fields.

All must fail closed.

## 9. Hard stops

Stop and report No-Go if any of these occurs:

- holdout output is viewed before formula freeze;
- plaintext holdout questions or labels are present in any implementation branch/worktree before formula freeze;
- the implementation agent/session reads the custodian fixture before Checkpoint B;
- any holdout question, label, threshold, alias, facet, analyzer rule, score, or rank rule changes after first measurement;
- a replacement holdout is introduced in this cycle;
- an already viewed question is relabeled as holdout;
- the implementation contains document-, disease-, drug-, or case-specific branches;
- raw text becomes a formal answer/citation;
- approved consumption gates are weakened;
- persistent artifacts, DB knowledge, rules, or skill bindings change during evaluation;
- the rejected Phase A closeout code is reused as if it were validated;
- table extraction/fallback work enters this branch;
- a failed score is averaged, relabeled, or threshold-adjusted into Go.

## 10. Exit and next phase

This cycle has only two honest exits:

1. **Retrieval Go:** all frozen gates pass. Start constrained Phase B for document/version lifecycle, conflicts, current-version selection, rollback/audit, and support-only consumption, explicitly excluding native-table-derived knowledge.
2. **Retrieval No-Go:** any gate fails. Preserve evidence and stop. Reassess the retrieval architecture before authorizing another cycle.

Native table evidence is not silently forgiven and is not called Ready. It is removed from the Phase B critical path by an explicit product-scope restriction: documents with in-scope tables that cannot satisfy the coverage ledger are blocked, not partially admitted. A later table-evidence adapter spike requires a suitable non-PPI clinical PDF and a separately reviewed parsing contract.

If deterministic retrieval fails primarily on novel paraphrase recall, the next decision is not another alias-tuning cycle. It is a separately reviewed architecture comparison that may evaluate bounded offline semantic embeddings while preserving the approved-consumption gate, source provenance, read-only evaluation, and no-runtime-LLM boundary.

This plan does not make Phase A all-green. It establishes the smallest auditable decision needed to know whether the safe, non-table document path is ready for Phase B.

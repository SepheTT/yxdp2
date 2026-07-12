# Document Distillation Phase B: Multi-Document Version Lifecycle Plan

Status: draft for adversarial review  
Baseline: `origin/main@e1e3692e`  
Scope: one implementation phase for document/version lifecycle and explicit-document Chat  

## 0. Decision

Phase B starts now in a constrained form. It does not wait for semantic retrieval deployment.

This is an explicit superseding decision, not a silent relaxation of the earlier Retrieval Gate and Hybrid Semantic Spike plans. Those plans required `constrained_phase_b_ready=true` before a Phase B that included knowledge consumption. This plan redefines the authorized scope more narrowly:

- Phase B lifecycle/version development may begin because document identity, immutable versions, activation, rollback, audit, repair binding, and session pinning are independent of semantic recall;
- semantic/cross-document consumption remains unauthorized;
- the unresolved lexical paraphrase false negative is an accepted pilot limitation and must remain visible in closeout and UI behavior;
- this decision does not change `retrieval_context_ready=false` or make the failed retrieval gates pass.

The plan author explicitly chooses this ordering for product-owner approval: build the version backbone now, while progressing real embedding-service provisioning as a parallel infrastructure track rather than postponing it until Phase B finishes.

Current facts:

- single-document distillation, review, repair, and approved source-grounding exist;
- deterministic retrieval preserves strong precision but has an unresolved paraphrase false negative;
- hybrid semantic retrieval is blocked because no real embedding endpoint is configured;
- native table evidence remains `deferred_not_proven`;
- automatic cross-document retrieval is not authorized.

Parallel infrastructure track, outside this branch's code scope:

- provision or configure an approved local/hospital-network OpenAI-compatible embedding endpoint;
- require real `qwen3-embedding` vectors, never placeholder/hash vectors;
- rerun the unchanged semantic T1 preflight when available;
- do not reveal the sealed holdout or change retrieval logic before a real backend passes preflight;
- report infrastructure readiness independently from Phase B lifecycle progress.

Phase B therefore builds the missing product backbone:

```text
logical document
-> immutable versions
-> version-bound staging/review/repair
-> atomic current-version activation/rollback
-> explicit current-document Chat
```

Semantic retrieval and automatic cross-document search remain disabled. Phase B must not claim they are ready.

## 1. Why this is the mainline

The product cannot scale beyond a pilot while a “document” is only an implicit run directory plus collection ID. Users need to know:

- which logical document they are reviewing;
- which version produced the knowledge;
- which version is current;
- what changed and who activated or rolled it back;
- which version a Chat answer used;
- whether a repair belongs to the old or current version.

These are prerequisites for safely adding more documents. They do not depend on semantic candidate generation.

## 2. Non-goals

This phase does not:

- deploy or configure an embedding model;
- change lexical retrieval scoring, aliases, facets, BM25, semantic search, or reranking;
- enable automatic cross-document search;
- enable semantic Chat consumption;
- add GraphRAG, LlamaIndex, LlamaParse, LiteParse, Haystack, or another vector store;
- add PDF/OCR/table parsing or accept unresolved table evidence;
- bulk-import a document corpus;
- publish rule assets, executable findings, or hard clinical decisions;
- carry review decisions or repair overlays automatically across versions;
- redesign the distillation model/prompt pipeline;
- treat PPI as proof of general multi-document behavior.

## 3. Existing capabilities to reuse

Reuse rather than fork:

- `knowledge_item_collections`, `knowledge_items`, and `evidence_capsules` as version-bound staging content;
- `source_manifest_id`, `content_hash`, `stable_item_key`, `item_hash`, and `source_refs_hash`;
- current importer transaction and fail-closed manifest/provenance gates;
- reviewer pack and `apply_knowledge_item_review_decisions`;
- `document_distillation_remediation_cases` and `document_distillation_repair_revisions`;
- `build_approved_source_grounding_candidates` and `build_document_grounded_answer` safety boundaries;
- existing admin workbench and Chat `document_context_json`;
- existing `require_role("admin")` API boundary for build/review operations.

Do not encode lifecycle state only inside `source_summary_json` or frontend local state. Current-version selection and audit must be queryable and transactionally enforced in PostgreSQL.

## 4. Data model

Use expand-only DDL. Do not mutate or reinterpret existing primary keys.

### 4.1 `distilled_documents`

One row represents a user-recognizable logical document across versions.

Required fields:

```text
document_id              TEXT PRIMARY KEY
display_title            TEXT NOT NULL
document_type            TEXT NOT NULL
source_authority         TEXT
logical_source_key       TEXT
owner_user_id            TEXT NOT NULL
status                   active | archived
created_at               TEXT NOT NULL
updated_at               TEXT NOT NULL
```

Rules:

- creating a new document versus adding a new version is an explicit user/operator decision;
- titles alone never merge documents;
- optional `logical_source_key` is unique only within owner/source authority when present;
- archived documents cannot accept new versions or start new Chat sessions;
- no source text or local file path is stored here.
- the same existing run/collection cannot be attached to a second logical document; doing so requires an independently created run/collection with an intentionally distinct logical source identity.

### 4.2 `distilled_document_versions`

One row binds a distillation run and staging collection to one immutable logical version.

Required fields:

```text
version_id               TEXT PRIMARY KEY
document_id              TEXT NOT NULL REFERENCES distilled_documents
version_number           INTEGER NOT NULL
parent_version_id        TEXT NULL
run_id                   TEXT NOT NULL
collection_id            TEXT NOT NULL REFERENCES knowledge_item_collections
source_manifest_id       TEXT NOT NULL
source_file_sha256       TEXT NOT NULL
scope_hash               TEXT
distillation_config_hash TEXT
collection_content_hash  TEXT
lifecycle_status         staged | in_review | current | superseded | archived | blocked
blocked_reason           TEXT NULL
created_by               TEXT NOT NULL
created_at               TEXT NOT NULL
updated_at               TEXT NOT NULL
activated_at             TEXT NULL
superseded_at            TEXT NULL
```

Constraints:

- unique `(document_id, version_number)`;
- unique `(document_id, source_manifest_id)` for idempotent registration;
- unique `collection_id` so one staging collection cannot belong to two versions;
- unique `run_id` unless a documented migration explicitly proves shared-run safety;
- one partial unique index allows at most one `lifecycle_status='current'` per document;
- `parent_version_id`, when present, belongs to the same document;
- `version_id` is deterministic from `document_id + source_manifest_id`;
- version identity fields are immutable after insert;
- changed source manifest always creates a new version and collection; it never overwrites the old version.
- an identical `source_manifest_id` under the same document is an idempotent repeat, not “version 2”; creating a new version requires a changed source/config/scope identity that produces a new manifest and collection.
- a user request to treat byte-identical source material as two separate logical documents is rejected unless the upstream run explicitly uses a distinct source authority/logical identity and therefore produces a separate collection; title changes alone are insufficient.

### 4.3 `distilled_document_version_events`

Append-only lifecycle audit:

```text
event_id                 TEXT PRIMARY KEY
document_id              TEXT NOT NULL
from_version_id          TEXT NULL
to_version_id            TEXT NULL
action                   register | activate | supersede | rollback | archive | block
actor_user_id            TEXT NOT NULL
reason                   TEXT
before_state_hash        TEXT
after_state_hash         TEXT
created_at               TEXT NOT NULL
```

No update/delete service is provided for audit events.

### 4.4 Version binding on existing workflow rows

Add nullable, indexed `version_id` to:

- `document_distillation_remediation_cases`;
- `document_distillation_repair_revisions`.

New Phase B rows require it. Existing rows remain readable and are marked legacy-unbound until explicitly migrated. Service validation requires:

```text
case.version_id
-> same run_id
-> same collection_id
-> same source_manifest_id
```

A repair revision may activate only inside its bound version. It cannot supersede an item in another version even if `stable_item_key` matches.

## 5. Version lifecycle

### 5.1 Register document and version

Operator workflow:

1. choose `new document` or `new version of existing document`;
2. run the existing distillation/import workflow;
3. register the resulting run/collection as a staged version;
4. server verifies manifest, source hash, scope/config hashes, collection identity, and ownership;
5. idempotent repeat returns the same version;
6. conflicting run/collection/document bindings fail before write.

Registration does not approve items and does not make the version current.

### 5.2 Review readiness

A version may move `staged -> in_review` only when:

- collection exists and belongs to the version;
- collection is not stale or archived;
- source manifest and collection content hash match stored values;
- coverage ledger is review-ready;
- no unresolved structure blocker exists;
- no unsupported in-scope table is silently excluded;
- all candidate items remain pending/support-only unless separately reviewed.

If an in-scope table prevents coverage closure, lifecycle status becomes `blocked`; Phase B does not bypass it.

### 5.3 Activate current version

Activation runs in one PostgreSQL transaction with row locks on the document and all current/target versions.

Preconditions:

- target lifecycle status is `in_review`;
- target collection/manifest/content/scope hashes still match;
- target collection is not stale/archived;
- at least one approved, consumable support-only item exists;
- all approved items still pass source/capsule/hash gates;
- no unresolved coverage/table blocker;
- actor is authorized admin;
- optional expected current-version ID matches for optimistic concurrency.

Atomic effects:

1. previous current version, if any, becomes `superseded`;
2. target becomes `current`;
3. timestamps update;
4. append activation/supersede events;
5. commit once.

Any failure rolls back all effects. Activation never changes item/capsule review status and writes no rule assets.

### 5.4 Rollback

Rollback is an explicit activation of a prior version, not deletion of the newer version.

Preconditions are the same as activation. The prior version's collection must still be non-stale, hash-valid, approved-consumable, and coverage-complete. Transactionally:

- current becomes `superseded`;
- selected prior version becomes `current`;
- append rollback events with actor/reason;
- existing Chat sessions are not silently rebound.

If the prior version no longer passes safety gates, rollback is blocked.

### 5.5 Archive

- non-current versions may be archived directly;
- current version cannot be archived until another version is activated or the document itself is explicitly archived;
- archived versions remain auditable but cannot start Chat or accept repairs;
- no knowledge rows are deleted.

## 6. Review and repair across versions

### 6.1 No automatic carryover

New version items start `pending/support_only`, even when `stable_item_key` matches an approved older item.

Phase B records a source-safe comparison report:

- unchanged `item_hash + source_refs_hash` candidates;
- changed claim candidates;
- changed evidence candidates;
- added/removed stable keys.

This report assists review but does not copy `review_status`, reviewer identity, or repair activation. Cross-version carryover requires a later separately reviewed policy.

### 6.2 Version-bound remediation

Chat feedback creates remediation cases with exact `document_id`, `version_id`, `run_id`, `collection_id`, source manifest, item IDs, and source-ref hashes.

Rules:

- superseded/archived sessions may display historical feedback but cannot stage new repair revisions;
- a repair staged before its version is superseded cannot activate afterward without revalidation and explicit return of that version to current;
- activating a repair updates only the bound version collection;
- switching document versions does not migrate repair overlays;
- remediation resolution still occurs only after matching repair activation.

## 7. Chat contract

### 7.1 Server-resolved document context

Clients select `document_id`; they do not supply authoritative `collection_id`, `run_id`, or source manifest.

Server resolves the unique current version and writes immutable session context:

```json
{
  "document_id": "...",
  "version_id": "...",
  "version_number": 1,
  "run_id": "...",
  "collection_id": "...",
  "source_manifest_id": "...",
  "scope_hash": "...",
  "retrieval_mode": "explicit_document_lexical_v1"
}
```

Server rejects missing current version, blocked/archived version, hash drift, or non-consumable collection.

### 7.2 Session pinning

- a Chat session is pinned to the resolved version at creation;
- historical messages retain that version for audit;
- if another version becomes current, the old session shows `document_version_superseded` and cannot submit new document-grounded questions;
- user starts a new session on the current version;
- no silent rebinding or mixed-version conversation.

### 7.3 Retrieval boundary

- query only the pinned version's collection and run;
- use the existing lexical approved/raw-gap behavior;
- no automatic search across documents or versions;
- no semantic retrieval;
- low-confidence behavior remains `not_found_in_document` or `possible_distillation_gap`;
- in `explicit_document_lexical_v1`, `not_found_in_document` means only “no sufficient match was retrieved”; it must never be presented as proof that the document does not cover the topic;
- every lexical-mode `not_found_in_document` response includes machine-readable `absence_proven=false`, `answer_interpretation=no_match_not_document_absence`, and `retrieval_limitations=["lexical_paraphrase_recall_not_proven"]`;
- the response offers source-safe actions to rephrase the question or report a possible distillation/retrieval omission; it does not silently mutate knowledge or start repair;
- raw results never become formal citations/findings;
- hard findings remain disabled.

## 8. API and UI

### 8.1 Admin APIs

Under the existing authenticated document-distillation admin router:

```text
POST /documents
GET  /documents
GET  /documents/{document_id}
POST /documents/{document_id}/versions
GET  /documents/{document_id}/versions
POST /documents/{document_id}/versions/{version_id}/mark-in-review
POST /documents/{document_id}/versions/{version_id}/activate
POST /documents/{document_id}/versions/{version_id}/rollback
POST /documents/{document_id}/versions/{version_id}/archive
GET  /documents/{document_id}/version-events
```

Mutation endpoints default to dry-run where an existing dry-run pattern exists; activation/rollback require explicit `apply=true`, expected-current-version guard, actor, and reason.

### 8.2 Member/doctor APIs

Read-only endpoint lists only active documents with a safe current version and at least one consumable approved item. Chat-session creation accepts `document_id` and resolves context server-side.

### 8.3 Admin workbench UI

Extend the existing document-distillation workbench without creating a new dashboard hierarchy:

- compact document selector;
- versions table with current/in-review/superseded/blocked/archived status;
- source-safe counts/hashes and created/activated timestamps;
- one contextual primary action per state;
- activate/rollback confirmation modal with reason;
- comparison summary for added/removed/changed stable keys;
- no oversized button wall, duplicate status pills, raw JSON dump, source excerpts, internal paths, or technical IDs in the primary view.

Advanced IDs/hashes remain in a collapsed audit panel.

### 8.4 Chat UI

- document picker shows only current consumable documents;
- selected document and version are visible near the composer in a compact control;
- no cross-document “all documents” option in Phase B;
- superseded-session banner explains that a new session is required;
- a compact pilot notice beside the selected document states in plain clinical-user language that current retrieval may miss differently worded questions;
- every `not_found_in_document` result with `absence_proven=false` renders: “当前版本未检索到足够依据。这不代表文档一定没有相关内容；可换一种说法重试，或标记为可能遗漏。”;
- provide a small `换种说法重试` action that returns focus to the composer without inventing a rewrite, and a `标记可能遗漏` action that opens the existing remediation feedback flow;
- do not expose `lexical`, `semantic`, scorer names, model readiness, internal statuses, or technical IDs in the doctor-facing wording;
- citations show document title, version, page/locator, and quote through the existing safe citation surface;
- semantic readiness is not shown as enabled.

## 9. Migration and pilot

### 9.1 Existing pilot migration

Provide an idempotent, explicit migration command for the existing non-PPI anti-seizure pilot:

- create one logical document;
- bind its existing run/collection/source manifest as version 1;
- preserve all item/capsule/review/repair rows;
- make it current only after the same activation gates pass;
- write lifecycle audit events;
- dry-run first, then explicit apply;
- zero rule/index/skill writes.

Migration idempotency is deterministic and transactionally verified:

- derive `document_id` from the declared owner, source authority, and explicit logical source key;
- derive `version_id` from `document_id + source_manifest_id` using the normal Phase B formula;
- derive a stable migration operation ID from migration schema version, document ID, version ID, run ID, and collection ID;
- on first apply, lock the target identities, validate the complete run/collection/manifest/hash tuple, insert the document/version and one migration/register event, then commit once;
- on repeat apply, return `already_applied=true` only when every immutable document/version binding and migration operation field matches exactly;
- exact repeat performs zero inserts/updates, does not change timestamps, and does not append another audit event;
- partial presence or any mismatched owner/run/collection/manifest/hash/status fails closed as `pilot_migration_state_conflict`; it must not repair or overwrite the state implicitly;
- dry-run reports the same deterministic IDs and intended transition but performs zero writes.

Do not automatically migrate unrelated PPI collections.

### 9.2 Second version pilot

Create a source-safe development fixture or authorized local-only revision that produces a changed source manifest and new collection. Prove:

- version 2 does not overwrite version 1;
- all version-2 items begin pending;
- review/repair remain version-bound;
- activation atomically supersedes version 1;
- existing version-1 Chat becomes read-only;
- rollback restores version 1 only if its safety gates still pass.

This pilot proves lifecycle mechanics, not clinical correctness or multi-document retrieval quality.

## 10. Tasks

Implementation remains one Phase and one branch, but review is split into two internal acceptance milestones to keep the blast radius inspectable:

- **Milestone B1:** T0-T3 backend data model, lifecycle service, version-bound repair, and Chat server contract. B1 must pass its full backend/transaction test gate before frontend work starts.
- **Milestone B2:** T4-T7 API, UI, migration, pilot, and closeout. B2 may not weaken or bypass a B1 invariant.

These are review checkpoints, not new product phases and not separate readiness claims.

### T0. Baseline and DDL

- record DB/table/index/rule counts;
- add three lifecycle tables, nullable version bindings, constraints, and indexes;
- prove `init_pg_tables()` idempotency and legacy compatibility.

### T1. Lifecycle service

- implement create/list/get document;
- register/list/get versions;
- mark in-review, activate, rollback, archive;
- centralize ownership, identity, hash, and transition validation;
- no service-level commit.

### T2. Version-bound review/repair

- bind new remediation/repair rows to version;
- enforce same-version item/collection/run/manifest invariants;
- block superseded/archived repair mutation;
- produce read-only cross-version comparison.

### T3. Chat server contract

- create session by `document_id` with server-resolved current version;
- validate pinned version on every document-grounded turn;
- block superseded sessions from new questions;
- add the lexical-limit interpretation contract so `not_found_in_document` always carries `absence_proven=false`, limitation metadata, and safe rephrase/feedback actions;
- preserve historical messages/citations.

### T4. APIs

- add admin lifecycle endpoints and member current-document list/session endpoint;
- reuse existing envelopes, role checks, stable error codes, and redaction;
- add optimistic concurrency and dry-run/apply semantics.

### T5. UI

- add compact document/version controls to workbench;
- add current-document picker to Chat;
- implement one-primary-action state model, confirmations, superseded banner, and collapsed audit details;
- implement the persistent pilot recall notice and the not-found “not proof of absence” message with rephrase/feedback actions;
- verify desktop/mobile layout and accessibility.

### T6. Migration and two-version pilot

- dry-run and apply existing non-PPI pilot migration in dev DB;
- run version-2 lifecycle pilot;
- record source-safe closeout counts/hashes/events;
- leave semantic and table readiness false/not-proven.

### T7. Verification and closeout

- run targeted backend/frontend tests and relevant v3a/v3b/v3c regressions;
- verify no rule/index/skill writes;
- verify reports contain no source text, descriptive section text, absolute paths, provider URLs, or secrets;
- report lifecycle, Chat pinning, repair binding, semantic readiness, and table readiness independently.
- report parallel embedding infrastructure status independently; Phase B lifecycle may finish while semantic runtime remains unavailable, but production semantic/cross-document Chat stays disabled.

## 11. Required tests

### DDL and identity

- init twice is idempotent;
- deterministic version ID and idempotent registration;
- changed manifest creates new version;
- collection/run cannot bind to two versions;
- only one current version per document;
- parent version must belong to same document.

### Transitions and transactions

- invalid transition fails before write;
- activate with stale hashes/collection/coverage fails;
- concurrent activation expected-current mismatch fails;
- activation atomically supersedes old and activates target;
- injected failure rolls back statuses/events;
- rollback enforces all current safety gates;
- current version cannot be archived directly.

### Review and repair

- new version review status is pending even for matching stable keys;
- no review/repair carryover;
- repair cannot target another version's item;
- superseded/archived version cannot stage or activate repair;
- comparison report is read-only and hash-based.

### Chat

- client cannot forge collection/run/manifest context;
- only current consumable version can create session;
- session context contains one consistent version tuple;
- current session answers only from its bound collection/run;
- after activation of a new version, old session rejects new grounded turns;
- no cross-document candidate enters answer;
- lexical `not_found_in_document` always sets `absence_proven=false` and never claims document absence;
- not-found limitation metadata is stable, source-safe, and present in API/session history;
- raw gap never becomes formal citation or hard finding.

### API/UI

- unauthenticated/unauthorized mutation rejected before service work;
- stable errors for not found, conflict, stale hash, invalid transition, blocked coverage, and expected-current mismatch;
- exactly one primary action per version state;
- Chat picker has no “all documents” option;
- superseded banner and new-session action work;
- doctor-facing lexical pilot notice is visible without opening audit details;
- not-found message distinguishes “未检索到” from “文档没有”, and rephrase/feedback actions are keyboard accessible;
- source-safe rendering rejects forbidden content recursively.

### Regression and side effects

- existing single-document workbench still works;
- existing importer/review/repair tests remain green;
- current lexical Chat baseline does not regress;
- semantic embedding path is not called;
- production Qdrant/PG retrieval indexes, rules, and skills unchanged.
- pilot migration dry-run writes nothing; first apply creates exactly one document/version/register event; second identical apply returns `already_applied` with byte-stable row/event counts and timestamps;
- injected partial or mismatched migration state raises `pilot_migration_state_conflict` and rolls back without filling gaps or overwriting rows.

## 12. Hard stops

Stop if:

- lifecycle is encoded only in JSON instead of transactional tables;
- title matching silently decides document identity/versioning;
- version registration overwrites a prior collection or source manifest;
- more than one current version is possible;
- review status or repair overlay silently carries across versions;
- Chat trusts client-provided collection/run/manifest;
- a superseded session continues grounded questioning;
- lexical `not_found_in_document` is rendered or worded as proof that the document lacks the topic;
- doctor-facing UI hides the accepted paraphrase-recall limitation or exposes technical retrieval jargon instead;
- unresolved table/coverage blockers are bypassed;
- semantic or cross-document search is enabled;
- raw text becomes formal knowledge/finding;
- rule assets, indexes, or skill bindings are written;
- pilot artifacts leak source text, paths, URLs, or secrets;
- Phase B is described as retrieval, table, clinical, or production readiness.

## 13. Exit

Phase B is complete when:

- multiple logical documents and immutable versions can be managed safely;
- exactly one current version is transactionally enforced;
- activation, rollback, archive, audit, and version-bound repair work end to end;
- Chat explicitly selects and pins one current version;
- superseded sessions cannot continue grounded questions;
- the existing non-PPI pilot and a second-version fixture pass;
- automatic cross-document and semantic consumption remain disabled;
- native-table and semantic-runtime readiness remain explicitly false/not-proven.

Embedding provisioning is already a parallel infrastructure track during Phase B. The post-Phase-B decision is whether its real-backend preflight and later sealed retrieval validation authorize semantic consumption, not whether provisioning should begin and not whether to add more lifecycle phases.

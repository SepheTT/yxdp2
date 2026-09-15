# V23 default-off isolated merge validation

## Frozen objective

Determine whether the existing V23 engineering changes can be merged while the normal constructor continues to select V22. This is **not** model-quality acceptance, permission to enable V23, or a claim that output truncation is solved.

Now: verify dependency completeness, V22 non-interference, cross-language request/identity contracts, atomic revision/full re-review, source authority, and fail-closed publication. Preserve the independent navigation/display fixes in a separate commit.

Later: real V23 product acceptance and review accuracy/latency. Existing semantic false positives/false rejections remain unresolved.

Not needed: new model calls, prompt experiments, services, global model changes, OCR, CI, application restart, or deployment.

## Group retained together

- Optional anchored reviewer diagnostics; malformed explanations do not erase a valid main rejection or invent evidence.
- Segment text/reference updates, with unchanged fields preserved and the entire rebuilt candidate reviewed again.
- Revision identity bound by the Host to the actual dispatched candidate; stale/forged identities are rejected.
- The exact previous final answer, when present, as conversation content only; no historical reasoning or old document evidence authority is carried forward.
- V23-specific incomplete/truncated-review failure handling and publication/finalizer protection.
- Python services, shared invocation schema, Node projections/gateways, generated files and synthetic regression fixtures/tests.

## Isolation and base update

1. Exported tracked base `0e0378209dc808bfe0da5d2efee7515cce5fc179` to a fresh temporary directory. Applied the independent group, tested it, then applied the complete proposed V23 group.
2. Linked only existing Python/Node dependency directories; did not copy `.env`, application storage, unrelated untracked files or experimental model-call scripts.
3. Discovered that remote main had advanced to `d5b800cd3d4f8ce49648bc827f7c1319c7e4e2d2` (worker input-measurement routing). Applied that committed change to the isolation tree and reran the relevant suites, including its measurement tests. The two overlapping services retain both changes.
4. Compilation/testing used pinned **Node 22.19.0** and the installed backend virtualenv. No installation/download was required.

## Fresh results

| Gate | Result |
| --- | --- |
| Backend on updated main, 18 focused modules | 285 discovered; **284 passed, 1 skipped, 0 failed** |
| Error-code and SSE completion protection | **2 passed** |
| Node gateway, projection, identity, terminal and contract tests | **94 passed**, no skips |
| Independent group's frontend rendering/DOM tests | **24 Node-runner tests passed** |
| Frontend type check | passed |
| Node TypeScript compilation | passed |
| All 135 tracked generated runtime files vs fresh compilation | byte-for-byte equal |
| V22 Python before/after capture | byte-for-byte equal, including after the upstream base update |
| V22 Node generator projection before/after V23 | byte-for-byte equal |
| New default-run constructor | still selects `default-agent-composable-review-decisions/v22` |

The V22 capture used the existing synthetic `HostBoundReviewDecisionTests.fixture()` and actual service functions with mocked storage. It compared policy/limits/system prompt, frozen candidate and complete result for supported, unsupported, no-answer-support, invalid main response and stale dispatch, plus the isolated review projection. The Node comparison used the actual installed executor schema and `projectControlledContinuation` on the same rejected V22 workset. No fields were removed to obtain equality. These are fixed engineering scenarios, not semantic medical judgments.

The skipped test is the existing real-PostgreSQL timeout integration test: sandbox connection denied. It is **not passed**, and this pack is not database integration or live Chat/UI acceptance. Frontend DOM tests are simulated, not browser inspection.

Initial runner issues are not counted as successes: an initial Python invocation omitted `scripts` from `PYTHONPATH`; one targeted SSE method name was incorrect. Both were corrected in the invocation, without changing production code. Initial Node 25 runs were superseded by the pinned Node 22.19.0 results above.

## Reproduction

From the repository root, with installed dependencies (no model credentials required):

```sh
PYTHONPATH=backend:scripts LLM_MOCK_MODE=true MODEL_REGISTRY_ENABLED=false \
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_chat_review_recovery \
  backend.tests.unit.test_chat_review_delta_recovery \
  backend.tests.unit.test_chat_review_revision_binding \
  backend.tests.unit.test_chat_review_conversation_input \
  backend.tests.unit.test_document_find_navigation \
  backend.tests.unit.test_composable_candidate_reference_protocol \
  backend.tests.unit.test_composable_review_citation_recovery \
  backend.tests.unit.test_chat_answer_support_boundary \
  backend.tests.unit.test_document_source_limited_explanation_service \
  backend.tests.unit.test_document_source_reading_service \
  backend.tests.unit.test_document_retrieval_gateway \
  backend.tests.unit.test_agent_composable_completion_loop \
  backend.tests.unit.test_limited_explanation_review_pair_contract \
  backend.tests.unit.test_host_bound_review_decisions \
  backend.tests.unit.test_agent_composable_qfo_integration \
  backend.tests.unit.test_composable_tool_execution_failure \
  backend.tests.unit.test_agent_input_measurement \
  backend.tests.unit.test_agent_input_measurement_gateway -v

PYTHONPATH=backend:scripts LLM_MOCK_MODE=true MODEL_REGISTRY_ENABLED=false \
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_agent_runtime_phase6_chat_adapter.AgentRuntimePhase6ChatAdapterTests.test_runtime_terminal_error_projection_accepts_only_sanitized_codes \
  backend.tests.unit.test_agent_runtime_phase6_chat_adapter.AgentRuntimePhase6ChatAdapterTests.test_terminal_completion_gate_controls_sse_text_projection -v
```

From `agent-runtime`, using the pinned Node toolchain on PATH:

```sh
node node_modules/typescript/bin/tsc -p tsconfig.json
LLM_MOCK_MODE=true MODEL_REGISTRY_ENABLED=false node --test \
  dist/test/gateway-provider.test.js dist/test/isolated-review-context.test.js \
  dist/test/host-bound-review-decisions.test.js dist/test/review-delta-projection.test.js \
  dist/test/review-conversation-input.test.js dist/test/review-truncation-gateway.test.js \
  dist/test/manual-drive-adapter.test.js dist/test/contracts.test.js \
  dist/test/terminal-input-budget.test.js dist/test/composable-boundary-contract.test.js
```

Frontend commands are in `chat-independent-recovery-release-2026-09-15.md`.

## Decision and limits

**READY for default-off code merge only. V23 enablement / model semantic reliability: NOT READY.**

Existing development samples include reviews that approved an incorrect claim or rejected a supported claim. Optional recovery cannot fix errors that the reviewer fails to detect. No prior clinical/latency failure is reclassified as passed by this engineering gate. V23 may only be enabled following a separate decision and appropriate real-product acceptance.

No production repair was added in this validation pass. The release retains existing code, adds this evidence record, leaves model routes/default selection unchanged, and does not remove unrelated experiments or data. Commits and the merge must use `[skip ci]`; application deployment is a separate operation.

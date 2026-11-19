import type { JsonValue } from "@earendil-works/pi-agent-core";
/** Shared by dispatch and the read-only next-input measurement endpoint. */
export declare function projectControlledContinuation(payload: JsonValue, currentToolContractVersion?: string): JsonValue;
/** Final generator-only view. Durable results and their Host hashes stay raw.
 * v3 is frozen at enrollment; v1/v2 runs keep their original representation.
 * Review/preflight/parent boundaries bypass this view before any fields change.
 */
export declare function projectControlledGeneratorResultView(payload: JsonValue): JsonValue;
/** Only this dispatched review needs an unprojected parent basis for return. */
export declare function needsUnprojectedReviewReturnBudget(payload: JsonValue): boolean;
/**
 * Host-only size template, never a receipt or a model input. The actual Python
 * public result replaces the whole placeholder. The action/field superset is
 * conservative; all refs and the candidate hash come from the same frozen
 * workset. Use the real compactor/projector on RAW history, not twice-compacted
 * history or a generator schema already narrowed to Stop.
 */
export declare function projectReviewReturnBudgetTemplate(payload: JsonValue, placeholder: string): JsonValue;
/**
 * Keep completed turns as conversation context, never as evidence for the new
 * turn.  A controlled turn must re-read source units, so previous tool calls,
 * tool results, and private reasoning are neither useful nor authoritative.
 * Messages from the latest user message onward are the active turn and remain
 * byte-for-byte intact.
 */
export declare function stripCompletedControlledToolHistory(payload: JsonValue, hostContinuationTimestamps?: ReadonlySet<number>): JsonValue;
/**
 * Drop completed QFO traffic and transient Skill discovery/selection protocol
 * before the current user turn. Public conversation, completed run_skill child
 * results, and artifact work remain available. This prevents a new turn from
 * treating an old candidate snapshot as current execution authority.
 */
export declare function focusPastedContentQuestion(payload: JsonValue): JsonValue;
export declare function stripCompletedComposableQfoHistory(payload: JsonValue): JsonValue;
/**
 * Project the active v10+ turn to one complete, current Host workset.
 *
 * Python deliberately repeats every still-selectable full unit in the newest
 * v10 result. Earlier results remain durable audit records, but resending all
 * of their text on every round adds no model-visible evidence. Keep message
 * order and tool pairing while replacing only superseded result text with a
 * hash-bound receipt. Older contracts are byte-for-byte unchanged.
 */
export declare function compactActiveControlledToolHistory(payload: JsonValue): JsonValue;
/** Bind revision identity to the actual dispatched Host workset, never model arguments. */
export declare function dispatchedRevisionCandidateHash(payload: JsonValue): string | undefined;
/**
 * The harness carries an executor-only superset so it can validate the sealed
 * reviewer response.  Never expose that superset to the generator.  This
 * request projection is the model-visible v7 contract; the isolated reviewer
 * receives its own Host-signed schema in isolateControlledReviewRequest.
 */
export declare function projectControlledGeneratorRequest(payload: JsonValue, currentToolContractVersion?: string): JsonValue;
/** A reviewer that wrote prose must retry the same Host-frozen candidate.
 * The input is the persisted, dispatched model payload, never reviewer text.
 * No tool action is inferred from prose; Python reissues the round-bound review.
 */
export declare function completionPreflightNoToolCandidate(payload: JsonValue): string | undefined;
/** Isolate the exact frozen parent candidate from ordinary and QFO generation. */
export declare function isolateComposableCompletionPreflightRequest(payload: JsonValue): JsonValue;
export declare function isolateControlledReviewRequest(payload: JsonValue, authorizedFormatMarker?: string): JsonValue;

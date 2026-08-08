/**
 * Serial, generation-tracked autosave for a Workflow V2 draft.
 *
 * Four rules, each closing a way a user's edit could be lost:
 *
 * 1. **No ETag, no send.** Until the host's draft digest has been read the
 *    editor is local-dirty. Sending an empty ETag would be a compare-and-swap
 *    with nothing to compare against.
 * 2. **One request at a time.** An edit made while a save is in flight is
 *    queued, not sent; the queue holds only the newest draft, because that is
 *    the one the user means.
 * 3. **A response only confirms its own generation.** A late reply from an
 *    older request can neither mark a newer draft saved nor move the ETag
 *    backwards.
 * 4. **A conflict never overwrites the local draft.** 409 carries the server's
 *    current definition, but adopting it silently is exactly how unsaved edits
 *    disappear; the state becomes `conflict` and the user chooses explicitly.
 *
 * Failure keeps the draft dirty and the state `error`, so the editor can never
 * show 已自动保存 for an edit that did not reach the server.
 */

export type SaveState = "loading" | "dirty" | "saving" | "saved" | "error" | "conflict";

/** What the host said about the draft it just accepted. */
export type ServerValidation = {
  result: string;
  messages: WorkflowIssue[];
};

export type WorkflowIssue = { code?: string; message?: string | null; node_id?: string | null };

export type AutosaveState<D> = {
  status: SaveState;
  /** `null` until the host digest is known. */
  etag: string | null;
  /** The newest draft not yet accepted by the server. */
  pending: D | null;
  /** The generation currently in flight, or `null`. */
  inFlight: number | null;
  generation: number;
  /** Server definition from a 409, kept for an explicit reload. */
  conflictDefinition: unknown | null;
  /** Stable code from the last failure, for user copy. */
  errorCode: string | null;
  /**
   * The host's verdict on the draft currently stored, or `null` when no
   * accepted generation has reported one yet.
   *
   * This is the page's server-side fact source. The browser's own structural
   * check cannot see an ACL change, a withdrawn document or a disabled
   * operation, so a draft that passes locally may still be invalid — and while
   * that is true the page must not claim 配置检查通过.
   */
  serverValidation: ServerValidation | null;
  /** The generation `serverValidation` describes; a late reply cannot move it back. */
  serverValidationGeneration: number;
};

export function initialAutosaveState<D>(): AutosaveState<D> {
  return {
    status: "loading",
    etag: null,
    pending: null,
    inFlight: null,
    generation: 0,
    conflictDefinition: null,
    errorCode: null,
    serverValidation: null,
    serverValidationGeneration: -1,
  };
}

export type AutosaveEvent<D> =
  | { type: "etag_loaded"; etag: string; validation?: ServerValidation | null }
  | { type: "edited"; definition: D }
  | { type: "send_started"; generation: number }
  | { type: "saved"; generation: number; etag: string; validation?: ServerValidation | null }
  | { type: "conflict"; generation: number; currentDefinition: unknown; currentEtag: string }
  | { type: "failed"; generation: number; code: string | null }
  /** The user explicitly took the server's version after a conflict. */
  | { type: "conflict_reloaded"; etag: string };

export function autosaveReducer<D>(state: AutosaveState<D>, event: AutosaveEvent<D>): AutosaveState<D> {
  switch (event.type) {
    case "etag_loaded":
      return {
        ...state,
        etag: event.etag,
        // A draft edited before the digest arrived is still unsaved.
        status: state.pending !== null ? "dirty" : state.status === "loading" ? "saved" : state.status,
        ...(event.validation !== undefined && state.serverValidationGeneration < 0
          ? { serverValidation: event.validation, serverValidationGeneration: 0 }
          : {}),
      };
    case "edited":
      return {
        ...state,
        pending: event.definition,
        generation: state.generation + 1,
        // A conflict is resolved by editing on top of the local draft, or by an
        // explicit reload; either way the user is no longer blocked.
        conflictDefinition: state.status === "conflict" ? state.conflictDefinition : null,
        status: state.inFlight !== null ? "saving" : "dirty",
      };
    case "send_started":
      return { ...state, inFlight: event.generation, status: "saving" };
    case "saved": {
      if (state.inFlight !== event.generation) return state; // stale reply
      // A late reply must not move the server verdict backwards either: only a
      // generation at least as new as the one already recorded may replace it.
      const accepts =
        event.validation !== undefined && event.generation >= state.serverValidationGeneration;
      return {
        ...state,
        etag: event.etag,
        inFlight: null,
        errorCode: null,
        conflictDefinition: null,
        // A newer edit arrived while this save was in flight.
        pending: state.generation > event.generation ? state.pending : null,
        status: state.generation > event.generation ? "dirty" : "saved",
        ...(accepts
          ? { serverValidation: event.validation ?? null, serverValidationGeneration: event.generation }
          : {}),
      };
    }
    case "conflict":
      if (state.inFlight !== event.generation) return state;
      return {
        ...state,
        inFlight: null,
        // The local draft is deliberately kept in `pending`.
        conflictDefinition: event.currentDefinition,
        etag: event.currentEtag,
        errorCode: "draft_etag_conflict",
        status: "conflict",
      };
    case "failed":
      if (state.inFlight !== event.generation) return state;
      return { ...state, inFlight: null, errorCode: event.code, status: "error" };
    case "conflict_reloaded":
      return { ...state, etag: event.etag, pending: null, conflictDefinition: null, errorCode: null, status: "saved" };
    default:
      return state;
  }
}

/** Whether a queued draft may be sent right now. */
export function readyToSend<D>(state: AutosaveState<D>): boolean {
  return state.etag !== null && state.pending !== null && state.inFlight === null;
}

/** Unsaved work exists — publishing and testing must wait for it. */
export function hasUnsavedWork<D>(state: AutosaveState<D>): boolean {
  return state.pending !== null || state.inFlight !== null || state.status === "conflict";
}

/**
 * Whether the host has *currently* checked the stored draft and found it usable.
 *
 * Deliberately not "the last time the server said yes": while there is unsaved
 * work, a conflict or a failed save, the newest draft has no server verdict at
 * all, and carrying the previous one forward is precisely how a draft the host
 * would reject shows 配置检查通过 and walks into 测试.
 */
export function serverConfigAccepted<D>(state: AutosaveState<D>): boolean {
  if (hasUnsavedWork(state) || state.status === "error") return false;
  if (state.serverValidation === null) return false;
  return state.serverValidation.result !== "error";
}

/** The host's own issues for the draft it currently stores. */
export function serverValidationIssues<D>(state: AutosaveState<D>): WorkflowIssue[] {
  if (hasUnsavedWork(state) || state.status === "error") return [];
  return (state.serverValidation?.messages ?? []).filter((item) => item.message || item.code);
}

export const SAVE_STATE_COPY: Record<SaveState, string> = {
  loading: "正在载入草稿…",
  dirty: "有修改尚未保存",
  saving: "正在保存…",
  saved: "已自动保存",
  error: "保存没有成功，修改仍保留在本页",
  conflict: "这个草稿已在其他页面被修改，请选择保留哪一份",
};

/**
 * Which ACL-checked endpoint owns a knowledge source, and how to reach it.
 *
 * The display projection is identical across runtimes, but authorization is not:
 * an ordinary chat answer is authorized by `(session, exact persisted message)`,
 * a generic run by the run's own ACL. So the *owner* — never the source itself —
 * decides which endpoint is called, and an owner that cannot be named produces
 * `null`, which the UI shows as a disabled action rather than a guessed request.
 *
 * Nothing here builds a document or file URL: it only dispatches to the three
 * resolver-backed wrappers in `api.ts`.
 */
import {
  API_BASE, userHeaders, ApiRequestError,
  downloadChatMessageKnowledgeSource,
  downloadGeneralRunKnowledgeSource,
  downloadSkillRunKnowledgeSource,
  getChatMessageKnowledgeSourceDownloadUrl,
  getChatMessageKnowledgeSourceMeta,
  getGeneralRunKnowledgeSourceDownloadUrl,
  getGeneralRunKnowledgeSourceMeta,
  getSkillRunKnowledgeSourceDownloadUrl,
  getSkillRunKnowledgeSourceMeta,
  type KnowledgeSourceMeta,
} from "@/lib/api";

export type KnowledgeSourceOwner =
  /** Ordinary chat answer: the row is addressed by session **and** message id. */
  | { runtime: "chat"; sessionId: string; messageId: string }
  /** Generic run, via `/general-tasks`. */
  | { runtime: "general_run"; runId: string }
  /** The same generic run, via the unified `/skill-runs` mirror. */
  | { runtime: "skill_run"; runId: string }
  | { runtime: "citation"; path: string };

export type CitationLocation = {
  suggest_review: boolean;
  citation_location?: {
    source_file_sha256: string;
    complete: boolean;
    pages: Array<{
      page_no: number;
      complete: boolean;
      roles?: Array<"citation" | "header">;
      geometry?: {width: number; height: number; rotation: number; cropbox: number[]; cropbox_size: number[]; pdf_view?: number[]} | null;
      boxes: Array<{bbox: [number, number, number, number]; role: "citation" | "header"}>;
    }>;
  } | null;
};

const enc = encodeURIComponent;
export function sourceQaCitationOwner(sessionId: string, turnId: string): KnowledgeSourceOwner {
  return {runtime: "citation", path: "/chat/sessions/" + enc(sessionId) + "/source-qa/" + enc(turnId) + "/sources"};
}
export function controlledCitationOwner(sessionId: string, messageId: string, publicationHash: string): KnowledgeSourceOwner {
  return {runtime: "citation", path: "/chat/sessions/" + enc(sessionId) + "/messages/" + enc(messageId)
    + "/controlled-publications/" + enc(publicationHash) + "/sources"};
}
export function documentCitationOwner(sessionId: string, messageId: string): KnowledgeSourceOwner {
  return {runtime: "citation", path: "/chat/sessions/" + enc(sessionId) + "/messages/" + enc(messageId) + "/document-sources"};
}

function citationUrl(owner: KnowledgeSourceOwner, ref: string, action: string) {
  if (owner.runtime === "citation") return API_BASE + owner.path + "/" + enc(ref) + "/" + action;
  const download = knowledgeSourceDownloadUrl(owner, ref);
  return download.replace(/\/download$/, "/" + action);
}

async function citationJson<T>(url: string): Promise<T> {
  const response = await fetch(url, {headers: userHeaders(), cache: "no-store"});
  if (!response.ok) throw new ApiRequestError(response.status, "原文暂不可查看");
  const result = await response.json();
  return result.data ?? result;
}

export function citationLocationUrl(owner: KnowledgeSourceOwner, ref: string) {
  return citationUrl(owner, ref, "citation-location");
}

export function fetchCitationLocation(owner: KnowledgeSourceOwner, ref: string, geometryOnly = false) {
  return citationJson<CitationLocation>(citationLocationUrl(owner, ref) + (geometryOnly ? "?geometry_only=true" : ""));
}


/** A missing original is a normal outcome, not an error to surface as a stack. */
export const SOURCE_UNAVAILABLE_TEXT = "原文已不可用";
export const SOURCE_LOAD_FAILED_TEXT = "加载原文失败";

function text(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

/**
 * Chat owner. Requires the backend message id, so a merged client-side UI id —
 * which names no persisted row — can never be sent.
 */
export function chatKnowledgeSourceOwner(
  sessionId: unknown,
  messageId: unknown,
): KnowledgeSourceOwner | null {
  const session = text(sessionId);
  const message = text(messageId);
  if (!session || !message) return null;
  return { runtime: "chat", sessionId: session, messageId: message };
}

export function generalRunKnowledgeSourceOwner(runId: unknown): KnowledgeSourceOwner | null {
  const id = text(runId);
  return id ? { runtime: "general_run", runId: id } : null;
}

export function skillRunKnowledgeSourceOwner(runId: unknown): KnowledgeSourceOwner | null {
  const id = text(runId);
  return id ? { runtime: "skill_run", runId: id } : null;
}

type RunSkillResultLike = {
  run_id?: unknown;
  trace?: { terminal_result?: { child_run_id?: unknown } | null } | null;
};

/**
 * Owner of a `run_skill` tool result's sources: the general run that produced it.
 *
 * The child run id wins when the trace names one — for a skill that delegated,
 * that is the run whose own persisted grounding the sources came from, and the
 * run whose ACL the resolver will check. Otherwise the result's own `run_id` is
 * used. Neither present → `null`.
 */
export function runSkillResultKnowledgeSourceOwner(
  result: RunSkillResultLike | null | undefined,
): KnowledgeSourceOwner | null {
  if (!result) return null;
  const childRunId = text(result.trace?.terminal_result?.child_run_id);
  return generalRunKnowledgeSourceOwner(childRunId || result.run_id);
}

export async function fetchKnowledgeSourceMeta(
  owner: KnowledgeSourceOwner,
  sourceRef: string,
): Promise<KnowledgeSourceMeta> {
  if (owner.runtime === "citation") return citationJson<KnowledgeSourceMeta>(citationUrl(owner, sourceRef, "meta"));
  if (owner.runtime === "chat") {
    return getChatMessageKnowledgeSourceMeta(owner.sessionId, owner.messageId, sourceRef);
  }
  if (owner.runtime === "skill_run") {
    return getSkillRunKnowledgeSourceMeta(owner.runId, sourceRef);
  }
  return getGeneralRunKnowledgeSourceMeta(owner.runId, sourceRef);
}

export function knowledgeSourceDownloadUrl(
  owner: KnowledgeSourceOwner,
  sourceRef: string,
): string {
  if (owner.runtime === "citation") return citationUrl(owner, sourceRef, "download");
  if (owner.runtime === "chat") {
    return getChatMessageKnowledgeSourceDownloadUrl(owner.sessionId, owner.messageId, sourceRef);
  }
  if (owner.runtime === "skill_run") {
    return getSkillRunKnowledgeSourceDownloadUrl(owner.runId, sourceRef);
  }
  return getGeneralRunKnowledgeSourceDownloadUrl(owner.runId, sourceRef);
}

export async function downloadKnowledgeSource(
  owner: KnowledgeSourceOwner,
  sourceRef: string,
): Promise<void> {
  if (owner.runtime === "citation") {
    const response = await fetch(knowledgeSourceDownloadUrl(owner, sourceRef), {headers: userHeaders(), cache: "no-store"});
    if (!response.ok) throw new ApiRequestError(response.status, "原文暂不可查看");
    const url = URL.createObjectURL(await response.blob());
    const a = document.createElement("a");
    a.href = url;
    a.download = "原文.pdf";
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    return;
  }
  if (owner.runtime === "chat") {
    return downloadChatMessageKnowledgeSource(owner.sessionId, owner.messageId, sourceRef);
  }
  if (owner.runtime === "skill_run") {
    return downloadSkillRunKnowledgeSource(owner.runId, sourceRef);
  }
  return downloadGeneralRunKnowledgeSource(owner.runId, sourceRef);
}

/**
 * Turn a failed meta/preview request into what the reader should be told.
 *
 * The resolver collapses "never cited by this answer", "no longer readable",
 * "locator moved" and "file gone" into one 404 on purpose, so the UI must not
 * try to explain which happened — `原文已不可用` covers all of them.
 */
export function knowledgeSourceErrorText(error: unknown): { unavailable: boolean; text: string } {
  if (error instanceof ApiRequestError && error.status === 404) {
    return { unavailable: true, text: SOURCE_UNAVAILABLE_TEXT };
  }
  return {
    unavailable: false,
    text: error instanceof Error && error.message ? error.message : SOURCE_LOAD_FAILED_TEXT,
  };
}

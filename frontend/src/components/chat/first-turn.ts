import type { ChatSession, SendChatMessageBody } from "@/lib/api";

export type PendingFirstTurnFile = {
  fileId: string;
  displayName: string;
};

export type PendingFirstTurn = {
  submissionId: string;
  content: string;
  requestedSkillId?: string;
  /** Exact published version handed over by 「在对话中使用」. */
  requestedSkillVersionId?: string;
  files: PendingFirstTurnFile[];
  referencedFiles: PendingFirstTurnFile[];
};

export type FirstTurnHandoff = {
  sessionId: string;
  pending: PendingFirstTurn;
};

export type SubmissionLock = {
  current: boolean;
};

const FIRST_TURN_STORAGE_PREFIX = "chat:first-turn:";

export function pendingFirstTurnStorageKey(sessionId: string): string {
  return `${FIRST_TURN_STORAGE_PREFIX}${sessionId}`;
}

function isPendingFile(value: unknown): value is PendingFirstTurnFile {
  if (!value || typeof value !== "object") return false;
  const record = value as Record<string, unknown>;
  return typeof record.fileId === "string"
    && record.fileId.trim().length > 0
    && typeof record.displayName === "string";
}

export function parsePendingFirstTurn(value: string | null): PendingFirstTurn | null {
  if (!value) return null;
  try {
    const parsed = JSON.parse(value) as Record<string, unknown>;
    if (
      typeof parsed.submissionId !== "string"
      || !parsed.submissionId.trim()
      || typeof parsed.content !== "string"
      || !Array.isArray(parsed.files)
      || !parsed.files.every(isPendingFile)
      || !Array.isArray(parsed.referencedFiles)
      || !parsed.referencedFiles.every(isPendingFile)
      || (parsed.requestedSkillId !== undefined && typeof parsed.requestedSkillId !== "string")
      || (parsed.requestedSkillVersionId !== undefined
          && typeof parsed.requestedSkillVersionId !== "string")
    ) {
      return null;
    }
    const requestedSkillId = typeof parsed.requestedSkillId === "string"
      ? parsed.requestedSkillId.trim() || undefined
      : undefined;
    // A version pin without the Skill it belongs to is meaningless, and would
    // otherwise be sent against whatever capability the turn picks.
    const requestedSkillVersionId = requestedSkillId && typeof parsed.requestedSkillVersionId === "string"
      ? parsed.requestedSkillVersionId.trim() || undefined
      : undefined;
    return {
      submissionId: parsed.submissionId,
      content: parsed.content,
      requestedSkillId,
      ...(requestedSkillVersionId ? { requestedSkillVersionId } : {}),
      files: parsed.files,
      referencedFiles: parsed.referencedFiles,
    };
  } catch {
    return null;
  }
}

export function isAcceptedFirstTurnResponse(response: Pick<Response, "ok">): boolean {
  return response.ok;
}

export function completeAcceptedFirstTurn(
  response: Pick<Response, "ok">,
  pending: PendingFirstTurn | null,
  onAccepted: () => void,
): PendingFirstTurn | null {
  if (!pending || !isAcceptedFirstTurnResponse(response)) {
    return pending;
  }
  onAccepted();
  return null;
}

export function readPendingFirstTurn(
  storage: Pick<Storage, "getItem" | "removeItem">,
  sessionId: string,
): PendingFirstTurn | null {
  const key = pendingFirstTurnStorageKey(sessionId);
  const raw = storage.getItem(key);
  const pending = parsePendingFirstTurn(raw);
  if (raw && !pending) {
    storage.removeItem(key);
  }
  return pending;
}

export function writePendingFirstTurn(
  storage: Pick<Storage, "setItem">,
  sessionId: string,
  pending: PendingFirstTurn,
): void {
  storage.setItem(pendingFirstTurnStorageKey(sessionId), JSON.stringify(pending));
}

export function removePendingFirstTurn(
  storage: Pick<Storage, "removeItem">,
  sessionId: string,
): void {
  storage.removeItem(pendingFirstTurnStorageKey(sessionId));
}

export function pendingFirstTurnRequestBody(pending: PendingFirstTurn): SendChatMessageBody {
  const body: SendChatMessageBody = {
    content: pending.content,
    client_message_id: pending.submissionId,
  };
  const fileIds = pending.files.map((file) => file.fileId);
  const uploaded = new Set(fileIds);
  const referencedFileIds = pending.referencedFiles
    .map((file) => file.fileId)
    .filter((fileId) => !uploaded.has(fileId));

  if (fileIds.length > 0) body.file_ids = fileIds;
  if (referencedFileIds.length > 0) body.referenced_file_ids = referencedFileIds;
  if (pending.requestedSkillId) body.requested_skill_id = pending.requestedSkillId;
  if (pending.requestedSkillId && pending.requestedSkillVersionId) {
    body.requested_skill_version_id = pending.requestedSkillVersionId;
  }
  return body;
}

export function deriveFirstTurnTitle(
  content: string,
  files: PendingFirstTurnFile[],
  referencedFiles: PendingFirstTurnFile[],
): string {
  const normalized = content.replace(/\s+/g, " ").trim();
  if (normalized) return normalized.slice(0, 30);
  return files[0]?.displayName || referencedFiles[0]?.displayName || "";
}

export async function beginFirstTurnHandoff(args: {
  lock: SubmissionLock;
  existingHandoff: FirstTurnHandoff | null;
  pending: PendingFirstTurn;
  title: string;
  modelName?: string;
  createSession: (options: { title: string; model_name?: string }) => Promise<ChatSession>;
}): Promise<FirstTurnHandoff | null> {
  if (args.lock.current || args.existingHandoff) {
    return args.existingHandoff;
  }

  args.lock.current = true;
  try {
    const session = await args.createSession({
      title: args.title,
      model_name: args.modelName || undefined,
    });
    return {
      sessionId: session.session_id,
      pending: args.pending,
    };
  } catch (error) {
    args.lock.current = false;
    throw error;
  }
}

export function persistFirstTurnAndNavigate(args: {
  handoff: FirstTurnHandoff;
  storage: Pick<Storage, "setItem">;
  navigate: (href: string) => void;
}): void {
  writePendingFirstTurn(args.storage, args.handoff.sessionId, args.handoff.pending);
  args.navigate(`/chat/${args.handoff.sessionId}`);
}

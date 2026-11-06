import type { KbAnswerMode } from "@/components/chat/kb-answer-routing";
import type { ChatSession, SendChatMessageBody } from "@/lib/api";
import type { DocumentInteractionMode } from "@/lib/document-grounded-chat";
import { composerSourceQaMode } from './composer-state';

export const PENDING_FIRST_TURN_CONTRACT_VERSION = 2 as const;

const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

export type PendingFirstTurnFile = {
  fileId: string;
  displayName: string;
  documentId?: string;
};

export type PendingFirstTurn = {
  composerSkillMode?: "prepare";
  composerIntent?: "material_task";
  /** Local composer handoff only; never included in a chat/model request. */
  materialRecord?: { encounterId: string; versionId: string; label: string };
  sourceQaMode?: "source_qa" | "enhanced";
  contractVersion?: typeof PENDING_FIRST_TURN_CONTRACT_VERSION;
  submissionId: string;
  content: string;
  /** Frozen route intent. It is required by contract v2; legacy payloads omit it. */
  answerMode?: KbAnswerMode;
  selectedDocumentIds?: string[];
  selectedCollectionIds?: string[];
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

export type PendingFastAnswerRequestBody = {
  question: string;
  client_message_id: string;
  session_id: string;
  selected_document_ids: string[];
  selected_collection_ids: string[];
  recent_context: [];
  answer_mode: "fast_answer" | "evidence_first";
};

export type PendingFirstTurnTransportPlan =
  | {
    transport: "fast_answer";
    answerMode: "fast_answer" | "evidence_first";
    endpointSuffix: "fast-answer";
    requestBody: PendingFastAnswerRequestBody;
  }
  | {
    transport: "messages";
    answerMode: KbAnswerMode;
    endpointSuffix: "messages";
    requestBody: SendChatMessageBody;
  };

const FIRST_TURN_STORAGE_PREFIX = "chat:first-turn:";

export function pendingFirstTurnStorageKey(sessionId: string): string {
  return `${FIRST_TURN_STORAGE_PREFIX}${sessionId}`;
}

function isMaterialRecord(value: unknown): value is NonNullable<PendingFirstTurn['materialRecord']> {
  if (!value || typeof value !== 'object') return false;
  const row = value as Record<string, unknown>;
  return ['encounterId', 'versionId', 'label'].every(key => typeof row[key] === 'string' && Boolean(row[key]));
}

function isPendingFile(value: unknown): value is PendingFirstTurnFile {
  if (!value || typeof value !== "object") return false;
  const record = value as Record<string, unknown>;
  return typeof record.fileId === "string"
    && record.fileId.trim().length > 0
    && typeof record.displayName === "string"
    && (record.documentId === undefined || typeof record.documentId === "string");
}

function isStringArray(value: unknown): value is string[] {
  return Array.isArray(value) && value.every((item) => typeof item === "string");
}

function isKbAnswerMode(value: unknown): value is KbAnswerMode {
  return value === "fast_answer" || value === "evidence_first" || value === "deep_agent";
}

export function isValidFirstTurnScopeId(value: unknown): value is string {
  return typeof value === "string" && UUID_PATTERN.test(value.trim());
}

export function stableUniqueScopeIds(values: readonly string[]): string[] {
  const seen = new Set<string>();
  const result: string[] = [];
  for (const raw of values) {
    const value = raw.trim();
    if (value && !seen.has(value)) {
      seen.add(value);
      result.push(value);
      if (result.length === 100) break;
    }
  }
  return result;
}

export function newTaskFirstTurnAnswerMode(args: {
  question: string;
  fastEnabled: boolean;
  requestedSkillId?: string;
}): KbAnswerMode {
  void args;
  return "deep_agent";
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
      || (parsed.sourceQaMode !== undefined && !["source_qa", "enhanced"].includes(String(parsed.sourceQaMode)))
      || (parsed.answerMode !== undefined && !isKbAnswerMode(parsed.answerMode))
      || (parsed.requestedSkillId !== undefined && typeof parsed.requestedSkillId !== "string")
      || (parsed.requestedSkillVersionId !== undefined
          && typeof parsed.requestedSkillVersionId !== "string")
    ) {
      return null;
    }
    const requestedSkillId = typeof parsed.requestedSkillId === "string"
      ? parsed.requestedSkillId.trim() || undefined
      : undefined;
    // Preserve an orphan version pin so transport eligibility fails closed.
    // The messages body still emits a version only together with its Skill.
    const requestedSkillVersionId = typeof parsed.requestedSkillVersionId === "string"
      ? parsed.requestedSkillVersionId.trim() || undefined
      : undefined;
    const contractVersion = parsed.contractVersion === PENDING_FIRST_TURN_CONTRACT_VERSION
      ? PENDING_FIRST_TURN_CONTRACT_VERSION
      : undefined;
    const selectedDocumentIds = isStringArray(parsed.selectedDocumentIds)
      ? parsed.selectedDocumentIds
      : undefined;
    const selectedCollectionIds = isStringArray(parsed.selectedCollectionIds)
      ? parsed.selectedCollectionIds
      : undefined;
    return {
      ...(contractVersion ? { contractVersion } : {}),
      ...(parsed.composerSkillMode === 'prepare' ? { composerSkillMode: 'prepare' as const } : {}),
      ...(parsed.composerIntent === 'material_task' ? { composerIntent: 'material_task' as const } : {}),
      ...(isMaterialRecord(parsed.materialRecord) ? { materialRecord: parsed.materialRecord } : {}),
      ...(parsed.sourceQaMode ? {sourceQaMode: parsed.sourceQaMode as "source_qa" | "enhanced"} : {}),
      submissionId: parsed.submissionId,
      content: parsed.content,
      ...(isKbAnswerMode(parsed.answerMode) ? { answerMode: parsed.answerMode } : {}),
      ...(selectedDocumentIds ? { selectedDocumentIds } : {}),
      ...(selectedCollectionIds ? { selectedCollectionIds } : {}),
      ...(requestedSkillId ? { requestedSkillId } : {}),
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
  const sourceQaMode = composerSourceQaMode(pending.sourceQaMode,
    Boolean(pending.composerIntent === 'material_task' || pending.materialRecord || pending.requestedSkillId || pending.files.length));
  const body: SendChatMessageBody = {
    content: pending.content,
    ...(pending.composerSkillMode ? { composer_skill_mode: pending.composerSkillMode } : {}),
    ...(pending.composerIntent ? { composer_intent: pending.composerIntent } : {}),
    ...(pending.materialRecord ? { composer_record: { encounter_id: pending.materialRecord.encounterId,
      version_id: pending.materialRecord.versionId, label: pending.materialRecord.label } } : {}),
    client_message_id: pending.submissionId,
    ...(sourceQaMode ? { source_qa_mode: sourceQaMode } : {}),
  };
  const fileIds = pending.files.map((file) => file.fileId);
  const uploaded = new Set(fileIds);
  const referencedFileIds = pending.referencedFiles
    .map((file) => file.fileId)
    .filter((fileId) => !uploaded.has(fileId));

  if (fileIds.length > 0) body.file_ids = fileIds;
  if (referencedFileIds.length > 0) body.referenced_file_ids = referencedFileIds;
  const selectedCollectionIds = stableUniqueScopeIds(pending.selectedCollectionIds ?? []);
  if (selectedCollectionIds.length > 0) {
    body.selected_collection_ids = selectedCollectionIds;
  }
  if (pending.requestedSkillId) body.requested_skill_id = pending.requestedSkillId;
  if (pending.requestedSkillId && pending.requestedSkillVersionId) {
    body.requested_skill_version_id = pending.requestedSkillVersionId;
  }
  return body;
}

export function pendingFastAnswerRequestBody(args: {
  pending: PendingFirstTurn;
  sessionId: string;
  answerMode: "fast_answer" | "evidence_first";
  selectedDocumentIds: string[];
  selectedCollectionIds: string[];
}): PendingFastAnswerRequestBody {
  return {
    question: args.pending.content,
    client_message_id: args.pending.submissionId,
    session_id: args.sessionId,
    selected_document_ids: args.selectedDocumentIds,
    selected_collection_ids: args.selectedCollectionIds,
    recent_context: [],
    answer_mode: args.answerMode,
  };
}

export function resolvePendingFirstTurnTransport(args: {
  pending: PendingFirstTurn;
  sessionId: string;
  fastEnabled: boolean;
  documentInteractionMode: DocumentInteractionMode;
  selectedDocumentIds: readonly string[];
  selectedCollectionIds: readonly string[];
}): PendingFirstTurnTransportPlan {
  const fallbackMode = isKbAnswerMode(args.pending.answerMode)
    ? args.pending.answerMode
    : "deep_agent";
  const messages = (): PendingFirstTurnTransportPlan => ({
    transport: "messages",
    answerMode: fallbackMode,
    endpointSuffix: "messages",
    requestBody: pendingFirstTurnRequestBody(args.pending),
  });

  if (
    args.pending.contractVersion !== PENDING_FIRST_TURN_CONTRACT_VERSION
    || !isKbAnswerMode(args.pending.answerMode)
    || !Array.isArray(args.pending.selectedDocumentIds)
    || !Array.isArray(args.pending.selectedCollectionIds)
    || !args.fastEnabled
    || args.documentInteractionMode !== "none"
    || args.pending.answerMode === "deep_agent"
    || Boolean(args.pending.requestedSkillId)
    || Boolean(args.pending.requestedSkillVersionId)
  ) {
    return messages();
  }

  const allScopeIds = [...args.selectedDocumentIds, ...args.selectedCollectionIds];
  if (!allScopeIds.every(isValidFirstTurnScopeId)) return messages();
  const selectedDocumentIds = stableUniqueScopeIds(args.selectedDocumentIds);
  const selectedCollectionIds = stableUniqueScopeIds(args.selectedCollectionIds);
  const pendingDocumentIds = stableUniqueScopeIds(args.pending.selectedDocumentIds);
  const pendingCollectionIds = stableUniqueScopeIds(args.pending.selectedCollectionIds);
  if (
    JSON.stringify(selectedDocumentIds) !== JSON.stringify(pendingDocumentIds)
    || JSON.stringify(selectedCollectionIds) !== JSON.stringify(pendingCollectionIds)
  ) {
    return messages();
  }

  const scopedDocumentIds = new Set(selectedDocumentIds);
  const referencedFilesAreResolved = args.pending.referencedFiles.every((file) => (
    isValidFirstTurnScopeId(file.documentId) && scopedDocumentIds.has(file.documentId.trim())
  ));
  const uploadedFilesAreResolved = args.pending.files.every((file) => (
    isValidFirstTurnScopeId(file.documentId) && scopedDocumentIds.has(file.documentId.trim())
  ));
  if (!referencedFilesAreResolved || !uploadedFilesAreResolved) return messages();

  const answerMode = args.pending.answerMode;
  return {
    transport: "fast_answer",
    answerMode,
    endpointSuffix: "fast-answer",
    requestBody: pendingFastAnswerRequestBody({
      pending: args.pending,
      sessionId: args.sessionId,
      answerMode,
      selectedDocumentIds,
      selectedCollectionIds,
    }),
  };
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
  createSession: (options: {
    title: string;
    model_name?: string;
    session_type: "chat";
  }) => Promise<ChatSession>;
}): Promise<FirstTurnHandoff | null> {
  if (args.lock.current || args.existingHandoff) {
    return args.existingHandoff;
  }

  args.lock.current = true;
  try {
    const session = await args.createSession({
      title: args.title,
      model_name: args.modelName || undefined,
      session_type: "chat",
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

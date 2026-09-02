export type KbAnswerMode = "fast_answer" | "deep_agent" | "evidence_first";

export type KbFastAnswerStatus =
  | "succeeded"
  | "retrieval_empty"
  | "evidence_insufficient"
  | "generation_incomplete"
  | "model_error"
  | "citation_invalid"
  | "citation_missing"
  | "source_conflict"
  | "evidence_first";

export type KbAnswerAction =
  | "view_sources"
  | "deep_analysis"
  | "narrow_question"
  | "regenerate"
  | "select_document";

export type KbFastAnswerMeta = {
  status: KbFastAnswerStatus;
  rawStatus: string;
  answerMode: "fast_answer" | "evidence_first";
  selectedDocumentIds: string[];
  selectedCollectionIds: string[];
};

export type KbRequestScope = {
  selectedDocumentIds: string[];
  selectedCollectionIds: string[];
};

export type FastReferencedFileEligibilityInput = {
  fileId: string;
  documentId?: string | null;
  displayName: string;
  isSearchable: boolean;
  storageStatus?: string | null;
};

export type FastReferencedFileBlockingReason = {
  code: "storage_missing" | "document_identity_missing" | "not_searchable";
  fileName: string;
};

export type FastReferencedFileEligibility = {
  eligible: boolean;
  blockingReasons: FastReferencedFileBlockingReason[];
  selectedDocumentIds: string[];
};

export type DeepHandoffScopeEvaluation = {
  eligible: boolean;
  requiresSelection: boolean;
  unavailableIds: string[];
  selectedDocumentIds: string[];
  overLimitCount: number;
  collectionScopeUnsupported: boolean;
};

export type BoundKbFastAnswer = KbFastAnswerMeta & {
  messageId: string;
};

type ChatMessageForQuestionBinding = {
  role: string;
  content?: unknown;
};

const SOURCE_ONLY_PHRASES = [
  "只看原文",
  "给出处",
  "给出出处",
  "给我出处",
  "给页码",
  "给出页码",
  "给我页码",
  "不要总结",
] as const;

const DEEP_ANALYSIS_PHRASES = [
  "综合多份文档",
  "对比多个指南",
  "分步骤分析",
  "制定完整方案",
  "评价全部证据",
] as const;

const KNOWN_RAW_STATUSES = new Set([
  "succeeded",
  "retrieval_empty",
  "retrieval_error",
  "source_unavailable",
  "evidence_insufficient",
  "generation_incomplete",
  "model_visible_output_empty",
  "empty_guard",
  "model_error",
  "citation_invalid",
  "citation_missing",
  "source_conflict",
  "evidence_first",
]);

// Mirrors backend/app/api/v1/chat.py::_CHAT_MAX_ATTACHMENTS. Phase 1 keeps
// that backend contract unchanged and fails closed before creating a Deep run.
export const DEEP_HANDOFF_MAX_DOCUMENTS = 5;

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function text(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

function boundedScopeIds(value: unknown): string[] | null {
  if (value === undefined) return [];
  if (!Array.isArray(value) || value.length > 100) return null;
  const result: string[] = [];
  const seen = new Set<string>();
  for (const item of value) {
    if (typeof item !== "string") return null;
    const id = item.trim();
    if (!id || seen.has(id)) return null;
    seen.add(id);
    result.push(id);
  }
  return result;
}

function stableScopeIds(values: readonly string[]): string[] {
  const seen = new Set<string>();
  const result: string[] = [];
  for (const raw of values) {
    const value = raw.trim();
    if (!value || seen.has(value)) continue;
    seen.add(value);
    result.push(value);
  }
  return result;
}

export function evaluateFastReferencedFileEligibility(
  files: readonly FastReferencedFileEligibilityInput[],
): FastReferencedFileEligibility {
  const blockingReasons: FastReferencedFileBlockingReason[] = [];
  const selectedDocumentIds: string[] = [];

  for (const file of files) {
    const fileName = file.displayName.trim() || "未命名资料";
    const documentId = String(file.documentId || "").trim();
    if (file.storageStatus === "missing") {
      blockingReasons.push({ code: "storage_missing", fileName });
      continue;
    }
    if (!documentId) {
      blockingReasons.push({ code: "document_identity_missing", fileName });
      continue;
    }
    if (!file.isSearchable) {
      blockingReasons.push({ code: "not_searchable", fileName });
      continue;
    }
    selectedDocumentIds.push(documentId);
  }

  return {
    eligible: blockingReasons.length === 0,
    blockingReasons,
    selectedDocumentIds: stableScopeIds(selectedDocumentIds),
  };
}

function fastBlockingReasonMessage(reason: FastReferencedFileBlockingReason): string {
  if (reason.code === "storage_missing") {
    return `资料《${reason.fileName}》已丢失，请移除或重新上传`;
  }
  if (reason.code === "document_identity_missing") {
    return `资料《${reason.fileName}》尚未建立知识库文档身份，暂不能用于知识库问答`;
  }
  return `资料《${reason.fileName}》尚未完成知识库索引，请等待处理完成或移除后再提问`;
}

export function fastReferencedFileBlockingMessage(
  result: FastReferencedFileEligibility,
): string | null {
  if (result.eligible || result.blockingReasons.length === 0) return null;
  const messages = result.blockingReasons.slice(0, 3).map(fastBlockingReasonMessage);
  if (result.blockingReasons.length === 1) return `${messages[0]}。`;
  return `共有${result.blockingReasons.length}份资料暂不能用于知识库问答：${messages.join("；")}。`;
}

export function evaluateDeepHandoffScope(
  scope: KbRequestScope,
  availableDocumentIds: readonly string[] = scope.selectedDocumentIds,
): DeepHandoffScopeEvaluation {
  const selectedDocumentIds = stableScopeIds(scope.selectedDocumentIds);
  const available = new Set(stableScopeIds(availableDocumentIds));
  const unavailableIds = selectedDocumentIds.filter((documentId) => !available.has(documentId));
  const overLimitCount = Math.max(0, selectedDocumentIds.length - DEEP_HANDOFF_MAX_DOCUMENTS);
  const collectionScopeUnsupported = stableScopeIds(scope.selectedCollectionIds).length > 0;
  const requiresSelection = overLimitCount > 0 || unavailableIds.length > 0;
  return {
    eligible: !requiresSelection && !collectionScopeUnsupported,
    requiresSelection,
    unavailableIds,
    selectedDocumentIds,
    overLimitCount,
    collectionScopeUnsupported,
  };
}

export function requestScopeForFastAnswer(answer: KbFastAnswerMeta): KbRequestScope {
  return {
    selectedDocumentIds: [...answer.selectedDocumentIds],
    selectedCollectionIds: [...answer.selectedCollectionIds],
  };
}

export function isExplicitEvidenceOnlyQuestion(question: string): boolean {
  const normalized = question.replace(/\s+/g, "").trim();
  return SOURCE_ONLY_PHRASES.some((phrase) => normalized.includes(phrase));
}

export function shouldRecommendDeepAnalysis(question: string): boolean {
  const normalized = question.replace(/\s+/g, "").trim();
  return DEEP_ANALYSIS_PHRASES.some((phrase) => normalized.includes(phrase));
}

export function questionForAssistantAtIndex(
  messages: readonly ChatMessageForQuestionBinding[],
  assistantIndex: number,
): string {
  if (assistantIndex < 0 || assistantIndex >= messages.length) return "";
  if (messages[assistantIndex]?.role !== "assistant") return "";
  for (let index = assistantIndex - 1; index >= 0; index -= 1) {
    const message = messages[index];
    if (message?.role === "user") {
      return typeof message.content === "string" ? message.content : "";
    }
  }
  return "";
}

export function answerModeForQuestion(
  selectedMode: KbAnswerMode,
  question: string,
): KbAnswerMode {
  if (selectedMode !== "deep_agent" && isExplicitEvidenceOnlyQuestion(question)) {
    return "evidence_first";
  }
  return selectedMode;
}

export function normalizeKbFastAnswerStatus(rawStatus: string): KbFastAnswerStatus | null {
  if (!KNOWN_RAW_STATUSES.has(rawStatus)) return null;
  if (["retrieval_error", "source_unavailable"].includes(rawStatus)) {
    return "evidence_insufficient";
  }
  if (["model_visible_output_empty", "empty_guard"].includes(rawStatus)) {
    return "generation_incomplete";
  }
  return rawStatus as KbFastAnswerStatus;
}

function kbFastAnswerMeta(value: unknown): KbFastAnswerMeta | null {
  if (!isRecord(value)) return null;
  const rawStatus = text(value.status);
  const status = normalizeKbFastAnswerStatus(rawStatus);
  const rawMode = text(value.answerMode || value.answer_mode);
  const answerMode = rawMode === "evidence_first" ? "evidence_first" : "fast_answer";
  if (!status) return null;
  const selectedDocumentIds = boundedScopeIds(
    value.selectedDocumentIds ?? value.selected_document_ids,
  );
  const selectedCollectionIds = boundedScopeIds(
    value.selectedCollectionIds ?? value.selected_collection_ids,
  );
  const requestScope = selectedDocumentIds && selectedCollectionIds
    ? { selectedDocumentIds, selectedCollectionIds }
    : { selectedDocumentIds: [], selectedCollectionIds: [] };
  return { status, rawStatus, answerMode, ...requestScope };
}

export function kbFastAnswerFromMessage(message: unknown): KbFastAnswerMeta | null {
  if (!isRecord(message)) return null;
  return kbFastAnswerMeta(message.kbFastAnswer);
}

export function kbFastAnswerFromDataPart(value: unknown): BoundKbFastAnswer | null {
  if (!isRecord(value) || value.type !== "kb_fast_answer") return null;
  const messageId = text(value.message_id);
  const meta = kbFastAnswerMeta(value);
  if (!messageId || !meta) return null;
  return { ...meta, messageId };
}

export function latestKbFastAnswerScope(messages: readonly unknown[]): {
  selectedDocumentIds: string[];
  selectedCollectionIds: string[];
} {
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    const meta = kbFastAnswerFromMessage(messages[index]);
    if (meta) {
      return {
        selectedDocumentIds: [...meta.selectedDocumentIds],
        selectedCollectionIds: [...meta.selectedCollectionIds],
      };
    }
  }
  return { selectedDocumentIds: [], selectedCollectionIds: [] };
}

export function kbAnswerActionsForStatus(status: KbFastAnswerStatus): KbAnswerAction[] {
  switch (status) {
    case "succeeded":
      return ["view_sources", "deep_analysis"];
    case "retrieval_empty":
    case "evidence_insufficient":
      return ["view_sources", "deep_analysis", "narrow_question"];
    case "generation_incomplete":
    case "model_error":
      return ["regenerate", "view_sources"];
    case "citation_invalid":
    case "citation_missing":
      return ["view_sources", "regenerate"];
    case "source_conflict":
      return ["select_document"];
    case "evidence_first":
      return [];
  }
}

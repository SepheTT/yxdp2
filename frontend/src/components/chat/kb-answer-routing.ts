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

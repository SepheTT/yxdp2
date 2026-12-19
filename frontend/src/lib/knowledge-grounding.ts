/**
 * Client-side view of the host's frozen `knowledge_grounding` projection.
 *
 * The backend only ever emits sources it minted itself and then matched against
 * a verified citation, so this module never re-derives identity — it validates
 * the shape, drops anything malformed (fail-closed), and turns the payload into
 * display groups. Internal identifiers (`source_ref`, `chunk_id`, scores) stay
 * out of the display groups by construction: they are simply not copied.
 */

export type KnowledgeGroundingStatus = "used" | "not_used" | "unavailable" | "error";

export type KnowledgeSourceLocatorKind = "chunk" | "page" | "reference_file";

export type KnowledgeSourceUsage = "citation" | "formal_evidence" | "deterministic";

export type KnowledgeGroundingSource = {
  source_ref: string;
  source_kind: "kb";
  document_id: string;
  document_name: string;
  chunk_id?: string | null;
  page_no?: number | null;
  locator_kind: KnowledgeSourceLocatorKind;
  excerpt?: string | null;
  usage: KnowledgeSourceUsage;
  runtime_owner?: string;
  origin_run_id?: string | null;
};

export type KnowledgeGrounding = {
  status: KnowledgeGroundingStatus;
  scope: string;
  sources: KnowledgeGroundingSource[];
};

/** One display row: a document plus every locator the answer actually used. */
export type AnswerSourceGroup = {
  key: string;
  documentName: string;
  locatorLabel: string;
  excerpts: string[];
};

/**
 * A display row plus the validated sources behind it.
 *
 * Only `group` may be rendered. `sources` carries the host's own verified
 * entries (`document_id`, `page_no`, `chunk_id`) so an opener callback can
 * locate the clicked document without those values ever reaching the DOM — and
 * without a second, drifting copy of `normalizeSource` in the UI.
 */
export type AnswerSourceSelection = {
  group: AnswerSourceGroup;
  sources: KnowledgeGroundingSource[];
};

const STATUSES: ReadonlySet<string> = new Set(["used", "not_used", "unavailable", "error"]);
const LOCATOR_KINDS: ReadonlySet<string> = new Set(["chunk", "page", "reference_file"]);

/** Keep a popover readable: a document with many hits shows the first few. */
const MAX_LOCATOR_LABELS = 3;
const MAX_EXCERPTS_PER_DOCUMENT = 2;

export const REFERENCE_FILE_LOCATOR_LABEL = "参考文件（未定位页码）";
export const UNKNOWN_PAGE_LOCATOR_LABEL = "未标注页码";

export function formatKnowledgeExcerpt(excerpt: string): string {
  return excerpt.replace(/^\s*-[ \t]+(?=\S)(?![.．]?\p{Decimal_Number})/u, "");
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function text(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

function pageNo(value: unknown): number | null {
  if (typeof value !== "number" || !Number.isFinite(value)) return null;
  const page = Math.trunc(value);
  return page > 0 ? page : null;
}

/**
 * A source is displayable only when the host gave it a document identity and a
 * locator kind we know how to label. Anything else is dropped rather than shown
 * with an invented locator.
 */
function normalizeSource(value: unknown): KnowledgeGroundingSource | null {
  if (!isRecord(value)) return null;
  const documentName = text(value.document_name);
  const documentId = text(value.document_id);
  const locatorKind = text(value.locator_kind);
  if (!documentName || !documentId || !LOCATOR_KINDS.has(locatorKind)) return null;
  return {
    source_ref: text(value.source_ref),
    source_kind: "kb",
    document_id: documentId,
    document_name: documentName,
    chunk_id: text(value.chunk_id) || null,
    page_no: pageNo(value.page_no),
    locator_kind: locatorKind as KnowledgeSourceLocatorKind,
    excerpt: text(value.excerpt) || null,
    usage: text(value.usage) as KnowledgeSourceUsage,
    runtime_owner: text(value.runtime_owner),
    origin_run_id: text(value.origin_run_id) || null,
  };
}

export function isKnowledgeGrounding(value: unknown): value is KnowledgeGrounding {
  if (!isRecord(value)) return false;
  if (!STATUSES.has(text(value.status))) return false;
  return Array.isArray(value.sources);
}

/**
 * Live SSE data part: `{type, message_id, knowledge_grounding}`.
 *
 * Returns the payload by reference rather than a copy — React memo comparisons
 * downstream rely on a stable identity, and per-source validation happens once
 * in `answerSourceGroups`.
 */
export function knowledgeGroundingFromDataPart(
  value: unknown,
): { messageId: string; grounding: KnowledgeGrounding } | null {
  if (!isRecord(value) || value.type !== "knowledge_grounding") return null;
  const messageId = text(value.message_id);
  if (!messageId) return null;
  const grounding = value.knowledge_grounding;
  return isKnowledgeGrounding(grounding) ? { messageId, grounding } : null;
}

/** History path: the adapter puts the same payload on the assistant message. */
export function knowledgeGroundingFromMessage(message: unknown): KnowledgeGrounding | null {
  if (!isRecord(message)) return null;
  const grounding = message.knowledgeGrounding;
  return isKnowledgeGrounding(grounding) ? grounding : null;
}

/**
 * A grounding payload plus the id of the backend row it was persisted on.
 *
 * `messageId` is the host's own `chat_messages.message_id`, never the AI SDK's
 * client-side id: the preview endpoints address one exact persisted row, and a
 * merged UI message id would name no row at all.
 */
export type BoundKnowledgeGrounding = {
  messageId: string;
  grounding: KnowledgeGrounding;
};

/**
 * History path, with the owner id: the adapter puts `knowledgeGrounding` and
 * `knowledgeGroundingMessageId` on the same assistant message, and the id
 * belongs to whichever row's grounding it kept when it merged the turn.
 *
 * Returns null when the host didn't say which row won — never a guessed
 * fallback to the UI message id, which a merge could have renamed.
 */
export function boundKnowledgeGroundingFromMessage(
  message: unknown,
): BoundKnowledgeGrounding | null {
  const grounding = knowledgeGroundingFromMessage(message);
  if (!grounding) return null;
  const messageId = isRecord(message) ? text(message.knowledgeGroundingMessageId) : "";
  if (!messageId) return null;
  return { messageId, grounding };
}

export function knowledgeSourcesInCitationOrder(grounding: KnowledgeGrounding | null | undefined) {
  return isKnowledgeGrounding(grounding) && grounding.status === "used" ? grounding.sources.map(normalizeSource) : [];
}

function locatorLabel(source: KnowledgeGroundingSource): string {
  if (source.locator_kind === "reference_file") return REFERENCE_FILE_LOCATOR_LABEL;
  if (source.page_no !== null && source.page_no !== undefined) return `第 ${source.page_no} 页`;
  return UNKNOWN_PAGE_LOCATOR_LABEL;
}

/**
 * Group adopted sources by document, in first-served order.
 *
 * This is the single validation point for the source list: a malformed entry is
 * dropped, never labelled with a guessed locator. Returns `[]` for anything that
 * must not render — a missing payload, a status other than `used`, or a `used`
 * payload whose sources were all malformed.
 */
export function answerSourceSelections(grounding: unknown): AnswerSourceSelection[] {
  if (!isKnowledgeGrounding(grounding) || grounding.status !== "used") return [];
  const selections: AnswerSourceSelection[] = [];
  const byDocument = new Map<string, AnswerSourceSelection>();
  const labelsSeen = new Map<string, Set<string>>();

  for (const raw of grounding.sources as unknown[]) {
    const source = normalizeSource(raw);
    if (!source) continue;
    const key = source.document_id;
    let selection = byDocument.get(key);
    if (!selection) {
      selection = {
        group: { key, documentName: source.document_name, locatorLabel: "", excerpts: [] },
        sources: [],
      };
      byDocument.set(key, selection);
      labelsSeen.set(key, new Set());
      selections.push(selection);
    }
    selection.sources.push(source);
    const group = selection.group;
    const labels = labelsSeen.get(key)!;
    const label = locatorLabel(source);
    if (!labels.has(label)) labels.add(label);
    if (source.excerpt && group.excerpts.length < MAX_EXCERPTS_PER_DOCUMENT) {
      group.excerpts.push(source.excerpt);
    }
  }

  for (const { group } of selections) {
    const labels = Array.from(labelsSeen.get(group.key)!);
    const shown = labels.slice(0, MAX_LOCATOR_LABELS);
    group.locatorLabel = labels.length > shown.length
      ? `${shown.join(" · ")} 等 ${labels.length} 处`
      : shown.join(" · ");
  }

  return selections;
}

/**
 * Display-only projection of {@link answerSourceSelections}: the same
 * fail-closed groups, without the raw sources behind them.
 */
export function answerSourceGroups(grounding: unknown): AnswerSourceGroup[] {
  return answerSourceSelections(grounding).map((selection) => selection.group);
}

/**
 * The validated source behind one `source_ref`, for openers that need a locator.
 *
 * Routed through {@link answerSourceSelections} on purpose, so a source the
 * display layer dropped can never be opened, and so `page_no` / `document_id`
 * come from the host payload rather than from anything the UI reconstructed.
 * Returns null for an unknown or ambiguous ref.
 */
export function knowledgeSourceForRef(
  grounding: unknown,
  sourceRef: string,
): KnowledgeGroundingSource | null {
  const wanted = typeof sourceRef === "string" ? sourceRef.trim() : "";
  if (!wanted) return null;
  const matches = answerSourceSelections(grounding)
    .flatMap((selection) => selection.sources)
    .filter((source) => source.source_ref === wanted);
  // More than one entry under one ref names no single source — same rule the
  // host resolver applies before it serves any bytes.
  return matches.length === 1 ? matches[0] : null;
}

type BindableMessage = { id: string; role: string };

/**
 * Bind live `knowledge_grounding` data parts to the assistant message they
 * belong to.
 *
 * The AI SDK message id is client-side, so it cannot be compared with the
 * backend `message_id` the part carries; the part is instead bound to the
 * newest assistant message, which is the one being streamed when the host emits
 * it. Two rules keep that from drifting:
 *
 * - a backend `message_id` is consumed exactly once (`boundMessageIds`), so a
 *   part from an earlier turn can never re-bind to a later message;
 * - first part wins per UI message, matching the history adapter, which keeps
 *   the first grounding when it merges a turn's rounds into one message.
 *
 * When no assistant message exists yet nothing is consumed, so the caller
 * retries on the next `messages` update.
 *
 * The bound value keeps the part's backend `message_id` next to the payload: it
 * is the only id that names the persisted row, and the preview endpoints accept
 * nothing else. The UI message id stays a lookup key and is never sent.
 */
export function bindLiveKnowledgeGrounding({
  state,
  dataParts,
  messages,
  boundMessageIds,
}: {
  state: Record<string, BoundKnowledgeGrounding>;
  dataParts: unknown[];
  messages: BindableMessage[];
  boundMessageIds: ReadonlySet<string>;
}): { state: Record<string, BoundKnowledgeGrounding>; consumedMessageIds: string[] } {
  const fresh = dataParts
    .map(knowledgeGroundingFromDataPart)
    .filter((part): part is { messageId: string; grounding: KnowledgeGrounding } => (
      part !== null && !boundMessageIds.has(part.messageId)
    ));
  if (fresh.length === 0) return { state, consumedMessageIds: [] };

  let target: BindableMessage | undefined;
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    if (messages[index]?.role === "assistant") {
      target = messages[index];
      break;
    }
  }
  if (!target) return { state, consumedMessageIds: [] };

  const consumedMessageIds = fresh.map((part) => part.messageId);
  if (state[target.id]) return { state, consumedMessageIds };
  return {
    state: {
      ...state,
      [target.id]: { messageId: fresh[0].messageId, grounding: fresh[0].grounding },
    },
    consumedMessageIds,
  };
}

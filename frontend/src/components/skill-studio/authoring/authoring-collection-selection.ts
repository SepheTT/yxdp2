/**
 * 资料库 selection while describing a new 流程.
 *
 * A 资料库 is an existing library folder. Picking one means "search everything
 * that is in this folder when the version is applied", which is a different
 * promise from attaching files one at a time — but it is *not* live membership.
 * The host expands the folder into the canonical documents that are readable and
 * index-ready at that moment and freezes them into the exact Version, so a
 * document added to the folder afterwards is only picked up by a new version
 * that is saved and tested again.
 *
 * Everything a user reads here — the name, whether the folder is usable, how
 * many documents it holds — comes from the host catalog or from the session the
 * host resolved. The browser never counts documents and never decides access;
 * it only remembers which ids were ticked.
 */

/** Same ceiling the session API enforces, so the form refuses before the server. */
export const MAX_AUTHORING_COLLECTIONS = 8;

/** One folder as the host catalog describes it. */
export type AuthoringCollectionOption = {
  id: string;
  display_name: string;
  ready: boolean;
  reason_code?: string | null;
  document_count?: number;
};

/** One folder as the session resolved it, after ACL and readiness. */
export type ResolvedAuthoringCollection = {
  collection_id: string;
  display_name: string;
  ready?: boolean;
  reason_code?: string | null;
  document_count?: number;
};

/**
 * Tick / untick one folder.
 *
 * At the ceiling an unticked folder is simply not added — the caller keeps its
 * previous selection rather than silently dropping the oldest pick.
 */
export function toggleAuthoringCollection(
  selected: readonly string[],
  id: string,
  max: number = MAX_AUTHORING_COLLECTIONS,
): string[] {
  const value = String(id || "").trim();
  if (!value) return [...selected];
  if (selected.includes(value)) return selected.filter((item) => item !== value);
  if (selected.length >= max) return [...selected];
  return [...selected, value];
}

export function authoringCollectionLimitReached(
  selected: readonly string[],
  max: number = MAX_AUTHORING_COLLECTIONS,
): boolean {
  return selected.length >= max;
}

/**
 * What the session should be asked to bind.
 *
 * Only ids travel: a folder's name and document count are facts the host owns,
 * and re-sending the browser's copy of them would invite them to disagree.
 */
export function authoringCollectionPayload(
  selected: readonly string[],
): Array<{ collection_id: string }> {
  return [...new Set(selected.map((id) => String(id || "").trim()).filter(Boolean))]
    .slice(0, MAX_AUTHORING_COLLECTIONS)
    .map((collection_id) => ({ collection_id }));
}

/**
 * Why a folder cannot be searched yet, in the words of the person who has to
 * fix it. Codes come from the host readiness probe.
 */
const COLLECTION_REASON_MESSAGES: Record<string, string> = {
  workflow_knowledge_scope_empty: "这个资料库里还没有可以检索的文档",
  workflow_knowledge_not_indexed: "资料库里还有文档在建立索引，完成后才能使用",
  workflow_knowledge_unreadable: "这个资料库现在无权访问，请联系资料负责人",
  resource_not_accessible: "这个资料库现在无权访问，请联系资料负责人",
  resource_not_ready: "这个资料库还没有准备好",
};

export function authoringCollectionReasonMessage(reason: string | null | undefined): string {
  return COLLECTION_REASON_MESSAGES[String(reason || "")] ?? "这个资料库暂时不能使用";
}

/**
 * One line describing a folder: its name, and either how much it covers or why
 * it cannot be used.
 */
export function describeAuthoringCollection(
  entry: AuthoringCollectionOption | ResolvedAuthoringCollection,
): string {
  const name =
    String(
      (entry as AuthoringCollectionOption).display_name ??
        (entry as ResolvedAuthoringCollection).display_name ??
        "",
    ).trim() || "未命名资料库";
  if (entry.ready === false) {
    return `${name} · ${authoringCollectionReasonMessage(entry.reason_code)}`;
  }
  const count = Number(entry.document_count ?? 0);
  return count > 0 ? `${name} · ${count} 份文档` : name;
}

/**
 * The folders that would stop this draft from being applied, with a business
 * recovery hint each.
 *
 * The server is still the gate — this only explains, next to the draft itself,
 * what that blocking item is about.
 */
export function authoringCollectionBlockers(
  entries: readonly ResolvedAuthoringCollection[] | null | undefined,
): Array<{ collection_id: string; message: string }> {
  return (entries ?? [])
    .filter((entry) => entry && entry.ready === false)
    .map((entry) => ({
      collection_id: String(entry.collection_id || ""),
      message: `${String(entry.display_name || "").trim() || "未命名资料库"}：${authoringCollectionReasonMessage(entry.reason_code)}`,
    }));
}

// A user-requested, one-use draft. No question text in URLs or automatic send.
const PREFIX = "chat:evidence-search-draft:";

export function saveEvidenceSearchDraft(storage: Pick<Storage, "setItem">, id: string, question: string): string {
  if (!question.trim() || !/^[a-zA-Z0-9-]+$/.test(id)) throw new Error("invalid_evidence_draft");
  storage.setItem(PREFIX + id, question);
  return `/chat?evidence_draft=${id}`;
}

export function consumeEvidenceSearchDraft(storage: Pick<Storage, "getItem" | "removeItem">, id: string | null): string {
  if (!id || !/^[a-zA-Z0-9-]+$/.test(id)) return "";
  const key = PREFIX + id;
  const question = storage.getItem(key) || "";
  storage.removeItem(key);
  return question;
}

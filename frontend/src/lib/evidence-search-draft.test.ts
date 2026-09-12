import assert from "node:assert/strict";
import { saveEvidenceSearchDraft, consumeEvidenceSearchDraft } from "./evidence-search-draft";

const data = new Map<string, string>();
const storage = {
  setItem: (k: string, v: string) => { data.set(k, v); },
  getItem: (k: string) => data.get(k) ?? null,
  removeItem: (k: string) => { data.delete(k); },
};
const question = "体重 23 kg 和 23.1 kg 的方案？\n保留原问题";
const url = saveEvidenceSearchDraft(storage, "draft-1", question);
assert.equal(url, "/chat?evidence_draft=draft-1");
assert.ok(!url.includes("23"));
assert.equal(consumeEvidenceSearchDraft(storage, "draft-1"), question);
assert.equal(consumeEvidenceSearchDraft(storage, "draft-1"), "");
assert.equal(consumeEvidenceSearchDraft(storage, "../unrelated"), "");
assert.throws(() => saveEvidenceSearchDraft(storage, "draft-2", " "));
assert.throws(() => saveEvidenceSearchDraft({ setItem: () => { throw new Error("blocked"); } }, "draft-3", question));
console.log("evidence draft: one-use storage, no question in URL, invalid/blocked storage checks passed");

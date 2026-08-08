/**
 * 资料库 selection state and copy.
 * Run with: npx tsx src/components/skill-studio/authoring/authoring-collection-selection.test.ts
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { BANNED_USER_COPY_TERMS } from "@/components/skill-editor/workflow-mode/v2/workflow-v2-copy";
import {
  MAX_AUTHORING_COLLECTIONS,
  authoringCollectionBlockers,
  authoringCollectionLimitReached,
  authoringCollectionPayload,
  authoringCollectionReasonMessage,
  describeAuthoringCollection,
  toggleAuthoringCollection,
} from "./authoring-collection-selection";

// --- ticking folders --------------------------------------------------------
assert.deepEqual(toggleAuthoringCollection([], "f1"), ["f1"]);
assert.deepEqual(toggleAuthoringCollection(["f1"], "f2"), ["f1", "f2"]);
assert.deepEqual(toggleAuthoringCollection(["f1", "f2"], "f1"), ["f2"], "ticking twice unticks");
assert.deepEqual(toggleAuthoringCollection(["f1"], "  "), ["f1"], "a blank id is ignored");

// At the ceiling a new pick is refused; it never silently evicts an old one.
const full = Array.from({ length: MAX_AUTHORING_COLLECTIONS }, (_, index) => `f${index}`);
assert.deepEqual(toggleAuthoringCollection(full, "extra"), full);
assert.equal(authoringCollectionLimitReached(full), true);
assert.equal(authoringCollectionLimitReached(full.slice(1)), false);
// Unticking still works at the ceiling.
assert.equal(toggleAuthoringCollection(full, "f0").length, MAX_AUTHORING_COLLECTIONS - 1);

// --- what travels to the server --------------------------------------------
assert.deepEqual(authoringCollectionPayload(["f1", "f2"]), [
  { collection_id: "f1" },
  { collection_id: "f2" },
]);
assert.deepEqual(authoringCollectionPayload(["f1", "f1", " ", "f2"]), [
  { collection_id: "f1" },
  { collection_id: "f2" },
], "duplicates and blanks never reach the session API");
assert.equal(
  authoringCollectionPayload(Array.from({ length: 20 }, (_, i) => `f${i}`)).length,
  MAX_AUTHORING_COLLECTIONS,
);
// Only the id travels: a name or a count the browser holds could disagree with
// the host's own facts, so it is never sent back.
for (const entry of authoringCollectionPayload(["f1"])) {
  assert.deepEqual(Object.keys(entry), ["collection_id"]);
}

// --- describing one folder --------------------------------------------------
assert.equal(
  describeAuthoringCollection({ id: "f1", display_name: "制度库", ready: true, document_count: 12 }),
  "制度库 · 12 份文档",
);
assert.equal(
  describeAuthoringCollection({ id: "f1", display_name: "制度库", ready: true, document_count: 0 }),
  "制度库",
  "a zero count is not printed as 0 份文档",
);
assert.equal(
  describeAuthoringCollection({ id: "f1", display_name: "", ready: true, document_count: 3 }),
  "未命名资料库 · 3 份文档",
  "an id is never used as a name",
);
// An unusable folder shows why instead of a document count.
const notIndexed = describeAuthoringCollection({
  id: "f1",
  display_name: "制度库",
  ready: false,
  reason_code: "workflow_knowledge_not_indexed",
  document_count: 0,
});
assert.match(notIndexed, /制度库/);
assert.match(notIndexed, /建立索引/);
assert.ok(!notIndexed.includes("workflow_knowledge_not_indexed"), "the code is never shown");

assert.match(authoringCollectionReasonMessage("workflow_knowledge_scope_empty"), /还没有可以检索的文档/);
assert.match(authoringCollectionReasonMessage("resource_not_accessible"), /无权访问/);
assert.equal(authoringCollectionReasonMessage("brand_new_code"), "这个资料库暂时不能使用");
assert.ok(!authoringCollectionReasonMessage("brand_new_code").includes("brand_new_code"));

// --- which folder the author has to go fix ----------------------------------
const blockers = authoringCollectionBlockers([
  { collection_id: "f1", display_name: "制度库", ready: true, document_count: 4 },
  { collection_id: "f2", display_name: "临时库", ready: false, reason_code: "workflow_knowledge_not_indexed" },
  { collection_id: "f3", display_name: "外部库", ready: false, reason_code: "resource_not_accessible" },
]);
assert.deepEqual(blockers.map((item) => item.collection_id), ["f2", "f3"]);
assert.match(blockers[0].message, /^临时库：/, "the folder is named first");
assert.match(blockers[1].message, /资料负责人/, "an access problem names who can fix it");
assert.deepEqual(authoringCollectionBlockers([]), []);
assert.deepEqual(authoringCollectionBlockers(undefined), []);
// A folder the host has not judged yet is not reported as broken.
assert.deepEqual(authoringCollectionBlockers([{ collection_id: "f4", display_name: "新库" }]), []);

// --- no technical vocabulary ------------------------------------------------
const messages = [
  authoringCollectionReasonMessage("workflow_knowledge_scope_empty"),
  authoringCollectionReasonMessage("workflow_knowledge_not_indexed"),
  authoringCollectionReasonMessage("workflow_knowledge_unreadable"),
  authoringCollectionReasonMessage("resource_not_ready"),
  authoringCollectionReasonMessage("unknown"),
  notIndexed,
  ...blockers.map((item) => item.message),
];
for (const message of messages) {
  for (const term of BANNED_USER_COPY_TERMS) {
    assert.ok(
      !message.toLowerCase().includes(term.toLowerCase()),
      `collection copy must not contain "${term}": ${message}`,
    );
  }
}

// --- a folder is captured, never subscribed to -------------------------------
// The frozen contract expands a folder into the canonical documents that are
// readable and index-ready at Apply/publish time and freezes them into the exact
// Version. Copy that says "documents added later are included automatically"
// misstates both the knowledge scope and the audit boundary, so no surface may
// say it — and the surfaces that do describe the scope must say when it is taken.
{
  const here = dirname(fileURLToPath(import.meta.url));
  const surfaces = [
    "AuthoringCollectionPicker.tsx",
    "AuthoringSessionPanel.tsx",
    "authoring-candidate-review.ts",
    "authoring-collection-selection.ts",
  ];
  const LIVE_MEMBERSHIP = /(之后|以后|后续|将来)[^。；\n]{0,20}(自动包含|自动加入|自动纳入|自动生效)/;
  for (const file of surfaces) {
    const source = readFileSync(join(here, file), "utf8");
    assert.ok(
      !LIVE_MEMBERSHIP.test(source),
      `${file} must not promise that later documents join a frozen version`,
    );
  }
  const picker = readFileSync(join(here, "AuthoringCollectionPicker.tsx"), "utf8");
  assert.match(picker, /应用\/发布这一版时可用的文档/, "the picker says when the scope is taken");
  assert.match(picker, /重新测试发布/, "and what it takes to widen it later");
}

console.log("authoring collection selection tests passed");

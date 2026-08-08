/**
 * The ordinary-user creation surface speaks business language.
 *
 * The frozen contract lists the terms a normal user may never read
 * (`BANNED_USER_COPY_TERMS`) and forbids showing internal identifiers. This
 * checks the two files an ordinary user actually reads during 自然语言创建 /
 * 持续对话修改, plus the V1/V2 candidate dispatch that used to render a V2
 * graph through the V1 canvas.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { BANNED_USER_COPY_TERMS } from "@/components/skill-editor/workflow-mode/v2/workflow-v2-copy";

const here = dirname(fileURLToPath(import.meta.url));
const read = (name: string) => readFileSync(join(here, name), "utf8");

const panel = read("AuthoringSessionPanel.tsx");
const candidate = read("AuthoringCandidateView.tsx");

/**
 * Comments are never rendered, so they are removed before anything is treated
 * as user copy. Without this, a `useState<string | null>(null)` followed by an
 * explanatory comment reads as "JSX text" to the extractor below and a comment
 * that legitimately names an internal field (`session.revision`) fails a check
 * about what users see.
 */
function stripComments(source: string): string {
  return source.replace(/\/\*[\s\S]*?\*\//g, "").replace(/^\s*\/\/.*$/gm, "");
}

/** Chinese/user-visible string literals in a TSX source. */
function visibleText(rawSource: string): string[] {
  const source = stripComments(rawSource);
  const found: string[] = [];
  // Text between JSX tags, and any string literal containing a CJK character.
  for (const match of source.matchAll(/>([^<>{}]*[一-龥][^<>{}]*)</g)) {
    found.push(match[1].trim());
  }
  for (const match of source.matchAll(/"([^"\n]*[一-龥][^"\n]*)"/g)) {
    found.push(match[1].trim());
  }
  return found.filter(Boolean);
}

// --- no frozen technical vocabulary in what a user reads ---------------------
// A handful of terms in the ban list are ordinary English words that also
// appear inside code (`path`, `kind`); the ban is about *user-visible copy*, so
// only visible strings are checked.
const CHECKED_TERMS = BANNED_USER_COPY_TERMS.filter(
  (term) => !["node id", "value_ref", "ValueRef"].includes(term),
);

for (const [name, source] of [["AuthoringSessionPanel", panel], ["AuthoringCandidateView", candidate]] as const) {
  for (const line of visibleText(source)) {
    for (const term of CHECKED_TERMS) {
      assert.ok(
        !line.toLowerCase().includes(term.toLowerCase()),
        `${name} shows the banned term "${term}" in: ${line}`,
      );
    }
  }
}

// --- the specific regressions the review found -------------------------------
assert.ok(!panel.includes("当前 Workflow 草稿"), "the product word Workflow must not be shown");
assert.ok(!panel.includes("当前 Skill 草稿"), "the product word Skill must not be shown");
assert.ok(panel.includes("当前流程草稿"));
assert.ok(panel.includes("当前能力草稿"));

// The internal version id was printed next to the baseline name.
assert.ok(!panel.includes("session.base.version_id"), "the internal version id must not be rendered");
assert.ok(!panel.includes("修订 {session.revision}"), "the revision counter must not be rendered");

// The raw diff kind and internal path were printed as the change description.
assert.ok(!panel.includes("{entry.kind} · {entry.path}"), "the raw diff kind/path must not be rendered");
assert.ok(panel.includes("describeAuthoringDiffEntry"));

// A resource with no display name fell back to its doc/file id.
assert.ok(!panel.includes("item.display_name || item.doc_id || item.file_id"));
assert.ok(panel.includes("describeResourceRole"));

// --- a V2 candidate never renders through the V1 canvas ----------------------
assert.match(candidate, /session\.workflow_format === "general_workflow_v2"/);
assert.match(candidate, /WorkflowV2CandidateView/);
// The V1 step list showed the raw node type as the step name.
assert.ok(!candidate.includes("{String(node.type)}"), "a step must not be named by its node type");

console.log("authoring user language tests passed");

/**
 * flag=false: published V2 history is readable, everything else is closed.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import type { SkillVersion } from "@/lib/api";
import { WORKFLOW_V2_DISABLED_MESSAGE } from "../workflow-format-dispatch";
import { READ_ONLY_HISTORY_COPY, readOnlyV2History } from "./workflow-v2-history";

const here = dirname(fileURLToPath(import.meta.url));
const page = readFileSync(join(here, "WorkflowV2ReadOnlyHistory.tsx"), "utf8");

function version(overrides: Partial<SkillVersion> & { skill_version_id: string }): SkillVersion {
  return {
    version_label: "v1",
    is_published: 1,
    created_at: "2026-01-01",
    compiled_dsl: { format: "general_workflow_v2", nodes: [] },
    ...overrides,
  } as unknown as SkillVersion;
}

// --- only published V2 versions are listed -----------------------------------
{
  const items = readOnlyV2History([
    version({ skill_version_id: "v2-draft", is_published: 0 } as never),
    version({
      skill_version_id: "v1-legacy",
      compiled_dsl: { format: "general_workflow_v1", nodes: [] },
    } as never),
    version({
      skill_version_id: "v2-pub",
      version_label: "v3",
      created_at: "2026-02-02",
      release_note: "上线",
      compiled_dsl: {
        format: "general_workflow_v2",
        nodes: [
          { id: "start", type: "start_input", label: "开始" },
          { id: "kb", type: "knowledge_retrieval", label: "查找资料" },
        ],
        frozen_dependencies: {
          knowledge_scopes: { kb: { resolved_doc_ids: ["d1", "d2"] } },
          skills: { s1: {} },
          external_operations: { w1: { connection_id: "c1" }, w2: { connection_id: "c1" } },
        },
      },
    } as never),
  ]);
  assert.deepEqual(items.map((item) => item.versionId), ["v2-pub"], "drafts and V1 are not listed");
  const [item] = items;
  assert.equal(item.stepCount, 2);
  assert.deepEqual(item.steps.map((step) => step.label), ["开始", "查找资料"]);
  assert.equal(item.knowledgeDocumentCount, 2);
  assert.equal(item.capabilityCount, 1);
  assert.equal(item.externalConnectionCount, 1, "two operations on one connection is one connection");
  assert.equal(item.releaseNote, "上线");
}

// --- an empty or malformed definition degrades, never throws -----------------
{
  const items = readOnlyV2History([
    version({ skill_version_id: "a", compiled_dsl: { format: "general_workflow_v2" } } as never),
  ]);
  assert.equal(items[0].stepCount, 0);
  assert.equal(items[0].knowledgeDocumentCount, 0);
}

// --- newest first ------------------------------------------------------------
{
  const items = readOnlyV2History([
    version({ skill_version_id: "old", created_at: "2026-01-01" } as never),
    version({ skill_version_id: "new", created_at: "2026-03-01" } as never),
  ]);
  assert.deepEqual(items.map((item) => item.versionId), ["new", "old"]);
}

// --- the page offers no way to change, test, publish or run anything ---------
for (const forbidden of [
  "autosaveWorkflowV2Draft",
  "publishSkillVersion",
  "TestRunner",
  "GeneralWorkflowV2EditorPage",
  "GeneralWorkflowEditorPage",
  "createSkillVersion",
  "/run",
]) {
  assert.ok(!page.includes(forbidden), `the read-only history must not reference ${forbidden}`);
}
// It reads versions and nothing else.
assert.match(page, /listSkillVersions/);
assert.equal(READ_ONLY_HISTORY_COPY.unavailable, WORKFLOW_V2_DISABLED_MESSAGE);
assert.match(WORKFLOW_V2_DISABLED_MESSAGE, /不能编辑、测试、发布或运行/);

console.log("workflow v2 read-only history tests passed");

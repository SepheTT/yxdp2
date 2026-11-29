import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { checkingWorkspaceUi } from "./checking-workspace-ui";
import { documentWorkspaceUi } from "./document-workspace-ui";
import { tableWorkspaceUi } from "./table-workspace-ui";
import { workflowWorkspaceUi } from "./workflow-workspace-ui";
import { writingWorkspaceUi } from "./writing-workspace-ui";
import type { WorkspaceUi } from "./workspace-ui";
import { workspaceUi, workspaceUiKeys } from "./workspace-ui-registry";

const expected: string[] = JSON.parse(
  readFileSync(new URL("./workspace-contract-keys.json", import.meta.url), "utf8"),
);

const pageAdapters: Record<string, WorkspaceUi> = {
  "record-writing": writingWorkspaceUi,
  "record-checking": checkingWorkspaceUi,
  "table-checking": tableWorkspaceUi,
  "document-file": documentWorkspaceUi,
  "fixed-workflow": workflowWorkspaceUi,
};

test("workspace UI composition matches the shared adapter keys", () => {
  assert.ok(expected.length > 0);
  assert.deepEqual(workspaceUiKeys().sort(), [...expected].sort());
  assert.deepEqual(Object.keys(pageAdapters).sort(), [...expected].sort());
  for (const key of expected) {
    const ui = workspaceUi(key);
    assert.ok(ui, key);
    assert.equal(ui, pageAdapters[key], key);
    for (const component of [ui.Picker, ui.Configuration, ui.renderResult, ui.Comparison]) {
      assert.equal(typeof component, "function", key);
    }
  }
  for (const invalid of [undefined, null, "", "unregistered-workspace"]) {
    assert.equal(workspaceUi(invalid), undefined);
  }
});

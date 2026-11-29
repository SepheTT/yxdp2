import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { workspaceUi, workspaceUiKeys } from "./workspace-ui-registry";

const expected: string[] = JSON.parse(
  readFileSync(new URL("./workspace-contract-keys.json", import.meta.url), "utf8"),
);

test("workspace UI composition matches the shared adapter keys", () => {
  assert.ok(expected.length > 0);
  assert.deepEqual(workspaceUiKeys().sort(), [...expected].sort());
  for (const key of expected) {
    const ui = workspaceUi(key);
    assert.ok(ui, key);
    for (const component of [ui.Picker, ui.Configuration, ui.Result, ui.Comparison]) {
      assert.equal(typeof component, "function", key);
    }
  }
  for (const invalid of [undefined, null, "", "unregistered-workspace"]) {
    assert.equal(workspaceUi(invalid), undefined);
  }
});

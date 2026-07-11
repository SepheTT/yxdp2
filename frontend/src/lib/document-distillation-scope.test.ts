import assert from "node:assert/strict";
import test from "node:test";

import { getDocumentDistillationPrimaryAction } from "./document-distillation-workbench";

test("scope pending exposes scope confirmation as the single next primary action", () => {
  const action = getDocumentDistillationPrimaryAction({ next_action: "confirm_scope" });
  assert.equal(action.kind, "confirm-scope");
  assert.equal(action.label, "确认蒸馏范围");
});

test("coverage blockers do not fall through to content review", () => {
  const action = getDocumentDistillationPrimaryAction({ next_action: "remediate_coverage" });
  assert.equal(action.kind, "remediate-coverage");
  assert.notEqual(action.kind, "review-content");
});

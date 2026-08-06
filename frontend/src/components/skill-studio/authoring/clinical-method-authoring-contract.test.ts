import assert from "node:assert/strict";
import {
  buildClinicalChatDraftCreation,
  buildClinicalProductCreation,
} from "./clinical-method-authoring-contract";

let passed = 0;
function test(name: string, fn: () => void) {
  fn();
  passed += 1;
  console.log(`  ✓ ${name}`);
}

test("structured product selection keeps the four existing creation owners", () => {
  assert.equal(buildClinicalProductCreation({ artifactKind: "a", productId: "p1", title: "P", description: "d" }).owner, "product_registry");
  assert.equal(buildClinicalProductCreation({ artifactKind: "a", archetype: "decision_tree", templateId: "t1", title: "D", description: "d" }).owner, "decision_tree");
  assert.equal(buildClinicalProductCreation({ artifactKind: "a", archetype: "weighted_scoring", templateId: "t2", title: "W", description: "d" }).owner, "weighted_scoring");
  assert.equal(buildClinicalProductCreation({ artifactKind: "a", archetype: "linear_artifact", title: "B", description: "d" }).owner, "blueprint");
  for (const creation of [
    buildClinicalProductCreation({ artifactKind: "a", productId: "p1", title: "P", description: "d" }),
    buildClinicalProductCreation({ artifactKind: "a", archetype: "decision_tree", title: "D", description: "d" }),
    buildClinicalProductCreation({ artifactKind: "a", archetype: "weighted_scoring", title: "W", description: "d" }),
    buildClinicalProductCreation({ artifactKind: "a", title: "B", description: "d" }),
  ]) {
    assert.equal("conversation_text" in creation.payload, false);
  }
});

test("chat draft and inpatient solidify preserve the full conversation text", () => {
  const creation = buildClinicalChatDraftCreation(
    { artifactKind: "inpatient_medication_record", title: "住院药历", description: "d" },
    [
      { role: "user", content: "先做一个药历" },
      { role: "assistant", parts: [{ type: "text", text: "请补充关注点" }] },
    ],
    "关注肾功能",
  );
  assert.equal(creation.target_artifact_kind, "inpatient_medication_record");
  assert.equal(
    creation.conversation_text,
    "用户：先做一个药历\n\n助手：请补充关注点\n\n用户：关注肾功能",
  );
});

console.log(`clinical-method-authoring-contract tests: ${passed} passed, 0 failed`);

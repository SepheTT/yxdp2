import assert from "node:assert/strict";

import { shouldKeepOptimisticArtifactContent } from "./artifact-panel-content";

function test(name: string, fn: () => void) {
  try {
    fn();
    console.log(`  ✓ ${name}`);
  } catch (error) {
    console.error(`  ✗ ${name}`);
    throw error;
  }
}

console.log("artifact-panel-content tests:");

test("keeps optimistic content when persisted hydrate returns an empty string", () => {
  assert.equal(
    shouldKeepOptimisticArtifactContent({
      fetchedContent: "",
      optimisticContent: "local preview",
    }),
    true,
  );
});

test("does not keep optimistic content when the authoritative response has content", () => {
  assert.equal(
    shouldKeepOptimisticArtifactContent({
      fetchedContent: "authoritative content",
      optimisticContent: "local preview",
    }),
    false,
  );
});

test("does not keep optimistic content when there is no optimistic content", () => {
  assert.equal(
    shouldKeepOptimisticArtifactContent({
      fetchedContent: "",
      optimisticContent: "",
    }),
    false,
  );
});

console.log("3 passed, 0 failed");

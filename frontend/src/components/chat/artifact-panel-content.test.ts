import assert from "node:assert/strict";

import { isSilentEmptyFetch, shouldKeepOptimisticArtifactContent } from "./artifact-panel-content";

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

test("detects silent empty persisted fetch only when both sources are empty", () => {
  assert.equal(isSilentEmptyFetch("", ""), true);
  assert.equal(isSilentEmptyFetch("", "local preview"), false);
  assert.equal(isSilentEmptyFetch("authoritative content", ""), false);
  assert.equal(isSilentEmptyFetch("authoritative content", "local preview"), false);
});

console.log("4 passed, 0 failed");

/**
 * Run with: npx tsx src/components/skill-editor/archetypeBundle.test.ts
 */
import assert from "node:assert/strict";

import type { SkillVersion } from "@/lib/api";
import { readSkillVersionAuthoringBundle, skillVersionArchetype } from "./archetypeBundle";

let passed = 0;
let failed = 0;

async function test(name: string, fn: () => void | Promise<void>) {
  try {
    await fn();
    console.log(`  ✓ ${name}`);
    passed++;
  } catch (error) {
    console.error(`  ✗ ${name}`);
    console.error(`    ${error}`);
    failed++;
  }
}

function version(partial: Partial<SkillVersion>): SkillVersion {
  return {
    skill_version_id: "version-1",
    skill_id: "skill-1",
    version_label: "v1",
    input_schema: {},
    output_schema: {},
    rule_templates: [],
    risk_mapping_rules: [],
    compiled_dsl: {},
    validation_messages: [],
    is_published: true,
    created_at: "2026-05-08T00:00:00Z",
    ...partial,
  };
}

console.log("Archetype bundle utility tests:");

void (async () => {
  await test("reads hydrated authoring_bundle first", () => {
    const bundle = readSkillVersionAuthoringBundle(
      version({
        authoring_bundle: { archetype: "decision_tree", archetype_config: { criteria: [] } },
        authoring_bundle_json: JSON.stringify({ archetype: "weighted_scoring" }),
      }),
    );
    assert.equal(bundle.archetype, "decision_tree");
    assert.equal(skillVersionArchetype(version({ authoring_bundle: bundle })), "decision_tree");
  });

  await test("falls back to raw authoring_bundle_json from version list responses", () => {
    const bundle = readSkillVersionAuthoringBundle(
      version({
        authoring_bundle_json: JSON.stringify({
          archetype: "weighted_scoring",
          archetype_config: { value_sources: [{ source_id: "guideline", label: "指南" }] },
        }),
      }),
    );
    assert.equal(bundle.archetype, "weighted_scoring");
    assert.deepEqual(bundle.archetype_config, { value_sources: [{ source_id: "guideline", label: "指南" }] });
    assert.equal(skillVersionArchetype(version({ authoring_bundle_json: JSON.stringify(bundle) })), "weighted_scoring");
  });

  await test("falls back to compiled_dsl archetype for tab visibility only", () => {
    assert.equal(skillVersionArchetype(version({ compiled_dsl: { archetype: "decision_tree" } })), "decision_tree");
  });

  await test("ignores invalid raw authoring bundle JSON", () => {
    assert.deepEqual(readSkillVersionAuthoringBundle(version({ authoring_bundle_json: "{" })), {});
    assert.equal(skillVersionArchetype(version({ authoring_bundle_json: "{", compiled_dsl: {} })), "");
  });

  console.log(`\n${passed} passed, ${failed} failed`);
  process.exitCode = failed ? 1 : 0;
})();

/**
 * Tests for ruleCollectionFilters.
 * Run with: npx tsx src/components/skill-run/ruleCollectionFilters.test.ts
 */
import assert from "node:assert/strict";
import type { RuleCollectionOption } from "@/lib/api";
import {
  filterRuleCollectionsForSkill,
  pruneSelectedRuleCollectionIds,
} from "./ruleCollectionFilters";

let passed = 0;
let failed = 0;

function test(name: string, fn: () => void) {
  try {
    fn();
    console.log(`  ✓ ${name}`);
    passed++;
  } catch (e) {
    console.error(`  ✗ ${name}`);
    console.error(`    ${e}`);
    failed++;
  }
}

const collections: RuleCollectionOption[] = [
  {
    collection_id: "c-default",
    collection_name: "Default Case Rules",
    scope: "case",
    status: "published",
    capability_type: null,
  },
  {
    collection_id: "c-chart",
    collection_name: "Chart QC Rules",
    scope: "case",
    status: "published",
    capability_type: "chart_qc",
  },
  {
    collection_id: "c-med",
    collection_name: "Medication Rules",
    scope: "case",
    status: "published",
    capability_type: "medication_analysis",
  },
  {
    collection_id: "c-draft",
    collection_name: "Draft Rules",
    scope: "case",
    status: "draft",
    capability_type: "chart_qc",
  },
  {
    collection_id: "g-chart",
    collection_name: "General Rules",
    scope: "general",
    status: "published",
    capability_type: "chart_qc",
  },
];

test("no capability type only keeps published case collections without capability type", () => {
  const filtered = filterRuleCollectionsForSkill(collections, {});
  assert.deepEqual(filtered.map((item) => item.collection_id), ["c-default"]);
});

test("empty capability type behaves like no capability type", () => {
  const filtered = filterRuleCollectionsForSkill(collections, { capabilityType: "" });
  assert.deepEqual(filtered.map((item) => item.collection_id), ["c-default"]);
});

test("capability type keeps matching case collections and default collections", () => {
  const filtered = filterRuleCollectionsForSkill(collections, { capabilityType: "chart_qc" });
  assert.deepEqual(filtered.map((item) => item.collection_id), ["c-default", "c-chart"]);
});

test("filter excludes draft and non-case collections", () => {
  const filtered = filterRuleCollectionsForSkill(collections, { capabilityType: "chart_qc" });
  assert.equal(filtered.some((item) => item.collection_id === "c-draft"), false);
  assert.equal(filtered.some((item) => item.collection_id === "g-chart"), false);
});

test("pruneSelectedRuleCollectionIds removes selections not present in allowed list", () => {
  const allowed = filterRuleCollectionsForSkill(collections, { capabilityType: "chart_qc" });
  const pruned = pruneSelectedRuleCollectionIds(
    ["c-default", "c-med", "missing"],
    allowed,
  );
  assert.deepEqual(pruned, ["c-default"]);
});

test("capability family prefers family match and falls back to legacy capability type", () => {
  const mixedCollections: RuleCollectionOption[] = [
    {
      collection_id: "c-default",
      collection_name: "Default",
      scope: "case",
      status: "published",
      capability_type: null,
      capability_family: null,
    },
    {
      collection_id: "c-family",
      collection_name: "Family Match",
      scope: "case",
      status: "published",
      capability_type: "chart_qc",
      capability_family: "compliance",
    },
    {
      collection_id: "c-legacy",
      collection_name: "Legacy Match",
      scope: "case",
      status: "published",
      capability_type: "chart_qc",
      capability_family: null,
    },
  ];
  const filtered = filterRuleCollectionsForSkill(mixedCollections, {
    capabilityFamily: "compliance",
    capabilityType: "chart_qc",
  });
  assert.deepEqual(filtered.map((item) => item.collection_id), ["c-default", "c-family", "c-legacy"]);
});

console.log(`\n${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);

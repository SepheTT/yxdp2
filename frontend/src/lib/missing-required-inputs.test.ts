/**
 * Pure function tests for missing_required_inputs parsing.
 * Run with: npx tsx src/lib/missing-required-inputs.test.ts
 */
import {
  formatMissingSectionLabel,
  parseMissingRequiredInputs,
} from "./missing-required-inputs";

let passed = 0;
let failed = 0;

function test(name: string, fn: () => void) {
  try {
    fn();
    passed++;
    console.log(`  ✓ ${name}`);
  } catch (e) {
    failed++;
    console.log(`  ✗ ${name}`);
    console.log(`    ${e}`);
  }
}

function assert(condition: boolean, msg = "assertion failed") {
  if (!condition) throw new Error(msg);
}

function deepEqual<T>(a: T, b: T, msg = "deepEqual") {
  assert(JSON.stringify(a) === JSON.stringify(b), `${msg}: ${JSON.stringify(a)} !== ${JSON.stringify(b)}`);
}

console.log("missing-required-inputs tests:");

test("splits section:<role>:<name> items from other items", () => {
  const out = parseMissingRequiredInputs([
    "section:orders:医嘱单",
    "section:daily_progress_note:病程记录",
    "patient_facts.medications",
  ]);
  deepEqual(out.sections, [
    { semanticRole: "orders", displayName: "医嘱单" },
    { semanticRole: "daily_progress_note", displayName: "病程记录" },
  ]);
  deepEqual(out.others, ["patient_facts.medications"]);
});

test("handles empty input", () => {
  const out = parseMissingRequiredInputs([]);
  deepEqual(out.sections, []);
  deepEqual(out.others, []);
});

test("keeps malformed section entries in others (defensive)", () => {
  const out = parseMissingRequiredInputs([
    "section:orders",  // missing display_name
    "section::医嘱单",  // missing role
    "section:orders:医嘱单",  // well-formed
  ]);
  deepEqual(out.sections, [{ semanticRole: "orders", displayName: "医嘱单" }]);
  deepEqual(out.others, ["section:orders", "section::医嘱单"]);
});

test("preserves colons inside display_name if any", () => {
  const out = parseMissingRequiredInputs(["section:diagnostic_report:CT:MRI 报告"]);
  deepEqual(out.sections, [
    { semanticRole: "diagnostic_report", displayName: "CT:MRI 报告" },
  ]);
});

test("formatMissingSectionLabel is doctor-readable", () => {
  assert(formatMissingSectionLabel({ semanticRole: "orders", displayName: "医嘱单" }) === "医嘱单(orders)");
});

console.log(`\n${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);

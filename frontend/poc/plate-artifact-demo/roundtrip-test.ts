/**
 * Phase 0.1: Markdown round-trip verification
 *
 * Markdown -> Plate value -> Markdown
 *
 * Run: npx tsx poc/plate-artifact-demo/roundtrip-test.ts
 */

import { createSlateEditor } from "@udecode/plate";
import { MarkdownPlugin, serializeMd } from "@udecode/plate-markdown";
import { samples } from "./samples";

function createTestEditor() {
  return createSlateEditor({
    plugins: [MarkdownPlugin],
  });
}

function normalize(text: string): string {
  return text
    .replace(/\r\n/g, "\n")       // normalize line endings
    .replace(/\n{3,}/g, "\n\n")   // collapse 3+ newlines to 2
    .replace(/[ \t]+$/gm, "")     // trim trailing whitespace per line
    .replace(/^\* /gm, "- ")      // normalize list bullet: * → -
    .replace(/^(\s+)\* /gm, "$1- ") // nested list bullet too
    .trim();
}

function runRoundTripTest() {
  const editor = createTestEditor();
  const results: { name: string; pass: boolean; diff?: string }[] = [];

  for (const sample of samples) {
    const original = normalize(sample.markdown);

    try {
      // Markdown -> Plate value
      editor.tf.setValue(
        editor.api.markdown.deserialize(sample.markdown)
      );

      // Plate value -> Markdown
      const output = serializeMd(editor);
      const normalized = normalize(output);

      if (original === normalized) {
        results.push({ name: sample.name, pass: true });
      } else {
        // Find first diff line
        const origLines = original.split("\n");
        const outLines = normalized.split("\n");
        let diffLine = "";
        for (let i = 0; i < Math.max(origLines.length, outLines.length); i++) {
          if (origLines[i] !== outLines[i]) {
            diffLine = `Line ${i + 1}: "${origLines[i] ?? "(missing)"}" → "${outLines[i] ?? "(missing)"}"`;
            break;
          }
        }
        results.push({ name: sample.name, pass: false, diff: diffLine });
      }
    } catch (err: any) {
      results.push({
        name: sample.name,
        pass: false,
        diff: `ERROR: ${err.message}`,
      });
    }
  }

  // Report
  console.log("\n=== Markdown Round-Trip Test Results ===\n");
  let passCount = 0;
  for (const r of results) {
    const icon = r.pass ? "✅" : "❌";
    console.log(`${icon} ${r.name}`);
    if (r.diff) console.log(`   ${r.diff}`);
    if (r.pass) passCount++;
  }
  console.log(`\n${passCount}/${results.length} passed\n`);

  if (passCount < results.length) {
    console.log("⚠️  Some round-trip tests failed. Review diffs above.");
    console.log("Acceptable diffs: whitespace normalization, blank line collapse.");
    console.log("Unacceptable diffs: lost structure, missing content, broken tables.");
  } else {
    console.log("🎉 All round-trip tests passed!");
  }
}

runRoundTripTest();

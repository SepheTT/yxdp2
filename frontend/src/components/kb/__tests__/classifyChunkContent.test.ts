/**
 * Chunk content classification tests — based on plan D3 sample table.
 * Run with: npx tsx src/components/kb/__tests__/classifyChunkContent.test.ts
 */

import { classifyChunkContent, type ChunkContentType } from "../classifyChunkContent";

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

function assertEqual(actual: ChunkContentType, expected: ChunkContentType, msg?: string) {
  if (actual !== expected) {
    throw new Error(msg || `expected "${expected}" but got "${actual}"`);
  }
}

console.log("classifyChunkContent tests:");

// ─── Plan sample A: Markdown title + list → "markdown" ─────────────
test("Sample A: Markdown title + list → markdown", () => {
  const text = `# 病历内涵质控规则
- 适用范围：住院病历
- 质控方式：逐项检查`;
  assertEqual(classifyChunkContent(text), "markdown");
});

// ─── Plan sample B: HTML paragraph + table → "html" ────────────────
test("Sample B: HTML paragraph + table → html", () => {
  const text = `<div>病历内涵质控规则</div>
<table>
  <tr><th>项目</th><th>要求</th></tr>
  <tr><td>入院记录</td><td>24 小时内完成</td></tr>
</table>`;
  assertEqual(classifyChunkContent(text), "html");
});

// ─── Plan sample C: Markdown title + HTML table → "mixed" ──────────
test("Sample C: Markdown title + HTML table → mixed", () => {
  const text = `# 病历内涵质控规则

<table>
  <tr><th>项目</th><th>要求</th></tr>
  <tr><td>入院记录</td><td>24 小时内完成</td></tr>
</table>`;
  assertEqual(classifyChunkContent(text), "mixed");
});

// ─── Plan sample D: Plain text → "text" ────────────────────────────
test("Sample D: Plain text → text", () => {
  const text = "本规则适用于全院住院病历内涵质量检查，重点关注首页、入院记录与病程记录的完整性。";
  assertEqual(classifyChunkContent(text), "text");
});

// ─── Edge cases ────────────────────────────────────────────────────
test("Bold markdown → markdown", () => {
  assertEqual(classifyChunkContent("**重要** 这是加粗"), "markdown");
});

test("Code block → markdown", () => {
  assertEqual(classifyChunkContent("```python\nprint('hi')\n```"), "markdown");
});

test("Numbered list → markdown", () => {
  assertEqual(classifyChunkContent("1. First item\n2. Second item"), "markdown");
});

test("Standalone <br> tag → html", () => {
  assertEqual(classifyChunkContent("Line one<br>Line two"), "html");
});

test("<img> tag → html", () => {
  assertEqual(classifyChunkContent('<img src="data:image/png;base64,abc">'), "html");
});

test("<span> with markdown bold → mixed", () => {
  assertEqual(classifyChunkContent("**Bold** and <span>html</span>"), "mixed");
});

test("Empty string → text", () => {
  assertEqual(classifyChunkContent(""), "text");
});

// ─── Summary ───────────────────────────────────────────────────────
console.log(`\n${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);

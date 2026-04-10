/**
 * Pure function tests for parseMessageSegments.
 * Run with: npx tsx src/components/chat/parseArtifacts.test.ts
 */
import { parseMessageSegments } from "./parseArtifacts";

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

console.log("parseMessageSegments tests:");

test("pure text → single text segment", () => {
  const r = parseMessageSegments("Hello world");
  assert(r.length === 1);
  assert(r[0].type === "text");
});

test("text + artifact + text → three segments", () => {
  const r = parseMessageSegments(
    'Before\n<artifact type="html" title="Demo"><button>Click</button></artifact>\nAfter'
  );
  assert(r.length === 3, `expected 3, got ${r.length}`);
  assert(r[0].type === "text");
  assert(r[1].type === "artifact");
  if (r[1].type === "artifact") {
    assert(r[1].artifactType === "html");
    assert(r[1].title === "Demo");
    assert(r[1].content.includes("<button>"));
    assert(r[1].complete === true);
  }
  assert(r[2].type === "text");
});

test("unclosed artifact (open=1, close=0) → text (Phase 1)", () => {
  const r = parseMessageSegments('<artifact type="html" title="X"><p>partial');
  assert(r.length === 1);
  assert(r[0].type === "text");
});

test("unknown type → code", () => {
  const r = parseMessageSegments('<artifact type="svg" title="Chart"><circle/></artifact>');
  assert(r.length === 1); // only artifact, no surrounding text
  assert(r[0].type === "artifact");
  if (r[0].type === "artifact") assert(r[0].artifactType === "code");
});

test("empty content", () => {
  const r = parseMessageSegments('<artifact type="html" title="Empty"></artifact>');
  assert(r.length === 1);
  assert(r[0].type === "artifact");
  if (r[0].type === "artifact") assert(r[0].content === "");
});

test("multiple artifacts (open>1) → text", () => {
  const r = parseMessageSegments(
    '<artifact type="html" title="A">x</artifact> <artifact type="html" title="B">y</artifact>'
  );
  assert(r.length === 1);
  assert(r[0].type === "text");
});

test("nested artifact (open>1) → text", () => {
  const r = parseMessageSegments(
    '<artifact type="html" title="Outer"><artifact type="html" title="Inner">x</artifact></artifact>'
  );
  assert(r.length === 1);
  assert(r[0].type === "text");
});

test("> 50k content → text", () => {
  const big = "x".repeat(60000);
  const r = parseMessageSegments(`<artifact type="html" title="Big">${big}</artifact>`);
  assert(r.length === 1);
  assert(r[0].type === "text");
});

test("missing title → title empty string", () => {
  const r = parseMessageSegments('<artifact type="html"><button/></artifact>');
  assert(r[0].type === "artifact");
  if (r[0].type === "artifact") assert(r[0].title === "");
});

test("single quote attributes → text", () => {
  const r = parseMessageSegments("<artifact type='html' title='Demo'><p/></artifact>");
  assert(r.length === 1);
  assert(r[0].type === "text");
});

test("unknown attributes → text", () => {
  const r = parseMessageSegments('<artifact type="html" title="X" foo="bar"><p/></artifact>');
  assert(r.length === 1);
  assert(r[0].type === "text");
});

test("no type → text", () => {
  const r = parseMessageSegments('<artifact title="X"><p/></artifact>');
  assert(r.length === 1);
  assert(r[0].type === "text");
});

test("literal </artifact> in content (close=2) → text", () => {
  const r = parseMessageSegments(
    '<artifact type="html" title="X"><script>"</artifact>"</script></artifact>'
  );
  assert(r.length === 1);
  assert(r[0].type === "text");
});

test("half-open tag → text", () => {
  const r = parseMessageSegments('<artifact typ');
  assert(r.length === 1);
  assert(r[0].type === "text");
});

test("reversed attribute order → text", () => {
  const r = parseMessageSegments('<artifact title="X" type="html"><p/></artifact>');
  assert(r.length === 1);
  assert(r[0].type === "text");
});

// v5: KNOWN_TYPES expanded to {markdown, html, code, text}
test("markdown type preserved (v5)", () => {
  const r = parseMessageSegments('<artifact type="markdown" title="Report"># hi</artifact>');
  assert(r.length === 1);
  assert(r[0].type === "artifact");
  if (r[0].type === "artifact") {
    assert(r[0].artifactType === "markdown", `expected markdown, got ${r[0].artifactType}`);
  }
});

test("text type preserved (v5)", () => {
  const r = parseMessageSegments('<artifact type="text" title="Note">plain body</artifact>');
  assert(r.length === 1);
  assert(r[0].type === "artifact");
  if (r[0].type === "artifact") {
    assert(r[0].artifactType === "text", `expected text, got ${r[0].artifactType}`);
  }
});

test("code type preserved (v5)", () => {
  const r = parseMessageSegments('<artifact type="code" title="Snippet">print(1)</artifact>');
  assert(r[0].type === "artifact");
  if (r[0].type === "artifact") {
    assert(r[0].artifactType === "code");
  }
});

console.log(`\n${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);

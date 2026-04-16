/**
 * Regression tests for wrapHtmlArtifact runtime injection.
 * Run with: npx tsx src/components/chat/__tests__/wrapHtmlArtifact.test.ts
 */

import { wrapHtmlArtifact } from "../wrapHtmlArtifact";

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

console.log("wrapHtmlArtifact tests:");

test("slides runtime still supports explicit slide protocol", () => {
  const html = wrapHtmlArtifact('<div data-artifact-mode="slides"><section class="slide">A</section><section class="slide">B</section></div>');
  assert(html.includes('[data-artifact-mode="slides"]'));
  assert(html.includes("artifact:slide-change"));
});

test("slides runtime no longer uses heuristic auto-detection", () => {
  const html = wrapHtmlArtifact('<div class="slide">A</div><div class="slide">B</div><div data-slide>C</div>');
  assert(!html.includes("var heuristic"));
  assert(!html.includes("[data-slide]"));
  assert(!html.includes(".swiper-slide"));
});

test("height-only mode omits slide runtime", () => {
  const html = wrapHtmlArtifact("<div>Hello</div>", { slidesEnabled: false });
  assert(!html.includes("artifact:slide-change"));
  assert(html.includes("artifact:ready"));
});

test("full HTML documents preserve head styles and body deck classes", () => {
  const html = wrapHtmlArtifact(`<!DOCTYPE html>
<html>
<head>
  <style>.tpl-demo .slide{color:red}</style>
</head>
<body class="tpl-demo">
  <div class="deck">
    <section class="slide">A</section>
    <section class="slide">B</section>
  </div>
</body>
</html>`);
  assert(html.includes(".tpl-demo .slide{color:red}"));
  assert(html.includes('<div id="artifact-fit-root" class="tpl-demo" data-artifact-mode="slides">'));
  assert(!html.includes("<body class=\"tpl-demo\"><body"));
});

console.log(`\n${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);

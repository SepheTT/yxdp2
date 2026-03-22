/**
 * Standalone test for detectExternalResources.
 * Run with: npx tsx src/components/chat/__tests__/detectExternalResources.test.ts
 */

import { hasExternalResources } from "../detectExternalResources";

let passed = 0;
let failed = 0;

function assert(desc: string, actual: boolean, expected: boolean) {
  if (actual === expected) {
    passed++;
  } else {
    failed++;
    console.error(`FAIL: ${desc} — expected ${expected}, got ${actual}`);
  }
}

// ── Should detect (return true) ──

assert(
  "script src https",
  hasExternalResources('<script src="https://cdn.tailwindcss.com"></script>'),
  true,
);

assert(
  "link href https",
  hasExternalResources('<link href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.0.0/css/all.min.css" rel="stylesheet">'),
  true,
);

assert(
  "protocol-relative script",
  hasExternalResources('<script src="//cdn.example.com/app.js"></script>'),
  true,
);

assert(
  "relative path img",
  hasExternalResources('<img src="/assets/logo.png">'),
  true,
);

assert(
  "relative path ./",
  hasExternalResources('<img src="./logo.png">'),
  true,
);

assert(
  "bare relative img path",
  hasExternalResources('<img src="logo.png">'),
  true,
);

assert(
  "bare relative stylesheet path",
  hasExternalResources('<link href="styles/app.css" rel="stylesheet">'),
  true,
);

assert(
  "CSS url(https)",
  hasExternalResources('<style>body { background: url(https://example.com/bg.png); }</style>'),
  true,
);

assert(
  "CSS url relative path",
  hasExternalResources('<style>body { background: url(assets/bg.png); }</style>'),
  true,
);

assert(
  "@import https",
  hasExternalResources('<style>@import "https://fonts.googleapis.com/css2?family=Roboto";</style>'),
  true,
);

assert(
  "fetch() in script",
  hasExternalResources('<script>fetch("https://api.example.com/data")</script>'),
  true,
);

assert(
  "XMLHttpRequest in script",
  hasExternalResources('<script>var xhr = new XMLHttpRequest();</script>'),
  true,
);

assert(
  "WebSocket in script",
  hasExternalResources('<script>var ws = new WebSocket("wss://example.com");</script>'),
  true,
);

assert(
  "img srcset external",
  hasExternalResources('<img srcset="https://example.com/img-1x.jpg 1x, https://example.com/img-2x.jpg 2x">'),
  true,
);

// ── Should NOT detect (return false) ──

assert(
  "pure inline HTML",
  hasExternalResources('<div><style>body{color:red}</style><h1>Hello</h1></div>'),
  false,
);

assert(
  "data: URI img",
  hasExternalResources('<img src="data:image/png;base64,iVBOR...">'),
  false,
);

assert(
  "blob: URI",
  hasExternalResources('<img src="blob:http://localhost/abc-123">'),
  false,
);

assert(
  "anchor href #",
  hasExternalResources('<a href="#section1">Go</a>'),
  false,
);

assert(
  "inline SVG",
  hasExternalResources('<svg xmlns="http://www.w3.org/2000/svg"><circle cx="50" cy="50" r="40"/></svg>'),
  false,
);

assert(
  "inline script no network",
  hasExternalResources('<script>console.log("hello")</script>'),
  false,
);

assert(
  "CSS url with data: URI",
  hasExternalResources('<style>body { background: url(data:image/gif;base64,R0lGOD...); }</style>'),
  false,
);

// ── Summary ──
console.log(`\n${passed} passed, ${failed} failed, ${passed + failed} total`);
if (failed > 0) process.exit(1);

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const sidebarSource = readFileSync(
  new URL("../ui/sidebar.tsx", import.meta.url),
  "utf8",
);
const mainSource = readFileSync(new URL("./main.tsx", import.meta.url), "utf8");
const headerSource = readFileSync(new URL("./header.tsx", import.meta.url), "utf8");

assert.match(sidebarSource, /data-page-scroll-container/);
assert.match(sidebarSource, /overflow-x-hidden overflow-y-auto/);
assert.match(mainSource, /!fixed && 'overflow-visible'/);
assert.match(mainSource, /fixed && 'flex min-h-0 grow flex-col overflow-hidden'/);
assert.match(headerSource, /fixed = true/);
assert.match(headerSource, /fixed && 'sticky top-0 z-50'/);

const aiCreateSource = readFileSync(new URL("../../app/(admin)/skill-studio/ai-create/page.tsx", import.meta.url), "utf8");
// This is a layout contract check; desktop/touch scroll geometry needs a browser.
assert.match(aiCreateSource, /<Main fixed className="gap-6 overflow-y-auto">/);
console.log("page scroll layout tests: ok");

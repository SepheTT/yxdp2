/**
 * Every route that renders a React Flow canvas must load React Flow's own CSS.
 *
 * The failure this pins: the stylesheet was imported in
 * `(admin)/skill-studio/flow/layout.tsx`, which covers `/skill-studio/flow/**`
 * and nothing else. The sibling `/skill-studio/ai-create` renders the same
 * canvas in the authoring candidate, so it ran without
 * `.react-flow__viewport { transform-origin: 0 0 }`. `fitView` computes its
 * translation from that origin; the browser instead scaled about the
 * container's centre, which shifted the graph sideways by ~151px and pushed the
 * last step out of the review frame — a "fit" that was arithmetically right and
 * visually wrong.
 *
 * So the check is ownership, not a string: every page that transitively imports
 * `@xyflow/react` is walked back up its own route chain, and some layout on
 * that chain has to hold the import. A canvas added on a new route tomorrow
 * fails here rather than in a browser.
 */

import assert from "node:assert/strict";
import { existsSync, readFileSync, readdirSync, statSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";

const APP = resolve(process.cwd(), "src/app");
const SRC = resolve(process.cwd(), "src");
const STYLESHEET = "@xyflow/react/dist/style.css";
const LIBRARY = "@xyflow/react";
const EXTENSIONS = [".ts", ".tsx", ".js", ".jsx"];

function walk(dir: string): string[] {
  const found: string[] = [];
  for (const entry of readdirSync(dir)) {
    const path = join(dir, entry);
    if (statSync(path).isDirectory()) found.push(...walk(path));
    else found.push(path);
  }
  return found;
}

function resolveImport(fromFile: string, specifier: string): string | null {
  let base: string;
  if (specifier.startsWith("@/")) base = join(SRC, specifier.slice(2));
  else if (specifier.startsWith(".")) base = resolve(dirname(fromFile), specifier);
  else return null; // a package, not our own source
  for (const candidate of [base, ...EXTENSIONS.map((ext) => base + ext), ...EXTENSIONS.map((ext) => join(base, `index${ext}`))]) {
    if (existsSync(candidate) && statSync(candidate).isFile()) return candidate;
  }
  return null;
}

const IMPORT_RE = /(?:from\s+|import\s+)["']([^"']+)["']/g;

/** Every source file this entry pulls in, following our own modules only. */
function moduleClosure(entry: string): Set<string> {
  const seen = new Set<string>();
  const queue = [entry];
  while (queue.length > 0) {
    const file = queue.pop() as string;
    if (seen.has(file)) continue;
    seen.add(file);
    const source = readFileSync(file, "utf8");
    for (const match of source.matchAll(IMPORT_RE)) {
      const next = resolveImport(file, match[1]);
      if (next && !seen.has(next)) queue.push(next);
    }
  }
  return seen;
}

function usesReactFlow(files: Set<string>): boolean {
  for (const file of files) {
    if (readFileSync(file, "utf8").includes(LIBRARY)) return true;
  }
  return false;
}

/** The layouts that wrap this page, from its own directory up to `src/app`. */
function routeLayouts(page: string): string[] {
  const layouts: string[] = [];
  for (let dir = dirname(page); dir.startsWith(APP); dir = dirname(dir)) {
    for (const ext of [".tsx", ".ts", ".jsx", ".js"]) {
      const layout = join(dir, `layout${ext}`);
      if (existsSync(layout)) layouts.push(layout);
    }
  }
  return layouts;
}

const pages = walk(APP).filter((file) => /(^|\/)page\.(tsx|ts|jsx|js)$/.test(file));
assert.ok(pages.length > 10, "the route scan found the app directory");

const canvasPages = pages.filter((page) => usesReactFlow(moduleClosure(page)));
assert.ok(canvasPages.length > 0, "at least one route renders a canvas, or this test proves nothing");

// The route the reported failure was on has to be one of them.
assert.ok(
  canvasPages.some((page) => page.includes("skill-studio/ai-create")),
  "the authoring entry renders the shared canvas, so it needs the stylesheet like the editor does",
);
assert.ok(
  canvasPages.some((page) => page.includes("skill-studio/flow")),
  "the workflow editor renders it too",
);

for (const page of canvasPages) {
  const owning = routeLayouts(page).filter((layout) => readFileSync(layout, "utf8").includes(STYLESHEET));
  assert.ok(
    owning.length > 0,
    `${relative(process.cwd(), page)} renders a React Flow canvas but no layout on its route chain imports ${STYLESHEET}`,
  );
}

// One owner, not one per branch: a per-branch import is exactly how the sibling
// route was missed.
const layoutsWithImport = walk(APP)
  .filter((file) => /(^|\/)layout\.(tsx|ts|jsx|js)$/.test(file))
  .filter((file) => readFileSync(file, "utf8").includes(STYLESHEET));
assert.deepEqual(
  layoutsWithImport.map((file) => relative(APP, file)),
  ["(admin)/skill-studio/layout.tsx"],
  "the stylesheet is owned by the one layout that covers every canvas route",
);

// And nobody hand-patches the rule the stylesheet is there to provide.
// Comments are stripped first: explaining *why* the import exists is the point,
// re-declaring the library's own CSS is what must not happen.
function withoutComments(source: string): string {
  return source.replace(/\/\*[\s\S]*?\*\//g, " ").replace(/(^|[^:])\/\/.*$/gm, "$1");
}

for (const file of walk(SRC)) {
  if (!/\.(ts|tsx|css)$/.test(file)) continue;
  if (file.endsWith("workflow-v2-canvas-stylesheet.test.ts")) continue;
  const source = withoutComments(readFileSync(file, "utf8"));
  assert.equal(
    /transform-origin/.test(source) && /react-flow/.test(source),
    false,
    `${relative(process.cwd(), file)} re-states a React Flow rule instead of loading the library's stylesheet`,
  );
}

console.log("workflow-v2-canvas-stylesheet: ok");

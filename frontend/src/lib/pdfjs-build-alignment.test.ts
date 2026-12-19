/**
 * The pdfjs-dist build the 原文 workbench is wired to must not shadow webpack's
 * module wrapper bindings.
 *
 * `SourcePdfCanvas` renders through `react-pdf`, which imports `pdfjs-dist`, so
 * Next re-bundles whatever `pdfjs-dist` resolves to. Every *unminified* pdfjs
 * build is itself a webpack bundle and declares `var __webpack_exports__ = {}`
 * at top level. Webpack wraps modules as
 *   function (module, __webpack_exports__, __webpack_require__) { … }
 * and in development runs the body inside a strict-mode direct `eval`, where
 * that `var` hoists a new, still-undefined `__webpack_exports__` over the
 * parameter. Webpack's harmony header runs first and calls
 * `__webpack_require__.r(__webpack_exports__)` on it, so the page dies with
 * `TypeError: Object.defineProperty called on non-object` thrown from inside
 * pdf.mjs — observed with `legacy/build/pdf.mjs` *and* with `build/pdf.mjs`.
 * Minified builds have those locals renamed away and are safe.
 *
 * This is why the check below is on identifiers, not on a path or a build name:
 * `legacy/` was never the deciding factor.
 *
 * Scope note: this checks module resolution and source shape only. It proves the
 * app is wired to an artefact that cannot collide; it does not and cannot prove
 * the browser executes it, which needs a real browser.
 *
 * Run with: npx tsx src/lib/pdfjs-build-alignment.test.ts
 */
import assert from "node:assert/strict";
import { realpathSync, readFileSync, mkdtempSync, readdirSync, rmSync } from "node:fs";
import { execFileSync } from "node:child_process";
import { tmpdir } from "node:os";
import path from "node:path";
import { pdfDocumentOptions } from "./pdfjs-options";

const frontendRoot = path.resolve(__dirname, "../..");

// The real production config, called the way Next calls it — not a regex over
// the file, so a config that stops applying the alias at all also fails here.
const nextConfig = require(path.join(frontendRoot, "next.config.js"));
const resolved = nextConfig.webpack({ resolve: {} });
const apiEntry: string = resolved?.resolve?.alias?.["pdfjs-dist$"];

assert.ok(apiEntry, "next.config.js must pin how `pdfjs-dist` resolves");
const apiSource = readFileSync(apiEntry, "utf8");

// The actual defect: a top-level declaration that shadows the name webpack uses
// for the module's exports object. `__webpack_require__` is renamed by webpack
// (`__nested_webpack_require_*`), `__webpack_exports__` is not — so neither may
// be present at all.
for (const identifier of ["__webpack_exports__", "__webpack_require__"]) {
  assert.equal(
    apiSource.includes(identifier),
    false,
    `${path.basename(apiEntry)} declares \`${identifier}\`, which shadows webpack's module wrapper `
      + "and throws `Object.defineProperty called on non-object` in the browser",
  );
}

// …and it still has to be a usable pdf.js: react-pdf only touches these two.
for (const named of ["getDocument", "GlobalWorkerOptions"]) {
  assert.match(
    apiSource.slice(-4000),
    new RegExp(`\\b${named}\\b`),
    `the pinned pdfjs build must still export ${named}`,
  );
}

// The worker is a separate artefact and pdf.js refuses to pair mismatched ones.
const copyScript = readFileSync(path.join(frontendRoot, "scripts/copy-pdf-worker.mjs"), "utf8");
const workerSpecifier = copyScript.match(/require\.resolve\("([^"]+)"\)/)?.[1];
assert.ok(workerSpecifier, "copy-pdf-worker.mjs must resolve the worker from the pdfjs-dist package");
assert.equal(
  realpathSync(path.dirname(require.resolve(workerSpecifier))),
  realpathSync(path.dirname(apiEntry)),
  `the worker must come from the same pdfjs build as the API entry (${workerSpecifier})`,
);

// …and it must land where the workbench actually looks for it.
const publicWorkerPath = "public/pdfjs/pdf.worker.min.mjs";
assert.match(copyScript, /join\(process\.cwd\(\), "public", "pdfjs", "pdf\.worker\.min\.mjs"\)/);
const canvasSource = readFileSync(
  path.join(frontendRoot, "src/components/document-distillation/SourcePdfCanvas.tsx"),
  "utf8",
);
assert.match(
  canvasSource,
  /workerSrc = `\$\{basePath\}\/pdfjs\/pdf\.worker\.min\.mjs`/,
  `SourcePdfCanvas must load the worker copied to ${publicWorkerPath}`,
);

const localAssets = mkdtempSync(path.join(tmpdir(), "pdfjs-assets-"));
try {
  execFileSync(process.execPath, [path.join(frontendRoot, "scripts/copy-pdf-worker.mjs")], { cwd: localAssets });
  const installedMaps = path.join(path.dirname(apiEntry), "../cmaps");
  const copiedMaps = path.join(localAssets, "public/pdfjs/cmaps");
  assert.ok(readdirSync(installedMaps).some(name => name.endsWith(".bcmap")));
  assert.deepEqual(readdirSync(copiedMaps).sort(), readdirSync(installedMaps).sort());
  for (const name of readdirSync(installedMaps)) {
    assert.deepEqual(readFileSync(path.join(copiedMaps, name)), readFileSync(path.join(installedMaps, name)));
  }
} finally {
  rmSync(localAssets, { recursive: true, force: true });
}
const basePath = (process.env.NEXT_PUBLIC_BASE_PATH ?? "").replace(/\/$/, "");
assert.deepEqual(pdfDocumentOptions, {cMapUrl: `${basePath}/pdfjs/cmaps/`, cMapPacked: true});
assert.match(canvasSource, /options=\{pdfDocumentOptions\}/);
const citationCanvas = readFileSync(path.join(frontendRoot, "src/components/knowledge-sources/CitationPdfCanvas.tsx"), "utf8");
assert.match(citationCanvas, /getDocument\(\{url, \.\.\.pdfDocumentOptions\}\)/);

console.log("pdfjs build alignment: passed");

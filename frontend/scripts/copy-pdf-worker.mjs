import { copyFileSync, cpSync, mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);

// Must be the same build as the API entry `next.config.js` aliases `pdfjs-dist`
// to. pdf.js refuses to run an API and a worker that do not match, and the
// `legacy/` build additionally breaks under Next's browser bundling. The public
// path is unchanged: `SourcePdfCanvas` points `workerSrc` at `/pdfjs/pdf.worker.min.mjs`.
const workerSource = require.resolve("pdfjs-dist/build/pdf.worker.min.mjs");
const targetPath = join(process.cwd(), "public", "pdfjs", "pdf.worker.min.mjs");

mkdirSync(dirname(targetPath), { recursive: true });
copyFileSync(workerSource, targetPath);
cpSync(join(dirname(workerSource), "..", "cmaps"), join(dirname(targetPath), "cmaps"), { recursive: true });

process.stdout.write(`Copied pdf worker and packed CMaps to ${dirname(targetPath)}\n`);

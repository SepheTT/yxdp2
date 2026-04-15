import { copyFileSync, mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);

const workerSource = require.resolve("pdfjs-dist/legacy/build/pdf.worker.min.mjs");
const targetPath = join(process.cwd(), "public", "pdfjs", "pdf.worker.min.mjs");

mkdirSync(dirname(targetPath), { recursive: true });
copyFileSync(workerSource, targetPath);

process.stdout.write(`Copied pdf worker to ${targetPath}\n`);

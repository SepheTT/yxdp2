// Run from the worktree root. Dependencies are read from the main frontend;
// all generated files are confined to this worktree. The static fixture mounts
// production components directly; no auth bypass or product route is added.
import { createRequire } from "node:module";
import fs from "node:fs/promises";
import path from "node:path";
import { execFileSync } from "node:child_process";
const root = process.cwd();
const req = createRequire(path.join(root, "frontend/package.json"));
const { build } = req("esbuild");
const { chromium } = req("@playwright/test");
const output = path.join(root, ".codex-out/browser-preview");
const mount = path.join(root, "frontend/public/__brief-ui-qa");
const shots = path.join(root, "tasks/platform-capability/skill-brief/prompts/screenshots");
await fs.mkdir(output, { recursive: true });
await fs.mkdir(shots, { recursive: true });
await build({ entryPoints: [path.join(root, "tasks/platform-capability/skill-brief/prompts/brief-ui.browser.tsx")], bundle: true, outfile: path.join(output, "preview.js"), platform: "browser", nodePaths: [path.join(root, "frontend/node_modules")], jsx: "automatic", alias: { "@": path.join(root, "frontend/src") }, tsconfig: path.join(root, "frontend/tsconfig.json"), define: { "process.env.NODE_ENV": '"development"', "process.env.NEXT_PUBLIC_API_BASE_URL": '"/api/v1"' } });
execFileSync(process.execPath, [path.join(root, "frontend/node_modules/tailwindcss/lib/cli.js"), "-i", "src/app/globals.css", "-o", path.join(output, "preview.css")], { cwd: path.join(root, "frontend"), stdio: "pipe" });
await fs.writeFile(path.join(output, "index.html"), '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>需求卡 · 组件级预览</title><link rel="stylesheet" href="preview.css"><style>@font-face{font-family:SpaceGrotesk;src:url(/fonts/SpaceGrotesk-Variable.woff2)}:root{--font-space-grotesk:SpaceGrotesk}</style><div id="root"></div><script src="preview.js"></script></html>');
await fs.cp(path.join(root, "tasks/platform-capability/skill-brief/prototype"), path.join(output, "prototype"), { recursive: true });
// Expose only this task's scratch assets through the isolated dev server.
// EEXIST deliberately stops us from overwriting an unrelated public entry.
await fs.symlink(output, mount, "dir");
let browser;
const results = [];
try {
  browser = await chromium.launch({ channel: "chrome", headless: true });
  for (const [label, viewport] of [["desktop", { width: 1440, height: 1000 }], ["mobile", { width: 390, height: 844 }]]) {
    const page = await browser.newPage({ viewport });
    const errors = [];
    page.on("pageerror", e => errors.push(e.message));
    page.on("request", r => { if (r.method() !== "GET") errors.push(`unexpected write: ${r.method()} ${r.url()}`); });
    await page.goto("http://127.0.0.1:3200/__brief-ui-qa/index.html");
    await page.getByLabel("写下你的需求").waitFor();
    await page.evaluate(() => document.fonts.ready);
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth);
    if (overflow) throw new Error(`horizontal overflow at ${label}`);
    await page.screenshot({ path: path.join(shots, `brief-ui-${label}.png`), fullPage: true });
    await page.locator("summary").filter({ hasText: "仔细写是什么样子" }).click();
    await page.screenshot({ path: path.join(shots, `brief-ui-examples-${label}.png`), fullPage: true });
    // The production component appends and returns keyboard focus to writing.
    const before = await page.getByLabel("写下你的需求").inputValue();
    await page.getByRole("button", { name: "把详细范例插到文末" }).click();
    const after = await page.getByLabel("写下你的需求").inputValue();
    if (!after.startsWith(before + "\n\n")) throw new Error("insert replaced the user's writing");
    await page.getByLabel("写下你的需求").fill(before);
    await page.getByRole("button", { name: "整理需求，先核对" }).click();
    await page.getByRole("heading", { name: "核对你的要求" }).waitFor();
    await page.screenshot({ path: path.join(shots, `brief-ui-review-${label}.png`), fullPage: true });
    if (errors.length) throw new Error(errors.join("\n"));
    results.push({ label, viewport, horizontal_overflow: false, page_errors: 0, backend_writes: 0, insertion_preserves_text: true });
    await page.goto("http://127.0.0.1:3200/__brief-ui-qa/prototype/index.html");
    await page.locator("#objects label").first().waitFor();
    await page.screenshot({ path: path.join(shots, `prototype-${label}.png`), fullPage: true });
    await page.close();
  }
  await fs.writeFile(path.join(shots, "capture-results.json"), JSON.stringify({ mode: "real_components_with_fixture_props", browser: "chrome", headless: true, credentials_present: !!(process.env.STUDIO_USER && process.env.STUDIO_PASS), results }, null, 2) + "\n");
  console.log(JSON.stringify(results));
} catch (error) {
  await fs.writeFile(path.join(shots, "capture-results.json"), JSON.stringify({ status: "blocked", mode: "real_components_with_fixture_props", browser: "chrome", headless: true, credentials_present: !!(process.env.STUDIO_USER && process.env.STUDIO_PASS), screenshots_created: results.length > 0, reason: error.message.includes("SIGABRT") ? "Chrome exited with SIGABRT before opening a page" : error.name }, null, 2) + "\n");
  throw error;
} finally {
  await browser?.close();
  await fs.unlink(mount);
  await fs.rm(output, { recursive: true, force: true });
}

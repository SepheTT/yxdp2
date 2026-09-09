#!/usr/bin/env node
"use strict";

const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");

function arg(name) {
  const index = process.argv.indexOf(`--${name}`);
  if (index < 0 || index + 1 >= process.argv.length) throw new Error(`missing_argument:${name}`);
  return process.argv[index + 1];
}

function optionalArg(name) {
  const index = process.argv.indexOf(`--${name}`);
  return index < 0 || index + 1 >= process.argv.length ? null : process.argv[index + 1];
}

async function main() {
  const baseUrl = arg("base-url").replace(/\/$/, "");
  const sessionId = arg("session-id");
  const expectedQuestion = arg("expected-question");
  const expectedStatus = optionalArg("expected-status");
  const expectedMessage = optionalArg("expected-message");
  const label = arg("label");
  const evidenceDir = path.resolve(arg("evidence-dir"));
  const chromePath = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
  const options = { headless: true };
  if (fs.existsSync(chromePath)) options.executablePath = chromePath;
  const browser = await chromium.launch(options);
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
  const page = await context.newPage();
  const historyResponses = [];
  const pageErrors = [];
  page.on("pageerror", (error) => pageErrors.push(String(error)));
  page.on("response", async (response) => {
    if (response.request().method() !== "GET" || !response.url().includes(`/api/v1/chat/sessions/${sessionId}`)) return;
    try { historyResponses.push({ status: response.status(), body: await response.json() }); } catch {}
  });
  try {
    await page.goto(`${baseUrl}/chat/${encodeURIComponent(sessionId)}`, { waitUntil: "domcontentloaded", timeout: 120_000 });
    await page.getByText(expectedQuestion, { exact: true }).waitFor({ state: "visible", timeout: 120_000 });
    const publication = page.locator('[data-testid="controlled-source-excerpt-publication"]');
    await publication.waitFor({ state: "visible", timeout: 120_000 });
    const observedStatus = await publication.getAttribute("data-publication-status");
    const observedText = (await publication.innerText()).trim();
    if (expectedStatus && observedStatus !== expectedStatus) {
      throw new Error(`terminal_status_mismatch:${observedStatus}:${expectedStatus}`);
    }
    if (expectedMessage && !observedText.includes(expectedMessage)) {
      throw new Error("terminal_message_not_visible");
    }
    const result = {
      classification: "actual ChatView persisted terminal load; no message submission",
      session_id: sessionId,
      expected_question: expectedQuestion,
      checks: {
        question_visible: true,
        controlled_terminal_visible: true,
        expected_status_matches: !expectedStatus || observedStatus === expectedStatus,
        expected_message_visible: !expectedMessage || observedText.includes(expectedMessage),
        controlled_output_mode_selector_visible: await page.locator('[data-testid="controlled-output-mode-selector"]').isVisible(),
        history_request_observed: historyResponses.some((item) => item.status === 200),
        page_has_no_runtime_error: pageErrors.length === 0,
      },
      observed_status: observedStatus,
      observed_text: observedText,
      history_responses: historyResponses,
      page_errors: pageErrors,
    };
    fs.mkdirSync(path.join(evidenceDir, "frontend"), { recursive: true });
    fs.writeFileSync(path.join(evidenceDir, "frontend", `${label}.json`), `${JSON.stringify(result, null, 2)}\n`, "utf8");
    await page.screenshot({ path: path.join(evidenceDir, "frontend", `${label}.png`), fullPage: true });
    if (!Object.values(result.checks).every(Boolean)) throw new Error("terminal_load_probe_failed");
    process.stdout.write(`${JSON.stringify(result)}\n`);
  } finally {
    await context.close();
    await browser.close();
  }
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});

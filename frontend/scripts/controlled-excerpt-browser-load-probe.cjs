#!/usr/bin/env node
"use strict";

const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");

function arg(name, required = true) {
  const index = process.argv.indexOf(`--${name}`);
  if (index < 0 || index + 1 >= process.argv.length) {
    if (required) throw new Error(`missing_argument:${name}`);
    return "";
  }
  return process.argv[index + 1];
}

function writeJson(filePath, value) {
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  fs.writeFileSync(filePath, `${JSON.stringify(value, null, 2)}\n`, "utf8");
}

async function main() {
  const baseUrl = arg("base-url").replace(/\/$/, "");
  const sessionId = arg("session-id");
  const messageId = arg("message-id");
  const label = arg("label");
  const evidenceDir = path.resolve(arg("evidence-dir"));
  const expectedText = arg("expected-text", false);
  const publicationMode = arg("publication-mode", false);
  const chromePath = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
  const launchOptions = { headless: true };
  if (fs.existsSync(chromePath)) launchOptions.executablePath = chromePath;

  const browser = await chromium.launch(launchOptions);
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, acceptDownloads: true });
  const page = await context.newPage();
  const historyResponses = [];
  const pageErrors = [];
  page.on("pageerror", (error) => pageErrors.push(String(error)));
  page.on("response", async (response) => {
    if (response.request().method() !== "GET" || !response.url().includes(`/api/v1/chat/sessions/${sessionId}`)) return;
    try { historyResponses.push({ status: response.status(), body: await response.json() }); } catch {}
  });

  try {
    await page.goto(`${baseUrl}/chat/${encodeURIComponent(sessionId)}`, {
      waitUntil: "domcontentloaded",
      timeout: 120_000,
    });
    const explanationMode = publicationMode
      ? publicationMode === "controlled_limited_source_explanation"
      : label.includes("explanation");
    const publicationTestId = explanationMode
      ? "controlled-source-explanation-publication"
      : "controlled-source-excerpt-publication";
    const selector = `[data-testid="${publicationTestId}"][data-controlled-message-id="${messageId}"]`;
    await page.locator(selector).waitFor({ state: "visible", timeout: 120_000 });
    const publication = page.locator(selector);
    const answerCard = publication.locator("..");
    const outputModeSelector = page.locator('[data-testid="controlled-output-mode-selector"]');
    const feedbackBar = answerCard.locator('[data-testid="document-answer-feedback"]');
    const feedbackButton = answerCard.getByRole("button", { name: "这条回答正确", exact: true });
    const activeFeedbackButton = answerCard.getByRole("button", { name: "取消正确反馈", exact: true });
    const exportButton = answerCard.getByRole("button", { name: "导出已发布版本", exact: true });
    const excerpts = [];
    const units = publication.locator(
      explanationMode
        ? '[data-testid="controlled-source-explanation-evidence"]'
        : '[data-testid="controlled-source-excerpt-unit"]',
    );
    for (let index = 0; index < await units.count(); index += 1) {
      const unit = units.nth(index);
      const text = explanationMode
        ? unit.locator("pre")
        : unit.locator('[data-testid="controlled-source-excerpt-text"]');
      excerpts.push({
        text: await text.textContent(),
        content_hash: await text.getAttribute("data-content-hash"),
        source_ref: await unit.getAttribute("data-source-ref"),
        active_markup_descendants: await text.locator("a,img,blockquote,script,style,iframe,object,embed").count(),
      });
    }
    const segments = explanationMode
      ? await publication.locator('[data-testid="controlled-source-explanation-segment"]').allTextContents()
      : [];
    const feedbackResponses = [];
    page.on("response", async (response) => {
      if (response.request().method() !== "PUT" || !response.url().includes("/document-feedback")) return;
      try { feedbackResponses.push({ status: response.status(), body: await response.json() }); } catch {}
    });
    const feedbackAlreadySaved = await activeFeedbackButton.isVisible();
    if (!feedbackAlreadySaved) {
      await feedbackButton.click();
      await activeFeedbackButton.waitFor({ state: "visible", timeout: 30_000 });
    }
    const downloadPromise = page.waitForEvent("download", { timeout: 30_000 });
    await exportButton.click();
    const download = await downloadPromise;
    const exportPath = path.join(evidenceDir, "frontend", `${label}-page-export.txt`);
    await download.saveAs(exportPath);
    const exportedText = fs.readFileSync(exportPath, "utf8");
    const result = {
      classification: "actual ChatView persisted-message load; no message submission",
      session_id: sessionId,
      message_id: messageId,
      publication_hash: await publication.getAttribute("data-publication-hash"),
      template_version: await publication.getAttribute("data-template-version"),
      body_text: await publication.textContent(),
      excerpts,
      segments,
      checks: {
        persisted_publication_loaded: true,
        no_message_posted_by_probe: true,
        expected_text_visible: expectedText ? excerpts.some((item) => String(item.text || "").includes(expectedText)) : true,
        source_text_remains_literal: excerpts.every((item) => item.active_markup_descendants === 0),
        history_request_observed: historyResponses.some((item) => item.status === 200),
        page_has_no_runtime_error: pageErrors.length === 0,
        controlled_output_mode_selector_visible: await outputModeSelector.isVisible(),
        feedback_controls_visible: await feedbackBar.isVisible() && await exportButton.isVisible(),
        page_feedback_saved: feedbackAlreadySaved || feedbackResponses.some((item) => item.status === 200),
        page_export_matches_publication: exportedText === String(
          (
            historyResponses.at(-1)?.body?.messages
            || historyResponses.at(-1)?.body?.data?.messages
            || historyResponses.at(-1)?.body?.result?.messages
            || []
          ).find((item) => item.id === messageId)?.content || "",
        ),
      },
      feedback_responses: feedbackResponses,
      feedback_already_saved: feedbackAlreadySaved,
      history_responses: historyResponses,
      page_errors: pageErrors,
    };
    writeJson(path.join(evidenceDir, "frontend", `${label}.json`), result);
    await page.screenshot({ path: path.join(evidenceDir, "frontend", `${label}.png`), fullPage: true });
    if (!Object.values(result.checks).every(Boolean)) {
      throw new Error(`load_probe_checks_failed:${Object.entries(result.checks).filter(([, value]) => !value).map(([key]) => key).join(",")}`);
    }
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

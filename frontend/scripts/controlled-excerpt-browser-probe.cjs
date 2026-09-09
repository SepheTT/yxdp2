#!/usr/bin/env node
"use strict";

const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");

function arg(name) {
  const index = process.argv.indexOf(`--${name}`);
  if (index < 0 || index + 1 >= process.argv.length) {
    throw new Error(`missing_argument:${name}`);
  }
  return process.argv[index + 1];
}

function writeJson(filePath, value) {
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  fs.writeFileSync(filePath, `${JSON.stringify(value, null, 2)}\n`, "utf8");
}

async function responseBody(response) {
  try {
    return await response.text();
  } catch (error) {
    return JSON.stringify({ capture_error: String(error) });
  }
}

function historyMessages(value) {
  if (Array.isArray(value?.messages)) return value.messages;
  if (Array.isArray(value?.data?.messages)) return value.data.messages;
  return [];
}

async function main() {
  const baseUrl = arg("base-url").replace(/\/$/, "");
  const sessionId = arg("session-id");
  const evidenceDir = path.resolve(arg("evidence-dir"));
  const expectedText = arg("expected-text");
  const question = arg("question");
  const chromePath = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
  const launchOptions = { headless: true };
  if (fs.existsSync(chromePath)) launchOptions.executablePath = chromePath;

  const browser = await chromium.launch(launchOptions);
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
  const page = await context.newPage();
  const consoleMessages = [];
  const pageErrors = [];
  const historyResponses = [];
  let messageRequestStartedAt = 0;
  let messageRequestBody = null;
  let messageResponse = null;
  let navigationCount = 0;
  let postReadyNavigationCount = 0;
  let initialPageReady = false;

  page.on("console", (message) => consoleMessages.push({ type: message.type(), text: message.text() }));
  page.on("pageerror", (error) => pageErrors.push(String(error)));
  page.on("framenavigated", (frame) => {
    if (frame === page.mainFrame()) {
      navigationCount += 1;
      if (initialPageReady) postReadyNavigationCount += 1;
    }
  });
  page.on("request", (request) => {
    if (
      request.method() === "POST"
      && request.url().includes(`/api/v1/chat/sessions/${sessionId}/messages`)
    ) {
      messageRequestStartedAt = Date.now();
      try {
        messageRequestBody = request.postDataJSON();
      } catch {
        messageRequestBody = request.postData();
      }
    }
  });
  page.on("response", async (response) => {
    const request = response.request();
    const url = response.url();
    if (
      request.method() === "GET"
      && url.includes(`/api/v1/chat/sessions/${sessionId}`)
      && !url.includes("/lifecycle-operations/")
    ) {
      const raw = await responseBody(response);
      let body = null;
      try { body = JSON.parse(raw); } catch { body = { raw }; }
      historyResponses.push({
        received_at_ms: Date.now(),
        after_message_request: messageRequestStartedAt > 0,
        status: response.status(),
        url,
        body,
      });
    }
  });

  try {
    await page.goto(`${baseUrl}/chat/${encodeURIComponent(sessionId)}`, {
      waitUntil: "domcontentloaded",
      timeout: 120_000,
    });
    await page.getByRole("textbox", { name: "消息" }).waitFor({ state: "visible", timeout: 120_000 });
    initialPageReady = true;
    const publicationSelector = '[data-testid="controlled-source-excerpt-publication"]';
    const publicationCountBeforeSubmit = await page.locator(publicationSelector).count();
    await page.getByRole("textbox", { name: "消息" }).fill(question);

    const responsePromise = page.waitForResponse((response) => (
      response.request().method() === "POST"
      && response.url().includes(`/api/v1/chat/sessions/${sessionId}/messages`)
    ), { timeout: 180_000 });
    await page.getByRole("button", { name: "发送消息" }).click();
    const response = await responsePromise;
    const rawSse = await responseBody(response);
    messageResponse = { status: response.status(), url: response.url(), raw_sse: rawSse };

    await page.waitForFunction(
      ({ selector, before }) => document.querySelectorAll(selector).length > before,
      { selector: publicationSelector, before: publicationCountBeforeSubmit },
      { timeout: 180_000 },
    );
    const publication = page.locator(publicationSelector).last();
    const domMessageId = await publication.getAttribute("data-controlled-message-id");
    const domPublicationHash = await publication.getAttribute("data-publication-hash");
    const domTemplateVersion = await publication.getAttribute("data-template-version");
    const unitNodes = publication.locator('[data-testid="controlled-source-excerpt-unit"]');
    const excerptCount = await unitNodes.count();
    const domExcerpts = [];
    for (let index = 0; index < excerptCount; index += 1) {
      const unit = unitNodes.nth(index);
      const node = unit.locator('[data-testid="controlled-source-excerpt-text"]');
      domExcerpts.push({
        text: await node.textContent(),
        content_hash: await node.getAttribute("data-content-hash"),
        source_ref: await unit.getAttribute("data-source-ref"),
        document_id: await unit.getAttribute("data-document-id"),
        parse_run_id: await unit.getAttribute("data-parse-run-id"),
        projection_id: await unit.getAttribute("data-projection-id"),
        locator: await unit.getAttribute("data-source-locator"),
        active_markup_descendants: await node.locator("a,img,blockquote,script,style,iframe,object,embed").count(),
      });
    }

    await page.waitForFunction(
      ({ sid, mid }) => {
        const target = document.querySelector(
          `[data-testid="controlled-source-excerpt-publication"][data-controlled-message-id="${CSS.escape(mid)}"]`,
        );
        return Boolean(target && sid && mid);
      },
      { sid: sessionId, mid: domMessageId },
      { timeout: 10_000 },
    );

    const deadline = Date.now() + 15_000;
    let selectedHistory = null;
    while (Date.now() < deadline && !selectedHistory) {
      selectedHistory = [...historyResponses].reverse().find((item) => {
        if (!item.after_message_request || item.status !== 200) return false;
        return historyMessages(item.body).some((message) => (
          message.id === domMessageId
          && message.controlledExcerptMessageId === domMessageId
          && message.controlledExcerptPublication?.publication_hash === domPublicationHash
        ));
      }) || null;
      if (!selectedHistory) await page.waitForTimeout(100);
    }
    if (!selectedHistory) throw new Error("frontend_terminal_history_with_publication_not_observed");
    const historyMessage = historyMessages(selectedHistory.body).find((message) => message.id === domMessageId);
    const historyPublication = historyMessage.controlledExcerptPublication;
    const historyExcerpts = historyPublication.excerpts || [];
    const checks = {
      message_post_succeeded: messageResponse.status === 200,
      no_manual_refresh_or_second_navigation: postReadyNavigationCount === 0,
      terminal_history_requested_after_message: Boolean(selectedHistory.after_message_request),
      persisted_message_identity_replaced_stream_identity: Boolean(domMessageId) && historyMessage.id === domMessageId,
      publication_hash_matches_history: domPublicationHash === historyPublication.publication_hash,
      template_version_matches_history: domTemplateVersion === historyPublication.template_version,
      excerpt_count_and_order_match_history: domExcerpts.length === historyExcerpts.length
        && domExcerpts.every((entry, index) => entry.text === historyExcerpts[index].text),
      excerpt_hashes_match_history: domExcerpts.every((entry, index) => entry.content_hash === historyExcerpts[index].content_hash),
      source_identity_and_order_match_history: domExcerpts.every((entry, index) => {
        const source = (historyPublication.sources || [])[index] || {};
        return entry.source_ref === source.source_ref
          && entry.document_id === source.document_id
          && entry.parse_run_id === source.parse_run_id
          && entry.projection_id === source.projection_id
          && entry.locator === source.locator;
      }),
      expected_text_is_visible: domExcerpts.some((entry) => String(entry.text || "").includes(expectedText)),
      source_text_remains_literal: domExcerpts.every((entry) => entry.active_markup_descendants === 0),
      controlled_publication_owned_by_same_message: historyMessage.controlledExcerptMessageId === historyMessage.id,
      body_matches_persisted_message: historyMessage.content === historyPublication.body_markdown,
    };
    const result = {
      classification: "actual ChatView browser E-controlled; deterministic local provider",
      no_manual_refresh: true,
      session_id: sessionId,
      request: messageRequestBody,
      response_status: messageResponse.status,
      dom: {
        message_id: domMessageId,
        publication_hash: domPublicationHash,
        template_version: domTemplateVersion,
        excerpts: domExcerpts,
      },
      selected_history_received_at_ms: selectedHistory.received_at_ms,
      navigation_count: navigationCount,
      post_ready_navigation_count: postReadyNavigationCount,
      publication_count_before_submit: publicationCountBeforeSubmit,
      checks,
      page_errors: pageErrors,
      console_errors: consoleMessages.filter((entry) => entry.type === "error"),
    };
    writeJson(path.join(evidenceDir, "frontend", "browser-probe.json"), result);
    writeJson(path.join(evidenceDir, "frontend", "browser-history-response.json"), selectedHistory);
    fs.writeFileSync(path.join(evidenceDir, "frontend", "browser-network-sse.txt"), rawSse, "utf8");
    await page.screenshot({
      path: path.join(evidenceDir, "frontend", "controlled-excerpt-chatview.png"),
      fullPage: true,
    });
    if (!Object.values(checks).every(Boolean)) {
      throw new Error(`browser_checks_failed:${Object.entries(checks).filter(([, value]) => !value).map(([key]) => key).join(",")}`);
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

#!/usr/bin/env python3
"""Live document artifact UX smoke.

This focused smoke creates real chat sessions through the frontend and checks
the narrow C3 user experience:

- Default Agent opens a live document draft panel while generating.
- Draft content grows before finalization.
- Finish switches to a persisted document.v1 rich artifact.
- If the user closes the live panel, later delta/finish events do not reopen it;
  the final result card remains manually reachable.

Default mode is non-mutating and prints the planned config. Use --execute to
create real local chat sessions.
"""
from __future__ import annotations

import argparse
import json
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"


DEFAULT_PROMPT = (
    "请生成一份 500-700 字的药师交接报告，包含背景、用药分类、风险点、核对清单和后续行动。"
    "生成过程中请在 Artifact 面板里持续展示实时草稿，聊天里最后只保留短摘要。"
)


@dataclass(frozen=True)
class LiveUxScenario:
    scenario_id: str
    mode: str
    prompt: str


SCENARIOS: tuple[LiveUxScenario, ...] = (
    LiveUxScenario(
        scenario_id="live_document_auto_open",
        mode="auto_open",
        prompt=DEFAULT_PROMPT,
    ),
    LiveUxScenario(
        scenario_id="live_document_user_close",
        mode="user_close",
        prompt=DEFAULT_PROMPT,
    ),
)


NODE_RUNNER = r"""
const fs = require("fs");
const path = require("path");
const { chromium } = require("playwright");

const configPath = process.argv[1];
if (!configPath) throw new Error("missing config path");
const config = JSON.parse(fs.readFileSync(configPath, "utf8"));

const VIEWPORTS = {
  desktop: { width: 1440, height: 900 },
  mobile: { width: 390, height: 844 },
};

async function createSession(scenarioId) {
  const response = await fetch(`${config.apiBase.replace(/\/$/, "")}/chat/sessions`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-User-Id": config.userId || "default",
    },
    body: JSON.stringify({ title: `Live document UX smoke: ${scenarioId}` }),
  });
  if (!response.ok) {
    throw new Error(`session create failed ${response.status}: ${await response.text()}`);
  }
  const payload = await response.json();
  if (!payload.session_id) throw new Error(`session create missing session_id: ${JSON.stringify(payload)}`);
  return String(payload.session_id);
}

async function livePanelTextLength(page) {
  const text = await page.locator('[data-testid="artifact-panel"][data-live-preview-id]').first().innerText().catch(() => "");
  return text.length;
}

async function waitForTextLength(page, minLength, timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  let lastLength = 0;
  while (Date.now() < deadline) {
    lastLength = await livePanelTextLength(page);
    if (lastLength >= minLength) return { ok: true, length: lastLength };
    await page.waitForTimeout(300);
  }
  return { ok: false, length: lastLength };
}

async function waitForNoPanel(page, timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const count = await page.locator('[data-testid="artifact-panel"]').count().catch(() => 0);
    if (count === 0) return true;
    await page.waitForTimeout(250);
  }
  return false;
}

async function clickClosePanel(page) {
  const closeButton = page.getByRole("button", { name: "Close" }).last();
  if (await closeButton.count() > 0 && await closeButton.isVisible().catch(() => false)) {
    await closeButton.click();
    return true;
  }
  return false;
}

async function openFinalResultCard(page) {
  const card = page.locator('[data-testid="rich-artifact-action-chip"][data-rich-artifact-surface="document"]').last();
  await card.waitFor({ state: "visible", timeout: config.timeoutMs });
  await card.click();
}

async function inspectScenario(browser, scenario, viewportName) {
  const viewport = VIEWPORTS[viewportName];
  const context = await browser.newContext({ viewport, acceptDownloads: true });
  await context.addInitScript((userId) => {
    window.localStorage.setItem("user_id", userId);
  }, config.userId || "default");
  const page = await context.newPage();
  const sessionId = await createSession(scenario.scenario_id);
  const url = `${config.frontendBase.replace(/\/$/, "")}/chat/${sessionId}`;
  const screenshotBase = `${scenario.scenario_id}-${viewportName}`;
  const result = {
    scenario_id: scenario.scenario_id,
    mode: scenario.mode,
    viewport: viewportName,
    session_id: sessionId,
    url,
    live_panel_opened: false,
    live_status: "",
    initial_live_chars: 0,
    grown_live_chars: 0,
    growth_delta: 0,
    live_content_grew: false,
    live_content_visible: false,
    user_close_clicked: null,
    panel_stayed_closed_after_finish: null,
    final_result_card_visible: false,
    final_renderer: null,
    final_renderer_visible: false,
    screenshots: {},
    passed: false,
    reason: "",
  };
  try {
    await page.goto(url, { waitUntil: "domcontentloaded", timeout: config.timeoutMs });
    await page.waitForLoadState("networkidle", { timeout: 12000 }).catch(() => {});
    await page.getByPlaceholder("输入消息，或先引用资料/插入能力提示...").fill(scenario.prompt);
    await page.getByRole("button", { name: "发送" }).click();

    const livePanel = page.locator('[data-testid="artifact-panel"][data-live-preview-id]').first();
    await livePanel.waitFor({ state: "visible", timeout: config.timeoutMs });
    result.live_panel_opened = true;
    result.live_status = await livePanel.getAttribute("data-live-status") || "";
    result.initial_live_chars = await livePanelTextLength(page);
    await page.screenshot({ path: path.join(config.outputDir, `${screenshotBase}-live-start.png`), fullPage: true });
    result.screenshots.live_start = path.join(config.outputDir, `${screenshotBase}-live-start.png`);

    const growth = await waitForTextLength(page, config.minLiveChars, config.timeoutMs);
    result.grown_live_chars = growth.length;
    result.live_content_visible = growth.ok;
    result.growth_delta = Math.max(0, growth.length - result.initial_live_chars);
    result.live_content_grew = growth.ok && result.growth_delta >= config.minGrowthChars;
    await page.screenshot({ path: path.join(config.outputDir, `${screenshotBase}-live-grown.png`), fullPage: true });
    result.screenshots.live_grown = path.join(config.outputDir, `${screenshotBase}-live-grown.png`);

    if (scenario.mode === "user_close") {
      result.user_close_clicked = await clickClosePanel(page);
      await waitForNoPanel(page, 5000);
      await page.locator('[data-testid="rich-artifact-action-chip"][data-rich-artifact-surface="document"]').last()
        .waitFor({ state: "visible", timeout: config.timeoutMs });
      result.final_result_card_visible = true;
      result.panel_stayed_closed_after_finish = await waitForNoPanel(page, 2000);
      await page.screenshot({ path: path.join(config.outputDir, `${screenshotBase}-after-close-final.png`), fullPage: true });
      result.screenshots.after_close_final = path.join(config.outputDir, `${screenshotBase}-after-close-final.png`);
      await openFinalResultCard(page);
    } else {
      const finalPanel = page.locator('[data-testid="artifact-panel"][data-rich-artifact-renderer="document.v1"]').first();
      await finalPanel.waitFor({ state: "visible", timeout: config.timeoutMs });
    }

    const renderer = page.locator('[data-rich-artifact-renderer="document.v1"]').first();
    await renderer.waitFor({ state: "visible", timeout: config.timeoutMs });
    result.final_renderer = "document.v1";
    result.final_renderer_visible = true;
    await page.screenshot({ path: path.join(config.outputDir, `${screenshotBase}-final.png`), fullPage: true });
    result.screenshots.final = path.join(config.outputDir, `${screenshotBase}-final.png`);

    const userCloseOk = scenario.mode !== "user_close"
      || (result.user_close_clicked === true && result.panel_stayed_closed_after_finish === true && result.final_result_card_visible === true);
    result.passed = result.live_panel_opened && result.live_content_visible && result.live_content_grew && result.final_renderer_visible && userCloseOk;
    result.reason = result.passed
      ? "live draft opened, visible content reached threshold, and final persisted document was reachable"
      : `live_panel=${result.live_panel_opened}; visible=${result.live_content_visible}; grew=${result.live_content_grew}; growth_delta=${result.growth_delta}; final=${result.final_renderer_visible}; userCloseOk=${userCloseOk}`;
  } catch (error) {
    result.reason = `${error && error.name ? error.name : "Error"}: ${error && error.message ? error.message : String(error)}`;
    await page.screenshot({ path: path.join(config.outputDir, `${screenshotBase}-error.png`), fullPage: true }).catch(() => {});
    result.screenshots.error = path.join(config.outputDir, `${screenshotBase}-error.png`);
  } finally {
    await context.close();
  }
  return result;
}

(async () => {
  fs.mkdirSync(config.outputDir, { recursive: true });
  const browser = await chromium.launch({ headless: !config.headed });
  const results = [];
  try {
    for (const scenario of config.scenarios) {
      for (const viewport of config.viewports) {
        console.error(`[rich-live-ux] ${scenario.scenario_id} ${viewport}`);
        results.push(await inspectScenario(browser, scenario, viewport));
      }
    }
  } finally {
    await browser.close();
  }
  const report = {
    schema_version: "yxdp2.rich_document_live_ux_smoke.v1",
    generated_at: new Date().toISOString(),
    frontend_base: config.frontendBase,
    api_base: config.apiBase,
    result_count: results.length,
    passed_count: results.filter((item) => item.passed).length,
    screenshot_dir: config.outputDir,
    results,
  };
  fs.writeFileSync(config.reportPath, JSON.stringify(report, null, 2) + "\n");
  console.log(JSON.stringify(report, null, 2));
  process.exit(results.every((item) => item.passed) ? 0 : 2);
})().catch((error) => {
  console.error(error);
  process.exit(1);
});
"""


def selected_scenarios(ids: list[str]) -> list[LiveUxScenario]:
    if not ids:
        return list(SCENARIOS)
    by_id = {scenario.scenario_id: scenario for scenario in SCENARIOS}
    missing = [item for item in ids if item not in by_id]
    if missing:
        raise SystemExit(f"unknown scenario id(s): {', '.join(missing)}")
    return [by_id[item] for item in ids]


def build_config(
    *,
    output_dir: Path,
    api_base: str,
    frontend_base: str,
    user_id: str,
    viewports: list[str],
    scenarios: list[str],
    timeout_ms: int,
    min_live_chars: int,
    min_growth_chars: int,
    headed: bool,
) -> dict[str, Any]:
    output_dir = output_dir.resolve()
    return {
        "schemaVersion": "yxdp2.rich_document_live_ux_smoke.config.v1",
        "apiBase": api_base.rstrip("/"),
        "frontendBase": frontend_base.rstrip("/"),
        "userId": user_id,
        "outputDir": str(output_dir),
        "reportPath": str(output_dir / "rich-document-live-ux-smoke-report.json"),
        "timeoutMs": timeout_ms,
        "minLiveChars": min_live_chars,
        "minGrowthChars": min_growth_chars,
        "headed": headed,
        "viewports": viewports,
        "scenarios": [scenario.__dict__ for scenario in selected_scenarios(scenarios)],
    }


def run_playwright(config: dict[str, Any]) -> int:
    output_dir = Path(config["outputDir"])
    output_dir.mkdir(parents=True, exist_ok=True)
    config_path = output_dir / "rich-document-live-ux-smoke-config.json"
    config_path.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    process = subprocess.run(
        ["node", "-e", NODE_RUNNER, str(config_path)],
        cwd=str(FRONTEND),
        text=True,
    )
    return process.returncode


def build_dry_report(config: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": "yxdp2.rich_document_live_ux_smoke.plan.v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "target_count": len(config["scenarios"]),
        "viewport_count": len(config["viewports"]),
        "targets": config["scenarios"],
        "output_dir": config["outputDir"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", default="/tmp/yxdp2-rich-document-live-ux-smoke")
    parser.add_argument("--api-base", default="http://127.0.0.1:8000/api/v1")
    parser.add_argument("--frontend-base", default="http://127.0.0.1:3000")
    parser.add_argument("--user-id", default="default")
    parser.add_argument("--scenario", action="append", default=[], help="Scenario id to run; repeatable")
    parser.add_argument("--viewport", action="append", choices=["desktop", "mobile"], default=[], help="Viewport to capture; repeatable")
    parser.add_argument("--timeout-ms", type=int, default=90000)
    parser.add_argument("--min-live-chars", type=int, default=400)
    parser.add_argument("--min-growth-chars", type=int, default=100)
    parser.add_argument("--headed", action="store_true")
    parser.add_argument("--execute", action="store_true", help="Create real chat sessions through the frontend")
    parser.add_argument("--require-passed", action="store_true", help="Exit non-zero if any live UX check fails")
    args = parser.parse_args()

    viewports = args.viewport or ["desktop"]
    config = build_config(
        output_dir=Path(args.output_dir),
        api_base=args.api_base,
        frontend_base=args.frontend_base,
        user_id=args.user_id,
        viewports=viewports,
        scenarios=args.scenario,
        timeout_ms=args.timeout_ms,
        min_live_chars=args.min_live_chars,
        min_growth_chars=args.min_growth_chars,
        headed=args.headed,
    )

    if not args.execute:
        print(json.dumps(build_dry_report(config), ensure_ascii=False, indent=2))
        return 0

    code = run_playwright(config)
    if args.require_passed and code != 0:
        return code
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

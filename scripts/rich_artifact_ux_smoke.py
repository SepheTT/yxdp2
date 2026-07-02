#!/usr/bin/env python3
"""Rich artifact UX screenshot smoke.

This script is intentionally a second-stage check after
`rich_artifact_adoption_smoke.py`: it does not create chat runs. It reads an
existing adoption report, opens each recorded chat session in the real frontend,
captures desktop/mobile screenshots, and verifies that the expected rich
artifact renderer is reachable while internal sidecars stay hidden.

Example:
    python3 scripts/rich_artifact_adoption_smoke.py --execute \
      --output /tmp/yxdp2-rich-artifact-adoption-smoke.json --require-passed

    python3 scripts/rich_artifact_ux_smoke.py \
      --adoption-report /tmp/yxdp2-rich-artifact-adoption-smoke.json \
      --output-dir /tmp/yxdp2-rich-artifact-ux-smoke \
      --require-passed
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"


@dataclass(frozen=True)
class UxTarget:
    scenario_id: str
    session_id: str
    expected_surface: str | None
    expected_renderer: str | None
    status: str
    passed_adoption: bool


NODE_RUNNER = r"""
const fs = require("fs");
const path = require("path");
const { chromium } = require("playwright");

const configPath = process.argv[1];
if (!configPath) {
  throw new Error("missing config path");
}
const config = JSON.parse(fs.readFileSync(configPath, "utf8"));

const VIEWPORTS = {
  desktop: { width: 1440, height: 900 },
  mobile: { width: 390, height: 844 },
};

function labelsForSurface(surface) {
  if (surface === "table") return ["表格", "清单", "列表", "Artifact"];
  if (surface === "chart") return ["图表", "统计", "占比", "Artifact"];
  if (surface === "document") return ["文档", "报告", "Artifact"];
  if (surface === "file") return ["CSV", "明细", "原始文件", "文件 Artifact", "Artifact"];
  return [];
}

async function clickCandidate(page, surface) {
  if (surface) {
    const stableButtons = page.locator(`[data-testid="rich-artifact-action-chip"][data-rich-artifact-surface="${surface}"]`);
    const stableCount = await stableButtons.count();
    for (let index = 0; index < stableCount; index += 1) {
      const button = stableButtons.nth(index);
      if (!(await button.isVisible().catch(() => false))) continue;
      const text = (await button.innerText().catch(() => "")).trim();
      await button.click();
      return { clicked: true, text, selector: "data-testid" };
    }
  }
  for (const label of labelsForSurface(surface)) {
    const buttons = page.getByRole("button").filter({ hasText: label });
    const count = await buttons.count();
    for (let index = 0; index < count; index += 1) {
      const button = buttons.nth(index);
      if (!(await button.isVisible().catch(() => false))) continue;
      const text = (await button.innerText().catch(() => "")).trim();
      if (!text || /发送|停止|取消|关闭|新建|会话文件/.test(text)) continue;
      await button.click();
      return { clicked: true, text, selector: "role-text" };
    }
  }
  return { clicked: false, text: "", selector: "" };
}

async function inspectTarget(browser, target, viewportName) {
  const viewport = VIEWPORTS[viewportName];
  const context = await browser.newContext({ viewport, acceptDownloads: true });
  await context.addInitScript((userId) => {
    window.localStorage.setItem("user_id", userId);
  }, config.userId || "default");
  const page = await context.newPage();
  const url = `${config.frontendBase.replace(/\/$/, "")}/chat/${target.session_id}`;
  const screenshotPath = path.join(config.outputDir, `${target.scenario_id}-${viewportName}.png`);
  const result = {
    scenario_id: target.scenario_id,
    session_id: target.session_id,
    viewport: viewportName,
    url,
    screenshot_path: screenshotPath,
    expected_renderer: target.expected_renderer,
    renderer: null,
    clicked: false,
    clicked_text: "",
    clicked_selector: "",
    download_tested: false,
    download_filename: "",
    download_passed: null,
    sidecar_visible: false,
    passed: false,
    reason: "",
  };
  try {
    await page.goto(url, { waitUntil: "domcontentloaded", timeout: config.timeoutMs });
    await page.waitForLoadState("networkidle", { timeout: 12000 }).catch(() => {});
    await page.waitForTimeout(800);

    let renderer = page.locator("[data-rich-artifact-renderer]").first();
    if (target.expected_renderer && await renderer.count() === 0) {
      const clicked = await clickCandidate(page, target.expected_surface);
      result.clicked = clicked.clicked;
      result.clicked_text = clicked.text;
      result.clicked_selector = clicked.selector;
      await page.waitForTimeout(800);
      renderer = page.locator("[data-rich-artifact-renderer]").first();
    }

    if (await renderer.count() > 0 && await renderer.isVisible().catch(() => false)) {
      result.renderer = await renderer.getAttribute("data-rich-artifact-renderer");
    }
    if (target.expected_surface === "file" && result.renderer === "file.v1") {
      const downloadButtons = page.locator('[data-testid="rich-artifact-primary-download"]');
      const downloadButtonCount = await downloadButtons.count();
      if (downloadButtonCount > 0) {
        result.download_tested = true;
        const errors = [];
        for (let index = 0; index < downloadButtonCount; index += 1) {
          const downloadButton = downloadButtons.nth(index);
          if (!(await downloadButton.isVisible().catch(() => false))) continue;
          try {
            const download = await Promise.all([
              page.waitForEvent("download", { timeout: 4000 }),
              downloadButton.click(),
            ]).then(([item]) => item);
            result.download_filename = download.suggestedFilename();
            result.download_passed = !!result.download_filename;
            break;
          } catch (error) {
            errors.push(error && error.message ? error.message : String(error));
          }
        }
        if (result.download_passed !== true) {
          result.download_passed = false;
          result.reason = `download failed: ${errors.join(" | ") || "no visible download button produced a download"}`;
        }
      } else {
        result.download_tested = true;
        result.download_passed = false;
        result.reason = "file renderer visible but primary download action is missing";
      }
    }
    const bodyText = await page.locator("body").innerText().catch(() => "");
    result.sidecar_visible = bodyText.includes("artifact_manifest.json");

    if (target.expected_renderer) {
      const downloadOk = target.expected_surface !== "file" || result.download_passed === true;
      result.passed = result.renderer === target.expected_renderer && !result.sidecar_visible && downloadOk;
      result.reason = result.reason || (result.passed
        ? "expected renderer is visible and sidecar is hidden"
        : `expected ${target.expected_renderer}, got ${result.renderer || "none"}; sidecar_visible=${result.sidecar_visible}; download_passed=${result.download_passed}`);
    } else {
      result.passed = !result.renderer && !result.sidecar_visible;
      result.reason = result.passed
        ? "no rich renderer expected"
        : `unexpected renderer ${result.renderer || "none"}; sidecar_visible=${result.sidecar_visible}`;
    }
    await page.screenshot({ path: screenshotPath, fullPage: true });
  } catch (error) {
    result.reason = `${error && error.name ? error.name : "Error"}: ${error && error.message ? error.message : String(error)}`;
    await page.screenshot({ path: screenshotPath, fullPage: true }).catch(() => {});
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
    for (const target of config.targets) {
      for (const viewport of config.viewports) {
        console.error(`[rich-ux] ${target.scenario_id} ${viewport}`);
        results.push(await inspectTarget(browser, target, viewport));
      }
    }
  } finally {
    await browser.close();
  }
  const statusCounts = {};
  for (const item of results) {
    const key = item.passed ? "passed" : "failed";
    statusCounts[key] = (statusCounts[key] || 0) + 1;
  }
  const report = {
    schema_version: "yxdp2.rich_artifact_ux_smoke.v1",
    generated_at: new Date().toISOString(),
    frontend_base: config.frontendBase,
    adoption_report: config.adoptionReport,
    target_count: config.targets.length,
    viewport_count: config.viewports.length,
    screenshot_dir: config.outputDir,
    passed_count: results.filter((item) => item.passed).length,
    result_count: results.length,
    status_counts: statusCounts,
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


def _json_load(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError("adoption report must be a JSON object")
    return data


def expected_renderer(surface: str | None) -> str | None:
    if surface in {"table", "chart", "document", "file"}:
        return f"{surface}.v1"
    return None


def build_targets(report: dict[str, Any], *, scenarios: list[str], include_direct_answer: bool) -> list[UxTarget]:
    selected = set(scenarios)
    targets: list[UxTarget] = []
    for result in report.get("results") or []:
        if not isinstance(result, dict):
            continue
        scenario_id = str(result.get("scenario_id") or "")
        if selected and scenario_id not in selected:
            continue
        expected_surface = result.get("expected_surface")
        expected_surface = str(expected_surface) if expected_surface else None
        is_direct_guard = not result.get("requires_rich_artifact") and expected_surface is None
        status = str(result.get("status") or "")
        if expected_surface and status != "rich_hit":
            continue
        if not expected_surface and not (include_direct_answer and is_direct_guard):
            continue
        session_id = str(result.get("session_id") or "")
        if not session_id:
            continue
        targets.append(UxTarget(
            scenario_id=scenario_id,
            session_id=session_id,
            expected_surface=expected_surface,
            expected_renderer=expected_renderer(expected_surface),
            status=status,
            passed_adoption=bool(result.get("passed")),
        ))
    return targets


def build_config(
    *,
    adoption_report: Path,
    output_dir: Path,
    frontend_base: str,
    user_id: str,
    viewports: list[str],
    scenarios: list[str],
    include_direct_answer: bool,
    timeout_ms: int,
    headed: bool,
) -> dict[str, Any]:
    adoption_report = adoption_report.resolve()
    output_dir = output_dir.resolve()
    report = _json_load(adoption_report)
    targets = build_targets(report, scenarios=scenarios, include_direct_answer=include_direct_answer)
    return {
        "adoptionReport": str(adoption_report),
        "frontendBase": frontend_base.rstrip("/"),
        "userId": user_id,
        "outputDir": str(output_dir),
        "reportPath": str(output_dir / "rich-artifact-ux-smoke-report.json"),
        "timeoutMs": timeout_ms,
        "headed": headed,
        "viewports": viewports,
        "targets": [target.__dict__ for target in targets],
    }


def run_playwright(config: dict[str, Any]) -> int:
    output_dir = Path(config["outputDir"])
    output_dir.mkdir(parents=True, exist_ok=True)
    config_path = output_dir / "rich-artifact-ux-smoke-config.json"
    config_path.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    process = subprocess.run(
        ["node", "-e", NODE_RUNNER, str(config_path)],
        cwd=str(FRONTEND),
        text=True,
    )
    return process.returncode


def build_dry_report(config: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": "yxdp2.rich_artifact_ux_smoke.plan.v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "frontend_base": config["frontendBase"],
        "target_count": len(config["targets"]),
        "viewport_count": len(config["viewports"]),
        "targets": config["targets"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adoption-report", required=True, help="JSON report produced by rich_artifact_adoption_smoke.py")
    parser.add_argument("--output-dir", default="/tmp/yxdp2-rich-artifact-ux-smoke")
    parser.add_argument("--frontend-base", default="http://127.0.0.1:3000")
    parser.add_argument("--user-id", default="default")
    parser.add_argument("--scenario", action="append", default=[], help="Scenario id to inspect; repeatable")
    parser.add_argument("--viewport", action="append", choices=["desktop", "mobile"], default=[], help="Viewport to capture; repeatable")
    parser.add_argument("--include-direct-answer", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--timeout-ms", type=int, default=30000)
    parser.add_argument("--headed", action="store_true")
    parser.add_argument("--execute", action="store_true", help="Open browser and capture screenshots")
    parser.add_argument("--require-passed", action="store_true", help="Exit non-zero if any UX check fails")
    args = parser.parse_args()

    viewports = args.viewport or ["desktop", "mobile"]
    config = build_config(
        adoption_report=Path(args.adoption_report),
        output_dir=Path(args.output_dir),
        frontend_base=args.frontend_base,
        user_id=args.user_id,
        viewports=viewports,
        scenarios=args.scenario,
        include_direct_answer=args.include_direct_answer,
        timeout_ms=args.timeout_ms,
        headed=args.headed,
    )

    if not config["targets"]:
        print(json.dumps(build_dry_report(config), ensure_ascii=False, indent=2))
        raise SystemExit("no UX targets found in adoption report")

    if not args.execute:
        print(json.dumps(build_dry_report(config), ensure_ascii=False, indent=2))
        return 0

    code = run_playwright(config)
    if args.require_passed and code != 0:
        return code
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

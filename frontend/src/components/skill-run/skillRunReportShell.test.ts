import assert from "node:assert/strict";

import type { SkillRunDetail } from "@/lib/api";
import {
  getGeneralRunArtifacts,
  getSkillRunReportCapabilities,
  getSkillRunTableBatchReport,
  selectSkillRunReportShell,
} from "./skillRunReportShell";

function detail(partial: Partial<SkillRunDetail>): SkillRunDetail {
  return {
    run_id: partial.run_id || "run-test",
    runner_scope: partial.runner_scope || "general",
    status: partial.status || "succeeded",
    events: partial.events || [],
    analysis_result: partial.analysis_result ?? null,
    ...partial,
  } as SkillRunDetail;
}

function test(name: string, fn: () => void) {
  try {
    fn();
    console.log(`  ✓ ${name}`);
  } catch (error) {
    console.error(`  ✗ ${name}`);
    throw error;
  }
}

test("case review runs use the case-review shell with case-processing enabled", () => {
  const run = detail({
    runner_scope: "case",
    analysis_result: {
      report: {
        final_outcome: "needs_review",
      },
    },
  });

  assert.equal(selectSkillRunReportShell(run), "case-review");
  assert.deepEqual(getSkillRunReportCapabilities(run), {
    shell: "case-review",
    canShowCaseProcessing: true,
    canShowTableBatchReport: false,
    canShowGeneralOutput: false,
    canShowGeneralArtifacts: false,
  });
});

test("general shared-safe runs stay in the general-run shell", () => {
  const run = detail({
    runner_scope: "general",
    analysis_result: {
      output: "shared safe output",
      artifacts: [{ name: "report.html", path: "report.html" }],
    },
  });

  assert.equal(selectSkillRunReportShell(run), "general-run");
  assert.deepEqual(getSkillRunReportCapabilities(run), {
    shell: "general-run",
    canShowCaseProcessing: false,
    canShowTableBatchReport: false,
    canShowGeneralOutput: true,
    canShowGeneralArtifacts: true,
  });
  assert.equal(getGeneralRunArtifacts(run).length, 1);
});

test("package-backed table-batch report is detected from direct analysis result", () => {
  const run = detail({
    runner_scope: "general",
    analysis_result: {
      table_batch_report: {
        schema_version: "v2",
        report_title: "PPI 表格规则筛查 Pilot 报告",
      },
    },
  });

  assert.equal(getSkillRunTableBatchReport(run).schema_version, "v2");
  assert.equal(getSkillRunReportCapabilities(run).canShowTableBatchReport, true);
});

test("package-backed table-batch report is detected from nested report payload", () => {
  const run = detail({
    runner_scope: "case",
    analysis_result: {
      report: {
        table_batch_report: {
          schema_version: "v2",
          report_title: "嵌套表格批量报告",
        },
      },
    },
  });

  assert.equal(getSkillRunTableBatchReport(run).report_title, "嵌套表格批量报告");
  assert.equal(getSkillRunReportCapabilities(run).canShowTableBatchReport, true);
});

test("authoring dryrun-shaped payload is not promoted to a production report shell", () => {
  const run = detail({
    runner_scope: "general",
    analysis_result: {
      dryrun_status: "approved",
      method_compile_hash: "sha256:abc",
    },
  });

  assert.deepEqual(getSkillRunReportCapabilities(run), {
    shell: "general-run",
    canShowCaseProcessing: false,
    canShowTableBatchReport: false,
    canShowGeneralOutput: false,
    canShowGeneralArtifacts: false,
  });
});

console.log("skillRunReportShell tests passed");

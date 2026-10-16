import { strict as assert } from "node:assert";
import { readFileSync } from "node:fs";
import {
  buildExternalCurlExample,
  buildExternalRequestPayload,
  canCreateExternalExposure,
  defaultPrescriptionReviewInput,
  externalReadinessLabel,
  filePolicySummary,
  suggestedClientTimeoutSeconds,
} from "./external-facade";
import {
  caseReviewActionableFindings,
  caseReviewCountEntries,
  evidenceItems,
  evidenceLocationText,
  evidenceQuoteText,
  evidenceSourceLabel,
  evidenceSourceTitle,
  externalResultDebugString,
  isRecordFindingsResult,
  recordFindingsForRecord,
  recordFindingsRecords,
} from "../components/external-runs/result-utils";

let passed = 0;
let failed = 0;

function test(name: string, fn: () => void) {
  try {
    fn();
    passed += 1;
    console.log(`  ✓ ${name}`);
  } catch (error) {
    failed += 1;
    console.log(`  ✗ ${name}`);
    console.log(`    ${error}`);
  }
}

const readyFileTask = {
  status: "ready",
  skill_id: "skill-1",
  skill_version_id: "version-1",
  interface: { label: "File Task API", adapter_kind: "general_file_skill", implemented: true },
  suggested_file_policy: {
    max_files: 5,
    allowed_content_types: ["application/pdf"],
    max_file_size_bytes: 52_428_800,
  },
  cancel_guarantee: { accepted: "guaranteed", running_db_state: "best_effort", running_compute: "none" },
};

test("readiness labels match admin statuses", () => {
  assert.equal(externalReadinessLabel("ready"), "可开放");
  assert.equal(externalReadinessLabel("setup_required"), "需配置");
  assert.equal(externalReadinessLabel("blocked"), "已阻断");
  assert.equal(externalReadinessLabel("unsupported"), "不支持");
});

test("only ready resolver output can create exposure", () => {
  assert.equal(canCreateExternalExposure(readyFileTask), true);
  assert.equal(canCreateExternalExposure({ ...readyFileTask, status: "blocked" }), false);
});

test("file task curl uses multipart and timeout guidance", () => {
  const curl = buildExternalCurlExample({
    externalSkillId: "insurance_appeal.v1",
    adapterKind: "general_file_skill",
    inputText: "请生成医保申诉要点。",
    clientReferenceId: "case-123",
    idempotencyKeyPlaceholder: "insurance-appeal-case-123",
  });
  assert.match(curl, /--max-time 300/);
  assert.match(curl, /-F 'request=/);
  assert.match(curl, /case-123/);
  assert.match(curl, /application\/pdf/);
  assert.doesNotMatch(curl, /adapter_kind/);
});

test("case review curl uses structured case fields instead of input_text", () => {
  const curl = buildExternalCurlExample({
    externalSkillId: "chart_qc.v1",
    adapterKind: "case_review_pdf",
    inputText: "ignored free text",
    caseReviewInput: {
      caseName: "PPI medication QC",
      patientIdMasked: "masked-ppi-001",
      patientContext: { department: "消化科" },
    },
    clientReferenceId: "case-456",
    idempotencyKeyPlaceholder: "chart-qc-case-456",
  });
  assert.match(curl, /case_name/);
  assert.match(curl, /PPI medication QC/);
  assert.match(curl, /masked-ppi-001/);
  assert.match(curl, /department/);
  assert.match(curl, /patient_id_masked/);
  assert.doesNotMatch(curl, /input_text/);
  assert.match(curl, /application\/pdf/);
});

test("case review curl falls back to the current skill name", () => {
  const curl = buildExternalCurlExample({
    externalSkillId: "chart_qc.v1",
    adapterKind: "case_review_pdf",
    inputText: "ignored free text",
    caseReviewInput: {
      patientIdMasked: "masked-001",
      patientContext: {},
    },
    skillName: "病历质控0516",
    clientReferenceId: "chart-qc-0516-case-001",
    idempotencyKeyPlaceholder: "chart-qc-0516-case-001",
  });
  assert.match(curl, /病历质控0516测试病例/);
  assert.doesNotMatch(curl, /外部病历质控病例/);
  assert.doesNotMatch(curl, /医保申诉/);
});

test("clinical prescription review curl uses records json and no file upload", () => {
  const input = defaultPrescriptionReviewInput("PPI-Single点评");
  const curl = buildExternalCurlExample({
    externalSkillId: "ppi_single.v1",
    adapterKind: "clinical_prescription_review",
    inputText: "ignored free text",
    prescriptionReviewInput: input,
    skillName: "PPI-Single点评",
    clientReferenceId: "platform-ppi-single-json-v1-case-001",
    idempotencyKeyPlaceholder: "platform-ppi-single-json-v1-case-001",
  });
  assert.match(curl, /Content-Type: application\/json/);
  assert.match(curl, /"records"/);
  assert.match(curl, /rx-record-001/);
  assert.match(curl, /艾司奥美拉唑/);
  assert.match(curl, /record_findings|records|profile_codes/);
  assert.doesNotMatch(curl, /input_text/);
  assert.doesNotMatch(curl, /-F 'request=/);
  assert.doesNotMatch(curl, /case_1=@/);
  const request = buildExternalRequestPayload({
    externalSkillId: "ppi_single.v1",
    adapterKind: "clinical_prescription_review",
    inputText: "ignored free text",
    prescriptionReviewInput: input,
    clientReferenceId: "platform-ppi-single-json-v1-case-001",
    idempotencyKeyPlaceholder: "platform-ppi-single-json-v1-case-001",
  });
  assert.deepEqual(
    (request.input as Record<string, unknown>).records,
    (input as Record<string, unknown>).records,
  );
});

test("external api management page uses batch list readiness instead of per-row resolver calls", () => {
  const source = readFileSync(new URL("../app/(admin)/external-apis/page.tsx", import.meta.url), "utf8");
  assert.match(source, /listExternalExposureReadiness/);
  // Rows come from the batch list. The single resolver is allowed once, only for
  // the version handed off from the editor, never inside a per-row loop.
  const singleCalls = source.match(/getExternalExposureReadiness\(/g) ?? [];
  assert.ok(singleCalls.length <= 1, "single readiness resolver must not be called per row");
  if (singleCalls.length) assert.match(source, /getExternalExposureReadiness\(skillId, versionId/);
  assert.doesNotMatch(source, /\.map\([^;]*getExternalExposureReadiness\(/);
  assert.match(source, /tab=external-api/);
  assert.match(source, /外部 API/);
});

test("api client exposes batch readiness endpoints", () => {
  const source = readFileSync(new URL("./api.ts", import.meta.url), "utf8");
  assert.match(source, /\/admin\/external\/skills\/exposure-readiness-list/);
});

test("api client exposes admin run operations for external facade support", () => {
  const source = readFileSync(new URL("./api.ts", import.meta.url), "utf8");
  assert.match(source, /inspectAdminExternalRun/);
  assert.match(source, /listAdminExternalRuns/);
  assert.match(source, /failAdminExternalRun/);
  assert.match(source, /retryAdminExternalRun/);
  assert.match(source, /cleanupExternalArtifactOrphans/);
  assert.match(source, /rotateAdminExternalExposureKey/);
  assert.match(source, /getAdminExternalExposure/);
  assert.match(source, /updateAdminExternalExposure/);
  assert.match(source, /external_skill_id: params\?\.external_skill_id/);
  assert.match(source, /skill_id: params\?\.skill_id/);
  assert.match(source, /exposure_id: params\?\.exposure_id/);
  assert.match(source, /created_from: params\?\.created_from/);
  assert.match(source, /created_to: params\?\.created_to/);
});

test("external api management surfaces exposures, recent runs, and ops actions", () => {
  const source = readFileSync(new URL("../app/(admin)/external-apis/page.tsx", import.meta.url), "utf8");
  assert.match(source, /listAdminExternalExposures/);
  assert.match(source, /listAdminExternalRuns/);
  assert.match(source, /updateAdminExternalExposure/);
  assert.match(source, /cleanupExternalArtifactOrphans/);
  assert.match(source, /TabsTrigger value="readiness"/);
  assert.match(source, /TabsTrigger value="exposures"/);
  assert.match(source, /TabsTrigger value="runs"/);
  assert.match(source, /候选与阻断/);
  assert.match(source, /已开放配置/);
  assert.match(source, /调用历史/);
  assert.match(source, /外部 API 运维/);
  assert.match(source, /janitorDryRunDone/);
  assert.match(source, /所有开放配置正在使用的密钥/);
  assert.match(source, /useSearchParams/);
  assert.match(source, /ExternalRunResultView/);
  assert.match(source, /请求摘要/);
  assert.match(source, /recent-only|最近 50 条审计视图/);
  assert.match(source, /runExternalSkillId/);
  assert.match(source, /runCreatedFrom/);
});

test("external run result debug string strips unsafe keys at any depth", () => {
  const output = externalResultDebugString({
    schema_version: "unversioned",
    doctor_report: { markdown: "LEAKED" },
    nested: { storage_key: "runs/internal", stored_path: "/tmp/internal", safe: true },
  });
  assert.doesNotMatch(output, /LEAKED/);
  assert.doesNotMatch(output, /storage_key/);
  assert.doesNotMatch(output, /stored_path/);
  assert.match(output, /safe/);
});

test("case review helpers do not assume risk bucket keys or non-empty findings", () => {
  const result = {
    schema_version: "case_review_report/v1" as const,
    counts: { issue: 1, needs_plan: 0 },
    actionable_findings: [],
  };
  assert.deepEqual(caseReviewCountEntries(result).map(([key]) => key), ["issue", "needs_plan"]);
  assert.deepEqual(caseReviewActionableFindings(result), []);
});

test("case review evidence helpers show KB provenance before table cells and hide empty shells", () => {
  const finding = {
    evidence: [
      { source_type: "kb" },
      {
        source_type: "table_cell",
        doc_title: "table_cell",
        quote_text: "静脉滴注",
      },
      {
        source_type: "kb",
        doc_title: "PPI_说明书包_精简版_20260511/埃索美拉唑.md",
        page_no: 1,
        paragraph_id: "p1_3_1",
        structured_asset_ref: { section: "用法用量" },
        quote_text: "艾司奥美拉唑 糜烂性反流性食管炎治疗：单次剂量40mg。",
      },
    ],
  };

  const items = evidenceItems(finding);
  assert.equal(items.length, 2);
  assert.equal(evidenceSourceLabel(items[0]), "说明书/指南/文献依据");
  assert.equal(evidenceSourceTitle(items[0]), "PPI_说明书包_精简版_20260511/埃索美拉唑.md");
  assert.equal(evidenceLocationText(items[0]), "用法用量 / 第 1 页 / 段落 p1_3_1");
  assert.equal(evidenceQuoteText(items[0]), "艾司奥美拉唑 糜烂性反流性食管炎治疗：单次剂量40mg。");
  assert.equal(evidenceSourceLabel(items[1]), "处方原始输入");
  assert.equal(evidenceSourceTitle(items[1]), "");
  assert.equal(evidenceLocationText(items[1]), "");
  assert.equal(evidenceQuoteText(items[1]), "静脉滴注");
});

test("record findings helpers match PPI-Single result shape", () => {
  const result = {
    schema_version: "unversioned",
    result_schema_version: "record_findings_v1",
    record_count: 1,
    finding_count: 1,
    records: [
      {
        record_id: "RX20260526013",
        prescription_no: "RX20260526013",
        status: "completed",
        findings: [
          {
            title: "PPI 适应证需复核",
            evidence: [
              { source_type: "kb" },
              { source_type: "kb" },
              {
                source_type: "kb",
                doc_title: "PPI_说明书包_精简版_20260511/泮托拉唑.md",
                page_no: 2,
                paragraph_id: "p2_1",
                structured_asset_ref: { section: "适应症" },
                quote_text: "泮托拉唑用于胃食管反流病、消化性溃疡等酸相关疾病。",
              },
              {
                source_type: "table_cell",
                doc_title: "table_cell",
                quote_text: "慢性胃炎伴烧心",
              },
            ],
          },
        ],
      },
    ],
  };

  assert.equal(isRecordFindingsResult(result), true);
  const records = recordFindingsRecords(result);
  assert.equal(records.length, 1);
  const findings = recordFindingsForRecord(records[0]);
  assert.equal(findings.length, 1);
  const items = evidenceItems(findings[0]);
  assert.equal(items.length, 2);
  assert.equal(evidenceSourceLabel(items[0]), "说明书/指南/文献依据");
  assert.equal(evidenceSourceTitle(items[0]), "PPI_说明书包_精简版_20260511/泮托拉唑.md");
  assert.equal(evidenceLocationText(items[0]), "适应症 / 第 2 页 / 段落 p2_1");
  assert.equal(evidenceQuoteText(items[0]), "泮托拉唑用于胃食管反流病、消化性溃疡等酸相关疾病。");
  assert.equal(evidenceSourceLabel(items[1]), "处方原始输入");
  assert.equal(evidenceSourceTitle(items[1]), "");
  assert.equal(evidenceQuoteText(items[1]), "慢性胃炎伴烧心");
  assert.equal(isRecordFindingsResult({ schema_version: "unversioned", records: [] }), false);
});

test("external run result view routes record_findings_v1 to the rich renderer", () => {
  const source = readFileSync(new URL("../components/external-runs/ExternalRunResultView.tsx", import.meta.url), "utf8");
  assert.match(source, /isRecordFindingsResult/);
  assert.match(source, /RecordFindingsResultView/);
  assert.match(source, /RecordFindingsReportV1/);
});

test("sidebar exposes the external api management page", () => {
  const source = readFileSync(new URL("../components/layout/sidebar-data.ts", import.meta.url), "utf8");
  assert.match(source, /platform\.external_apis/);
  assert.match(source, /platform\.external_tenants/);
  const registrySource = readFileSync(new URL("./product-capability-registry.json", import.meta.url), "utf8");
  assert.match(registrySource, /外部 API/);
  assert.match(registrySource, /API 调用方/);
  assert.match(registrySource, /"\/external-apis"/);
  assert.match(registrySource, /"\/external-tenants"/);
});

test("cancel guarantee with no compute cancellation recommends 300 seconds", () => {
  assert.equal(suggestedClientTimeoutSeconds(readyFileTask), 300);
});

test("file policy summary is human-readable", () => {
  assert.equal(filePolicySummary(readyFileTask), "最多 5 个文件，application/pdf，单文件 50 MB");
});

console.log(`\n${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);

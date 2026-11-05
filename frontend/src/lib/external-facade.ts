import type { ExternalExposureReadiness } from "./api";

export function externalReadinessCounts(items: ReadonlyArray<{status?: string | null}>) {
  const counts = {total: items.length, ready: 0, setup_required: 0, blocked: 0, unsupported: 0, unknown: 0};
  for (const {status} of items) {
    if (status === 'ready' || status === 'setup_required' || status === 'blocked' || status === 'unsupported') counts[status]++;
    else counts.unknown++;
  }
  return counts;
}

export function externalBlockerLabel(blocker: {code: string; message?: string}): string {
  const labels: Record<string,string> = {
    EXTERNAL_INPUT_CONTRACT_MISSING:'尚未定义外部调用需要的输入，请先配置输入要求。',
    EXTERNAL_INPUT_CONTRACT_INVALID:'外部调用输入配置不完整，请核对输入要求。',
    SKILL_VERSION_NOT_PUBLISHED:'此技能版本尚未发布。', SKILL_NOT_PUBLISHED:'技能尚未发布。',
    RUNTIME_NOT_READY:'此版本尚未准备好运行。', BUNDLE_NOT_READY:'此版本的运行文件尚未就绪。',
  };
  return labels[blocker.code] || (blocker.message && /[\u3400-\u9fff]/.test(blocker.message) ? blocker.message : '当前条件不支持开放，请查看技术详情并联系管理员。');
}

export function externalReadinessLabel(status: string | null | undefined): string {
  switch (status) {
    case "ready":
      return "可开放";
    case "setup_required":
      return "需配置";
    case "blocked":
      return "已阻断";
    case "unsupported":
      return "不支持";
    default:
      return status || "未知";
  }
}

export function canCreateExternalExposure(readiness: ExternalExposureReadiness | null): boolean {
  return readiness?.status === "ready" && Boolean(readiness.interface?.adapter_kind);
}

export function suggestedClientTimeoutSeconds(readiness: ExternalExposureReadiness | null): number {
  if (readiness?.cancel_guarantee?.running_compute === "none") {
    return 300;
  }
  return 120;
}

export function filePolicySummary(readiness: ExternalExposureReadiness | null): string {
  const policy = readiness?.suggested_file_policy;
  if (!policy) return "不接收外部文件";
  const maxFiles = policy.max_files ?? "-";
  const maxMb = policy.max_file_size_bytes
    ? Math.round(policy.max_file_size_bytes / 1024 / 1024)
    : "-";
  const types = (policy.allowed_content_types ?? []).join(", ") || "-";
  return `最多 ${maxFiles} 个文件，${types}，单文件 ${maxMb} MB`;
}

export function defaultPrescriptionReviewInput(skillName?: string): Record<string, unknown> {
  return {
    job_id: "platform-ppi-single-json-v1-case-001",
    user_id: "hospital-platform-user-001",
    profile_codes: ["comprehensive"],
    records: [
      {
        record_id: "rx-record-001",
        row_index: 1,
        prescription_no: "53416",
        patient: {
          id: "c0983814",
          name: "患者姓名",
          gender: "女",
          age: 27,
        },
        department: "消化内科门诊",
        doctor_name: "医生姓名",
        diagnosis: ["食管炎"],
        visit_type: "门诊",
        drugs: [
          {
            drug_id: "drug-001",
            drug_name: "艾司奥美拉唑肠溶胶囊",
            spec: "20mg",
            dose: 20,
            dose_unit: "mg",
            frequency: "qd",
            freq_per_day: 1,
            route: "口服",
            days: 14,
            quantity: "14",
            raw_drug: {},
          },
        ],
        raw_record: {
          source_skill: skillName || "PPI-Single点评",
        },
      },
    ],
  };
}

export function buildExternalRequestPayload(params: {
  externalSkillId: string;
  adapterKind?: string | null;
  inputText: string;
  caseReviewInput?: {
    caseName?: string;
    patientIdMasked?: string;
    patientContext?: Record<string, unknown>;
  };
  prescriptionReviewInput?: Record<string, unknown>;
  skillName?: string;
  clientReferenceId?: string;
  idempotencyKeyPlaceholder: string;
}): Record<string, unknown> {
  const idempotencyKey = params.idempotencyKeyPlaceholder;
  const clientReferenceId = params.clientReferenceId || idempotencyKey;

  let input: Record<string, unknown>;
  if (params.adapterKind === "case_review_pdf") {
    input = {
      case_name: params.caseReviewInput?.caseName || `${params.skillName || "病历质控"}测试病例`,
      patient_id_masked: params.caseReviewInput?.patientIdMasked || "masked-001",
      patient_context: params.caseReviewInput?.patientContext ?? {},
    };
  } else if (params.adapterKind === "clinical_prescription_review") {
    input = params.prescriptionReviewInput ?? defaultPrescriptionReviewInput(params.skillName);
  } else {
    input = { input_text: params.inputText };
  }

  return {
    external_skill_id: params.externalSkillId,
    input,
    options: { mode: "production", client_reference_id: clientReferenceId },
  };
}

export function buildExternalCurlExample(params: Parameters<typeof buildExternalRequestPayload>[0] & {
  apiKeyPlaceholder?: string;
}): string {
  const apiKey = params.apiKeyPlaceholder || "<external-api-key>";
  const idempotencyKey = params.idempotencyKeyPlaceholder;
  const requestJson = JSON.stringify(buildExternalRequestPayload(params));
  if (params.adapterKind === "general_file_skill" || params.adapterKind === "case_review_pdf") {
    return [
      "curl --max-time 300 -X POST \"$API_BASE/external/skill-runs\" \\",
      `  -H "Authorization: Bearer ${apiKey}" \\`,
      `  -H "Idempotency-Key: ${idempotencyKey}" \\`,
      `  -F 'request=${requestJson}' \\`,
      "  -F 'case_1=@/path/to/case.pdf;type=application/pdf'",
    ].join("\n");
  }
  return [
    "curl --max-time 300 -X POST \"$API_BASE/external/skill-runs\" \\",
    `  -H "Authorization: Bearer ${apiKey}" \\`,
    `  -H "Idempotency-Key: ${idempotencyKey}" \\`,
    "  -H \"Content-Type: application/json\" \\",
    `  -d '${requestJson}'`,
  ].join("\n");
}

export function internalRunHref(internal: Record<string, unknown> | null | undefined): string | null {
  const kind = String(internal?.kind || "");
  const runId = String(internal?.run_id || "");
  if (!runId) return null;
  if (kind === "review_run") return `/skill-runs/${encodeURIComponent(runId)}`;
  if (kind === "general_run") return `/skill-runs/${encodeURIComponent(runId)}`;
  return null;
}

import type { ExternalExposureReadiness } from "./api";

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

export function buildExternalCurlExample(params: {
  externalSkillId: string;
  adapterKind?: string | null;
  inputText: string;
  caseReviewInput?: {
    caseName?: string;
    patientIdMasked?: string;
    patientContext?: Record<string, unknown>;
  };
  skillName?: string;
  clientReferenceId?: string;
  apiKeyPlaceholder?: string;
  idempotencyKeyPlaceholder: string;
}): string {
  const apiKey = params.apiKeyPlaceholder || "<external-api-key>";
  const idempotencyKey = params.idempotencyKeyPlaceholder;
  const clientReferenceId = params.clientReferenceId || idempotencyKey;
  const input =
    params.adapterKind === "case_review_pdf"
      ? {
          case_name: params.caseReviewInput?.caseName || `${params.skillName || "病历质控"}测试病例`,
          patient_id_masked: params.caseReviewInput?.patientIdMasked || "masked-001",
          patient_context: params.caseReviewInput?.patientContext ?? {},
        }
      : { input_text: params.inputText };
  const requestJson = JSON.stringify({
    external_skill_id: params.externalSkillId,
    input,
    options: { mode: "production", client_reference_id: clientReferenceId },
  });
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

import type { ExternalExposureReadiness } from "./api";

export function externalReadinessLabel(status: string | null | undefined): string {
  switch (status) {
    case "ready":
      return "Ready";
    case "setup_required":
      return "Setup required";
    case "blocked":
      return "Blocked";
    case "unsupported":
      return "Unsupported";
    default:
      return status || "Unknown";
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
  if (!policy) return "No external files";
  const maxFiles = policy.max_files ?? "-";
  const maxMb = policy.max_file_size_bytes
    ? Math.round(policy.max_file_size_bytes / 1024 / 1024)
    : "-";
  const types = (policy.allowed_content_types ?? []).join(", ") || "-";
  return `${maxFiles} file(s), ${types}, ${maxMb} MB max`;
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
  clientReferenceId?: string;
  apiKeyPlaceholder?: string;
  idempotencyKeyPlaceholder?: string;
}): string {
  const apiKey = params.apiKeyPlaceholder || "<external-api-key>";
  const idempotencyKey = params.idempotencyKeyPlaceholder || "case-001";
  const clientReferenceId = params.clientReferenceId || idempotencyKey;
  const input =
    params.adapterKind === "case_review_pdf"
      ? {
          case_name: params.caseReviewInput?.caseName || "External chart QC case",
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

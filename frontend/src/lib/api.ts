export type ReviewType =
  | "stroke_medication_review"
  | "pneumonia_medication_review"
  | "ppi_medication_review"
  | "antibiotic_medication_review";

export type RunStatus = "queued" | "running" | "success" | "failed" | "blocked";
export type FinalOutcome = "normal" | "insufficient_info";

export type ApiError = {
  code?: string;
  message?: string;
};

type ApiEnvelope<T> = {
  success: boolean;
  data: T;
  error: ApiError | null;
};

export type ReviewListItem = {
  run_id: string;
  case_name: string;
  patient_id_masked: string;
  review_types: ReviewType[];
  status: RunStatus;
  final_outcome: FinalOutcome;
  created_at: string;
  duration_ms?: number | null;
  operator: string;
};

export type ReviewListResponse = {
  items: ReviewListItem[];
  total: number;
  page: number;
  page_size: number;
};

export type ReviewQuery = {
  status?: RunStatus | "";
  review_type?: ReviewType | "";
  date_from?: string;
  date_to?: string;
  keyword?: string;
  page?: number;
  page_size?: number;
};

export type EvidenceItem = {
  evidence_id: string;
  doc_title: string;
  doc_version?: string | null;
  page_no?: number | null;
  paragraph_id?: string | null;
  quote_text: string;
  retrieval_score?: number | null;
};

export type FindingItem = {
  finding_id: string;
  finding_type: "reasonable" | "unreasonable" | "to_verify" | "insufficient_info";
  risk_level?: "high" | "medium" | "low" | null;
  trigger_conditions: string[];
  reasoning_path?: string | null;
  recommendation?: string | null;
  confidence_score?: number | null;
  blocked?: boolean;
  evidence: EvidenceItem[];
};

export type ReviewDetail = {
  run_id: string;
  status: RunStatus;
  final_outcome: FinalOutcome;
  overall_risk_level?: "high" | "medium" | "low" | null;
  overall_summary?: string | null;
  model_info: string;
  skill_versions_used: string[];
  kb_snapshot_id?: string | null;
  findings: FindingItem[];
};

export type CreateReviewPayload = {
  case_name: string;
  patient_id_masked: string;
  file_ids: string[];
  source_type: "outpatient" | "inpatient" | "other";
  visit_date?: string;
  review_types: ReviewType[];
  patient_context: {
    chief_complaint?: string;
    known_allergies?: string;
    comorbidities: string[];
    manual_notes?: string;
  };
  runtime_options: {
    strict_mode: boolean;
    evidence_detail_level: "brief" | "full";
    allow_insufficient_judgement: boolean;
  };
};

export type CreateReviewResult = {
  run_id: string;
  status: RunStatus;
};

export type SkillItem = {
  skill_id: string;
  skill_name: string;
  skill_code: string;
  skill_category: string;
  applicable_review_type: ReviewType;
  status: "draft" | "published" | "archived" | string;
  updated_by?: string | null;
  created_at: string;
  updated_at: string;
  current_version?: string | null;
  published_version?: string | null;
};

export type SkillVersion = {
  skill_version_id: string;
  skill_id: string;
  version_label: string;
  clinical_intent?: string | null;
  logic_notes?: string | null;
  contraindication_notes?: string | null;
  input_schema: Record<string, unknown>;
  output_schema: Record<string, unknown>;
  rule_templates: Record<string, unknown>[];
  risk_mapping_rules: Record<string, unknown>[];
  compiled_dsl: Record<string, unknown>;
  validation_result?: string | null;
  validation_messages: string[];
  is_published: boolean;
  release_note?: string | null;
  created_at: string;
};

export type CreateSkillPayload = {
  skill_name: string;
  skill_code: string;
  skill_category: string;
  applicable_review_type: ReviewType;
};

export type CreateSkillVersionPayload = {
  version_label?: string;
  clinical_intent?: string;
  logic_notes?: string;
  contraindication_notes?: string;
  input_schema?: Record<string, unknown>;
  output_schema?: Record<string, unknown>;
  rule_templates?: Record<string, unknown>[];
  risk_mapping_rules?: Record<string, unknown>[];
};

export type KbDocument = {
  doc_id: string;
  doc_title: string;
  doc_type: string;
  version_label?: string | null;
  effective_date?: string | null;
  source_file_id?: string | null;
  upload_status: string;
  parse_status: string;
  index_status: string;
  total_pages?: number | null;
  ocr_pages?: number | null;
  parse_failed_pages?: number | null;
  quality_score?: number | null;
  bound_skill_count?: number;
  bound_skills?: Array<{
    skill_id: string;
    skill_name: string;
    skill_code: string;
  }>;
  created_at: string;
};

export type SandboxRunPayload = {
  skill_version_id: string;
  test_file_id: string;
  kb_snapshot_id?: string;
  run_mode: "quick" | "full";
};

export type SandboxRunResult = {
  matched_rules: Record<string, unknown>[];
  generated_findings: Record<string, unknown>[];
  evidence_hits: Record<string, unknown>[];
  warnings: string[];
  hard_blockers: string[];
};

const API_BASE = (process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000/api/v1").replace(/\/$/, "");

export const REVIEW_TYPE_OPTIONS: { label: string; value: ReviewType }[] = [
  { label: "脑卒中", value: "stroke_medication_review" },
  { label: "肺炎", value: "pneumonia_medication_review" },
  { label: "PPI", value: "ppi_medication_review" },
  { label: "抗菌药", value: "antibiotic_medication_review" }
];

const REVIEW_TYPE_LABELS: Record<ReviewType, string> = {
  stroke_medication_review: "脑卒中",
  pneumonia_medication_review: "肺炎",
  ppi_medication_review: "PPI",
  antibiotic_medication_review: "抗菌药"
};

export function reviewTypeLabel(value: string): string {
  return REVIEW_TYPE_LABELS[value as ReviewType] ?? value;
}

function withQuery(path: string, query?: Record<string, string | number | undefined | null>): string {
  if (!query) {
    return path;
  }

  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== null && value !== "") {
      params.set(key, String(value));
    }
  }

  const encoded = params.toString();
  return encoded ? `${path}?${encoded}` : path;
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {})
    }
  });

  let payload: ApiEnvelope<T> | null = null;
  try {
    payload = (await response.json()) as ApiEnvelope<T>;
  } catch {
    payload = null;
  }

  if (!response.ok || !payload?.success) {
    const fallback = response.statusText || "request failed";
    const message = payload?.error?.message || (payload as unknown as { detail?: string })?.detail || fallback;
    throw new Error(message);
  }

  return payload.data;
}

async function requestFormData<T>(path: string, formData: FormData): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    method: "POST",
    body: formData
  });

  const payload = (await response.json()) as ApiEnvelope<T>;
  if (!response.ok || !payload?.success) {
    const fallback = response.statusText || "request failed";
    throw new Error(payload?.error?.message || fallback);
  }

  return payload.data;
}

export async function uploadFiles(files: File[]): Promise<string[]> {
  const formData = new FormData();
  for (const file of files) {
    formData.append("files", file);
  }
  const data = await requestFormData<{ file_ids: string[] }>("/files", formData);
  return data.file_ids;
}

export async function createReview(payload: CreateReviewPayload): Promise<CreateReviewResult> {
  return requestJson<CreateReviewResult>("/reviews", {
    method: "POST",
    body: JSON.stringify(payload)
  });
}

export async function listReviews(query: ReviewQuery): Promise<ReviewListResponse> {
  return requestJson<ReviewListResponse>(
    withQuery("/reviews", {
      status: query.status,
      review_type: query.review_type,
      date_from: query.date_from,
      date_to: query.date_to,
      keyword: query.keyword,
      page: query.page ?? 1,
      page_size: query.page_size ?? 20
    })
  );
}

export async function getReviewDetail(runId: string): Promise<ReviewDetail> {
  return requestJson<ReviewDetail>(`/reviews/${runId}`);
}

export async function retryReview(runId: string, reason = "manual_retry"): Promise<CreateReviewResult> {
  return requestJson<CreateReviewResult>(`/reviews/${runId}/retry`, {
    method: "POST",
    body: JSON.stringify({ reason })
  });
}

export async function downloadReviewReport(runId: string, format: "pdf" | "markdown"): Promise<Blob> {
  const response = await fetch(`${API_BASE}/reviews/${runId}/export?format=${format}`);
  if (!response.ok) {
    throw new Error(`download failed: ${response.status}`);
  }
  return response.blob();
}

export async function listSkills(filters?: { category?: string; status?: string; keyword?: string }): Promise<SkillItem[]> {
  return requestJson<SkillItem[]>(
    withQuery("/skills", {
      category: filters?.category,
      status: filters?.status,
      keyword: filters?.keyword
    })
  );
}

export async function createSkill(payload: CreateSkillPayload): Promise<{ skill_id: string }> {
  return requestJson<{ skill_id: string }>("/skills", {
    method: "POST",
    body: JSON.stringify(payload)
  });
}

export async function getSkillDetail(skillId: string): Promise<SkillItem> {
  return requestJson<SkillItem>(`/skills/${skillId}`);
}

export async function listSkillVersions(skillId: string): Promise<SkillVersion[]> {
  return requestJson<SkillVersion[]>(`/skills/${skillId}/versions`);
}

export async function createSkillVersion(skillId: string, payload: CreateSkillVersionPayload): Promise<{ version_id: string }> {
  return requestJson<{ version_id: string }>(`/skills/${skillId}/versions`, {
    method: "POST",
    body: JSON.stringify(payload)
  });
}

export async function compileSkillVersion(
  skillId: string,
  versionId: string
): Promise<{ compiled_dsl: Record<string, unknown>; validation_result: string; validation_messages: string[] }> {
  return requestJson<{ compiled_dsl: Record<string, unknown>; validation_result: string; validation_messages: string[] }>(
    `/skills/${skillId}/compile`,
    {
      method: "POST",
      body: JSON.stringify({ version_id: versionId })
    }
  );
}

export async function validateSkillVersion(
  skillId: string,
  versionId: string,
  compiledDsl: Record<string, unknown>
): Promise<{ validation_result: string; validation_messages: string[] }> {
  return requestJson<{ validation_result: string; validation_messages: string[] }>(`/skills/${skillId}/validate`, {
    method: "POST",
    body: JSON.stringify({ version_id: versionId, compiled_dsl: compiledDsl })
  });
}

export async function publishSkillVersion(
  skillId: string,
  versionId: string,
  releaseNote?: string
): Promise<{ skill_id: string; version_id: string; status: string }> {
  return requestJson<{ skill_id: string; version_id: string; status: string }>(`/skills/${skillId}/publish`, {
    method: "POST",
    body: JSON.stringify({ version_id: versionId, release_note: releaseNote })
  });
}

export async function rollbackSkillVersion(
  skillId: string,
  targetVersion: string,
  rollbackReason?: string
): Promise<{ skill_id: string; target_version: string; status: string }> {
  return requestJson<{ skill_id: string; target_version: string; status: string }>(`/skills/${skillId}/rollback`, {
    method: "POST",
    body: JSON.stringify({ target_version: targetVersion, rollback_reason: rollbackReason })
  });
}

export async function uploadKbDocuments(payload: {
  files: File[];
  doc_type: string;
  version_label?: string;
  effective_date?: string;
}): Promise<{ doc_ids: string[] }> {
  const formData = new FormData();
  for (const file of payload.files) {
    formData.append("files", file);
  }
  formData.append("doc_type", payload.doc_type);
  if (payload.version_label) {
    formData.append("version_label", payload.version_label);
  }
  if (payload.effective_date) {
    formData.append("effective_date", payload.effective_date);
  }
  return requestFormData<{ doc_ids: string[] }>("/kb/documents", formData);
}

export async function listKbDocuments(): Promise<KbDocument[]> {
  return requestJson<KbDocument[]>("/kb/documents");
}

export async function bindKbDocuments(
  skillId: string,
  payload: { document_ids: string[]; binding_scope: "global" | "specific_skill" }
): Promise<{ skill_id: string; bound_count: number }> {
  return requestJson<{ skill_id: string; bound_count: number }>(`/skills/${skillId}/kb-bindings`, {
    method: "POST",
    body: JSON.stringify(payload)
  });
}

export async function createSandboxRun(payload: SandboxRunPayload): Promise<SandboxRunResult> {
  return requestJson<SandboxRunResult>("/sandbox/runs", {
    method: "POST",
    body: JSON.stringify(payload)
  });
}

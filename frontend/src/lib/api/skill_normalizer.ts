import { ApiRequestError, userHeaders } from "@/lib/api";
import type {
  SkillNormalizerCapabilityCatalogEntry,
  SkillNormalizerDryRunApproveRequest,
  SkillNormalizerDryRunApproveResponse,
  SkillNormalizerDryRunAssertionRequest,
  SkillNormalizerDryRunRequest,
  SkillNormalizerDryRunResponse,
  SkillNormalizerFixtureMeta,
  SkillNormalizerMethodTypeRegistryEntry,
  SkillNormalizerPreviewRequest,
  SkillNormalizerPreviewResponse,
  SkillNormalizerPublishRequest,
  SkillNormalizerPublishResponse,
  SkillNormalizerReviseRequest,
  SkillNormalizerMethodRunAssertion,
} from "@/app/(admin)/skills/nl-author/types";

const API_BASE = (
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000/api/v1"
).replace(/\/$/, "");

type ApiEnvelope<T> = {
  success: boolean;
  data: T;
  error?: {
    code?: string;
    message?: string;
  } | null;
  detail?: string;
  error_code?: string;
};

function isObjectRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function isApiEnvelope<T>(value: unknown): value is ApiEnvelope<T> {
  return (
    isObjectRecord(value) &&
    typeof value.success === "boolean" &&
    ("data" in value || "error" in value)
  );
}

function getErrorInfo(value: unknown): { detail?: string; error_code?: string } {
  if (!isObjectRecord(value)) {
    return {};
  }

  return {
    detail: typeof value.detail === "string" ? value.detail : undefined,
    error_code: typeof value.error_code === "string" ? value.error_code : undefined,
  };
}

async function requestSkillNormalizerJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}/skill-normalize${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...userHeaders(),
      ...(init?.headers ?? {}),
    },
    cache: "no-store",
  });

  let payload: ApiEnvelope<T> | null = null;
  try {
    payload = (await response.json()) as ApiEnvelope<T>;
  } catch {
    payload = null;
  }

  if (!response.ok) {
    const raw = getErrorInfo(payload);
    const message = isApiEnvelope<T>(payload)
      ? payload.error?.message || raw.detail || response.statusText || "request failed"
      : raw.detail || response.statusText || "request failed";
    throw new ApiRequestError(
      response.status,
      message,
      raw.error_code ?? (isApiEnvelope<T>(payload) ? payload.error?.code : undefined),
      raw.detail,
    );
  }

  if (isApiEnvelope<T>(payload)) {
    if (!payload.success) {
      const raw = getErrorInfo(payload);
      throw new ApiRequestError(
        response.status,
        payload.error?.message || raw.detail || response.statusText || "request failed",
        raw.error_code ?? payload.error?.code,
        raw.detail,
      );
    }
    return payload.data;
  }

  if (payload === null) {
    throw new ApiRequestError(response.status, response.statusText || "request failed");
  }

  return payload as T;
}

export function previewSkillNormalization(
  payload: SkillNormalizerPreviewRequest,
): Promise<SkillNormalizerPreviewResponse> {
  return requestSkillNormalizerJson<SkillNormalizerPreviewResponse>("/preview", {
    method: "POST",
    body: JSON.stringify({
      skill_scope_hint: "case",
      ...payload,
    }),
  });
}

export function reviseSkillNormalization(
  payload: SkillNormalizerReviseRequest,
): Promise<SkillNormalizerPreviewResponse> {
  return requestSkillNormalizerJson<SkillNormalizerPreviewResponse>("/revise", {
    method: "POST",
    body: JSON.stringify({
      keep_source: true,
      ...payload,
    }),
  });
}

export function listSkillNormalizerFixtures(): Promise<SkillNormalizerFixtureMeta[]> {
  return requestSkillNormalizerJson<SkillNormalizerFixtureMeta[]>("/fixtures", {
    method: "GET",
  });
}

export function listSkillNormalizerMethodTypes(): Promise<SkillNormalizerMethodTypeRegistryEntry[]> {
  return requestSkillNormalizerJson<SkillNormalizerMethodTypeRegistryEntry[]>("/method-types", {
    method: "GET",
  });
}

export function listSkillNormalizerCapabilities(): Promise<SkillNormalizerCapabilityCatalogEntry[]> {
  return requestSkillNormalizerJson<SkillNormalizerCapabilityCatalogEntry[]>("/capabilities", {
    method: "GET",
  });
}

export function dryrunSkillNormalization(
  payload: SkillNormalizerDryRunRequest,
): Promise<SkillNormalizerDryRunResponse> {
  return requestSkillNormalizerJson<SkillNormalizerDryRunResponse>("/dryrun", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function approveSkillNormalizerDryrun(
  payload: SkillNormalizerDryRunApproveRequest,
): Promise<SkillNormalizerDryRunApproveResponse> {
  return requestSkillNormalizerJson<SkillNormalizerDryRunApproveResponse>("/dryrun-approve", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function getSkillNormalizerDryrunAssertion(
  payload: SkillNormalizerDryRunAssertionRequest,
): Promise<SkillNormalizerMethodRunAssertion> {
  return requestSkillNormalizerJson<SkillNormalizerMethodRunAssertion>("/dryrun-assertion", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function publishSkillNormalization(
  payload: SkillNormalizerPublishRequest,
): Promise<SkillNormalizerPublishResponse> {
  return requestSkillNormalizerJson<SkillNormalizerPublishResponse>("/publish", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

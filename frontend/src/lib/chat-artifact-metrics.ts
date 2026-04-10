import { API_BASE, userHeaders } from "@/lib/api";

type MetricPayload = {
  name: string;
  value?: number;
  metric_type?: "counter" | "histogram";
  session_id?: string;
  tags?: Record<string, string | number | boolean | null | undefined>;
};

export function emitChatArtifactMetric(payload: MetricPayload): void {
  if (typeof window === "undefined") return;

  fetch(`${API_BASE}/chat/artifact-metrics`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...userHeaders(),
    },
    body: JSON.stringify(payload),
    keepalive: true,
  }).catch(() => undefined);
}

/** Keep mutations, failures and slow requests; omit routine successful run polls. */
export interface HttpRequestLog {
  event: "agent_runtime_http";
  request_id: string;
  session_id: string | undefined;
  run_id: string | undefined;
  method: string | undefined;
  route: string;
  status: number;
  duration_ms: number;
}

export function writeHttpRequestLog(
  entry: HttpRequestLog,
  write: (line: string) => unknown = (line) => process.stdout.write(line),
): void {
  if (entry.method === "GET" && entry.status >= 200 && entry.status < 300
      && entry.duration_ms <= 1000
      && /^\/internal\/v1\/runs\/[^/]+(?:\/(?:events|live))?$/.test(entry.route)) return;
  write(`${JSON.stringify({ ...entry, duration_ms: Math.round(entry.duration_ms) })}\n`);
}

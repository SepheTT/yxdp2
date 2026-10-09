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
export declare function writeHttpRequestLog(entry: HttpRequestLog, write?: (line: string) => unknown): void;

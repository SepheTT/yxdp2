export function writeHttpRequestLog(entry, write = (line) => process.stdout.write(line)) {
    if (entry.method === "GET" && entry.status >= 200 && entry.status < 300
        && entry.duration_ms <= 1000
        && /^\/internal\/v1\/runs\/[^/]+(?:\/(?:events|live))?$/.test(entry.route))
        return;
    write(`${JSON.stringify({ ...entry, duration_ms: Math.round(entry.duration_ms) })}\n`);
}
//# sourceMappingURL=http-request-log.js.map
import assert from "node:assert/strict";
import test from "node:test";
import { writeHttpRequestLog } from "../http-request-log.js";
const entry = {
    event: "agent_runtime_http", request_id: "request", session_id: undefined,
    run_id: "run", method: "GET", route: "/internal/v1/runs/run/events",
    status: 200, duration_ms: 10,
};
function lines(overrides) {
    const output = [];
    writeHttpRequestLog({ ...entry, ...overrides }, (line) => output.push(line));
    return output;
}
test("successful fast run polling writes no logs", () => {
    for (const suffix of ["", "/events", "/live"]) {
        for (const status of [200, 204, 299]) {
            assert.deepEqual(lines({ route: `/internal/v1/runs/run${suffix}`, status, duration_ms: 1000 }), []);
        }
    }
});
test("failures, mutations, slow requests and other routes stay observable", () => {
    const cases = [
        ...[199, 300, 401, 404, 500, 503].map((status) => ({ status })),
        { method: "POST" }, { method: "DELETE" }, { duration_ms: 1000.1 },
        { route: "/internal/v1/sessions/session" }, { route: "/healthz" },
        { route: "/internal/v1/runs/run/unknown" },
    ];
    for (const overrides of cases) {
        const output = lines(overrides);
        assert.equal(output.length, 1);
        assert.deepEqual(JSON.parse(output[0]), JSON.parse(JSON.stringify({
            ...entry, ...overrides, session_id: undefined,
            duration_ms: Math.round(overrides.duration_ms ?? entry.duration_ms),
        })));
    }
});
//# sourceMappingURL=http-request-log.test.js.map
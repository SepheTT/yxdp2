import assert from "node:assert/strict";
import test from "node:test";
import { MemorySessionRepo } from "@earendil-works/pi-agent-core";
import { YxdpPythonToolGateway, TOOL_ACCEPTANCE_FACT_PREFIX, TOOL_RECEIPT_FACT_PREFIX } from "../providers/yxdp-python-tool-gateway.js";
import { runtimeProfilePolicy } from "../runtime/runtime-profile.js";
test("expired accepted read obtains Python failed receipt before parent/recovery continuation", async () => {
    const repo = new MemorySessionRepo();
    const session = await repo.create({ id: "deadline-session" });
    const originalFetch = globalThis.fetch;
    const invocationId = "018f3d2e-8f00-7abc-8def-0123456789c1";
    const identity = { run_id: "run-deadline", attempt_id: "attempt-deadline" };
    const accepted = { ...identity, invocation_id: invocationId, tool_name: "document_source_quote", args_hash: "a".repeat(64),
        deadline_at: "2026-09-11T00:00:00.000000Z", poll_after_ms: 100,
        status_url: `/internal/agent-runtime/v1/tool-invocations/${invocationId}` };
    const receipt = { schema_version: "agent-runtime.v1", receipt_id: "receipt-expired-read", invocation_id: invocationId,
        tool_name: "document_source_quote", args_hash: "a".repeat(64), status: "failed", replay_policy: "safe",
        effect_committed: false, termination_eligible: false, result: { ok: false, error: "agent_tool_deadline_expired" },
        error_code: "agent_tool_deadline_expired", error_message_safe: "execution deadline exceeded",
        business_refs: [], evidence_refs: [], artifact_refs: [], created_at: "2026-09-11T00:00:01.000000Z" };
    let settled = false;
    const requests = [];
    globalThis.fetch = async (input, init) => {
        const url = String(input);
        requests.push(`${init?.method ?? "GET"} ${url}`);
        if (url.endsWith('/cancel')) {
            settled = true;
            return new Response('{}');
        }
        if (url.includes('/receipt?'))
            return settled ? new Response(JSON.stringify(receipt)) : new Response('{}', { status: 404 });
        throw Error('unexpected request');
    };
    const gateway = new YxdpPythonToolGateway({ baseUrl: 'http://fixture.invalid', serviceToken: 'fixed-test-only-service-token-32chars',
        authorization: () => undefined, session, policy: runtimeProfilePolicy('default_agent_v1'),
        now: () => Date.parse('2026-09-11T00:00:01Z'),
        toolSpecs: [{ name: 'document_source_quote', label: 'QFO', description: 'fixed test', parameters: { type: 'object' },
                owner: 'python', execution_mode: 'async_job', timeout_ms: 30_000, replay_policy: 'safe', max_effect: 'read' }] });
    try {
        await session.setCustomFact(TOOL_ACCEPTANCE_FACT_PREFIX + invocationId, accepted);
        const result = await gateway.reconcileInvocation(invocationId, identity);
        assert.equal(result?.toolReceipt.receipt_id, receipt.receipt_id);
        assert.equal(result?.toolReceipt.status, 'failed');
        assert.equal(result?.completionReceipt, undefined);
        const persisted = (await session.getRegister('fact.custom', TOOL_RECEIPT_FACT_PREFIX + invocationId))?.value;
        assert.ok(persisted !== null && typeof persisted === 'object' && !Array.isArray(persisted));
        assert.equal(persisted.status, 'failed');
        assert.equal(requests.length, 3);
        assert.match(requests[1], /^POST .*\/cancel$/);
        const repeated = await gateway.reconcileInvocation(invocationId, identity);
        assert.equal(repeated?.toolReceipt.receipt_id, receipt.receipt_id);
        assert.equal(requests.filter(r => r.startsWith('POST')).length, 1);
    }
    finally {
        globalThis.fetch = originalFetch;
        await repo.close();
    }
});
//# sourceMappingURL=tool-deadline-reconciliation.test.js.map
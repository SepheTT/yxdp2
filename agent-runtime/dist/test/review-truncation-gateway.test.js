import assert from "node:assert/strict";
import test from "node:test";
import { MemorySessionRepo } from "@earendil-works/pi-agent-core";
import { canonicalSha256 } from "../contracts.js";
import { YxdpPythonToolGateway, MODEL_INPUT_BUDGET_FACT_PREFIX } from "../providers/yxdp-python-tool-gateway.js";
import { runtimeProfilePolicy } from "../runtime/runtime-profile.js";
import { JSON_REVIEW_FORMAT_EXECUTION, JSON_REVIEW_VERSION } from "../runtime/json-review.js";
test("review truncation recovery requires Host permission AND the exact dispatched run/attempt/object", async () => {
    const repo = new MemorySessionRepo();
    const session = await repo.create({ id: "review-recovery-session" });
    const originalFetch = globalThis.fetch;
    const identity = { run_id: "r", attempt_id: "a" };
    const hash = "sha256:" + "a".repeat(64);
    const payload = { context: { messages: [{ role: "user", content: JSON.stringify({ review_context_hash: hash }) }] } };
    const fact = { ...identity, payload, payload_hash: canonicalSha256(payload) };
    const response = { schema_version: "agent-runtime.v1", ...identity, controlled_no_tool_recovery: {
            schema_version: "default-agent-controlled-no-tool-recovery/v1", phase: "explain",
            allowed_actions: ["review", "stop"], remaining_model_rounds: 2, recovery_permitted: true,
            pending_review_context_hash: hash, review_execution: {
                schema_version: "document-source-limited-explanation-review-execution/v2", max_attempts: 2,
                truncation_disposition: "retry_once_then_protocol_unavailable",
            },
        } };
    globalThis.fetch = async () => new Response(JSON.stringify(response));
    const gateway = new YxdpPythonToolGateway({ baseUrl: "http://local.invalid", serviceToken: "fixed-test-only-not-a-real-service-token",
        authorization: () => undefined, session, policy: runtimeProfilePolicy("default_agent_v1") });
    try {
        await session.setCustomFact(MODEL_INPUT_BUDGET_FACT_PREFIX + "r", fact);
        assert.equal(await gateway.defaultAgentReviewRecoveryPrompt(identity, "truncation"), `[HOST_REVIEW_TRUNCATED_V1] ${hash}`);
        response.controlled_no_tool_recovery.recovery_permitted = false;
        await assert.rejects(gateway.defaultAgentReviewRecoveryPrompt(identity, "truncation"), /agent_review_output_truncated/);
        response.controlled_no_tool_recovery.recovery_permitted = true;
        await session.setCustomFact(MODEL_INPUT_BUDGET_FACT_PREFIX + "r", { ...fact, attempt_id: "old" });
        await assert.rejects(gateway.defaultAgentReviewRecoveryPrompt(identity, "truncation"), /identity_mismatch/);
        await session.setCustomFact(MODEL_INPUT_BUDGET_FACT_PREFIX + "r", { ...fact, payload_hash: "tampered" });
        await assert.rejects(gateway.defaultAgentReviewRecoveryPrompt(identity, "truncation"), /identity_mismatch/);
        response.controlled_no_tool_recovery.review_execution.schema_version = "document-source-limited-explanation-review-execution/v1";
        await assert.rejects(gateway.defaultAgentReviewRecoveryPrompt(identity, "truncation"), /agent_review_output_truncated/);
        response.controlled_no_tool_recovery.allowed_actions = ["read", "stop"];
        assert.equal(await gateway.defaultAgentReviewRecoveryPrompt(identity, "truncation"), undefined);
        const formatPayload = {
            task_name: "default_agent_turn_v1",
            context: {
                systemPrompt: "# Frozen-answer evidence check\n# Review output contract\n",
                tools: [],
                messages: [{ role: "user", content: JSON.stringify({
                            schema_version: JSON_REVIEW_VERSION, review_context_hash: hash, response_schema: {}, format_retry: true,
                        }) }],
            },
        };
        await session.setCustomFact(MODEL_INPUT_BUDGET_FACT_PREFIX + "r", {
            ...identity, payload: formatPayload, payload_hash: canonicalSha256(formatPayload),
        });
        response.controlled_no_tool_recovery.allowed_actions = ["review", "stop"];
        response.controlled_no_tool_recovery.review_execution.schema_version = JSON_REVIEW_FORMAT_EXECUTION;
        response.controlled_no_tool_recovery.review_execution.truncation_disposition = "protocol_unavailable";
        assert.equal(await gateway.defaultAgentReviewRecoveryPrompt(identity, "format"), `[HOST_REVIEW_FORMAT_V1] ${hash}`);
        await assert.rejects(gateway.defaultAgentReviewRecoveryPrompt(identity, "truncation"), /agent_review_output_truncated/);
        response.controlled_no_tool_recovery.recovery_permitted = false;
        await assert.rejects(gateway.defaultAgentReviewRecoveryPrompt(identity, "format"), /json_format_invalid/);
        response.controlled_no_tool_recovery.allowed_actions = ["stop"];
        assert.equal(await gateway.defaultAgentReviewRecoveryPrompt(identity, "format"), undefined);
    }
    finally {
        globalThis.fetch = originalFetch;
        await repo.close();
    }
});
//# sourceMappingURL=review-truncation-gateway.test.js.map
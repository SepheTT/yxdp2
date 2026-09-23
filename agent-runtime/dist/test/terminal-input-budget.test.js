import assert from "node:assert/strict";
import test from "node:test";
import { validateContract } from "../contracts.js";
import { buildTerminalInputBudgetContext } from "../providers/yxdp-python-tool-gateway.js";
import { compactActiveControlledToolHistory, projectControlledGeneratorRequest, needsUnprojectedReviewReturnBudget } from "../runtime/isolated-review-context.js";
test("v18 review return bounds the actual compact/project request, not duplicate frozen evidence", () => {
    const units = Array.from({ length: 19 }, (_, i) => ({ unit_ref: `unit:${i.toString().padStart(32, "0")}`,
        text: `完整条件${i}：` + "x".repeat(850), structural_ref: { fixture_metadata: "元".repeat(650) } }));
    const candidateHash = "sha256:" + "a".repeat(64);
    const segments = Array.from({ length: 5 }, (_, i) => ({ segment_id: `segment-${i + 1}`, text: "bounded draft",
        evidence_unit_refs: [units[i].unit_ref] }));
    const result = { contract_version: "default-agent-controlled-excerpt-tool/v18", status: "candidate_frozen_for_review",
        phase: "explain", terminal: false, allowed_actions: ["review", "stop"], units,
        read_refs: [{ read_ref: "cursor:next", read_kind: "next_window", read_required: true }],
        candidate: { segments, candidate_hash: candidateHash }, reviewer_context: {
            tool_contract_version: "default-agent-controlled-excerpt-tool/v18", candidate_hash: candidateHash,
            candidate: { segments }, evidence: { units }
        } };
    const raw = { context: { systemPrompt: "原生普通Chat规则".repeat(1500),
            messages: [{ role: "user", content: "核对多个完整项目及全部条件".repeat(80), timestamp: 1 },
                { role: "toolResult", toolName: "document_source_quote", toolCallId: "explain-1",
                    content: [{ type: "text", text: JSON.stringify(result) }], timestamp: 2 }],
            tools: [{ name: "document_source_quote", parameters: { type: "object", properties: {
                            action: { type: "string", enum: ["query", "find", "read", "select", "explain", "revise", "review", "stop"] },
                            literal_keyword: { type: "string" }, evidence_gap: { type: "string" }, read_ref: { type: "string" },
                            base_candidate_hash: { type: "string" }, explanation_segments: { type: "array", maxItems: 6, items: { type: "object",
                                    properties: { text: { type: "string", maxLength: 1200 }, evidence_refs: { type: "array", maxItems: 4, items: { type: "string" } } } } },
                        } } }, { name: "run_skill", parameters: { type: "object" } }] }, options: { maxTokens: 16384 } };
    const modelPayload = { context: { systemPrompt: "isolated reviewer", messages: [], tools: [] }, options: { maxTokens: 16384 } };
    const assistant = { role: "assistant", content: [{ type: "toolCall", id: "review-call", name: "document_source_quote",
                arguments: { action: "review", candidate_hash: candidateHash, support_assessment: "partial" } }], timestamp: 3 };
    const projection = buildTerminalInputBudgetContext({ modelPayload, continuationPayload: raw,
        assistantMessage: assistant, invocationId: "id-budget", toolCallId: "review-call", toolName: "document_source_quote" });
    const actionSubsets = Array.from({ length: 8 }, (_, mask) => [
        ...["find", "read", "revise"].filter((_, index) => mask & (1 << index)), "stop",
    ]);
    for (const actions of actionSubsets) {
        const returned = { contract_version: result.contract_version, status: "candidate_rejected_revision_available", phase: "review_rejected",
            terminal: false, allowed_actions: actions, units, read_refs: result.read_refs,
            rejected_candidate: result.candidate, revision_guidance: { base_candidate_hash: candidateHash, review: { support_assessment: "partial" } } };
        const next = structuredClone(raw);
        next.context.messages.push(assistant, { role: "toolResult", toolCallId: "review-call", toolName: "document_source_quote",
            content: [{ type: "text", text: JSON.stringify(returned) }], isError: false, timestamp: 9_999_999_999_999 });
        const actual = projectControlledGeneratorRequest(compactActiveControlledToolHistory(next));
        const bound = Number(projection.terminal_request_prefix_bytes) + Number(projection.terminal_request_suffix_bytes)
            + Buffer.byteLength(JSON.stringify(JSON.stringify(returned)), "utf8");
        const actualBytes = Buffer.byteLength(JSON.stringify(actual), "utf8");
        assert.ok(bound >= actualBytes, `${actions}: ${bound} < ${actualBytes}`);
        assert.ok(bound < 192_000, `${bound} must fit without raising capacity`);
        const last = JSON.parse(actual.context.messages.at(-1).content[0].text);
        assert.deepEqual(last.units, units);
        assert.deepEqual(last.rejected_candidate, result.candidate);
        if (actions.includes("revise"))
            assert.deepEqual(actual.context.tools[0].parameters.properties.explanation_segments.items.properties.evidence_refs.items.enum, units.map(u => u.unit_ref));
        const old = structuredClone(raw);
        const oldResult = { ...result, contract_version: "default-agent-controlled-excerpt-tool/v17",
            reviewer_context: { ...result.reviewer_context, tool_contract_version: "default-agent-controlled-excerpt-tool/v17" } };
        old.context.messages[1].content[0].text = JSON.stringify(oldResult);
        const oldBasis = projectControlledGeneratorRequest(compactActiveControlledToolHistory(old));
        const oldProjection = buildTerminalInputBudgetContext({ modelPayload, continuationPayload: oldBasis,
            assistantMessage: assistant, invocationId: "old", toolCallId: "review-call", toolName: "document_source_quote" });
        const oldBytes = Number(oldProjection.terminal_request_prefix_bytes) + Number(oldProjection.terminal_request_suffix_bytes)
            + Buffer.byteLength(JSON.stringify(JSON.stringify(returned)), "utf8");
        assert.ok(oldBytes > 192_000, `${oldBytes} should reproduce the old false exhaustion`);
        assert.equal(needsUnprojectedReviewReturnBudget(oldBasis), false);
        assert.equal(needsUnprojectedReviewReturnBudget(actual), false);
    }
    assert.equal(needsUnprojectedReviewReturnBudget(raw), true);
});
test("terminal input projection equals the next serialized model request with unicode history", () => {
    const invocationId = "018f7d1a-3b4c-7def-8abc-1234567890ab";
    const assistant = {
        role: "assistant",
        content: [{
                type: "toolCall",
                id: "call-open-7",
                name: "document_source_quote",
                arguments: { action: "open", cursor_ref: "cursor-next" },
            }],
        api: "yxdp-python-gateway-v1",
        provider: "yxdp-python-gateway",
        model: "default_agent_turn_v1",
        usage: {},
        stopReason: "toolUse",
        timestamp: 1_725_000_000_007,
    };
    const modelPayload = {
        schema_version: "agent-runtime.v1",
        logical_call_id: "018f7d1a-3b4c-7def-8abc-1234567890aa",
        run_id: "run-budget",
        session_id: "session-budget",
        attempt_id: "attempt-budget",
        task_name: "default_agent_turn_v1",
        model: {
            provider: "yxdp-python-gateway",
            id: "default_agent_turn_v1",
            api: "yxdp-python-gateway-v1",
        },
        context: {
            systemPrompt: "仅选择已读完整原文。",
            messages: [{ role: "user", content: "较长问题：请定位完整限定条件。".repeat(300), timestamp: 1_725_000_000_001 }],
            tools: [],
        },
        options: { maxTokens: 16_384 },
        grant_id: "grant-budget",
    };
    const projection = buildTerminalInputBudgetContext({
        modelPayload,
        assistantMessage: assistant,
        invocationId,
        toolCallId: "call-open-7",
        toolName: "document_source_quote",
    });
    assert.equal(validateContract("tool-invocation.schema.json", {
        schema_version: "agent-runtime.v1",
        invocation_id: invocationId,
        run_id: "run-budget",
        attempt_id: "attempt-budget",
        tool_batch_id: "batch-budget",
        tool_batch_size: 1,
        tool_batch_index: 0,
        tool_name: "document_source_quote",
        args: { action: "open", cursor_ref: "cursor-next" },
        args_hash: "a".repeat(64),
        grant_id: "grant-budget",
        grant_token: "B".repeat(43),
        deadline_at: "2026-09-06T01:02:03.004000Z",
        cancellation_id: "cancel-budget",
        replay_policy: "safe",
        host_context: projection,
    }).valid, true);
    const publicationResult = {
        contract_version: "default-agent-controlled-excerpt-tool/v4",
        phase: "open",
        terminal: false,
        control: "continue",
        allowed_actions: ["select", "stop"],
        units: [
            { unit_ref: "unit-1", text: "窗口一：“原文”含反斜杠 \\ 与换行\n不得删除否定和前提。" },
            { unit_ref: "unit-2", text: "窗口二：较早已读单元仍须保留。" },
        ],
    };
    const exactNext = structuredClone(modelPayload);
    exactNext.context.messages.push({
        role: "assistant",
        content: assistant.content,
        timestamp: assistant.timestamp,
    }, {
        role: "toolResult",
        toolCallId: "call-open-7",
        toolName: "document_source_quote",
        content: [{ type: "text", text: JSON.stringify(publicationResult) }],
        isError: false,
        timestamp: 9_999_999_999_999,
    });
    const projectedBytes = Number(projection.terminal_request_prefix_bytes)
        + Buffer.byteLength(JSON.stringify(JSON.stringify(publicationResult)), "utf8")
        + Number(projection.terminal_request_suffix_bytes);
    assert.equal(projectedBytes, Buffer.byteLength(JSON.stringify(exactNext), "utf8"));
});
test("isolated reviewer projection includes the signed execution option override", () => {
    const continuationPayload = {
        schema_version: "agent-runtime.v1",
        context: { systemPrompt: "generator", messages: [], tools: [] },
        options: { maxTokens: 8192, temperature: 0.1, parallelToolCalls: false },
    };
    const isolatedContext = {
        systemPrompt: "reviewer",
        messages: [{ role: "user", content: "{\"candidate\":true}", timestamp: 0 }],
        tools: [{ name: "document_source_quote", parameters: { type: "object" } }],
    };
    const projection = buildTerminalInputBudgetContext({
        modelPayload: continuationPayload,
        continuationPayload,
        assistantMessage: {
            role: "assistant",
            content: [{
                    type: "toolCall",
                    id: "call-explain",
                    name: "document_source_quote",
                    arguments: { action: "explain" },
                }],
            timestamp: 1,
        },
        invocationId: "018f7d1a-3b4c-7def-8abc-1234567890ac",
        toolCallId: "call-explain",
        toolName: "document_source_quote",
        isolatedReviewExecution: {
            maxTokens: 16_384,
            temperature: 0,
            parallelToolCalls: false,
        },
    });
    const exactNext = structuredClone(continuationPayload);
    exactNext.context = isolatedContext;
    exactNext.options = {
        ...exactNext.options,
        maxTokens: 16_384,
        temperature: 0,
        parallelToolCalls: false,
    };
    const projectedBytes = Number(projection.isolated_context_request_prefix_bytes)
        + Buffer.byteLength(JSON.stringify(isolatedContext), "utf8")
        + Number(projection.isolated_context_request_suffix_bytes);
    assert.equal(projectedBytes, Buffer.byteLength(JSON.stringify(exactNext), "utf8"));
});
test("completion preflight budgets its actual isolated payload instead of the parent continuation", () => {
    const modelPayload = {
        schema_version: "agent-runtime.v1",
        context: {
            systemPrompt: "You are the completion preflight for one ordinary Chat turn. Judge once.",
            messages: [{ role: "user", content: "frozen candidate", timestamp: 1 }],
            tools: [{ name: "document_source_quote" }],
        },
        options: { maxTokens: 16_384 },
    };
    const continuationPayload = structuredClone(modelPayload);
    continuationPayload.context.systemPrompt = "ordinary parent";
    continuationPayload.context.messages = [{
            role: "user", content: "父级历史".repeat(100_000), timestamp: 1,
        }];
    const assistant = {
        role: "assistant",
        content: [{
                type: "toolCall", id: "completion-call", name: "document_source_quote",
                arguments: { action: "completion_review" },
            }],
        timestamp: 2,
    };
    const projection = buildTerminalInputBudgetContext({
        modelPayload,
        continuationPayload,
        assistantMessage: assistant,
        invocationId: "018f7d1a-3b4c-7def-8abc-1234567890ad",
        toolCallId: "completion-call",
        toolName: "document_source_quote",
    });
    assert.ok(Number(projection.terminal_request_prefix_bytes) < 262_144);
    const exactNext = structuredClone(modelPayload);
    exactNext.context.messages.push({ role: "assistant", content: assistant.content, timestamp: 2 }, {
        role: "toolResult", toolCallId: "completion-call", toolName: "document_source_quote",
        content: [{ type: "text", text: "RESULT" }], isError: false,
        timestamp: 9_999_999_999_999,
    });
    const measured = Number(projection.terminal_request_prefix_bytes)
        + Buffer.byteLength(JSON.stringify("RESULT"), "utf8")
        + Number(projection.terminal_request_suffix_bytes);
    assert.equal(measured, Buffer.byteLength(JSON.stringify(exactNext), "utf8"));
});
test("v2 parent credentials come from the actual dispatched snapshot, never model arguments or latest pending state", () => {
    const boundary = { schema_version: "default-agent-composable-parent-boundary/v2", run_id: "r", attempt_id: "a", session_id: "chat-resource", round: 2, completion_token: "signed-old-snapshot" };
    const payload = { run_id: "r", attempt_id: "a", session_id: "runtime-session", logical_call_id: "actual-logical", options: {}, context: { systemPrompt: "[HOST_PARENT_BOUNDARY_V2]", messages: [{ role: "user", content: JSON.stringify(boundary) }], tools: [{ name: "document_source_quote" }] } };
    const assistant = { role: "assistant", responseId: "actual-audit", content: [{ type: "toolCall", id: "call", name: "document_source_quote", arguments: { action: "completion_review", boundary_decision: "deliver", continuation: { kind: "none", request_quote: "", required_result_refs: [] } } }] };
    const call = () => buildTerminalInputBudgetContext({ modelPayload: payload, assistantMessage: assistant, invocationId: "inv", toolCallId: "call", toolName: "document_source_quote" });
    const context = call();
    assert.equal(context.schema_version, "agent-terminal-input-budget/v4");
    assert.equal(context.dispatched_parent_completion_token, "signed-old-snapshot");
    assert.equal(context.dispatched_model_audit_call_id, "actual-audit");
    assert.equal(context.dispatched_model_logical_call_id, "actual-logical");
    payload.run_id = "another";
    assert.throws(call, /parent_dispatch_binding_invalid/);
    payload.run_id = "r";
    delete assistant.responseId;
    assert.throws(call, /parent_dispatch_binding_invalid/);
});
//# sourceMappingURL=terminal-input-budget.test.js.map
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import test from "node:test";
import { Ajv } from "ajv";
import { Type } from "typebox";
import { validateToolArguments } from "@earendil-works/pi-ai";
import { projectControlledGeneratorRequest } from "../runtime/isolated-review-context.js";
const baseHash = `sha256:${"a".repeat(64)}`;
const segments = [{ text: "Complete source-supported answer", evidence_refs: ["unit:first"] }];
const fields = {
    literal_keyword: "source", evidence_gap: "Locate the unresolved condition", read_ref: "read:next",
    select_refs: ["unit:first"], explanation_segments: segments, base_candidate_hash: baseHash,
    segment_revisions: [{ segment_id: "segment-1", operation: "delete" }],
    segment_updates: [{ segment_id: "segment-1", text: "Corrected answer" }],
    query_text: "Narrow evidence question", candidate_hash: baseHash, diagnostics: {}, unknown: true,
};
const actions = ["query", "find", "read", "select", "explain", "revise", "stop"];
const cases = [];
for (const version of ["v14", "v15", "v22", "v23", "v24"]) {
    const valid = [
        { action: "query" },
        { action: "find", literal_keyword: fields.literal_keyword, evidence_gap: fields.evidence_gap },
        { action: "read", read_ref: fields.read_ref, evidence_gap: fields.evidence_gap },
        { action: "select", select_refs: fields.select_refs },
        { action: "explain", explanation_segments: segments },
        { action: "revise", ...(version === "v14"
                ? { base_candidate_hash: baseHash, segment_revisions: fields.segment_revisions }
                : version === "v23" ? { segment_updates: fields.segment_updates }
                    : { base_candidate_hash: baseHash, explanation_segments: segments }) },
        { action: "stop" },
        ...(version === "v23" ? [{ action: "revise", explanation_segments: segments }] : []),
    ];
    for (const args of valid) {
        cases.push({ version, args, expected: true });
        for (const key of Object.keys(args)) {
            cases.push({ version, args: Object.fromEntries(Object.entries(args).filter(([name]) => name !== key)), expected: false });
        }
        for (const [key, value] of Object.entries(fields)) {
            if (key in args || (key === "query_text" && args.action === "query" && version !== "v14"))
                continue;
            // v23 deliberately permits a matching legacy hash at the Host boundary;
            // the model schema omits it because dispatch identity is now Host-owned.
            if (key === "base_candidate_hash" && version === "v23" && args.action === "revise")
                continue;
            cases.push({ version, args: { ...args, [key]: value }, expected: false });
        }
    }
    if (version !== "v14")
        cases.push({ version, args: { action: "query", query_text: fields.query_text }, expected: true });
}
// Load the real descriptors and run the real Python argument boundary, including
// Query preprocessing and v23 dispatch binding. Stop before budget/execution;
// mocks supply only Host state, so this cannot touch a DB, model or publication.
const fixture = JSON.parse(execFileSync(process.env.PYTHON_BIN || "../backend/.venv/bin/python", ["-c", `
import json, sys
from contextlib import ExitStack
from unittest.mock import patch
from app.services import agent_controlled_excerpt_tool_service as service
from app.services.agent_controlled_excerpt_contract_service import controlled_contract_policy
from app.services.agent_default_tool_spec_service import CONTROLLED_UNIFIED_READ_EXECUTOR_SCHEMA, COMPOSABLE_QFO_EXECUTOR_SCHEMA

versions = {
    "v14": "default-agent-medical-document-doctor-test/v14",
    "v15": "default-agent-composable-evidence-completion/v15",
    "v22": "default-agent-composable-review-decisions/v22",
    "v23": "default-agent-composable-review-recovery/v23",
    "v24": "default-agent-composable-delivery/v24",
}
data = json.load(sys.stdin)
rejected = {"candidate_hash": data["baseHash"], "segments": [{"segment_id": "segment-1"}]}
original_validate = service._validate_args

class BoundaryChecked(RuntimeError):
    pass

def host_accepts(case):
    passed = False
    def validate(*args, **kwargs):
        nonlocal passed
        result = original_validate(*args, **kwargs)
        passed = True
        return result
    def end_at_boundary(*args, **kwargs):
        raise BoundaryChecked()
    with ExitStack() as stack:
        values = {
            "_contract": ({}, {}, controlled_contract_policy(versions[case["version"]])),
            "_delivery_mode": "source_limited_explanation",
            "_prior_results": [{"_host_state": {"rejected_explanation": rejected}}],
            "_reading_budget": {}, "_expected_actions": set(data["actions"]),
            "_is_composable_qfo": case["version"] != "v14",
            "_terminal_input_projection": {"dispatched_revision_candidate_hash": data["baseHash"]},
            "_fixed_terminal": {},
        }
        for name, value in values.items():
            stack.enter_context(patch.object(service, name, return_value=value))
        stack.enter_context(patch.object(service, "_validate_args", side_effect=validate))
        stack.enter_context(patch.object(service, "_measured_model_input_bytes", side_effect=end_at_boundary))
        try:
            service._execute_controlled_excerpt_tool(None, {"args_json": case["args"], "host_current_round": 1})
        except BoundaryChecked:
            pass
    return passed

print(json.dumps({
    "tools": {"v14": CONTROLLED_UNIFIED_READ_EXECUTOR_SCHEMA["function"],
              **{v: COMPOSABLE_QFO_EXECUTOR_SCHEMA["function"] for v in ("v15", "v22", "v23", "v24")}},
    "guidance": service.candidate_revision_guidance({"rejected_explanation": rejected},
        controlled_contract_policy(versions["v23"]), evidence_lookup=None),
    "accepted": [host_accepts(case) for case in data["cases"]],
}))
`], {
    input: JSON.stringify({ baseHash, actions, cases }), encoding: "utf8",
    env: { ...process.env, PYTHONPATH: "../backend", PYTHONDONTWRITEBYTECODE: "1" },
}));
function request(version = "v22", allowedActions = actions) {
    return { context: { tools: [fixture.tools[version]], messages: [
                { role: "toolResult", toolName: "document_source_quote", content: [{ type: "text", text: JSON.stringify({
                                contract_version: `default-agent-controlled-excerpt-tool/${version}`, allowed_actions: allowedActions,
                                read_refs: [{ read_ref: "read:next", read_required: true }], units: [{ unit_ref: "unit:first" }],
                                revision_guidance: version === "v23" ? fixture.guidance : { base_candidate_hash: baseHash },
                            }) }] },
            ] } };
}
function modelTool(version = "v22", allowedActions = actions) {
    return projectControlledGeneratorRequest(request(version, allowedActions)).context.tools[0];
}
test("candidate arrays remain typed at wire and Pi execution boundaries", () => {
    const projected = modelTool("v24", ["explain", "find", "read", "stop"]);
    const installed = fixture.tools.v24;
    const valid = { action: "explain", explanation_segments: segments };
    for (const descriptor of [projected, installed]) {
        const call = (args) => validateToolArguments({ ...descriptor, parameters: Type.Unsafe(descriptor.parameters) }, { type: "toolCall", id: "candidate", name: descriptor.name, arguments: args });
        assert.deepEqual(call(valid), valid);
        for (const invalid of [JSON.stringify(segments), ["text"], [{ text: "text", evidence_refs: "unit:first" }]]) {
            assert.throws(() => call({ ...valid, explanation_segments: invalid }));
        }
    }
    const check = new Ajv({ strict: false }).compile(projected.parameters);
    assert.equal(check({ ...valid, explanation_segments: [{ text: "text", evidence_refs: ["unit:unissued"] }] }), false);
});
test("active v24 Explain omits request_part, and independent tasks use the exact Host span", () => {
    const active = modelTool("v24", ["explain", "stop"]);
    assert.equal(active.parameters.properties.request_part, undefined);
    const acceptsActive = new Ajv({ strict: false }).compile(active.parameters);
    assert.equal(acceptsActive({ action: "explain", explanation_segments: segments }), true);
    assert.equal(acceptsActive({ action: "explain", request_part: "改写", explanation_segments: segments }), false);
    const next = request("v24", ["stop"]);
    const text = next.context.messages[0].content[0];
    const receipt = JSON.parse(text.text);
    text.text = JSON.stringify({
        ...receipt, local_completion: true, next_task_actions: ["query", "explain"], next_request_parts: ["独立原问"],
    });
    const tool = projectControlledGeneratorRequest(next).context.tools[0];
    const acceptsNext = new Ajv({ strict: false }).compile(tool.parameters);
    assert.equal(acceptsNext({ action: "explain", request_part: "独立原问", explanation_segments: segments }), true);
    assert.equal(acceptsNext({ action: "explain", request_part: "改写", explanation_segments: segments }), false);
    text.text = JSON.stringify({ ...receipt, local_completion: true, next_task_actions: ["query", "explain"], next_request_parts: [] });
    const empty = projectControlledGeneratorRequest(next).context.tools[0];
    assert.deepEqual(empty.parameters.properties.action.enum, ["stop"]);
});
test("v24 tool text only describes available reading actions", () => {
    const complete = modelTool("v24", ["explain", "find", "read", "stop"]);
    assert.match(complete.description, /Find.window_read_ref/);
    const readOnly = modelTool("v24", ["read", "stop"]);
    assert.match(readOnly.description, /Read accepts an issued read_ref/);
    assert.doesNotMatch(JSON.stringify(readOnly), /Find.window_read_ref|Find\/Read must/i);
    assert.deepEqual(readOnly.parameters.properties.read_ref.enum, ["read:next"]);
    const closed = modelTool("v24", ["revise", "stop"]);
    assert.doesNotMatch(JSON.stringify(closed), /Find.window_read_ref|Find\/Read must|Read accepts an issued/i);
});
test("Explain rejects the evidence_gap field shared with Find/Read in the same request", () => {
    const tool = modelTool("v22", ["explain", "find", "read", "select", "stop"]);
    const check = new Ajv({ strict: false }).compile(tool.parameters);
    const valid = { action: "explain", explanation_segments: segments };
    assert.equal(check(valid), true);
    assert.equal(check({ ...valid, evidence_gap: fields.evidence_gap }), false);
});
test("action field combinations agree with Python execution for v14/v15/v22/v23", () => {
    const tools = Object.fromEntries(["v14", "v15", "v22", "v23", "v24"].map(version => [version, modelTool(version)]));
    const checks = Object.fromEntries(Object.entries(tools).map(([version, tool]) => [version, new Ajv({ strict: false }).compile(tool.parameters)]));
    cases.forEach((item, index) => {
        const label = `${item.version} ${JSON.stringify(item.args)}`;
        assert.equal(fixture.accepted[index], item.expected, `Python boundary: ${label}`);
        assert.equal(checks[item.version](item.args), fixture.accepted[index], `Model schema: ${label}`);
        const call = { type: "toolCall", id: "action-contract", name: "document_source_quote", arguments: item.args };
        const projected = { ...tools[item.version], parameters: Type.Unsafe(tools[item.version].parameters) };
        if (item.expected) {
            validateToolArguments(projected, call);
            const installed = fixture.tools[item.version];
            validateToolArguments({ ...installed, parameters: Type.Unsafe(installed.parameters) }, call);
        }
        else {
            assert.throws(() => validateToolArguments(projected, call), label);
        }
    });
});
test("action constraints preserve Host permissions, reference enums and the installed executor", () => {
    const raw = request("v22", ["explain", "read", "stop"]);
    const before = structuredClone(raw);
    const tool = projectControlledGeneratorRequest(raw).context.tools[0];
    const check = new Ajv({ strict: false }).compile(tool.parameters);
    for (const args of [
        { action: "query" }, { action: "review" }, { action: "completion_review" },
        { action: "read", read_ref: "read:forged", evidence_gap: fields.evidence_gap },
        { action: "explain", explanation_segments: [{ text: "answer", evidence_refs: ["unit:forged"] }] },
    ])
        assert.equal(check(args), false, JSON.stringify(args));
    assert.deepEqual(raw, before);
    assert.ok(raw.context.tools[0].parameters.properties.action.enum.includes("review"));
    const startup = projectControlledGeneratorRequest({ context: { tools: [fixture.tools.v22], messages: [] } }, "default-agent-controlled-excerpt-tool/v14");
    const startupCheck = new Ajv({ strict: false }).compile(startup.context.tools[0].parameters);
    assert.equal(startupCheck({ action: "query" }), true);
    assert.equal(startupCheck({ action: "query", query_text: fields.query_text }), true);
    assert.equal(startupCheck({ action: "query", evidence_gap: fields.evidence_gap }), false);
});
//# sourceMappingURL=controlled-action-schema.test.js.map
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import test from "node:test";
import { Type } from "typebox";
import { validateToolArguments } from "@earendil-works/pi-ai";
import { isolateComposableCompletionPreflightRequest } from "../runtime/isolated-review-context.js";
const root = fileURLToPath(new URL("../../../", import.meta.url));
// Import the production Python descriptor and preflight builder, not a second
// hand-written tool fixture. No DB, gateway or external model is invoked.
const fixture = JSON.parse(execFileSync(`${root}backend/.venv/bin/python`, ["-c", `
import hashlib, json
from types import SimpleNamespace
from unittest.mock import patch
from app.services.agent_default_tool_spec_service import COMPOSABLE_QFO_EXECUTOR_SCHEMA
from app.services.agent_controlled_excerpt_contract_service import DOCTOR_TEST_CONTRACT_VERSION
from app.services.agent_controlled_excerpt_tool_service import composable_completion_preflight_context
candidate = "Already prepared source result"
with patch("app.services.agent_controlled_excerpt_tool_service.get_settings", return_value=SimpleNamespace(jwt_secret="fixed-evidence-only-not-a-runtime-secret")):
    preflight = composable_completion_preflight_context(
        run_id="f-run", attempt_id="f-attempt", frozen_target={"composable_qfo_contract": {"chat_session_id": "f-session", "actor_user_id": "f-user", "contract_version": DOCTOR_TEST_CONTRACT_VERSION}, "current_user_message": "Read the source"},
        candidate_text=candidate, candidate_text_hash=hashlib.sha256(candidate.encode()).hexdigest(), current_round=4, tool_rows=[])
print(json.dumps({"tool": COMPOSABLE_QFO_EXECUTOR_SCHEMA["function"], "preflight": preflight["review_context"]}))
`], { cwd: root, env: { ...process.env, PYTHONPATH: `${root}backend`, PYTHONDONTWRITEBYTECODE: "1" }, encoding: "utf8" }));
test("real Python preflight -> Node model schema -> installed Pi executor accepts every exposed verdict", () => {
    for (const version of ["v3", "v4"]) {
        const preflight = { ...fixture.preflight, schema_version: `default-agent-composable-completion-preflight/${version}` };
        const payload = { options: { maxTokens: 16384 }, context: {
                messages: [{ role: "user", content: `[HOST_COMPLETION_PREFLIGHT_V1]\n${JSON.stringify(preflight)}` }],
                tools: [fixture.tool],
            } };
        const projected = isolateComposableCompletionPreflightRequest(payload);
        const publicTool = projected.context.tools[0];
        const values = publicTool.parameters.properties.evidence_requirement.enum;
        assert.deepEqual(values, Object.keys(fixture.preflight.decision_contract).filter((value) => version === "v4" || value !== "publication_only"));
        for (const verdict of values) {
            const call = { type: "toolCall", id: "fixed-call", name: "document_source_quote", arguments: {
                    action: "completion_review", completion_token: preflight.completion_token, evidence_requirement: verdict,
                } };
            validateToolArguments({ ...publicTool, parameters: Type.Unsafe(publicTool.parameters) }, call);
            validateToolArguments({ ...fixture.tool, parameters: Type.Unsafe(fixture.tool.parameters) }, call);
        }
        const invalid = { type: "toolCall", id: "fixed-invalid", name: "document_source_quote", arguments: {
                action: "completion_review", completion_token: preflight.completion_token, evidence_requirement: "always_publish",
            } };
        assert.throws(() => validateToolArguments({ ...fixture.tool, parameters: Type.Unsafe(fixture.tool.parameters) }, invalid));
    }
});
//# sourceMappingURL=composable-boundary-contract.test.js.map
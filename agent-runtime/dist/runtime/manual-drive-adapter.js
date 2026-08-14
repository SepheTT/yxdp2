import { AgentHarness, DEFAULT_COMPACTION_SETTINGS, uuidv7, } from "@earendil-works/pi-agent-core";
import { canonicalDomainHash, canonicalSha256, readRuntimeConstants, validateContract, uuidV5, } from "../contracts.js";
const RUN_BINDING_HOOK_ID = "yxdp.run-binding.v1";
const RUN_BINDING_CUSTOM_TYPE = "yxdp.run-binding.v1";
const RUN_FACT_PREFIX = "yxdp.run/";
const runtimeConstants = readRuntimeConstants();
const resumeNamespace = runtimeConstants.AGENT_RUNTIME_RESUME_NAMESPACE;
if (typeof resumeNamespace !== "string")
    throw new Error("agent_runtime_resume_namespace_invalid");
const RESUME_NAMESPACE = resumeNamespace;
function isoWithMicroseconds(now) {
    return new Date(now).toISOString().replace(/(\.\d{3})Z$/, "$1000Z");
}
function requireIsoMicroseconds(value, field) {
    if (!/^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{6}Z$/.test(value)) {
        throw new Error(`${field}_invalid`);
    }
}
function requireIdentity(value, field) {
    if (value.length === 0 || value.length > 128)
        throw new Error(`${field}_invalid`);
}
function validatePrepareBody(body) {
    requireIdentity(body.run_id, "agent_runtime_run_id");
    requireIdentity(body.session_id, "agent_runtime_session_id");
    requireIdentity(body.initial_grant_id, "agent_runtime_initial_grant_id");
    requireIdentity(body.prepare_request_id, "agent_runtime_prepare_request_id");
    if (!Array.isArray(body.initial_messages) || body.initial_messages.length === 0) {
        throw new Error("agent_runtime_initial_messages_invalid");
    }
}
function operationRecord(value, operationId) {
    if (typeof value !== "object" || value === null || !("intent" in value)) {
        throw new Error("agent_runtime_operation_metadata_missing");
    }
    const intent = value.intent;
    if (typeof intent !== "object" ||
        intent === null ||
        intent.kind !== "run" ||
        !Array.isArray(intent.promptEntryIds) ||
        intent.promptEntryIds.some((entryId) => typeof entryId !== "string")) {
        throw new Error(`agent_runtime_operation_metadata_invalid:${operationId}`);
    }
    return value;
}
/**
 * Phase 2's product-profile carrier adapter. It intentionally exposes only the
 * single-main-lane, manual-drive subset needed to prove that yxdp run/grant
 * references coexist with Pi's op.meta/op.state program counter.
 *
 * Service authentication, prepare idempotency, Python gateways, terminal
 * finalization, and product endpoints remain Phase 3 responsibilities.
 */
export class Phase2ManualDriveAdapter {
    pendingPrepare;
    runPromises = new Map();
    harness;
    session;
    constructor(harness, session) {
        this.harness = harness;
        this.session = session;
        this.harness.hooks.on("before_run", ({ runId }) => {
            const pending = this.pendingPrepare;
            if (pending === undefined || pending.runId !== runId) {
                throw new Error("agent_runtime_prepare_context_missing");
            }
            return { resumeData: pending.resumeData };
        }, { id: RUN_BINDING_HOOK_ID });
    }
    static async create(options) {
        const tools = options.tools ?? [];
        const created = await AgentHarness.create({
            session: options.session,
            models: options.models,
            model: options.model,
            tools,
            activeToolNames: tools.map((tool) => tool.name),
            drive: "manual",
            retry: { enabled: false, maxRetries: 0, baseDelayMs: 0 },
            compaction: { ...DEFAULT_COMPACTION_SETTINGS, enabled: false },
            ...(options.toolContext === undefined ? {} : { toolContext: options.toolContext }),
            ...(options.systemPrompt === undefined ? {} : { systemPrompt: options.systemPrompt }),
        });
        const lanes = await created.harness.lanes();
        if (lanes.length !== 1 || lanes[0]?.name !== "main") {
            await created.harness.close();
            throw new Error("agent_runtime_single_main_lane_required");
        }
        return new Phase2ManualDriveAdapter(created.harness, options.session);
    }
    async prepare(options) {
        if (this.pendingPrepare !== undefined)
            throw new Error("agent_runtime_prepare_already_pending");
        validatePrepareBody(options.body);
        if (options.body.session_id !== this.session.metadata.id) {
            throw new Error("agent_runtime_prepare_session_mismatch");
        }
        if ((await this.harness.inspectExecution()).current !== null) {
            throw new Error("agent_runtime_prepare_lane_busy");
        }
        requireIsoMicroseconds(options.grantExpiresAt, "agent_runtime_grant_expires_at");
        const prepareRequestHash = canonicalDomainHash("prepare_request_hash", options.body);
        const attemptId = options.attemptId ?? uuidv7();
        requireIdentity(attemptId, "agent_runtime_attempt_id");
        const createdAt = options.createdAt ?? isoWithMicroseconds(Date.now());
        requireIsoMicroseconds(createdAt, "agent_runtime_created_at");
        const resumeData = {
            run_id: options.body.run_id,
            attempt_id: attemptId,
            prepare_request_id: options.body.prepare_request_id,
            prepare_request_hash: prepareRequestHash,
            initial_grant_id: options.body.initial_grant_id,
        };
        let resolveRunStart;
        const runStarted = new Promise((resolve) => {
            resolveRunStart = resolve;
        });
        const unsubscribe = this.harness.events.on("run_start", (event) => resolveRunStart?.(event.runId));
        this.pendingPrepare = { runId: "", resumeData };
        const runPromise = this.harness.prompt(options.body.initial_messages);
        runPromise.catch(() => undefined);
        try {
            const hookAction = await this.waitForAction();
            if (hookAction.kind !== "hook.before_run")
                throw new Error("agent_runtime_prepare_hook_not_parked");
            const operationId = this.actionOperationId(hookAction.details);
            this.pendingPrepare.runId = operationId;
            await this.harness.executeAction();
            const admissionFailure = runPromise.then((result) => {
                if (!result.ok)
                    throw result.error;
                return new Promise(() => { });
            });
            const startedOperationId = await Promise.race([runStarted, admissionFailure]);
            if (startedOperationId !== operationId)
                throw new Error("agent_runtime_prepare_operation_mismatch");
            this.runPromises.set(operationId, runPromise);
            const procedureAction = await this.waitForAction();
            if (procedureAction.kind === "hook.before_run")
                throw new Error("agent_runtime_prepare_hook_repeated");
            const [metadata, state] = await Promise.all([
                this.session.getRegister("op.meta", operationId),
                this.session.getRegister("op.state", operationId),
            ]);
            if (metadata === undefined || state === undefined)
                throw new Error("agent_runtime_prepare_state_missing");
            const operation = operationRecord(metadata.value, operationId);
            const persistedResumeData = operation.intent.resumeData?.[RUN_BINDING_HOOK_ID];
            if (persistedResumeData === undefined || canonicalSha256(persistedResumeData) !== canonicalSha256(resumeData)) {
                throw new Error("agent_runtime_prepare_resume_data_mismatch");
            }
            const bindingData = {
                schema_version: "agent-runtime.v1",
                custom_type: RUN_BINDING_CUSTOM_TYPE,
                run_id: options.body.run_id,
                session_id: options.body.session_id,
                operation_id: operationId,
                attempt_id: attemptId,
                prepare_request_id: options.body.prepare_request_id,
                prepare_request_hash: prepareRequestHash,
                initial_grant_id: options.body.initial_grant_id,
                created_at: createdAt,
            };
            const validation = validateContract("run-binding-entry.schema.json", bindingData);
            if (!validation.valid)
                throw new Error(`agent_runtime_run_binding_invalid:${validation.errors.join("|")}`);
            const runBindingEntryId = await this.harness.session.appendCustomEntry(RUN_BINDING_CUSTOM_TYPE, bindingData);
            const resumeRequestId = uuidV5(RESUME_NAMESPACE, `${options.body.run_id}:${attemptId}:${options.body.initial_grant_id}`);
            await this.harness.session.setCustomFact(`${RUN_FACT_PREFIX}${options.body.run_id}`, {
                attempt_id: attemptId,
                current_grant_id: options.body.initial_grant_id,
                grant_expires_at: options.grantExpiresAt,
                resume_request_id: resumeRequestId,
                authorization_state: "prepared",
            });
            return {
                run_id: options.body.run_id,
                session_id: options.body.session_id,
                operation_id: operationId,
                attempt_id: attemptId,
                prepare_request_id: options.body.prepare_request_id,
                prepare_request_hash: prepareRequestHash,
                initial_grant_id: options.body.initial_grant_id,
                engine_state: "prepared",
                pi_entry_ids: {
                    initial_message_entry_ids: [...operation.intent.promptEntryIds],
                    run_binding_entry_id: runBindingEntryId,
                },
            };
        }
        finally {
            unsubscribe();
            this.pendingPrepare = undefined;
        }
    }
    async drivePrepared(operationId) {
        const drive = this.harness.drive({ operationId, waitForRetry: false, pollDeferred: false });
        await this.harness.runToCompletion();
        const result = await drive;
        const original = this.runPromises.get(operationId);
        if (original !== undefined) {
            await original;
            this.runPromises.delete(operationId);
        }
        return result;
    }
    inspectExecution() {
        return this.harness.inspectExecution();
    }
    steer(message) {
        return this.harness.steer(message);
    }
    followUp(message) {
        return this.harness.followUp(message);
    }
    abort() {
        return this.harness.abort();
    }
    close() {
        return this.harness.close();
    }
    async waitForAction() {
        for (let attempt = 0; attempt < 1_000; attempt++) {
            const action = await this.harness.peekAction();
            if (action !== undefined)
                return action;
            await new Promise((resolve) => setImmediate(resolve));
        }
        throw new Error("agent_runtime_prepare_action_timeout");
    }
    actionOperationId(details) {
        if (typeof details !== "object" || details === null || Array.isArray(details)) {
            throw new Error("agent_runtime_prepare_action_details_invalid");
        }
        const operationId = details.operationId;
        if (typeof operationId !== "string")
            throw new Error("agent_runtime_prepare_action_operation_id_missing");
        return operationId;
    }
}
//# sourceMappingURL=manual-drive-adapter.js.map
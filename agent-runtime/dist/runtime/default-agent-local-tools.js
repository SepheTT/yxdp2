import { Type } from "typebox";
import { canonicalSha256 } from "../contracts.js";
const TASK_STATE_PREFIX = "yxdp.tasks/";
const NODE_RECEIPT_PREFIX = "yxdp.node-tool/";
const TASK_NAMES = new Set(["task_create", "task_update", "task_list", "task_get"]);
function record(value, code) {
    if (typeof value !== "object" || value === null || Array.isArray(value))
        throw new Error(code);
    return value;
}
function clean(value, field, max, required = false) {
    if (value !== undefined && typeof value !== "string")
        throw new Error(`agent_task_${field}_invalid`);
    const text = String(value ?? "").trim();
    if (required && text.length === 0)
        throw new Error(`agent_task_${field}_invalid`);
    if (text.length > max)
        throw new Error(`agent_task_${field}_invalid`);
    return text;
}
function counts(tasks) {
    return {
        total: tasks.length,
        pending: tasks.filter((task) => task.status === "pending").length,
        in_progress: tasks.filter((task) => task.status === "in_progress").length,
        completed: tasks.filter((task) => task.status === "completed").length,
    };
}
export class DefaultAgentLocalTools {
    session;
    authorization;
    now;
    tools;
    constructor(session, specs, authorization, now = Date.now) {
        this.session = session;
        this.authorization = authorization;
        this.now = now;
        const selected = specs.filter((spec) => spec.owner === "node");
        if (selected.some((spec) => !TASK_NAMES.has(spec.name) || spec.execution_mode !== "immediate")) {
            throw new Error("agent_runtime_node_tool_spec_invalid");
        }
        this.tools = selected.map((spec) => this.tool(spec));
    }
    tool(spec) {
        return {
            name: spec.name,
            label: spec.label,
            description: spec.description,
            parameters: Type.Unsafe(spec.parameters),
            executionMode: "sequential",
            replay: "safe",
            execute: async (_toolCallId, rawArgs, _signal, _onUpdate, _context, invocation) => {
                const authorization = this.authorization();
                if (authorization === undefined)
                    throw new Error("agent_tool_authorization_missing");
                const args = record(rawArgs, "agent_task_args_invalid");
                const argsHash = canonicalSha256(args);
                const receiptKey = `${NODE_RECEIPT_PREFIX}${invocation.invocationId}`;
                const prior = await this.session.getRegister("fact.custom", receiptKey);
                if (prior !== undefined) {
                    const value = record(prior.value, "agent_task_receipt_invalid");
                    if (value.run_id !== authorization.runId || value.args_hash !== argsHash || value.tool_name !== spec.name) {
                        throw new Error("agent_task_invocation_conflict");
                    }
                    return this.result(value.result, invocation.invocationId);
                }
                const stateKey = `${TASK_STATE_PREFIX}${authorization.runId}`;
                const stored = await this.session.getRegister("fact.custom", stateKey);
                const state = stored === undefined
                    ? { next_id: 1, tasks: [] }
                    : record(stored.value, "agent_task_state_invalid");
                if (!Number.isSafeInteger(state.next_id) || !Array.isArray(state.tasks)) {
                    throw new Error("agent_task_state_invalid");
                }
                const tasks = state.tasks.map((task) => record(task, "agent_task_state_invalid"));
                const result = this.executeTask(spec.name, args, state.next_id, tasks);
                await this.session.setCustomFact(stateKey, {
                    next_id: spec.name === "task_create" ? state.next_id + 1 : state.next_id,
                    tasks,
                });
                await this.session.setCustomFact(receiptKey, {
                    run_id: authorization.runId,
                    attempt_id: authorization.attemptId,
                    invocation_id: invocation.invocationId,
                    tool_name: spec.name,
                    args_hash: argsHash,
                    result,
                });
                return this.result(result, invocation.invocationId);
            },
        };
    }
    executeTask(name, args, nextId, tasks) {
        if (name === "task_create") {
            if (tasks.length >= 20)
                return { ok: false, error: "task_limit_exceeded" };
            const now = new Date(this.now()).toISOString();
            const task = {
                task_id: String(nextId), subject: clean(args.subject, "subject", 120, true),
                description: clean(args.description, "description", 1000), status: "pending",
                metadata: args.metadata === undefined ? {} : record(args.metadata, "agent_task_metadata_invalid"),
                created_at: now, updated_at: now,
            };
            tasks.push(task);
            return { ok: true, task, task_id: String(nextId), counts: counts(tasks) };
        }
        if (name === "task_list")
            return { ok: true, tasks, counts: counts(tasks) };
        const taskId = clean(args.task_id, "task_id", 64, true);
        const task = tasks.find((candidate) => candidate.task_id === taskId);
        if (task === undefined)
            return { ok: false, error: "task_not_found", task_id: taskId };
        if (name === "task_get")
            return { ok: true, task, task_id: taskId, counts: counts(tasks) };
        if (name !== "task_update")
            throw new Error("agent_task_tool_invalid");
        if (args.status !== undefined) {
            const status = clean(args.status, "status", 32, true);
            if (!["pending", "in_progress", "completed"].includes(status))
                throw new Error("agent_task_status_invalid");
            task.status = status;
        }
        if (args.subject !== undefined)
            task.subject = clean(args.subject, "subject", 120, true);
        if (args.description !== undefined)
            task.description = clean(args.description, "description", 1000);
        if (args.metadata !== undefined)
            task.metadata = record(args.metadata, "agent_task_metadata_invalid");
        task.updated_at = new Date(this.now()).toISOString();
        return { ok: true, task, task_id: taskId, counts: counts(tasks) };
    }
    result(result, invocationId) {
        return {
            content: [{ type: "text", text: JSON.stringify(result) }],
            details: {
                schema_version: "agent-runtime.v1", invocation_id: invocationId,
                owner: "node", result,
            },
            terminate: false,
        };
    }
}
export async function settleSourceFailureTasks(session, runId, outcome, finalizationRef) {
    if (!["execution_failed", "insufficient_evidence"].includes(outcome))
        return;
    const key = `${TASK_STATE_PREFIX}${runId}`;
    const stored = await session.getRegister("fact.custom", key);
    if (stored === undefined)
        return;
    const state = record(stored.value, "agent_task_state_invalid");
    if (!Array.isArray(state.tasks))
        throw new Error("agent_task_state_invalid");
    let changed = false;
    const tasks = state.tasks.map((value) => {
        const task = record(value, "agent_task_state_invalid");
        if (task.status === "completed")
            return task;
        changed = true;
        return { ...task, status: "completed", updated_at: new Date().toISOString(),
            metadata: { ...record(task.metadata ?? {}, "agent_task_metadata_invalid"),
                outcome, closed_by: "host_source_finalization", finalization_ref: finalizationRef } };
    });
    if (changed)
        await session.setCustomFact(key, { ...state, tasks });
}
//# sourceMappingURL=default-agent-local-tools.js.map
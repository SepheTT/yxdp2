import assert from 'node:assert/strict';
import test from 'node:test';
import { MemorySessionRepo } from '@earendil-works/pi-agent-core';
import { YxdpPythonToolGateway } from '../providers/yxdp-python-tool-gateway.js';
import { DefaultAgentLocalTools } from '../runtime/default-agent-local-tools.js';
import { runtimeProfilePolicy } from '../runtime/runtime-profile.js';
test('Host material policy hides execution tools and rejects Python and local execution before effects', async () => {
    const repo = new MemorySessionRepo();
    const session = await repo.create({ id: 'material-prepare' });
    const originalFetch = globalThis.fetch;
    let starts = 0;
    globalThis.fetch = async (_input, init) => {
        starts++;
        const body = JSON.parse(String(init?.body));
        return new Response(JSON.stringify({ run_id: 'r', attempt_id: body.attempt_id,
            material_prepare_tools: ['list_skills', 'request_skill_selection'] }));
    };
    const authorization = { sessionId: 'material-prepare', runId: 'r', attemptId: 'a', grantId: 'g', grantToken: 'token' };
    const gateway = new YxdpPythonToolGateway({ baseUrl: 'http://fixture.invalid', serviceToken: 'x'.repeat(32),
        authorization: () => authorization, session, policy: runtimeProfilePolicy('default_agent_v1'),
        toolSpecs: [{ name: 'read_file', label: 'Read', description: 'read', parameters: { type: 'object' },
                owner: 'python', execution_mode: 'async_job', timeout_ms: 1000, replay_policy: 'safe', max_effect: 'read' }] });
    try {
        const identity = { run_id: 'r', attempt_id: 'a' };
        const payload = { context: { systemPrompt: 'read files and search', tools: [
                    { name: 'list_skills' }, { name: 'request_skill_selection' }, { name: 'read_file' },
                    { name: 'document_source_quote' }, { name: 'run_skill' }, { name: 'task_create' }
                ] } };
        const projected = await gateway.projectMaterialPreparation(identity, payload);
        assert.deepEqual(projected.context.tools.map(t => t.name), ['list_skills', 'request_skill_selection']);
        assert.match(projected.context.systemPrompt, /只发现并推荐/);
        assert.equal(payload.context.tools.length, 6);
        for (const name of ['list_files', 'read_file', 'document_source_quote', 'run_skill', 'task_create']) {
            await assert.rejects(gateway.assertDefaultAgentToolAllowed(identity, name), /material_prepare_tool_forbidden/);
        }
        await gateway.assertDefaultAgentToolAllowed(identity, 'list_skills');
        const local = new DefaultAgentLocalTools(session, [{ name: 'task_create', label: 'Task', description: 'task',
                parameters: { type: 'object' }, owner: 'node', execution_mode: 'immediate', timeout_ms: 1000,
                replay_policy: 'safe', max_effect: 'read' }], () => authorization, Date.now, name => gateway.assertDefaultAgentToolAllowed(identity, name));
        await assert.rejects(local.tools[0].execute('call', {}, undefined, undefined, undefined, { invocationId: 'local' }), /material_prepare_tool_forbidden/);
        await assert.rejects(gateway.tools[0].execute('call', {}, undefined, undefined, undefined, { invocationId: 'read' }), /material_prepare_tool_forbidden/);
        assert.equal(await session.getCustomFact('yxdp.tasks/r'), undefined);
        assert.equal(starts, 1);
    }
    finally {
        globalThis.fetch = originalFetch;
        await repo.close();
    }
});
test('per-run prepare policy does not persist into the next ordinary question', async () => {
    const repo = new MemorySessionRepo();
    const session = await repo.create({ id: 'material-policy-next-run' });
    const originalFetch = globalThis.fetch;
    globalThis.fetch = async (input, init) => new Response(JSON.stringify({
        run_id: String(input).includes('/r1/') ? 'r1' : 'r2', attempt_id: JSON.parse(String(init?.body)).attempt_id,
        ...(String(input).includes('/r1/') ? { material_prepare_tools: ['list_skills', 'request_skill_selection'] } : {}),
    }));
    const gateway = new YxdpPythonToolGateway({ baseUrl: 'http://fixture.invalid', serviceToken: 'x'.repeat(32),
        authorization: () => undefined, session, policy: runtimeProfilePolicy('default_agent_v1'), toolSpecs: [] });
    try {
        const payload = { context: { tools: [{ name: 'document_source_quote' }] } };
        await gateway.projectMaterialPreparation({ run_id: 'r1', attempt_id: 'a' }, payload);
        assert.equal(gateway.isMaterialPreparation({ run_id: 'r1', attempt_id: 'a' }), true);
        assert.equal(await gateway.projectMaterialPreparation({ run_id: 'r2', attempt_id: 'b' }, payload), payload);
        await gateway.assertDefaultAgentToolAllowed({ run_id: 'r2', attempt_id: 'b' }, 'document_source_quote');
    }
    finally {
        globalThis.fetch = originalFetch;
        await repo.close();
    }
});
//# sourceMappingURL=material-prepare-tools.test.js.map
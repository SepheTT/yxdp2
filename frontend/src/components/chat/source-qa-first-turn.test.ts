import assert from 'node:assert/strict';
import {parsePendingFirstTurn, pendingFirstTurnRequestBody} from './first-turn';
const base={submissionId:'new-id',content:'原问题',files:[],referencedFiles:[],sourceQaMode:'source_qa'};
const parsed=parsePendingFirstTurn(JSON.stringify(base));
assert.ok(parsed);
assert.equal(pendingFirstTurnRequestBody(parsed).source_qa_mode,'source_qa');
assert.equal(pendingFirstTurnRequestBody({...parsed,requestedSkillId:'skill'}).source_qa_mode,'enhanced');
assert.equal(pendingFirstTurnRequestBody({...parsed,files:[{fileId:'upload',displayName:'附件'}]}).source_qa_mode,'enhanced');
assert.equal(parsePendingFirstTurn(JSON.stringify({...base,sourceQaMode:'unrecognized'})),null);
assert.equal(pendingFirstTurnRequestBody({...parsed,sourceQaMode:undefined}).source_qa_mode,undefined);
for (const sourceQaMode of ['source_qa', 'enhanced'] as const) {
  const handoff = parsePendingFirstTurn(JSON.stringify({...base, contractVersion: 2, sourceQaMode}));
  assert.ok(handoff);
  assert.equal(handoff.contractVersion, 2);
  assert.deepEqual(pendingFirstTurnRequestBody(handoff), {
    content: base.content, client_message_id: base.submissionId, source_qa_mode: sourceQaMode,
  });
}
console.log('first request mode handoff and task boundary passed');

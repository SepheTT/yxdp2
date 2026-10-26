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
for (const includeLabelLibrary of [true, false]) {
  const handoff = parsePendingFirstTurn(JSON.stringify({...base, contractVersion: 2, includeLabelLibrary}));
  assert.ok(handoff);
  assert.equal(handoff.contractVersion, 2);
  assert.equal(handoff.includeLabelLibrary, includeLabelLibrary);
  assert.equal(pendingFirstTurnRequestBody(handoff).include_label_library, includeLabelLibrary);
  assert.equal(pendingFirstTurnRequestBody({...handoff, sourceQaMode: 'enhanced'}).include_label_library, includeLabelLibrary);
  for (const task of [{requestedSkillId: 'skill'},
    {files: [{fileId: 'upload', displayName: '附件'}]}, {sourceQaMode: undefined}]) {
    assert.equal('include_label_library' in pendingFirstTurnRequestBody({...handoff, ...task}), false);
  }
}
for (const includeLabelLibrary of ['false', 0, 1, null, {}, []]) {
  assert.equal(parsePendingFirstTurn(JSON.stringify({...base, includeLabelLibrary})), null);
}
assert.equal('includeLabelLibrary' in parsed, false);
assert.equal('include_label_library' in pendingFirstTurnRequestBody(parsed), false);
console.log('first request mode handoff and task boundary passed');

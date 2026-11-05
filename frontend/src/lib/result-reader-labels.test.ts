import {strict as assert} from 'node:assert';
import {resultObjectLabel} from './result-reader-labels';
import {externalBlockerLabel} from './external-facade';
assert.equal(resultObjectLabel('a'.repeat(64),3),'对象 3');
assert.equal(resultObjectLabel('处方 003'),'处方 003');
const label=externalBlockerLabel({code:'EXTERNAL_INPUT_CONTRACT_MISSING',message:'This skill version has no external interface metadata.'});
assert.match(label,/输入/);
assert.doesNotMatch(label,/EXTERNAL_|This skill/);

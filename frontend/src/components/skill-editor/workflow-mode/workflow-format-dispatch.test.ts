import assert from 'node:assert/strict';
import {storedFormatForRequestedVersion} from './workflow-format-dispatch';
const versions=[{skill_version_id:'new',compiled_dsl:{format:'general_workflow_v2'}},{skill_version_id:'old',compiled_dsl:{format:'workflow_v1'}}];
assert.equal(storedFormatForRequestedVersion(versions,'new'),'general_workflow_v2');
assert.equal(storedFormatForRequestedVersion(versions,'old'),'workflow_v1');
assert.equal(storedFormatForRequestedVersion(versions,'missing'),'__unreadable__');
assert.equal(storedFormatForRequestedVersion([],null),'__unreadable__');
assert.equal(storedFormatForRequestedVersion(versions,null),'general_workflow_v2');
console.log('exact stored workflow format passed');

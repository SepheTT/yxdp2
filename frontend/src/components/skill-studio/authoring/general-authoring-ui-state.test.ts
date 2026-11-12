import assert from 'node:assert/strict';
import { generalAuthoringSessionReasonMessage, authoringBlockingEntries } from './general-authoring-ui-state';
assert.equal(generalAuthoringSessionReasonMessage('route_unavailable'), '创建模型不可用，请联系管理员检查模型和模型服务是否已启用');
assert.equal(generalAuthoringSessionReasonMessage('base_version_conflict'), '基线版本已变化，请重新载入基线');
assert.equal(generalAuthoringSessionReasonMessage('unknown'), 'unknown');
assert.deepEqual(authoringBlockingEntries(['candidate_invalid', { code: 'host', message: '平台说明' }]), [
  { code: 'candidate_invalid', message: '本轮修改未通过校验' }, { code: 'host', message: '平台说明' },
]);
assert.deepEqual(authoringBlockingEntries(null), []);
console.log('shared authoring canvas state: 5 passed, 0 failed');

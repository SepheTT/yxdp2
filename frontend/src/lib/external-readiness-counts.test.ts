import { strict as assert } from 'node:assert';
import { externalReadinessCounts } from './external-facade';

const counts = externalReadinessCounts([
  ...Array.from({length: 21}, () => ({status: 'unsupported'})),
  {status: 'ready'}, {status: 'setup_required'}, {status: 'blocked'}, {status: 'future'},
]);
assert.deepEqual(counts, {total: 25, ready: 1, setup_required: 1, blocked: 1, unsupported: 21, unknown: 1});
assert.equal(counts.total, counts.ready + counts.setup_required + counts.blocked + counts.unsupported + counts.unknown);

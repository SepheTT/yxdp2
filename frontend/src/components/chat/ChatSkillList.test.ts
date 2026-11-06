import assert from 'node:assert/strict';
import test from 'node:test';
import { listSkills } from '@/lib/api';

test('chat requests wrapper exclusion; other skill lists keep their default', async () => {
  const previous = globalThis.fetch;
  const queries: URLSearchParams[] = [];
  globalThis.fetch = async url => {
    queries.push(new URL(String(url), 'http://test').searchParams);
    return Response.json({ success: true, data: [] });
  };
  try {
    await listSkills({ active_published: true, exclude_batch_wrappers: true });
    assert.equal(queries[0].get('active_published'), 'true');
    assert.equal(queries[0].get('exclude_batch_wrappers'), 'true');
    await listSkills({ active_published: true });
    assert.equal(queries[1].has('exclude_batch_wrappers'), false);
  } finally {
    globalThis.fetch = previous;
  }
});

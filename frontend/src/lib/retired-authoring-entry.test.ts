import assert from 'node:assert/strict';
import { NextRequest } from 'next/server';
import { GET } from '../app/(admin)/skill-studio/ai-create/route';
for (const [query, expected] of [
  ['', '/skill-studio/create'],
  ['kind=workflow', '/skill-studio/create?mode=workflow'],
  ['skill_id=a%2Fb&version_id=v%3F1&mode=revise&draft=old', '/skill-studio/create?skill_id=a%2Fb&version_id=v%3F1'],
  ['object_type=workflow&skill_id=s&version_id=v', '/skill-studio/create?skill_id=s&version_id=v&mode=workflow'],
  ['skill_id=s&skill_id=foreign&version_id=v&version_id=other', '/skill-studio/create'],
] as const) {
  const response = GET(new NextRequest(`https://example.test/skill-studio/ai-create?${query}`));
  assert.equal(response.status, 307);
  assert.equal(response.status, 307);
  assert.equal(response.headers.get('location'), expected);
}
console.log('retired authoring bookmarks: 5 passed, 0 failed');

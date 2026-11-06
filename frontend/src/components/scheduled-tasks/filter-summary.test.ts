import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {test} from 'node:test';

test('EX-015 available skill count is never presented as an applied filter count',()=>{
 const page=readFileSync('src/app/(reviewer)/scheduled-tasks/page.tsx','utf8');
 assert.equal(/已启用能力筛选\s*\{distinctSkills\.length\}/.test(page), false);
 assert.equal(/可选能力\s*\{distinctSkills\.length\}/.test(page), true);
});

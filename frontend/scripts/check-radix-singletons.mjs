import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { execFileSync } from 'node:child_process';
import path from 'node:path';
const lock=JSON.parse(readFileSync('package-lock.json','utf8'));
const names=[...new Set(Object.keys(lock.packages).filter(p=>p.includes('/@radix-ui/')).map(p=>p.split('/node_modules/').at(-1).replace(/^node_modules\//,'')))];
const paths=execFileSync('npm',['ls',...names,'--all','--parseable'],{encoding:'utf8'}).trim().split('\n');
const copies=new Map();
for (const dir of new Set(paths)) {
  const pkg=JSON.parse(readFileSync(path.join(dir,'package.json'),'utf8'));
  if (!names.includes(pkg.name)) continue;
  copies.set(pkg.name,[...(copies.get(pkg.name)||[]),dir]);
}
for (const name of names) assert.equal(copies.get(name)?.length,1,`${name} must resolve to one physical copy: ${copies.get(name)}`);
console.log(`Radix singleton check: ${names.length} packages, one physical copy each`);

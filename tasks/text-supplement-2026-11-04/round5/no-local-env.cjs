// Test/build preload: hide local dotenv and secret files before any tool reads them.
const fs = require('node:fs');
const path = require('node:path');
const blocked = (file) => typeof file === 'string' && /^(?:\.env(?:\..*)?|secrets?(?:\..*)?)$/i.test(path.basename(file));
for (const name of ['statSync','lstatSync','readFileSync','openSync']) {
  const original = fs[name];
  fs[name] = function(file,...args) {
    if (blocked(file)) { const e = new Error('local configuration hidden for verification'); e.code='ENOENT'; throw e; }
    return original.call(this,file,...args);
  };
}
for (const name of ['stat','lstat','readFile','open']) {
  const original=fs.promises[name];
  fs.promises[name]=async function(file,...args) {
    if (blocked(file)) {const e=new Error('local configuration hidden for verification');e.code='ENOENT';throw e;}
    return original.call(this,file,...args);
  };
}

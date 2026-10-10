import assert from 'node:assert/strict';
import { test } from 'node:test';
import { versionToEditorDraft } from './useSkillEditorState';
import type { SkillVersion } from '@/lib/api';

test('workflow start fields remain visible in the professional editor with their exact declared types', () => {
  const fields=[{key:'files',label:'本次材料',type:'list<file>',required:true}, {key:'note',label:'说明',type:'text'}];
  const version={skill_id:'flow',skill_version_id:'saved',runtime_mode:'workflow',input_schema:{source:'workflow_v2_start',fields}} as unknown as SkillVersion;
  assert.deepEqual(versionToEditorDraft(version).input_schema, fields);
});
test('existing prompt editor fields and unsupported raw schemas keep their original behavior', () => {
  const fields=[{key:'input',label:'本次输入',type:'textarea',required:true}];
  const version={skill_id:'ability',skill_version_id:'saved',input_schema:{source:'prompt_editor',fields}} as unknown as SkillVersion;
  assert.deepEqual(versionToEditorDraft(version).input_schema,fields);
  assert.deepEqual(versionToEditorDraft({...version,input_schema:{properties:{input:{type:'string'}}}}).input_schema,[]);
});

"use client";
import { useEffect, useState } from 'react';
import { getAuthoringForm, getLibraryFile, type LibraryFile } from '@/lib/api';
import { OutputSample } from '../../authoring-v3/TrialCompare';

/** Samples are design references; only read a form still linked to this exact version. */
export function WorkflowReferenceSamples({ skillId, versionId, formDraftId }: { skillId: string; versionId: string; formDraftId?: string }) {
  const [files, setFiles] = useState<Array<{ id: string; file?: LibraryFile }>>([]);
  const [notice, setNotice] = useState('');
  useEffect(() => {
    let active = true; setFiles([]); setNotice('');
    if (!formDraftId) { setNotice('这个版本没有关联的参考样例。'); return; }
    void getAuthoringForm(formDraftId).then(async form => {
      if (form.generation?.apply_result?.skill_id !== skillId || form.generation.apply_result.version_id !== versionId) {
        if (active) setNotice('原表单已关联其他版本；不使用当前表单的样例解释这个版本。'); return;
      }
      const samples = form.form.assets.filter(a => a.role === 'output_sample');
      const loaded = await Promise.all(samples.map(async a => ({ id: a.file_id, file: await getLibraryFile(a.file_id).catch(() => undefined) })));
      if (active) { setFiles(loaded); if (!loaded.length) setNotice('未提供输出参考样例，请核对实际结果。'); }
    }).catch(() => { if (active) setNotice('无法读取参考样例，或你没有访问原表单的权限。'); });
    return () => { active = false; };
  }, [skillId, versionId, formDraftId]);
  return <section aria-label="参考样例" className="space-y-3"><h4 className="text-sm font-semibold">参考样例</h4>
    <p className="text-xs text-muted-foreground">用于人工对照输出；样例不代表结果已通过业务正确性检查。</p>
    {notice && <p role="status" className="text-sm">{notice}</p>}
    {files.map(item => <OutputSample key={item.id} id={item.id} file={item.file} />)}
  </section>;
}

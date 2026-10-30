"use client";

import {useRef, useState} from 'react';
import {Button} from '@/components/ui/button';
import {Card, CardContent, CardHeader, CardTitle} from '@/components/ui/card';
import {importDecisionPackage, waitForDecisionPackage, type AuthoringFormDraft, type AbilityAuthoringFormInput} from '@/lib/api';
import {formError} from './use-authoring-form';

export function DecisionSource({draft, dirty, disabled, onSaved, onNext}: {
  draft: AuthoringFormDraft | null; dirty: boolean; disabled: boolean;
  onSaved: (draft: AuthoringFormDraft) => Promise<void>; onNext: () => void;
}) {
  const [busy, setBusy] = useState(false), [error, setError] = useState('');
  const input = useRef<HTMLInputElement>(null);
  const identity = `${draft?.form_draft_id}:${draft?.revision}`;
  const live = useRef(identity); live.current = identity;
  const locked = disabled || dirty || busy || !draft;
  const waiting = draft?.assist?.decision_package_wait;
  // 大多数技能用不到规则包：默认只占一行，等待中或出错时展开。
  const [opened, setOpened] = useState(false);
  const open = opened || !!waiting || !!error;
  async function upload(file: File) {
    if (locked || !draft) return;
    const at = identity;
    const replacing = !!(draft.form as AbilityAuthoringFormInput).decision;
    if (replacing && !window.confirm('上传后会替换已有评分规则，需要重新核对和试跑。确定替换？')) return;
    setBusy(true); setError('');
    try {
      let rulePackage: Record<string, unknown>;
      try {
        rulePackage = JSON.parse((await file.text()).replace(/^\uFEFF/, ''));
        if (!rulePackage || typeof rulePackage !== 'object' || Array.isArray(rulePackage)) throw new Error();
      } catch { if (live.current === at) setError('文件不是有效的规则包 JSON，请开发人员检查后重新上传。'); return; }
      if (live.current !== at) return;
      const value = await importDecisionPackage(draft.form_draft_id, draft.revision, rulePackage, replacing);
      if (live.current !== at) return;
      await onSaved(value); onNext();
    } catch (reason) { if (live.current === at) setError(formError(reason)); }
    finally { setBusy(false); }
  }
  const fileInput = <input ref={input} aria-label="上传规则包文件" type="file" accept=".json,application/json" hidden disabled={locked}
    onChange={event => { const file = event.target.files?.[0]; event.target.value = ''; if (file) void upload(file); }}/>;
  if (!open) return <div id="authoring-rule-package" tabIndex={-1} className="scroll-mt-20 text-sm">
    <Button variant="link" className="h-auto p-0" onClick={() => setOpened(true)}>需要按固定评分标准打分？上传开发人员整理的规则包</Button>{fileInput}
  </div>;
  return <Card id="authoring-rule-package" tabIndex={-1} className="scroll-mt-20">
    <CardHeader><CardTitle className="text-base">上传规则包（由开发人员整理）</CardTitle></CardHeader>
    <CardContent className="space-y-3">
      <p className="text-sm">需要按固定标准评分或判断时，可请开发人员整理规则包，再把 JSON 文件上传到这里。上传后逐章核对评分规则，并用实际材料试跑。</p>
      {waiting && <p role="status" className="text-sm">等待规则包{waiting.stale ? '：需求已有修改，之前请人整理的规则包可能过期，请与开发人员核对。' : '，拿到后在这里上传。'}</p>}
      {(!draft || dirty) && <p className="text-sm">请先等待草稿保存完成，再上传或记录等待状态。</p>}
      <div className="flex flex-wrap gap-2"><Button variant="outline" disabled={locked} onClick={() => input.current?.click()}>{busy ? '正在保存…' : '选择规则包文件'}</Button>
        {(!waiting || waiting.stale) && <Button variant="ghost" disabled={locked} onClick={async () => {
          if (locked || !draft) return;
          const at = identity; setBusy(true); setError('');
          try { const value = await waitForDecisionPackage(draft.form_draft_id, draft.revision); if (live.current === at) await onSaved(value); }
          catch (reason) { if (live.current === at) setError(formError(reason)); }
          finally { setBusy(false); }
        }}>我已找开发人员整理，稍后上传</Button>}</div>
      <p className="text-xs text-muted-foreground">等待期间仍可继续按描述创建和试跑。</p>
      {fileInput}
      {error && <p role="alert" className="text-sm">{error}</p>}
    </CardContent>
  </Card>;
}

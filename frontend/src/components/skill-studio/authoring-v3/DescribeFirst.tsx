"use client";
import { useEffect, useRef, useState } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { draftAuthoringFormFromText, type AuthoringFormTextDraft } from "@/lib/api";

const EXAMPLES = [
  ["检查表格", "请核对表格中的每条记录，按我提供的标准列出问题、原因和原文位置。"],
  ["检查病历", "请按我提供的要求检查病历，列出问题、判断依据和原文位置。"],
  ["整理资料", "请阅读我提供的资料，整理主要内容，并列出对应的原文位置。"],
  ["通读写评价", "请通读一份材料，结合全部内容写评价，说明理由和出处。"],
] as const;

/** Input lives in the form, including before the first suggestion succeeds. */
export function DescribeFirst({ text, onText, onFill, onSkip, onSave, onResume, disabled, materials, saveStatus, guidance, skipDisabled }: {
  text: string; onText: (text: string) => void;
  onFill: (draft: AuthoringFormTextDraft, text: string) => Promise<void> | void;
  onSkip: (text: string) => void;
  onSave: () => Promise<boolean>; onResume: () => void;
  disabled: boolean; materials: React.ReactNode; saveStatus: React.ReactNode;
  guidance?: React.ReactNode;
  skipDisabled?: boolean;
}) {
  const [busy, setBusy] = useState(false), [error, setError] = useState(false);
  const [example, setExample] = useState<string | null>(null);
  const alive = useRef(true), current = useRef(text), lock = useRef(false);
  current.current = text;
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  async function organize() {
    if (lock.current) return;
    lock.current = true; setBusy(true); setError(false);
    const captured = text;
    try {
      if (!await onSave() || !alive.current || current.current !== captured) return;
      const result = await draftAuthoringFormFromText(captured);
      if (alive.current && current.current === captured) await onFill(result, captured);
    } catch { if (alive.current) setError(true); }
    finally { lock.current = false; if (alive.current) setBusy(false); }
  }
  return <Card className="min-w-0"><CardHeader>
    <CardTitle className="text-base"><label htmlFor="describe-text">你想让助手帮你做什么？</label></CardTitle>
    <p className="text-sm text-muted-foreground">像交代同事一样写就行。可以先写主要要求，后面再补充。</p>
  </CardHeader><CardContent className="space-y-4">
    <Textarea id="describe-text" rows={10} value={text} readOnly={disabled} onChange={event => onText(event.target.value)}
      placeholder="写清要做什么、按什么判断、希望得到怎样的结果。" />
    <div className="flex flex-wrap gap-2" aria-label="需求示例">{EXAMPLES.map(([label, value]) => <Button key={label} variant="outline" size="sm" disabled={disabled || busy}
      onClick={() => text ? setExample(value) : onText(value)}>{label}</Button>)}</div>
    {example && <div className="space-y-2 rounded-md border p-3"><p className="text-sm">{example}</p><p className="text-xs text-muted-foreground">示例只帮助表达，不会直接改变你的要求。</p>
      <Button variant="outline" size="sm" onClick={() => { onText(example); setExample(null); }}>用示例替换当前文字</Button>
      <Button variant="ghost" size="sm" onClick={() => setExample(null)}>保留当前文字</Button></div>}
    {materials}
    <div role="status" className="text-sm text-muted-foreground">{saveStatus}</div>
    {error && <p role="alert" className="text-sm text-danger-fg">这次没整理好，你写的内容还在。可以重试，或按提示继续补充。</p>}
    {guidance}
    <div className="flex flex-wrap gap-2">
      <Button disabled={busy || disabled || !text.trim()} onClick={() => void organize()}>{busy ? "正在整理…" : "帮我整理"}</Button>
      <Button variant="outline" disabled={busy || disabled} onClick={() => void onSave()}>保存，稍后继续</Button>
      <Button variant="ghost" disabled={busy || disabled} onClick={onResume}>继续上次的创建</Button>
      <Button variant="outline" disabled={disabled || busy || skipDisabled} onClick={() => onSkip(text)}>自己填写</Button>
    </div>
  </CardContent></Card>;
}

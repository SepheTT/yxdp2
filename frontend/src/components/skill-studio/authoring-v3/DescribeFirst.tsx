"use client";

import { useEffect, useRef, useState } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { draftAuthoringFormFromText, type AuthoringFormTextDraft } from "@/lib/api";
import { formError, useAuthoringLeaveGuard } from "./use-authoring-form";

/** First screen of a new ability: say it once in plain words, or go straight to the form. */
export function DescribeFirst({ onFill, onSkip, onQuestions, disabled, materials }: {
  onQuestions?: (text: string) => void;
  onFill: (draft: AuthoringFormTextDraft, text: string) => void; onSkip: (text: string) => void; disabled: boolean; materials: React.ReactNode;
}) {
  const [text, setText] = useState("");
  useAuthoringLeaveGuard(!!onQuestions && !!text);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // A result belongs to this first screen only: once it is left (another draft loaded,
  // form opened, page unmounted) a late response is dropped instead of filling that form.
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  async function organize() {
    setBusy(true); setError(null);
    try {
      const result = await draftAuthoringFormFromText(text);
      if (alive.current) onFill(result, text);
    }
    // The text stays in the box; the form was not changed.
    catch (err) { if (alive.current) { setError(formError(err)); setBusy(false); } }
  }
  return <Card className="min-w-0">
    <CardHeader><CardTitle className="text-base"><label htmlFor="describe-text">把需求写下来，或者整段贴进来</label></CardTitle>
      <p className="text-sm text-muted-foreground">{onQuestions ? '原话会完整保留。接下来登记检查方面，再按固定问题逐条补充；没有助手也能走完，未确认内容不会进入正文。' : '写清楚查什么、凭什么判断、结果要什么样。写不全没关系，下一步助手会帮你看漏了什么；平台只按你的原话分段，不替你补写。'}</p></CardHeader>
    <CardContent className="space-y-3">
      <Textarea id="describe-text" rows={10} value={text} readOnly={disabled || (!onQuestions && busy)} onChange={event => setText(event.target.value)}
        placeholder="例如：每次上传一份……，帮我逐条看……是否……，按……来判断，结果给……看，列出有问题的地方和原文位置。" />
      {error && <p role="alert" className="text-sm text-danger-fg">{error}</p>}
      {materials}
      <div className="flex flex-wrap gap-2">
        {onQuestions ? <><Button disabled={disabled || !text.trim()} onClick={() => onQuestions(text)}>按问题补充</Button>
          <Button variant="outline" disabled={disabled} onClick={() => onQuestions(text)}>先保存不完整草稿，自己填写</Button></> : <>
          <Button disabled={busy || disabled || !text.trim()} onClick={() => void organize()}>{busy ? "正在整理…" : "下一步：让助手看一遍"}</Button>
          <Button variant="outline" disabled={busy || disabled} onClick={() => onSkip(text)}>先不贴，下一步分段写</Button></>}
      </div>
    </CardContent>
  </Card>;
}

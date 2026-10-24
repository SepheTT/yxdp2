"use client";

import { useEffect, useRef, useState } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { draftAuthoringFormFromText, type AuthoringFormTextDraft } from "@/lib/api";
import { formError } from "./use-authoring-form";

/** First screen of a new ability: say it once in plain words, or go straight to the form. */
export function DescribeFirst({ onFill, onSkip, disabled }: {
  onFill: (draft: AuthoringFormTextDraft, text: string) => void; onSkip: (text: string) => void; disabled: boolean;
}) {
  const [text, setText] = useState("");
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
    <CardHeader><CardTitle className="text-base"><label htmlFor="describe-text">用大白话说说你要做什么</label></CardTitle>
      <p className="text-sm text-muted-foreground">写清要处理什么、查什么、按什么判断、结果给谁看，不用分栏。整理时只分你的原话，不替你补写。</p></CardHeader>
    <CardContent className="space-y-3">
      <Textarea id="describe-text" rows={10} value={text} readOnly={busy || disabled} onChange={event => setText(event.target.value)}
        placeholder="例如：每次上传一份……，帮我逐条看……是否……，按……来判断，结果给……看，列出有问题的地方和原文位置。" />
      {error && <p role="alert" className="text-sm text-danger-fg">{error}</p>}
      <div className="flex flex-wrap gap-2">
        <Button disabled={busy || disabled || !text.trim()} onClick={() => void organize()}>{busy ? "正在整理…" : "帮我整理成表单"}</Button>
        <Button variant="outline" disabled={busy || disabled} onClick={() => onSkip(text)}>直接填表</Button>
      </div>
    </CardContent>
  </Card>;
}

"use client";
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import type { AuthoringEntry } from '@/lib/api';
import { routeLabels, suggestedRoute } from './authoring-entry-model';

/** Describes the existing form path, never a new execution choice. */
export function CreationPlanCard({ entry, saved, onEdit }: {entry: AuthoringEntry; saved: boolean; onEdit: () => void}) {
  const route = entry.route || suggestedRoute(entry.suggestion);
  const unsupported = route === "batch" && !!entry.suggestion?.batch_plan?.unsupported_reason;
  return <Card role="region" aria-label="我打算这样做"><CardHeader><CardTitle className="text-base">我打算这样做</CardTitle></CardHeader>
    <CardContent className="space-y-3 text-sm">
      {entry.suggestion?.fallback ? <p role="status">这次没整理好，原话仍保留。可以返回重试，也可以按已有引导继续填写。</p> : route && <p>{routeLabels[route]}</p>}
      {unsupported && saved && <p role="status">你写的要求已保存。目前还不能把这些检查完整地一起完成，完成支持后可继续。</p>}
      <p className="text-muted-foreground">这是整理建议；请继续核对已有内容。保存草稿不代表已经试用或发布。</p>
      <details><summary className="cursor-pointer">查看你最初说的要求</summary><p className="mt-2 whitespace-pre-wrap break-words">{entry.original_text}</p></details>
      <Button variant="outline" size="sm" onClick={onEdit}>修改原话</Button>
    </CardContent></Card>;
}

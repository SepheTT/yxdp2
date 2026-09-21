"use client";
import { useState } from "react";
import { API_BASE, getAuthToken } from "@/lib/api";

export function isSourceQaInvocation(inv: {args?: unknown; result?: unknown}) {
  let result: any = inv.result;
  if (typeof result === "string") { try { result = JSON.parse(result); } catch { result = null; } }
  const args = inv.args && typeof inv.args === "object" ? inv.args as Record<string, unknown> : {};
  return args.mode === "source_qa" || result?.mode === "source_qa";
}

export function SourceQaSources({ value, sessionId }: {value: any; sessionId: string}) {
  const [opened, setOpened] = useState<Record<string, string>>({});
  if (!value || value.version !== "source-qa/v1") return null;
  async function open(id: string) {
    try {
    const response = await fetch(`${API_BASE}/chat/sessions/${sessionId}/source-qa/${value.turn_id}/sources/${id}`, {headers: {Authorization: `Bearer ${getAuthToken()}`}});
    const data = await response.json();
    setOpened(old => ({...old, [id]: response.ok ? data.text : "来源已变化、不可访问或加载失败。"}));
    } catch { setOpened(old => ({...old, [id]: "来源加载失败，请稍后重试。"})); }
  }
  return <section className="my-2 rounded border p-3 text-sm" data-testid="source-qa-result">
    <p className="text-muted-foreground">资料问答 · 未独立语义核验</p>
    <p className="text-xs">本次文本处理已结束，不代表全文穷尽或语义已获认证。</p>
    {Object.entries(value.sources || {}).map(([id, source]: [string, any]) =>
      <div key={id} className="mt-2">
        <button type="button" className="underline" onClick={() => open(id)}>[{id}] {source.title} · 第{source.page}页</button>
        {opened[id] !== undefined && <pre className="whitespace-pre-wrap mt-2 text-xs">{opened[id]}</pre>}
      </div>)}
  </section>;
}

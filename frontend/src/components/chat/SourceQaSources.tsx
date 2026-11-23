"use client";
import { useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import { plainLatex, remarkPlainLatex } from "@/lib/plain-latex";
import remarkGfm from "remark-gfm";
import { API_BASE, getAuthToken } from "@/lib/api";
import {RuntimeLimitNotice} from '@/components/skill-run/RuntimeLimitNotice';

export function isSourceQaInvocation(inv: {args?: unknown; result?: unknown}) {
  let result: any = inv.result;
  if (typeof result === "string") { try { result = JSON.parse(result); } catch { result = null; } }
  const args = inv.args && typeof inv.args === "object" ? inv.args as Record<string, unknown> : {};
  return args.mode === "source_qa" || result?.mode === "source_qa";
}

// Transform Markdown text nodes only. Never descend into links, code or HTML.
export function sourceCitationPlugin(allowed: Set<string>) {
  return () => (tree: any) => {
    const walk = (node: any) => {
      if (["link", "linkReference", "code", "inlineCode", "html"].includes(node.type)) return;
      if (!Array.isArray(node.children)) return;
      node.children = node.children.flatMap((child: any) => {
        if (child.type !== "text") { walk(child); return [child]; }
        const parts: any[] = []; let end = 0;
        for (const match of child.value.matchAll(/\[(S[1-9][0-9]*)\]/g)) {
          if (!allowed.has(match[1])) continue;
          if (match.index > end) parts.push({type: "text", value: child.value.slice(end, match.index)});
          parts.push({type: "sourceCitation", data: {hName: "button", hProperties: {"data-source-id": match[1]}, hChildren: [{type: "text", value: match[0]}]}});
          end = match.index + match[0].length;
        }
        if (!parts.length) return [child];
        if (end < child.value.length) parts.push({type: "text", value: child.value.slice(end)});
        return parts;
      });
    };
    walk(tree);
  };
}

type Source = {text: string; title?: string; page?: number; locator?: string;
  source_type?: string; match_label?: string; package_version?: string; data_license?: string};
type Loaded = {state: "loading" | "error" | "ready"; message?: string; value?: Source};
export type SourceQaRetryScope = { doc_ids?: string[]; collection_ids?: string[]; file_ids?: string[] };

export function SourceQaSources({ value, sessionId, body, onPrefillEnhanced, retryPrefilled }: {
  value: any;
  sessionId: string;
  body: string;
  onPrefillEnhanced?: (question: string, scope: SourceQaRetryScope) => void;
  retryPrefilled?: boolean;
}) {
  const [active, setActive] = useState<string | null>(null);
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const panel = useRef<HTMLDivElement>(null);
  const serial = useRef(0);
  useEffect(() => { if (active) panel.current?.focus(); }, [active]);
  if (!value || !["source-qa/v1", "source-qa/v2"].includes(value.version)) return null;
  const sources = value.sources || {};
  const display = value.display;
  const operationNotice = display?.operation_notice;
  const execution = display?.execution || (value.status === "success" ? "generated" : value.status === "cancelled" ? "cancelled" : "incomplete");
  const label: Record<string, string> = {retrieving: "正在检索", supplementing: "正在补充读取", reading: "正在阅读资料", generating: "正在生成", verifying: "正在核验引用", generated: "已生成", cancelled: "已取消", incomplete: "未完成"};
  // Display-only compatibility: preserve historical database body/hash verbatim.
  const answer = value.version === "source-qa/v1" ? body.replace(/^\*\*资料问答 · 未独立语义核验\*\*\s*\n\n/, "") : body;
  async function open(id: string) {
    if (!Object.prototype.hasOwnProperty.call(sources, id)) return;
    const request = ++serial.current;
    setActive(id); setLoaded({state: "loading"});
    try {
      const response = await fetch(`${API_BASE}/chat/sessions/${encodeURIComponent(sessionId)}/source-qa/${encodeURIComponent(value.turn_id)}/sources/${encodeURIComponent(id)}`, {headers: {Authorization: `Bearer ${getAuthToken()}`}});
      if (request !== serial.current) return;
      if (!response.ok) {
        const error = await response.json().catch(() => null);
        if (request !== serial.current) return;
        setLoaded({state: "error", message: response.status === 401 || response.status === 403 ? "当前没有查看此来源的权限，请确认登录与资料授权。" : response.status === 409 ? (error?.detail === "label_source_package_changed" ? "说明书库版本已变，不能按旧引用展开。" : "原文或版本已变化，不能按旧引用展开。") : response.status === 404 ? "此来源已不可用。" : "来源服务暂时不可用，请稍后重试。"});
        return;
      }
      const data = await response.json();
      if (request === serial.current) setLoaded({state: "ready", value: data});
    } catch { if (request === serial.current) setLoaded({state: "error", message: "网络连接失败，请检查连接后重试。"}); }
  }
  const location = (s: any) => s?.page != null ? `第${s.page}页` : s?.locator || "原文片段";
  const metadata = (s: Partial<Source>) => s.source_type === "label_package"
    ? <span className="text-xs text-muted-foreground">{s.match_label} · 数据包 {s.package_version} · 授权状态：{s.data_license}</span> : null;
  return <section className="min-w-0 my-2" data-testid="source-qa-result">
    <RuntimeLimitNotice value={value.runtime_limits} />
    <p className="mb-3 text-xs text-muted-foreground">资料问答 · {label[execution] || "状态未知"}
      {execution === "generated" ? " · 回答生成后未再用模型核对" : ""}
    </p>
    <div className="prose prose-sm max-w-none break-words dark:prose-invert [&_pre]:overflow-x-auto">
      <ReactMarkdown remarkPlugins={[[remarkGfm, { singleTilde: false }], remarkPlainLatex, sourceCitationPlugin(new Set(Object.keys(sources)))]} components={{
        button: ({node, ...props}: any) => {
          const id = node?.properties?.["data-source-id"] || node?.properties?.dataSourceId;
          return <button type="button" className="mx-0.5 rounded px-1 text-primary underline underline-offset-2 focus-visible:outline focus-visible:outline-2" aria-label={`查看来源${id}`} onClick={() => open(String(id))}>{props.children}</button>;
        },
      }}>{answer}</ReactMarkdown>
    </div>
    {value.technical_details?.error_code && <details className="mt-3 text-xs text-muted-foreground">
      <summary className="cursor-pointer">技术详情</summary>
      <pre className="mt-2 whitespace-pre-wrap break-words">{value.technical_details.error_code}</pre>
    </details>}
    {operationNotice?.origin === "host" && operationNotice.turn_id === value.turn_id &&
      operationNotice.external_operations === "executed" &&
      <aside className="mt-3 border-l-2 pl-3 text-xs text-muted-foreground" aria-label="本次操作状态">
        <span className="font-medium">操作状态 · </span>{operationNotice.text}
      </aside>}
    {display?.retrieval_notice?.origin === "host" && display.retrieval_notice.kind === "ranking_degraded" &&
      <aside className="mt-3 text-xs text-muted-foreground" aria-label="检索状态">{display.retrieval_notice.text}</aside>}
    {value.completeness === "partial" && <p className="mt-3 text-sm text-muted-foreground">这是部分回答；尚不能确认的内容见正文说明。</p>}
    {value.completeness === "insufficient" && <p className="mt-3 text-sm text-muted-foreground">当前依据不足；请结合正文中的缺口补充资料。</p>}
    {(display?.answer_scope?.host_gaps || []).map((gap: any, i: number) => <p key={i} className="mt-2 text-sm text-muted-foreground">本回答引用的表格尚未读全{gap.expected_rows != null ? `（已读取${gap.delivered_rows ?? 0}/${gap.expected_rows}行，含表头）` : "（结构成员无法确认完整）"}，相关条目不能视为完整名单。</p>)}
    {Object.keys(sources).length > 0 && <details className="mt-4 border-t pt-2 text-sm">
      <summary className="cursor-pointer rounded focus-visible:outline focus-visible:outline-2">来源（{Object.keys(sources).length}）</summary>
      <ul className="mt-2 space-y-2">{Object.entries(sources).map(([id, source]: [string, any]) => <li key={id}><button type="button" className="text-left underline underline-offset-2 focus-visible:outline focus-visible:outline-2" onClick={() => open(id)}>[{id}] {source.title} · {location(source)}</button><div>{metadata(source)}</div></li>)}</ul>
    </details>}
    {active && <div ref={panel} tabIndex={-1} className="mt-3 rounded-lg border bg-surface-subtle p-4 text-sm focus-visible:outline focus-visible:outline-2" aria-label={`来源${active}`}>
      <div className="flex items-start justify-between gap-3"><h4 className="font-medium">[{active}] {loaded?.value?.title || sources[active]?.title} · {location(loaded?.value || sources[active])}</h4><button type="button" className="shrink-0 underline focus-visible:outline focus-visible:outline-2" onClick={() => {serial.current++; setActive(null);}}>收起</button></div>
      <div aria-live="polite" className="mt-2">
        {metadata(loaded?.value || sources[active])}
        {sources[active]?.recognition_notice && <p className="mb-2 text-xs text-muted-foreground">{sources[active].recognition_notice}</p>}
        {loaded?.state === "loading" ? "正在读取并核对来源…" : loaded?.state === "error" ? <><p>{loaded.message}</p><button type="button" className="mt-2 underline" onClick={() => open(active)}>重试加载来源</button></> : <p className="whitespace-pre-wrap break-words">{plainLatex(loaded?.value?.text ?? "")}</p>}
      </div>
    </div>}
    {typeof value.question === "string" && value.question.trim() && value.scope && (onPrefillEnhanced || retryPrefilled) && <div className="mt-4 text-sm">
      {onPrefillEnhanced && <button type="button" className="rounded border px-3 py-1.5 focus-visible:outline focus-visible:outline-2" onClick={() => onPrefillEnhanced(value.question, value.scope)}>重新回答并尝试核对</button>}
      {retryPrefilled && <p className="mt-2 text-xs text-muted-foreground">已预填原问题和资料范围，请确认后发送新请求。原答案保持不变；来源按当前权限和版本重新读取，可能与原回答不同。</p>}
    </div>}
  </section>;
}

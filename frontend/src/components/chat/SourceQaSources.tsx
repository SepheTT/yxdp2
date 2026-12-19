"use client";
import React, { createContext, useContext, useEffect, useId, useMemo, useRef, useState } from "react";
import type { Components } from "react-markdown";
import { plainLatex } from "@/lib/plain-latex";
import { CitationOriginalImages } from "./CitationOriginalImages";
import { MarkdownRenderer } from "./MarkdownRenderer";
import { useCanViewTechnicalDetails } from "@/lib/technical-details-access";
import { AdminTechnicalDetails } from "@/components/shared/AdminTechnicalDetails";
import { Button } from "@/components/ui/button";
import { getRunResultStatus } from "@/lib/run-result-status";
import { isSourceQaResult, prepareSourceQaAnswer, sourceQaFailureReason, sourceQaCitationLabels, sourceQaLabel, sourceQaLegacyRecognitionNotice, type SourceQaResult, type SourceQaRetryScope, type SourceQaSource } from "./source-qa-presentation";
export type { SourceQaRetryScope } from "./source-qa-presentation";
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

type Loaded = {state: "loading"} | {state: "error"; message: string} | {state: "ready"; value: SourceQaSource};
type ActiveSource = {id: string; anchor: string; block: string; trigger: HTMLButtonElement};

type MarkdownNode = {
  type: string;
  value?: string;
  children?: MarkdownNode[];
  data?: {hName?: string; hProperties?: Record<string, string>};
};

function sourceAnswerCitations(sources: Record<string, SourceQaSource>) {
  return () => (tree: MarkdownNode) => {
    let next = 0;
    const illustrated = new Set<string>();
    function walk(node: MarkdownNode, block?: MarkdownNode, insideTable = false) {
      if (["link", "linkReference", "code", "inlineCode", "html", "image"].includes(node.type)) return;
      const owner = node.type === "table" || node.type === "listItem" && !insideTable
        || node.type === "paragraph" && !block ? node : block;
      if (!node.children) return;
      node.children = node.children.flatMap(child => {
        if (child.type !== "text" || !child.value) {
          walk(child, owner, insideTable || node.type === "table");
          return [child];
        }
        const parts: MarkdownNode[] = [];
        let end = 0;
        for (const match of child.value.matchAll(/\[(S[1-9][0-9]*)\]/g)) {
          if (match.index > end) parts.push({type: "text", value: child.value.slice(end, match.index)});
          const id = match[1];
          if (Object.prototype.hasOwnProperty.call(sources, id)) {
            const anchor = String(++next);
            const holder = owner?.data?.hProperties?.["data-qa-block"] ?? anchor;
            if (owner) {
              const visualId = illustrated.has(id) ? "" : id;
              illustrated.add(id);
              owner.data = {...owner.data, hProperties: {...owner.data?.hProperties, "data-qa-block": holder, "data-qa-visual-ids": [owner.data?.hProperties?.["data-qa-visual-ids"], visualId].filter(Boolean).join(" ")}};
            }
            parts.push({type: "sourceCitation", data: {hName: "button", hProperties: {
              "data-qa-ref": id, "data-qa-anchor": anchor, "data-qa-owner": owner ? holder : "",
            }}});
          } else parts.push({type: "text", value: "（这处出处未能核对）"});
          end = match.index + match[0].length;
        }
        if (!parts.length) return [child];
        if (end < child.value.length) parts.push({type: "text", value: child.value.slice(end)});
        return parts;
      });
    }
    walk(tree);
    const unbound = Object.keys(sources).filter(id => !illustrated.has(id) && sources[id]?.page && sources[id]?.source_type !== "label_package");
    if (unbound.length) tree.children?.push({type:"unboundSourceVisuals",data:{hName:"div",hProperties:{"data-qa-visual-tail":unbound.join(" ")}}});
  };
}

const SourceCitationContext = createContext<{
  activeAnchor?: string;
  panelId: string;
  sources: Record<string, SourceQaSource>;
  citationLabels: Map<string, string>;
  open: (selection: ActiveSource) => Promise<void>;
  close: () => void;
  after: (block: unknown, ids: unknown) => React.ReactNode;
} | null>(null);

function SourceAfter({block, ids}: {block: unknown; ids: unknown}) {
  return useContext(SourceCitationContext)?.after(block, ids) ?? null;
}

const sourceQaMarkdownComponents: Components = {
    button: function CitationButton({node}) {
      const { activeAnchor, panelId, sources, citationLabels, open, close } = useContext(SourceCitationContext)!;
      const props = node?.properties ?? {};
      const id = String(props["data-qa-ref"] ?? "");
      const anchor = String(props["data-qa-anchor"] ?? "");
      const block = String(props["data-qa-owner"] ?? "");
      const expanded = activeAnchor === anchor;
      return <button type="button" className="mx-0.5 rounded border border-primary/20 bg-surface-raised px-1.5 text-xs text-primary"
        aria-expanded={expanded} aria-controls={expanded ? panelId : undefined}
        title={sourceQaLabel(sources[id])}
        onClick={event => expanded ? close() : void open({id, anchor, block, trigger: event.currentTarget})}>
        {citationLabels.get(id) ?? sourceQaLabel(sources[id])}
      </button>;
    },
    p: ({node, children}) => <><p>{children}</p><SourceAfter block={node?.properties?.["data-qa-block"]} ids={node?.properties?.["data-qa-visual-ids"]}/></>,
    li: ({node, children, className}) => <li className={className}>{children}<SourceAfter block={node?.properties?.["data-qa-block"]} ids={node?.properties?.["data-qa-visual-ids"]}/></li>,
    table: ({node, children}) => <><table>{children}</table><SourceAfter block={node?.properties?.["data-qa-block"]} ids={node?.properties?.["data-qa-visual-ids"]}/></>,
    div: ({node, children, ...props}) => node?.properties?.["data-qa-visual-tail"]
      ? <SourceAfter block={undefined} ids={node.properties["data-qa-visual-tail"]}/>
      : <div {...props}>{children}</div>,
  };

export function SourceQaSources({ value, sessionId, body, presentation, onPrefillEnhanced, retryPrefilled, onRetry, retryLabel = "重试", sourceQaRetryPrefilled }: {
  value: SourceQaResult;
  sessionId: string;
  body: string;
  presentation?: ReturnType<typeof prepareSourceQaAnswer>;
  onPrefillEnhanced?: (question: string, scope: SourceQaRetryScope) => void;
  retryPrefilled?: boolean;
  onRetry?: () => void;
  retryLabel?: string;
  sourceQaRetryPrefilled?: "scope" | "question";
}) {
  const [active, setActive] = useState<ActiveSource | null>(null);
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const panel = useRef<HTMLDivElement>(null);
  const serial = useRef(0);
  const panelId = useId();
  const canViewTechnical = useCanViewTechnicalDetails();
  const citationLabels = useMemo(() => sourceQaCitationLabels(value?.sources ?? {}), [value?.sources]);
  useEffect(() => { if (active) panel.current?.focus(); }, [active]);
  if (!isSourceQaResult(value)) return null;
  const sources = value.sources ?? {};
  const display = value.display;
  const operationNotice = display?.operation_notice;
  const answer = presentation ?? prepareSourceQaAnswer(value, body);
  const failed = value.status === "failed" || value.status === "cancelled";
  const errorCode = value.technical_details?.error_code;

  function close() {
    serial.current++;
    setActive(null);
    setLoaded(null);
    active?.trigger.focus();
  }

  async function open(selection: ActiveSource) {
    if (!Object.prototype.hasOwnProperty.call(sources, selection.id)) return;
    const request = ++serial.current;
    setActive(selection);
    setLoaded({state: "loading"});
    try {
      const response = await fetch(`${API_BASE}/chat/sessions/${encodeURIComponent(sessionId)}/source-qa/${encodeURIComponent(value.turn_id)}/sources/${encodeURIComponent(selection.id)}`, {headers: {Authorization: `Bearer ${getAuthToken()}`}});
      if (request !== serial.current) return;
      if (!response.ok) {
        const error = await response.json().catch(() => null);
        if (request !== serial.current) return;
        setLoaded({state: "error", message: response.status === 401 || response.status === 403 ? "当前没有查看此来源的权限，请确认登录与资料授权。" : response.status === 409 ? (error?.detail === "label_source_package_changed" ? "说明书库版本已变，不能按旧引用展开。" : "原文或版本已变化，不能按旧引用展开。") : response.status === 404 ? "此来源已不可用。" : "来源服务暂时不可用，请稍后重试。"});
        return;
      }
      const data = await response.json();
      if (request === serial.current) setLoaded({state: "ready", value: data});
    } catch {
      if (request === serial.current) setLoaded({state: "error", message: "网络连接失败，请检查连接后重试。"});
    }
  }

  const source = active ? {...sources[active.id], ...(loaded?.state === "ready" ? loaded.value : {})} : undefined;
  const legacyRecognitionNotice = sourceQaLegacyRecognitionNotice(source);
  const card = active && <section id={panelId} ref={panel} tabIndex={-1} aria-label={`原文 · ${sourceQaLabel(source)}`}
    className="my-2 rounded-lg border bg-surface-subtle p-3 text-sm focus-visible:outline focus-visible:outline-2">
    <div className="flex items-start justify-between gap-3">
      <strong>{sourceQaLabel(source)}</strong>
      <button type="button" className="shrink-0 text-primary underline" onClick={close}>收起原文</button>
    </div>
    {source?.source_type === "label_package" && <div className="mt-1 text-xs text-muted-foreground">
      {[source.match_label, source.data_license && `授权状态：${source.data_license}`].filter(Boolean).join(" · ")}
      {source.package_version && <AdminTechnicalDetails>{() => <p>数据包 {source.package_version}</p>}</AdminTechnicalDetails>}
    </div>}
    {legacyRecognitionNotice && !answer.reasons.includes(legacyRecognitionNotice) && <p role="note" className="mt-2 text-xs text-warning-fg">{legacyRecognitionNotice}</p>}
    <div aria-live="polite" className="mt-2">
      {loaded?.state === "loading" ? "正在读取原文…" : loaded?.state === "error"
        ? <><p>{loaded.message}</p><button type="button" className="mt-2 underline" onClick={() => void open(active)}>重试加载来源</button></>
        : <p className="whitespace-pre-wrap break-words">{plainLatex(source?.text ?? "")}</p>}
    </div>
  </section>;

  const after = (block: unknown, ids: unknown) => <>
    {active && block === active.block ? card : null}
    <CitationOriginalImages requests={String(ids || "").split(" ").filter(id => sources[id]?.page && sources[id]?.source_type !== "label_package").map(id => ({
      path: `/chat/sessions/${encodeURIComponent(sessionId)}/source-qa/${encodeURIComponent(value.turn_id)}/sources/${encodeURIComponent(id)}/citation-visuals`,
      label: `出处 ${id.replace(/^S/, "")} · ${citationLabels.get(id) ?? sourceQaLabel(sources[id])}`,
    }))} />
  </>;


  return <section className="my-2 min-w-0" data-testid="source-qa-result">
    {!failed && <RuntimeLimitNotice value={value.runtime_limits} technical={canViewTechnical} />}
    {failed ? <div role="status" className="flex items-center justify-between gap-3 rounded-lg border border-warning-border bg-warning-bg px-3 py-2 text-sm text-warning-fg">
      <span>{[getRunResultStatus({status: value.status})?.label, sourceQaFailureReason(value)].filter(Boolean).join(" · ")}</span>
      {value.status === "failed" && onRetry && <Button variant="outline" size="sm" onClick={onRetry}>{retryLabel}</Button>}
    </div> : <>
      <SourceCitationContext.Provider value={{activeAnchor: active?.anchor, panelId, sources, citationLabels, open, close, after}}>
        <MarkdownRenderer content={answer.body} className="prose prose-sm max-w-none break-words dark:prose-invert [&_pre]:overflow-x-auto"
          remarkPlugins={[sourceAnswerCitations(sources)]} components={sourceQaMarkdownComponents} />
      </SourceCitationContext.Provider>
      {active && !active.block ? card : null}
      {answer.reasons.length > 0 && <p role="note" className="mt-3 rounded-md bg-warning-bg px-3 py-2 text-sm text-warning-fg">{answer.reasons.join("")}</p>}
      {display?.retrieval_notice?.origin === "host" && display.retrieval_notice.kind === "ranking_degraded" &&
        <p className="mt-3 text-xs text-muted-foreground">{display.retrieval_notice.reason === "full_text_timeout" ? "没能查完全部资料，可能还有相关内容。" : "有些资料可能没查到。"}</p>}
      {value.completeness === "partial" && <p className="mt-3 text-sm text-muted-foreground">还有些内容无法确认，请看回答中的说明。</p>}
      {value.completeness === "insufficient" && <p className="mt-3 text-sm text-muted-foreground">当前依据不足，可以补充资料后再问。</p>}
      {!!display?.answer_scope?.host_gaps?.length && <p className="mt-3 text-sm text-warning-fg">引用的表格没有读全，不能把列出的项目当成完整名单。</p>}
    </>}
    {sourceQaRetryPrefilled && <p className="mt-2 text-xs text-muted-foreground" role="status">{sourceQaRetryPrefilled === "scope" ? "已带入原问题和资料范围，请确认后发送。" : "已带入原问题，请重新选择要查的资料。"}</p>}
    {errorCode && <AdminTechnicalDetails className="mt-2">{() => <pre className="whitespace-pre-wrap break-words">{errorCode}</pre>}</AdminTechnicalDetails>}
    {operationNotice?.origin === "host" && operationNotice.turn_id === value.turn_id &&
      operationNotice.external_operations === "executed" &&
      <aside className="mt-3 border-l-2 pl-3 text-xs text-muted-foreground" aria-label="本次操作状态">{operationNotice.text}</aside>}
    {!failed && value.question?.trim() && value.scope && (onPrefillEnhanced || retryPrefilled) && <div className="mt-4 text-sm">
      {onPrefillEnhanced && <Button type="button" variant="outline" size="sm" onClick={() => onPrefillEnhanced(value.question!, value.scope!)}>尝试再核对</Button>}
      {retryPrefilled && <p className="mt-2 text-xs text-muted-foreground">已带入原问题和资料范围，请确认后发送。</p>}
    </div>}
  </section>;
}

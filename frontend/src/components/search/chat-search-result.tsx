"use client";

import type { ChatSession } from "@/lib/api";
import { markdownExcerptText } from "@/lib/markdown-utils";

export function getChatSearchHref(session: ChatSession): string {
  const href = `/chat/${encodeURIComponent(session.session_id)}`;
  return session.matched_message_id
    ? `${href}#message-${encodeURIComponent(session.matched_message_id)}` : href;
}

/** React text nodes keep stored HTML and search expressions inert. */
export function SearchHighlight({ text, query }: { text: string; query: string }) {
  const keyword = query.trim();
  if (!keyword) return <>{text}</>;
  const parts: React.ReactNode[] = [];
  let start = 0;
  let index = text.toLowerCase().indexOf(keyword.toLowerCase());
  while (index >= 0) {
    parts.push(text.slice(start, index));
    parts.push(<mark key={index} className="rounded bg-yellow-100 text-yellow-950">{text.slice(index, index + keyword.length)}</mark>);
    start = index + keyword.length;
    index = text.toLowerCase().indexOf(keyword.toLowerCase(), start);
  }
  parts.push(text.slice(start));
  return <>{parts}</>;
}

function searchExcerpt(snippet: string) {
  const excerpt = snippet.trim();
  if (/【(?:部分内容未经核实|未经核实)|^(?:部分内容未经核实】|未经核实：)|(?:与原文矛盾，未显示|未能核实、未发布)：/.test(excerpt)) {
    return { notice: "部分内容需核对，打开对话查看原因。" };
  }
  // Search receives a bounded substring, without the original source map.
  // Do not use a clipped marker or notice as ordinary text.
  if (/\[S\d*$|【[^】]*$|^S\d+\]/.test(excerpt)) {
    return { notice: "打开对话查看原文。" };
  }
  if (/^(?:\[S\d+\]\s*)+$/.test(excerpt)) return { notice: "打开对话查看出处。" };

  const markdown = snippet.split("\n").map(line => {
    const numberedHeading = /^[ \t]*(?:#{1,6}\s+|\*\*)\d{1,3}[.．、)]\s*/;
    const unnumbered = line.replace(numberedHeading, prefix => prefix.replace(/\d{1,3}[.．、)]\s*$/, ""));
    if (unnumbered.includes("`")) return unnumbered;
    // Only remove unmistakable citation runs in prose, not a standalone business code.
    return unnumbered.replace(/(?:\[S\d+\]){2,}(?!\[|\()/g, "");
  }).join("\n");
  const text = markdownExcerptText(markdown);
  return text ? { text } : { notice: "打开对话查看原文。" };
}

export function ChatSearchMatch({ session, query }: { session: ChatSession; query: string }) {
  const time = session.matched_at || session.last_message_at || session.updated_at;
  const excerpt = session.match_snippet && searchExcerpt(session.match_snippet);
  return <>
    {excerpt && excerpt.text ? <div className="line-clamp-2 text-xs text-muted-foreground">
      <SearchHighlight text={excerpt.text} query={query} />
    </div> : null}
    {excerpt && excerpt.notice && <p className="text-xs text-muted-foreground">{excerpt.notice}</p>}
    <time dateTime={time} className="text-[10px] text-muted-foreground">
      {new Date(time).toLocaleString("zh-CN", { hour12: false })}
    </time>
  </>;
}


export function chatSearchErrorMessage(error: unknown): string {
  return error instanceof Error && /[\u4e00-\u9fff]/.test(error.message)
    ? error.message : "搜索失败，请稍后重试";
}

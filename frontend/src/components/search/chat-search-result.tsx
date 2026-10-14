"use client";

import type { ChatSession } from "@/lib/api";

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

export function ChatSearchMatch({ session, query }: { session: ChatSession; query: string }) {
  const time = session.matched_at || session.last_message_at || session.updated_at;
  return <>
    {session.match_snippet ? <div className="line-clamp-2 text-xs text-muted-foreground">
      <SearchHighlight text={session.match_snippet} query={query} />
    </div> : null}
    <time dateTime={time} className="text-[10px] text-muted-foreground">
      {new Date(time).toLocaleString("zh-CN", { hour12: false })}
    </time>
  </>;
}


export function chatSearchErrorMessage(error: unknown): string {
  return error instanceof Error && /[\u4e00-\u9fff]/.test(error.message)
    ? error.message : "搜索失败，请稍后重试";
}

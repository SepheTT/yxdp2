"use client";
import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { getSupplementTrace, type SupplementOperation, type BodyPair } from "@/lib/api";
import { SupplementDetail } from "./TextSupplementShared";
const TraceContext = createContext<SupplementOperation[]>([]);
export function DiagnosticSupplementProvider({
  doc,
  pair,
  children,
}: {
  doc: string;
  pair: BodyPair;
  children: ReactNode;
}) {
  const [items, setItems] = useState<SupplementOperation[]>([]),
    [error, setError] = useState("");
  useEffect(() => {
    let alive = true;
    setItems([]);
    setError("");
    if (doc && pair.parse_run_id && pair.projection_id)
      void getSupplementTrace(doc, 0, pair)
        .then((r) => {
          if (alive) setItems(r.items);
        })
        .catch(() => {
          if (alive) setError("正文补录痕迹加载失败，请重新打开诊断重试。");
        });
    return () => {
      alive = false;
    };
  }, [doc, pair.parse_run_id, pair.projection_id]);
  return (
    <TraceContext.Provider value={items}>
      {error ? (
        <p role="alert" className="text-xs text-danger-fg">
          {error}
        </p>
      ) : null}
      {children}
    </TraceContext.Provider>
  );
}
export function DiagnosticSupplementTrace({
  doc,
  page,
  pair,
  block,
  text,
  sourceStart = 0,
}: {
  doc: string;
  page: number;
  pair: BodyPair;
  block: string;
  text?: string;
  sourceStart?: number;
}) {
  const items = useContext(TraceContext).filter(
    (op) => op.page_no === page && op.effective_ranges?.some((range) => range.block_id === block),
  );
  if (text === undefined)
    return (
      <>
        {items.map((op) => (
          <SupplementDetail key={op.operation_id} doc={doc} item={op} />
        ))}
      </>
    );
  const points = Array.from(text),
    parts: ReactNode[] = [];
  let end = 0;
  const ranges = items
    .flatMap((op) =>
      (op.effective_ranges || [])
        .filter(
          (r) =>
            r.block_id === block && r.end > sourceStart && r.start < sourceStart + points.length,
        )
        .map((r) => ({
          start: Math.max(0, r.start - sourceStart),
          end: Math.min(points.length, r.end - sourceStart),
          op,
        })),
    )
    .sort((a, b) => a.start - b.start);
  for (const r of ranges) {
    if (r.start < end) continue;
    parts.push(points.slice(end, r.start).join(""));
    parts.push(
      <span
        key={r.start}
        className={
          r.op.operation_kind === "correct_text"
            ? "underline decoration-dotted decoration-primary underline-offset-4"
            : "border-l-2 border-info-border bg-info-bg pl-1"
        }
      >
        {points.slice(r.start, r.end).join("")}
      </span>,
    );
    end = r.end;
  }
  parts.push(points.slice(end).join(""));
  return <>{parts}</>;
}

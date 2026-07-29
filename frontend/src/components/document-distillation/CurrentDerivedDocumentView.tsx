"use client";

import React, { useEffect, useState } from "react";
import { ChevronDown, ChevronRight, FileText, Table2 } from "lucide-react";

import {
  getCurrentDerivedDocument,
  type CurrentDerivedDocument,
} from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

/** Path nodes are objects like { axis, cell_id, text } on the wire; older
    payloads used bare strings. Anything without readable text is dropped
    rather than stringified into [object Object]. */
function headerNodeText(node: unknown): string {
  if (typeof node === "string" || typeof node === "number") return String(node).trim();
  if (node && typeof node === "object" && !Array.isArray(node)) {
    const text = (node as Record<string, unknown>).text;
    if (typeof text === "string" || typeof text === "number") return String(text).trim();
  }
  return "";
}

function headerPathLabels(raw: unknown): string[] {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return [];
  return Object.values(raw as Record<string, unknown>)
    .filter(Array.isArray)
    .map((path) => path.map(headerNodeText).filter(Boolean).join(" › "))
    .filter(Boolean);
}

export function CurrentDerivedDocumentView({
  documentId,
  onOpenPdf,
}: {
  documentId: string;
  onOpenPdf: (page: number) => void;
}) {
  const [result, setResult] = useState<CurrentDerivedDocument | null>(null);
  const [expanded, setExpanded] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    setError("");
    void getCurrentDerivedDocument(documentId)
      .then(setResult)
      .catch((cause) =>
        setError(cause instanceof Error ? cause.message : String(cause)),
      );
  }, [documentId]);

  if (error) {
    return <div className="px-5 py-12 text-sm text-danger-fg">{error}</div>;
  }
  if (!result) {
    return (
      <div className="px-5 py-12 text-center text-sm text-muted-foreground">
        正在加载当前整理结果…
      </div>
    );
  }
  if (!result.current_version) {
    return (
      <div className="px-5 py-16 text-center">
        <FileText className="mx-auto size-8 text-muted-foreground" />
        <h3 className="mt-3 text-sm font-semibold">尚未发布整理结果</h3>
        <p className="mt-1 text-sm text-muted-foreground">
          原文已经可以独立用于问答；只有在需要结构化整理时才创建定向整理。
        </p>
      </div>
    );
  }

  return (
    <div>
      <section className="border-b px-5 py-4">
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant="success">
            当前 v{result.current_version.version_number}
          </Badge>
          <span className="text-sm text-muted-foreground">
            {result.item_count} 条已批准内容
          </span>
        </div>
        {result.objective?.text ? (
          <div className="mt-3">
            <div className="text-xs font-medium text-muted-foreground">
              本次整理目标
            </div>
            <p className="mt-1 text-sm leading-6">{result.objective.text}</p>
          </div>
        ) : null}
      </section>
      {result.sections.map((section) => (
        <section key={section.section} className="border-b">
          <div className="bg-surface-subtle/50 px-5 py-3">
            <h3 className="text-sm font-semibold">{section.section}</h3>
            <p className="mt-1 text-xs text-muted-foreground">
              {section.items.length} 条 · 第 {section.page_numbers.join(", ") || "-"} 页
            </p>
          </div>
          <div className="divide-y divide-faint">
            {section.items.map((item) => {
              const open = expanded === item.item_id;
              return (
                <article key={item.item_id}>
                  <button
                    type="button"
                    className="flex w-full items-start gap-2 px-5 py-4 text-left"
                    aria-expanded={open}
                    onClick={() => setExpanded(open ? "" : item.item_id)}
                  >
                    {open ? (
                      <ChevronDown className="mt-1 size-4 shrink-0 text-muted-foreground" />
                    ) : (
                      <ChevronRight className="mt-1 size-4 shrink-0 text-muted-foreground" />
                    )}
                    <span className="min-w-0 flex-1">
                      <span className="block text-sm font-medium leading-6">
                        {item.statement_text}
                      </span>
                      <span className="mt-1 flex flex-wrap gap-2 text-xs text-muted-foreground">
                        <span>第 {item.page_numbers.join(", ") || "-"} 页</span>
                        {item.was_edited ? <Badge variant="outline">编辑后保留</Badge> : null}
                        {item.evidence.some((ref) => ref.table_id) ? (
                          <Badge variant="outline">
                            <Table2 className="mr-1 size-3" />
                            表格来源
                          </Badge>
                        ) : null}
                      </span>
                    </span>
                  </button>
                  {open ? (
                    <div className="space-y-4 border-t bg-background px-10 py-4">
                      {item.was_edited ? (
                        <div>
                          <div className="text-xs font-medium text-muted-foreground">
                            原始陈述
                          </div>
                          <p className="mt-1 text-sm">{item.original_statement_text}</p>
                        </div>
                      ) : null}
                      {item.evidence.map((ref, index) => {
                        const headerPaths = headerPathLabels(
                          ref.cell_header_paths,
                        );
                        return (
                          <div
                            key={`${item.item_id}:${index}`}
                            className="border-l-2 border-border pl-4"
                          >
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <span className="text-xs text-muted-foreground">
                                原文依据 {index + 1} · 第 {ref.page_no || "-"} 页
                              </span>
                              {ref.page_no ? (
                                <Button
                                  size="sm"
                                  variant="ghost"
                                  onClick={() => onOpenPdf(Number(ref.page_no))}
                                >
                                  查看原文
                                </Button>
                              ) : null}
                            </div>
                            {headerPaths.length ? (
                              <p className="mt-2 text-xs text-muted-foreground">
                                表头路径：{[...new Set(headerPaths)].join("；")}
                              </p>
                            ) : null}
                            <p className="mt-2 whitespace-pre-wrap text-sm leading-6">
                              {ref.quote_text}
                            </p>
                          </div>
                        );
                      })}
                    </div>
                  ) : null}
                </article>
              );
            })}
          </div>
        </section>
      ))}
    </div>
  );
}

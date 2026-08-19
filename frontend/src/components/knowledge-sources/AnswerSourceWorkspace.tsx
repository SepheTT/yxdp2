"use client";

import { BookOpen, ExternalLink, FileText } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  answerSourceSelections,
  knowledgeSourceForRef,
  type KnowledgeGrounding,
} from "@/lib/knowledge-grounding";
import { cn } from "@/lib/utils";

export function AnswerSourceWorkspace({
  grounding,
  selectedRef,
  onSelectRef,
  onOpenOriginal,
}: {
  grounding?: KnowledgeGrounding | null;
  selectedRef?: string | null;
  onSelectRef: (sourceRef: string) => void;
  onOpenOriginal?: (sourceRef: string) => void;
}) {
  const selections = answerSourceSelections(grounding);
  if (selections.length === 0) return null;
  const selected = selectedRef ? knowledgeSourceForRef(grounding, selectedRef) : null;
  const selectedGroup = selections.find((entry) => (
    entry.sources.some((source) => source.source_ref === selected?.source_ref)
  )) || selections[0];
  const activeSource = selected || selectedGroup.sources[0] || null;
  const visibleExcerpts = [
    activeSource?.excerpt,
    ...selectedGroup.group.excerpts,
  ].filter((excerpt, index, all): excerpt is string => (
    Boolean(excerpt) && all.indexOf(excerpt) === index
  )).slice(0, 2);

  return (
    <section className="border-t border-faint pt-4" aria-label="引用文献">
      <div className="mb-2 flex items-center justify-between gap-2">
        <h3 className="flex items-center gap-2 text-sm font-semibold text-foreground">
          <BookOpen className="size-4 text-primary" aria-hidden="true" />
          引用文献
        </h3>
        <span className="text-[11px] text-muted-foreground">{selections.length} 份</span>
      </div>
      <ul className="max-h-48 space-y-1 overflow-y-auto pr-1" aria-label="本次回答引用的文献">
        {selections.map((entry, index) => {
          const ref = entry.sources[0]?.source_ref;
          const active = entry === selectedGroup;
          return (
            <li key={entry.group.key}>
              <button
                type="button"
                className={cn(
                  "flex w-full items-start gap-2 rounded-lg px-2.5 py-2 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                  active ? "bg-primary/8 text-foreground" : "text-muted-foreground hover:bg-surface-subtle hover:text-foreground",
                )}
                onClick={() => ref && onSelectRef(ref)}
              >
                <span className={cn(
                  "mt-0.5 flex size-5 shrink-0 items-center justify-center rounded-full text-[10px] font-semibold",
                  active ? "bg-primary text-primary-foreground" : "bg-surface-subtle text-muted-foreground",
                )}>{index + 1}</span>
                <span className="min-w-0">
                  <span className="block break-words text-xs font-medium">{entry.group.documentName}</span>
                  <span className="mt-0.5 block text-[11px] leading-4 text-muted-foreground">{entry.group.locatorLabel}</span>
                </span>
              </button>
            </li>
          );
        })}
      </ul>

      {selectedGroup ? (
        <div className="mt-3 rounded-xl border border-faint bg-background/70 p-3" data-testid="pi-source-excerpt">
          <div className="flex items-start gap-2">
            <FileText className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
            <div className="min-w-0">
              <p className="break-words text-xs font-medium text-foreground">{selectedGroup.group.documentName}</p>
              <p className="mt-0.5 text-[11px] text-muted-foreground">{selectedGroup.group.locatorLabel}</p>
            </div>
          </div>
          {visibleExcerpts.map((excerpt, index) => (
            <blockquote key={index} className="mt-2 whitespace-pre-wrap border-l-2 border-primary/35 pl-2 text-xs leading-5 text-muted-foreground">
              {excerpt}
            </blockquote>
          ))}
          {activeSource ? (
            <Button
              size="sm"
              variant="ghost"
              className="mt-2 h-7 px-2 text-xs"
              disabled={!onOpenOriginal}
              onClick={() => onOpenOriginal?.(activeSource.source_ref)}
            >
              <ExternalLink className="size-3.5" aria-hidden="true" />
              查看原文
            </Button>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}

"use client";

import React from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

export type ReferencedFile = {
  file_id: string;
  doc_id?: string | null;
  original_name: string;
  is_searchable: boolean;
  visibility_scope: string;
  /** Backend-reported storage_status snapshot. When "missing", the
   * underlying local file has been deleted off disk; the chat runtime
   * will hard-fail on send, so we surface the state visually to stop
   * users from submitting a doomed request. */
  storage_status?: string | null;
};

type ReferencedFileChipsProps = {
  files: ReferencedFile[];
  onRemove: (fileId: string) => void;
};

export const ReferencedFileChips = React.memo(function ReferencedFileChips({
  files,
  onRemove,
}: ReferencedFileChipsProps) {
  if (files.length === 0) return null;

  return (
    <div className="flex flex-wrap gap-1.5 mb-2">
      {files.map((f) => {
        const isMissing = f.storage_status === "missing";
        const badgeClass = isMissing
          ? "border-destructive bg-danger-bg text-destructive"
          : f.is_searchable
            ? "border-success-border bg-success-bg text-success-fg"
            : "border-warning-border bg-warning-bg text-warning-fg";
        const icon = isMissing ? "⚠️" : f.is_searchable ? "📚" : "⚡";
        const title = isMissing
          ? "源文件已丢失（storage_status=missing）。发送会被后端拒绝，请先移除或重新上传。"
          : "移除引用";
        return (
          <Badge
            key={f.file_id}
            variant="outline"
            className={`gap-1 text-xs pr-1 ${badgeClass}`}
            title={isMissing ? title : undefined}
          >
            <span className="text-[10px] mr-0.5">{icon}</span>
            {f.original_name.length > 20
              ? f.original_name.slice(0, 17) + "..."
              : f.original_name}
            {isMissing ? (
              <span className="ml-0.5 text-[10px] font-semibold">已丢失</span>
            ) : null}
            <Button
              variant="ghost"
              size="sm"
              className="ml-1 h-4 w-4 p-0 rounded-full hover:bg-secondary text-xs"
              onClick={() => onRemove(f.file_id)}
              title={title}
            >
              ×
            </Button>
          </Badge>
        );
      })}
    </div>
  );
});

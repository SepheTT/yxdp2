"use client";

import React from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

export type ReferencedFile = {
  file_id: string;
  original_name: string;
  is_searchable: boolean;
  visibility_scope: string;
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
      {files.map((f) => (
        <Badge
          key={f.file_id}
          variant="outline"
          className={`gap-1 text-xs pr-1 ${
            f.is_searchable
              ? "border-success-border bg-success-bg text-success-fg"
              : "border-warning-border bg-warning-bg text-warning-fg"
          }`}
        >
          <span className="text-[10px] mr-0.5">
            {f.is_searchable ? "📚" : "⚡"}
          </span>
          {f.original_name.length > 20
            ? f.original_name.slice(0, 17) + "..."
            : f.original_name}
          <Button
            variant="ghost"
            size="sm"
            className="ml-1 h-4 w-4 p-0 rounded-full hover:bg-secondary text-xs"
            onClick={() => onRemove(f.file_id)}
            title="移除引用"
          >
            ×
          </Button>
        </Badge>
      ))}
    </div>
  );
});

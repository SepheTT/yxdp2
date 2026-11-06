"use client";

import React from 'react';
import { AlertCircle, BookOpen, Loader2, X } from 'lucide-react';
import { Button } from '@/components/ui/button';

export type ReferencedFile = {
  file_id: string; doc_id?: string | null; original_name: string; is_searchable: boolean;
  visibility_scope: string; storage_status?: string | null;
};

export const ReferencedFileChips = React.memo(function ReferencedFileChips({ files, onRemove, disabled = false }: {
  files: ReferencedFile[]; onRemove: (fileId: string) => void; disabled?: boolean;
}) {
  return <>{files.map(file => {
    const missing = file.storage_status === 'missing';
    const status = missing ? '已丢失' : file.is_searchable ? '可检索' : '解析中';
    const Icon = missing ? AlertCircle : file.is_searchable ? BookOpen : Loader2;
    const color = missing ? 'border-danger-border bg-danger-bg text-danger-fg' : file.is_searchable ? 'border-success-border bg-success-bg text-success-fg' : 'border-warning-border bg-warning-bg text-warning-fg';
    return <span key={file.file_id} title={`${file.original_name} · ${status}`} className={`inline-flex max-w-[280px] items-center gap-2 rounded-sm border px-2 py-1 text-xs ${color}`}>
      <Icon className="size-4 shrink-0" aria-hidden="true" /><span className="min-w-0"><span className="block truncate">{file.original_name}</span><span className="block text-[11px]">{status}</span></span>
      <Button type="button" variant="ghost" size="icon" className="size-6 shrink-0" disabled={disabled} onClick={() => onRemove(file.file_id)} aria-label={`移除引用 ${file.original_name}`}><X className="size-3.5" /></Button>
    </span>;
  })}</>;
});

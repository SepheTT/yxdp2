"use client";

import { Badge } from "@/components/ui/badge";
import { Sheet, SheetContent, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import type { SnapshotDetail } from "@/lib/api";

type Props = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  detail: SnapshotDetail | null;
};

export function SnapshotDetailSheet({ open, onOpenChange, detail }: Props) {
  if (!detail) return null;

  const { manifest, source, compiled, access_level } = detail;

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent className="w-[520px] sm:w-[600px] overflow-y-auto">
        <SheetHeader>
          <SheetTitle className="text-base">版本快照详情</SheetTitle>
        </SheetHeader>

        <div className="space-y-4 pt-4 text-xs">
          {/* Manifest info */}
          <div className="space-y-1.5">
            <div className="font-medium text-foreground">基本信息</div>
            <div className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-muted-foreground">
              <span>版本</span>
              <span className="font-mono font-medium text-foreground">{manifest.version_label || "—"}</span>
              <span>digest</span>
              <span className="font-mono">{manifest.content_digest}</span>
              <span>发布时间</span>
              <span>{manifest.published_at?.replace("T", " ").slice(0, 19) || "—"}</span>
              <span>runtime</span>
              <span className="font-mono">{manifest.runtime_adapter || "—"}</span>
              <span>pack_format</span>
              <span className="font-mono">{manifest.pack_format || "—"}</span>
            </div>
          </div>

          {/* File inventory */}
          <div className="space-y-1.5">
            <div className="font-medium text-foreground">文件清单</div>
            {manifest.source_files?.length > 0 && (
              <div className="space-y-0.5">
                <div className="text-muted-foreground">source/</div>
                {manifest.source_files.map((f) => (
                  <div key={f.name} className="flex items-center gap-2 pl-3">
                    <span className="font-mono">{f.name}</span>
                    <span className="text-muted-foreground">{f.size}B</span>
                  </div>
                ))}
              </div>
            )}
            {manifest.compiled_files?.length > 0 && (
              <div className="space-y-0.5">
                <div className="text-muted-foreground">compiled/</div>
                {manifest.compiled_files.map((f) => (
                  <div key={f.name} className="flex items-center gap-2 pl-3">
                    <span className="font-mono">{f.name}</span>
                    <span className="text-muted-foreground">{f.size}B</span>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Source content (full access only) */}
          {access_level === "full" && source && Object.keys(source).length > 0 && (
            <div className="space-y-1.5">
              <div className="font-medium text-foreground">Source 内容</div>
              {Object.entries(source).map(([name, content]) => (
                <div key={name} className="space-y-0.5">
                  <div className="flex items-center gap-2">
                    <span className="font-mono text-muted-foreground">{name}</span>
                  </div>
                  <pre className="rounded border bg-muted/50 p-2 overflow-x-auto max-h-48 text-[11px] leading-relaxed">
                    {typeof content === "string" ? content : JSON.stringify(content, null, 2)}
                  </pre>
                </div>
              ))}
            </div>
          )}

          {/* Compiled content (full access only) */}
          {access_level === "full" && compiled && Object.keys(compiled).length > 0 && (
            <div className="space-y-1.5">
              <div className="font-medium text-foreground">Compiled 产物</div>
              {Object.entries(compiled).map(([name, content]) => (
                <div key={name} className="space-y-0.5">
                  <div className="flex items-center gap-2">
                    <span className="font-mono text-muted-foreground">{name}</span>
                  </div>
                  <pre className="rounded border bg-muted/50 p-2 overflow-x-auto max-h-48 text-[11px] leading-relaxed">
                    {typeof content === "string" ? content : JSON.stringify(content, null, 2)}
                  </pre>
                </div>
              ))}
            </div>
          )}

          {access_level === "summary_only" && (
            <div className="rounded border border-dashed p-3 text-center text-muted-foreground">
              <Badge variant="outline" className="text-[10px] px-1.5 py-0 mb-1">summary only</Badge>
              <div>仅 skill 所有者或管理员可查看完整内容</div>
            </div>
          )}
        </div>
      </SheetContent>
    </Sheet>
  );
}

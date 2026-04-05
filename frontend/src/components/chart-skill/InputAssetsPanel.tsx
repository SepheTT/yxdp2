"use client";

import { Book, Database } from "lucide-react";
import type { ChartKbBinding } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

type Props = {
  kbBindings: ChartKbBinding[];
};

export function InputAssetsPanel({ kbBindings }: Props) {
  const referenceBindings = kbBindings.filter((b) => b.binding_role === "reference" || !b.binding_role);
  const sampleBindings = kbBindings.filter((b) => b.binding_role === "sample");

  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle className="text-base">输入资产</CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        {/* Reference KB documents */}
        <div>
          <div className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground mb-2">
            <Book className="h-3.5 w-3.5" />
            参考文献 ({referenceBindings.length})
          </div>
          {referenceBindings.length === 0 ? (
            <p className="text-xs text-muted-foreground py-2">
              尚未绑定知识库文献，运行时无法提供证据支撑
            </p>
          ) : (
            <div className="grid gap-1.5">
              {referenceBindings.map((binding) => (
                <div
                  key={binding.doc_id}
                  className="flex items-center gap-2 rounded-md border px-3 py-2 text-sm"
                >
                  <Database className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                  <span className="flex-1 truncate">{binding.doc_title}</span>
                  <Badge variant="outline" className="text-[10px]">
                    {binding.doc_type}
                  </Badge>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Sample documents */}
        {sampleBindings.length > 0 && (
          <div>
            <div className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground mb-2">
              <Database className="h-3.5 w-3.5" />
              样本文档 ({sampleBindings.length})
            </div>
            <div className="grid gap-1.5">
              {sampleBindings.map((binding) => (
                <div
                  key={binding.doc_id}
                  className="flex items-center gap-2 rounded-md border px-3 py-2 text-sm"
                >
                  <span className="flex-1 truncate">{binding.doc_title}</span>
                </div>
              ))}
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

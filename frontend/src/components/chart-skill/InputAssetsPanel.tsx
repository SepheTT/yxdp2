"use client";

import { useCallback, useMemo, useState } from "react";
import { Book, Database, Plus, Trash2 } from "lucide-react";
import { toast } from "sonner";
import type { ChartKbBinding } from "@/lib/api";
import { createFileBinding, deleteFileBinding } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import FileBindingPicker from "@/components/skill-editor/FileBindingPicker";

type Props = {
  skillId: string;
  kbBindings: ChartKbBinding[];
  onBindingsChanged: () => void;
};

export function InputAssetsPanel({ skillId, kbBindings, onBindingsChanged }: Props) {
  const [pickerOpen, setPickerOpen] = useState(false);
  const [pickerRole, setPickerRole] = useState<"reference" | "sample">("reference");

  const referenceBindings = kbBindings.filter((b) => b.binding_role === "reference" || !b.binding_role);
  const sampleBindings = kbBindings.filter((b) => b.binding_role === "sample");

  const boundFileIds = useMemo(
    () => new Set(kbBindings.map((b) => b.file_id).filter(Boolean)),
    [kbBindings],
  );

  const handleBind = useCallback(async (file: { file_id: string }) => {
    setPickerOpen(false);
    try {
      await createFileBinding(skillId, {
        file_id: file.file_id,
        binding_role: pickerRole,
      });
      toast.success("绑定成功");
      onBindingsChanged();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "绑定失败");
    }
  }, [skillId, pickerRole, onBindingsChanged]);

  const handleUnbind = useCallback(async (bindingId: string) => {
    if (!window.confirm("确定解绑此文献吗？")) return;
    try {
      await deleteFileBinding(skillId, bindingId);
      toast.success("已解绑");
      onBindingsChanged();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "解绑失败");
    }
  }, [skillId, onBindingsChanged]);

  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle className="text-base">输入资产</CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        {/* Reference KB documents */}
        <div>
          <div className="flex items-center justify-between mb-2">
            <div className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
              <Book className="h-3.5 w-3.5" />
              参考文献 ({referenceBindings.length})
            </div>
            <Button
              size="sm"
              variant="outline"
              className="h-7 text-xs"
              onClick={() => { setPickerRole("reference"); setPickerOpen(true); }}
            >
              <Plus className="h-3 w-3 mr-1" />
              添加文献
            </Button>
          </div>
          {referenceBindings.length === 0 ? (
            <p className="text-xs text-muted-foreground py-2">
              尚未绑定知识库文献。添加指南、药品说明书等参考资料，系统在点评时会自动检索相关内容作为证据。
            </p>
          ) : (
            <div className="grid gap-1.5">
              {referenceBindings.map((binding) => (
                <div
                  key={binding.binding_id || binding.doc_id}
                  className="flex items-center gap-2 rounded-md border px-3 py-2 text-sm group"
                >
                  <Database className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                  <span className="flex-1 truncate">{binding.doc_title}</span>
                  <Badge variant="outline" className="text-[10px]">
                    {binding.doc_type}
                  </Badge>
                  {binding.binding_id && (
                    <button
                      className="opacity-0 group-hover:opacity-100 text-muted-foreground hover:text-destructive"
                      onClick={() => handleUnbind(binding.binding_id)}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Sample documents */}
        <div>
          <div className="flex items-center justify-between mb-2">
            <div className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
              <Database className="h-3.5 w-3.5" />
              样本病例 ({sampleBindings.length})
            </div>
            <Button
              size="sm"
              variant="outline"
              className="h-7 text-xs"
              onClick={() => { setPickerRole("sample"); setPickerOpen(true); }}
            >
              <Plus className="h-3 w-3 mr-1" />
              添加样本
            </Button>
          </div>
          {sampleBindings.length === 0 ? (
            <p className="text-xs text-muted-foreground py-2">
              可选：添加示例病例用于测试和验证技能效果。
            </p>
          ) : (
            <div className="grid gap-1.5">
              {sampleBindings.map((binding) => (
                <div
                  key={binding.binding_id || binding.doc_id}
                  className="flex items-center gap-2 rounded-md border px-3 py-2 text-sm group"
                >
                  <span className="flex-1 truncate">{binding.doc_title}</span>
                  {binding.binding_id && (
                    <button
                      className="opacity-0 group-hover:opacity-100 text-muted-foreground hover:text-destructive"
                      onClick={() => handleUnbind(binding.binding_id)}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      </CardContent>

      {/* File picker dialog */}
      <FileBindingPicker
        open={pickerOpen}
        onClose={() => setPickerOpen(false)}
        onSelect={handleBind}
        boundFileIds={boundFileIds}
        bindingRole={pickerRole}
      />
    </Card>
  );
}

"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import { Book, Database, Plus, Trash2, Loader2, Search } from "lucide-react";
import { toast } from "sonner";
import type { ChartKbBinding } from "@/lib/api";
import {
  getSelectableKb,
  bindExistingDoc,
  deleteFileBinding,
  type KbSelectableDoc,
} from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";

type Props = {
  skillId: string;
  kbBindings: ChartKbBinding[];
  onBindingsChanged: () => void;
};

export function InputAssetsPanel({ skillId, kbBindings, onBindingsChanged }: Props) {
  const [pickerOpen, setPickerOpen] = useState(false);
  const [selectableDocs, setSelectableDocs] = useState<KbSelectableDoc[]>([]);
  const [loadingDocs, setLoadingDocs] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [binding, setBinding] = useState(false);

  const referenceBindings = kbBindings.filter((b) => b.binding_role === "reference" || !b.binding_role);
  const sampleBindings = kbBindings.filter((b) => b.binding_role === "sample");

  const loadSelectableDocs = useCallback(async () => {
    setLoadingDocs(true);
    try {
      const docs = await getSelectableKb(skillId);
      setSelectableDocs(docs);
    } catch {
      toast.error("加载知识库文档失败");
    } finally {
      setLoadingDocs(false);
    }
  }, [skillId]);

  useEffect(() => {
    if (pickerOpen) {
      loadSelectableDocs();
      setSearchQuery("");
    }
  }, [pickerOpen, loadSelectableDocs]);

  const filteredDocs = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    if (!q) return selectableDocs;
    return selectableDocs.filter(
      (d) =>
        d.doc_title.toLowerCase().includes(q) ||
        d.doc_type.toLowerCase().includes(q),
    );
  }, [selectableDocs, searchQuery]);

  const handleBind = useCallback(async (docId: string) => {
    setBinding(true);
    try {
      await bindExistingDoc(skillId, { doc_id: docId, enabled: true });
      toast.success("绑定成功");
      onBindingsChanged();
      await loadSelectableDocs(); // refresh already_bound status
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "绑定失败");
    } finally {
      setBinding(false);
    }
  }, [skillId, onBindingsChanged, loadSelectableDocs]);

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
              onClick={() => setPickerOpen(true)}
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

        {/* Sample bindings display */}
        {sampleBindings.length > 0 && (
          <div>
            <div className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground mb-2">
              <Database className="h-3.5 w-3.5" />
              样本病例 ({sampleBindings.length})
            </div>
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
          </div>
        )}
      </CardContent>

      {/* KB Document Picker Dialog */}
      <Dialog open={pickerOpen} onOpenChange={setPickerOpen}>
        <DialogContent className="max-w-lg max-h-[70vh] flex flex-col">
          <DialogHeader>
            <DialogTitle>从知识库选择文献</DialogTitle>
          </DialogHeader>
          <div className="relative mb-3">
            <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
            <Input
              className="pl-9"
              placeholder="搜索文档标题..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
            />
          </div>
          <div className="flex-1 overflow-y-auto space-y-1.5 min-h-0">
            {loadingDocs ? (
              <div className="flex items-center justify-center py-8">
                <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" />
              </div>
            ) : filteredDocs.length === 0 ? (
              <p className="text-sm text-muted-foreground text-center py-8">
                {searchQuery ? "未找到匹配的文档" : "知识库中暂无可用文档，请先在知识库页面上传文献"}
              </p>
            ) : (
              filteredDocs.map((doc) => (
                <div
                  key={doc.doc_id}
                  className="flex items-center gap-2 rounded-md border px-3 py-2 text-sm"
                >
                  <Database className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                  <span className="flex-1 truncate">{doc.doc_title}</span>
                  <Badge variant="outline" className="text-[10px] shrink-0">
                    {doc.doc_type}
                  </Badge>
                  {doc.index_status === "success" && (
                    <Badge variant="secondary" className="text-[10px] shrink-0">已索引</Badge>
                  )}
                  {doc.already_bound ? (
                    <Badge variant="default" className="text-[10px] shrink-0">已绑定</Badge>
                  ) : (
                    <Button
                      size="sm"
                      variant="outline"
                      className="h-6 text-xs shrink-0"
                      disabled={binding}
                      onClick={() => handleBind(doc.doc_id)}
                    >
                      绑定
                    </Button>
                  )}
                </div>
              ))
            )}
          </div>
        </DialogContent>
      </Dialog>
    </Card>
  );
}

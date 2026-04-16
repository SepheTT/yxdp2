"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import { Book, Database, FolderOpen, Plus, Trash2, Loader2, Search, Check } from "lucide-react";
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
import { Checkbox } from "@/components/ui/checkbox";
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

const DOC_TYPE_LABELS: Record<string, string> = {
  guideline: "指南",
  paper: "文献",
  regulation: "法规",
  quality_standard: "质控标准",
  other: "其他",
};

function docTypeLabel(t: string): string {
  return DOC_TYPE_LABELS[t] || t;
}

/** Extract folder prefix from doc_title like "脑卒中点评知识库/xxx.pdf" → "脑卒中点评知识库" */
function extractFolder(title: string): string {
  const idx = title.lastIndexOf("/");
  return idx > 0 ? title.substring(0, idx) : "";
}

/** Extract filename from doc_title */
function extractFilename(title: string): string {
  const idx = title.lastIndexOf("/");
  return idx >= 0 ? title.substring(idx + 1) : title;
}

export function InputAssetsPanel({ skillId, kbBindings, onBindingsChanged }: Props) {
  const [pickerOpen, setPickerOpen] = useState(false);
  const [selectableDocs, setSelectableDocs] = useState<KbSelectableDoc[]>([]);
  const [loadingDocs, setLoadingDocs] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [selectedFolder, setSelectedFolder] = useState<string | null>(null);
  const [selectedType, setSelectedType] = useState<string | null>(null);
  const [checkedDocIds, setCheckedDocIds] = useState<Set<string>>(new Set());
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
      setSelectedFolder(null);
      setSelectedType(null);
      setCheckedDocIds(new Set());
    }
  }, [pickerOpen, loadSelectableDocs]);

  // Compute folders and types for filters
  const folders = useMemo(() => {
    const set = new Set<string>();
    for (const d of selectableDocs) {
      const f = extractFolder(d.doc_title);
      if (f) set.add(f);
    }
    return Array.from(set).sort();
  }, [selectableDocs]);

  const docTypes = useMemo(() => {
    const set = new Set<string>();
    for (const d of selectableDocs) {
      if (d.doc_type) set.add(d.doc_type);
    }
    return Array.from(set).sort();
  }, [selectableDocs]);

  // Filter docs
  const filteredDocs = useMemo(() => {
    let docs = selectableDocs;
    const q = searchQuery.trim().toLowerCase();
    if (q) {
      docs = docs.filter(
        (d) => d.doc_title.toLowerCase().includes(q) || d.doc_type.toLowerCase().includes(q),
      );
    }
    if (selectedFolder !== null) {
      docs = docs.filter((d) => {
        const f = extractFolder(d.doc_title);
        return selectedFolder === "" ? !f : f === selectedFolder;
      });
    }
    if (selectedType) {
      docs = docs.filter((d) => d.doc_type === selectedType);
    }
    return docs;
  }, [selectableDocs, searchQuery, selectedFolder, selectedType]);

  // Group filtered docs by folder
  const groupedDocs = useMemo(() => {
    const groups = new Map<string, KbSelectableDoc[]>();
    for (const doc of filteredDocs) {
      const folder = extractFolder(doc.doc_title) || "未分类";
      if (!groups.has(folder)) groups.set(folder, []);
      groups.get(folder)!.push(doc);
    }
    return groups;
  }, [filteredDocs]);

  const toggleDoc = useCallback((docId: string) => {
    setCheckedDocIds((prev) => {
      const next = new Set(prev);
      if (next.has(docId)) next.delete(docId);
      else next.add(docId);
      return next;
    });
  }, []);

  const toggleFolder = useCallback((folderDocs: KbSelectableDoc[]) => {
    setCheckedDocIds((prev) => {
      const next = new Set(prev);
      const unboundInFolder = folderDocs.filter((d) => !d.already_bound);
      const allChecked = unboundInFolder.every((d) => next.has(d.doc_id));
      for (const d of unboundInFolder) {
        if (allChecked) next.delete(d.doc_id);
        else next.add(d.doc_id);
      }
      return next;
    });
  }, []);

  const handleBindSelected = useCallback(async () => {
    if (checkedDocIds.size === 0) return;
    setBinding(true);
    let successCount = 0;
    try {
      for (const docId of checkedDocIds) {
        try {
          await bindExistingDoc(skillId, { doc_id: docId, enabled: true });
          successCount++;
        } catch {
          // continue binding others
        }
      }
      toast.success(`已绑定 ${successCount} 篇文献`);
      setCheckedDocIds(new Set());
      onBindingsChanged();
      await loadSelectableDocs();
    } finally {
      setBinding(false);
    }
  }, [checkedDocIds, skillId, onBindingsChanged, loadSelectableDocs]);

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
              {referenceBindings.map((b) => (
                <div key={b.binding_id || b.doc_id}
                  className="flex items-center gap-2 rounded-md border px-3 py-2 text-sm group">
                  <Database className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                  <span className="flex-1 truncate">{b.doc_title}</span>
                  <Badge variant="outline" className="text-[10px]">{docTypeLabel(b.doc_type)}</Badge>
                  {b.binding_id && (
                    <button className="opacity-0 group-hover:opacity-100 text-muted-foreground hover:text-destructive"
                      onClick={() => handleUnbind(b.binding_id)}>
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Sample bindings */}
        {sampleBindings.length > 0 && (
          <div>
            <div className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground mb-2">
              <Database className="h-3.5 w-3.5" />
              样本病例 ({sampleBindings.length})
            </div>
            <div className="grid gap-1.5">
              {sampleBindings.map((b) => (
                <div key={b.binding_id || b.doc_id}
                  className="flex items-center gap-2 rounded-md border px-3 py-2 text-sm group">
                  <span className="flex-1 truncate">{b.doc_title}</span>
                  {b.binding_id && (
                    <button className="opacity-0 group-hover:opacity-100 text-muted-foreground hover:text-destructive"
                      onClick={() => handleUnbind(b.binding_id)}>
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
        <DialogContent className="max-w-2xl max-h-[80vh] flex flex-col p-0">
          <DialogHeader className="px-4 pt-4 pb-2">
            <DialogTitle>从知识库选择文献</DialogTitle>
          </DialogHeader>

          {/* Search + filters */}
          <div className="px-4 pb-2 space-y-2">
            <div className="relative">
              <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
              <Input className="pl-9" placeholder="搜索文档标题..."
                value={searchQuery} onChange={(e) => setSearchQuery(e.target.value)} />
            </div>
            <div className="flex gap-2 flex-wrap">
              {/* Folder filter */}
              <select className="h-7 rounded-md border bg-background px-2 text-xs"
                value={selectedFolder ?? "__all__"}
                onChange={(e) => setSelectedFolder(e.target.value === "__all__" ? null : e.target.value)}>
                <option value="__all__">全部文件夹</option>
                <option value="">未分类</option>
                {folders.map((f) => (
                  <option key={f} value={f}>{f}</option>
                ))}
              </select>
              {/* Type filter */}
              <select className="h-7 rounded-md border bg-background px-2 text-xs"
                value={selectedType ?? "__all__"}
                onChange={(e) => setSelectedType(e.target.value === "__all__" ? null : e.target.value)}>
                <option value="__all__">全部类型</option>
                {docTypes.map((t) => (
                  <option key={t} value={t}>{docTypeLabel(t)}</option>
                ))}
              </select>
              <span className="text-xs text-muted-foreground leading-7">
                {filteredDocs.length} 篇文档
              </span>
            </div>
          </div>

          {/* Document list grouped by folder */}
          <div className="flex-1 overflow-y-auto min-h-0 px-4 pb-2">
            {loadingDocs ? (
              <div className="flex items-center justify-center py-8">
                <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" />
              </div>
            ) : filteredDocs.length === 0 ? (
              <p className="text-sm text-muted-foreground text-center py-8">
                {searchQuery ? "未找到匹配的文档" : "知识库中暂无可用文档"}
              </p>
            ) : (
              <div className="space-y-3">
                {Array.from(groupedDocs.entries()).map(([folder, docs]) => {
                  const unboundDocs = docs.filter((d) => !d.already_bound);
                  const allChecked = unboundDocs.length > 0 && unboundDocs.every((d) => checkedDocIds.has(d.doc_id));
                  const someChecked = unboundDocs.some((d) => checkedDocIds.has(d.doc_id));

                  return (
                    <div key={folder}>
                      {/* Folder header */}
                      <div className="flex items-center gap-2 mb-1 sticky top-0 bg-background py-1">
                        {unboundDocs.length > 0 && (
                          <Checkbox
                            checked={allChecked ? true : someChecked ? "indeterminate" : false}
                            onCheckedChange={() => toggleFolder(docs)}
                          />
                        )}
                        <FolderOpen className="h-3.5 w-3.5 text-muted-foreground" />
                        <span className="text-xs font-medium text-muted-foreground">{folder}</span>
                        <span className="text-[10px] text-muted-foreground">({docs.length})</span>
                      </div>
                      {/* Documents */}
                      <div className="space-y-0.5 ml-2">
                        {docs.map((doc) => (
                          <div key={doc.doc_id}
                            className={`flex items-center gap-2 rounded-md border px-3 py-1.5 text-sm ${
                              doc.already_bound ? "opacity-60 bg-secondary" : ""
                            }`}>
                            {doc.already_bound ? (
                              <Check className="h-3.5 w-3.5 text-green-500 shrink-0" />
                            ) : (
                              <Checkbox
                                checked={checkedDocIds.has(doc.doc_id)}
                                onCheckedChange={() => toggleDoc(doc.doc_id)}
                              />
                            )}
                            <span className="flex-1 truncate text-xs">{extractFilename(doc.doc_title)}</span>
                            <Badge variant="outline" className="text-[10px] shrink-0">{docTypeLabel(doc.doc_type)}</Badge>
                            {doc.already_bound && (
                              <span className="text-[10px] text-green-600 shrink-0">已绑定</span>
                            )}
                          </div>
                        ))}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* Bottom action bar */}
          <div className="border-t px-4 py-3 flex items-center justify-between">
            <span className="text-xs text-muted-foreground">
              已选 {checkedDocIds.size} 篇
            </span>
            <div className="flex gap-2">
              <Button size="sm" variant="outline" onClick={() => setPickerOpen(false)}>
                关闭
              </Button>
              <Button size="sm" disabled={checkedDocIds.size === 0 || binding}
                onClick={handleBindSelected}>
                {binding && <Loader2 className="mr-1 h-3 w-3 animate-spin" />}
                绑定选中（{checkedDocIds.size} 篇）
              </Button>
            </div>
          </div>
        </DialogContent>
      </Dialog>
    </Card>
  );
}

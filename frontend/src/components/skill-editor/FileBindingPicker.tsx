"use client";

import { useCallback, useEffect, useState } from "react";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { getFeatureFlags, getSelectableKb, listLibraryFiles } from "@/lib/api";
import type { KbSelectableDoc, LibraryFile, LibraryFileCategory } from "@/lib/api";
import { Loader2, Search } from "lucide-react";

type FileBindingPickerProps = {
  open: boolean;
  onClose: () => void;
  onSelect: (file: LibraryFile) => void;
  /** file_ids already bound — shown as disabled */
  boundFileIds: Set<string>;
  /** Binding role — affects title, disable rules, and hint text */
  bindingRole?: "reference" | "sample";
  skillId?: string;
  boundDocumentIds?: Set<string>;
  onSelectKbDocument?: (document: KbSelectableDoc) => void;
};

type PickerCategory = "all" | Extract<LibraryFileCategory, "my_files" | "system_knowledge_base">;

export default function FileBindingPicker({
  open,
  onClose,
  onSelect,
  boundFileIds,
  bindingRole = "reference",
  skillId,
  boundDocumentIds = new Set<string>(),
  onSelectKbDocument,
}: FileBindingPickerProps) {
  const [files, setFiles] = useState<LibraryFile[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [searchInput, setSearchInput] = useState("");
  const [category, setCategory] = useState<PickerCategory>("all");
  const [systemKbEnabled, setSystemKbEnabled] = useState(false);
  const [kbDocuments, setKbDocuments] = useState<KbSelectableDoc[]>([]);

  const loadFiles = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const [res, docs] = await Promise.all([
        listLibraryFiles({
          category: category === "all" ? undefined : category,
          reference_documents_only: bindingRole === 'reference',
          q: search || undefined,
          lifecycle_status: "active",
          storage_status: "usable",
          page,
          page_size: 20,
        }),
        skillId && bindingRole === "reference"
          ? getSelectableKb(skillId).catch(() => [] as KbSelectableDoc[])
          : Promise.resolve([] as KbSelectableDoc[]),
      ]);
      setFiles(res.items);
      setTotal(res.total);
      setKbDocuments(docs.filter((doc) => doc.source_channel === "distillation" && (!search || doc.doc_title.toLowerCase().includes(search.toLowerCase()))));
    } catch (err) {
      setFiles([]);
      setTotal(0);
      setLoadError(err instanceof Error ? err.message : "加载文件列表失败");
    } finally {
      setLoading(false);
    }
  }, [bindingRole, category, page, search, skillId]);

  useEffect(() => {
    if (open) {
      void loadFiles();
    }
  }, [open, loadFiles]);

  // Reset on open
  useEffect(() => {
    if (open) {
      setPage(1);
      setSearch("");
      setSearchInput("");
      setCategory("all");
    }
  }, [open]);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    void getFeatureFlags()
      .then((flags) => {
        if (!cancelled) setSystemKbEnabled(Boolean(flags.system_kb_tab));
      })
      .catch(() => {
        if (!cancelled) setSystemKbEnabled(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open]);

  useEffect(() => {
    if (!systemKbEnabled && category === "system_knowledge_base") {
      setCategory("all");
      setPage(1);
    }
  }, [category, systemKbEnabled]);

  function handleSearch() {
    setPage(1);
    setSearch(searchInput);
  }

  function handleCategoryChange(nextCategory: PickerCategory) {
    setCategory(nextCategory);
    setPage(1);
  }

  const totalPages = Math.ceil(total / 20);

  return (
    <Dialog open={open} onOpenChange={(v) => !v && onClose()}>
      <DialogContent className="max-w-xl max-h-[80vh] flex flex-col">
        <DialogHeader>
          <DialogTitle>{bindingRole === "sample" ? "选择样例文件" : "选择参考文档"}</DialogTitle>
        </DialogHeader>

        <div className="flex flex-wrap gap-2">
          {([
            ["all", "全部"],
            ["my_files", "我的文件"],
            ...(systemKbEnabled ? [["system_knowledge_base", "系统知识库"]] as const : []),
          ] as const).map(([value, label]) => (
            <Button
              key={value}
              type="button"
              size="sm"
              variant={category === value ? "default" : "outline"}
              onClick={() => handleCategoryChange(value)}
            >
              {label}
            </Button>
          ))}
        </div>

        {/* Search */}
        <div className="flex gap-2 mt-1">
          <div className="relative flex-1">
            <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
            <input
              className="w-full rounded-md border border-border pl-8 pr-3 py-2 text-sm focus:outline-none focus:ring-1 focus:ring-ring"
              placeholder="搜索文件名..."
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && handleSearch()}
            />
          </div>
          <Button size="sm" variant="outline" onClick={handleSearch}>
            搜索
          </Button>
        </div>

        {/* File list */}
        <div className="flex-1 overflow-y-auto mt-2 -mx-1">
          {loading ? (
            <div className="flex items-center justify-center py-12">
              <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" />
            </div>
          ) : loadError ? (
            <div className="text-center py-12 space-y-2">
              <p className="text-sm text-danger-fg">{loadError}</p>
              <Button size="sm" variant="outline" onClick={() => void loadFiles()}>
                重试
              </Button>
            </div>
          ) : files.length === 0 && kbDocuments.length === 0 ? (
            <p className="text-center text-sm text-muted-foreground py-12">
              {search ? "未找到匹配文件" : "暂无可用文件"}
            </p>
          ) : (
            <div className="space-y-3 px-1">
              {kbDocuments.length > 0 ? <div className="space-y-1">
                <p className="px-2 text-xs font-medium text-muted-foreground">已发布蒸馏知识</p>
                {kbDocuments.map((doc) => {
                  const alreadyBound = boundDocumentIds.has(doc.doc_id) || doc.already_bound;
                  return <button key={doc.doc_id} className={`w-full rounded-md px-3 py-2.5 text-left text-sm ${alreadyBound ? "cursor-not-allowed bg-secondary opacity-50" : "hover:bg-secondary"}`} disabled={alreadyBound} onClick={() => onSelectKbDocument?.(doc)}>
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate font-medium">{doc.doc_title}</span>
                      <div className="flex shrink-0 items-center gap-1.5">
                        <Badge variant="secondary" className="px-1.5 py-0 text-[10px]">蒸馏版本</Badge>
                        {doc.version_label ? <Badge variant="outline" className="px-1.5 py-0 text-[10px]">{doc.version_label}</Badge> : null}
                        {alreadyBound ? <Badge variant="outline" className="border-success-border px-1.5 py-0 text-[10px] text-success-fg">已绑定</Badge> : null}
                      </div>
                    </div>
                  </button>;
                })}
              </div> : null}
              {files.length > 0 ? <div className="space-y-1">
                {kbDocuments.length > 0 ? <p className="px-2 text-xs font-medium text-muted-foreground">资料文件</p> : null}
              {files.map((file) => {
                const alreadyBound = boundFileIds.has(file.file_id);
                const notReady = bindingRole === "sample"
                  ? !file.doc_id   // sample only needs doc_id to exist
                  : !file.is_searchable;  // reference needs full indexing
                const disabled = alreadyBound || notReady;

                return (
                  <button
                    key={file.file_id}
                    className={`w-full text-left px-3 py-2.5 rounded-md text-sm transition-colors ${
                      disabled
                        ? "opacity-50 cursor-not-allowed bg-secondary"
                        : "hover:bg-secondary cursor-pointer"
                    }`}
                    disabled={disabled}
                    onClick={() => onSelect(file)}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate font-medium">
                        {file.original_name}
                      </span>
                      <div className="flex items-center gap-1.5 flex-shrink-0">
                        {file.visibility_scope === "system" ? (
                          <Badge variant="secondary" className="text-[10px] px-1.5 py-0">
                            系统
                          </Badge>
                        ) : (
                          <Badge variant="outline" className="text-[10px] px-1.5 py-0">
                            个人
                          </Badge>
                        )}
                        {alreadyBound && (
                          <Badge variant="outline" className="text-[10px] px-1.5 py-0 text-success-fg border-success-border">
                            已绑定
                          </Badge>
                        )}
                        {notReady && !alreadyBound && (
                          <Badge variant="outline" className="text-[10px] px-1.5 py-0 text-warning-fg border-warning-border">
                            {bindingRole === "sample" ? "文件未就绪" : "未就绪"}
                          </Badge>
                        )}
                      </div>
                    </div>
                    {notReady && !alreadyBound && (
                      <p className="text-[11px] text-warning mt-0.5">
                        {bindingRole === "sample"
                          ? "文件未就绪，处理完成后可绑定"
                          : "文件正在处理中，完成索引后可绑定"}
                      </p>
                    )}
                  </button>
                );
              })}
              </div> : null}
            </div>
          )}
        </div>

        {/* Pagination */}
        {totalPages > 1 && (
          <div className="flex items-center justify-between pt-2 border-t border-faint text-xs text-muted-foreground">
            <span>
              共 {total} 个文件，第 {page}/{totalPages} 页
            </span>
            <div className="flex gap-1">
              <Button
                size="sm"
                variant="ghost"
                disabled={page <= 1}
                onClick={() => setPage((p) => p - 1)}
              >
                上一页
              </Button>
              <Button
                size="sm"
                variant="ghost"
                disabled={page >= totalPages}
                onClick={() => setPage((p) => p + 1)}
              >
                下一页
              </Button>
            </div>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}

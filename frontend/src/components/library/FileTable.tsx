"use client";

import { useCallback, useEffect, useState } from "react";
import { Loader2 } from "lucide-react";
import { cn } from "@/lib/utils";
import { statusBadgeVariant } from "@/lib/badge-styles";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { DataTablePagination } from "@/components/ui/data-table-pagination";
import { toast } from "sonner";
import type { LibraryFile, LibraryFileCategory, LibraryFileQuery } from "@/lib/api";
import { listLibraryFiles, type DocumentKnowledgeFilter } from "@/lib/api";
import { getStorageBackendLabel, getStorageStatusMeta } from "@/components/library/storage-status";

type FileTableProps = {
  category?: LibraryFileCategory;
  folderId: string | null;
  scope: string | null;
  selectedFileId: string | null;
  onSelectFile: (file: LibraryFile) => void;
  initialSearchText?: string;
  /** Seeds the 文档知识 filter from the URL so a deep link lands filtered. */
  initialDocumentKnowledge?: DocumentKnowledgeFilter;
  refreshKey: number;
};

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatDate(iso: string): string {
  if (!iso) return "-";
  const d = new Date(iso);
  return d.toLocaleDateString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
}

export default function FileTable({
  category,
  folderId,
  scope,
  selectedFileId,
  onSelectFile,
  initialSearchText,
  initialDocumentKnowledge,
  refreshKey,
}: FileTableProps) {
  const [files, setFiles] = useState<LibraryFile[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [loading, setLoading] = useState(false);
  const [searchText, setSearchText] = useState(initialSearchText ?? "");
  const [lifecycleFilter, setLifecycleFilter] = useState<string>("active");
  const [storageStatusFilter, setStorageStatusFilter] = useState<string>("usable");
  const [indexFilter, setIndexFilter] = useState<string | undefined>(undefined);
  const [docTypeFilter, setDocTypeFilter] = useState<string | undefined>(undefined);
  // 文档知识 filter. Server-side on purpose: "具备文档知识" means chat can
  // actually resolve the document, which no client-side pass over the current
  // page could decide without breaking pagination and the count.
  const [documentKnowledgeFilter, setDocumentKnowledgeFilter] = useState<DocumentKnowledgeFilter | undefined>(initialDocumentKnowledge);

  useEffect(() => {
    setSearchText(initialSearchText ?? "");
  }, [initialSearchText]);

  const loadFiles = useCallback(async () => {
    setLoading(true);
    try {
      const query: LibraryFileQuery = {
        category,
        page,
        page_size: pageSize,
      };
      if ((category === "my_files" || category === "system_knowledge_base") && folderId !== null) {
        query.folder_id = folderId;
      }
      if ((category === "my_files" || category === "system_knowledge_base") && scope) {
        query.scope = scope as "system" | "user";
      }
      if (searchText.trim()) {
        query.q = searchText.trim();
      }
      if (lifecycleFilter) {
        query.lifecycle_status = lifecycleFilter;
      }
      if (storageStatusFilter) {
        query.storage_status = storageStatusFilter;
      }
      if (indexFilter) {
        query.index_status = indexFilter;
      }
      if (docTypeFilter) {
        query.doc_type = docTypeFilter;
      }
      if (documentKnowledgeFilter) {
        query.document_knowledge = documentKnowledgeFilter;
      }
      const res = await listLibraryFiles(query);
      setFiles(res.items);
      setTotal(res.total);
    } catch (err: any) {
      toast.error(err?.status === 403 ? "没有权限查看此文件夹的内容" : "加载文件列表失败");
    } finally {
      setLoading(false);
    }
  }, [page, pageSize, category, folderId, scope, searchText, lifecycleFilter, storageStatusFilter, indexFilter, docTypeFilter, documentKnowledgeFilter, refreshKey]);

  useEffect(() => {
    void loadFiles();
  }, [loadFiles]);

  // Reset page when filters change
  useEffect(() => {
    setPage(1);
  }, [category, folderId, scope, searchText, lifecycleFilter, storageStatusFilter, indexFilter, docTypeFilter, documentKnowledgeFilter]);

  return (
    <div className="file-table-container">
      <div className="file-table-toolbar">
        <Input
          placeholder="搜索文件名"
          className="h-8 w-[180px] text-caption-light"
          value={searchText}
          onChange={(e) => setSearchText(e.target.value)}
        />
        <Select
          value={lifecycleFilter}
          onValueChange={setLifecycleFilter}
        >
          <SelectTrigger className="h-8 w-[110px] text-caption-light">
            <SelectValue placeholder="生命周期" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="active">活跃</SelectItem>
            <SelectItem value="all">全部</SelectItem>
            <SelectItem value="archived">已归档</SelectItem>
            <SelectItem value="deleted">已删除</SelectItem>
          </SelectContent>
        </Select>
        <Select
          value={storageStatusFilter}
          onValueChange={setStorageStatusFilter}
        >
          <SelectTrigger className="h-8 w-[110px] text-caption-light">
            <SelectValue placeholder="源文件" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="usable">可用</SelectItem>
            <SelectItem value="all">全部</SelectItem>
            <SelectItem value="available">正常</SelectItem>
            <SelectItem value="missing">缺失</SelectItem>
            <SelectItem value="unknown">待确认</SelectItem>
          </SelectContent>
        </Select>
        <Select
          value={indexFilter ?? "__all__"}
          onValueChange={(v) => setIndexFilter(v === "__all__" ? undefined : v)}
        >
          <SelectTrigger className="h-8 w-[110px] text-caption-light">
            <SelectValue placeholder="索引状态" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="__all__">全部</SelectItem>
            <SelectItem value="success">成功</SelectItem>
            <SelectItem value="pending">待处理</SelectItem>
            <SelectItem value="failed">失败</SelectItem>
          </SelectContent>
        </Select>
        <Select
          value={docTypeFilter ?? "__all__"}
          onValueChange={(v) => setDocTypeFilter(v === "__all__" ? undefined : v)}
        >
          <SelectTrigger className="h-8 w-[110px] text-caption-light">
            <SelectValue placeholder="文档类型" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="__all__">全部</SelectItem>
            <SelectItem value="other">通用</SelectItem>
            <SelectItem value="paper">医疗文献</SelectItem>
          </SelectContent>
        </Select>
        <Select
          value={documentKnowledgeFilter ?? "all"}
          onValueChange={(v) => setDocumentKnowledgeFilter(v === "all" ? undefined : (v as DocumentKnowledgeFilter))}
        >
          <SelectTrigger className="h-8 w-[130px] text-caption-light" data-testid="library-document-knowledge-filter">
            <SelectValue placeholder="文档知识" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">文档知识：全部</SelectItem>
            <SelectItem value="available">具备文档知识</SelectItem>
            <SelectItem value="none">未建立</SelectItem>
          </SelectContent>
        </Select>
        <Button variant="outline" size="sm" onClick={() => void loadFiles()}>
          刷新
        </Button>
      </div>

      {loading ? (
        <div className="flex justify-center py-12">
          <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" />
        </div>
      ) : files.length === 0 ? (
        <div className="flex justify-center py-12 text-caption-light text-muted-foreground">
          暂无文件
        </div>
      ) : (
        <>
          <div className="overflow-x-auto">
            <Table className="text-caption-light min-w-[500px]">
              <TableHeader>
                <TableRow>
                  <TableHead>文件名</TableHead>
                  <TableHead className="w-[80px]">类型</TableHead>
                  <TableHead className="w-[90px]">大小</TableHead>
                  <TableHead className="w-[220px]">状态</TableHead>
                  <TableHead className="w-[120px]">时间</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {files.map((file) => {
                  const storageMeta = getStorageStatusMeta(file);
                  return (
                  <TableRow
                    key={file.file_id}
                    className={cn(
                      "cursor-pointer hover:bg-secondary",
                      file.file_id === selectedFileId && "bg-secondary"
                    )}
                    onClick={() => onSelectFile(file)}
                  >
                    <TableCell className="max-w-[200px] truncate">
                      <span className="cursor-pointer">
                        {file.original_name}
                        {file.visibility_scope === "system" && (
                          <Badge variant="info" className="ml-1.5 text-[10px] px-1 py-0 h-4">
                            系统
                          </Badge>
                        )}
                      </span>
                    </TableCell>
                    <TableCell>
                      {file.doc_type === "paper" ? (
                        <Badge variant="accent" className="text-[11px] px-1.5 py-0 h-5">
                          医疗文献
                        </Badge>
                      ) : (
                        <Badge variant="secondary" className="text-[11px] px-1.5 py-0 h-5">
                          {file.doc_type === "other" ? "通用" : file.doc_type || "-"}
                        </Badge>
                      )}
                    </TableCell>
                    <TableCell>{formatBytes(file.file_size_bytes)}</TableCell>
                    <TableCell>
                      <div className="flex flex-wrap gap-1">
                        <Badge variant={statusBadgeVariant(file.lifecycle_status)} className="text-[11px] px-1.5 py-0 h-5">
                          {file.lifecycle_status}
                        </Badge>
                        {file.index_status && (
                          <Badge variant={statusBadgeVariant(file.index_status)} className="text-[11px] px-1.5 py-0 h-5">
                            索引:{file.index_status}
                          </Badge>
                        )}
                        <Badge variant={statusBadgeVariant(storageMeta.tone)} className="text-[11px] px-1.5 py-0 h-5">
                          {storageMeta.label}
                        </Badge>
                        {file.storage_backend ? (
                          <Badge variant={statusBadgeVariant(file.storage_backend)} className="text-[11px] px-1.5 py-0 h-5">
                            {getStorageBackendLabel(file.storage_backend)}
                          </Badge>
                        ) : null}
                      </div>
                    </TableCell>
                    <TableCell>{formatDate(file.created_at)}</TableCell>
                  </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </div>
          <DataTablePagination
            page={page}
            pageSize={pageSize}
            total={total}
            onPageChange={setPage}
            onPageSizeChange={(ps) => {
              setPageSize(ps);
              setPage(1);
            }}
            pageSizeOptions={[10, 20, 50]}
          />
        </>
      )}
    </div>
  );
}

"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ChevronRight, ChevronDown, Folder, FolderOpen, Loader2 } from "lucide-react";
import { listLibraryFolders, type LibraryFolder, type LibraryFileQuery } from "@/lib/api";
import { cn } from "@/lib/utils";

type FolderNavProps = {
  onSelect: (folderId: string | null, scope: string | null) => void;
  selectedFolderId: string | null;
  selectedScope: string | null;
  refreshKey?: number;
  mode?: "all" | "user_only" | "system_kb";
  pickerFilters?: Pick<LibraryFileQuery, "category" | "reference_documents_only" | "authoring_bindable_only" | "exclude_failed_and_missing" | "q">;
};

type NavNode = {
  key: string;
  label: string;
  count?: number;
  children?: NavNode[];
  isScope?: boolean;
};

export default function FolderNav({
  onSelect,
  selectedFolderId,
  selectedScope,
  refreshKey,
  mode = "all",
  pickerFilters,
}: FolderNavProps) {
  const pickerCounts = pickerFilters !== undefined;
  const category = pickerFilters?.category;
  const referenceOnly = pickerFilters?.reference_documents_only;
  const bindableOnly = pickerFilters?.authoring_bindable_only;
  const excludeFailedAndMissing = pickerFilters?.exclude_failed_and_missing;
  const query = pickerFilters?.q;
  const requestSequence = useRef(0);
  const [folders, setFolders] = useState<LibraryFolder[]>([]);
  const [loading, setLoading] = useState(false);
  const [expanded, setExpanded] = useState<Set<string>>(new Set(["scope:system", "scope:user"]));

  const loadFolders = useCallback(async () => {
    const request = ++requestSequence.current;
    setLoading(true);
    try {
      const res = await listLibraryFolders(
        mode === "user_only" ? "user" : mode === "system_kb" ? "system_kb" : undefined,
        pickerCounts ? { category, reference_documents_only: referenceOnly, authoring_bindable_only: bindableOnly, exclude_failed_and_missing: excludeFailedAndMissing, q: query } : undefined,
      );
      if (request === requestSequence.current) setFolders(res.folders);
    } catch {
      // silently ignore
    } finally {
      if (request === requestSequence.current) setLoading(false);
    }
  }, [mode, pickerCounts, category, referenceOnly, bindableOnly, excludeFailedAndMissing, query]);

  useEffect(() => {
    void loadFolders();
    return () => { requestSequence.current += 1; };
  }, [loadFolders, refreshKey]);

  function buildChildren(parentId: string | null, scopeFilter?: "system" | "user"): NavNode[] {
    return folders
      .filter((f) => f.parent_folder_id === parentId)
      .filter((f) => !scopeFilter || f.visibility_scope === scopeFilter)
      .map((f) => ({
        key: `folder:${f.folder_id}`,
        label: f.folder_name,
        count: f.file_count,
        children: buildChildren(f.folder_id),
      }));
  }

  const systemChildren = buildChildren(null, "system");
  const userChildren = buildChildren(null, "user");

  const tree: NavNode[] = mode === "system_kb"
    ? [
        { key: "scope:system", label: "系统知识库", isScope: true, children: systemChildren },
      ]
    : mode === "user_only"
      ? [
          { key: "scope:user", label: "个人文件", isScope: true, children: userChildren },
        ]
      : [
          { key: "all", label: "全部文件", isScope: true },
          { key: "scope:system", label: "系统文件", isScope: true, children: systemChildren },
          { key: "scope:user", label: "个人文件", isScope: true, children: userChildren },
        ];

  const selectedKey = selectedFolderId
    ? `folder:${selectedFolderId}`
    : selectedScope
      ? `scope:${selectedScope}`
      : "all";

  function handleClick(key: string) {
    if (key === "all") {
      onSelect(null, null);
    } else if (key === "scope:system") {
      onSelect(null, "system");
    } else if (key === "scope:user") {
      onSelect(null, "user");
    } else if (key.startsWith("folder:")) {
      const fid = key.replace("folder:", "");
      const folder = folders.find((f) => f.folder_id === fid);
      onSelect(fid, folder?.visibility_scope ?? null);
    }
  }

  function toggleExpand(key: string) {
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  }

  function renderNode(node: NavNode, depth: number = 0) {
    const isSelected = node.key === selectedKey;
    const hasChildren = node.children && node.children.length > 0;
    const isExpanded = expanded.has(node.key);

    return (
      <div key={node.key}>
        <button
          className={cn(
            "w-full flex items-center gap-1 px-2 py-1 text-xs rounded transition-colors text-left",
            isSelected
              ? "bg-secondary text-foreground font-medium"
              : "text-foreground hover:bg-secondary",
          )}
          style={{ paddingLeft: depth * 12 + 8 }}
          onClick={() => {
            handleClick(node.key);
            if (hasChildren) toggleExpand(node.key);
          }}
        >
          {hasChildren ? (
            isExpanded ? <ChevronDown className="h-3 w-3 shrink-0" /> : <ChevronRight className="h-3 w-3 shrink-0" />
          ) : (
            <span className="w-3 shrink-0" />
          )}
          {node.isScope ? null : isExpanded ? (
            <FolderOpen className="h-3 w-3 shrink-0 text-muted-foreground" />
          ) : (
            <Folder className="h-3 w-3 shrink-0 text-muted-foreground" />
          )}
          <span className="truncate">{node.label}</span>
          {node.count != null && (
            <span className="text-muted-foreground ml-auto shrink-0">({pickerCounts ? "可选 " : ""}{node.count})</span>
          )}
        </button>
        {hasChildren && isExpanded && (
          <div>
            {node.children!.map((child) => renderNode(child, depth + 1))}
          </div>
        )}
      </div>
    );
  }

  if (loading && folders.length === 0) {
    return (
      <div className="flex items-center justify-center py-8">
        <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />
      </div>
    );
  }

  return (
    <div className="py-1 space-y-0.5">
      {tree.map((node) => renderNode(node, 0))}
    </div>
  );
}

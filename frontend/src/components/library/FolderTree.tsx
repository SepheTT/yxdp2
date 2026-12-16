"use client";

import { useEffect, useMemo, useState } from "react";
import {
  ChevronDown,
  ChevronRight,
  Folder,
  FolderOpen,
  Inbox,
  Library,
  Loader2,
  MoreHorizontal,
  Plus,
  RefreshCw,
  Search,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { toast } from "sonner";
import { useAuth } from "@/lib/auth-context";
import {
  LibraryFolder,
  createLibraryFolder,
  deleteLibraryFolder,
  getUserId,
  listLibraryFolders,
  updateLibraryFolder,
} from "@/lib/api";
import { UNFILED_FOLDER_ID } from "@/lib/library-file-navigation";

export { UNFILED_FOLDER_ID };

type FolderTreeMode = "user_only" | "system_kb";

type FolderTreeProps = {
  selectedFolderId: string | null;
  selectedScope: string | null;
  /**
   * `folderId` is null for 全部, `UNFILED_FOLDER_ID` for 未归类, otherwise a
   * real folder id.
   */
  onSelect: (folderId: string | null, scope: string | null, ownerUserId?: string) => void;
  /** Reports the selected node's name so the list can title itself. */
  onSelectedLabelChange?: (label: string) => void;
  refreshKey?: number;
  onLifecycleChange?: () => void;
  mode?: FolderTreeMode;
};

type FolderDialog =
  | { kind: "create" }
  | { kind: "rename"; folder: LibraryFolder }
  | { kind: "move"; folder: LibraryFolder }
  | { kind: "delete"; folder: LibraryFolder };

type FolderCounts = { own: number; descendants: number; total: number };

/** Own count, descendants' count and their sum for every folder. */
export function rollUpFolderCounts(
  folders: Array<Pick<LibraryFolder, "folder_id" | "parent_folder_id" | "file_count">>,
): Map<string, FolderCounts> {
  const children = new Map<string, string[]>();
  for (const folder of folders) {
    if (!folder.parent_folder_id) continue;
    const list = children.get(folder.parent_folder_id) ?? [];
    list.push(folder.folder_id);
    children.set(folder.parent_folder_id, list);
  }
  const own = new Map(folders.map((folder) => [folder.folder_id, Math.max(0, Number(folder.file_count) || 0)]));
  const result = new Map<string, FolderCounts>();
  function total(id: string, visiting: Set<string>): number {
    const cached = result.get(id);
    if (cached) return cached.total;
    if (visiting.has(id)) return 0; // a corrupt cycle must not hang the tree
    visiting.add(id);
    const descendants = (children.get(id) ?? []).reduce((sum, child) => sum + total(child, visiting), 0);
    visiting.delete(id);
    const mine = own.get(id) ?? 0;
    result.set(id, { own: mine, descendants, total: mine + descendants });
    return mine + descendants;
  }
  for (const folder of folders) total(folder.folder_id, new Set());
  return result;
}

export function folderCountTooltip(counts: FolderCounts): string {
  return `本层 ${counts.own} 份 · 子目录 ${counts.descendants} 份 · 共 ${counts.total} 份`;
}

function folderErrorMessage(error: unknown, fallback: string): string {
  const failure = error as { status?: number; error_code?: string; detail?: string; message?: string };
  const text = [failure?.error_code, failure?.detail, failure?.message].filter(Boolean).join(" ");
  if (text.includes("FOLDER_NAME_CONFLICT")) return "同一层已经有同名目录，换个名字";
  if (text.includes("FOLDER_MOVE_INVALID")) return "不能移到它自己、它的子目录或别的范围里";
  if (text.includes("FOLDER_NOT_EMPTY")) return "目录里还有文件或子目录，不能删除";
  if (failure?.status === 403) return "没有权限修改这个目录";
  if (failure?.status === 404) return "目录已不存在，请刷新后再试";
  return error instanceof Error && error.message ? error.message : fallback;
}

/** `parent_folder_id: ""` is the backend's "top level". */
const TOP_LEVEL = "";
/** Radix Select 不允许空字符串作为选项值，顶层用这个占位，提交时仍写成 ""。 */
const TOP_LEVEL_OPTION = "__top__";

function ParentFolderSelect({
  value,
  options,
  onChange,
}: {
  value: string;
  options: Array<{ value: string; label: string }>;
  onChange: (value: string) => void;
}) {
  return (
    <Select
      value={value || TOP_LEVEL_OPTION}
      onValueChange={(next) => onChange(next === TOP_LEVEL_OPTION ? TOP_LEVEL : next)}
    >
      <SelectTrigger aria-label="放在">
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        <SelectItem value={TOP_LEVEL_OPTION}>顶层</SelectItem>
        {options.map((option) => (
          <SelectItem key={option.value} value={option.value}>{option.label}</SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}

export default function FolderTree({
  selectedFolderId,
  onSelect,
  onSelectedLabelChange,
  refreshKey,
  onLifecycleChange,
  mode = "user_only",
}: FolderTreeProps) {
  const { user } = useAuth();
  const scope: "system" | "user" = mode === "system_kb" ? "system" : "user";
  const [showArchived, setShowArchived] = useState(false);
  const [allFolders, setAllFolders] = useState<LibraryFolder[]>([]);
  const [totals, setTotals] = useState<{ all: number; unfiled: number } | null>(null);
  const [loading, setLoading] = useState(false);
  const [query, setQuery] = useState("");
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const [menuFolderId, setMenuFolderId] = useState<string | null>(null);
  const [dialog, setDialog] = useState<FolderDialog | null>(null);
  const [nameInput, setNameInput] = useState("");
  const [parentInput, setParentInput] = useState(TOP_LEVEL);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    void loadFolders();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [refreshKey, mode, showArchived]);

  async function loadFolders() {
    setLoading(true);
    try {
      // Counted with the same filter as the file list (active + usable files of
      // this category), so a folder's number matches what opening it shows.
      const res = await listLibraryFolders(mode === "system_kb" ? "system_kb" : "user", {
        category: mode === "system_kb" ? "system_knowledge_base" : "my_files",
        ...(showArchived ? { include_archived: true } : {}),
      });
      setAllFolders(res.folders);
      setTotals(res.totals ?? null);
    } catch (err: any) {
      toast.error(err?.status === 403 ? "没有权限查看目录" : "加载目录失败");
    } finally {
      setLoading(false);
    }
  }

  const currentUserId = getUserId();
  const isAdmin = user?.role === "admin";
  const canCreate = scope === "system" ? isAdmin : isAdmin || user?.role === "member";
  const folders = useMemo(
    () => allFolders.filter((folder) => folder.visibility_scope === scope),
    [allFolders, scope],
  );
  const byId = useMemo(() => new Map(folders.map((folder) => [folder.folder_id, folder])), [folders]);
  const childrenOf = useMemo(() => {
    const map = new Map<string | null, LibraryFolder[]>();
    for (const folder of folders) {
      const parent = folder.parent_folder_id && byId.has(folder.parent_folder_id) ? folder.parent_folder_id : null;
      const list = map.get(parent) ?? [];
      list.push(folder);
      map.set(parent, list);
    }
    for (const list of map.values()) {
      list.sort((a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0) || a.folder_name.localeCompare(b.folder_name, "zh-CN"));
    }
    return map;
  }, [folders, byId]);
  const counts = useMemo(() => rollUpFolderCounts(folders), [folders]);

  function isWritable(folder: LibraryFolder): boolean {
    if (!canCreate) return false;
    return (folder.visibility_scope === "system" && isAdmin)
      || (folder.visibility_scope === "user" && folder.owner_user_id === currentUserId);
  }

  function pathOf(folder: LibraryFolder): string {
    const parts = [folder.folder_name];
    const seen = new Set([folder.folder_id]);
    let parentId = folder.parent_folder_id;
    while (parentId && !seen.has(parentId)) {
      seen.add(parentId);
      const parent = byId.get(parentId);
      if (!parent) break;
      parts.unshift(parent.folder_name);
      parentId = parent.parent_folder_id;
    }
    return parts.join(" / ");
  }

  function subtreeIds(folderId: string): Set<string> {
    const ids = new Set<string>([folderId]);
    const stack = [folderId];
    while (stack.length) {
      const id = stack.pop()!;
      for (const child of childrenOf.get(id) ?? []) {
        if (ids.has(child.folder_id)) continue;
        ids.add(child.folder_id);
        stack.push(child.folder_id);
      }
    }
    return ids;
  }

  // 找目录: matches plus every ancestor of a match stay visible.
  const visibleIds = useMemo(() => {
    const needle = query.trim().toLowerCase();
    if (!needle) return null;
    const visible = new Set<string>();
    for (const folder of folders) {
      if (!folder.folder_name.toLowerCase().includes(needle)) continue;
      let current: LibraryFolder | undefined = folder;
      while (current && !visible.has(current.folder_id)) {
        visible.add(current.folder_id);
        current = current.parent_folder_id ? byId.get(current.parent_folder_id) : undefined;
      }
    }
    return visible;
  }, [query, folders, byId]);

  const selectedKey = selectedFolderId === UNFILED_FOLDER_ID
    ? "unfiled"
    : selectedFolderId
      ? `folder:${selectedFolderId}`
      : "all";
  const allLabel = mode === "system_kb" ? "全部系统资料" : "全部文件";
  const selectedLabel = selectedKey === "all"
    ? allLabel
    : selectedKey === "unfiled"
      ? "未归类"
      : byId.get(selectedFolderId!)?.folder_name ?? "目录";

  useEffect(() => {
    onSelectedLabelChange?.(selectedLabel);
  }, [selectedLabel, onSelectedLabelChange]);

  function openCreate(parentId: string) {
    setNameInput("");
    setParentInput(parentId);
    setDialog({ kind: "create" });
  }

  function openCreateFromHeader() {
    const current = selectedFolderId ? byId.get(selectedFolderId) : undefined;
    openCreate(current && isWritable(current) ? current.folder_id : TOP_LEVEL);
  }

  async function submitCreate() {
    const name = nameInput.trim();
    if (!name || submitting) return;
    setSubmitting(true);
    try {
      await createLibraryFolder({
        folder_name: name,
        visibility_scope: scope,
        ...(parentInput ? { parent_folder_id: parentInput } : {}),
      });
      toast.success("目录已创建");
      setDialog(null);
      if (parentInput) {
        setCollapsed((current) => {
          const next = new Set(current);
          next.delete(parentInput);
          return next;
        });
      }
      await loadFolders();
    } catch (error) {
      toast.error(folderErrorMessage(error, "创建失败"));
    } finally {
      setSubmitting(false);
    }
  }

  async function submitRename(folder: LibraryFolder) {
    const name = nameInput.trim();
    if (!name || submitting) return;
    if (name === folder.folder_name) {
      setDialog(null);
      return;
    }
    setSubmitting(true);
    try {
      await updateLibraryFolder(folder.folder_id, { folder_name: name });
      toast.success("已重命名");
      setDialog(null);
      await loadFolders();
    } catch (error) {
      toast.error(folderErrorMessage(error, "重命名失败"));
    } finally {
      setSubmitting(false);
    }
  }

  async function submitMove(folder: LibraryFolder) {
    if (submitting) return;
    if ((folder.parent_folder_id ?? TOP_LEVEL) === parentInput) {
      setDialog(null);
      return;
    }
    setSubmitting(true);
    try {
      await updateLibraryFolder(folder.folder_id, { parent_folder_id: parentInput });
      toast.success("目录已移动");
      setDialog(null);
      await loadFolders();
    } catch (error) {
      toast.error(folderErrorMessage(error, "移动失败"));
    } finally {
      setSubmitting(false);
    }
  }

  async function submitDelete(folder: LibraryFolder) {
    const removed = subtreeIds(folder.folder_id);
    try {
      await deleteLibraryFolder(folder.folder_id);
      toast.success("目录已删除");
      if (selectedFolderId && removed.has(selectedFolderId)) onSelect(null, scope);
      await loadFolders();
    } catch (error) {
      toast.error(folderErrorMessage(error, "删除失败"));
    }
  }

  /** Writable folders of this scope as full paths, optionally excluding a subtree. */
  function parentOptions(exclude?: Set<string>) {
    return folders
      .filter((folder) => isWritable(folder) && !exclude?.has(folder.folder_id))
      .map((folder) => ({ value: folder.folder_id, label: pathOf(folder) }))
      .sort((a, b) => a.label.localeCompare(b.label, "zh-CN"));
  }

  function deleteBlockReason(folder: LibraryFolder): string | null {
    const total = counts.get(folder.folder_id)?.total ?? 0;
    if (total > 0) return `里面还有 ${total} 份文件，先移走或删掉才能删目录`;
    if ((childrenOf.get(folder.folder_id) ?? []).length > 0) return "里面还有子目录，先删子目录";
    return null;
  }

  function renderFolder(folder: LibraryFolder, level: number): React.ReactNode {
    if (visibleIds && !visibleIds.has(folder.folder_id)) return null;
    const children = childrenOf.get(folder.folder_id) ?? [];
    const hasChildren = children.length > 0;
    const expanded = visibleIds ? true : !collapsed.has(folder.folder_id);
    const isSelected = selectedKey === `folder:${folder.folder_id}`;
    const folderCounts = counts.get(folder.folder_id) ?? { own: 0, descendants: 0, total: 0 };
    const writable = isWritable(folder);
    const menuOpen = menuFolderId === folder.folder_id;
    const blockReason = deleteBlockReason(folder);
    const FolderIcon = expanded && hasChildren ? FolderOpen : Folder;
    return (
      <div key={folder.folder_id}>
        <div
          className={cn(
            "group flex items-center gap-1 rounded-md pr-1 text-[13px] hover:bg-secondary",
            isSelected && "bg-secondary font-medium text-primary",
          )}
          style={{ paddingLeft: `${level * 14 + 4}px` }}
          data-testid={`folder-row-${folder.folder_id}`}
          onContextMenu={writable ? (event) => {
            event.preventDefault();
            setMenuFolderId(folder.folder_id);
          } : undefined}
        >
          {hasChildren ? (
            <button
              type="button"
              className="rounded p-0.5 text-muted-foreground hover:bg-background"
              aria-label={expanded ? `折叠 ${folder.folder_name}` : `展开 ${folder.folder_name}`}
              onClick={() => setCollapsed((current) => {
                const next = new Set(current);
                if (next.has(folder.folder_id)) next.delete(folder.folder_id);
                else next.add(folder.folder_id);
                return next;
              })}
            >
              {expanded ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
            </button>
          ) : (
            <span className="w-4 shrink-0" />
          )}
          <button
            type="button"
            className="flex min-w-0 flex-1 items-center gap-1.5 py-1 text-left"
            aria-current={isSelected ? "true" : undefined}
            onClick={() => onSelect(folder.folder_id, folder.visibility_scope, folder.owner_user_id)}
          >
            <FolderIcon className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
            <span className="truncate" title={folder.folder_name}>{folder.folder_name}</span>
            {folder.lifecycle_status === "archived" && <span className="text-[11px] text-muted-foreground">已归档</span>}
          </button>
          <span
            className="shrink-0 text-[11px] tabular-nums text-muted-foreground"
            title={folderCountTooltip(folderCounts)}
            data-testid={`folder-count-${folder.folder_id}`}
          >
            {folderCounts.total}
          </span>
          {writable ? (
            <DropdownMenu
              modal={false}
              open={menuOpen}
              onOpenChange={(open) => setMenuFolderId(open ? folder.folder_id : null)}
            >
              <DropdownMenuTrigger asChild>
                <button
                  type="button"
                  className={cn(
                    "shrink-0 rounded p-0.5 text-muted-foreground opacity-0 hover:bg-background hover:text-foreground focus-visible:opacity-100 group-hover:opacity-100",
                    (isSelected || menuOpen) && "opacity-100",
                  )}
                  aria-label="目录操作"
                >
                  <MoreHorizontal className="h-3.5 w-3.5" />
                </button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="start" className="w-56">
                <DropdownMenuItem onSelect={() => openCreate(folder.folder_id)}>新建子目录</DropdownMenuItem>
                <DropdownMenuItem
                  onSelect={() => {
                    setNameInput(folder.folder_name);
                    setDialog({ kind: "rename", folder });
                  }}
                >
                  重命名
                </DropdownMenuItem>
                <DropdownMenuItem
                  onSelect={() => {
                    setParentInput(folder.parent_folder_id ?? TOP_LEVEL);
                    setDialog({ kind: "move", folder });
                  }}
                >
                  移动到…
                </DropdownMenuItem>
                <DropdownMenuItem disabled={submitting} onSelect={() => void changeLifecycle(folder)}>
                  {folder.lifecycle_status === "archived" ? "恢复目录" : "归档目录"}
                </DropdownMenuItem>
                <DropdownMenuSeparator />
                <DropdownMenuItem
                  disabled={!!blockReason}
                  className="text-danger-fg focus:text-danger-fg"
                  onSelect={() => setDialog({ kind: "delete", folder })}
                >
                  删除目录
                </DropdownMenuItem>
                {blockReason ? (
                  <p className="px-2 pb-1.5 text-[11px] leading-4 text-muted-foreground" data-testid="folder-delete-reason">
                    {blockReason}
                  </p>
                ) : null}
              </DropdownMenuContent>
            </DropdownMenu>
          ) : null}
        </div>
        {hasChildren && expanded ? children.map((child) => renderFolder(child, level + 1)) : null}
      </div>
    );
  }

  function rootRow(key: "all" | "unfiled", label: string, count: number | undefined, onClick: () => void) {
    const Icon = key === "all" ? Library : Inbox;
    const isSelected = selectedKey === key;
    return (
      <div
        className={cn(
          "flex items-center gap-1 rounded-md pl-1 pr-2 text-[13px] hover:bg-secondary",
          isSelected && "bg-secondary font-medium text-primary",
          key === "unfiled" && !isSelected && "text-muted-foreground",
        )}
      >
        <button
          type="button"
          className="flex min-w-0 flex-1 items-center gap-1.5 py-1 text-left"
          aria-current={isSelected ? "true" : undefined}
          onClick={onClick}
          data-testid={`folder-node-${key}`}
        >
          <Icon className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <span className="truncate">{label}</span>
        </button>
        {count !== undefined ? (
          <span className="shrink-0 text-[11px] tabular-nums text-muted-foreground" data-testid={`folder-node-${key}-count`}>
            {count}
          </span>
        ) : null}
      </div>
    );
  }

  async function changeLifecycle(folder: LibraryFolder) {
    setSubmitting(true);
    try {
      await updateLibraryFolder(folder.folder_id, { lifecycle_action: folder.lifecycle_status === "archived" ? "restore" : "archive" });
      setMenuFolderId(null);
      if (selectedFolderId && subtreeIds(folder.folder_id).has(selectedFolderId)) onSelect(null, scope);
      onLifecycleChange?.();
      await loadFolders();
      toast.success(folder.lifecycle_status === "archived" ? "目录已恢复" : "目录已归档，可勾选显示已归档目录后恢复");
    } catch (error) { toast.error(folderErrorMessage(error, "目录状态未能更新，请重试")); }
    finally { setSubmitting(false); }
  }

  const topFolders = childrenOf.get(null) ?? [];
  const moveParentOptions = dialog?.kind === "move" ? parentOptions(subtreeIds(dialog.folder.folder_id)) : [];

  return (
    <div className="folder-tree-container">
      <label className="flex items-center gap-2 px-3 py-2 text-xs"><input type="checkbox" aria-label="显示已归档目录" checked={showArchived} onChange={event => setShowArchived(event.target.checked)} />显示已归档目录</label>
      <div className="folder-tree-header">
        <span className="text-[14px] font-semibold">目录</span>
        <div className="flex items-center gap-1">
          <Button
            variant="ghost"
            size="sm"
            className="h-7 w-7 p-0 text-muted-foreground"
            onClick={() => void loadFolders()}
            aria-label="刷新目录"
            title="刷新目录"
          >
            <RefreshCw className="h-3.5 w-3.5" />
          </Button>
          {canCreate ? (
            <Button
              size="sm"
              variant="secondary"
              className="h-7 gap-1 px-2 text-xs text-primary"
              onClick={openCreateFromHeader}
            >
              <Plus className="h-3.5 w-3.5" aria-hidden="true" />
              新建目录
            </Button>
          ) : null}
        </div>
      </div>
      <div className="px-3 pt-2">
        <div className="relative">
          <Search className="pointer-events-none absolute left-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
          <Input
            className="h-7 pl-7 text-xs"
            placeholder="找目录"
            aria-label="找目录"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
        </div>
      </div>

      {loading && allFolders.length === 0 ? (
        <div className="flex justify-center py-6">
          <Loader2 className="h-4 w-4 animate-spin" />
        </div>
      ) : (
        <nav className="min-h-0 flex-1 overflow-y-auto px-2 py-2" aria-label="目录">
          {rootRow("all", allLabel, totals?.all, () => onSelect(null, scope))}
          {topFolders.map((folder) => renderFolder(folder, 1))}
          {visibleIds && visibleIds.size === 0 ? (
            <p className="px-3 py-2 text-xs text-muted-foreground">没有名字里含“{query.trim()}”的目录</p>
          ) : null}
          {rootRow("unfiled", "未归类", totals?.unfiled, () => onSelect(UNFILED_FOLDER_ID, scope))}
        </nav>
      )}

      <Dialog
        open={dialog?.kind === "create" || dialog?.kind === "rename" || dialog?.kind === "move"}
        onOpenChange={(open) => { if (!open && !submitting) setDialog(null); }}
      >
        <DialogContent className="sm:max-w-[420px]">
          {dialog?.kind === "create" ? (
            <form className="space-y-4" onSubmit={(event) => { event.preventDefault(); void submitCreate(); }}>
              <DialogHeader>
                <DialogTitle>新建目录</DialogTitle>
                <DialogDescription className="sr-only">填写目录名称并选择放在哪里</DialogDescription>
              </DialogHeader>
              <label className="block space-y-1.5 text-sm">
                <span>目录名称</span>
                <Input autoFocus value={nameInput} onChange={(event) => setNameInput(event.target.value)} aria-label="目录名称" />
              </label>
              <label className="block space-y-1.5 text-sm">
                <span>放在</span>
                <ParentFolderSelect value={parentInput} options={parentOptions()} onChange={setParentInput} />
              </label>
              <p className="text-sm text-muted-foreground" data-testid="folder-create-scope">
                谁能看到：{scope === "system" ? "所有人（系统知识库）" : "仅自己"}
              </p>
              <DialogFooter>
                <Button type="button" variant="outline" disabled={submitting} onClick={() => setDialog(null)}>取消</Button>
                <Button type="submit" disabled={submitting || !nameInput.trim()}>
                  {submitting ? <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" /> : null}
                  创建
                </Button>
              </DialogFooter>
            </form>
          ) : dialog?.kind === "rename" ? (
            <form className="space-y-4" onSubmit={(event) => { event.preventDefault(); void submitRename(dialog.folder); }}>
              <DialogHeader>
                <DialogTitle>重命名目录</DialogTitle>
                <DialogDescription className="sr-only">输入新的目录名称</DialogDescription>
              </DialogHeader>
              <Input autoFocus value={nameInput} onChange={(event) => setNameInput(event.target.value)} aria-label="目录名称" />
              <DialogFooter>
                <Button type="button" variant="outline" disabled={submitting} onClick={() => setDialog(null)}>取消</Button>
                <Button type="submit" disabled={submitting || !nameInput.trim()}>保存</Button>
              </DialogFooter>
            </form>
          ) : dialog?.kind === "move" ? (
            <form className="space-y-4" onSubmit={(event) => { event.preventDefault(); void submitMove(dialog.folder); }}>
              <DialogHeader>
                <DialogTitle>移动“{dialog.folder.folder_name}”</DialogTitle>
                <DialogDescription>目录里的文件和子目录会一起移动。</DialogDescription>
              </DialogHeader>
              <label className="block space-y-1.5 text-sm">
                <span>放在</span>
                <ParentFolderSelect value={parentInput} options={moveParentOptions} onChange={setParentInput} />
              </label>
              <DialogFooter>
                <Button type="button" variant="outline" disabled={submitting} onClick={() => setDialog(null)}>取消</Button>
                <Button type="submit" disabled={submitting}>移动</Button>
              </DialogFooter>
            </form>
          ) : null}
        </DialogContent>
      </Dialog>

      <AlertDialog open={dialog?.kind === "delete"} onOpenChange={(open) => { if (!open) setDialog(null); }}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>删除目录“{dialog?.kind === "delete" ? dialog.folder.folder_name : ""}”？</AlertDialogTitle>
            <AlertDialogDescription>目录已经是空的，删除后不能恢复。</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>取消</AlertDialogCancel>
            <AlertDialogAction
              onClick={() => {
                if (dialog?.kind === "delete") void submitDelete(dialog.folder);
              }}
            >
              删除
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}

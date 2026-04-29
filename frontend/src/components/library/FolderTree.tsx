"use client";

import { useEffect, useState } from "react";
import { Loader2, ChevronDown, ChevronRight } from "lucide-react";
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
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { toast } from "sonner";
import { useAuth } from "@/lib/auth-context";
import {
  LibraryFolder,
  createLibraryFolder,
  deleteLibraryFolder,
  getUserId,
  listLibraryFolders,
  renameLibraryFolder,
} from "@/lib/api";

type FolderTreeProps = {
  selectedFolderId: string | null;
  selectedScope: string | null;
  onSelect: (folderId: string | null, scope: string | null, ownerUserId?: string) => void;
  refreshKey?: number;
  mode?: "all" | "user_only" | "system_kb";
};

type TreeNodeData = {
  key: string;
  title: React.ReactNode;
  children?: TreeNodeData[];
  isLeaf?: boolean;
};

function TreeNode({
  node,
  level = 0,
  selectedKey,
  onSelect,
}: {
  node: TreeNodeData;
  level?: number;
  selectedKey: string;
  onSelect: (key: string) => void;
}) {
  const [expanded, setExpanded] = useState(true);
  const isSelected = node.key === selectedKey;
  const hasChildren = node.children && node.children.length > 0;

  return (
    <div>
      <div
        className={cn(
          "flex items-center gap-1 px-2 py-1 rounded cursor-pointer text-[13px] hover:bg-secondary",
          isSelected && "bg-secondary text-primary font-medium border-l-2 border-primary"
        )}
        style={{ paddingLeft: `${level * 16 + 8}px` }}
        onClick={() => onSelect(node.key)}
      >
        {hasChildren ? (
          <button
            className="p-0.5 hover:bg-secondary rounded"
            aria-label={expanded ? "折叠" : "展开"}
            onClick={(e) => {
              e.stopPropagation();
              setExpanded(!expanded);
            }}
          >
            {expanded ? (
              <ChevronDown className="h-3 w-3" />
            ) : (
              <ChevronRight className="h-3 w-3" />
            )}
          </button>
        ) : (
          <span className="w-4" />
        )}
        <span className="flex-1 min-w-0">{node.title}</span>
      </div>
      {hasChildren && expanded && (
        <div>
          {node.children!.map((child) => (
            <TreeNode
              key={child.key}
              node={child}
              level={level + 1}
              selectedKey={selectedKey}
              onSelect={onSelect}
            />
          ))}
        </div>
      )}
    </div>
  );
}

export default function FolderTree({
  selectedFolderId,
  selectedScope,
  onSelect,
  refreshKey,
  mode = "all",
}: FolderTreeProps) {
  const { user } = useAuth();
  const [folders, setFolders] = useState<LibraryFolder[]>([]);
  const [loading, setLoading] = useState(false);
  const [creating, setCreating] = useState(false);
  const [newFolderName, setNewFolderName] = useState("");
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editName, setEditName] = useState("");

  useEffect(() => {
    void loadFolders();
  }, [refreshKey, mode]);

  async function loadFolders() {
    setLoading(true);
    try {
      const res = await listLibraryFolders(
        mode === "user_only" ? "user" : mode === "system_kb" ? "system_kb" : undefined,
      );
      setFolders(res.folders);
    } catch (err: any) {
      toast.error(err?.status === 403 ? "没有权限查看文件夹" : "加载文件夹失败");
    } finally {
      setLoading(false);
    }
  }

  // Folder creation requires a writable scope context
  const currentUserId = getUserId();
  const canManage = mode === "system_kb" ? user?.role === "admin" : user?.role === "admin" || user?.role === "member";
  const selectedFolder = selectedFolderId ? folders.find((f) => f.folder_id === selectedFolderId) : null;
  const isForeignUserFolder = selectedFolder?.visibility_scope === "user"
    && selectedFolder.owner_user_id !== currentUserId;
  const canCreateFolder = (selectedScope === "system" || selectedScope === "user" || !!selectedFolderId)
    && !isForeignUserFolder
    && !!canManage;

  async function handleCreate() {
    const name = newFolderName.trim();
    if (!name || !canCreateFolder) return;
    setCreating(true);
    try {
      const payload: Parameters<typeof createLibraryFolder>[0] = { folder_name: name };
      // Inherit scope and parent from current selection
      if (selectedScope === "system" || selectedScope === "user") {
        payload.visibility_scope = selectedScope;
      }
      if (selectedFolderId) {
        payload.parent_folder_id = selectedFolderId;
        // Also inherit scope from the selected folder if scope wasn't set by virtual node
        if (!payload.visibility_scope) {
          const parentFolder = folders.find((f) => f.folder_id === selectedFolderId);
          if (parentFolder) {
            payload.visibility_scope = parentFolder.visibility_scope;
          }
        }
      }
      await createLibraryFolder(payload);
      setNewFolderName("");
      toast.success("文件夹已创建");
      await loadFolders();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "创建失败");
    } finally {
      setCreating(false);
    }
  }

  async function handleRename(folderId: string) {
    const name = editName.trim();
    if (!name) return;
    try {
      await renameLibraryFolder(folderId, name);
      setEditingId(null);
      toast.success("已重命名");
      await loadFolders();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "重命名失败");
    }
  }

  async function handleDelete(folderId: string) {
    try {
      await deleteLibraryFolder(folderId);
      toast.success("文件夹已删除");
      if (selectedFolderId === folderId) {
        onSelect(null, null);
      }
      await loadFolders();
    } catch (e) {
      const msg = e instanceof Error ? e.message : "删除失败";
      if (msg.includes("FOLDER_NOT_EMPTY") || msg.includes("409")) {
        toast.error("文件夹不为空，请先移除其中的文件和子文件夹");
      } else {
        toast.error(msg);
      }
    }
  }

  // Build tree: virtual root nodes for scope, then folder nodes
  const selectedKeys: string[] = [];
  if (selectedFolderId) {
    selectedKeys.push(`folder:${selectedFolderId}`);
  } else if (selectedScope === "system") {
    selectedKeys.push("scope:system");
  } else if (selectedScope === "user") {
    selectedKeys.push("scope:user");
  } else if (mode === "user_only") {
    selectedKeys.push("scope:user");
  } else {
    selectedKeys.push("all");
  }

  function buildFolderNodes(parentId: string | null, scopeFilter?: "system" | "user"): TreeNodeData[] {
    return folders
      .filter((f) => f.parent_folder_id === parentId)
      .filter((f) => !scopeFilter || f.visibility_scope === scopeFilter)
      .map((f) => {
        const isWritable = !!canManage && (
          (f.visibility_scope === "system" && user?.role === "admin")
          || (f.visibility_scope === "user" && f.owner_user_id === currentUserId)
        );
        return {
          key: `folder:${f.folder_id}`,
          title: editingId === f.folder_id ? (
            <span onClick={(e) => e.stopPropagation()}>
              <Input
                className="h-6 w-[120px] text-xs"
                value={editName}
                onChange={(e) => setEditName(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") void handleRename(f.folder_id);
                }}
                onBlur={() => setEditingId(null)}
                autoFocus
              />
            </span>
          ) : (
            <span
              className="folder-tree-label"
              onDoubleClick={isWritable ? (e) => {
                e.stopPropagation();
                setEditingId(f.folder_id);
                setEditName(f.folder_name);
              } : undefined}
            >
              <span>{f.folder_name}</span>
              <span className="text-muted-foreground text-badge ml-1">
                ({f.file_count})
              </span>
              {isWritable && (
                <AlertDialog>
                  <AlertDialogTrigger asChild>
                    <button
                      className="folder-delete-btn"
                      onClick={(e) => e.stopPropagation()}
                      title="删除文件夹"
                      aria-label="删除文件夹"
                    >
                      ×
                    </button>
                  </AlertDialogTrigger>
                  <AlertDialogContent>
                    <AlertDialogHeader>
                      <AlertDialogTitle>确定删除此文件夹？</AlertDialogTitle>
                      <AlertDialogDescription>空文件夹才能删除</AlertDialogDescription>
                    </AlertDialogHeader>
                    <AlertDialogFooter>
                      <AlertDialogCancel>取消</AlertDialogCancel>
                      <AlertDialogAction onClick={() => void handleDelete(f.folder_id)}>
                        删除
                      </AlertDialogAction>
                    </AlertDialogFooter>
                  </AlertDialogContent>
                </AlertDialog>
              )}
            </span>
          ),
          children: buildFolderNodes(f.folder_id),
          isLeaf: folders.filter((c) => c.parent_folder_id === f.folder_id).length === 0,
        };
      });
  }

  const systemChildren = buildFolderNodes(null, "system");
  const userChildren = buildFolderNodes(null, "user");

  const treeData: TreeNodeData[] = mode === "system_kb"
    ? [
        { key: "scope:system", title: "系统知识库", children: systemChildren, isLeaf: systemChildren.length === 0 },
      ]
    : mode === "user_only"
    ? [
        { key: "scope:user", title: "我的文件夹", children: userChildren, isLeaf: userChildren.length === 0 },
      ]
    : [
        { key: "all", title: "全部文件", isLeaf: true },
        { key: "scope:system", title: "系统文件", children: systemChildren, isLeaf: systemChildren.length === 0 },
        { key: "scope:user", title: "个人文件", children: userChildren, isLeaf: userChildren.length === 0 },
      ];

  function handleTreeSelect(keys: string[]) {
    const key = keys[0];
    if (!key) return;
    if (key === "all") {
      onSelect(null, null);
    } else if (key === "scope:system") {
      onSelect(null, "system");
    } else if (key === "scope:user") {
      onSelect(null, "user");
    } else if (key.startsWith("folder:")) {
      const fid = key.replace("folder:", "");
      const folder = folders.find((f) => f.folder_id === fid);
      onSelect(fid, folder?.visibility_scope ?? null, folder?.owner_user_id);
    }
  }

  return (
    <div className="folder-tree-container">
      <div className="folder-tree-header">
        <span className="font-semibold text-[13px]">资料库</span>
        <Button
          variant="ghost"
          size="sm"
          onClick={() => void loadFolders()}
          title="刷新"
          className="text-xs h-6 px-1.5"
        >
          ↻
        </Button>
      </div>

      {loading ? (
        <div className="flex justify-center py-6">
          <Loader2 className="h-4 w-4 animate-spin" />
        </div>
      ) : (
        <div className="flex-1 py-2 px-1">
          {treeData.map((node) => (
            <TreeNode
              key={node.key}
              node={node}
              selectedKey={selectedKeys[0]}
              onSelect={(key) => handleTreeSelect([key])}
            />
          ))}
        </div>
      )}

      {canManage ? (
        <div className="folder-tree-create">
          <div className="flex">
            <Input
              className="h-7 text-xs rounded-r-none"
              placeholder={canCreateFolder ? "新文件夹" : "先选择范围"}
              disabled={!canCreateFolder}
              value={newFolderName}
              onChange={(e) => setNewFolderName(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") void handleCreate();
              }}
            />
            <Button
              size="sm"
              className="h-7 rounded-l-none px-2"
              disabled={creating || !canCreateFolder}
              onClick={() => void handleCreate()}
            >
              {creating ? <Loader2 className="h-3 w-3 animate-spin" /> : "+"}
            </Button>
          </div>
        </div>
      ) : null}
    </div>
  );
}

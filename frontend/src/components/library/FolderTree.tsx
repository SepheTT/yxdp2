"use client";

import { useEffect, useState } from "react";
import { Button, Input, Popconfirm, Space, Spin, Tree, message } from "antd";
import type { DataNode } from "antd/es/tree";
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
};

export default function FolderTree({
  selectedFolderId,
  selectedScope,
  onSelect,
  refreshKey,
}: FolderTreeProps) {
  const [folders, setFolders] = useState<LibraryFolder[]>([]);
  const [loading, setLoading] = useState(false);
  const [creating, setCreating] = useState(false);
  const [newFolderName, setNewFolderName] = useState("");
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editName, setEditName] = useState("");
  const [messageApi, contextHolder] = message.useMessage();

  useEffect(() => {
    void loadFolders();
  }, [refreshKey]);

  async function loadFolders() {
    setLoading(true);
    try {
      const res = await listLibraryFolders();
      setFolders(res.folders);
    } catch {
      messageApi.error("加载文件夹失败");
    } finally {
      setLoading(false);
    }
  }

  // Folder creation requires a writable scope context
  const currentUserId = getUserId();
  const selectedFolder = selectedFolderId ? folders.find((f) => f.folder_id === selectedFolderId) : null;
  const isForeignUserFolder = selectedFolder?.visibility_scope === "user"
    && selectedFolder.owner_user_id !== currentUserId;
  const canCreateFolder = (selectedScope === "system" || selectedScope === "user" || !!selectedFolderId)
    && !isForeignUserFolder;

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
      messageApi.success("文件夹已创建");
      await loadFolders();
    } catch (e) {
      messageApi.error(e instanceof Error ? e.message : "创建失败");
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
      messageApi.success("已重命名");
      await loadFolders();
    } catch (e) {
      messageApi.error(e instanceof Error ? e.message : "重命名失败");
    }
  }

  async function handleDelete(folderId: string) {
    try {
      await deleteLibraryFolder(folderId);
      messageApi.success("文件夹已删除");
      if (selectedFolderId === folderId) {
        onSelect(null, null);
      }
      await loadFolders();
    } catch (e) {
      const msg = e instanceof Error ? e.message : "删除失败";
      if (msg.includes("FOLDER_NOT_EMPTY") || msg.includes("409")) {
        messageApi.error("文件夹不为空，请先移除其中的文件和子文件夹");
      } else {
        messageApi.error(msg);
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
  } else {
    selectedKeys.push("all");
  }

  function buildFolderNodes(parentId: string | null, scopeFilter?: "system" | "user"): DataNode[] {
    return folders
      .filter((f) => f.parent_folder_id === parentId)
      .filter((f) => !scopeFilter || f.visibility_scope === scopeFilter)
      .map((f) => {
        // Folder is writable if system (admin page) or user-owned by current user
        const isWritable = f.visibility_scope === "system" || f.owner_user_id === currentUserId;
        return {
        key: `folder:${f.folder_id}`,
        title: editingId === f.folder_id ? (
          <span onClick={(e) => e.stopPropagation()}>
            <Input
              size="small"
              value={editName}
              onChange={(e) => setEditName(e.target.value)}
              onPressEnter={() => void handleRename(f.folder_id)}
              onBlur={() => setEditingId(null)}
              autoFocus
              style={{ width: 120 }}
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
            <span style={{ color: "var(--text-tertiary)", fontSize: 12, marginLeft: 4 }}>
              ({f.file_count})
            </span>
            {isWritable && (
            <Popconfirm
              title="确定删除此文件夹？"
              description="空文件夹才能删除"
              onConfirm={(e) => {
                e?.stopPropagation();
                void handleDelete(f.folder_id);
              }}
              onCancel={(e) => e?.stopPropagation()}
              okText="删除"
              cancelText="取消"
            >
              <Button
                type="text"
                className="folder-delete-btn"
                onClick={(e) => e.stopPropagation()}
                title="删除文件夹"
              >
                ×
              </Button>
            </Popconfirm>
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

  const treeData: DataNode[] = [
    { key: "all", title: "全部文件", isLeaf: true },
    { key: "scope:system", title: "系统文件", children: systemChildren, isLeaf: systemChildren.length === 0 },
    { key: "scope:user", title: "个人文件", children: userChildren, isLeaf: userChildren.length === 0 },
  ];

  function handleTreeSelect(keys: React.Key[]) {
    const key = keys[0] as string;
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
      {contextHolder}
      <div className="folder-tree-header">
        <span style={{ fontWeight: 600, fontSize: 13 }}>资料库</span>
        <Button
          type="text"
          size="small"
          onClick={() => void loadFolders()}
          title="刷新"
          style={{ fontSize: 12 }}
        >
          ↻
        </Button>
      </div>

      {loading ? (
        <div style={{ textAlign: "center", padding: 24 }}>
          <Spin size="small" />
        </div>
      ) : (
        <Tree
          treeData={treeData}
          selectedKeys={selectedKeys}
          onSelect={handleTreeSelect}
          defaultExpandAll
          blockNode
          style={{ fontSize: 13 }}
        />
      )}

      <div className="folder-tree-create">
        <Space.Compact style={{ width: "100%" }}>
          <Input
            size="small"
            placeholder={canCreateFolder ? "新文件夹" : "先选择范围"}
            disabled={!canCreateFolder}
            value={newFolderName}
            onChange={(e) => setNewFolderName(e.target.value)}
            onPressEnter={() => void handleCreate()}
          />
          <Button
            size="small"
            type="primary"
            loading={creating}
            disabled={!canCreateFolder}
            onClick={() => void handleCreate()}
          >
            +
          </Button>
        </Space.Compact>
      </div>
    </div>
  );
}

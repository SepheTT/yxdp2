"use client";

import { useEffect, useState } from "react";
import { Button, Input, Popconfirm, Space, Spin, Tree, message } from "antd";
import type { DataNode } from "antd/es/tree";
import {
  LibraryFolder,
  createLibraryFolder,
  deleteLibraryFolder,
  listLibraryFolders,
  renameLibraryFolder,
} from "@/lib/api";

type FolderTreeProps = {
  selectedFolderId: string | null;
  selectedScope: string | null;
  onSelect: (folderId: string | null, scope: string | null) => void;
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

  async function handleCreate() {
    const name = newFolderName.trim();
    if (!name) return;
    setCreating(true);
    try {
      await createLibraryFolder({ folder_name: name });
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

  function buildFolderNodes(parentId: string | null): DataNode[] {
    return folders
      .filter((f) => f.parent_folder_id === parentId)
      .map((f) => ({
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
            onDoubleClick={(e) => {
              e.stopPropagation();
              setEditingId(f.folder_id);
              setEditName(f.folder_name);
            }}
          >
            <span>{f.folder_name}</span>
            <span style={{ color: "var(--text-tertiary)", fontSize: 12, marginLeft: 4 }}>
              ({f.file_count})
            </span>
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
              <button
                className="folder-delete-btn"
                onClick={(e) => e.stopPropagation()}
                title="删除文件夹"
              >
                ×
              </button>
            </Popconfirm>
          </span>
        ),
        children: buildFolderNodes(f.folder_id),
        isLeaf: folders.filter((c) => c.parent_folder_id === f.folder_id).length === 0,
      }));
  }

  const treeData: DataNode[] = [
    { key: "all", title: "全部文件", isLeaf: true },
    { key: "scope:system", title: "系统文件", isLeaf: true },
    { key: "scope:user", title: "个人文件", isLeaf: true },
    ...buildFolderNodes(null),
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
      onSelect(key.replace("folder:", ""), null);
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
            placeholder="新文件夹"
            value={newFolderName}
            onChange={(e) => setNewFolderName(e.target.value)}
            onPressEnter={() => void handleCreate()}
          />
          <Button
            size="small"
            type="primary"
            loading={creating}
            onClick={() => void handleCreate()}
          >
            +
          </Button>
        </Space.Compact>
      </div>
    </div>
  );
}

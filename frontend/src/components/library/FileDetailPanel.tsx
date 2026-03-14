"use client";

import { useCallback, useEffect, useState } from "react";
import {
  Button,
  Descriptions,
  Input,
  Popconfirm,
  Select,
  Space,
  Spin,
  Tag,
  message,
} from "antd";
import type {
  FileReferences,
  LibraryFile,
  LibraryFolder,
} from "@/lib/api";
import {
  deleteLibraryFile,
  getFileReferences,
  getUserId,
  listLibraryFolders,
  patchLibraryFile,
  reprocessLibraryFile,
} from "@/lib/api";

type FileDetailPanelProps = {
  file: LibraryFile;
  onClose: () => void;
  onFileChanged: () => void;
};

function statusColor(status: string | null): string {
  switch (status) {
    case "success": return "green";
    case "active": return "green";
    case "pending": return "orange";
    case "running": return "blue";
    case "failed": return "red";
    case "error": return "red";
    case "archived": return "default";
    case "deleted": return "default";
    default: return "default";
  }
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export default function FileDetailPanel({
  file,
  onClose,
  onFileChanged,
}: FileDetailPanelProps) {
  const [refs, setRefs] = useState<FileReferences | null>(null);
  const [loadingRefs, setLoadingRefs] = useState(false);
  const [folders, setFolders] = useState<LibraryFolder[]>([]);
  const [actionLoading, setActionLoading] = useState<string | null>(null);
  const [renaming, setRenaming] = useState(false);
  const [newName, setNewName] = useState("");
  const [moving, setMoving] = useState(false);
  const [targetFolder, setTargetFolder] = useState<string | null>(null);
  const [messageApi, contextHolder] = message.useMessage();

  const loadRefs = useCallback(async () => {
    setLoadingRefs(true);
    try {
      const r = await getFileReferences(file.file_id);
      setRefs(r);
    } catch {
      // ignore
    } finally {
      setLoadingRefs(false);
    }
  }, [file.file_id]);

  useEffect(() => {
    void loadRefs();
    void loadFolders();
  }, [loadRefs]);

  async function loadFolders() {
    try {
      const res = await listLibraryFolders();
      setFolders(res.folders);
    } catch {
      // ignore
    }
  }

  async function handleRename() {
    const name = newName.trim();
    if (!name) return;
    setActionLoading("rename");
    try {
      await patchLibraryFile(file.file_id, { display_name: name });
      messageApi.success("已重命名");
      setRenaming(false);
      onFileChanged();
    } catch (e) {
      messageApi.error(e instanceof Error ? e.message : "重命名失败");
    } finally {
      setActionLoading(null);
    }
  }

  async function handleMove() {
    setActionLoading("move");
    try {
      await patchLibraryFile(file.file_id, { folder_id: targetFolder });
      messageApi.success("已移动");
      setMoving(false);
      onFileChanged();
    } catch (e) {
      messageApi.error(e instanceof Error ? e.message : "移动失败");
    } finally {
      setActionLoading(null);
    }
  }

  async function handleLifecycle(action: "archive" | "restore") {
    setActionLoading(action);
    try {
      await patchLibraryFile(file.file_id, { lifecycle_action: action });
      messageApi.success(action === "archive" ? "已归档" : "已恢复");
      onFileChanged();
    } catch (e) {
      messageApi.error(e instanceof Error ? e.message : "操作失败");
    } finally {
      setActionLoading(null);
    }
  }

  async function handleDelete() {
    setActionLoading("delete");
    try {
      await deleteLibraryFile(file.file_id);
      messageApi.success("已删除");
      onFileChanged();
      onClose();
    } catch (e) {
      messageApi.error(e instanceof Error ? e.message : "删除失败");
    } finally {
      setActionLoading(null);
    }
  }

  async function handleReprocess() {
    setActionLoading("reprocess");
    try {
      await reprocessLibraryFile(file.file_id);
      messageApi.success("已触发重新处理");
      onFileChanged();
    } catch (e) {
      messageApi.error(e instanceof Error ? e.message : "重新处理失败");
    } finally {
      setActionLoading(null);
    }
  }

  const folderName = file.folder_id
    ? folders.find((f) => f.folder_id === file.folder_id)?.folder_name || file.folder_id.slice(0, 8)
    : "根目录";

  return (
    <div className="file-detail-panel">
      {contextHolder}
      <div className="file-detail-header">
        <h3 className="file-detail-title" title={file.original_name}>
          {file.original_name}
        </h3>
        <Button type="text" className="file-detail-close" onClick={onClose} title="关闭">
          ×
        </Button>
      </div>

      <Descriptions column={1} size="small" className="file-detail-desc" labelStyle={{ width: 80 }}>
        <Descriptions.Item label="文件大小">{formatBytes(file.file_size_bytes)}</Descriptions.Item>
        <Descriptions.Item label="可见范围">
          <Tag color={file.visibility_scope === "system" ? "blue" : "default"}>
            {file.visibility_scope === "system" ? "系统" : "个人"}
          </Tag>
        </Descriptions.Item>
        <Descriptions.Item label="所有者">{file.owner_user_id}</Descriptions.Item>
        <Descriptions.Item label="文件夹">{folderName}</Descriptions.Item>
        <Descriptions.Item label="文档类型">
          {file.doc_type === "paper" ? (
            <Tag color="purple">医疗文献</Tag>
          ) : file.doc_type ? (
            <Tag>{file.doc_type}</Tag>
          ) : (
            "-"
          )}
        </Descriptions.Item>
        <Descriptions.Item label="生命周期">
          <Tag color={statusColor(file.lifecycle_status)}>{file.lifecycle_status}</Tag>
        </Descriptions.Item>
        <Descriptions.Item label="解析状态">
          <Tag color={statusColor(file.parse_status)}>{file.parse_status || "-"}</Tag>
        </Descriptions.Item>
        <Descriptions.Item label="索引状态">
          <Tag color={statusColor(file.index_status)}>{file.index_status || "-"}</Tag>
        </Descriptions.Item>
        <Descriptions.Item label="可检索">
          {file.is_searchable ? <Tag color="green">是</Tag> : <Tag>否</Tag>}
        </Descriptions.Item>
        <Descriptions.Item label="图谱状态">
          <Tag color={statusColor(file.graph_status)}>{file.graph_status || "-"}</Tag>
        </Descriptions.Item>
        <Descriptions.Item label="创建时间">{file.created_at}</Descriptions.Item>
      </Descriptions>

      {/* References */}
      <div className="file-detail-section">
        <div className="file-detail-section-title">引用统计</div>
        {loadingRefs ? (
          <Spin size="small" />
        ) : refs ? (
          <Space size={12}>
            <span>技能: <strong>{refs.skill_count}</strong></span>
            <span>对话: <strong>{refs.chat_count}</strong></span>
            <span>点评: <strong>{refs.review_count}</strong></span>
          </Space>
        ) : (
          <span style={{ color: "var(--text-tertiary)" }}>加载失败</span>
        )}
      </div>

      {/* Actions — only shown for writable files (system=admin, user=owner) */}
      {(file.visibility_scope === "system" || file.owner_user_id === getUserId()) && <div className="file-detail-section">
        <div className="file-detail-section-title">操作</div>
        <Space direction="vertical" size={8} style={{ width: "100%" }}>
          {/* Rename */}
          {renaming ? (
            <Space.Compact style={{ width: "100%" }}>
              <Input
                size="small"
                value={newName}
                onChange={(e) => setNewName(e.target.value)}
                onPressEnter={() => void handleRename()}
                placeholder="新文件名"
              />
              <Button
                size="small"
                type="primary"
                loading={actionLoading === "rename"}
                onClick={() => void handleRename()}
              >
                确定
              </Button>
              <Button size="small" onClick={() => setRenaming(false)}>取消</Button>
            </Space.Compact>
          ) : (
            <Button
              size="small"
              block
              onClick={() => { setRenaming(true); setNewName(file.original_name); }}
            >
              重命名
            </Button>
          )}

          {/* Move */}
          {moving ? (
            <Space.Compact style={{ width: "100%" }}>
              <Select
                size="small"
                style={{ flex: 1 }}
                placeholder="选择目标文件夹"
                allowClear
                value={targetFolder}
                onChange={(v) => setTargetFolder(v ?? null)}
                options={[
                  { label: "根目录", value: null as unknown as string },
                  ...folders
                    .filter((f) => f.visibility_scope === file.visibility_scope)
                    .filter((f) => f.visibility_scope !== "user" || f.owner_user_id === getUserId())
                    .map((f) => {
                      // Build path label: parent / name
                      const parts: string[] = [f.folder_name];
                      let pid = f.parent_folder_id;
                      while (pid) {
                        const parent = folders.find((p) => p.folder_id === pid);
                        if (parent) { parts.unshift(parent.folder_name); pid = parent.parent_folder_id; }
                        else break;
                      }
                      return { label: parts.join(" / "), value: f.folder_id };
                    }),
                ]}
              />
              <Button
                size="small"
                type="primary"
                loading={actionLoading === "move"}
                onClick={() => void handleMove()}
              >
                移动
              </Button>
              <Button size="small" onClick={() => setMoving(false)}>取消</Button>
            </Space.Compact>
          ) : (
            <Button size="small" block onClick={() => { setMoving(true); setTargetFolder(file.folder_id); }}>
              移动到文件夹
            </Button>
          )}

          {/* Archive / Restore */}
          {file.lifecycle_status === "active" && (
            <Popconfirm
              title="确定归档此文件？"
              description="归档后文件将不会出现在默认列表中"
              onConfirm={() => void handleLifecycle("archive")}
              okText="归档"
              cancelText="取消"
            >
              <Button size="small" block loading={actionLoading === "archive"}>
                归档
              </Button>
            </Popconfirm>
          )}
          {file.lifecycle_status === "archived" && (
            <Button
              size="small"
              block
              loading={actionLoading === "restore"}
              onClick={() => void handleLifecycle("restore")}
            >
              恢复
            </Button>
          )}

          {/* Reprocess */}
          <Popconfirm
            title="确定重新处理此文件？"
            description="将重新触发解析和索引"
            onConfirm={() => void handleReprocess()}
            okText="确定"
            cancelText="取消"
          >
            <Button size="small" block loading={actionLoading === "reprocess"}>
              重新处理
            </Button>
          </Popconfirm>

          {/* Delete */}
          {file.lifecycle_status !== "deleted" && (
            <Popconfirm
              title="确定删除此文件？"
              description="删除后文件将被标记为已删除"
              onConfirm={() => void handleDelete()}
              okText="删除"
              cancelText="取消"
              okButtonProps={{ danger: true }}
            >
              <Button
                size="small"
                block
                danger
                loading={actionLoading === "delete"}
              >
                删除
              </Button>
            </Popconfirm>
          )}
        </Space>
      </div>}
    </div>
  );
}

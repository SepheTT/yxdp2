"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { Button, Input, Select, Space, Table, Tag, message } from "antd";
import type { ColumnsType } from "antd/es/table";
import type { LibraryFile, LibraryFileQuery } from "@/lib/api";
import { listLibraryFiles } from "@/lib/api";

type FileTableProps = {
  folderId: string | null;
  scope: string | null;
  selectedFileId: string | null;
  onSelectFile: (file: LibraryFile) => void;
  refreshKey: number;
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

function formatDate(iso: string): string {
  if (!iso) return "-";
  const d = new Date(iso);
  return d.toLocaleDateString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
}

export default function FileTable({
  folderId,
  scope,
  selectedFileId,
  onSelectFile,
  refreshKey,
}: FileTableProps) {
  const [files, setFiles] = useState<LibraryFile[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [loading, setLoading] = useState(false);
  const [searchText, setSearchText] = useState("");
  const [lifecycleFilter, setLifecycleFilter] = useState<string | undefined>(undefined);
  const [indexFilter, setIndexFilter] = useState<string | undefined>(undefined);
  const [docTypeFilter, setDocTypeFilter] = useState<string | undefined>(undefined);
  const [messageApi, contextHolder] = message.useMessage();

  const loadFiles = useCallback(async () => {
    setLoading(true);
    try {
      const query: LibraryFileQuery = {
        page,
        page_size: pageSize,
      };
      if (folderId !== null) {
        query.folder_id = folderId;
      }
      if (scope) {
        query.scope = scope as "system" | "user";
      }
      if (searchText.trim()) {
        query.q = searchText.trim();
      }
      if (lifecycleFilter) {
        query.lifecycle_status = lifecycleFilter;
      }
      if (indexFilter) {
        query.index_status = indexFilter;
      }
      if (docTypeFilter) {
        query.doc_type = docTypeFilter;
      }
      const res = await listLibraryFiles(query);
      setFiles(res.items);
      setTotal(res.total);
    } catch {
      messageApi.error("加载文件列表失败");
    } finally {
      setLoading(false);
    }
  }, [page, pageSize, folderId, scope, searchText, lifecycleFilter, indexFilter, docTypeFilter, messageApi, refreshKey]);

  useEffect(() => {
    void loadFiles();
  }, [loadFiles]);

  // Reset page when filters change
  useEffect(() => {
    setPage(1);
  }, [folderId, scope, searchText, lifecycleFilter, indexFilter, docTypeFilter]);

  const columns: ColumnsType<LibraryFile> = useMemo(
    () => [
      {
        title: "文件名",
        dataIndex: "original_name",
        key: "original_name",
        ellipsis: true,
        render: (name: string, record) => (
          <span style={{ cursor: "pointer" }}>
            {name}
            {record.visibility_scope === "system" && (
              <Tag color="blue" style={{ marginLeft: 6, fontSize: 10 }}>系统</Tag>
            )}
          </span>
        ),
      },
      {
        title: "类型",
        dataIndex: "doc_type",
        key: "doc_type",
        width: 80,
        render: (v: string | null) => {
          if (v === "paper") return <Tag color="purple" style={{ fontSize: 11 }}>医疗文献</Tag>;
          if (v === "other") return <Tag style={{ fontSize: 11 }}>通用</Tag>;
          return <Tag style={{ fontSize: 11 }}>{v || "-"}</Tag>;
        },
      },
      {
        title: "大小",
        dataIndex: "file_size_bytes",
        key: "size",
        width: 90,
        render: (v: number) => formatBytes(v),
      },
      {
        title: "状态",
        key: "status",
        width: 160,
        render: (_: unknown, record) => (
          <Space size={2} wrap>
            <Tag color={statusColor(record.lifecycle_status)} style={{ fontSize: 11 }}>
              {record.lifecycle_status}
            </Tag>
            {record.index_status && (
              <Tag color={statusColor(record.index_status)} style={{ fontSize: 11 }}>
                索引:{record.index_status}
              </Tag>
            )}
          </Space>
        ),
      },
      {
        title: "时间",
        dataIndex: "created_at",
        key: "created_at",
        width: 120,
        render: (v: string) => formatDate(v),
      },
    ],
    []
  );

  return (
    <div className="file-table-container">
      {contextHolder}
      <div className="file-table-toolbar">
        <Input.Search
          placeholder="搜索文件名"
          size="small"
          allowClear
          onSearch={(v) => setSearchText(v)}
          style={{ width: 180 }}
        />
        <Select
          size="small"
          placeholder="生命周期"
          allowClear
          value={lifecycleFilter}
          onChange={(v) => setLifecycleFilter(v)}
          style={{ width: 110 }}
          options={[
            { label: "活跃", value: "active" },
            { label: "已归档", value: "archived" },
            { label: "已删除", value: "deleted" },
          ]}
        />
        <Select
          size="small"
          placeholder="索引状态"
          allowClear
          value={indexFilter}
          onChange={(v) => setIndexFilter(v)}
          style={{ width: 110 }}
          options={[
            { label: "成功", value: "success" },
            { label: "待处理", value: "pending" },
            { label: "失败", value: "failed" },
          ]}
        />
        <Select
          size="small"
          placeholder="文档类型"
          allowClear
          value={docTypeFilter}
          onChange={(v) => setDocTypeFilter(v)}
          style={{ width: 110 }}
          options={[
            { label: "通用", value: "other" },
            { label: "医疗文献", value: "paper" },
          ]}
        />
        <Button size="small" onClick={() => void loadFiles()}>
          刷新
        </Button>
      </div>

      <Table<LibraryFile>
        rowKey="file_id"
        dataSource={files}
        columns={columns}
        loading={loading}
        size="small"
        pagination={{
          current: page,
          pageSize,
          total,
          showSizeChanger: true,
          pageSizeOptions: ["10", "20", "50"],
          showTotal: (t) => `共 ${t} 个文件`,
          onChange: (p, ps) => {
            setPage(p);
            setPageSize(ps);
          },
        }}
        onRow={(record) => ({
          onClick: () => onSelectFile(record),
          className: record.file_id === selectedFileId ? "file-row-selected" : "",
          style: { cursor: "pointer" },
        })}
        scroll={{ x: 500 }}
        locale={{ emptyText: "暂无文件" }}
      />
    </div>
  );
}

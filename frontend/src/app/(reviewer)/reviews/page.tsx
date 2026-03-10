"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Button, Card, Input, Select, Space, Table, Tag, message } from "antd";
import type { ColumnsType } from "antd/es/table";
import {
  ReviewListItem,
  ReviewQuery,
  downloadReviewReport,
  listReviews,
  retryReview,
  reviewTypeLabel
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";

const STATUS_COLOR: Record<string, string> = {
  queued: "default",
  running: "processing",
  success: "success",
  failed: "error",
  blocked: "warning"
};

export default function ReviewListPage(): JSX.Element {
  const [items, setItems] = useState<ReviewListItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [query, setQuery] = useState<ReviewQuery>({ page: 1, page_size: 10 });
  const [keywordInput, setKeywordInput] = useState("");
  const [total, setTotal] = useState(0);
  const [messageApi, contextHolder] = message.useMessage();

  useEffect(() => {
    void load();
  }, [query]);

  async function load(): Promise<void> {
    setLoading(true);
    try {
      const result = await listReviews(query);
      setItems(result.items);
      setTotal(result.total);
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "加载点评列表失败");
    } finally {
      setLoading(false);
    }
  }

  async function onRetry(runId: string): Promise<void> {
    try {
      const result = await retryReview(runId);
      messageApi.success(`重跑已创建：${result.run_id}`);
      await load();
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "重跑失败");
    }
  }

  async function onDownload(runId: string, format: "markdown" | "pdf" | "doctor_markdown"): Promise<void> {
    try {
      const blob = await downloadReviewReport(runId, format);
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      if (format === "pdf") {
        anchor.download = `${runId}.pdf`;
      } else if (format === "doctor_markdown") {
        anchor.download = `${runId}.doctor.md`;
      } else {
        anchor.download = `${runId}.md`;
      }
      document.body.appendChild(anchor);
      anchor.click();
      document.body.removeChild(anchor);
      URL.revokeObjectURL(url);
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "导出失败");
    }
  }

  const columns: ColumnsType<ReviewListItem> = [
    { title: "Run ID", dataIndex: "run_id", key: "run_id", width: 240 },
    { title: "病例", dataIndex: "case_name", key: "case_name" },
    { title: "患者ID", dataIndex: "patient_id_masked", key: "patient_id_masked", width: 160 },
    {
      title: "点评类型",
      dataIndex: "review_types",
      key: "review_types",
      render: (types: string[]) => (
        <Space wrap>
          {types.map((type) => (
            <Tag key={type}>{reviewTypeLabel(type)}</Tag>
          ))}
        </Space>
      )
    },
    {
      title: "状态",
      dataIndex: "status",
      key: "status",
      width: 120,
      render: (value: string) => <Tag color={STATUS_COLOR[value] ?? "default"}>{value}</Tag>
    },
    {
      title: "结果",
      dataIndex: "final_outcome",
      key: "final_outcome",
      width: 140,
      render: (value: string) => {
        const color = value === "insufficient_info" ? "gold" : value === "blocked" ? "warning" : "blue";
        return <Tag color={color}>{value}</Tag>;
      }
    },
    { title: "创建时间", dataIndex: "created_at", key: "created_at", width: 240 },
    {
      title: "操作",
      key: "actions",
      width: 420,
      render: (_, record) => (
        <Space wrap>
          <Link href={`/reviews/${record.run_id}`}>查看详情</Link>
          <Button size="small" onClick={() => void onDownload(record.run_id, "markdown")}>
            导出MD
          </Button>
          <Button size="small" onClick={() => void onDownload(record.run_id, "doctor_markdown")}>
            医生版
          </Button>
          <Button size="small" onClick={() => void onRetry(record.run_id)}>
            重跑
          </Button>
        </Space>
      )
    }
  ];

  return (
    <>
      <Header breadcrumbs={[{ label: '任务看板' }]} />
      <Main>
      {contextHolder}
      <Card title="任务看板">
        <Space wrap style={{ marginBottom: 16 }}>
          <Select
            allowClear
            placeholder="状态"
            style={{ width: 160 }}
            options={[
              { label: "queued", value: "queued" },
              { label: "running", value: "running" },
              { label: "success", value: "success" },
              { label: "failed", value: "failed" },
              { label: "blocked", value: "blocked" }
            ]}
            onChange={(value) => setQuery((prev) => ({ ...prev, status: value ?? "", page: 1 }))}
          />
          <Select
            allowClear
            placeholder="点评类型"
            style={{ width: 220 }}
            options={[
              { label: "脑卒中", value: "stroke_medication_review" },
              { label: "肺炎", value: "pneumonia_medication_review" },
              { label: "PPI", value: "ppi_medication_review" },
              { label: "抗菌药", value: "antibiotic_medication_review" }
            ]}
            onChange={(value) => setQuery((prev) => ({ ...prev, review_type: value ?? "", page: 1 }))}
          />
          <Input
            placeholder="关键词：Run ID/病例/患者ID"
            style={{ width: 260 }}
            value={keywordInput}
            onChange={(event) => setKeywordInput(event.target.value)}
            onPressEnter={() => setQuery((prev) => ({ ...prev, keyword: keywordInput.trim(), page: 1 }))}
          />
          <Input
            placeholder="开始日期"
            type="date"
            style={{ width: 180 }}
            onChange={(event) => setQuery((prev) => ({ ...prev, date_from: event.target.value || undefined, page: 1 }))}
          />
          <Input
            placeholder="结束日期"
            type="date"
            style={{ width: 180 }}
            onChange={(event) => setQuery((prev) => ({ ...prev, date_to: event.target.value || undefined, page: 1 }))}
          />
          <Button onClick={() => setQuery((prev) => ({ ...prev, keyword: keywordInput.trim(), page: 1 }))}>查询</Button>
        </Space>

        <Table<ReviewListItem>
          rowKey="run_id"
          dataSource={items}
          columns={columns}
          loading={loading}
          scroll={{ x: 1500 }}
          pagination={{
            current: query.page ?? 1,
            pageSize: query.page_size ?? 10,
            total,
            showSizeChanger: true,
            onChange: (page, pageSize) => setQuery((prev) => ({ ...prev, page, page_size: pageSize }))
          }}
        />
      </Card>
      </Main>
    </>
  );
}

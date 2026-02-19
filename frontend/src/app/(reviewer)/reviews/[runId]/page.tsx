"use client";

import { useEffect, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import { Button, Card, Divider, Empty, List, Space, Table, Tag, Typography, message } from "antd";
import { ReviewDetail, downloadReviewReport, getReviewDetail, retryReview } from "@/lib/api";

const STATUS_COLOR: Record<string, string> = {
  queued: "default",
  running: "processing",
  success: "success",
  failed: "error",
  blocked: "warning"
};

export default function ReviewDetailPage(): JSX.Element {
  const { runId } = useParams<{ runId: string }>();
  const router = useRouter();
  const [detail, setDetail] = useState<ReviewDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [messageApi, contextHolder] = message.useMessage();

  useEffect(() => {
    if (!runId) {
      return;
    }
    void load();
  }, [runId]);

  async function load(): Promise<void> {
    setLoading(true);
    try {
      const data = await getReviewDetail(runId);
      setDetail(data);
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "加载详情失败");
    } finally {
      setLoading(false);
    }
  }

  async function onRetry(): Promise<void> {
    if (!runId) {
      return;
    }
    try {
      const result = await retryReview(runId);
      messageApi.success(`已创建重跑任务 ${result.run_id}`);
      router.push(`/reviews/${result.run_id}`);
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "重跑失败");
    }
  }

  async function onDownload(format: "markdown" | "pdf"): Promise<void> {
    if (!runId) {
      return;
    }

    try {
      const blob = await downloadReviewReport(runId, format);
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `${runId}.${format === "pdf" ? "pdf" : "md"}`;
      document.body.appendChild(anchor);
      anchor.click();
      document.body.removeChild(anchor);
      URL.revokeObjectURL(url);
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "导出失败");
    }
  }

  return (
    <main style={{ padding: 24 }}>
      {contextHolder}
      <Card
        loading={loading}
        title={`点评详情 ${runId}`}
        extra={
          <Space>
            <Button onClick={() => void onDownload("markdown")}>导出 Markdown</Button>
            <Button onClick={() => void onDownload("pdf")}>导出 PDF</Button>
            <Button onClick={() => void onRetry()}>重跑</Button>
          </Space>
        }
      >
        {!detail ? (
          <Empty description="暂无数据" />
        ) : (
          <Space direction="vertical" size={16} style={{ width: "100%" }}>
            <Space wrap>
              <Tag color={STATUS_COLOR[detail.status] ?? "default"}>status: {detail.status}</Tag>
              <Tag color={detail.final_outcome === "insufficient_info" ? "gold" : "blue"}>
                final_outcome: {detail.final_outcome}
              </Tag>
              <Tag color="purple">risk: {detail.overall_risk_level ?? "unknown"}</Tag>
            </Space>

            <List
              bordered
              dataSource={[
                { label: "总体结论", value: detail.overall_summary || "-" },
                { label: "模型", value: detail.model_info },
                { label: "技能版本", value: detail.skill_versions_used.join(", ") || "-" },
                { label: "知识库快照", value: detail.kb_snapshot_id || "-" }
              ]}
              renderItem={(item) => (
                <List.Item>
                  <Typography.Text strong>{item.label}：</Typography.Text>
                  <Typography.Text>{item.value}</Typography.Text>
                </List.Item>
              )}
            />

            <Divider style={{ margin: "8px 0" }}>Findings</Divider>

            {detail.findings.length === 0 ? (
              <Empty description="无 findings" />
            ) : (
              detail.findings.map((finding) => (
                <Card
                  key={finding.finding_id}
                  type="inner"
                  title={`${finding.finding_id} · ${finding.finding_type}`}
                  extra={
                    <Space>
                      <Tag color={finding.risk_level === "high" ? "error" : finding.risk_level === "medium" ? "gold" : "green"}>
                        {finding.risk_level || "unknown"}
                      </Tag>
                      {finding.blocked ? <Tag color="warning">blocked</Tag> : null}
                    </Space>
                  }
                >
                  <Space direction="vertical" size={8} style={{ width: "100%" }}>
                    <Typography.Text>
                      <Typography.Text strong>触发条件：</Typography.Text>
                      {finding.trigger_conditions.join("；") || "-"}
                    </Typography.Text>
                    <Typography.Text>
                      <Typography.Text strong>推理链路：</Typography.Text>
                      {finding.reasoning_path || "-"}
                    </Typography.Text>
                    <Typography.Text>
                      <Typography.Text strong>建议：</Typography.Text>
                      {finding.recommendation || "-"}
                    </Typography.Text>
                    <Typography.Text>
                      <Typography.Text strong>置信度：</Typography.Text>
                      {finding.confidence_score ?? "-"}
                    </Typography.Text>

                    <Table
                      rowKey="evidence_id"
                      size="small"
                      pagination={false}
                      dataSource={finding.evidence}
                      columns={[
                        { title: "文档", dataIndex: "doc_title", key: "doc_title", width: 200 },
                        { title: "版本", dataIndex: "doc_version", key: "doc_version", width: 120 },
                        { title: "页码", dataIndex: "page_no", key: "page_no", width: 80 },
                        { title: "段落", dataIndex: "paragraph_id", key: "paragraph_id", width: 100 },
                        { title: "引用", dataIndex: "quote_text", key: "quote_text" },
                        { title: "分数", dataIndex: "retrieval_score", key: "retrieval_score", width: 100 }
                      ]}
                      locale={{ emptyText: "无证据" }}
                      scroll={{ x: 1000 }}
                    />
                  </Space>
                </Card>
              ))
            )}
          </Space>
        )}
      </Card>
    </main>
  );
}

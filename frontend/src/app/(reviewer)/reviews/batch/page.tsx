"use client";

import { useState } from "react";
import Link from "next/link";
import { Button, Card, Select, Space, Table, Upload, message } from "antd";
import { Inbox } from "lucide-react";
import type { UploadFile } from "antd";
import {
  type ReviewType,
  type BatchReviewResult,
  REVIEW_TYPE_OPTIONS,
  uploadFiles,
  createBatchReviews,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";

const { Dragger } = Upload;

export default function BatchReviewPage() {
  const [fileList, setFileList] = useState<UploadFile[]>([]);
  const [reviewTypes, setReviewTypes] = useState<ReviewType[]>(["stroke_medication_review"]);
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<BatchReviewResult | null>(null);
  const [messageApi, contextHolder] = message.useMessage();

  const handleSubmit = async () => {
    if (fileList.length === 0) {
      messageApi.warning("请先上传文件");
      return;
    }
    if (fileList.length > 20) {
      messageApi.warning("单批最多 20 个文件");
      return;
    }
    if (reviewTypes.length === 0) {
      messageApi.warning("请选择点评类型");
      return;
    }

    setLoading(true);
    try {
      // Upload files first
      const rawFiles = fileList.map((f) => f.originFileObj).filter(Boolean) as File[];
      const fileIds = await uploadFiles(rawFiles);

      // Create batch reviews
      const batchResult = await createBatchReviews({
        file_ids: fileIds,
        review_types: reviewTypes,
        case_name_prefix: "批量点评",
      });
      setResult(batchResult);
      messageApi.success(`已创建 ${batchResult.total} 个点评任务`);
    } catch (err: unknown) {
      messageApi.error(err instanceof Error ? err.message : "批量创建失败");
    } finally {
      setLoading(false);
    }
  };

  const columns = [
    {
      title: "文件",
      dataIndex: "file_id",
      key: "file_id",
      render: (id: string) => id.substring(0, 8) + "...",
    },
    {
      title: "Run ID",
      dataIndex: "run_id",
      key: "run_id",
      render: (id: string) =>
        id ? <Link href={`/reviews/${id}`}>{id.substring(0, 8)}...</Link> : "-",
    },
    {
      title: "状态",
      dataIndex: "status",
      key: "status",
    },
  ];

  return (
    <>
      <Header breadcrumbs={[{ label: '任务看板', href: '/reviews' }, { label: '批量点评' }]} />
      <Main>
      {contextHolder}
      <Card title="批量点评" style={{ maxWidth: 920, marginBottom: 24 }}>
        <Space direction="vertical" size="large" style={{ width: "100%" }}>
          <Dragger
            multiple
            accept=".pdf,.PDF"
            fileList={fileList}
            beforeUpload={() => false}
            onChange={({ fileList: fl }) => setFileList(fl)}
          >
            <p className="ant-upload-drag-icon">
              <Inbox className="w-12 h-12 text-muted-foreground" />
            </p>
            <p className="ant-upload-text">点击或拖拽上传病历文件</p>
            <p className="ant-upload-hint">支持 PDF 格式，单批最多 20 个文件</p>
          </Dragger>

          <div>
            <div style={{ marginBottom: 8, fontWeight: 500 }}>点评类型</div>
            <Select
              mode="multiple"
              style={{ width: "100%" }}
              placeholder="选择点评类型"
              value={reviewTypes}
              onChange={setReviewTypes}
              options={REVIEW_TYPE_OPTIONS}
            />
          </div>

          <Button
            type="primary"
            size="large"
            block
            loading={loading}
            disabled={fileList.length === 0}
            onClick={handleSubmit}
          >
            开始批量点评 ({fileList.length} 个文件)
          </Button>
        </Space>
      </Card>

      {result && (
        <Card title={`批量结果 (${result.total} 个)`} style={{ maxWidth: 920 }}>
          <Table
            dataSource={result.items}
            columns={columns}
            rowKey="file_id"
            pagination={false}
            size="small"
          />
        </Card>
      )}
      </Main>
    </>
  );
}

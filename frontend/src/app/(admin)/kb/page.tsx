"use client";

import { useEffect, useMemo, useState } from "react";
import { Button, Card, Form, Input, Select, Space, Table, Tag, message } from "antd";
import type { ColumnsType } from "antd/es/table";
import { KbDocument, SkillItem, bindKbDocuments, listKbDocuments, listSkills, uploadKbDocuments } from "@/lib/api";

type UploadValues = {
  doc_type: "guideline" | "paper" | "consensus";
  version_label?: string;
  effective_date?: string;
};

type BindValues = {
  skill_id: string;
  document_ids: string[];
  binding_scope: "global" | "specific_skill";
};

export default function KbPage(): JSX.Element {
  const [uploadForm] = Form.useForm<UploadValues>();
  const [bindForm] = Form.useForm<BindValues>();
  const [selectedFiles, setSelectedFiles] = useState<File[]>([]);
  const [documents, setDocuments] = useState<KbDocument[]>([]);
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [binding, setBinding] = useState(false);
  const [messageApi, contextHolder] = message.useMessage();

  useEffect(() => {
    void load();
  }, []);

  async function load(): Promise<void> {
    setLoading(true);
    try {
      const [docs, skillList] = await Promise.all([listKbDocuments(), listSkills()]);
      setDocuments(docs);
      setSkills(skillList);
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "加载 KB 数据失败");
    } finally {
      setLoading(false);
    }
  }

  async function onUpload(values: UploadValues): Promise<void> {
    if (!selectedFiles.length) {
      messageApi.warning("请先选择文档文件");
      return;
    }

    setUploading(true);
    try {
      const result = await uploadKbDocuments({
        files: selectedFiles,
        doc_type: values.doc_type,
        version_label: values.version_label?.trim() || undefined,
        effective_date: values.effective_date || undefined
      });
      messageApi.success(`上传成功，新增 ${result.doc_ids.length} 份文档`);
      setSelectedFiles([]);
      uploadForm.resetFields();
      await load();
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "上传失败");
    } finally {
      setUploading(false);
    }
  }

  async function onBind(values: BindValues): Promise<void> {
    if (!values.document_ids?.length) {
      messageApi.warning("请至少选择一个文档");
      return;
    }

    setBinding(true);
    try {
      const result = await bindKbDocuments(values.skill_id, {
        document_ids: values.document_ids,
        binding_scope: values.binding_scope
      });
      messageApi.success(`绑定完成，共 ${result.bound_count} 条`);
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "绑定失败");
    } finally {
      setBinding(false);
    }
  }

  const documentColumns: ColumnsType<KbDocument> = useMemo(
    () => [
      { title: "文档ID", dataIndex: "doc_id", key: "doc_id", width: 280 },
      { title: "文档标题", dataIndex: "doc_title", key: "doc_title", width: 220 },
      { title: "类型", dataIndex: "doc_type", key: "doc_type", width: 120 },
      { title: "版本", dataIndex: "version_label", key: "version_label", width: 120 },
      { title: "生效日期", dataIndex: "effective_date", key: "effective_date", width: 140 },
      {
        title: "状态",
        key: "status",
        width: 260,
        render: (_, record) => (
          <Space size={4} wrap>
            <Tag>{record.upload_status}</Tag>
            <Tag>{record.parse_status}</Tag>
            <Tag>{record.index_status}</Tag>
          </Space>
        )
      },
      { title: "总页数", dataIndex: "total_pages", key: "total_pages", width: 90 },
      { title: "OCR页数", dataIndex: "ocr_pages", key: "ocr_pages", width: 90 },
      { title: "失败页", dataIndex: "parse_failed_pages", key: "parse_failed_pages", width: 90 },
      { title: "质量分", dataIndex: "quality_score", key: "quality_score", width: 90 }
    ],
    []
  );

  return (
    <main style={{ padding: 24 }}>
      {contextHolder}
      <Space direction="vertical" size={16} style={{ width: "100%" }}>
        <Card title="文档上传">
          <Form<UploadValues>
            form={uploadForm}
            layout="vertical"
            onFinish={onUpload}
            initialValues={{ doc_type: "guideline" }}
          >
            <Space wrap align="start">
              <Form.Item label="文档类型" name="doc_type" rules={[{ required: true, message: "必填" }]}>
                <Select
                  style={{ width: 180 }}
                  options={[
                    { label: "指南 guideline", value: "guideline" },
                    { label: "文献 paper", value: "paper" },
                    { label: "共识 consensus", value: "consensus" }
                  ]}
                />
              </Form.Item>
              <Form.Item label="版本号" name="version_label">
                <Input style={{ width: 180 }} placeholder="可选" />
              </Form.Item>
              <Form.Item label="生效日期" name="effective_date">
                <Input style={{ width: 180 }} type="date" />
              </Form.Item>
              <Form.Item label="上传文件" required>
                <input
                  type="file"
                  multiple
                  onChange={(event) => {
                    const files = event.target.files ? Array.from(event.target.files) : [];
                    setSelectedFiles(files);
                  }}
                />
              </Form.Item>
              <Form.Item label=" ">
                <Button type="primary" htmlType="submit" loading={uploading}>
                  上传文档
                </Button>
              </Form.Item>
            </Space>
          </Form>
        </Card>

        <Card title="Skill 绑定文档">
          <Form<BindValues>
            form={bindForm}
            layout="inline"
            onFinish={onBind}
            initialValues={{ binding_scope: "specific_skill" }}
          >
            <Form.Item label="Skill" name="skill_id" rules={[{ required: true, message: "必选" }]}>
              <Select
                style={{ width: 320 }}
                showSearch
                options={skills.map((item) => ({
                  label: `${item.skill_name} (${item.skill_code})`,
                  value: item.skill_id
                }))}
              />
            </Form.Item>
            <Form.Item label="文档" name="document_ids" rules={[{ required: true, message: "必选" }]}>
              <Select
                mode="multiple"
                style={{ width: 500 }}
                options={documents.map((item) => ({
                  label: `${item.doc_title} (${item.doc_id.slice(0, 8)})`,
                  value: item.doc_id
                }))}
              />
            </Form.Item>
            <Form.Item label="范围" name="binding_scope" rules={[{ required: true, message: "必选" }]}>
              <Select
                style={{ width: 180 }}
                options={[
                  { label: "specific_skill", value: "specific_skill" },
                  { label: "global", value: "global" }
                ]}
              />
            </Form.Item>
            <Form.Item>
              <Button type="primary" htmlType="submit" loading={binding}>
                绑定
              </Button>
            </Form.Item>
          </Form>
        </Card>

        <Card title="知识库文档列表">
          <Table<KbDocument>
            rowKey="doc_id"
            loading={loading}
            dataSource={documents}
            columns={documentColumns}
            scroll={{ x: 1600 }}
            pagination={{ pageSize: 10 }}
          />
        </Card>
      </Space>
    </main>
  );
}

"use client";

import { useEffect, useMemo, useState } from "react";
import { Alert, Button, Card, Col, Form, Input, Row, Select, Space, Table, Tag, Tooltip, message } from "antd";
import type { ColumnsType } from "antd/es/table";
import {
  KbDocument,
  SkillItem,
  bindKbDocuments,
  listKbDocuments,
  listSkills,
  reindexKbDocument,
  reparseKbDocument,
  uploadKbDocuments
} from "@/lib/api";
import { Header } from '@/components/layout/header';
import { Main } from '@/components/layout/main';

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

const ADMIN_TOKEN_KEY = "admin_token";
function getAdminToken(): string {
  return (typeof window !== "undefined" && localStorage.getItem(ADMIN_TOKEN_KEY)) || "";
}

export default function KbPage(): JSX.Element {
  const [uploadForm] = Form.useForm<UploadValues>();
  const [bindForm] = Form.useForm<BindValues>();
  const [selectedFiles, setSelectedFiles] = useState<File[]>([]);
  const [documents, setDocuments] = useState<KbDocument[]>([]);
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [loadingDocs, setLoadingDocs] = useState(false);
  const [loadingSkills, setLoadingSkills] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [binding, setBinding] = useState(false);
  const [docActionLoading, setDocActionLoading] = useState<Record<string, string>>({});
  const [messageApi, contextHolder] = message.useMessage();

  useEffect(() => {
    void loadAll();
  }, []);

  function sleep(ms: number): Promise<void> {
    return new Promise((resolve) => {
      setTimeout(resolve, ms);
    });
  }

  async function loadSkillsOnly(): Promise<void> {
    setLoadingSkills(true);
    try {
      const skillList = await listSkills();
      setSkills(skillList);
    } catch (error) {
      messageApi.error(error instanceof Error ? `加载 Skill 失败: ${error.message}` : "加载 Skill 失败");
    } finally {
      setLoadingSkills(false);
    }
  }

  async function loadDocumentsOnly(): Promise<void> {
    setLoadingDocs(true);
    const attempts = 3;
    let lastError: unknown = null;

    for (let i = 1; i <= attempts; i += 1) {
      try {
        const docs = await listKbDocuments();
        setDocuments(docs);
        setLoadingDocs(false);
        return;
      } catch (error) {
        lastError = error;
        if (i < attempts) {
          await sleep(350 * i);
        }
      }
    }

    messageApi.error(lastError instanceof Error ? `加载文档失败: ${lastError.message}` : "加载文档失败");
    setLoadingDocs(false);
  }

  async function loadAll(): Promise<void> {
    await Promise.allSettled([loadDocumentsOnly(), loadSkillsOnly()]);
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
      await loadDocumentsOnly();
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
      }, getAdminToken());
      messageApi.success(`绑定完成，共 ${result.bound_count} 条`);
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "绑定失败");
    } finally {
      setBinding(false);
    }
  }

  async function onDocumentAction(docId: string, action: "reparse" | "reindex"): Promise<void> {
    setDocActionLoading((prev) => ({ ...prev, [docId]: action }));
    try {
      if (action === "reparse") {
        const result = await reparseKbDocument(docId);
        messageApi.success(`重解析完成：${result.doc_title}（chunk ${result.chunk_count}）`);
      } else {
        const result = await reindexKbDocument(docId);
        messageApi.success(`重索引完成：${result.doc_title}（chunk ${result.chunk_count}）`);
      }
      await loadDocumentsOnly();
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "文档处理失败");
    } finally {
      setDocActionLoading((prev) => {
        const next = { ...prev };
        delete next[docId];
        return next;
      });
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
      {
        title: "已绑定 Skill",
        dataIndex: "bound_skills",
        key: "bound_skills",
        width: 320,
        render: (boundSkills: KbDocument["bound_skills"]) => {
          if (!boundSkills?.length) {
            return <Tag>未绑定</Tag>;
          }
          return (
            <Space size={4} wrap>
              {boundSkills.map((skill) => (
                <Tooltip key={`${skill.skill_id}-${skill.skill_code}`} title={skill.skill_id}>
                  <Tag color="blue">{skill.skill_name}</Tag>
                </Tooltip>
              ))}
            </Space>
          );
        }
      },
      { title: "总页数", dataIndex: "total_pages", key: "total_pages", width: 90 },
      { title: "OCR页数", dataIndex: "ocr_pages", key: "ocr_pages", width: 90 },
      { title: "失败页", dataIndex: "parse_failed_pages", key: "parse_failed_pages", width: 90 },
      { title: "质量分", dataIndex: "quality_score", key: "quality_score", width: 90 },
      {
        title: "操作",
        key: "actions",
        width: 220,
        render: (_, record) => (
          <Space>
            <Button
              size="small"
              loading={docActionLoading[record.doc_id] === "reparse"}
              onClick={() => void onDocumentAction(record.doc_id, "reparse")}
            >
              重解析
            </Button>
            <Button
              size="small"
              loading={docActionLoading[record.doc_id] === "reindex"}
              onClick={() => void onDocumentAction(record.doc_id, "reindex")}
            >
              重索引
            </Button>
          </Space>
        )
      }
    ],
    [docActionLoading]
  );

  return (
    <>
      <Header breadcrumbs={[{ label: '管理', href: '/skills' }, { label: '知识库' }]} />
      <Main>
        {contextHolder}
        <Space direction="vertical" size={16} style={{ width: "100%" }}>
          <Card title="文档上传">
          <Form<UploadValues>
            form={uploadForm}
            layout="vertical"
            onFinish={onUpload}
            initialValues={{ doc_type: "guideline" }}
          >
            <Row gutter={[16, 8]}>
              <Col xs={24} sm={12} md={8}>
                <Form.Item label="文档类型" name="doc_type" rules={[{ required: true, message: "必填" }]}>
                  <Select
                    style={{ width: "100%" }}
                    options={[
                      { label: "指南 guideline", value: "guideline" },
                      { label: "文献 paper", value: "paper" },
                      { label: "共识 consensus", value: "consensus" }
                    ]}
                  />
                </Form.Item>
              </Col>
              <Col xs={24} sm={12} md={8}>
                <Form.Item label="版本号" name="version_label">
                  <Input placeholder="可选" />
                </Form.Item>
              </Col>
              <Col xs={24} sm={12} md={8}>
                <Form.Item label="生效日期" name="effective_date">
                  <Input type="date" />
                </Form.Item>
              </Col>
              <Col xs={24} md={16}>
                <Form.Item label="上传文件" required>
                  <input
                    type="file"
                    accept=".pdf,.doc,.docx,.txt,.md,.rtf"
                    multiple
                    onChange={(event) => {
                      const files = event.target.files ? Array.from(event.target.files) : [];
                      setSelectedFiles(files);
                    }}
                  />
                </Form.Item>
              </Col>
              <Col xs={24} md={8}>
                <Form.Item label=" ">
                  <Button type="primary" htmlType="submit" loading={uploading} style={{ width: "100%" }}>
                    上传文档
                  </Button>
                </Form.Item>
              </Col>
            </Row>
          </Form>
        </Card>

        <Card
          title="Skill 绑定文档"
          extra={
            <Button onClick={() => void loadSkillsOnly()} loading={loadingSkills}>
              刷新 Skill 列表
            </Button>
          }
        >
          <Form<BindValues>
            form={bindForm}
            layout="vertical"
            onFinish={onBind}
            initialValues={{ binding_scope: "specific_skill" }}
          >
            <Row gutter={[16, 8]}>
              <Col xs={24} md={10}>
                <Form.Item label="Skill" name="skill_id" rules={[{ required: true, message: "必选" }]}>
                  <Select
                    showSearch
                    loading={loadingSkills}
                    optionFilterProp="label"
                    placeholder={skills.length ? "选择 Skill" : "暂无 Skill，可点右上角刷新"}
                    options={skills.map((item) => ({
                      label: `${item.skill_name} (${item.skill_code})`,
                      value: item.skill_id
                    }))}
                  />
                </Form.Item>
              </Col>
              <Col xs={24} md={14}>
                <Form.Item label="文档" name="document_ids" rules={[{ required: true, message: "必选" }]}>
                  <Select
                    mode="multiple"
                    maxTagCount="responsive"
                    placeholder="选择要绑定的文档"
                    options={documents.map((item) => ({
                      label: `${item.doc_title} (${item.doc_id.slice(0, 8)})`,
                      value: item.doc_id
                    }))}
                  />
                </Form.Item>
              </Col>
              <Col xs={24} md={8}>
                <Form.Item label="范围" name="binding_scope" rules={[{ required: true, message: "必选" }]}>
                  <Select
                    options={[
                      { label: "specific_skill", value: "specific_skill" },
                      { label: "global", value: "global" }
                    ]}
                  />
                </Form.Item>
              </Col>
              <Col xs={24} md={8}>
                <Form.Item label=" ">
                  <Button type="primary" htmlType="submit" loading={binding} style={{ width: "100%" }}>
                    绑定
                  </Button>
                </Form.Item>
              </Col>
            </Row>
          </Form>
        </Card>

        <Card
          title={`知识库文档列表（${documents.length}）`}
          extra={
            <Button onClick={() => void loadDocumentsOnly()} loading={loadingDocs}>
              刷新文档
            </Button>
          }
        >
          <Alert
            showIcon
            type="info"
            style={{ marginBottom: 12 }}
            message="页总数/OCR页数在 Phase 1 为近似统计（基于文档结构推断），并非完整 Docling+OCR 精确结果。"
          />
          <Table<KbDocument>
            rowKey="doc_id"
            loading={loadingDocs}
            dataSource={documents}
            columns={documentColumns}
            scroll={{ x: 1600 }}
            pagination={{ pageSize: 10 }}
            locale={{ emptyText: "暂无文档，点击“刷新文档”重试" }}
          />
        </Card>
        </Space>
      </Main>
    </>
  );
}

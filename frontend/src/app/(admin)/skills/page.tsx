"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Button, Card, Form, Input, Select, Space, Table, Tag, message } from "antd";
import type { ColumnsType } from "antd/es/table";
import {
  REVIEW_TYPE_OPTIONS,
  SkillItem,
  ReviewType,
  createSkill,
  importSkillFromMarkdown,
  importSkillFromUrl,
  importRepoShortcutFromUrl,
  listGitHubSources,
  listSkills,
  parseImportUrl,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import SkillRepoImportPanel from "./SkillRepoImportPanel";

type CreateSkillValues = {
  skill_name: string;
  skill_code: string;
  skill_category: string;
  applicable_review_type: ReviewType;
};

type ImportMarkdownValues = {
  skill_name?: string;
  skill_code?: string;
  skill_category?: string;
  applicable_review_type?: ReviewType;
  version_label?: string;
};

export default function SkillsPage(): JSX.Element {
  const [form] = Form.useForm<CreateSkillValues>();
  const [importForm] = Form.useForm<ImportMarkdownValues>();
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [creating, setCreating] = useState(false);
  const [importing, setImporting] = useState(false);
  const [importingUrl, setImportingUrl] = useState(false);
  const [mdFile, setMdFile] = useState<File | null>(null);
  const [fileInputKey, setFileInputKey] = useState(0);
  const [keyword, setKeyword] = useState("");
  const [filters, setFilters] = useState<{ category?: string; status?: string; keyword?: string }>({});
  const [repoDrawerOpen, setRepoDrawerOpen] = useState(false);
  const [messageApi, contextHolder] = message.useMessage();

  useEffect(() => {
    void load();
  }, [filters]);

  async function load(): Promise<void> {
    setLoading(true);
    try {
      const result = await listSkills(filters);
      setSkills(result);
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "加载 skills 失败");
    } finally {
      setLoading(false);
    }
  }

  async function onCreate(values: CreateSkillValues): Promise<void> {
    setCreating(true);
    try {
      const result = await createSkill(values);
      messageApi.success(`Skill 已创建：${result.skill_id}`);
      form.resetFields();
      await load();
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "创建 skill 失败");
    } finally {
      setCreating(false);
    }
  }

  async function onImport(values: ImportMarkdownValues): Promise<void> {
    if (!mdFile) {
      messageApi.error("请先选择 Markdown 文件（.md）");
      return;
    }
    setImporting(true);
    try {
      const result = await importSkillFromMarkdown(mdFile, {
        skill_name: values.skill_name?.trim() || undefined,
        skill_code: values.skill_code?.trim() || undefined,
        skill_category: values.skill_category?.trim() || undefined,
        applicable_review_type: values.applicable_review_type || undefined,
        version_label: values.version_label?.trim() || undefined
      });
      messageApi.success(
        `已生成 Skill：${result.skill_name}（${result.skill_id}），版本：${result.version_id}，校验：${result.validation_result}，自动沙箱：${result.auto_sandbox_passed ? "通过" : "未通过"}`
      );
      setMdFile(null);
      importForm.resetFields();
      setFileInputKey((prev) => prev + 1);
      await load();
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "导入 Markdown 失败");
    } finally {
      setImporting(false);
    }
  }

  async function onImportUrl(values: { url: string }): Promise<void> {
    const url = values.url?.trim();
    if (!url) {
      messageApi.error("请输入 SKILL.md 的 URL");
      return;
    }
    setImportingUrl(true);
    try {
      // Try GitHub repo import first (supports bundles with scripts/)
      const adminToken = typeof window !== "undefined" ? localStorage.getItem("admin_token") ?? "" : "";
      if (adminToken) {
        const sources = await listGitHubSources(adminToken).catch(() => []);
        const parsed = parseImportUrl(url, sources);
        if (parsed) {
          const result = await importRepoShortcutFromUrl(url, adminToken, sources);
          const msg = result.post_commit_error
            ? `已导入但 bundle/runtime 尚未就绪：${result.post_commit_error}`
            : `已导入技能 ${result.source_path}（${result.runtime_mode}）`;
          messageApi.success(msg);
          await load();
          return;
        }
      }
      // Fallback to legacy single-file URL import
      const result = await importSkillFromUrl(url);
      messageApi.success(
        `已导入 Skill：${result.skill_name}（${result.skill_category}），校验：${result.validation_result}`
      );
      await load();
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "从 URL 导入失败");
    } finally {
      setImportingUrl(false);
    }
  }

  const columns: ColumnsType<SkillItem> = [
    { title: "Skill 名称", dataIndex: "skill_name", key: "skill_name", width: 220 },
    { title: "Skill Code", dataIndex: "skill_code", key: "skill_code", width: 220 },
    { title: "分类", dataIndex: "skill_category", key: "skill_category", width: 120 },
    { title: "当前版本", dataIndex: "current_version", key: "current_version", width: 120 },
    {
      title: "状态",
      dataIndex: "status",
      key: "status",
      width: 120,
      render: (value: string) => <Tag color={value === "published" ? "success" : "default"}>{value}</Tag>
    },
    { title: "更新时间", dataIndex: "updated_at", key: "updated_at", width: 240 },
    {
      title: "操作",
      key: "actions",
      width: 160,
      render: (_, record) => <Link href={`/skills/${record.skill_id}/edit`}>编辑</Link>
    }
  ];

  return (
    <>
      <Header breadcrumbs={[{ label: '管理' }, { label: 'Skill 管理' }]} />
      <Main>
      {contextHolder}
      <Space direction="vertical" size={16} style={{ width: "100%" }}>
        <Card title="新建 Skill">
          <Form<CreateSkillValues>
            form={form}
            layout="vertical"
            onFinish={onCreate}
            initialValues={{ skill_category: "drug", applicable_review_type: "ppi_medication_review" }}
          >
            <Space wrap align="start" style={{ width: "100%" }}>
              <Form.Item label="Skill 名称" name="skill_name" rules={[{ required: true, message: "必填" }]}>
                <Input style={{ width: 240 }} placeholder="如：PPI 点评规则" />
              </Form.Item>
              <Form.Item label="Skill Code" name="skill_code" rules={[{ required: true, message: "必填" }]}>
                <Input style={{ width: 240 }} placeholder="如：ppi_review_v2" />
              </Form.Item>
              <Form.Item label="分类" name="skill_category" rules={[{ required: true, message: "必填" }]}>
                <Input style={{ width: 180 }} placeholder="drug / disease" />
              </Form.Item>
              <Form.Item
                label="适用点评类型"
                name="applicable_review_type"
                rules={[{ required: true, message: "必填" }]}
              >
                <Select style={{ width: 220 }} options={REVIEW_TYPE_OPTIONS} />
              </Form.Item>
              <Form.Item label=" ">
                <Button type="primary" htmlType="submit" loading={creating}>
                  创建 Skill
                </Button>
              </Form.Item>
            </Space>
          </Form>
        </Card>

        <Card title="上传 Markdown 自动生成 Skill">
          <Form<ImportMarkdownValues> form={importForm} layout="vertical" onFinish={onImport}>
            <Space wrap align="start" style={{ width: "100%" }}>
              <Form.Item label="Markdown 文件" required>
                <input
                  key={fileInputKey}
                  type="file"
                  accept=".md"
                  onChange={(event) => {
                    const file = event.target.files?.[0] ?? null;
                    setMdFile(file);
                  }}
                />
                <div style={{ marginTop: 8 }}>
                  {mdFile ? <Tag color="blue">{mdFile.name}</Tag> : <Tag>未选择文件</Tag>}
                </div>
              </Form.Item>
              <Form.Item label="Skill 名称（可选覆盖）" name="skill_name">
                <Input style={{ width: 240 }} placeholder="默认用 MD 标题/文件名" />
              </Form.Item>
              <Form.Item label="Skill Code（可选覆盖）" name="skill_code">
                <Input style={{ width: 240 }} placeholder="默认自动生成唯一 code" />
              </Form.Item>
              <Form.Item label="分类（可选覆盖）" name="skill_category">
                <Input style={{ width: 180 }} placeholder="默认自动识别 drug/disease" />
              </Form.Item>
              <Form.Item label="适用点评类型（可选覆盖）" name="applicable_review_type">
                <Select allowClear style={{ width: 220 }} options={REVIEW_TYPE_OPTIONS} placeholder="默认自动识别" />
              </Form.Item>
              <Form.Item label="版本标签（可选）" name="version_label">
                <Input style={{ width: 220 }} placeholder="默认 md-import-时间戳" />
              </Form.Item>
              <Form.Item label=" ">
                <Button type="primary" htmlType="submit" loading={importing}>
                  解析并生成 Skill
                </Button>
              </Form.Item>
            </Space>
          </Form>
        </Card>

        <Card title="从 URL 导入 SKILL.md">
          <Form<{ url: string }> layout="inline" onFinish={onImportUrl}>
            <Form.Item
              name="url"
              rules={[{ required: true, message: "请输入 URL" }]}
              style={{ flex: 1, minWidth: 400 }}
            >
              <Input placeholder="https://clawhub.ai/owner/skill 或 GitHub raw URL" />
            </Form.Item>
            <Form.Item>
              <Button type="primary" htmlType="submit" loading={importingUrl}>
                导入
              </Button>
            </Form.Item>
          </Form>
          <div style={{ marginTop: 8, color: "#888", fontSize: 12 }}>
            支持 ClawHub（clawhub.ai/owner/skill）、GitHub、Gitee 等公开仓库的 SKILL.md 地址（需 HTTPS，仅限管理员）
          </div>
        </Card>

        <Card title="Skill 列表" extra={<Button onClick={() => setRepoDrawerOpen(true)}>从仓库导入</Button>}>
          <Space wrap style={{ marginBottom: 16 }}>
            <Select
              allowClear
              placeholder="状态"
              style={{ width: 160 }}
              options={[
                { label: "draft", value: "draft" },
                { label: "published", value: "published" }
              ]}
              onChange={(value) => setFilters((prev) => ({ ...prev, status: value ?? undefined }))}
            />
            <Input
              placeholder="关键词"
              style={{ width: 280 }}
              value={keyword}
              onChange={(event) => setKeyword(event.target.value)}
              onPressEnter={() => setFilters((prev) => ({ ...prev, keyword: keyword.trim() || undefined }))}
            />
            <Button onClick={() => setFilters((prev) => ({ ...prev, keyword: keyword.trim() || undefined }))}>查询</Button>
          </Space>

          <Table<SkillItem>
            rowKey="skill_id"
            loading={loading}
            dataSource={skills}
            columns={columns}
            scroll={{ x: 1200 }}
            pagination={{ pageSize: 10 }}
          />
        </Card>
      </Space>
      <SkillRepoImportPanel
        open={repoDrawerOpen}
        onClose={() => setRepoDrawerOpen(false)}
        onImportSuccess={() => void load()}
      />
      </Main>
    </>
  );
}

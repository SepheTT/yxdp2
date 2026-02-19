"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Button, Card, Form, Input, Select, Space, Table, Tag, message } from "antd";
import type { ColumnsType } from "antd/es/table";
import { REVIEW_TYPE_OPTIONS, SkillItem, createSkill, listSkills } from "@/lib/api";

type CreateSkillValues = {
  skill_name: string;
  skill_code: string;
  skill_category: string;
  applicable_review_type: "stroke_medication_review" | "pneumonia_medication_review" | "ppi_medication_review" | "antibiotic_medication_review";
};

export default function SkillsPage(): JSX.Element {
  const [form] = Form.useForm<CreateSkillValues>();
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [creating, setCreating] = useState(false);
  const [keyword, setKeyword] = useState("");
  const [filters, setFilters] = useState<{ category?: string; status?: string; keyword?: string }>({});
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
    <main style={{ padding: 24 }}>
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

        <Card title="Skill 列表">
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
    </main>
  );
}

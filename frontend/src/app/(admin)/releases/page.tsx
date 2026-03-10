"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Button, Card, Empty, Form, Input, Select, Space, Table, Tag, message } from "antd";
import type { ColumnsType } from "antd/es/table";
import {
  SkillItem,
  SkillVersion,
  listSkillVersions,
  listSkills,
  publishSkillVersion,
  rollbackSkillVersion
} from "@/lib/api";
import { Header } from '@/components/layout/header';
import { Main } from '@/components/layout/main';

type PublishValues = {
  skill_id: string;
  version_id: string;
  release_note?: string;
};

type RollbackValues = {
  skill_id: string;
  target_version: string;
  rollback_reason?: string;
};

export default function ReleasesPage(): JSX.Element {
  const [publishForm] = Form.useForm<PublishValues>();
  const [rollbackForm] = Form.useForm<RollbackValues>();
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [selectedSkillId, setSelectedSkillId] = useState<string>("");
  const [versions, setVersions] = useState<SkillVersion[]>([]);
  const [loading, setLoading] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [rollingBack, setRollingBack] = useState(false);
  const [messageApi, contextHolder] = message.useMessage();

  useEffect(() => {
    void loadSkills();
  }, []);

  async function loadSkills(): Promise<void> {
    setLoading(true);
    try {
      const skillList = await listSkills();
      setSkills(skillList);
      const firstSkillId = skillList[0]?.skill_id ?? "";
      if (firstSkillId) {
        setSelectedSkillId(firstSkillId);
        publishForm.setFieldsValue({ skill_id: firstSkillId });
        rollbackForm.setFieldsValue({ skill_id: firstSkillId });
        await loadVersions(firstSkillId);
      }
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "加载发布中心数据失败");
    } finally {
      setLoading(false);
    }
  }

  async function loadVersions(skillId: string): Promise<void> {
    try {
      const items = await listSkillVersions(skillId);
      setVersions(items);
      publishForm.setFieldsValue({ version_id: items[0]?.skill_version_id });
      rollbackForm.setFieldsValue({
        target_version: items.find((item) => item.is_published)?.version_label || items[0]?.version_label
      });
    } catch (error) {
      setVersions([]);
      messageApi.error(error instanceof Error ? error.message : "加载版本失败");
    }
  }

  async function onPublish(values: PublishValues): Promise<void> {
    setPublishing(true);
    try {
      await publishSkillVersion(values.skill_id, values.version_id, values.release_note?.trim());
      messageApi.success("发布成功");
      await loadVersions(values.skill_id);
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "发布失败");
    } finally {
      setPublishing(false);
    }
  }

  async function onRollback(values: RollbackValues): Promise<void> {
    setRollingBack(true);
    try {
      await rollbackSkillVersion(values.skill_id, values.target_version, values.rollback_reason?.trim());
      messageApi.success(`已回滚到 ${values.target_version}`);
      await loadVersions(values.skill_id);
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "回滚失败");
    } finally {
      setRollingBack(false);
    }
  }

  const versionColumns: ColumnsType<SkillVersion> = [
    { title: "Version ID", dataIndex: "skill_version_id", key: "skill_version_id", width: 300 },
    { title: "版本", dataIndex: "version_label", key: "version_label", width: 120 },
    {
      title: "校验结果",
      dataIndex: "validation_result",
      key: "validation_result",
      width: 140,
      render: (value: string | null) => <Tag color={value === "pass" ? "success" : value === "error" ? "error" : "gold"}>{value || "-"}</Tag>
    },
    {
      title: "发布状态",
      dataIndex: "is_published",
      key: "is_published",
      width: 120,
      render: (value: boolean) => (value ? <Tag color="success">published</Tag> : <Tag>draft</Tag>)
    },
    { title: "发布说明", dataIndex: "release_note", key: "release_note" },
    { title: "创建时间", dataIndex: "created_at", key: "created_at", width: 220 },
    {
      title: "操作",
      key: "actions",
      width: 140,
      render: (_, record) => <Link href={`/skills/${record.skill_id}/edit`}>进入编辑器</Link>
    }
  ];

  return (
    <>
      <Header breadcrumbs={[{ label: '管理', href: '/skills' }, { label: '发布中心' }]} />
      <Main>
        {contextHolder}
        <Space direction="vertical" size={16} style={{ width: "100%" }}>
          <Card title="发布中心">
          <Space wrap style={{ marginBottom: 16 }}>
            <Select
              style={{ width: 380 }}
              value={selectedSkillId || undefined}
              placeholder="选择 Skill"
              options={skills.map((item) => ({
                label: `${item.skill_name} (${item.skill_code})`,
                value: item.skill_id
              }))}
              onChange={(value) => {
                setSelectedSkillId(value);
                publishForm.setFieldsValue({ skill_id: value });
                rollbackForm.setFieldsValue({ skill_id: value });
                void loadVersions(value);
              }}
            />
          </Space>

          {versions.length ? (
            <Table<SkillVersion>
              rowKey="skill_version_id"
              loading={loading}
              dataSource={versions}
              columns={versionColumns}
              pagination={false}
              scroll={{ x: 1400 }}
            />
          ) : (
            <Empty description="当前 Skill 暂无版本" />
          )}
        </Card>

        <Card title="发布版本">
          <Form<PublishValues> form={publishForm} layout="inline" onFinish={onPublish}>
            <Form.Item label="Skill" name="skill_id" rules={[{ required: true, message: "必选" }]}>
              <Select
                style={{ width: 320 }}
                options={skills.map((item) => ({
                  label: `${item.skill_name} (${item.skill_code})`,
                  value: item.skill_id
                }))}
                onChange={(value) => {
                  setSelectedSkillId(value);
                  rollbackForm.setFieldsValue({ skill_id: value });
                  void loadVersions(value);
                }}
              />
            </Form.Item>
            <Form.Item label="版本" name="version_id" rules={[{ required: true, message: "必选" }]}>
              <Select
                style={{ width: 420 }}
                options={versions.map((item) => ({
                  label: `${item.version_label} (${item.skill_version_id.slice(0, 8)})`,
                  value: item.skill_version_id
                }))}
              />
            </Form.Item>
            <Form.Item label="发布说明" name="release_note">
              <Input style={{ width: 280 }} placeholder="可选" />
            </Form.Item>
            <Form.Item>
              <Button type="primary" htmlType="submit" loading={publishing}>
                发布
              </Button>
            </Form.Item>
          </Form>
        </Card>

        <Card title="回滚版本">
          <Form<RollbackValues> form={rollbackForm} layout="inline" onFinish={onRollback}>
            <Form.Item label="Skill" name="skill_id" rules={[{ required: true, message: "必选" }]}>
              <Select
                style={{ width: 320 }}
                options={skills.map((item) => ({
                  label: `${item.skill_name} (${item.skill_code})`,
                  value: item.skill_id
                }))}
                onChange={(value) => {
                  setSelectedSkillId(value);
                  publishForm.setFieldsValue({ skill_id: value });
                  void loadVersions(value);
                }}
              />
            </Form.Item>
            <Form.Item label="目标版本" name="target_version" rules={[{ required: true, message: "必选" }]}>
              <Select
                style={{ width: 220 }}
                options={versions.map((item) => ({
                  label: item.version_label,
                  value: item.version_label
                }))}
              />
            </Form.Item>
            <Form.Item label="回滚原因" name="rollback_reason">
              <Input style={{ width: 360 }} placeholder="可选" />
            </Form.Item>
            <Form.Item>
              <Button danger htmlType="submit" loading={rollingBack}>
                回滚
              </Button>
            </Form.Item>
          </Form>
        </Card>
        </Space>
      </Main>
    </>
  );
}

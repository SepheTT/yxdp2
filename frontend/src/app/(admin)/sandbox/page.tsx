"use client";

import { useEffect, useState } from "react";
import {
  Alert,
  Button,
  Card,
  Empty,
  Form,
  Input,
  Select,
  Space,
  Table,
  Tag,
  Typography,
  message
} from "antd";
import {
  SandboxRunResult,
  SkillItem,
  SkillVersion,
  createSandboxRun,
  listSkillVersions,
  listSkills,
  uploadFiles
} from "@/lib/api";
import { Header } from '@/components/layout/header';
import { Main } from '@/components/layout/main';

type SandboxValues = {
  skill_id: string;
  skill_version_id: string;
  kb_snapshot_id?: string;
  run_mode: "quick" | "full";
};

export default function SandboxPage(): JSX.Element {
  const [form] = Form.useForm<SandboxValues>();
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [versions, setVersions] = useState<SkillVersion[]>([]);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [result, setResult] = useState<SandboxRunResult | null>(null);
  const [loadingSkills, setLoadingSkills] = useState(false);
  const [running, setRunning] = useState(false);
  const [messageApi, contextHolder] = message.useMessage();

  useEffect(() => {
    void loadSkills();
  }, []);

  async function loadSkills(): Promise<void> {
    setLoadingSkills(true);
    try {
      const list = await listSkills();
      setSkills(list);
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "加载技能失败");
    } finally {
      setLoadingSkills(false);
    }
  }

  async function onSkillChange(nextSkillId: string): Promise<void> {
    try {
      const data = await listSkillVersions(nextSkillId);
      setVersions(data);
      form.setFieldsValue({ skill_version_id: data[0]?.skill_version_id });
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "加载版本失败");
      setVersions([]);
    }
  }

  async function onRun(values: SandboxValues): Promise<void> {
    if (!selectedFile) {
      messageApi.warning("请先上传测试病历文件");
      return;
    }

    setRunning(true);
    try {
      const [fileId] = await uploadFiles([selectedFile]);
      const sandboxResult = await createSandboxRun({
        skill_version_id: values.skill_version_id,
        test_file_id: fileId,
        kb_snapshot_id: values.kb_snapshot_id?.trim() || undefined,
        run_mode: values.run_mode
      });
      setResult(sandboxResult);
      messageApi.success("沙箱试跑完成");
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "沙箱运行失败");
    } finally {
      setRunning(false);
    }
  }

  return (
    <>
      <Header breadcrumbs={[{ label: '管理', href: '/skills' }, { label: '沙箱测试' }]} />
      <Main>
        {contextHolder}
        <Space direction="vertical" size={16} style={{ width: "100%" }}>
        <Card title="沙箱试跑">
          <Alert
            type="info"
            showIcon
            style={{ marginBottom: 16 }}
            message="发布前建议先完成沙箱试跑。发布门禁要求最新沙箱运行通过。"
          />

          <Form<SandboxValues>
            form={form}
            layout="vertical"
            onFinish={onRun}
            initialValues={{ run_mode: "quick" }}
          >
            <Space wrap align="start">
              <Form.Item label="Skill" name="skill_id" rules={[{ required: true, message: "必选" }]}>
                <Select
                  showSearch
                  loading={loadingSkills}
                  style={{ width: 320 }}
                  options={skills.map((item) => ({
                    label: `${item.skill_name} (${item.skill_code})`,
                    value: item.skill_id
                  }))}
                  onChange={(value) => void onSkillChange(value)}
                />
              </Form.Item>
              <Form.Item label="Skill Version" name="skill_version_id" rules={[{ required: true, message: "必选" }]}>
                <Select
                  style={{ width: 420 }}
                  options={versions.map((item) => ({
                    label: `${item.version_label} (${item.skill_version_id.slice(0, 8)})`,
                    value: item.skill_version_id
                  }))}
                />
              </Form.Item>
              <Form.Item label="运行模式" name="run_mode" rules={[{ required: true, message: "必选" }]}>
                <Select
                  style={{ width: 140 }}
                  options={[
                    { label: "quick", value: "quick" },
                    { label: "full", value: "full" }
                  ]}
                />
              </Form.Item>
              <Form.Item label="KB Snapshot ID" name="kb_snapshot_id">
                <Input style={{ width: 220 }} placeholder="可选" />
              </Form.Item>
            </Space>

            <Form.Item label="测试病历文件（支持 PDF/Word/文本）" required>
              <input
                type="file"
                accept=".pdf,.doc,.docx,.txt,.md,.rtf"
                onChange={(event) => {
                  const file = event.target.files?.[0] ?? null;
                  setSelectedFile(file);
                }}
              />
              <div style={{ marginTop: 8 }}>
                {selectedFile ? <Tag color="blue">{selectedFile.name}</Tag> : <Typography.Text type="secondary">未选择文件</Typography.Text>}
              </div>
            </Form.Item>

            <Button type="primary" htmlType="submit" loading={running}>
              运行沙箱
            </Button>
          </Form>
        </Card>

        <Card title="沙箱输出">
          {!result ? (
            <Empty description="尚未运行" />
          ) : (
            <Space direction="vertical" size={16} style={{ width: "100%" }}>
              <div>
                <Typography.Text strong>Hard Blockers</Typography.Text>
                <div style={{ marginTop: 8 }}>
                  {result.hard_blockers.length ? (
                    result.hard_blockers.map((item) => (
                      <Tag color="error" key={item}>
                        {item}
                      </Tag>
                    ))
                  ) : (
                    <Tag color="success">none</Tag>
                  )}
                </div>
              </div>
              <div>
                <Typography.Text strong>Warnings</Typography.Text>
                <div style={{ marginTop: 8 }}>
                  {result.warnings.length ? (
                    result.warnings.map((item) => (
                      <Tag color="gold" key={item}>
                        {item}
                      </Tag>
                    ))
                  ) : (
                    <Tag color="default">none</Tag>
                  )}
                </div>
              </div>

              <Table
                size="small"
                rowKey={(_, index) => `rule-${index}`}
                pagination={false}
                dataSource={result.matched_rules}
                columns={[
                  {
                    title: "Matched Rules (JSON)",
                    key: "rule",
                    render: (_, record) => (
                      <pre style={{ margin: 0, whiteSpace: "pre-wrap", wordBreak: "break-word" }}>
                        {JSON.stringify(record, null, 2)}
                      </pre>
                    )
                  }
                ]}
                locale={{ emptyText: "无规则命中" }}
              />
            </Space>
          )}
        </Card>
      </Space>
      </Main>
    </>
  );
}

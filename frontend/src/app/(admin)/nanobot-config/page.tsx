"use client";

import { useEffect, useState } from "react";
import {
  Alert,
  Button,
  Card,
  Input,
  Space,
  Table,
  Tag,
  Typography,
  message,
} from "antd";
import type { ColumnsType } from "antd/es/table";
import {
  NanobotConfig,
  NanobotStatus,
  getNanobotConfig,
  getNanobotStatus,
  updateNanobotEnv,
  updateNanobotAgent,
  reloadNanobotConfig,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";

const { Text } = Typography;
const { TextArea } = Input;

export default function NanobotConfigPage(): JSX.Element {
  const [status, setStatus] = useState<NanobotStatus | null>(null);
  const [config, setConfig] = useState<NanobotConfig | null>(null);
  const [agentMd, setAgentMd] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [editingEnv, setEditingEnv] = useState<Record<string, string>>({});
  const [messageApi, contextHolder] = message.useMessage();

  const adminToken =
    typeof window !== "undefined"
      ? localStorage.getItem("admin_token") || ""
      : "";

  useEffect(() => {
    void loadAll();
  }, []);

  async function loadAll() {
    setLoading(true);
    setError(null);
    try {
      const [s, c] = await Promise.all([
        getNanobotStatus(adminToken),
        getNanobotConfig(adminToken),
      ]);
      setStatus(s);
      setConfig(c);
      setAgentMd(c.agent_md);
    } catch (e: unknown) {
      const msg = e instanceof Error ? e.message : "unknown error";
      setError(`IM 助手功能不可用：${msg}。如需排查请查看后端日志。`);
    } finally {
      setLoading(false);
    }
  }

  async function handleReload() {
    try {
      await reloadNanobotConfig(adminToken);
      messageApi.success("配置已应用，容器重启中...");
      setTimeout(() => void loadAll(), 3000);
    } catch (e: unknown) {
      const msg = e instanceof Error ? e.message : "unknown error";
      messageApi.error(`重启失败：${msg}`);
    }
  }

  async function handleSaveEnv(key: string) {
    const value = editingEnv[key];
    if (value === undefined) return;
    try {
      await updateNanobotEnv(adminToken, key, value);
      messageApi.success(`${key} 已更新`);
      setEditingEnv((prev) => {
        const next = { ...prev };
        delete next[key];
        return next;
      });
      void loadAll();
    } catch (e: unknown) {
      const msg = e instanceof Error ? e.message : "unknown error";
      messageApi.error(`更新失败：${msg}`);
    }
  }

  async function handleSaveAgent() {
    try {
      await updateNanobotAgent(adminToken, agentMd);
      messageApi.success("Agent 配置已保存");
    } catch (e: unknown) {
      const msg = e instanceof Error ? e.message : "unknown error";
      messageApi.error(`保存失败：${msg}`);
    }
  }

  if (error) {
    return (
      <>
        <Header breadcrumbs={[{ label: '管理', href: '/skills' }, { label: 'IM 助手配置' }]} />
        <Main>
        {contextHolder}
        <Alert type="warning" message={error} showIcon />
        </Main>
      </>
    );
  }

  const envData = config
    ? Object.entries(config.env_vars).map(([key, value]) => ({ key, value }))
    : [];

  const envColumns: ColumnsType<{ key: string; value: string }> = [
    {
      title: "变量名",
      dataIndex: "key",
      width: 260,
    },
    {
      title: "值",
      dataIndex: "value",
      render: (val: string, record: { key: string }) => {
        if (val === "***") return <Text type="secondary">***</Text>;
        const editing = editingEnv[record.key];
        if (editing !== undefined) {
          return (
            <Space>
              <Input
                size="small"
                value={editing}
                onChange={(e) =>
                  setEditingEnv((prev) => ({
                    ...prev,
                    [record.key]: e.target.value,
                  }))
                }
                style={{ width: 300 }}
              />
              <Button
                size="small"
                type="primary"
                onClick={() => void handleSaveEnv(record.key)}
              >
                保存
              </Button>
              <Button
                size="small"
                onClick={() =>
                  setEditingEnv((prev) => {
                    const next = { ...prev };
                    delete next[record.key];
                    return next;
                  })
                }
              >
                取消
              </Button>
            </Space>
          );
        }
        return (
          <Space>
            <Text>{val}</Text>
            <Button
              size="small"
              onClick={() =>
                setEditingEnv((prev) => ({ ...prev, [record.key]: val }))
              }
            >
              编辑
            </Button>
          </Space>
        );
      },
    },
  ];

  return (
    <>
      <Header breadcrumbs={[{ label: '管理', href: '/skills' }, { label: 'IM 助手配置' }]} />
      <Main>
      {contextHolder}

      <Space direction="vertical" size="large" style={{ width: "100%" }}>
        {/* Card 1: Container Status */}
        <Card
          title="容器状态"
          loading={loading}
          extra={
            <Button type="primary" onClick={() => void handleReload()}>
              应用并重启
            </Button>
          }
        >
          {status && (
            <Space size="large">
              <Text>
                容器：<Text strong>{status.container_name}</Text>
              </Text>
              <Tag color={status.running ? "green" : "red"}>
                {status.running ? "运行中" : "已停止"}
              </Tag>
              {status.started_at && (
                <Text type="secondary">
                  启动时间：{status.started_at}
                </Text>
              )}
            </Space>
          )}
        </Card>

        {/* Card 2: Environment Variables */}
        <Card title="环境变量" loading={loading}>
          <Table
            columns={envColumns}
            dataSource={envData}
            rowKey="key"
            pagination={false}
            size="small"
          />
        </Card>

        {/* Card 3: Agent Config */}
        <Card
          title="Agent 配置 (agents/main.md)"
          loading={loading}
          extra={
            <Button type="primary" onClick={() => void handleSaveAgent()}>
              保存
            </Button>
          }
        >
          <TextArea
            rows={16}
            value={agentMd}
            onChange={(e) => setAgentMd(e.target.value)}
            style={{ fontFamily: "monospace" }}
          />
        </Card>

        {/* Card 4: MCP Servers (read-only) */}
        {config?.mcp_servers_yaml && (
          <Card title="MCP 服务配置 (只读)">
            <pre style={{ margin: 0, whiteSpace: "pre-wrap" }}>
              {config.mcp_servers_yaml}
            </pre>
          </Card>
        )}
      </Space>
      </Main>
    </>
  );
}

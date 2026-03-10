"use client";

import { useEffect, useState } from "react";
import { Button, Card, Input, Select, Space, Table, Tag, Typography, message } from "antd";
import type { ColumnsType } from "antd/es/table";
import { AuditItem, RunStatus, SkillItem, listAudits, listSkills } from "@/lib/api";
import { Header } from '@/components/layout/header';
import { Main } from '@/components/layout/main';

const STATUS_COLOR: Record<string, string> = {
  queued: "default",
  running: "processing",
  success: "success",
  failed: "error",
  blocked: "warning"
};

export default function AuditsPage(): JSX.Element {
  const [items, setItems] = useState<AuditItem[]>([]);
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [status, setStatus] = useState<RunStatus | "">("");
  const [skillId, setSkillId] = useState<string>("");
  const [dateFrom, setDateFrom] = useState<string>("");
  const [dateTo, setDateTo] = useState<string>("");
  const [messageApi, contextHolder] = message.useMessage();

  useEffect(() => {
    void Promise.all([loadSkills(), loadAudits()]);
  }, []);

  async function loadSkills(): Promise<void> {
    try {
      const result = await listSkills();
      setSkills(result);
    } catch (error) {
      messageApi.error(error instanceof Error ? `加载 Skill 失败: ${error.message}` : "加载 Skill 失败");
    }
  }

  async function loadAudits(): Promise<void> {
    setLoading(true);
    try {
      const result = await listAudits({
        status,
        skill_id: skillId || undefined,
        date_from: dateFrom || undefined,
        date_to: dateTo || undefined
      });
      setItems(result);
    } catch (error) {
      messageApi.error(error instanceof Error ? `加载审计失败: ${error.message}` : "加载审计失败");
    } finally {
      setLoading(false);
    }
  }

  const columns: ColumnsType<AuditItem> = [
    { title: "Run ID", dataIndex: "run_id", key: "run_id", width: 280 },
    { title: "Case ID", dataIndex: "case_id", key: "case_id", width: 280 },
    {
      title: "状态",
      dataIndex: "status",
      key: "status",
      width: 120,
      render: (value: string) => <Tag color={STATUS_COLOR[value] ?? "default"}>{value}</Tag>
    },
    { title: "模型", dataIndex: "model_name", key: "model_name", width: 170 },
    {
      title: "Skill Version",
      dataIndex: "skill_version",
      key: "skill_version",
      width: 260,
      render: (value: string[]) => (Array.isArray(value) ? value.join(", ") : "-")
    },
    { title: "KB 快照", dataIndex: "kb_snapshot_id", key: "kb_snapshot_id", width: 190 },
    { title: "Findings", dataIndex: "finding_count", key: "finding_count", width: 100 },
    {
      title: "证据链接率",
      dataIndex: "evidence_link_rate",
      key: "evidence_link_rate",
      width: 120,
      render: (value?: number | null) => (value === undefined || value === null ? "-" : value.toFixed(2))
    },
    {
      title: "Insufficient",
      dataIndex: "insufficient_judgement_count",
      key: "insufficient_judgement_count",
      width: 110
    },
    { title: "Trace ID", dataIndex: "retrieval_trace_id", key: "retrieval_trace_id", width: 220 },
    {
      title: "Prompt Hash",
      dataIndex: "prompt_hash",
      key: "prompt_hash",
      width: 260,
      render: (value?: string | null) => (value ? `${value.slice(0, 18)}...` : "-")
    },
    { title: "开始时间", dataIndex: "started_at", key: "started_at", width: 220 },
    { title: "结束时间", dataIndex: "ended_at", key: "ended_at", width: 220 }
  ];

  return (
    <>
      <Header breadcrumbs={[{ label: '管理', href: '/skills' }, { label: '运行审计' }]} />
      <Main>
        {contextHolder}
        <Card title="运行审计（Audit & Trace）">
        <Space wrap style={{ marginBottom: 16 }}>
          <Select
            allowClear
            style={{ width: 160 }}
            placeholder="状态"
            value={status || undefined}
            options={[
              { label: "queued", value: "queued" },
              { label: "running", value: "running" },
              { label: "success", value: "success" },
              { label: "failed", value: "failed" },
              { label: "blocked", value: "blocked" }
            ]}
            onChange={(value) => setStatus((value || "") as RunStatus | "")}
          />
          <Select
            showSearch
            allowClear
            style={{ width: 340 }}
            optionFilterProp="label"
            placeholder="Skill（可选）"
            value={skillId || undefined}
            options={skills.map((item) => ({
              label: `${item.skill_name} (${item.skill_code})`,
              value: item.skill_id
            }))}
            onChange={(value) => setSkillId(value || "")}
          />
          <Input type="date" style={{ width: 170 }} value={dateFrom} onChange={(event) => setDateFrom(event.target.value)} />
          <Input type="date" style={{ width: 170 }} value={dateTo} onChange={(event) => setDateTo(event.target.value)} />
          <Button type="primary" onClick={() => void loadAudits()} loading={loading}>
            查询
          </Button>
          <Button
            onClick={() => {
              setStatus("");
              setSkillId("");
              setDateFrom("");
              setDateTo("");
              void loadAudits();
            }}
          >
            重置
          </Button>
        </Space>

        <Typography.Paragraph type="secondary" style={{ marginTop: 0 }}>
          Phase 1 审计视图：用于核对运行状态、证据链接率、模型与提示词哈希，支持问题追踪与回放定位。
        </Typography.Paragraph>

        <Table<AuditItem>
          rowKey="run_id"
          loading={loading}
          dataSource={items}
          columns={columns}
          scroll={{ x: 2450 }}
          pagination={{ pageSize: 10 }}
        />
      </Card>
      </Main>
    </>
  );
}

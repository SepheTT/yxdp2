"use client";

import { useEffect, useState } from "react";
import {
  Button,
  Form,
  Input,
  Modal,
  Select,
  Space,
  Table,
  Tag,
  message,
} from "antd";
import type { ColumnsType } from "antd/es/table";
import {
  ApiRequestError,
  CreateListingPayload,
  MarketListing,
  SkillItem,
  createMarketListing,
  listMarketListings,
  listSkills,
  publishListing,
  refreshListing,
  revalidateListing,
  unpublishListing,
  updateMarketListing,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";

const ADMIN_TOKEN_KEY = "admin_token";

function getAdminToken(): string {
  if (typeof window !== "undefined") {
    return localStorage.getItem(ADMIN_TOKEN_KEY) ?? "";
  }
  return "";
}

const TRUST_COLORS: Record<string, string> = {
  official: "green",
  community: "blue",
  untrusted: "default",
};

const STATUS_COLORS: Record<string, string> = {
  published: "green",
  draft: "orange",
  archived: "default",
};

export default function AdminMarketPage(): JSX.Element {
  const [listings, setListings] = useState<MarketListing[]>([]);
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [modalOpen, setModalOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const [form] = Form.useForm<CreateListingPayload>();
  const [messageApi, contextHolder] = message.useMessage();
  const [tokenInput, setTokenInput] = useState(getAdminToken);
  const [tokenSaved, setTokenSaved] = useState(!!getAdminToken().trim());

  function saveToken(): void {
    const token = tokenInput.trim();
    if (!token) {
      messageApi.error("请输入有效的管理员 Token");
      return;
    }
    if (typeof window !== "undefined") {
      localStorage.setItem(ADMIN_TOKEN_KEY, token);
    }
    setTokenInput(token);
    setTokenSaved(true);
    messageApi.success("Token 已保存");
    void loadListings();
  }

  useEffect(() => {
    void loadListings();
    void loadSkills();
  }, []);

  async function loadListings(): Promise<void> {
    setLoading(true);
    try {
      const token = getAdminToken();
      if (!token) {
        setListings([]);
        return;
      }
      const result = await listMarketListings({ include_all: true }, token);
      setListings(result);
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "加载 listings 失败");
    } finally {
      setLoading(false);
    }
  }

  async function loadSkills(): Promise<void> {
    try {
      const result = await listSkills();
      setSkills(result);
    } catch {
      // ignore
    }
  }

  async function handleCreate(values: CreateListingPayload): Promise<void> {
    setCreating(true);
    try {
      const token = getAdminToken();
      const tagsStr = (values.tags as unknown as string) ?? "";
      const payload: CreateListingPayload = {
        ...values,
        tags: tagsStr
          ? tagsStr.split(",").map((t) => t.trim()).filter(Boolean)
          : [],
      };
      await createMarketListing(payload, token);
      messageApi.success("Listing 已创建");
      setModalOpen(false);
      form.resetFields();
      await loadListings();
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "创建失败");
    } finally {
      setCreating(false);
    }
  }

  async function handleStatusChange(
    listingId: string,
    newStatus: "published" | "archived"
  ): Promise<void> {
    try {
      const token = getAdminToken();
      await updateMarketListing(listingId, { status: newStatus }, token);
      messageApi.success(`状态已更新为 ${newStatus}`);
      await loadListings();
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "更新失败");
    }
  }

  // GitHub listing governance
  async function handleGitHubPublish(listingId: string, versionId?: string): Promise<void> {
    try {
      const token = getAdminToken();
      await publishListing(listingId, token, versionId ? { version_id: versionId } : undefined);
      messageApi.success("已发布到市场");
      await loadListings();
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "发布失败");
    }
  }

  async function handleGitHubUnpublish(listingId: string): Promise<void> {
    try {
      const token = getAdminToken();
      await unpublishListing(listingId, token);
      messageApi.success("已取消发布（下线）");
      await loadListings();
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "取消发布失败");
    }
  }

  function showRefreshMessage(result: { source_ref?: string; post_commit_error?: string }): void {
    if (result.post_commit_error) {
      messageApi.warning(`已拉取候选版本，但尚未就绪：${result.post_commit_error}`);
      return;
    }
    messageApi.success(`已拉取候选版本 ${result.source_ref?.slice(0, 7)}，发布后生效`);
  }

  async function handleRefresh(listingId: string): Promise<void> {
    try {
      const token = getAdminToken();
      const result = await refreshListing(listingId, token);
      showRefreshMessage(result);
      await loadListings();
    } catch (error) {
      if (error instanceof ApiRequestError && error.error_code === "runtime_upgrade_required") {
        Modal.confirm({
          title: "需要升级运行模式",
          content: "该技能新版本需要升级到 deep_agent 运行模式，是否确认升级？",
          onOk: async () => {
            try {
              const token = getAdminToken();
              const result = await refreshListing(listingId, token, {
                runtime_mode: "deep_agent",
              });
              showRefreshMessage(result);
              await loadListings();
            } catch (err) {
              messageApi.error(err instanceof Error ? err.message : "刷新失败");
            }
          },
        });
      } else {
        messageApi.error(error instanceof Error ? error.message : "刷新失败");
      }
    }
  }

  async function handleRevalidate(listingId: string): Promise<void> {
    try {
      const token = getAdminToken();
      const result = await revalidateListing(listingId, token);
      if (result.runtime_status === "ready") {
        messageApi.success("Runtime 校验通过");
      } else {
        messageApi.warning(
          `Runtime 状态：${result.runtime_status}${result.runtime_error_text ? ` — ${result.runtime_error_text}` : ""}`
        );
      }
      await loadListings();
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "校验失败");
    }
  }

  const columns: ColumnsType<MarketListing> = [
    {
      title: "名称",
      dataIndex: "display_name",
      key: "display_name",
      render: (_, r) => r.display_name || r.skill_name || r.skill_id,
    },
    {
      title: "状态",
      dataIndex: "status",
      key: "status",
      render: (s: string) => (
        <Tag color={STATUS_COLORS[s] ?? "default"}>{s}</Tag>
      ),
    },
    {
      title: "信任级别",
      dataIndex: "trust_level",
      key: "trust_level",
      render: (t: string) => (
        <Tag color={TRUST_COLORS[t] ?? "default"}>{t}</Tag>
      ),
    },
    {
      title: "标签",
      dataIndex: "tags",
      key: "tags",
      render: (tags: string[]) => (
        <Space size={[4, 4]} wrap>
          {(tags ?? []).map((t) => (
            <Tag key={t}>{t}</Tag>
          ))}
        </Space>
      ),
    },
    {
      title: "来源",
      dataIndex: "source_type",
      key: "source_type",
      width: 80,
      render: (s: string) => (
        <Tag color={s === "github" ? "purple" : "default"}>{s}</Tag>
      ),
    },
    {
      title: "安装数",
      dataIndex: "install_count",
      key: "install_count",
    },
    {
      title: "操作",
      key: "actions",
      width: 280,
      render: (_, record) => {
        const isGitHub = record.source_type === "github";
        const hasCandidateVersion = Boolean(
          isGitHub &&
          record.latest_imported_version_id &&
          record.latest_imported_version_id !== record.version_id
        );
        return (
          <Space wrap>
            {/* Publish / Unpublish */}
            {record.status === "draft" && (
              <Button
                size="small"
                type="primary"
                onClick={() =>
                  isGitHub
                    ? handleGitHubPublish(record.listing_id)
                    : handleStatusChange(record.listing_id, "published")
                }
              >
                发布
              </Button>
            )}
            {record.status === "published" && hasCandidateVersion && (
              <Button
                size="small"
                type="primary"
                onClick={() => handleGitHubPublish(record.listing_id, record.latest_imported_version_id ?? undefined)}
              >
                发布候选
              </Button>
            )}
            {record.status === "published" && (
              <Button
                size="small"
                danger
                onClick={() =>
                  isGitHub
                    ? handleGitHubUnpublish(record.listing_id)
                    : handleStatusChange(record.listing_id, "archived")
                }
              >
                {isGitHub ? "下线" : "归档"}
              </Button>
            )}
            {/* GitHub-specific actions */}
            {isGitHub && (
              <>
                <Button size="small" onClick={() => handleRefresh(record.listing_id)}>
                  刷新
                </Button>
                <Button size="small" onClick={() => handleRevalidate(record.listing_id)}>
                  校验
                </Button>
              </>
            )}
            {/* Candidate version indicator */}
            {hasCandidateVersion && (
              <Tag color="orange">有候选版本</Tag>
            )}
          </Space>
        );
      },
    },
  ];

  return (
    <>
      <Header breadcrumbs={[{ label: '管理', href: '/skills' }, { label: 'Listing 管理' }]} />
      <Main>
      {contextHolder}
      {!tokenSaved && (
        <div style={{ marginBottom: 16, padding: 16, background: "#fffbe6", border: "1px solid #ffe58f", borderRadius: 6 }}>
          <Space>
            <span>请输入管理员 Token：</span>
            <Input.Password
              value={tokenInput}
              onChange={(e) => setTokenInput(e.target.value)}
              onPressEnter={saveToken}
              style={{ width: 260 }}
              placeholder="ADMIN_TOKEN"
            />
            <Button type="primary" onClick={saveToken}>
              保存
            </Button>
          </Space>
        </div>
      )}
      <Space style={{ marginBottom: 16 }}>
        <h2 style={{ margin: 0 }}>Listing 管理</h2>
        <Button type="primary" onClick={() => setModalOpen(true)}>
          创建 Listing
        </Button>
        {tokenSaved && (
          <Button size="small" onClick={() => setTokenSaved(false)}>
            修改 Token
          </Button>
        )}
      </Space>

      <Table
        rowKey="listing_id"
        columns={columns}
        dataSource={listings}
        loading={loading}
        pagination={false}
      />

      <Modal
        title="创建 Listing"
        open={modalOpen}
        onCancel={() => setModalOpen(false)}
        footer={null}
      >
        <Form form={form} layout="vertical" onFinish={handleCreate}>
          <Form.Item
            name="skill_id"
            label="选择 Skill"
            rules={[{ required: true, message: "请选择 Skill" }]}
          >
            <Select
              placeholder="选择一个 Skill"
              options={skills.map((s) => ({
                label: `${s.skill_name} (${s.skill_code})`,
                value: s.skill_id,
              }))}
            />
          </Form.Item>
          <Form.Item name="display_name" label="展示名称">
            <Input placeholder="留空则使用 Skill 名称" />
          </Form.Item>
          <Form.Item name="display_description" label="描述">
            <Input.TextArea rows={3} />
          </Form.Item>
          <Form.Item name="trust_level" label="信任级别" initialValue="untrusted">
            <Select
              options={[
                { label: "untrusted", value: "untrusted" },
                { label: "community", value: "community" },
                { label: "official", value: "official" },
              ]}
            />
          </Form.Item>
          <Form.Item name="tags" label="标签（逗号分隔）">
            <Input placeholder="如：脑卒中,用药审查" />
          </Form.Item>
          <Form.Item>
            <Button type="primary" htmlType="submit" loading={creating}>
              创建
            </Button>
          </Form.Item>
        </Form>
      </Modal>
      </Main>
    </>
  );
}

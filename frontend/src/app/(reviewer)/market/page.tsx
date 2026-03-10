"use client";

import { useEffect, useState } from "react";
import { Button, Card, Col, Input, Row, Space, Tabs, Tag, message } from "antd";
import {
  MarketListing,
  SkillInstall,
  installMarketSkill,
  listMarketListings,
  listMyInstalls,
  uninstallMarketSkill,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";

const TRUST_COLORS: Record<string, string> = {
  official: "green",
  community: "blue",
  untrusted: "default",
};

export default function MarketPage(): JSX.Element {
  const [listings, setListings] = useState<MarketListing[]>([]);
  const [installs, setInstalls] = useState<SkillInstall[]>([]);
  const [loading, setLoading] = useState(false);
  const [keyword, setKeyword] = useState("");
  const [tag, setTag] = useState("");
  const [installedIds, setInstalledIds] = useState<Set<string>>(new Set());
  const [installMap, setInstallMap] = useState<Map<string, string>>(new Map());
  const [messageApi, contextHolder] = message.useMessage();

  useEffect(() => {
    void loadListings();
    void loadInstalls();
  }, []);

  async function loadListings(): Promise<void> {
    setLoading(true);
    try {
      const result = await listMarketListings({
        keyword: keyword || undefined,
        tag: tag || undefined,
      });
      setListings(result);
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "加载市场列表失败");
    } finally {
      setLoading(false);
    }
  }

  async function loadInstalls(): Promise<void> {
    try {
      const result = await listMyInstalls();
      setInstalls(result);
      const idSet = new Set(result.map((i) => i.listing_id));
      const idMap = new Map(result.map((i) => [i.listing_id, i.install_id]));
      setInstalledIds(idSet);
      setInstallMap(idMap);
    } catch {
      // Silently ignore — installs tab may just be empty
    }
  }

  async function handleInstall(listingId: string): Promise<void> {
    try {
      await installMarketSkill(listingId);
      messageApi.success("安装成功");
      await Promise.all([loadListings(), loadInstalls()]);
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "安装失败");
    }
  }

  async function handleUninstall(installId: string): Promise<void> {
    try {
      await uninstallMarketSkill(installId);
      messageApi.success("已卸载");
      await Promise.all([loadListings(), loadInstalls()]);
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "卸载失败");
    }
  }

  function renderListingCard(item: MarketListing) {
    const installed = installedIds.has(item.listing_id);
    const installId = installMap.get(item.listing_id);
    return (
      <Col xs={24} sm={12} lg={8} key={item.listing_id}>
        <Card
          title={item.display_name || item.skill_name}
          extra={
            <Tag color={TRUST_COLORS[item.trust_level] ?? "default"}>
              {item.trust_level}
            </Tag>
          }
          actions={[
            installed ? (
              <Button
                key="uninstall"
                danger
                size="small"
                onClick={() => installId && handleUninstall(installId)}
              >
                卸载
              </Button>
            ) : (
              <Button
                key="install"
                type="primary"
                size="small"
                onClick={() => handleInstall(item.listing_id)}
              >
                安装
              </Button>
            ),
          ]}
        >
          <p>{item.display_description || "暂无描述"}</p>
          <Space size={[4, 4]} wrap>
            {(item.tags ?? []).map((t) => (
              <Tag key={t}>{t}</Tag>
            ))}
          </Space>
          <div style={{ marginTop: 8, color: "#999", fontSize: 12 }}>
            安装次数: {item.install_count ?? 0}
          </div>
        </Card>
      </Col>
    );
  }

  function renderInstallCard(item: SkillInstall) {
    return (
      <Col xs={24} sm={12} lg={8} key={item.install_id}>
        <Card
          title={item.display_name || item.skill_name}
          extra={
            <Tag color={TRUST_COLORS[item.trust_level ?? "untrusted"] ?? "default"}>
              {item.trust_level}
            </Tag>
          }
          actions={[
            <Button
              key="uninstall"
              danger
              size="small"
              onClick={() => handleUninstall(item.install_id)}
            >
              卸载
            </Button>,
          ]}
        >
          <p>{item.display_description || "暂无描述"}</p>
          <Space size={[4, 4]} wrap>
            {(item.tags ?? []).map((t) => (
              <Tag key={t}>{t}</Tag>
            ))}
          </Space>
          <div style={{ marginTop: 8, color: "#999", fontSize: 12 }}>
            安装时间: {item.installed_at}
          </div>
        </Card>
      </Col>
    );
  }

  const tabItems = [
    {
      key: "browse",
      label: "市场浏览",
      children: (
        <>
          <Space style={{ marginBottom: 16 }}>
            <Input
              placeholder="搜索技能..."
              value={keyword}
              onChange={(e) => setKeyword(e.target.value)}
              onPressEnter={() => loadListings()}
              style={{ width: 200 }}
            />
            <Input
              placeholder="标签过滤"
              value={tag}
              onChange={(e) => setTag(e.target.value)}
              onPressEnter={() => loadListings()}
              style={{ width: 150 }}
            />
            <Button onClick={() => loadListings()} loading={loading}>
              搜索
            </Button>
          </Space>
          <Row gutter={[16, 16]}>
            {listings.map(renderListingCard)}
          </Row>
          {!loading && listings.length === 0 && (
            <div style={{ textAlign: "center", padding: 40, color: "#999" }}>
              暂无已发布的技能
            </div>
          )}
        </>
      ),
    },
    {
      key: "installed",
      label: "我的已安装",
      children: (
        <>
          <Row gutter={[16, 16]}>
            {installs.map(renderInstallCard)}
          </Row>
          {installs.length === 0 && (
            <div style={{ textAlign: "center", padding: 40, color: "#999" }}>
              尚未安装任何技能
            </div>
          )}
        </>
      ),
    },
  ];

  return (
    <>
      <Header breadcrumbs={[{ label: '技能市场' }]} />
      <Main>
      {contextHolder}
      <Tabs items={tabItems} />
      </Main>
    </>
  );
}

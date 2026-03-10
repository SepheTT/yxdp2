"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Alert,
  Button,
  Drawer,
  Empty,
  Input,
  message,
  Select,
  Skeleton,
  Space,
  Tag,
  Tooltip,
} from "antd";
import {
  ApiRequestError,
  type ImportResult,
  type MarketListing,
  type SkillEntry,
  type SkillSource,
  importFromGitHub,
  importRepoShortcutFromUrl,
  listGitHubSkills,
  listGitHubSources,
  listMarketListings,
  parseImportUrl,
} from "@/lib/api";
import SkillPreviewModal from "./SkillPreviewModal";

const ADMIN_TOKEN_KEY = "admin_token";
function getAdminToken(): string {
  if (typeof window !== "undefined") {
    return localStorage.getItem(ADMIN_TOKEN_KEY) ?? "";
  }
  return "";
}

type Props = {
  open: boolean;
  onClose: () => void;
  onImportSuccess: () => void;
};

export default function SkillRepoImportPanel({ open, onClose, onImportSuccess }: Props) {
  const [messageApi, contextHolder] = message.useMessage();

  // State
  const [tokenInput, setTokenInput] = useState("");
  const [tokenReady, setTokenReady] = useState(!!getAdminToken().trim());
  const [sources, setSources] = useState<SkillSource[]>([]);
  const [selectedSourceId, setSelectedSourceId] = useState<string>("");
  const [skills, setSkills] = useState<SkillEntry[]>([]);
  const [existingListings, setExistingListings] = useState<MarketListing[]>([]);
  const [loadingSources, setLoadingSources] = useState(false);
  const [loadingSkills, setLoadingSkills] = useState(false);
  const [search, setSearch] = useState("");
  const [urlInput, setUrlInput] = useState("");
  const [importingUrl, setImportingUrl] = useState(false);
  const [importingPath, setImportingPath] = useState<string | null>(null);
  const [featureDisabled, setFeatureDisabled] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [rateLimited, setRateLimited] = useState(false);

  // Preview modal
  const [previewSourceId, setPreviewSourceId] = useState<string>("");
  const [previewSkillPath, setPreviewSkillPath] = useState<string>("");
  const [previewOpen, setPreviewOpen] = useState(false);

  useEffect(() => {
    if (!open) return;
    const token = getAdminToken();
    setTokenReady(!!token.trim());
  }, [open]);

  const loadSourcesAndListings = useCallback(async () => {
    if (!open || !tokenReady) return;
    const token = getAdminToken();
    if (!token) return;

    setLoadingSources(true);
    setFeatureDisabled(false);
    setError(null);

    try {
      const data = await listGitHubSources(token);
      setSources(data);
      const builtin = data.find((s) => s.builtin);
      setSelectedSourceId((prev) => {
        if (prev && data.some((source) => source.source_id === prev)) {
          return prev;
        }
        return builtin?.source_id || data[0]?.source_id || "";
      });
    } catch (err) {
      if (err instanceof ApiRequestError && err.status === 404) {
        setFeatureDisabled(true);
        setSources([]);
        setSkills([]);
        setSelectedSourceId("");
      } else {
        setError(err instanceof Error ? err.message : "加载技能源失败");
      }
    } finally {
      setLoadingSources(false);
    }

    listMarketListings({ include_all: true }, token)
      .then(setExistingListings)
      .catch(() => {});
  }, [open, tokenReady]);

  const loadSkillsForSource = useCallback(async (sourceId: string) => {
    if (!open || !tokenReady || !sourceId) return;
    const token = getAdminToken();
    if (!token) return;

    setLoadingSkills(true);
    setError(null);
    setRateLimited(false);

    try {
      const data = await listGitHubSkills(sourceId, token);
      setSkills([...data].sort((a, b) => a.skill_path.localeCompare(b.skill_path)));
    } catch (err) {
      if (err instanceof ApiRequestError && (err.status === 403 || err.status === 429)) {
        setRateLimited(true);
      } else {
        setError(err instanceof Error ? err.message : "加载技能列表失败");
      }
    } finally {
      setLoadingSkills(false);
    }
  }, [open, tokenReady]);

  // Load sources when drawer opens
  useEffect(() => {
    void loadSourcesAndListings();
  }, [loadSourcesAndListings]);

  // Load skills when source changes
  useEffect(() => {
    if (!selectedSourceId) return;
    void loadSkillsForSource(selectedSourceId);
  }, [selectedSourceId, loadSkillsForSource]);

  // Filtered list
  const filteredSkills = useMemo(() => {
    if (!search.trim()) return skills;
    const q = search.trim().toLowerCase();
    return skills.filter(
      (s) => s.skill_path.toLowerCase().includes(q) || s.name.toLowerCase().includes(q)
    );
  }, [skills, search]);

  // Import handler (quick import, no preview)
  const handleQuickImport = useCallback(
    async (entry: SkillEntry) => {
      const token = getAdminToken();
      if (!token) {
        messageApi.error("请先配置管理员 Token");
        return;
      }
      setImportingPath(entry.skill_path);
      try {
        const result = await importFromGitHub(
          { source_id: selectedSourceId, skill_path: entry.skill_path, auto_publish: false },
          token
        );
        showImportResult(result);
        onImportSuccess();
      } catch (err) {
        messageApi.error(err instanceof Error ? err.message : "导入失败");
      } finally {
        setImportingPath(null);
      }
    },
    [selectedSourceId, existingListings, messageApi, onImportSuccess]
  );

  // URL import handler
  const handleUrlImport = useCallback(async () => {
    const url = urlInput.trim();
    if (!url) return;
    const token = getAdminToken();
    if (!token) {
      messageApi.error("请先配置管理员 Token");
      return;
    }

    // Pre-validate URL format before making API call
    const parsed = parseImportUrl(url, sources);
    if (!parsed) {
      messageApi.error("不支持的 URL 格式，请输入 ClawHub 或 GitHub 仓库技能链接");
      return;
    }

    setImportingUrl(true);
    try {
      const result = await importRepoShortcutFromUrl(url, token, sources);
      showImportResult(result);
      setUrlInput("");
      onImportSuccess();
    } catch (err) {
      messageApi.error(err instanceof Error ? err.message : "URL 导入失败");
    } finally {
      setImportingUrl(false);
    }
  }, [urlInput, sources, existingListings, messageApi, onImportSuccess]);

  // Show import result with new/update distinction and partial success warnings
  function showImportResult(result: ImportResult) {
    const isUpdate = existingListings.some((l) => l.listing_id === result.listing_id);
    const verb = isUpdate ? "已更新" : "已导入";

    if (result.post_commit_error) {
      messageApi.warning(`${verb}技能，但 bundle/runtime 尚未就绪：${result.post_commit_error}`);
    } else if (result.auto_publish_failed) {
      messageApi.warning(
        `${verb}技能，但未自动发布${result.auto_publish_failure_reason ? `：${result.auto_publish_failure_reason}` : ""}`
      );
    } else {
      messageApi.success(`${verb}技能 ${result.source_path}（${result.runtime_mode}）`);
    }
  }

  function saveToken() {
    const token = tokenInput.trim();
    if (!token) {
      messageApi.error("请输入有效的管理员 Token");
      return;
    }
    if (typeof window !== "undefined") {
      localStorage.setItem(ADMIN_TOKEN_KEY, token);
    }
    setError(null);
    setRateLimited(false);
    setTokenReady(true);
    messageApi.success("Token 已保存");
  }

  return (
    <Drawer
      title="从技能仓库导入"
      placement="right"
      width={560}
      open={open}
      onClose={onClose}
      destroyOnClose
    >
      {contextHolder}

      {!tokenReady ? (
        <Space direction="vertical" size={12} style={{ width: "100%" }}>
          <Alert
            type="warning"
            message="需要管理员权限"
            description="请输入 Admin Token 以使用仓库导入功能。"
            showIcon
          />
          <Space.Compact style={{ width: "100%" }}>
            <Input.Password
              placeholder="ADMIN_TOKEN"
              value={tokenInput}
              onChange={(e) => setTokenInput(e.target.value)}
              onPressEnter={saveToken}
            />
            <Button type="primary" onClick={saveToken}>
              保存
            </Button>
          </Space.Compact>
        </Space>
      ) : featureDisabled ? (
        <Alert
          type="info"
          message="技能市场功能未启用"
          description="后端未配置 FEATURE_SKILL_MARKET=true，仓库导入不可用。"
          showIcon
        />
      ) : (
        <Space direction="vertical" size={16} style={{ width: "100%" }}>
          {/* Source selector */}
          <div>
            <div style={{ marginBottom: 8, fontWeight: 500 }}>技能源</div>
            {loadingSources ? (
              <Skeleton.Input active style={{ width: "100%" }} />
            ) : (
              <Select
                style={{ width: "100%" }}
                value={selectedSourceId || undefined}
                onChange={setSelectedSourceId}
                placeholder="选择技能源"
                options={sources.map((s) => ({
                  label: `${s.label || `${s.owner}/${s.repo}`}${s.builtin ? "（内置）" : ""}`,
                  value: s.source_id,
                }))}
              />
            )}
          </div>

          {/* URL quick import */}
          <div>
            <div style={{ marginBottom: 8, color: "#888", fontSize: 12 }}>
              或粘贴 URL 直接导入
            </div>
            <Space.Compact style={{ width: "100%" }}>
              <Input
                placeholder="https://clawhub.ai/owner/skill 或 GitHub 仓库技能链接"
                value={urlInput}
                onChange={(e) => setUrlInput(e.target.value)}
                onPressEnter={handleUrlImport}
              />
              <Button type="primary" loading={importingUrl} onClick={handleUrlImport}>
                导入
              </Button>
            </Space.Compact>
          </div>

          {/* Search */}
          <Input.Search
            placeholder="搜索 skill 路径或 slug..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            allowClear
          />

          {/* Error states */}
          {error && (
            <Alert
              type="error"
              message={error}
              showIcon
              closable
              onClose={() => setError(null)}
              action={
                <Button
                  size="small"
                  onClick={() => {
                    void loadSourcesAndListings();
                    if (selectedSourceId) {
                      void loadSkillsForSource(selectedSourceId);
                    }
                  }}
                >
                  重试
                </Button>
              }
            />
          )}
          {rateLimited && (
            <Alert
              type="warning"
              message="GitHub API 请求频率超限"
              description="请在 .env 中配置 GITHUB_TOKEN 以提高配额（5000 次/小时）"
              showIcon
            />
          )}

          {/* Skill list */}
          {loadingSkills ? (
            <Space direction="vertical" style={{ width: "100%" }}>
              <Skeleton active paragraph={{ rows: 2 }} />
              <Skeleton active paragraph={{ rows: 2 }} />
              <Skeleton active paragraph={{ rows: 2 }} />
            </Space>
          ) : filteredSkills.length === 0 && !error && !rateLimited ? (
            <Empty description={skills.length === 0 ? "该源暂无可用技能" : "无匹配结果"} />
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              {filteredSkills.map((entry) => (
                <SkillCard
                  key={entry.skill_path}
                  entry={entry}
                  importing={importingPath === entry.skill_path}
                  onPreview={() => {
                    setPreviewSourceId(selectedSourceId);
                    setPreviewSkillPath(entry.skill_path);
                    setPreviewOpen(true);
                  }}
                  onImport={() => handleQuickImport(entry)}
                />
              ))}
            </div>
          )}
        </Space>
      )}

      {/* Preview modal */}
      <SkillPreviewModal
        open={previewOpen}
        sourceId={previewSourceId}
        skillPath={previewSkillPath}
        existingListings={existingListings}
        onClose={() => setPreviewOpen(false)}
        onImportSuccess={() => {
          onImportSuccess();
          // Refresh existing listings for subsequent new/update detection
          const token = getAdminToken();
          if (token) {
            listMarketListings({ include_all: true }, token)
              .then(setExistingListings)
              .catch(() => {});
          }
        }}
      />
    </Drawer>
  );
}

// Individual skill card in the list
function SkillCard({
  entry,
  importing,
  onPreview,
  onImport,
}: {
  entry: SkillEntry;
  importing: boolean;
  onPreview: () => void;
  onImport: () => void;
}) {
  const bundleTags: string[] = [];
  if (entry.has_scripts) bundleTags.push("scripts");
  if (entry.has_references) bundleTags.push("references");
  if (entry.has_assets) bundleTags.push("assets");

  return (
    <div
      style={{
        border: "1px solid #f0f0f0",
        borderRadius: 8,
        padding: "12px 16px",
        display: "flex",
        justifyContent: "space-between",
        alignItems: "center",
      }}
    >
      <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <span style={{ fontSize: 15, fontWeight: 500 }}>
            {entry.is_bundle ? "\u{1F4E6}" : "\u{1F4C4}"} {entry.name}
          </span>
          {entry.is_bundle && <Tag color="blue">Bundle</Tag>}
        </div>
        <div style={{ color: "#888", fontSize: 12, marginTop: 2 }}>{entry.skill_path}</div>
        <div style={{ color: "#aaa", fontSize: 12, marginTop: 2 }}>
          {entry.is_bundle ? "Bundle" : "单文件"} · {entry.file_count} file
          {entry.file_count > 1 ? "s" : ""}
          {bundleTags.length > 0 && ` · ${bundleTags.join(" · ")}`}
        </div>
      </div>
      <Space>
        <Tooltip title="查看详情和兼容性">
          <Button size="small" onClick={onPreview}>
            预览
          </Button>
        </Tooltip>
        <Button size="small" type="primary" loading={importing} onClick={onImport}>
          导入
        </Button>
      </Space>
    </div>
  );
}

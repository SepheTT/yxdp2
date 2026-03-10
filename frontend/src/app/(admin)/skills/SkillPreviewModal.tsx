"use client";

import { useCallback, useEffect, useState } from "react";
import {
  Alert,
  Button,
  Descriptions,
  Modal,
  Select,
  Skeleton,
  Space,
  Switch,
  Tag,
  Typography,
  message,
} from "antd";
import {
  ApiRequestError,
  type ImportResult,
  type MarketListing,
  type PreviewResponse,
  importFromGitHub,
  previewGitHubSkill,
} from "@/lib/api";

const ADMIN_TOKEN_KEY = "admin_token";
function getAdminToken(): string {
  if (typeof window !== "undefined") {
    return localStorage.getItem(ADMIN_TOKEN_KEY) ?? "";
  }
  return "";
}

type Props = {
  open: boolean;
  sourceId: string;
  skillPath: string;
  existingListings: MarketListing[];
  onClose: () => void;
  onImportSuccess: () => void;
};

export default function SkillPreviewModal({
  open,
  sourceId,
  skillPath,
  existingListings,
  onClose,
  onImportSuccess,
}: Props) {
  const [messageApi, contextHolder] = message.useMessage();
  const [loading, setLoading] = useState(false);
  const [preview, setPreview] = useState<PreviewResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [importing, setImporting] = useState(false);

  // Import settings
  const [runtimeMode, setRuntimeMode] = useState<"auto" | "default" | "deep_agent">("auto");
  const [autoPublish, setAutoPublish] = useState(false);

  // Load preview when modal opens
  useEffect(() => {
    if (!open || !sourceId || !skillPath) return;
    const token = getAdminToken();
    if (!token) return;
    setLoading(true);
    setError(null);
    setPreview(null);
    setRuntimeMode("auto");
    setAutoPublish(false);
    previewGitHubSkill(sourceId, skillPath, token)
      .then(setPreview)
      .catch((err) => {
        if (err instanceof ApiRequestError && (err.status === 403 || err.status === 429)) {
          setError("GitHub API 请求频率超限，请配置 GITHUB_TOKEN");
        } else {
          setError(err instanceof Error ? err.message : "加载预览失败");
        }
      })
      .finally(() => setLoading(false));
  }, [open, sourceId, skillPath]);

  const compatStatus = preview?.compatibility_preview?.status;
  const isIncompatible = compatStatus === "incompatible";
  const hasWarnings = compatStatus === "compatible_with_warnings";

  const handleImport = useCallback(async () => {
    const token = getAdminToken();
    if (!token) return;
    setImporting(true);
    try {
      const payload: {
        source_id: string;
        skill_path: string;
        runtime_mode?: "default" | "deep_agent";
        auto_publish: boolean;
      } = {
        source_id: sourceId,
        skill_path: skillPath,
        auto_publish: autoPublish,
      };
      // "auto" = don't send runtime_mode, let backend decide
      if (runtimeMode !== "auto") {
        payload.runtime_mode = runtimeMode;
      }

      const result = await importFromGitHub(payload, token);
      showImportResult(result);
      onImportSuccess();
      onClose();
    } catch (err) {
      messageApi.error(err instanceof Error ? err.message : "导入失败");
    } finally {
      setImporting(false);
    }
  }, [sourceId, skillPath, runtimeMode, autoPublish, existingListings, messageApi, onImportSuccess, onClose]);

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

  const fm = preview?.frontmatter ?? {};
  const suggested = preview?.compatibility_preview?.suggested_runtime_mode;

  return (
    <Modal
      title={preview?.skill_path ?? skillPath}
      open={open}
      onCancel={onClose}
      width={640}
      destroyOnClose
      footer={
        <Space>
          <Button onClick={onClose}>取消</Button>
          <Button
            type="primary"
            loading={importing}
            disabled={isIncompatible || loading || !!error}
            onClick={handleImport}
          >
            确认导入
          </Button>
        </Space>
      }
    >
      {contextHolder}

      {loading ? (
        <Skeleton active paragraph={{ rows: 10 }} />
      ) : error ? (
        <Alert type="error" message={error} showIcon />
      ) : preview ? (
        <Space direction="vertical" size={16} style={{ width: "100%" }}>
          {/* Basic info */}
          <Descriptions column={2} size="small" bordered>
            <Descriptions.Item label="名称">{String(fm.name ?? preview.skill_path)}</Descriptions.Item>
            <Descriptions.Item label="来源">{sourceId}</Descriptions.Item>
            {fm.description ? (
              <Descriptions.Item label="描述" span={2}>
                {String(fm.description)}
              </Descriptions.Item>
            ) : null}
            {fm.tags ? (
              <Descriptions.Item label="标签" span={2}>
                {(Array.isArray(fm.tags) ? (fm.tags as string[]) : [String(fm.tags)]).map((t) => (
                  <Tag key={t}>{t}</Tag>
                ))}
              </Descriptions.Item>
            ) : null}
            {fm.license ? <Descriptions.Item label="协议">{String(fm.license)}</Descriptions.Item> : null}
            <Descriptions.Item label="Commit">{preview.resolved_ref?.slice(0, 7)}</Descriptions.Item>
          </Descriptions>

          {/* Bundle summary */}
          <div>
            <Typography.Text strong>文件结构</Typography.Text>
            <div style={{ marginTop: 4 }}>
              {preview.is_bundle ? (
                <Space wrap>
                  <Tag color="blue">Bundle · {preview.bundle_summary.file_count} files</Tag>
                  {preview.bundle_summary.has_scripts && <Tag>scripts</Tag>}
                  {preview.bundle_summary.has_references && <Tag>references</Tag>}
                  {preview.bundle_summary.has_assets && <Tag>assets</Tag>}
                </Space>
              ) : (
                <Tag>单文件 · {(preview.raw_size / 1024).toFixed(1)} KB</Tag>
              )}
            </div>
            {preview.compatibility_preview.bundle_manifest &&
              Object.keys(preview.compatibility_preview.bundle_manifest).length > 0 && (
                <div style={{ marginTop: 8, fontSize: 12, color: "#888" }}>
                  {Object.entries(preview.compatibility_preview.bundle_manifest).map(
                    ([path, size]) => (
                      <div key={path}>
                        {path} ({((size as number) / 1024).toFixed(1)} KB)
                      </div>
                    )
                  )}
                </div>
              )}
          </div>

          {/* Compatibility */}
          <div>
            <Typography.Text strong>兼容性扫描（预估）</Typography.Text>
            <div style={{ marginTop: 8 }}>
              {isIncompatible ? (
                <Alert
                  type="error"
                  message="该技能与当前运行环境不兼容，无法导入"
                  description={
                    preview.compatibility_preview.notes.length > 0 ? (
                      <ul style={{ margin: 0, paddingLeft: 16 }}>
                        {preview.compatibility_preview.notes.map((n, i) => (
                          <li key={i}>{n}</li>
                        ))}
                      </ul>
                    ) : undefined
                  }
                  showIcon
                />
              ) : hasWarnings ? (
                <Alert
                  type="warning"
                  message="该技能存在兼容性风险，导入后可能需要额外配置"
                  description={
                    preview.compatibility_preview.notes.length > 0 ? (
                      <ul style={{ margin: 0, paddingLeft: 16 }}>
                        {preview.compatibility_preview.notes.map((n, i) => (
                          <li key={i}>{n}</li>
                        ))}
                      </ul>
                    ) : undefined
                  }
                  showIcon
                />
              ) : (
                <Alert type="success" message="兼容" showIcon />
              )}
            </div>
            <Descriptions column={2} size="small" style={{ marginTop: 8 }}>
              <Descriptions.Item label="建议运行模式">{suggested ?? "-"}</Descriptions.Item>
              <Descriptions.Item label="需要网络访问">
                {preview.compatibility_preview.network_requirement ? "是" : "否"}
              </Descriptions.Item>
            </Descriptions>
          </div>

          {/* SKILL.md preview */}
          {preview.body_preview && (
            <div>
              <Typography.Text strong>SKILL.md 预览</Typography.Text>
              <pre
                style={{
                  marginTop: 8,
                  padding: 12,
                  background: "#f5f5f5",
                  borderRadius: 6,
                  fontSize: 12,
                  maxHeight: 200,
                  overflow: "auto",
                  whiteSpace: "pre-wrap",
                  wordBreak: "break-word",
                }}
              >
                {preview.body_preview}
              </pre>
            </div>
          )}

          {/* Import settings */}
          <div
            style={{
              background: "#fafafa",
              borderRadius: 8,
              padding: 16,
              border: "1px solid #f0f0f0",
            }}
          >
            <Typography.Text strong>导入设置</Typography.Text>
            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: 16,
                marginTop: 12,
                flexWrap: "wrap",
              }}
            >
              <div>
                <span style={{ marginRight: 8 }}>运行模式：</span>
                <Select
                  value={runtimeMode}
                  onChange={setRuntimeMode}
                  style={{ width: 200 }}
                  options={[
                    {
                      label: `自动${suggested ? `（推荐 ${suggested}）` : ""}`,
                      value: "auto",
                    },
                    { label: "default", value: "default" },
                    { label: "deep_agent", value: "deep_agent" },
                  ]}
                />
              </div>
              <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                <span>自动发布：</span>
                <Switch checked={autoPublish} onChange={setAutoPublish} size="small" />
                {autoPublish && (
                  <Typography.Text type="warning" style={{ fontSize: 12 }}>
                    将直接发布到市场
                  </Typography.Text>
                )}
              </div>
            </div>
          </div>
        </Space>
      ) : null}
    </Modal>
  );
}

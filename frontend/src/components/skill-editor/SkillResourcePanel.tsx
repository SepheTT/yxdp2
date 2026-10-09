"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  ChevronDown,
  ChevronRight,
  FileCode2,
  FileText,
  Loader2,
  Paperclip,
  Plus,
  Table2,
  Trash2,
  TriangleAlert,
  Eye,
  Upload,
  RefreshCw,
  Download,
} from "lucide-react";
import {
  listFileBindings,
  createFileBinding,
  deleteFileBinding,
  listSkillScripts,
  uploadSkillScript,
  readSkillScript,
  deleteSkillScript,
  listSkillDataTables,
  listSkillBundleFiles,
  readSkillBundleFile,
  ApiRequestError,
  downloadSkillVersionBundle,
} from "@/lib/api";
import type {
  FileBinding,
  SkillScript,
  SkillDataTable,
  SkillBundleFile,
  SkillVersion,
} from "@/lib/api";
import FileBindingPicker from "./FileBindingPicker";

// ─── Types ────────────────────────────────────────────────────────

type SkillResourcePanelProps = {
  skillId: string;
  selectedVersion?: SkillVersion | null;
  executionProfile: string | undefined;
  dataSourceActive?: boolean;
  showToast: (type: "success" | "error", text: string) => void;
};

type QueryState<T> = {
  loading: boolean;
  data: T | null;
  error: string | null;
};

type ScriptsData = {
  scripts: SkillScript[];
  total: number;
  published_version_id: string;
  bundle_root_path?: string | null;
  bundle_status?: string | null;
  reason_code?: string | null;
  message?: string | null;
};

type BundleFilesData = {
  files: SkillBundleFile[];
  total: number;
  published_version_id: string;
  bundle_root_path?: string | null;
  bundle_status?: string | null;
  reason_code?: string | null;
  message?: string | null;
};

// ─── Helpers ──────────────────────────────────────────────────────

function splitBindingsByRole(bindings: FileBinding[]) {
  const refDocs = bindings.filter(
    (b) => !b.binding_role || b.binding_role === "reference"
  );
  const sampleFiles = bindings.filter((b) => b.binding_role === "sample");
  return { refDocs, sampleFiles };
}

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes}B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)}KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)}MB`;
}

function parseColumnNames(raw: string[] | string): string[] {
  if (Array.isArray(raw)) return raw;
  try {
    return JSON.parse(raw);
  } catch {
    return [];
  }
}

// ─── Component ────────────────────────────────────────────────────

export default function SkillResourcePanel({
  skillId,
  selectedVersion,
  executionProfile,
  dataSourceActive = false,
  showToast,
}: SkillResourcePanelProps) {
  const isGeneralFlexible = executionProfile === "general_flexible";
  const [downloadingBundle, setDownloadingBundle] = useState(false);

  async function handleDownloadBundle() {
    if (!selectedVersion) return;
    setDownloadingBundle(true);
    try {
      await downloadSkillVersionBundle(skillId, selectedVersion.skill_version_id);
      showToast("success", "目录包已下载");
    } catch {
      showToast("error", "下载失败：请确认有权查看原目录，且所选版本的发布快照完整。");
    } finally {
      setDownloadingBundle(false);
    }
  }

  // 3 independent query states
  const [bindingsQ, setBindingsQ] = useState<QueryState<FileBinding[]>>({
    loading: true,
    data: null,
    error: null,
  });
  const [tablesQ, setTablesQ] = useState<QueryState<SkillDataTable[]>>({
    loading: false,
    data: null,
    error: null,
  });
  const [scriptsQ, setScriptsQ] = useState<QueryState<ScriptsData>>({
    loading: false,
    data: null,
    error: null,
  });
  const [bundleQ, setBundleQ] = useState<QueryState<BundleFilesData>>({
    loading: false,
    data: null,
    error: null,
  });

  // Picker state
  const [pickerOpen, setPickerOpen] = useState(false);
  const [pickerRole, setPickerRole] = useState<"reference" | "sample">(
    "reference"
  );

  // Script viewer
  const [viewScript, setViewScript] = useState<{
    filename: string;
    content: string;
  } | null>(null);

  // Bundle file viewer
  const [viewBundleFile, setViewBundleFile] = useState<{
    filename: string;
    directory: string;
    content: string;
  } | null>(null);

  // Script upload ref
  const fileInputRef = useRef<HTMLInputElement>(null);

  // ─── Data Loading ────────────────────────────────────────────

  const loadBindings = useCallback(async () => {
    setBindingsQ((q) => ({ ...q, loading: true, error: null }));
    try {
      const data = await listFileBindings(skillId);
      setBindingsQ({ loading: false, data, error: null });
    } catch (err) {
      setBindingsQ({
        loading: false,
        data: null,
        error: err instanceof Error ? err.message : "加载文件绑定失败",
      });
    }
  }, [skillId]);

  const loadTables = useCallback(async () => {
    setTablesQ((q) => ({ ...q, loading: true, error: null }));
    try {
      const res = await listSkillDataTables(skillId);
      setTablesQ({ loading: false, data: res.tables, error: null });
    } catch (err) {
      setTablesQ({
        loading: false,
        data: null,
        error: err instanceof Error ? err.message : "加载数据表失败",
      });
    }
  }, [skillId]);

  const loadScripts = useCallback(async () => {
    setScriptsQ((q) => ({ ...q, loading: true, error: null }));
    try {
      const data = await listSkillScripts(skillId);
      setScriptsQ({ loading: false, data, error: null });
    } catch (err) {
      if (
        err instanceof ApiRequestError &&
        err.status === 404 &&
        err.detail === "NO_PUBLISHED_VERSION"
      ) {
        setScriptsQ({
          loading: false,
          data: null,
          error: "NO_PUBLISHED_VERSION",
        });
      } else {
        setScriptsQ({
          loading: false,
          data: null,
          error: err instanceof Error ? err.message : "加载脚本失败",
        });
      }
    }
  }, [skillId]);

  const loadBundleFiles = useCallback(async () => {
    setBundleQ((q) => ({ ...q, loading: true, error: null }));
    try {
      const data = await listSkillBundleFiles(skillId);
      setBundleQ({ loading: false, data, error: null });
    } catch (err) {
      if (
        err instanceof ApiRequestError &&
        err.status === 404 &&
        err.detail === "NO_PUBLISHED_VERSION"
      ) {
        setBundleQ({ loading: false, data: null, error: "NO_PUBLISHED_VERSION" });
      } else {
        setBundleQ({
          loading: false,
          data: null,
          error: err instanceof Error ? err.message : "加载资源文件失败",
        });
      }
    }
  }, [skillId]);

  useEffect(() => {
    void loadBindings();
    void loadTables();
    if (isGeneralFlexible) {
      void loadScripts();
      void loadBundleFiles();
    }
  }, [loadBindings, loadTables, loadScripts, loadBundleFiles, isGeneralFlexible]);

  // ─── Derived Data ────────────────────────────────────────────

  const { refDocs, sampleFiles } = splitBindingsByRole(bindingsQ.data ?? []);
  const boundFileIds = new Set(
    (bindingsQ.data ?? []).map((b) => b.file_id).filter(Boolean) as string[]
  );
  const boundDocumentIds = new Set((bindingsQ.data ?? []).map((binding) => binding.doc_id));

  // ─── Handlers ────────────────────────────────────────────────

  function openPicker(role: "reference" | "sample") {
    setPickerRole(role);
    setPickerOpen(true);
  }

  async function handleBindFile(file: { file_id: string }) {
    setPickerOpen(false);
    try {
      await createFileBinding(skillId, {
        file_id: file.file_id,
        binding_role: pickerRole,
      });
      showToast("success", "绑定成功");
      void loadBindings();
    } catch (err) {
      showToast("error", err instanceof Error ? err.message : "绑定失败");
    }
  }

  async function handleBindKbDocument(document: { doc_id: string }) {
    setPickerOpen(false);
    try {
      const { bindExistingDoc } = await import("@/lib/api");
      await bindExistingDoc(skillId, { doc_id: document.doc_id, binding_role: pickerRole });
      showToast("success", "已绑定蒸馏知识版本");
      void loadBindings();
    } catch (err) {
      showToast("error", err instanceof Error ? err.message : "绑定失败");
    }
  }

  async function handleUnbind(bindingId: string) {
    if (!window.confirm("确定解绑此资源吗？")) return;
    try {
      await deleteFileBinding(skillId, bindingId);
      showToast("success", "已解绑");
      void loadBindings();
    } catch (err) {
      showToast("error", err instanceof Error ? err.message : "解绑失败");
    }
  }

  async function handleUploadScript(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (fileInputRef.current) fileInputRef.current.value = "";
    if (!file) return;
    if (file.size > 1024 * 1024) {
      showToast("error", "脚本文件不能超过 1MB");
      return;
    }
    try {
      await uploadSkillScript(skillId, file);
      showToast("success", `已上传 ${file.name}`);
      void loadScripts();
    } catch (err) {
      showToast("error", err instanceof Error ? err.message : "上传失败");
    }
  }

  async function handleViewScript(filename: string) {
    try {
      const res = await readSkillScript(skillId, filename);
      setViewScript({ filename: res.filename, content: res.content });
    } catch (err) {
      showToast("error", err instanceof Error ? err.message : "读取失败");
    }
  }

  async function handleViewBundleFile(directory: string, filename: string) {
    try {
      const res = await readSkillBundleFile(skillId, directory, filename);
      setViewBundleFile({ filename: res.filename, directory: res.directory, content: res.content });
    } catch (err) {
      showToast("error", err instanceof Error ? err.message : "读取失败");
    }
  }

  async function handleDeleteScript(filename: string) {
    if (!window.confirm(`确定删除脚本「${filename}」吗？此操作不可撤销。`)) return;
    try {
      await deleteSkillScript(skillId, filename);
      showToast("success", `已删除 ${filename}`);
      void loadScripts();
    } catch (err) {
      showToast("error", err instanceof Error ? err.message : "删除失败");
    }
  }

  // ─── Render Helpers ──────────────────────────────────────────

  function renderLoading() {
    return (
      <div className="flex items-center justify-center py-6">
        <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />
      </div>
    );
  }

  function renderError(message: string, onRetry: () => void) {
    return (
      <div className="text-center py-4 space-y-2">
        <p className="text-sm text-danger-fg">{message}</p>
        <Button size="sm" variant="outline" onClick={onRetry}>
          <RefreshCw className="h-3 w-3 mr-1" />
          重试
        </Button>
      </div>
    );
  }

  function renderEmpty(text: string) {
    return (
      <p className="text-sm text-muted-foreground py-3 px-2">{text}</p>
    );
  }

  function renderBundleDiagnostic(data: { reason_code?: string | null; message?: string | null; bundle_root_path?: string | null } | null | undefined) {
    if (!data || data.reason_code !== "bundle_missing") return null;
    return (
      <div className="my-2 flex items-start gap-2 rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs leading-5 text-warning-fg">
        <TriangleAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" />
        <div className="min-w-0">
          <div className="font-medium">当前发布版本的资源包目录不存在</div>
          <div className="mt-0.5 break-words">
            {data.message || "bundle 路径失效，脚本和资源文件无法从磁盘读取。"}
          </div>
          {data.bundle_root_path ? (
            <div className="mt-0.5 break-all text-warning-fg">{data.bundle_root_path}</div>
          ) : null}
        </div>
      </div>
    );
  }

  function renderBindingRow(binding: FileBinding) {
    const name =
      binding.file_name || binding.doc_title || binding.doc_id.slice(0, 8);
    const isLegacy = !binding.file_id;

    return (
      <div
        key={binding.binding_id}
        className="flex items-center justify-between gap-2 px-2 py-1.5 rounded-md hover:bg-secondary group"
      >
        <div className="flex items-center gap-2 min-w-0">
          <span className="text-sm truncate">{name}</span>
          <div className="flex items-center gap-1 flex-shrink-0">
            {isLegacy ? (
              <Badge
                variant="secondary"
                className="text-[10px] px-1.5 py-0"
              >
                旧版
              </Badge>
            ) : (
              <Badge variant="outline" className="text-[10px] px-1.5 py-0">
                {binding.binding_scope === "global" ? "全局" : "专属"}
              </Badge>
            )}
          </div>
        </div>
        <Button
          size="sm"
          variant="ghost"
          className="h-6 w-6 p-0 opacity-0 group-hover:opacity-100"
          onClick={() => handleUnbind(binding.binding_id)}
        >
          <Trash2 className="h-3 w-3 text-muted-foreground" />
        </Button>
      </div>
    );
  }

  function renderBundleFileRow(
    file: SkillBundleFile,
    options: { keyPrefix: string; showBundleBadge?: boolean },
  ) {
    return (
      <div
        key={`${options.keyPrefix}-${file.filename}`}
        className="flex items-center justify-between gap-2 px-2 py-1.5 rounded-md hover:bg-secondary group"
      >
        <div className="flex items-center gap-2 min-w-0 flex-1">
          <FileText className="h-3.5 w-3.5 text-muted-foreground flex-shrink-0" />
          <span className="text-sm truncate min-w-0" title={file.filename}>{file.filename}</span>
          <span className="text-xs text-muted-foreground flex-shrink-0">({formatSize(file.size_bytes)})</span>
          {options.showBundleBadge && (
            <Badge variant="outline" className="text-[10px] px-1 py-0 flex-shrink-0">bundle</Badge>
          )}
        </div>
        <div className="flex items-center gap-0.5 opacity-0 group-hover:opacity-100 flex-shrink-0">
          <Button
            size="sm"
            variant="ghost"
            className="h-6 w-6 p-0"
            onClick={() => handleViewBundleFile(file.directory, file.filename)}
          >
            <Eye className="h-3 w-3 text-muted-foreground" />
          </Button>
        </div>
      </div>
    );
  }

  // ─── Section Component ───────────────────────────────────────

  function ResourceSection({
    icon: Icon,
    title,
    count,
    action,
    badge,
    children,
    defaultOpen = true,
  }: {
    icon: React.ComponentType<{ className?: string }>;
    title: string;
    count: number;
    action?: React.ReactNode;
    badge?: React.ReactNode;
    children: React.ReactNode;
    defaultOpen?: boolean;
  }) {
    const [open, setOpen] = useState(defaultOpen);

    return (
      <Collapsible open={open} onOpenChange={setOpen}>
        <div className="flex items-center justify-between py-1.5">
          <CollapsibleTrigger className="flex items-center gap-1.5 text-sm font-medium hover:text-foreground">
            {open ? (
              <ChevronDown className="h-3.5 w-3.5 text-muted-foreground" />
            ) : (
              <ChevronRight className="h-3.5 w-3.5 text-muted-foreground" />
            )}
            <Icon className="h-4 w-4 text-muted-foreground" />
            <span>{title}</span>
            <Badge variant="secondary" className="text-[10px] px-1.5 py-0 ml-1">
              {count}
            </Badge>
            {badge}
          </CollapsibleTrigger>
          {action}
        </div>
        <CollapsibleContent className="pl-6">
          {children}
        </CollapsibleContent>
      </Collapsible>
    );
  }

  // ─── Derived: bundle reference + asset + root files ─────────────────
  const bundleRefFiles = (bundleQ.data?.files ?? []).filter(f => f.directory === "references");
  const bundleAssetFiles = (bundleQ.data?.files ?? []).filter(f => f.directory === "assets");
  const bundleRootFiles = (bundleQ.data?.files ?? []).filter(f => f.directory === "root");
  const totalRefCount = refDocs.length + bundleRefFiles.length;
  const totalSampleCount = sampleFiles.length + bundleAssetFiles.length;
  const bundleDiagnostic = renderBundleDiagnostic(bundleQ.data);
  const scriptDiagnostic = renderBundleDiagnostic(scriptsQ.data);

  // ─── Main Render ─────────────────────────────────────────────

  return (
    <div className="space-y-1">
      {isGeneralFlexible ? (
        <div className="flex flex-wrap items-center justify-between gap-2 py-2">
          <span className="text-xs text-muted-foreground">
            所选版本：{selectedVersion?.version_label || "未选择"} · 下载已发布的原目录快照
          </span>
          <Button size="sm" variant="outline" onClick={handleDownloadBundle}
            disabled={downloadingBundle || !selectedVersion?.snapshot_digest}
            title={selectedVersion?.snapshot_digest ? "仅下载所选版本，不包含未保存修改" : "请先发布此版本以生成原目录快照"}>
            {downloadingBundle ? <Loader2 className="mr-1 h-3 w-3 animate-spin" /> : <Download className="mr-1 h-3 w-3" />}
            下载目录包
          </Button>
        </div>
      ) : null}
      {/* 参考文档 (KB bindings + bundle references) */}
      <ResourceSection
        icon={FileText}
        title="参考文档"
        count={totalRefCount}
        action={
          <Button
            size="sm"
            variant="ghost"
            className="h-7 px-2 text-xs"
            onClick={() => openPicker("reference")}
          >
            <Plus className="h-3 w-3 mr-1" />
            添加
          </Button>
        }
      >
        {!bindingsQ.loading && !bindingsQ.error ? <p role="status" data-testid="skill-bound-reference-count" className="text-xs text-muted-foreground">已绑定 {refDocs.filter(b => b.enabled).length} 份</p> : null}
        {bindingsQ.loading
          ? renderLoading()
          : bindingsQ.error
            ? renderError(bindingsQ.error, loadBindings)
            : totalRefCount === 0
              ? bundleDiagnostic || renderEmpty("暂无参考文档")
              : <>
                  {bundleDiagnostic}
                  {refDocs.map(renderBindingRow)}
                  {bundleRefFiles.map((file) =>
                    renderBundleFileRow(file, { keyPrefix: "bundle-ref", showBundleBadge: true })
                  )}
                </>
        }
      </ResourceSection>

      {/* 数据表 */}
      <ResourceSection
        icon={Table2}
        title="数据表"
        count={tablesQ.data?.length ?? 0}
        badge={
          dataSourceActive ? (
            <Badge variant="outline" className="text-[10px] px-1.5 py-0 ml-1">
              当前草稿声明需要 data_source
            </Badge>
          ) : null
        }
        action={
          <div className="flex items-center gap-1">
            <Button
              size="sm"
              variant="ghost"
              className="h-7 px-2 text-xs"
              onClick={() => void loadTables()}
            >
              <RefreshCw className="h-3 w-3 mr-1" />
              刷新
            </Button>
            <Link
              href="/library"
              className="inline-flex h-7 items-center rounded-md px-2 text-xs text-muted-foreground hover:bg-accent hover:text-foreground"
            >
              去资料库
            </Link>
          </div>
        }
      >
        {tablesQ.loading ? (
          renderLoading()
        ) : tablesQ.error ? (
          renderError(tablesQ.error, loadTables)
        ) : !tablesQ.data || tablesQ.data.length === 0 ? (
          <div className="space-y-3 py-2">
            {dataSourceActive ? (
              <div className="rounded-xl border border-warning-border bg-warning-bg px-3 py-3 text-xs leading-5 text-warning-fg">
                当前草稿已经声明需要 `data_source`，但这个能力还没有可用的数据表。
                普通编辑器目前只展示已导入结果，不直接负责 CSV/XLSX 的建表导入；请先通过专用导入流程准备数据源，再回到这里确认表已生成。
              </div>
            ) : (
              <div className="rounded-xl border border-dashed border-border px-3 py-3 text-xs leading-5 text-muted-foreground">
                当前没有已导入的数据表。普通编辑器会展示 Skill 现有的 `data_source` 建表结果；如果后续启用数据表依赖，可以先在资料库准备文件，再走专用导入流程。
              </div>
            )}
          </div>
        ) : (
          <div className="space-y-3 py-2">
            <div className="rounded-xl border border-faint bg-secondary px-3 py-3 text-xs leading-5 text-muted-foreground">
              这些数据表会在运行时作为 `data_source` 提供给当前 Skill。病例与通用运行路径都会消费 Skill 已绑定的数据表；当前编辑器仍以查看和确认导入结果为主。
            </div>
            <div className="space-y-1">
              {tablesQ.data.map((table) => {
                const cols = parseColumnNames(table.column_names);
                return (
                  <div
                    key={table.table_id}
                    className="flex flex-wrap items-center gap-x-2 gap-y-0.5 px-2 py-1.5 text-sm"
                  >
                    <span
                      className="truncate min-w-0 flex-1"
                      title={table.original_name}
                    >
                      {table.original_name}
                    </span>
                    {table.sheet_name && (
                      <Badge
                        variant="outline"
                        className="text-[10px] px-1.5 py-0 flex-shrink-0"
                      >
                        Sheet: {table.sheet_name}
                      </Badge>
                    )}
                    <span
                      className="text-muted-foreground text-xs min-w-0 break-all"
                      title={table.pg_table_name}
                    >
                      → {table.pg_table_name} ({table.row_count}行,{" "}
                      {cols.length}列)
                    </span>
                  </div>
                );
              })}
            </div>
          </div>
        )}
      </ResourceSection>

      {/* 样例文件 (KB bindings + bundle assets) */}
      <ResourceSection
        icon={Paperclip}
        title="样例文件"
        count={totalSampleCount}
        action={
          <Button
            size="sm"
            variant="ghost"
            className="h-7 px-2 text-xs"
            onClick={() => openPicker("sample")}
          >
            <Plus className="h-3 w-3 mr-1" />
            添加
          </Button>
        }
      >
        {bindingsQ.loading
          ? renderLoading()
          : bindingsQ.error
            ? renderError(bindingsQ.error, loadBindings)
            : totalSampleCount === 0
              ? bundleDiagnostic || renderEmpty("暂无样例文件")
              : <>
                  {bundleDiagnostic}
                  {sampleFiles.map(renderBindingRow)}
                  {bundleAssetFiles.map((file) =>
                    renderBundleFileRow(file, { keyPrefix: "bundle-asset", showBundleBadge: true })
                  )}
                </>
        }
      </ResourceSection>

      {/* 根目录附加文件 — general_flexible bundles only */}
      {isGeneralFlexible && bundleRootFiles.length > 0 && (
        <ResourceSection
          icon={FileText}
          title="附加文件"
          count={bundleRootFiles.length}
          badge={<Badge variant="outline" className="text-[10px] px-1.5 py-0 ml-1">bundle 根目录</Badge>}
        >
          {bundleRootFiles.map((file) =>
            renderBundleFileRow(file, { keyPrefix: "bundle-root", showBundleBadge: false })
          )}
        </ResourceSection>
      )}

      {/* 脚本 — general_flexible only */}
      {isGeneralFlexible && (
        <ResourceSection
          icon={FileCode2}
          title="脚本"
          count={scriptsQ.data?.scripts.length ?? 0}
          badge={
            scriptsQ.error !== "NO_PUBLISHED_VERSION" &&
            scriptsQ.data ? (
              <Badge
                variant="outline"
                className="text-[10px] px-1.5 py-0 ml-1"
              >
                已发布版本
              </Badge>
            ) : null
          }
          action={
            <div>
              <input
                ref={fileInputRef}
                type="file"
                accept=".py,.sh,.js,.mjs"
                className="hidden"
                onChange={handleUploadScript}
              />
              <Button
                size="sm"
                variant="ghost"
                className="h-7 px-2 text-xs"
                disabled={
                  scriptsQ.error === "NO_PUBLISHED_VERSION" ||
                  (scriptsQ.data?.total ?? 0) >= 20
                }
                onClick={() => fileInputRef.current?.click()}
              >
                <Upload className="h-3 w-3 mr-1" />
                上传
              </Button>
            </div>
          }
        >
          {scriptsQ.loading ? (
            renderLoading()
          ) : scriptsQ.error === "NO_PUBLISHED_VERSION" ? (
            <p className="text-sm text-muted-foreground py-3 px-2">
              暂无已发布版本，请先发布后再管理脚本
            </p>
          ) : scriptsQ.error ? (
            renderError(scriptsQ.error, loadScripts)
          ) : !scriptsQ.data || scriptsQ.data.scripts.length === 0 ? (
            scriptDiagnostic || renderEmpty("暂无脚本")
          ) : (
            <>
              {scriptDiagnostic}
              {scriptsQ.data.scripts.map((script) => (
                <div
                  key={script.filename}
                  className="flex items-center justify-between gap-2 px-2 py-1.5 rounded-md hover:bg-secondary group"
                >
                  <div className="flex items-center gap-2">
                    <span className="text-sm">{script.filename}</span>
                    <span className="text-xs text-muted-foreground">
                      ({formatSize(script.size_bytes)}, {script.extension})
                    </span>
                  </div>
                  <div className="flex items-center gap-0.5 opacity-0 group-hover:opacity-100">
                    <Button
                      size="sm"
                      variant="ghost"
                      className="h-6 w-6 p-0"
                      onClick={() => handleViewScript(script.filename)}
                    >
                      <Eye className="h-3 w-3 text-muted-foreground" />
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      className="h-6 w-6 p-0"
                      onClick={() => handleDeleteScript(script.filename)}
                    >
                      <Trash2 className="h-3 w-3 text-muted-foreground" />
                    </Button>
                  </div>
                </div>
              ))}
            </>
          )}
        </ResourceSection>
      )}

      {/* File Binding Picker */}
      <FileBindingPicker
        open={pickerOpen}
        onClose={() => setPickerOpen(false)}
        onSelect={handleBindFile}
        boundFileIds={boundFileIds}
        boundDocumentIds={boundDocumentIds}
        bindingRole={pickerRole}
        skillId={skillId}
        onSelectKbDocument={handleBindKbDocument}
      />

      {/* Script Viewer Dialog */}
      <Dialog
        open={!!viewScript}
        onOpenChange={(v) => !v && setViewScript(null)}
      >
        <DialogContent className="max-w-2xl max-h-[80vh]">
          <DialogHeader>
            <DialogTitle>{viewScript?.filename}</DialogTitle>
          </DialogHeader>
          <pre className="bg-secondary rounded-md p-4 text-sm overflow-auto max-h-[60vh] whitespace-pre-wrap font-mono">
            {viewScript?.content}
          </pre>
        </DialogContent>
      </Dialog>
      {/* Bundle File Viewer Dialog */}
      <Dialog
        open={!!viewBundleFile}
        onOpenChange={(v) => !v && setViewBundleFile(null)}
      >
        <DialogContent className="max-w-2xl max-h-[80vh]">
          <DialogHeader>
            <DialogTitle>{viewBundleFile?.directory}/{viewBundleFile?.filename}</DialogTitle>
          </DialogHeader>
          <pre className="bg-secondary rounded-md p-4 text-sm overflow-auto max-h-[60vh] whitespace-pre-wrap font-mono">
            {viewBundleFile?.content}
          </pre>
        </DialogContent>
      </Dialog>
    </div>
  );
}

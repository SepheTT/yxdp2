"use client";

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
  Eye,
  Upload,
  RefreshCw,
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
} from "@/lib/api";
import type {
  FileBinding,
  SkillScript,
  SkillDataTable,
  SkillBundleFile,
} from "@/lib/api";
import FileBindingPicker from "./FileBindingPicker";

// ─── Types ────────────────────────────────────────────────────────

type SkillResourcePanelProps = {
  skillId: string;
  executionProfile: string | undefined;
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
};

type BundleFilesData = {
  files: SkillBundleFile[];
  total: number;
  published_version_id: string;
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
  executionProfile,
  showToast,
}: SkillResourcePanelProps) {
  const isGeneralFlexible = executionProfile === "general_flexible";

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
    if (isGeneralFlexible) {
      void loadTables();
      void loadScripts();
      void loadBundleFiles();
    }
  }, [loadBindings, loadTables, loadScripts, loadBundleFiles, isGeneralFlexible]);

  // ─── Derived Data ────────────────────────────────────────────

  const { refDocs, sampleFiles } = splitBindingsByRole(bindingsQ.data ?? []);
  const boundFileIds = new Set(
    (bindingsQ.data ?? []).map((b) => b.file_id).filter(Boolean) as string[]
  );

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

  async function handleUnbind(bindingId: string) {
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
        <Loader2 className="h-4 w-4 animate-spin text-zinc-400" />
      </div>
    );
  }

  function renderError(message: string, onRetry: () => void) {
    return (
      <div className="text-center py-4 space-y-2">
        <p className="text-sm text-red-500">{message}</p>
        <Button size="sm" variant="outline" onClick={onRetry}>
          <RefreshCw className="h-3 w-3 mr-1" />
          重试
        </Button>
      </div>
    );
  }

  function renderEmpty(text: string) {
    return (
      <p className="text-sm text-zinc-400 py-3 px-2">{text}</p>
    );
  }

  function renderBindingRow(binding: FileBinding) {
    const name =
      binding.file_name || binding.doc_title || binding.doc_id.slice(0, 8);
    const isLegacy = !binding.file_id;

    return (
      <div
        key={binding.binding_id}
        className="flex items-center justify-between gap-2 px-2 py-1.5 rounded-md hover:bg-zinc-50 group"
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
          <Trash2 className="h-3 w-3 text-zinc-400" />
        </Button>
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
          <CollapsibleTrigger className="flex items-center gap-1.5 text-sm font-medium hover:text-zinc-900">
            {open ? (
              <ChevronDown className="h-3.5 w-3.5 text-zinc-400" />
            ) : (
              <ChevronRight className="h-3.5 w-3.5 text-zinc-400" />
            )}
            <Icon className="h-4 w-4 text-zinc-500" />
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

  // ─── Main Render ─────────────────────────────────────────────

  return (
    <div className="space-y-1">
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
        {bindingsQ.loading
          ? renderLoading()
          : bindingsQ.error
            ? renderError(bindingsQ.error, loadBindings)
            : totalRefCount === 0
              ? renderEmpty("暂无参考文档")
              : <>
                  {refDocs.map(renderBindingRow)}
                  {bundleRefFiles.map((file) => (
                    <div
                      key={`bundle-ref-${file.filename}`}
                      className="flex items-center justify-between gap-2 px-2 py-1.5 rounded-md hover:bg-zinc-50 group"
                    >
                      <div className="flex items-center gap-2">
                        <FileText className="h-3.5 w-3.5 text-zinc-400" />
                        <span className="text-sm">{file.filename}</span>
                        <span className="text-xs text-zinc-400">({formatSize(file.size_bytes)})</span>
                        <Badge variant="outline" className="text-[10px] px-1 py-0">bundle</Badge>
                      </div>
                      <div className="flex items-center gap-0.5 opacity-0 group-hover:opacity-100">
                        <Button size="sm" variant="ghost" className="h-6 w-6 p-0"
                          onClick={() => handleViewBundleFile(file.directory, file.filename)}>
                          <Eye className="h-3 w-3 text-zinc-400" />
                        </Button>
                      </div>
                    </div>
                  ))}
                </>
        }
      </ResourceSection>

      {/* 数据表 — general_flexible only */}
      {isGeneralFlexible && (
        <ResourceSection
          icon={Table2}
          title="数据表"
          count={tablesQ.data?.length ?? 0}
        >
          {tablesQ.loading
            ? renderLoading()
            : tablesQ.error
              ? renderError(tablesQ.error, loadTables)
              : !tablesQ.data || tablesQ.data.length === 0
                ? renderEmpty("暂无数据表")
                : tablesQ.data.map((table) => {
                    const cols = parseColumnNames(table.column_names);
                    return (
                      <div
                        key={table.table_id}
                        className="flex items-center gap-2 px-2 py-1.5 text-sm"
                      >
                        <span className="truncate">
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
                        <span className="text-zinc-400 text-xs flex-shrink-0">
                          → {table.pg_table_name} ({table.row_count}行,{" "}
                          {cols.length}列)
                        </span>
                      </div>
                    );
                  })}
        </ResourceSection>
      )}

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
              ? renderEmpty("暂无样例文件")
              : <>
                  {sampleFiles.map(renderBindingRow)}
                  {bundleAssetFiles.map((file) => (
                    <div
                      key={`bundle-asset-${file.filename}`}
                      className="flex items-center justify-between gap-2 px-2 py-1.5 rounded-md hover:bg-zinc-50 group"
                    >
                      <div className="flex items-center gap-2">
                        <FileText className="h-3.5 w-3.5 text-zinc-400" />
                        <span className="text-sm">{file.filename}</span>
                        <span className="text-xs text-zinc-400">({formatSize(file.size_bytes)})</span>
                        <Badge variant="outline" className="text-[10px] px-1 py-0">bundle</Badge>
                      </div>
                      <div className="flex items-center gap-0.5 opacity-0 group-hover:opacity-100">
                        <Button size="sm" variant="ghost" className="h-6 w-6 p-0"
                          onClick={() => handleViewBundleFile(file.directory, file.filename)}>
                          <Eye className="h-3 w-3 text-zinc-400" />
                        </Button>
                      </div>
                    </div>
                  ))}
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
          {bundleRootFiles.map((file) => (
            <div
              key={`bundle-root-${file.filename}`}
              className="flex items-center justify-between gap-2 px-2 py-1.5 rounded-md hover:bg-zinc-50 group"
            >
              <div className="flex items-center gap-2">
                <FileText className="h-3.5 w-3.5 text-zinc-400" />
                <span className="text-sm">{file.filename}</span>
                <span className="text-xs text-zinc-400">({formatSize(file.size_bytes)})</span>
              </div>
              <div className="flex items-center gap-0.5 opacity-0 group-hover:opacity-100">
                <Button size="sm" variant="ghost" className="h-6 w-6 p-0"
                  onClick={() => handleViewBundleFile(file.directory, file.filename)}>
                  <Eye className="h-3 w-3 text-zinc-400" />
                </Button>
              </div>
            </div>
          ))}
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
            <p className="text-sm text-zinc-400 py-3 px-2">
              暂无已发布版本，请先发布后再管理脚本
            </p>
          ) : scriptsQ.error ? (
            renderError(scriptsQ.error, loadScripts)
          ) : !scriptsQ.data || scriptsQ.data.scripts.length === 0 ? (
            renderEmpty("暂无脚本")
          ) : (
            scriptsQ.data.scripts.map((script) => (
              <div
                key={script.filename}
                className="flex items-center justify-between gap-2 px-2 py-1.5 rounded-md hover:bg-zinc-50 group"
              >
                <div className="flex items-center gap-2">
                  <span className="text-sm">{script.filename}</span>
                  <span className="text-xs text-zinc-400">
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
                    <Eye className="h-3 w-3 text-zinc-400" />
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    className="h-6 w-6 p-0"
                    onClick={() => handleDeleteScript(script.filename)}
                  >
                    <Trash2 className="h-3 w-3 text-zinc-400" />
                  </Button>
                </div>
              </div>
            ))
          )}
        </ResourceSection>
      )}

      {/* File Binding Picker */}
      <FileBindingPicker
        open={pickerOpen}
        onClose={() => setPickerOpen(false)}
        onSelect={handleBindFile}
        boundFileIds={boundFileIds}
        bindingRole={pickerRole}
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
          <pre className="bg-zinc-50 rounded-md p-4 text-sm overflow-auto max-h-[60vh] whitespace-pre-wrap font-mono">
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
          <pre className="bg-zinc-50 rounded-md p-4 text-sm overflow-auto max-h-[60vh] whitespace-pre-wrap font-mono">
            {viewBundleFile?.content}
          </pre>
        </DialogContent>
      </Dialog>
    </div>
  );
}

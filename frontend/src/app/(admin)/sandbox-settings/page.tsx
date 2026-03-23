"use client";

import { useEffect, useState, useCallback, useRef } from "react";
import {
  type SandboxPackagesState,
  type SandboxBuildJob,
  getSandboxPackages,
  updateSandboxPackages,
  triggerSandboxRebuild,
  triggerSandboxRollback,
  getSandboxBuildLog,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import {
  Loader2,
  Plus,
  Trash2,
  RefreshCw,
  RotateCcw,
  ChevronDown,
  ChevronRight,
  AlertTriangle,
  CheckCircle2,
  XCircle,
  Clock,
  Package,
} from "lucide-react";
import { toast } from "sonner";

// ── Status helpers ──────────────────────────────────────────────

function StatusIcon({ status }: { status: string }) {
  switch (status) {
    case "ready":
      return <CheckCircle2 className="h-4 w-4 text-emerald-600" />;
    case "failed":
      return <XCircle className="h-4 w-4 text-red-600" />;
    case "building":
    case "queued":
      return <Loader2 className="h-4 w-4 animate-spin text-amber-600" />;
    default:
      return <Clock className="h-4 w-4 text-muted-foreground" />;
  }
}

function statusLabel(status: string): string {
  const map: Record<string, string> = {
    ready: "就绪",
    failed: "失败",
    building: "构建中",
    queued: "排队中",
  };
  return map[status] || status;
}

function formatTime(value?: string | null): string {
  if (!value) return "-";
  try {
    return new Date(value).toLocaleString("zh-CN", { hour12: false });
  } catch {
    return value;
  }
}

// ── Package list component with delete confirmation ─────────────

function PackageList({
  packages,
  onRemove,
  emptyText,
}: {
  packages: string[];
  onRemove: (name: string) => void;
  emptyText: string;
}) {
  if (packages.length === 0) {
    return (
      <div className="py-6 text-center text-sm text-muted-foreground">{emptyText}</div>
    );
  }
  return (
    <div className="divide-y divide-border rounded-lg border border-border">
      {packages.map((pkg) => (
        <div
          key={pkg}
          className="flex items-center justify-between px-3 py-2"
        >
          <div className="flex items-center gap-2">
            <Package className="h-4 w-4 text-muted-foreground" />
            <code className="text-sm font-mono">{pkg}</code>
          </div>
          <AlertDialog>
            <AlertDialogTrigger asChild>
              <Button
                variant="ghost"
                size="sm"
                className="h-7 w-7 p-0 text-muted-foreground hover:text-destructive"
              >
                <Trash2 className="h-3.5 w-3.5" />
              </Button>
            </AlertDialogTrigger>
            <AlertDialogContent>
              <AlertDialogHeader>
                <AlertDialogTitle>确认移除</AlertDialogTitle>
                <AlertDialogDescription>
                  确定要移除 <code className="font-mono font-semibold">{pkg}</code> 吗？移除后需要重新保存并重建镜像才会生效。
                </AlertDialogDescription>
              </AlertDialogHeader>
              <AlertDialogFooter>
                <AlertDialogCancel>取消</AlertDialogCancel>
                <AlertDialogAction onClick={() => onRemove(pkg)}>
                  移除
                </AlertDialogAction>
              </AlertDialogFooter>
            </AlertDialogContent>
          </AlertDialog>
        </div>
      ))}
    </div>
  );
}

// ── Add package input ───────────────────────────────────────────

function AddPackageInput({
  placeholder,
  onAdd,
}: {
  placeholder: string;
  onAdd: (name: string) => void;
}) {
  const [value, setValue] = useState("");

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "Enter" && value.trim()) {
      e.preventDefault();
      onAdd(value.trim());
      setValue("");
    }
  };

  return (
    <div className="flex items-center gap-2">
      <Input
        value={value}
        onChange={(e) => setValue(e.target.value)}
        onKeyDown={handleKeyDown}
        placeholder={placeholder}
        className="h-8 w-56 font-mono text-sm"
      />
      <Button
        variant="outline"
        size="sm"
        className="h-8"
        disabled={!value.trim()}
        onClick={() => {
          if (value.trim()) {
            onAdd(value.trim());
            setValue("");
          }
        }}
      >
        <Plus className="mr-1 h-3 w-3" />
        添加
      </Button>
    </div>
  );
}

// ── Main page ───────────────────────────────────────────────────

export default function SandboxSettingsPage() {
  const [state, setState] = useState<SandboxPackagesState | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [building, setBuilding] = useState(false);

  // Local editable state
  const [pyPackages, setPyPackages] = useState<string[]>([]);
  const [npmPackages, setNpmPackages] = useState<string[]>([]);
  const [localDirty, setLocalDirty] = useState(false);

  // Build log
  const [logExpanded, setLogExpanded] = useState(false);
  const [logContent, setLogContent] = useState<string | null>(null);
  const [logLoading, setLogLoading] = useState(false);

  // Polling ref
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const load = useCallback(async () => {
    try {
      const data = await getSandboxPackages();
      setState(data);
      setLoadError(null);
      // Sync local state from desired (only if no unsaved local edits)
      if (!localDirty && data.desired) {
        setPyPackages(data.desired.python);
        setNpmPackages(data.desired.npm);
      }
    } catch (err: any) {
      const msg = err?.message || "加载沙箱配置失败";
      setLoadError(msg);
      toast.error(msg);
    } finally {
      setLoading(false);
    }
  }, [localDirty]);

  // Initial load
  useEffect(() => {
    load();
  }, [load]);

  // Poll while building
  useEffect(() => {
    const isBuilding =
      state?.current_job?.status === "building" ||
      state?.current_job?.status === "queued";
    if (isBuilding && !pollRef.current) {
      pollRef.current = setInterval(() => {
        load();
      }, 3000);
    }
    if (!isBuilding && pollRef.current) {
      clearInterval(pollRef.current);
      pollRef.current = null;
    }
    return () => {
      if (pollRef.current) clearInterval(pollRef.current);
    };
  }, [state?.current_job?.status, load]);

  // ── Handlers ────────────────────────────────────────────────

  const handleSave = async () => {
    setSaving(true);
    try {
      const result = await updateSandboxPackages(pyPackages, npmPackages);
      toast.success("包列表已保存");
      setLocalDirty(false);
      await load();
    } catch (err: any) {
      toast.error(err?.message || "保存失败");
    } finally {
      setSaving(false);
    }
  };

  const handleRebuild = async () => {
    setBuilding(true);
    try {
      const result = await triggerSandboxRebuild();
      toast.success(`构建任务已创建: ${result.build_id}`);
      await load();
    } catch (err: any) {
      toast.error(err?.message || "触发构建失败");
    } finally {
      setBuilding(false);
    }
  };

  const handleRollback = async (buildId: string) => {
    try {
      await triggerSandboxRollback(buildId);
      toast.success("回滚成功");
      await load();
    } catch (err: any) {
      toast.error(err?.message || "回滚失败");
    }
  };

  const handleLoadLog = async (buildId: string) => {
    setLogLoading(true);
    try {
      const log = await getSandboxBuildLog(buildId);
      setLogContent(log);
      setLogExpanded(true);
    } catch {
      toast.error("加载构建日志失败");
    } finally {
      setLogLoading(false);
    }
  };

  const addPyPkg = (name: string) => {
    if (!pyPackages.includes(name)) {
      setPyPackages([...pyPackages, name]);
      setLocalDirty(true);
    }
  };
  const removePyPkg = (name: string) => {
    setPyPackages(pyPackages.filter((p) => p !== name));
    setLocalDirty(true);
  };
  const addNpmPkg = (name: string) => {
    if (!npmPackages.includes(name)) {
      setNpmPackages([...npmPackages, name]);
      setLocalDirty(true);
    }
  };
  const removeNpmPkg = (name: string) => {
    setNpmPackages(npmPackages.filter((p) => p !== name));
    setLocalDirty(true);
  };

  // ── Render ──────────────────────────────────────────────────

  if (loading) {
    return (
      <>
        <Header fixed breadcrumbs={[{ label: "沙箱环境管理" }]} />
        <Main>
          <div className="mx-auto max-w-5xl space-y-4">
            <Skeleton className="h-24 w-full" />
            <Skeleton className="h-48 w-full" />
          </div>
        </Main>
      </>
    );
  }

  if (!state) {
    return (
      <>
        <Header fixed breadcrumbs={[{ label: "沙箱环境管理" }]} />
        <Main>
          <div className="mx-auto max-w-5xl">
            <div className="rounded-lg border border-red-200 bg-red-50 p-4 text-sm text-red-800 dark:border-red-900 dark:bg-red-950/30 dark:text-red-200">
              <XCircle className="mb-1 mr-2 inline-block h-4 w-4" />
              {loadError || "无法加载沙箱配置"}
              <Button variant="outline" size="sm" className="ml-4" onClick={() => { setLoading(true); load(); }}>
                重试
              </Button>
            </div>
          </div>
        </Main>
      </>
    );
  }

  const isBuildActive =
    state.current_job?.status === "building" ||
    state.current_job?.status === "queued";

  const successfulBuilds = state.build_history.filter(
    (b) => b.status === "ready" && b.action_type === "build"
  );

  return (
    <>
      <Header fixed breadcrumbs={[{ label: "沙箱环境管理" }]} />
      <Main>
        <div className="mx-auto max-w-5xl space-y-6">
          <section className="rounded-[28px] border border-border/70 bg-[radial-gradient(circle_at_top_left,rgba(245,158,11,0.14),transparent_36%),linear-gradient(135deg,hsl(var(--card)),hsl(var(--muted)))] px-6 py-6 shadow-sm">
            <div className="grid gap-5 lg:grid-cols-[1.15fr_0.85fr] lg:items-end">
              <div className="space-y-4">
                <div className="flex flex-wrap gap-2">
                  <Badge variant="outline" className="bg-background/70">Sandbox Runtime</Badge>
                  <Badge variant={state.management_enabled ? "success" : "secondary"} className="bg-background/80">
                    {state.management_enabled ? "Docker 后端可管理" : `后端 ${state.backend}`}
                  </Badge>
                  {state.packages_dirty ? (
                    <Badge variant="warning" className="bg-background/80">
                      需要重建
                    </Badge>
                  ) : null}
                </div>
                <div className="space-y-2">
                  <h1 className="text-3xl font-semibold tracking-tight text-foreground">沙箱环境管理</h1>
                  <p className="max-w-2xl text-sm leading-6 text-muted-foreground">
                    管理 Python / npm 包列表、触发镜像重建，并查看构建历史与日志。
                  </p>
                </div>
                <div className="flex flex-wrap gap-2 text-xs text-muted-foreground">
                  <Badge variant="secondary" className="bg-background/80">Python 包 {pyPackages.length} 个</Badge>
                  <Badge variant="secondary" className="bg-background/80">npm 包 {npmPackages.length} 个</Badge>
                  <Badge variant="secondary" className="bg-background/80">构建历史 {state.build_history.length} 条</Badge>
                </div>
              </div>

              <div className="grid gap-3 sm:grid-cols-3">
                <div className="rounded-2xl border border-border/70 bg-background/80 px-4 py-4 shadow-sm">
                  <div className="text-xs font-medium tracking-wide text-muted-foreground">当前镜像</div>
                  <div className="mt-2 text-sm font-semibold tracking-tight text-foreground break-all">
                    {state.active?.image_tag || "skill-runtime:latest"}
                  </div>
                  <div className="mt-1 text-xs text-muted-foreground">正在被调度器使用的镜像标签。</div>
                </div>
                <div className="rounded-2xl border border-border/70 bg-background/80 px-4 py-4 shadow-sm">
                  <div className="text-xs font-medium tracking-wide text-muted-foreground">构建状态</div>
                  <div className="mt-2 text-lg font-semibold tracking-tight text-foreground">
                    {isBuildActive ? statusLabel(state.current_job?.status || "building") : "空闲"}
                  </div>
                  <div className="mt-1 text-xs text-muted-foreground">构建中会自动轮询刷新状态。</div>
                </div>
                <div className="rounded-2xl border border-success-border/60 bg-success-bg/60 px-4 py-4 shadow-sm">
                  <div className="text-xs font-medium tracking-wide text-muted-foreground">可回滚版本</div>
                  <div className="mt-2 text-2xl font-semibold tracking-tight text-foreground">{successfulBuilds.length}</div>
                  <div className="mt-1 text-xs text-muted-foreground">已成功完成的历史 build 数量。</div>
                </div>
              </div>
            </div>
          </section>

          {/* Management disabled warning */}
          {!state.management_enabled && (
            <div className="rounded-lg border border-amber-200 bg-amber-50 p-4 text-sm text-amber-800 dark:border-amber-900 dark:bg-amber-950/30 dark:text-amber-200">
              <AlertTriangle className="mb-1 mr-2 inline-block h-4 w-4" />
              沙箱包管理仅在 Docker 后端下可用。当前后端：
              <code className="ml-1 font-mono">{state.backend}</code>
            </div>
          )}

          {/* Bootstrap required notice */}
          {state.management_enabled && state.bootstrap_required && (
            <div className="rounded-lg border border-blue-200 bg-blue-50 p-4 text-sm text-blue-800 dark:border-blue-900 dark:bg-blue-950/30 dark:text-blue-200">
              <AlertTriangle className="mb-1 mr-2 inline-block h-4 w-4" />
              尚未接管当前运行时镜像。请确认下方包列表后，点击「重建镜像」完成首次接管。
            </div>
          )}

          {/* Current status card */}
          <div className="rounded-lg border border-border p-4">
            <div className="flex items-center justify-between">
              <div className="space-y-1">
                <div className="text-sm font-medium text-muted-foreground">
                  当前镜像状态
                </div>
                <div className="flex items-center gap-2">
                  <code className="text-sm font-mono">
                    {state.active?.image_tag || "skill-runtime:latest"}
                  </code>
                  {state.active ? (
                    <Badge variant="outline" className="gap-1">
                      <CheckCircle2 className="h-3 w-3 text-emerald-600" />
                      就绪
                    </Badge>
                  ) : (
                    <Badge variant="secondary">未接管</Badge>
                  )}
                </div>
                {state.active?.activated_at && (
                  <div className="text-xs text-muted-foreground">
                    激活时间: {formatTime(state.active.activated_at)}
                  </div>
                )}
              </div>

              {/* Dirty indicator */}
              {state.packages_dirty && state.management_enabled && (
                <Badge variant="outline" className="border-amber-300 text-amber-700 dark:text-amber-300">
                  <AlertTriangle className="mr-1 h-3 w-3" />
                  需要重建
                </Badge>
              )}
            </div>

            {/* Build progress */}
            {isBuildActive && state.current_job && (
              <div className="mt-3 flex items-center gap-2 rounded-md bg-muted/50 px-3 py-2 text-sm">
                <Loader2 className="h-4 w-4 animate-spin" />
                <span>
                  {statusLabel(state.current_job.status)}：
                  {state.current_job.build_id}
                </span>
              </div>
            )}
          </div>

          {/* Package lists (editable) — tabbed view */}
          {state.management_enabled && (
            <>
              <Tabs defaultValue="python" className="w-full">
                <TabsList>
                  <TabsTrigger value="python">
                    Python 包
                    <Badge variant="secondary" className="ml-1.5 px-1.5 py-0 text-[10px]">
                      {pyPackages.length}
                    </Badge>
                  </TabsTrigger>
                  <TabsTrigger value="npm">
                    npm 全局包
                    <Badge variant="secondary" className="ml-1.5 px-1.5 py-0 text-[10px]">
                      {npmPackages.length}
                    </Badge>
                  </TabsTrigger>
                </TabsList>

                <TabsContent value="python" className="space-y-3 mt-3">
                  <PackageList
                    packages={pyPackages}
                    onRemove={removePyPkg}
                    emptyText="暂无 Python 包"
                  />
                  <AddPackageInput
                    placeholder="输入包名，如 matplotlib"
                    onAdd={addPyPkg}
                  />
                </TabsContent>

                <TabsContent value="npm" className="space-y-3 mt-3">
                  <PackageList
                    packages={npmPackages}
                    onRemove={removeNpmPkg}
                    emptyText="暂无 npm 全局包"
                  />
                  <AddPackageInput
                    placeholder="输入包名，如 chart.js"
                    onAdd={addNpmPkg}
                  />
                </TabsContent>
              </Tabs>

              {/* Action buttons */}
              <div className="flex items-center gap-3">
                <Button
                  onClick={handleSave}
                  disabled={!localDirty || saving}
                  size="sm"
                >
                  {saving && <Loader2 className="mr-1 h-3 w-3 animate-spin" />}
                  保存修改
                </Button>
                <Button
                  onClick={handleRebuild}
                  disabled={isBuildActive || building || localDirty}
                  variant="outline"
                  size="sm"
                  title={localDirty ? "请先保存修改" : undefined}
                >
                  {building ? (
                    <Loader2 className="mr-1 h-3 w-3 animate-spin" />
                  ) : (
                    <RefreshCw className="mr-1 h-3 w-3" />
                  )}
                  重建镜像
                </Button>
              </div>
            </>
          )}

          {/* Build history */}
          {state.management_enabled && state.build_history.length > 0 && (
            <div className="space-y-3">
              <div className="text-sm font-semibold">构建历史</div>
              <div className="rounded-lg border border-border">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="border-b border-border text-left text-muted-foreground">
                      <th className="px-3 py-2 font-medium">ID</th>
                      <th className="px-3 py-2 font-medium">类型</th>
                      <th className="px-3 py-2 font-medium">状态</th>
                      <th className="px-3 py-2 font-medium">时间</th>
                      <th className="px-3 py-2 font-medium">操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {state.build_history.map((job) => (
                      <tr key={job.build_id} className="border-b border-border last:border-0">
                        <td className="px-3 py-2 font-mono text-xs">
                          {job.build_id.slice(0, 20)}
                        </td>
                        <td className="px-3 py-2">
                          {job.action_type === "rollback" ? "回滚" : "构建"}
                        </td>
                        <td className="px-3 py-2">
                          <span className="inline-flex items-center gap-1">
                            <StatusIcon status={job.status} />
                            {statusLabel(job.status)}
                          </span>
                        </td>
                        <td className="px-3 py-2 text-xs text-muted-foreground">
                          {formatTime(job.finished_at || job.created_at)}
                        </td>
                        <td className="px-3 py-2">
                          <div className="flex items-center gap-1">
                            {job.status === "ready" &&
                              job.action_type === "build" &&
                              job.image_tag !== state.active?.image_tag && (
                                <Button
                                  variant="ghost"
                                  size="sm"
                                  className="h-7 px-2 text-xs"
                                  onClick={() => handleRollback(job.build_id)}
                                  disabled={isBuildActive}
                                >
                                  <RotateCcw className="mr-1 h-3 w-3" />
                                  回滚
                                </Button>
                              )}
                            {job.action_type === "build" && (
                              <Button
                                variant="ghost"
                                size="sm"
                                className="h-7 px-2 text-xs"
                                onClick={() => handleLoadLog(job.build_id)}
                              >
                                日志
                              </Button>
                            )}
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {/* Build log (collapsible) */}
          {logContent !== null && (
            <div className="space-y-2">
              <button
                type="button"
                className="flex items-center gap-1 text-sm font-semibold text-muted-foreground hover:text-foreground"
                onClick={() => setLogExpanded(!logExpanded)}
              >
                {logExpanded ? (
                  <ChevronDown className="h-4 w-4" />
                ) : (
                  <ChevronRight className="h-4 w-4" />
                )}
                构建日志
              </button>
              {logExpanded && (
                <pre className="max-h-96 overflow-auto rounded-lg border border-border bg-muted/30 p-4 text-xs font-mono whitespace-pre-wrap">
                  {logLoading ? "加载中..." : logContent}
                </pre>
              )}
            </div>
          )}
        </div>
      </Main>
    </>
  );
}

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
import { PageHeader } from "@/components/shared/PageHeader";
import { AdminTechnicalDetails } from "@/components/shared/AdminTechnicalDetails";
import { useCanViewTechnicalDetails } from "@/lib/technical-details-access";
import { Alert, AlertDescription } from "@/components/ui/alert";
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
      return <CheckCircle2 className="h-4 w-4 text-success-fg" />;
    case "failed":
      return <XCircle className="h-4 w-4 text-danger-fg" />;
    case "building":
    case "queued":
      return <Loader2 className="h-4 w-4 animate-spin text-warning-fg" />;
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
  const canViewDetails = useCanViewTechnicalDetails();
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
        <Header fixed />
        <Main>
          <div className="mx-auto max-w-5xl space-y-4">
            <PageHeader title="能力运行环境" breadcrumbs={[{ label: "管理中心", href: "/platform-config" }]} />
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
        <Header fixed />
        <Main>
          <div className="mx-auto max-w-5xl space-y-4">
            <PageHeader title="能力运行环境" breadcrumbs={[{ label: "管理中心", href: "/platform-config" }]} />
            <div className="rounded-lg border border-danger-border bg-danger-bg p-4 text-sm text-danger-fg">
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

  return (
    <>
      <Header fixed />
      <Main>
        <div className="mx-auto max-w-5xl space-y-6">
          <PageHeader title="能力运行环境" breadcrumbs={[{ label: "管理中心", href: "/platform-config" }]} />
          <Alert className="border-warning-border bg-warning-bg text-warning-fg">
            <AlertTriangle className="h-4 w-4" />
            <AlertDescription>
              保存和重建会影响后续能力的运行环境。
            </AlertDescription>
          </Alert>
          <section className="space-y-3 rounded-lg border border-border bg-card p-4">
            {isBuildActive && state.current_job ? (
              <div role="status" className="flex items-center gap-2">
                <Loader2 className="size-4 animate-spin" />
                {statusLabel(state.current_job.status)}
              </div>
            ) : !state.management_enabled ? (
              <p className="text-sm text-warning-fg">当前环境无法在此管理依赖，请联系运维。</p>
            ) : state.bootstrap_required ? (
              <p className="text-sm text-muted-foreground">首次使用前，请确认下方的依赖，再选择「重建镜像」。</p>
            ) : state.current_job?.status === "failed" ? (
              <p className="text-sm text-warning-fg">最近一次构建未完成，请查看构建记录后重试。</p>
            ) : state.packages_dirty ? (
              <p className="text-sm text-warning-fg">配置有变化，需要重建运行环境。</p>
            ) : state.active ? (
              <p className="text-sm">运行环境已就绪。</p>
            ) : (
              <p className="text-sm text-muted-foreground">运行环境尚未就绪，请检查配置。</p>
            )}
            <AdminTechnicalDetails>{() => <div className="break-all">
              <p>当前镜像 {state.active?.image_tag || "skill-runtime:latest"}</p>
              <p>后端 {state.backend}</p>
              {state.current_job && <p>构建编号 {state.current_job.build_id}</p>}
              {state.active?.activated_at && <p>启用时间 {formatTime(state.active.activated_at)}</p>}
            </div>}</AdminTechnicalDetails>
          </section>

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
                      <th className="px-3 py-2 font-medium">类型</th>
                      <th className="px-3 py-2 font-medium">状态</th>
                      <th className="px-3 py-2 font-medium">时间</th>
                      <th className="px-3 py-2 font-medium">操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {state.build_history.map((job) => (
                      <tr key={job.build_id} className="border-b border-border last:border-0">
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
                          <AdminTechnicalDetails>{() => <p className="break-all">{job.build_id} · {job.image_tag}</p>}</AdminTechnicalDetails>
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
                            {canViewDetails && job.action_type === "build" && (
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
          {canViewDetails && logContent !== null && (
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
                <pre className="max-h-96 overflow-auto rounded-lg border border-border bg-secondary p-4 text-xs font-mono whitespace-pre-wrap">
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

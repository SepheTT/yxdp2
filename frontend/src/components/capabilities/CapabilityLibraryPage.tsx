"use client";

import Link from "next/link";
import { Fragment, type FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import {
  Archive,
  BarChart3,
  BookOpen,
  Boxes,
  ChevronLeft,
  ChevronRight,
  ClipboardCheck,
  Eye,
  HeartPulse,
  Lock,
  MoreHorizontal,
  PackageX,
  Pencil,
  PenLine,
  Pill,
  Play,
  RotateCcw,
  Search,
  Share2,
  Sparkles,
  Store,
  Trash2,
  Workflow,
  Wrench,
  type LucideIcon,
} from "lucide-react";
import { toast } from "sonner";

import {
  ApiRequestError,
  type CapabilityLibraryItem,
  type CapabilityLibraryResult,
  type CapabilityPresentation,
  type CapabilityRelation,
  type LaunchContract,
  type PreferredEntryShell,
  type SkillLifecycleImpact,
  archiveSkill,
  deleteSkill,
  getFeatureFlagsResult,
  getSkillLifecycleImpact,
  listCapabilityLibrary,
  restoreSkill,
  setSkillVisibility,
  uninstallMarketSkill,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import {
  CATEGORY_OPTIONS,
  // Still load-bearing after the duplicated Select was removed: the 当前筛选
  // status badge resolves the active presentation's label from this list.
  PRESENTATION_OPTIONS,
  RELATION_OPTIONS,
  capabilityCategoryLabel,
  capabilityCurrentHref,
  capabilityUnavailableLabel,
  parseCapabilityPage,
  parseCapabilityPresentation,
  parseCapabilityRelation,
} from "@/lib/capability-library-presenter";
import { getSkillPrimaryRunHref } from "@/lib/skill-launch";
import { getPageScrollTop, scrollPageTo } from "@/lib/page-scroll";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { EmptyState } from "@/components/shared/EmptyState";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";

type LifecycleAction = "archive" | "restore" | "delete" | "uninstall";

type PendingLifecycleOp = {
  action: LifecycleAction;
  skillId: string;
  skillName: string;
  installId?: string;
  impact?: SkillLifecycleImpact | null;
  loadingImpact: boolean;
};

const ACTION_LABELS: Record<LifecycleAction, { title: string; verb: string }> = {
  archive: { title: "归档能力", verb: "归档" },
  restore: { title: "恢复能力", verb: "恢复" },
  delete: { title: "永久删除能力", verb: "删除" },
  uninstall: { title: "卸载能力", verb: "卸载" },
};

// Capability governance entries that used to live in the management directory.
// They are named for what an administrator does here, not for the technical
// route, and they are deliberately independent of skill_studio /
// agent_catalog_v1 so that turning those flags off cannot orphan them.
const CAPABILITY_MANAGEMENT_SECTIONS: { label: string; items: { label: string; href: string; flag?: "product_registry_v1" }[] }[] = [
  {
    label: "管理与交付",
    items: [
      { label: "能力管理", href: "/skills" },
      { label: "市场管理", href: "/admin-market" },
      { label: "能力资产", href: "/skill-assets" },
      { label: "能力包", href: "/skill-packages" },
      { label: "发布中心", href: "/releases" },
      { label: "沙箱测试", href: "/sandbox" },
    ],
  },
  {
    label: "诊断与高级治理",
    items: [
      { label: "曝光诊断", href: "/skills/agent-exposure" },
      { label: "类型治理", href: "/skills/type-registry" },
      { label: "能力目录", href: "/skills/capability-catalog" },
      { label: "临床方法创建", href: "/skills/nl-author" },
      { label: "能力矩阵", href: "/skill-platform/capabilities", flag: "product_registry_v1" },
    ],
  },
];

/**
 * Admin-only header entry for the capability governance pages that the
 * management directory no longer lists. Named 能力管理工具 to stay distinct from
 * the /skill-studio 能力治理 button, which points at /skills/capability-catalog.
 */
export function CapabilityManagementToolsMenu({
  role,
  productRegistryEnabled,
}: {
  role?: string;
  productRegistryEnabled: boolean;
}) {
  if (role !== "admin") return null;
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="outline" aria-label="能力管理工具">
          <Wrench className="size-4" aria-hidden="true" />
          能力管理工具
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" aria-label="能力管理工具菜单">
        {CAPABILITY_MANAGEMENT_SECTIONS.map((section, index) => {
          const items = section.items.filter((item) => item.flag !== "product_registry_v1" || productRegistryEnabled);
          if (items.length === 0) return null;
          return (
            <Fragment key={section.label}>
              {index > 0 ? <DropdownMenuSeparator /> : null}
              <DropdownMenuLabel>{section.label}</DropdownMenuLabel>
              {items.map((item) => (
                <DropdownMenuItem key={item.href} asChild>
                  <Link href={item.href}>{item.label}</Link>
                </DropdownMenuItem>
              ))}
            </Fragment>
          );
        })}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

// Deterministic 类别 → 图标 + 语义色 mapping. The key is the existing
// `display.category` field only (same value set as CATEGORY_OPTIONS); names are
// never inspected and no new data field, dependency or business branch is added.
// Colours reuse the existing semantic tokens and stay small-area per Plan §2.2.
const CATEGORY_VISUALS: Record<string, { Icon: LucideIcon; className: string }> = {
  medication_review: { Icon: Pill, className: "border-border bg-accent text-primary" },
  drug: { Icon: Pill, className: "border-border bg-accent text-primary" },
  clinical_quality: { Icon: ClipboardCheck, className: "border-success-border bg-success-bg text-success-fg" },
  disease: { Icon: HeartPulse, className: "border-danger-border bg-danger-bg text-danger-fg" },
  knowledge_assistance: { Icon: BookOpen, className: "border-info-border bg-info-bg text-info-fg" },
  content_creation: { Icon: PenLine, className: "border-purple-border bg-purple-bg text-purple-fg" },
  data_analysis: { Icon: BarChart3, className: "border-warning-border bg-warning-bg text-warning-fg" },
  workflow_automation: { Icon: Workflow, className: "border-purple-border bg-purple-bg text-purple-fg" },
  general_productivity: { Icon: Sparkles, className: "border-info-border bg-info-bg text-info-fg" },
  general: { Icon: Wrench, className: "border-border bg-accent text-primary" },
  other: { Icon: Boxes, className: "border-border bg-surface-subtle text-muted-foreground" },
};
const UNCATEGORIZED_VISUAL = { Icon: Boxes, className: "border-border bg-surface-subtle text-muted-foreground" };

function capabilityCategoryVisual(category?: string | null) {
  return (category ? CATEGORY_VISUALS[category] : undefined) ?? UNCATEGORIZED_VISUAL;
}

function CapabilityCard({
  item,
  returnTo,
  storeScroll,
  onShare,
  onLifecycle,
}: {
  item: CapabilityLibraryItem;
  returnTo: string;
  storeScroll: () => void;
  onShare: (item: CapabilityLibraryItem) => void;
  onLifecycle: (action: LifecycleAction, item: CapabilityLibraryItem) => void;
}) {
  const launchHref = getSkillPrimaryRunHref(
    item.skill_id,
    item.preferred_entry_shell as PreferredEntryShell | null,
    item.launch_contract as LaunchContract,
  );
  const detailHref = item.presentation === "agent" && item.agent_detail_available
    ? `/agents/${encodeURIComponent(item.skill_id)}?returnTo=${encodeURIComponent(returnTo)}`
    : null;
  const hasMenu = item.lifecycle.can_edit
    || item.lifecycle.can_share
    || item.lifecycle.can_archive
    || item.lifecycle.can_delete
    || item.lifecycle.can_uninstall
    || item.lifecycle.status === "archived";
  const { Icon: CategoryIcon, className: categoryClassName } = capabilityCategoryVisual(item.display.category);

  return (
    <Card className="flex min-h-[144px] flex-col gap-3 overflow-hidden rounded-md border-border bg-surface p-4 shadow-sm transition-colors hover:border-loud hover:bg-surface-raised">
      <div className="flex items-start gap-3">
        <div className={`flex size-9 shrink-0 items-center justify-center rounded-md border ${categoryClassName}`}>
          <CategoryIcon className="size-5" aria-hidden="true" />
          {/* The icon carries the category, not the 展示形态; keep 智能体 / 技能
              readable for assistive technology instead of an aria-hidden glyph. */}
          <span className="sr-only">{item.presentation === "agent" ? "智能体" : "技能"}</span>
        </div>
        <h2 className="line-clamp-2 min-w-0 flex-1 pt-0.5 text-card-title">{item.display.name}</h2>
        {/* 32px light-bordered icon buttons on the existing raised surface, no
            elevated shadow; href / handler / accessible name are unchanged. */}
        <div className="flex shrink-0 items-center gap-1.5">
          {item.availability.can_launch ? (
            <Button asChild variant="outline" size="icon" className="size-[32px] rounded-sm text-primary shadow-none hover:border-primary hover:bg-accent hover:text-primary" aria-label="开始使用" title="开始使用">
              <Link href={launchHref} onClick={storeScroll}><Play className="size-4" aria-hidden="true" /></Link>
            </Button>
          ) : (
            <span className="flex items-center gap-1 rounded-sm bg-surface-subtle px-2 py-1 text-caption text-muted-foreground">
              <Lock className="size-3.5 shrink-0" aria-hidden="true" />
              {capabilityUnavailableLabel(item.availability.reason)}
            </span>
          )}
          {detailHref ? (
            <Button asChild variant="outline" size="icon" className="size-[32px] rounded-sm shadow-none" aria-label="查看详情" title="查看详情">
              <Link href={detailHref} onClick={storeScroll}><Eye className="size-4" aria-hidden="true" /></Link>
            </Button>
          ) : null}
          {hasMenu ? (
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button variant="outline" size="icon" className="size-[32px] rounded-sm shadow-none" aria-label={`管理 ${item.display.name}`}><MoreHorizontal className="size-4" aria-hidden="true" /></Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                {item.lifecycle.can_edit ? (
                  <DropdownMenuItem asChild>
                    <Link href={`/skills/${item.skill_id}/edit?returnTo=${encodeURIComponent(returnTo)}`} onClick={storeScroll}>
                      <Pencil className="mr-2 size-4" />编辑
                    </Link>
                  </DropdownMenuItem>
                ) : null}
                {item.lifecycle.can_share ? (
                  <DropdownMenuItem onSelect={() => onShare(item)}><Share2 className="mr-2 size-4" />{item.relations.shared ? "取消分享" : "分享"}</DropdownMenuItem>
                ) : null}
                {item.lifecycle.status === "archived" ? (
                  <DropdownMenuItem onSelect={() => setTimeout(() => onLifecycle("restore", item), 0)}><RotateCcw className="mr-2 size-4" />恢复</DropdownMenuItem>
                ) : null}
                {item.lifecycle.can_archive ? (
                  <DropdownMenuItem onSelect={() => setTimeout(() => onLifecycle("archive", item), 0)}><Archive className="mr-2 size-4" />归档</DropdownMenuItem>
                ) : null}
                {item.lifecycle.can_uninstall ? (
                  <DropdownMenuItem onSelect={() => setTimeout(() => onLifecycle("uninstall", item), 0)}><PackageX className="mr-2 size-4" />卸载</DropdownMenuItem>
                ) : null}
                {item.lifecycle.can_delete ? (
                  <DropdownMenuItem className="text-danger-fg" onSelect={() => setTimeout(() => onLifecycle("delete", item), 0)}><Trash2 className="mr-2 size-4" />删除</DropdownMenuItem>
                ) : null}
              </DropdownMenuContent>
            </DropdownMenu>
          ) : null}
        </div>
      </div>
      {/* Two-line description at the 14px body centre, starting at the card's
          own left padding so it aligns with the icon's left edge. */}
      <p className="line-clamp-2 text-body text-muted-foreground">
        {item.display.description || "暂无说明"}
      </p>
    </Card>
  );
}

function LifecycleConfirmDialog({
  op,
  executing,
  isAdmin,
  onCancel,
  onConfirm,
}: {
  op: PendingLifecycleOp | null;
  executing: boolean;
  isAdmin: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const impact = op?.impact;
  const blockedDelete = Boolean(op?.action === "delete" && impact && impact.can_delete === false);
  const blockedArchive = Boolean(op?.action === "archive" && impact && impact.can_archive === false);
  const disabled = !op || executing || op.loadingImpact || blockedArchive || (blockedDelete && !isAdmin);
  const label = op ? ACTION_LABELS[op.action] : null;
  return (
    <AlertDialog open={Boolean(op)} onOpenChange={(open) => { if (!open && !executing) onCancel(); }}>
      <AlertDialogContent>
        {op && label ? (
          <>
            <AlertDialogHeader>
              <AlertDialogTitle>{label.title}</AlertDialogTitle>
              <AlertDialogDescription asChild>
                <div className="space-y-2">
                  <p>确认{label.verb}「<span className="font-semibold text-foreground">{op.skillName}</span>」吗？</p>
                  {op.loadingImpact ? <p>正在加载真实影响面…</p> : null}
                  {impact ? (
                    <div className="rounded-md border border-faint bg-surface-subtle p-2 text-xs">
                      历史运行 {impact.historical_run_count}，active install {impact.active_install_count}，定时任务 {impact.scheduled_task_count}，市场记录 {impact.listing_count}。
                      {blockedDelete ? <div className="mt-1 text-danger-fg">删除受阻：{impact.delete_block_reasons.join("、") || "存在依赖"}</div> : null}
                      {blockedArchive ? <div className="mt-1 text-warning-fg">当前不允许归档。</div> : null}
                    </div>
                  ) : null}
                  {op.action === "uninstall" ? <p>卸载后，本人 install entitlement 立即消失；能力本身不会被删除。</p> : null}
                  {op.action === "delete" ? <p className="text-danger-fg">删除不可逆；管理员在存在阻塞依赖时会执行现有强制级联语义。</p> : null}
                </div>
              </AlertDialogDescription>
            </AlertDialogHeader>
            <AlertDialogFooter>
              <AlertDialogCancel disabled={executing}>取消</AlertDialogCancel>
              <AlertDialogAction disabled={disabled} onClick={(event) => { event.preventDefault(); if (!disabled) onConfirm(); }}>
                {executing ? "处理中…" : blockedDelete && isAdmin ? "强制删除" : `确认${label.verb}`}
              </AlertDialogAction>
            </AlertDialogFooter>
          </>
        ) : null}
      </AlertDialogContent>
    </AlertDialog>
  );
}

export function CapabilityLibraryPage() {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const queryString = searchParams.toString();
  const { user } = useAuth();
  const presentation = parseCapabilityPresentation(searchParams.get("presentation"));
  const relation = parseCapabilityRelation(searchParams.get("relation"));
  const query = searchParams.get("q")?.trim() ?? "";
  const category = searchParams.get("category")?.trim() ?? "";
  const page = parseCapabilityPage(searchParams.get("page"));
  const returnTo = useMemo(() => capabilityCurrentHref(pathname, queryString), [pathname, queryString]);
  const [queryInput, setQueryInput] = useState(query);
  const [result, setResult] = useState<CapabilityLibraryResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [permissionDenied, setPermissionDenied] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);
  const [flags, setFlags] = useState({ skill_market: false, skill_studio: false, product_registry_v1: false });
  const [pendingOp, setPendingOp] = useState<PendingLifecycleOp | null>(null);
  const [executing, setExecuting] = useState(false);
  const isAdmin = user?.role === "admin";
  const canCreate = user?.role === "member" || isAdmin;
  const title = user?.role === "viewer" ? "可用能力" : "我的能力";

  useEffect(() => { setQueryInput(query); }, [query]);
  useEffect(() => {
    let active = true;
    void getFeatureFlagsResult().then((response) => {
      if (active) {
        setFlags({
          skill_market: response.flags.skill_market,
          skill_studio: response.flags.skill_studio,
          product_registry_v1: response.flags.product_registry_v1,
        });
      }
    });
    return () => { active = false; };
  }, []);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    setPermissionDenied(false);
    try {
      const data = await listCapabilityLibrary({
        presentation,
        relation,
        q: query || undefined,
        category: category || undefined,
        page,
        page_size: 24,
      });
      setResult(data);
    } catch (loadError) {
      setResult(null);
      if (loadError instanceof ApiRequestError && (loadError.status === 401 || loadError.status === 403)) {
        setPermissionDenied(true);
      } else {
        setError(loadError instanceof Error ? loadError.message : "能力列表加载失败");
      }
    } finally {
      setLoading(false);
    }
  }, [category, page, presentation, query, relation]);

  useEffect(() => { void load(); }, [load, reloadKey]);
  useEffect(() => {
    if (loading) return;
    const stored = sessionStorage.getItem(`capability-library-scroll:${returnTo}`);
    if (!stored) return;
    sessionStorage.removeItem(`capability-library-scroll:${returnTo}`);
    const top = Number.parseInt(stored, 10);
    if (Number.isFinite(top)) requestAnimationFrame(() => scrollPageTo({ top }));
  }, [loading, returnTo]);

  function storeScroll() {
    sessionStorage.setItem(`capability-library-scroll:${returnTo}`, String(getPageScrollTop()));
  }

  function updateQuery(updates: Record<string, string | number | null | undefined>, replace = false) {
    const next = new URLSearchParams(queryString);
    for (const [key, value] of Object.entries(updates)) {
      const normalized = String(value ?? "").trim();
      if (!normalized || normalized === "all" || (key === "page" && normalized === "1")) next.delete(key);
      else next.set(key, normalized);
    }
    const href = next.toString() ? `${pathname}?${next.toString()}` : pathname;
    if (replace) router.replace(href, { scroll: false });
    else router.push(href, { scroll: false });
  }

  function applySearch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    updateQuery({ q: queryInput.trim(), page: 1 });
  }

  function clearFilters() {
    setQueryInput("");
    router.push(pathname, { scroll: false });
  }

  async function handleShare(item: CapabilityLibraryItem) {
    try {
      await setSkillVisibility(item.skill_id, item.relations.shared ? "user" : "shared");
      toast.success(item.relations.shared ? "已取消分享" : "已分享能力");
      await load();
    } catch (shareError) {
      toast.error(shareError instanceof Error ? shareError.message : "分享操作失败");
    }
  }

  function requestLifecycle(action: LifecycleAction, item: CapabilityLibraryItem) {
    const needsImpact = action === "archive" || action === "delete";
    setPendingOp({
      action,
      skillId: item.skill_id,
      skillName: item.display.name,
      installId: item.install.install_id ?? undefined,
      impact: null,
      loadingImpact: needsImpact,
    });
    if (needsImpact) {
      void getSkillLifecycleImpact(item.skill_id)
        .then((impact) => setPendingOp((current) => current?.skillId === item.skill_id ? { ...current, impact, loadingImpact: false } : current))
        .catch((impactError) => {
          toast.error(impactError instanceof Error ? impactError.message : "影响面加载失败");
          setPendingOp((current) => current?.skillId === item.skill_id ? { ...current, loadingImpact: false } : current);
        });
    }
  }

  async function executeLifecycle() {
    if (!pendingOp) return;
    setExecuting(true);
    try {
      if (pendingOp.action === "archive") await archiveSkill(pendingOp.skillId);
      if (pendingOp.action === "restore") await restoreSkill(pendingOp.skillId);
      if (pendingOp.action === "delete") {
        await deleteSkill(pendingOp.skillId, isAdmin && pendingOp.impact?.can_delete === false ? { force: true } : undefined);
      }
      if (pendingOp.action === "uninstall") {
        if (!pendingOp.installId) throw new Error("缺少本人 active install 记录");
        await uninstallMarketSkill(pendingOp.installId);
      }
      toast.success(`${ACTION_LABELS[pendingOp.action].verb}完成`);
      setPendingOp(null);
      await load();
    } catch (lifecycleError) {
      toast.error(lifecycleError instanceof Error ? lifecycleError.message : "操作失败");
    } finally {
      setExecuting(false);
    }
  }

  const totalPages = Math.max(1, Math.ceil((result?.total ?? 0) / (result?.page_size ?? 24)));
  const hasFilters = presentation !== "all" || relation !== "all" || Boolean(query) || Boolean(category);
  const categoryOptions = category && !CATEGORY_OPTIONS.some((option) => option.value === category)
    ? [...CATEGORY_OPTIONS, { value: category, label: category }]
    : CATEGORY_OPTIONS;
  const activeFilterLabels = [
    presentation !== "all" ? PRESENTATION_OPTIONS.find((option) => option.value === presentation)?.label : null,
    relation !== "all" ? RELATION_OPTIONS.find((option) => option.value === relation)?.label : null,
    category ? capabilityCategoryLabel(category) : null,
    query ? `搜索“${query}”` : null,
  ].filter((label): label is string => Boolean(label));
  // 展示类型 is the only summary control left on the page. It replaces the
  // duplicated presentation Select that used to sit in the filter row, and so
  // it carries exactly that Select's semantics: it writes `presentation` and
  // nothing else. Relation stays an independent axis in its own Select.
  const presentationItems: Array<{
    label: string;
    value: number;
    target: CapabilityPresentation;
    active: boolean;
  }> = [
    { label: "全部", value: result?.facets.all ?? 0, target: "all", active: presentation === "all" },
    { label: "智能体", value: result?.facets.agent ?? 0, target: "agent", active: presentation === "agent" },
    { label: "技能", value: result?.facets.skill ?? 0, target: "skill", active: presentation === "skill" },
  ];
  // 我创建的 / 已安装 / 全院可用 / 已共享 moved into the relation Select; the
  // facets counts move with them so no filter value or count is lost.
  const relationCounts: Record<CapabilityRelation, number> = {
    all: result?.facets.all ?? 0,
    created: result?.facets.created ?? 0,
    installed: result?.facets.installed ?? 0,
    system: result?.facets.system ?? 0,
    shared: result?.facets.shared ?? 0,
  };

  return (
    <>
      <Header fixed breadcrumbs={[{ label: "首页", href: "/" }, { label: title }]} />
      <Main className="space-y-5">
        <section className="flex flex-col gap-4 md:flex-row md:items-start md:justify-between">
          <h1 className="text-page-title">{title}</h1>
          <div className="flex flex-wrap gap-2">
            <CapabilityManagementToolsMenu role={user?.role} productRegistryEnabled={flags.product_registry_v1} />
            {canCreate && flags.skill_market ? <Button asChild variant="outline"><Link href="/market"><Store className="size-4" />能力广场</Link></Button> : null}
            {canCreate && flags.skill_studio ? (
              <Button asChild><Link href={isAdmin ? "/skill-studio" : `/skill-studio/ai-create?returnTo=${encodeURIComponent(returnTo)}`}><Sparkles className="size-4" />创建能力</Link></Button>
            ) : null}
          </div>
        </section>

        <section aria-label="能力摘要" className="flex flex-wrap items-center gap-x-6 border-b border-faint">
          {presentationItems.map(({ label, value, target, active }) => (
            <button
              key={label}
              type="button"
              aria-label={`${label}：${value} 个能力`}
              aria-pressed={active}
              onClick={() => updateQuery({ presentation: target, page: 1 })}
              className={`-mb-px flex items-center gap-2 border-b-2 px-1 pb-2.5 pt-1 text-body-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 ${active ? "border-primary text-primary" : "border-transparent text-muted-foreground hover:text-foreground"}`}
            >
              <span>{label}</span>
              <span className={`text-caption tabular-nums ${active ? "text-primary" : "text-text-tertiary"}`}>{value}</span>
            </button>
          ))}
        </section>

        <section aria-label="能力筛选">
          <form onSubmit={applySearch} className="grid gap-3 xl:grid-cols-[minmax(220px,1fr)_180px_190px_auto]">
            <div className="relative">
              <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
              <Input aria-label="搜索能力" value={queryInput} onChange={(event) => setQueryInput(event.target.value)} className="pl-9" placeholder="搜索名称、说明、场景或标签" />
            </div>
            <Select value={relation} onValueChange={(value) => updateQuery({ relation: value as CapabilityRelation, page: 1 })}>
              <SelectTrigger aria-label="按关系筛选"><SelectValue /></SelectTrigger>
              <SelectContent>
                {RELATION_OPTIONS.map((option) => (
                  <SelectItem key={option.value} value={option.value}>
                    {option.label}
                    <span className="mx-1.5 text-text-tertiary" aria-hidden="true">·</span>
                    {relationCounts[option.value]}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <Select value={category || "all"} onValueChange={(value) => updateQuery({ category: value, page: 1 })}>
              <SelectTrigger aria-label="按分类筛选"><SelectValue /></SelectTrigger>
              <SelectContent>{categoryOptions.map((option) => <SelectItem key={option.value} value={option.value}>{option.label}</SelectItem>)}</SelectContent>
            </Select>
            <Button type="submit">搜索</Button>
          </form>
          {hasFilters ? (
            <div role="status" aria-label="当前能力筛选" className="mt-3 flex flex-wrap items-center justify-between gap-3 border-t border-faint pt-3">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-caption font-medium text-foreground">当前筛选</span>
                {activeFilterLabels.map((label) => <Badge key={label} variant="secondary">{label}</Badge>)}
              </div>
              <Button type="button" size="sm" variant="outline" onClick={clearFilters} aria-label="清除筛选，查看全部能力">清除筛选</Button>
            </div>
          ) : null}
        </section>

        {permissionDenied ? (
          <Alert variant="destructive"><AlertDescription>当前账号无权访问能力中心。请重新登录或联系管理员核对账号角色。</AlertDescription></Alert>
        ) : error ? (
          <Alert variant="destructive"><AlertDescription className="flex flex-wrap items-center justify-between gap-3"><span>能力列表加载失败：{error}</span><Button size="sm" variant="outline" onClick={() => setReloadKey((value) => value + 1)}>重新加载</Button></AlertDescription></Alert>
        ) : loading ? (
          <section aria-label="正在加载能力" className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-4">{Array.from({ length: 8 }).map((_, index) => <Skeleton key={index} className="h-[144px] rounded-md" />)}</section>
        ) : result && result.items.length > 0 ? (
          <>
            <div className="flex items-center justify-between text-caption text-muted-foreground"><span>共 {result.total} 个能力</span><span>第 {result.page} / {totalPages} 页</span></div>
            <section aria-label="能力列表" className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-4">
              {result.items.map((item) => <CapabilityCard key={item.skill_id} item={item} returnTo={returnTo} storeScroll={storeScroll} onShare={(value) => void handleShare(value)} onLifecycle={requestLifecycle} />)}
            </section>
            {totalPages > 1 ? (
              <nav aria-label="能力分页" className="flex items-center justify-center gap-2">
                <Button variant="outline" disabled={page <= 1} onClick={() => updateQuery({ page: Math.max(1, page - 1) })}><ChevronLeft className="size-4" />上一页</Button>
                <Button variant="outline" disabled={page >= totalPages} onClick={() => updateQuery({ page: Math.min(totalPages, page + 1) })}>下一页<ChevronRight className="size-4" /></Button>
              </nav>
            ) : null}
          </>
        ) : (
          <section className="rounded-md border border-border bg-surface">
            {hasFilters ? (
              <EmptyState icon={<Search />} title="没有符合条件的能力" description="调整展示类型、关系、分类或关键词后重试。" action={<Button variant="outline" onClick={clearFilters}>清除筛选</Button>} />
            ) : (
              <EmptyState icon={<Sparkles />} title="暂时没有可用能力" description="当前账号没有 owner、本人 active install、system 或 shared 分发的 active Published 能力。" action={canCreate && flags.skill_studio ? <Button asChild variant="outline"><Link href={isAdmin ? "/skill-studio" : "/skill-studio/ai-create"}>创建能力</Link></Button> : undefined} />
            )}
          </section>
        )}
      </Main>
      <LifecycleConfirmDialog op={pendingOp} executing={executing} isAdmin={isAdmin} onCancel={() => !executing && setPendingOp(null)} onConfirm={() => void executeLifecycle()} />
    </>
  );
}

"use client";
import { capabilityEditorLabel, capabilityEditorBlockedLabel } from '@/lib/capability-editor';

import { SectionSkeleton } from "@/components/shared/SectionSkeleton";
import Link from "@/components/layout/navigation-link";
import { Fragment, type FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import {
  Archive,
  ArrowRight,
  Boxes,
  ChevronLeft,
  ChevronRight,
  History,
  MoreHorizontal,
  PackageX,
  Pencil,
  Play,
  RotateCcw,
  Search,
  Share2,
  Sparkles,
  Trash2,
  Workflow,
  Wrench,
  type LucideIcon,
} from "lucide-react";
import { toast } from "sonner";

import {
  ApiRequestError,
  archiveSkill,
  deleteSkill,
  getFeatureFlagsResult,
  getSkillLifecycleImpact,
  listCapabilityLibrary,
  restoreSkill,
  setSkillVisibility,
  uninstallMarketSkill,
  type CapabilityKind,
  type CapabilityLibraryItem,
  type CapabilityLibraryResult,
  type CapabilityLifecycleFilter,
  type CapabilityRelation,
  type LaunchContract,
  type PreferredEntryShell,
  type SkillLifecycleImpact,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import {
  CATEGORY_OPTIONS,
  RELATION_OPTIONS,
  capabilityCategoryLabel,
  capabilityCurrentHref,
  capabilityUnavailableLabel,
  parseCapabilityPage,
  parseCapabilityPresentation,
  parseCapabilityRelation,
} from "@/lib/capability-library-presenter";
import { withStudioReturnTo } from "@/lib/skill-studio-navigation";
import { descriptionPlainText } from "@/lib/description-plain-text";
import { getSkillPrimaryRunHref } from "@/lib/skill-launch";
import { getPageScrollTop, scrollPageTo } from "@/lib/page-scroll";
import { ProductMobileNavTrigger } from "@/components/layout/product-mobile-nav-trigger";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { CapabilityLibraryHero } from "@/components/capabilities/CapabilityLibraryHero";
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
import { Input } from "@/components/ui/input";
import { Card } from "@/components/ui/card";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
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

const CAPABILITY_MANAGEMENT_SECTIONS: { label: string; items: { label: string; href: string;  }[] }[] = [
  {
    label: "管理与交付",
    items: [
      { label: "能力管理", href: "/skills" },
      { label: "市场管理", href: "/admin-market" },
      { label: "内容发布", href: "/skill-assets" },
    ],
  },
  {
    label: "诊断与高级治理",
    items: [
      { label: "曝光诊断", href: "/skills/agent-exposure" },
    ],
  },
];

const CATEGORY_VISUALS: Record<string, { Icon: LucideIcon; className: string }> = {
  medication_review: { Icon: Sparkles, className: "border-border bg-accent text-primary" },
  clinical_quality: { Icon: Sparkles, className: "border-success-border bg-success-bg text-success-fg" },
  knowledge_assistance: { Icon: Boxes, className: "border-info-border bg-info-bg text-info-fg" },
  content_creation: { Icon: Sparkles, className: "border-purple-border bg-purple-bg text-purple-fg" },
  data_analysis: { Icon: Boxes, className: "border-warning-border bg-warning-bg text-warning-fg" },
  workflow_automation: { Icon: Workflow, className: "border-purple-border bg-purple-bg text-purple-fg" },
  general_productivity: { Icon: Sparkles, className: "border-info-border bg-info-bg text-info-fg" },
};
const DEFAULT_VISUAL = { Icon: Boxes, className: "border-border bg-surface-subtle text-muted-foreground" };

export function CapabilityManagementToolsMenu({ role, marketEnabled = false }: { role?: string; marketEnabled?: boolean }) {
  if (role !== "admin") return null;
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild><Button variant="outline" aria-label="能力管理工具"><Wrench className="size-[19px]" />能力管理工具</Button></DropdownMenuTrigger>
      <DropdownMenuContent align="end" aria-label="能力管理工具菜单">
        {CAPABILITY_MANAGEMENT_SECTIONS.map((section, index) => {
          const items = section.items.filter(item => item.href !== "/admin-market" || marketEnabled);
          if (items.length === 0) return null;
          return (
            <Fragment key={section.label}>
              {index > 0 ? <DropdownMenuSeparator /> : null}
              <DropdownMenuLabel>{section.label}</DropdownMenuLabel>
              {items.map((item) => <DropdownMenuItem key={item.href} asChild><Link href={item.href}>{item.label}</Link></DropdownMenuItem>)}
            </Fragment>
          );
        })}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

/** 卡片左上色块：用户口径（2026-09-28）"能不能现在按标题首个汉字或者字母来当图标，然后不同的字或字母
 *  颜色不同？" —— 色块里是**标题首字/首字母**。
 *  **配色口径变更（2026-10-02，用户给的参考图=统一登录工作台的应用卡片）**：
 *  "列表卡片白背景，图标白色字体，图标背景深色或带一点渐变" ——
 *  由原来的"浅底 + 同色深字"改成"**深色渐变底 + 白色字形**"，仍是七组色相（蓝/紫/青/橙/粉/绿/黄），
 *  同一屏里同一个首字永远同色。
 *  取字规则：跳过开头的空白、标点、emoji，取第一个汉字、字母或数字；一个都取不到才退回通用字形 Sparkles。
 *  Workflow 仍按用户口径（2026-09-27："他工作流和 Skills 是不同的图标吧"）单独走 Workflow 字形 + 紫色底，
 *  不参与首字取色 —— 当前数据 13 个能力全是 Skill（0 个 Workflow），所以紫色那条暂时看不到。 */
type AvatarTone = { background: string; fg: string };

/** 七组"中浅一档渐变底 + 白字"，色相沿用参考 HTML 的 .avatar-* 七组（蓝/紫/青/橙/粉/绿/黄）。
 *  用户口径（2026-10-02）三轮收敛：500→700/800"颜色深过头了" ⇒ 500→600"还是有点儿太深"
 *  ⇒ 400→500"浅过头了" ⇒ 最终取两版的**中值**（下表），白字可读性与色块亮度都居中。 */
const AVATAR_TONES: AvatarTone[] = [
  { background: "linear-gradient(135deg,#4d93f8,#3072f0)", fg: "#ffffff" }, // .avatar-blue
  { background: "linear-gradient(135deg,#b46cf9,#9d44f0)", fg: "#ffffff" }, // .avatar-purple
  { background: "linear-gradient(135deg,#20c6b2,#10a697)", fg: "#ffffff" }, // .avatar-cyan
  { background: "linear-gradient(135deg,#fca658,#fa8229)", fg: "#ffffff" }, // .avatar-orange
  { background: "linear-gradient(135deg,#f68dc5,#f05da7)", fg: "#ffffff" }, // .avatar-pink
  { background: "linear-gradient(135deg,#36d16f,#1cb454)", fg: "#ffffff" }, // .avatar-green
  { background: "linear-gradient(135deg,#fbc938,#f8ae17)", fg: "#ffffff" }, // .avatar-yellow
];
/** 深色块自带边界，不需要描边（原来是浅底用的 rgba(104,156,225,.15)）。 */
const AVATAR_BORDER = "transparent";
const WORKFLOW_TONE: AvatarTone = AVATAR_TONES[1];
const FALLBACK_TONE: AvatarTone = AVATAR_TONES[0];

/** 标题首字/首字母：跳过开头空白、标点与 emoji，取第一个汉字（含扩展 A/兼容区）、拉丁字母或数字。 */
function initialGlyph(name: string): string | null {
  for (const ch of Array.from(name)) {
    if (/[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]/.test(ch)) return ch;
    if (/[A-Za-z0-9]/.test(ch)) return ch.toUpperCase();
  }
  return null;
}

/** 首字 → 配色。**按列表出现顺序分配**，而不是对字符做哈希：
 *  参考稿只有 7 组颜色，哈希会让同一个色反复出现（实测当前 9 个不同首字：FNV%7 只用到 4 组、重复 5 处；
 *  按出现顺序分配则 7 组全用上、只有第 8/9 个字回绕重复 2 处）。同一个字在同一屏里永远同色。 */
function buildToneMap(names: string[]): Map<string, AvatarTone> {
  const map = new Map<string, AvatarTone>();
  let next = 0;
  for (const name of names) {
    const glyph = initialGlyph(name);
    if (!glyph || map.has(glyph)) continue;
    map.set(glyph, AVATAR_TONES[next % AVATAR_TONES.length]);
    next += 1;
  }
  return map;
}

/** 底部状态胶囊配色（照参考 HTML 的 .meta-published 一档，再按我们的状态词补两档）。 */
function statusPillClass(item: CapabilityLibraryItem): string {
  if (item.lifecycle.status === "archived") return "border-[#e6ebf2] bg-[#f4f6fa] text-[#788aa4]";
  if (!item.lifecycle.has_published_version) return "border-[#ffe7ba] bg-[#fff7e6] text-[#b45309]";
  if (item.lifecycle.has_unpublished_changes) return "border-[#ffe7ba] bg-[#fff7e6] text-[#b45309]";
  return "border-[#dcf3e5] bg-[#eaf9f0] text-[#17945d]";
}

function parseKind(value: string | null): CapabilityKind {
  return value === "skill" || value === "workflow" ? value : "all";
}

function parseLifecycle(value: string | null): CapabilityLifecycleFilter {
  return value === "draft" || value === "published" || value === "archived" ? value : "active";
}

function statusLabel(item: CapabilityLibraryItem): string {
  if (item.lifecycle.status === "archived") return "已归档";
  if (item.lifecycle.has_published_version && item.lifecycle.has_unpublished_changes) return "已发布 · 有未发布更改";
  if (item.lifecycle.has_published_version) return "已发布";
  return "个人草稿";
}

function formatUpdatedAt(value?: string | null): string {
  if (!value) return "更新时间未知";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return `更新于 ${date.toLocaleDateString("zh-CN")}`;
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
  // Workflow is a first-class runnable ability in the capability library.
  // Its primary action must enter the unified run workspace even when older
  // metadata still carries the legacy `general_run -> chat` shell hint.
  const launchHref = item.ability_kind === "workflow"
    ? `/skills/${item.skill_id}/run`
    : getSkillPrimaryRunHref(
        item.skill_id,
        item.preferred_entry_shell as PreferredEntryShell | null,
        item.launch_contract as LaunchContract,
      );
  const visual = item.ability_kind === "workflow"
    ? { Icon: Workflow, className: "border-purple-border bg-purple-bg text-purple-fg" }
    : CATEGORY_VISUALS[item.display.category ?? ""] ?? DEFAULT_VISUAL;
  const detailHref = `/skills/${encodeURIComponent(item.skill_id)}?returnTo=${encodeURIComponent(returnTo)}`;
  // Skills: owners already see "not mine" / "published, no draft" from the status line,
  // so only surface the reasons that would otherwise be a silent dead end.
  const editBlockedReason = item.authoring.blocked_reason
    && (item.ability_kind === "workflow" || !["not_owner", "no_editable_draft"].includes(item.authoring.blocked_reason))
    ? item.authoring.blocked_reason : null;
  const editBlockedLabel = capabilityEditorBlockedLabel(editBlockedReason) || (editBlockedReason ? ({
    fixed_workflow_read_only: "这是固定流程，当前编辑器无法完整修改其步骤，只能查看。",
    not_owner: "仅创建者或管理员可以编辑。",
    admin_editor_only: "该类型需管理员编辑。",
    no_editable_draft: "暂无可编辑版本。",
    workflow_format_unsupported: "当前编辑器不支持此流程格式。",
  }[editBlockedReason] ?? "当前无法编辑此能力。") : null);
  /* 本地口径（2026-10-12 / 2026-10-18）：⋮ 菜单前两行固定「编辑 / 版本」，编辑统一收进菜单，
     卡片底部不再出现「继续编辑」。编辑指向 `/skills/<id>/edit?version_id=…`，
     与版本详情页那颗「专业编辑」按钮同一终点。 */
  const editVersionId = item.resolved_version_id || item.lifecycle.editable_version_id || null;
  const versionDetailHref = editVersionId
    ? withStudioReturnTo(
        `/skills/${encodeURIComponent(item.skill_id)}?version_id=${encodeURIComponent(editVersionId)}`,
        returnTo,
      )
    : null;
  const editHref = editVersionId && versionDetailHref
    ? withStudioReturnTo(
        `/skills/${encodeURIComponent(item.skill_id)}/edit?version_id=${encodeURIComponent(editVersionId)}`,
        versionDetailHref,
      )
    : null;
  const showEditMenuItem = Boolean(editHref);
  const hasMenu = showEditMenuItem || item.lifecycle.can_share || item.lifecycle.can_archive || item.lifecycle.can_delete || item.lifecycle.can_uninstall || item.lifecycle.status === "archived";
  const StatusIcon = visual.Icon;
  const versionText = item.lifecycle.runnable_version_number ? `第 ${item.lifecycle.runnable_version_number} 版` : "";
  const kindLabel = item.ability_kind === "workflow" ? "检查流程" : "智能体";
  const metadataLabel = `${kindLabel}${item.presentation === "agent" ? " · 智能体" : ""} · ${statusLabel(item)} · ${formatUpdatedAt(item.updated_at)}`;

  return (
    <Card className="clinical-ability-row group flex flex-col gap-0 bg-white">
      <div className="flex items-start gap-2.5">
        <span className={`flex size-7 shrink-0 items-center justify-center rounded-full border ${visual.className}`}><StatusIcon className="size-3.5" aria-hidden="true" /></span>
        <h2 className="min-w-0 flex-1 line-clamp-1 pt-0.5 text-card-title text-foreground">{item.display.name}</h2>
        {hasMenu ? (
          <DropdownMenu>
            <DropdownMenuTrigger asChild><Button variant="ghost" size="icon" className="-mr-1 size-7 shrink-0 text-muted-foreground" aria-label={`管理 ${item.display.name}`}><MoreHorizontal className="size-4" /></Button></DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              {/* 黑色必须显式写在 <Link> 上：⋮ 菜单里的 <a> 继承 globals.css 的链接色。 */}
              {editHref ? <DropdownMenuItem asChild><Link className="text-[#000000] hover:text-[#000000]" href={editHref} title={capabilityEditorLabel(item.authoring)} onClick={storeScroll}><Pencil className="mr-2 size-4" />编辑</Link></DropdownMenuItem> : null}
              <DropdownMenuItem asChild><Link className="text-[#000000] hover:text-[#000000]" href={detailHref} onClick={storeScroll}><History className="mr-2 size-4" />版本</Link></DropdownMenuItem>
              {item.lifecycle.can_share ? <DropdownMenuItem onSelect={() => onShare(item)}><Share2 className="mr-2 size-4" />{item.relations.shared ? "取消分享" : "分享"}</DropdownMenuItem> : null}
              {item.lifecycle.status === "archived" ? <DropdownMenuItem onSelect={() => setTimeout(() => onLifecycle("restore", item), 0)}><RotateCcw className="mr-2 size-4" />恢复</DropdownMenuItem> : null}
              {item.lifecycle.can_archive ? <DropdownMenuItem onSelect={() => setTimeout(() => onLifecycle("archive", item), 0)}><Archive className="mr-2 size-4" />归档</DropdownMenuItem> : null}
              {item.lifecycle.can_uninstall ? <DropdownMenuItem onSelect={() => setTimeout(() => onLifecycle("uninstall", item), 0)}><PackageX className="mr-2 size-4" />卸载</DropdownMenuItem> : null}
              {item.lifecycle.can_delete ? <DropdownMenuItem className="text-danger-fg" onSelect={() => setTimeout(() => onLifecycle("delete", item), 0)}><Trash2 className="mr-2 size-4" />删除</DropdownMenuItem> : null}
            </DropdownMenuContent>
          </DropdownMenu>
        ) : null}
      </div>

      <p className="mt-2 min-h-10 line-clamp-2 text-sm leading-5 text-muted-foreground">{descriptionPlainText(item.display.description) || "暂无说明"}</p>

      <div className="mt-2.5 flex flex-1 flex-col items-stretch gap-3">
        <div className="flex min-w-0 flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground" title={metadataLabel}>
          <Badge variant="outline" className="shrink-0 px-1.5 py-0 text-[10px] leading-4">{kindLabel}</Badge>
          {(item.processing_targets || []).map(target => <Badge key={target} variant="info" className="shrink-0">处理{target}{target === "病历" ? " · 1 份或多份" : target === "表格" ? " · 逐行" : ""}</Badge>)}
          {item.presentation === "agent" ? <Badge variant="info" className="shrink-0 px-1.5 py-0 text-[10px] leading-4">智能体</Badge> : null}
          <span className="min-w-0 truncate">{statusLabel(item)}{versionText ? ` ${versionText}` : ""}</span>
        </div>
        <div className="mt-auto flex shrink-0 flex-wrap justify-end gap-2">
          {detailHref ? (
            <Button asChild size="sm" variant="ghost" className="h-8 px-2 text-xs"><Link href={detailHref} onClick={storeScroll}>详情</Link></Button>
          ) : null}
          {item.availability.can_launch ? (
            <Button asChild size="sm" variant="outline" className="h-8 rounded-md bg-transparent px-3 text-xs text-foreground shadow-none hover:border-primary/30 hover:bg-accent hover:text-primary" onClick={storeScroll}><Link href={launchHref}><Play className="size-3.5 text-primary" />运行</Link></Button>
          ) : null}
        </div>
      </div>
      {editBlockedLabel ? <p className="mt-2 text-xs leading-5 text-muted-foreground">{editBlockedLabel}</p> : null}
    </Card>
  );
}

function LifecycleConfirmDialog({ op, executing, isAdmin, onCancel, onConfirm }: { op: PendingLifecycleOp | null; executing: boolean; isAdmin: boolean; onCancel: () => void; onConfirm: () => void }) {
  const impact = op?.impact;
  const blockedDelete = Boolean(op?.action === "delete" && impact && impact.can_delete === false);
  const blockedArchive = Boolean(op?.action === "archive" && impact && impact.can_archive === false);
  const disabled = !op || executing || op.loadingImpact || blockedArchive || (blockedDelete && !isAdmin);
  const label = op ? ACTION_LABELS[op.action] : null;
  return (
    <AlertDialog open={Boolean(op)} onOpenChange={(open) => { if (!open && !executing) onCancel(); }}>
      <AlertDialogContent>
        {op && label ? <>
          <AlertDialogHeader>
            <AlertDialogTitle>{label.title}</AlertDialogTitle>
            <AlertDialogDescription asChild><div className="space-y-2">
              <p>确认{label.verb}「<span className="font-semibold text-foreground">{op.skillName}</span>」吗？</p>
              {op.loadingImpact ? <p>正在加载真实影响面…</p> : null}
              {impact ? <div className="rounded-md border border-faint bg-surface-subtle p-2 text-xs">历史运行 {impact.historical_run_count}，active install {impact.active_install_count}，定时任务 {impact.scheduled_task_count}，市场记录 {impact.listing_count}。{blockedDelete ? <div className="mt-1 text-danger-fg">删除受阻：{impact.delete_block_reasons.join("、") || "存在依赖"}</div> : null}{blockedArchive ? <div className="mt-1 text-warning-fg">当前不允许归档。</div> : null}</div> : null}
              {op.action === "uninstall" ? <p>卸载后，本人 install entitlement 立即消失；能力本身不会被删除。</p> : null}
              {op.action === "delete" ? <p className="text-danger-fg">删除不可逆；管理员在存在阻塞依赖时会执行现有强制级联语义。</p> : null}
            </div></AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={executing}>取消</AlertDialogCancel>
            <AlertDialogAction disabled={disabled} onClick={(event) => { event.preventDefault(); if (!disabled) onConfirm(); }}>{executing ? "处理中…" : blockedDelete && isAdmin ? "强制删除" : `确认${label.verb}`}</AlertDialogAction>
          </AlertDialogFooter>
        </> : null}
      </AlertDialogContent>
    </AlertDialog>
  );
}

export function CapabilityLibraryPage(): JSX.Element {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const queryString = searchParams.toString();
  const { user } = useAuth();
  const presentation = parseCapabilityPresentation(searchParams.get("presentation"));
  const kind = parseKind(searchParams.get("kind"));
  const relation = parseCapabilityRelation(searchParams.get("relation"));
  const lifecycle = parseLifecycle(searchParams.get("lifecycle"));
  const query = searchParams.get("q")?.trim() ?? "";
  const category = searchParams.get("category")?.trim() ?? "";
  const processingTarget = searchParams.get("processing_target") || "";
  const page = parseCapabilityPage(searchParams.get("page"));
  const returnTo = useMemo(() => capabilityCurrentHref(pathname, queryString), [pathname, queryString]);
  const [queryInput, setQueryInput] = useState(query);
  const [result, setResult] = useState<CapabilityLibraryResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [permissionDenied, setPermissionDenied] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);
  const [flags, setFlags] = useState({ skill_studio: false, skill_market: false });
  const [pendingOp, setPendingOp] = useState<PendingLifecycleOp | null>(null);
  const [executing, setExecuting] = useState(false);
  const isAdmin = user?.role === "admin";
  const canCreate = user?.role === "member" || isAdmin;
  const title = user?.role === "viewer" ? "可用能力" : "智能体中心";

  useEffect(() => { setQueryInput(query); }, [query]);
  useEffect(() => {
    let active = true;
    void getFeatureFlagsResult().then((response) => {
      if (active) setFlags({ skill_studio: response.flags.skill_studio, skill_market: response.flags.skill_market });
    }).catch(() => undefined);
    return () => { active = false; };
  }, []);

  const load = useCallback(async () => {
    setLoading(true); setError(null); setPermissionDenied(false);
    try {
      const data = await listCapabilityLibrary({ presentation, kind, relation, lifecycle, sort: "updated_at", q: query || undefined, category: category || undefined, page, page_size: 24 });
      setResult(data);
    } catch (loadError) {
      setResult(null);
      if (loadError instanceof ApiRequestError && (loadError.status === 401 || loadError.status === 403)) setPermissionDenied(true);
      else setError(loadError instanceof Error ? loadError.message : "能力列表加载失败");
    } finally { setLoading(false); }
  }, [category, kind, lifecycle, page, presentation, query, relation]);

  useEffect(() => { void load(); }, [load, reloadKey]);
  useEffect(() => {
    if (loading) return;
    const stored = sessionStorage.getItem(`capability-library-scroll:${returnTo}`);
    if (!stored) return;
    sessionStorage.removeItem(`capability-library-scroll:${returnTo}`);
    const top = Number.parseInt(stored, 10);
    if (Number.isFinite(top)) requestAnimationFrame(() => scrollPageTo({ top }));
  }, [loading, returnTo]);

  function storeScroll(): void { sessionStorage.setItem(`capability-library-scroll:${returnTo}`, String(getPageScrollTop())); }
  function updateQuery(updates: Record<string, string | number | null | undefined>, replace = false): void {
    const next = new URLSearchParams(queryString);
    for (const [key, value] of Object.entries(updates)) {
      const normalized = String(value ?? "").trim();
      if (!normalized || normalized === "all" || (key === "lifecycle" && normalized === "active") || (key === "page" && normalized === "1")) next.delete(key);
      else next.set(key, normalized);
    }
    const href = next.toString() ? `${pathname}?${next.toString()}` : pathname;
    if (replace) router.replace(href, { scroll: false }); else router.push(href, { scroll: false });
  }
  function applySearch(event: FormEvent<HTMLFormElement>): void { event.preventDefault(); updateQuery({ q: queryInput.trim(), page: 1 }); }
  function clearFilters(): void { setQueryInput(""); router.push(pathname, { scroll: false }); }
  async function handleShare(item: CapabilityLibraryItem): Promise<void> {
    try { await setSkillVisibility(item.skill_id, item.relations.shared ? "user" : "shared"); toast.success(item.relations.shared ? "已取消分享" : "已分享能力"); await load(); }
    catch (shareError) { toast.error(shareError instanceof Error ? shareError.message : "分享操作失败"); }
  }
  function requestLifecycle(action: LifecycleAction, item: CapabilityLibraryItem): void {
    const needsImpact = action === "archive" || action === "delete";
    setPendingOp({ action, skillId: item.skill_id, skillName: item.display.name, installId: item.install.install_id ?? undefined, impact: null, loadingImpact: needsImpact });
    if (needsImpact) void getSkillLifecycleImpact(item.skill_id)
      .then((impact) => setPendingOp((current) => current?.skillId === item.skill_id ? { ...current, impact, loadingImpact: false } : current))
      .catch((impactError) => { toast.error(impactError instanceof Error ? impactError.message : "影响面加载失败"); setPendingOp((current) => current?.skillId === item.skill_id ? { ...current, loadingImpact: false } : current); });
  }
  async function executeLifecycle(): Promise<void> {
    if (!pendingOp) return;
    setExecuting(true);
    try {
      if (pendingOp.action === "archive") await archiveSkill(pendingOp.skillId);
      if (pendingOp.action === "restore") await restoreSkill(pendingOp.skillId);
      if (pendingOp.action === "delete") await deleteSkill(pendingOp.skillId, isAdmin && pendingOp.impact?.can_delete === false ? { force: true } : undefined);
      if (pendingOp.action === "uninstall") { if (!pendingOp.installId) throw new Error("缺少本人 active install 记录"); await uninstallMarketSkill(pendingOp.installId); }
      toast.success(`${ACTION_LABELS[pendingOp.action].verb}完成`); setPendingOp(null); await load();
    } catch (lifecycleError) { toast.error(lifecycleError instanceof Error ? lifecycleError.message : "操作失败"); }
    finally { setExecuting(false); }
  }

  const totalPages = Math.max(1, Math.ceil((result?.total ?? 0) / (result?.page_size ?? 24)));
  // 首字配色表：按当前这一屏的出现顺序分配（参考稿 7 组颜色，见 buildToneMap）。
  const toneByGlyph = buildToneMap((result?.items ?? []).map((item) => item.display.name));
  const hasFilters = kind !== "all" || relation !== "all" || lifecycle !== "active" || Boolean(query) || Boolean(category) || presentation !== "all";
  const categoryOptions = category && !CATEGORY_OPTIONS.some((option) => option.value === category) ? [...CATEGORY_OPTIONS, { value: category, label: category }] : CATEGORY_OPTIONS;
  const kindTabs: Array<{ value: CapabilityKind; label: string; count: number }> = [
    { value: "all", label: "全部", count: result?.kind_facets?.all ?? 0 },
    { value: "skill", label: "智能体", count: result?.kind_facets?.skill ?? 0 },
    { value: "workflow", label: "检查流程", count: result?.kind_facets?.workflow ?? 0 },
  ];

  return (
    <>
      <Header fixed breadcrumbs={[{ label: "首页", href: "/" }, { label: title }]} />
      <Main className="clinical-flat-list space-y-0">
        <section className="clinical-list-heading">
          <h1>{title}</h1>
          <div aria-label="能力类型" className="flex flex-wrap items-center gap-4">
            {kindTabs.map(tab => <button key={tab.value} type="button" aria-label={`${tab.label}：${tab.count} 个能力`} aria-pressed={kind === tab.value} onClick={() => updateQuery({ kind: tab.value, page: 1 })} className={`clinical-type-filter ${kind === tab.value ? "is-active" : ""}`}>{tab.label}<span>{tab.count}</span></button>)}
          </div>
          <div className="ml-auto flex gap-2"><CapabilityManagementToolsMenu role={user?.role} marketEnabled={flags.skill_market} />{canCreate && flags.skill_studio ? <Button asChild><Link href="/skill-studio">创建智能体</Link></Button> : null}</div>
        </section>

        <section aria-label="能力筛选">
          <form onSubmit={applySearch} className="clinical-ability-filters">
            <div className="relative"><Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" /><Input aria-label="搜索能力" value={queryInput} onChange={(event) => setQueryInput(event.target.value)} className="pl-9" placeholder="搜索名称、说明" /></div>
            <Select value={processingTarget || "all"} onValueChange={(value) => updateQuery({ processing_target: value, page: 1 })}><SelectTrigger aria-label="处理什么"><SelectValue /></SelectTrigger><SelectContent><SelectItem value="all">处理什么：全部</SelectItem>{["病历", "表格", "文档", "文字"].map(value => <SelectItem key={value} value={value}>{value}</SelectItem>)}</SelectContent></Select>
            <Select value={relation} onValueChange={(value) => updateQuery({ relation: value as CapabilityRelation, page: 1 })}><SelectTrigger aria-label="按归属筛选"><SelectValue /></SelectTrigger><SelectContent>{RELATION_OPTIONS.map((option) => <SelectItem key={option.value} value={option.value}>{option.label}</SelectItem>)}</SelectContent></Select>
            <Select value={lifecycle} onValueChange={(value) => updateQuery({ lifecycle: value as CapabilityLifecycleFilter, page: 1 })}><SelectTrigger aria-label="按状态筛选"><SelectValue /></SelectTrigger><SelectContent><SelectItem value="active">当前有效</SelectItem><SelectItem value="draft">个人草稿</SelectItem><SelectItem value="published">已发布</SelectItem><SelectItem value="archived">已归档</SelectItem></SelectContent></Select>
            <Button type="submit">搜索</Button>
          </form>
          {hasFilters ? <div role="status" aria-label="当前能力筛选" className="mt-3 flex justify-end border-t border-faint pt-3"><Button type="button" size="sm" variant="outline" onClick={clearFilters} aria-label="清除筛选，查看全部能力">清除筛选</Button></div> : null}
        </section>

        {permissionDenied ? <Alert variant="destructive"><AlertDescription>当前账号无权访问能力中心。请重新登录或联系管理员核对账号角色。</AlertDescription></Alert>
          : error ? <Alert variant="destructive"><AlertDescription className="flex flex-wrap items-center justify-between gap-3"><span>能力列表加载失败：{error}</span><Button size="sm" variant="outline" onClick={() => setReloadKey((value) => value + 1)}>重新加载</Button></AlertDescription></Alert>
            : loading ? <SectionSkeleton variant="list" rows={5} label="正在加载智能体" className="border border-border bg-white" />
              : result && result.items.length > 0 ? <>
                <div className="flex items-center justify-between text-caption text-muted-foreground"><span>共 {result.total} 个能力</span><span>第 {result.page} / {totalPages} 页</span></div>
                <section aria-label="能力列表" className="clinical-ability-list">{result.items.map((item) => <CapabilityCard key={item.skill_id} item={item} returnTo={returnTo} storeScroll={storeScroll} onShare={(value) => void handleShare(value)} onLifecycle={requestLifecycle} />)}</section>
                {totalPages > 1 ? <nav aria-label="能力分页" className="flex items-center justify-center gap-2"><Button variant="outline" disabled={page <= 1} onClick={() => updateQuery({ page: Math.max(1, page - 1) })}><ChevronLeft className="size-4" />上一页</Button><Button variant="outline" disabled={page >= totalPages} onClick={() => updateQuery({ page: Math.min(totalPages, page + 1) })}>下一页<ChevronRight className="size-4" /></Button></nav> : null}
              </> : <section className="rounded-md border border-border bg-surface">{hasFilters ? <EmptyState icon={<Search />} title="没有符合条件的能力" description="调整类型、归属、状态、分类或关键词后重试。" action={<Button variant="outline" onClick={clearFilters}>清除筛选</Button>} /> : <EmptyState icon={<Boxes />} title="暂时没有可用能力" description="当前账号还没有可用的智能体或检查流程。"  />}</section>}
      </Main>
      <LifecycleConfirmDialog op={pendingOp} executing={executing} isAdmin={isAdmin} onCancel={() => !executing && setPendingOp(null)} onConfirm={() => void executeLifecycle()} />
    </>
  );
}

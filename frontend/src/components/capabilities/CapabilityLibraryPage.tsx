"use client";
import { capabilityEditorLabel, capabilityEditorBlockedLabel, getCapabilityCardEdit } from '@/lib/capability-editor';

import Link from "next/link";
import { Fragment, type FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import {
  Archive,
  ArrowRight,
  Boxes,
  ChevronLeft,
  ChevronRight,
  MoreHorizontal,
  PackageX,
  Pencil,
  Play,
  RotateCcw,
  Search,
  Share2,
  Tag,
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
import { listAgentGroups, listCapabilityLibraryByAgentGroup, type AgentGroup } from "@/lib/hospital-api";
import { CapabilityTagEditor } from "@/components/capabilities/CapabilityTagEditor";
import {
  RELATION_OPTIONS,
  capabilityCurrentHref,
  capabilityUnavailableLabel,
  parseCapabilityPage,
  parseCapabilityPresentation,
  parseCapabilityRelation,
} from "@/lib/capability-library-presenter";
import { formatVersionDisplay } from "@/lib/version-label";
import { descriptionPlainText } from "@/lib/description-plain-text";
import { getSkillPrimaryRunHref } from "@/lib/skill-launch";
import { getPageScrollTop, scrollPageTo } from "@/lib/page-scroll";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { EmptyState } from "@/components/shared/EmptyState";
import { AdminTechnicalDetails } from "@/components/shared/AdminTechnicalDetails";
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
      { label: "对话展示检查", href: "/skills/agent-exposure" },
    ],
  },
];

export function CapabilityManagementToolsMenu({ role }: { role?: string }) {
  if (role !== "admin") return null;
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild><Button variant="outline" aria-label="能力管理工具"><Wrench className="size-4" />能力管理工具</Button></DropdownMenuTrigger>
      <DropdownMenuContent align="end" aria-label="能力管理工具菜单">
        {CAPABILITY_MANAGEMENT_SECTIONS.map((section, index) => {
          const items = section.items;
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

/** 院内卡片：左上色块用标题首字/首字母，七组深色渐变底 + 白字，同一屏同一首字同色（照同事版）。 */
type AvatarTone = { background: string; fg: string };
const AVATAR_TONES: AvatarTone[] = [
  { background: "linear-gradient(135deg,#4d93f8,#3072f0)", fg: "#ffffff" },
  { background: "linear-gradient(135deg,#b46cf9,#9d44f0)", fg: "#ffffff" },
  { background: "linear-gradient(135deg,#20c6b2,#10a697)", fg: "#ffffff" },
  { background: "linear-gradient(135deg,#fca658,#fa8229)", fg: "#ffffff" },
  { background: "linear-gradient(135deg,#f68dc5,#f05da7)", fg: "#ffffff" },
  { background: "linear-gradient(135deg,#36d16f,#1cb454)", fg: "#ffffff" },
  { background: "linear-gradient(135deg,#fbc938,#f8ae17)", fg: "#ffffff" },
];
const WORKFLOW_TONE: AvatarTone = AVATAR_TONES[1];
const FALLBACK_TONE: AvatarTone = AVATAR_TONES[0];

function initialGlyph(name: string): string | null {
  for (const ch of Array.from(name)) {
    if (/[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]/.test(ch)) return ch;
    if (/[A-Za-z0-9]/.test(ch)) return ch.toUpperCase();
  }
  return null;
}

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

function parseKind(value: string | null): CapabilityKind {
  return value === "skill" || value === "workflow" ? value : "all";
}

function parseLifecycle(value: string | null): CapabilityLifecycleFilter {
  return value === "draft" || value === "published" || value === "archived" ? value : "active";
}

function cardPurpose(description: string | null | undefined, materials: string[]) {
  const text = descriptionPlainText(description).trim();
  const purpose = text.split(/(?<=[。！？])|\n/u).map(line => line.trim()).find(line =>
    line && !/^(?:本(?:智能体|助手|能力)(?:是|为)|服务对象\s*[：:]|每次\s*上传|(?:请先?|需先|需要)\s*(?:上传|提供|准备))/u.test(line)
    && !materials.includes(line.replace(/[。！？]$/u, "")));
  return purpose?.replace(/[，,、；;：:]+$/u, "").trimEnd();
}

function statusLabel(item: CapabilityLibraryItem): string {
  if (item.lifecycle.status === "archived") return "已归档";
  if (item.lifecycle.has_published_version && getCapabilityCardEdit(item).hasEditableDraft) return "已发布 · 有草稿";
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
  tone,
  returnTo,
  storeScroll,
  onShare,
  onLifecycle,
}: {
  item: CapabilityLibraryItem;
  tone?: AvatarTone;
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
  const edit = getCapabilityCardEdit(item);
  const editBlockedReason = item.authoring.blocked_reason !== "content_release_managed" && item.authoring.blocked_reason
    && (item.ability_kind === "workflow" || !["not_owner", "no_editable_draft"].includes(item.authoring.blocked_reason))
    ? item.authoring.blocked_reason : null;
  const editBlockedLabel = capabilityEditorBlockedLabel(editBlockedReason) || (editBlockedReason ? ({
    fixed_workflow_read_only: "这是固定流程，当前编辑器无法完整修改其步骤，只能查看。",
    not_owner: "仅创建者或管理员可以编辑。",
    admin_editor_only: "该类型需管理员编辑。",
    no_editable_draft: "暂无可编辑版本。",
    workflow_format_unsupported: "当前编辑器不支持此流程格式。",
  }[editBlockedReason] ?? "当前无法编辑此能力。") : null);
  const showEditMenuItem = Boolean(edit.href);
  // 院内标签行内编辑：能管理（分享/归档）这张卡的人才显示入口，后端再校验。
  const canEditTag = item.lifecycle.can_share || item.lifecycle.can_archive;
  const [tagEditing, setTagEditing] = useState(false);
  // 院内标签显示在卡片上；保存后就地更新，不必重开编辑框才看到。
  const [tag, setTag] = useState(() => String((item as CapabilityLibraryItem & { tag?: string | null }).tag || ""));
  useEffect(() => { setTag(String((item as CapabilityLibraryItem & { tag?: string | null }).tag || "")); }, [item]);
  const glyph = initialGlyph(item.display.name);
  const glyphTone = tone ?? FALLBACK_TONE;
  const hasMenu = showEditMenuItem || canEditTag || item.lifecycle.can_share || item.lifecycle.can_archive || item.lifecycle.can_delete || item.lifecycle.can_uninstall || item.lifecycle.status === "archived";
  const StatusIcon = visual.Icon;
  const lifecycle: typeof item.lifecycle & { runnable_version_created_at?: string | null } = item.lifecycle;
  const versionText = formatVersionDisplay({ versionNumber: lifecycle.runnable_version_number, createdAt: lifecycle.runnable_version_created_at });
  const materials = item.processing_targets || [];
  const purpose = cardPurpose(item.display.description, materials);
  const metadataLabel = `${statusLabel(item)} · ${formatUpdatedAt(item.updated_at)}`;

  return (
    <Card className="clinical-ability-card group flex flex-col gap-0 bg-white">
      <div className="flex items-start gap-2.5">
        {item.ability_kind === "workflow"
          ? <span aria-hidden="true" className="flex size-8 shrink-0 items-center justify-center rounded-full" style={{ background: WORKFLOW_TONE.background, color: WORKFLOW_TONE.fg }}><Workflow className="size-4" /></span>
          : glyph
            ? <span aria-hidden="true" className="flex size-8 shrink-0 items-center justify-center rounded-full text-[13px] font-semibold" style={{ background: glyphTone.background, color: glyphTone.fg }}>{glyph}</span>
            : <span className={`flex size-8 shrink-0 items-center justify-center rounded-full border ${visual.className}`}><StatusIcon className="size-4" aria-hidden="true" /></span>}
        <h2 className="min-w-0 flex-1 line-clamp-1 pt-0.5 text-card-title text-foreground">{item.display.name}</h2>
        {hasMenu ? (
          <DropdownMenu>
            <DropdownMenuTrigger asChild><Button variant="ghost" size="icon" className="-mr-1 size-7 text-muted-foreground" aria-label={`管理 ${item.display.name}`}><MoreHorizontal className="size-4" /></Button></DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              {edit.href ? <DropdownMenuItem asChild><Link href={edit.href} title={capabilityEditorLabel(item.authoring)} onClick={storeScroll}><Pencil className="mr-2 size-4" />{edit.label}</Link></DropdownMenuItem> : null}
              {canEditTag ? <DropdownMenuItem onSelect={() => setTagEditing(true)}><Tag className="mr-2 size-4" />编辑标签</DropdownMenuItem> : null}
              {item.lifecycle.can_share ? <DropdownMenuItem onSelect={() => onShare(item)}><Share2 className="mr-2 size-4" />{item.relations.shared ? "取消分享" : "分享"}</DropdownMenuItem> : null}
              {item.lifecycle.status === "archived" ? <DropdownMenuItem onSelect={() => setTimeout(() => onLifecycle("restore", item), 0)}><RotateCcw className="mr-2 size-4" />恢复</DropdownMenuItem> : null}
              {item.lifecycle.can_archive ? <DropdownMenuItem onSelect={() => setTimeout(() => onLifecycle("archive", item), 0)}><Archive className="mr-2 size-4" />归档</DropdownMenuItem> : null}
              {item.lifecycle.can_uninstall ? <DropdownMenuItem onSelect={() => setTimeout(() => onLifecycle("uninstall", item), 0)}><PackageX className="mr-2 size-4" />卸载</DropdownMenuItem> : null}
              {item.lifecycle.can_delete ? <DropdownMenuItem className="text-danger-fg" onSelect={() => setTimeout(() => onLifecycle("delete", item), 0)}><Trash2 className="mr-2 size-4" />删除</DropdownMenuItem> : null}
            </DropdownMenuContent>
          </DropdownMenu>
        ) : null}
      </div>

      <dl className="mt-2 space-y-1 text-sm leading-5 text-muted-foreground">
        <div className="flex gap-2"><dt className="shrink-0 font-medium text-foreground">用途</dt><dd className="line-clamp-2">{purpose || <Link className="text-primary" href={detailHref} onClick={storeScroll}>查看使用说明</Link>}</dd></div>
        {materials.length > 0 && <div className="flex gap-2"><dt className="shrink-0 font-medium text-foreground">材料</dt><dd>{materials.join("、")}</dd></div>}
      </dl>
      <div className="mt-2.5 flex flex-1 flex-col items-stretch gap-3">
        <div className="flex min-w-0 flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground" title={metadataLabel}>
          {item.ability_kind === "workflow" && <Badge variant="outline">流程</Badge>}
          {tag ? <Badge variant="secondary" data-testid="capability-tag">{tag}</Badge> : null}
          <span>{statusLabel(item)}{versionText ? ` ${versionText}` : ""}</span>
          <span>· {formatUpdatedAt(item.updated_at)}</span>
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
      {tagEditing ? <CapabilityTagEditor skillId={item.skill_id} name={item.display.name} onSaved={setTag} onClose={() => setTagEditing(false)} /> : null}
    </Card>
  );
}

const deleteBlockLabels = new Map([
  ["must_archive_first", "请先归档"],
  ["active_install_exists", "还有人在使用"],
  ["archived_install_exists", "有已归档的安装记录"],
  ["historical_run_exists", "有历史运行记录"],
  ["pinned_session_exists", "仍有对话在使用"],
  ["scheduled_task_exists", "仍有定时任务在使用"],
  ["replacement_target_exists", "它是其他能力的替代项"],
]);

function DeleteBlockReasons({ reasons }: { reasons: string[] }) {
  const labels = new Set<string>();
  const diagnostics = new Set<string>();
  for (const reason of reasons) {
    const label = deleteBlockLabels.get(reason);
    if (label) {
      labels.add(label);
    } else if (/^[\u3400-\u9fff][\u3400-\u9fff、，。；：！？（）\s]*$/u.test(reason)) {
      labels.add(reason);
    } else {
      diagnostics.add(reason);
    }
  }
  if (!labels.size || diagnostics.size) labels.add("还有依赖需要核对");
  return <div className="mt-1">
    <p className="text-danger-fg">暂时不能删除。{Array.from(labels).join("，")}。</p>
    {diagnostics.size > 0 && <AdminTechnicalDetails>{() =>
      <ul>{Array.from(diagnostics, reason => <li key={reason} className="break-all font-mono">{reason}</li>)}</ul>
    }</AdminTechnicalDetails>}
  </div>;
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
              {impact ? <div className="rounded-md border border-faint bg-surface-subtle p-2 text-xs">历史运行 {impact.historical_run_count}，有效安装 {impact.active_install_count}，定时任务 {impact.scheduled_task_count}，市场记录 {impact.listing_count}。{blockedDelete ? <DeleteBlockReasons reasons={impact.delete_block_reasons} /> : null}{blockedArchive ? <div className="mt-1 text-warning-fg">当前不允许归档。</div> : null}</div> : null}
              {op.action === "uninstall" ? <p>卸载后你将无法通过这次安装使用该能力。</p> : null}
              {op.action === "delete" ? <p className="text-danger-fg">删除后无法恢复。{blockedDelete && isAdmin ? "强制删除可能同时移除相关记录。" : null}</p> : null}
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
  const agentGroup = searchParams.get("group")?.trim() ?? "";
  const page = parseCapabilityPage(searchParams.get("page"));
  const returnTo = useMemo(() => capabilityCurrentHref(pathname, queryString), [pathname, queryString]);
  const [queryInput, setQueryInput] = useState(query);
  const [result, setResult] = useState<CapabilityLibraryResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [permissionDenied, setPermissionDenied] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);
  const [flags, setFlags] = useState({ skill_studio: false });
  const [pendingOp, setPendingOp] = useState<PendingLifecycleOp | null>(null);
  const [executing, setExecuting] = useState(false);
  const [groups, setGroups] = useState<AgentGroup[]>([]);
  const isAdmin = user?.role === "admin";
  const canCreate = user?.role === "member" || isAdmin;
  const canUseGroups = canCreate;
  const userId = user?.user_id;
  const title = "能力";

  useEffect(() => { setQueryInput(query); }, [query]);
  useEffect(() => {
    let active = true;
    void getFeatureFlagsResult().then((response) => {
      if (active) setFlags({ skill_studio: response.flags.skill_studio });
    }).catch(() => undefined);
    return () => { active = false; };
  }, []);

  // 院内「智能体组」平铺筛选：只列本人可见的组（接口按登录账号返回）。
  useEffect(() => {
    if (!userId || !canUseGroups) { setGroups([]); return; }
    let active = true;
    void listAgentGroups({ page: 1, page_size: 100 }).then((response) => {
      if (active) setGroups(response.items || []);
    }).catch(() => { if (active) setGroups([]); });
    return () => { active = false; };
  }, [canUseGroups, userId]);

  const load = useCallback(async () => {
    setLoading(true); setError(null); setPermissionDenied(false);
    try {
      const listQuery = { presentation, kind, relation, lifecycle, sort: "updated_at" as const, q: query || undefined, category: category || undefined, processing_target: processingTarget || undefined, page, page_size: 24 };
      const data = agentGroup
        ? await listCapabilityLibraryByAgentGroup({ ...listQuery, agent_group_id: agentGroup })
        : await listCapabilityLibrary(listQuery);
      setResult(data);
    } catch (loadError) {
      setResult(null);
      if (loadError instanceof ApiRequestError && (loadError.status === 401 || loadError.status === 403)) setPermissionDenied(true);
      else setError(loadError instanceof Error ? loadError.message : "能力列表加载失败");
    } finally { setLoading(false); }
  }, [agentGroup, category, kind, lifecycle, page, presentation, processingTarget, query, relation]);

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
      if (pendingOp.action === "uninstall") { if (!pendingOp.installId) throw new Error("找不到你安装此能力的记录"); await uninstallMarketSkill(pendingOp.installId); }
      toast.success(`${ACTION_LABELS[pendingOp.action].verb}完成`); setPendingOp(null); await load();
    } catch (lifecycleError) { toast.error(lifecycleError instanceof Error ? lifecycleError.message : "操作失败"); }
    finally { setExecuting(false); }
  }

  const totalPages = Math.max(1, Math.ceil((result?.total ?? 0) / (result?.page_size ?? 24)));
  const hasFilters = kind !== "all" || relation !== "all" || lifecycle !== "active" || Boolean(query) || Boolean(category) || Boolean(processingTarget) || Boolean(agentGroup) || presentation !== "all";
  const toneByGlyph = buildToneMap((result?.items ?? []).map((item) => item.display.name));

  const kindTabs: Array<{ value: CapabilityKind; label: string; count: number }> = [
    { value: "all", label: "全部", count: result?.kind_facets.all ?? 0 },
    { value: "skill", label: "单项能力", count: result?.kind_facets.skill ?? 0 },
    { value: "workflow", label: "流程", count: result?.kind_facets.workflow ?? 0 },
  ];

  return (
    <>
      <Header fixed breadcrumbs={[{ label: "首页", href: "/" }, { label: title }]} />
      <Main className="space-y-5">
        <section className="flex flex-col gap-4 md:flex-row md:items-start md:justify-between">
          <div><h1 className="text-page-title">{title}</h1><p className="mt-2 text-sm text-muted-foreground">{user?.role === "viewer" ? "查看有权访问的能力。" : "你能用的能力都在这里。一个能力一张卡，跑一份还是很多份，运行时再选。"}</p></div>
          <div className="flex flex-wrap gap-2">
            <CapabilityManagementToolsMenu role={user?.role} />
            {canCreate && flags.skill_studio ? <>
              <Button asChild><Link href="/skill-studio">去创作中心创建<ArrowRight className="size-4" /></Link></Button>
            </> : null}
          </div>
        </section>

        <section aria-label="能力类型" className="flex flex-wrap items-center gap-x-6 border-b border-faint">
          {kindTabs.map((tab) => <button key={tab.value} type="button" aria-label={`${tab.label}：${tab.count} 个能力`} aria-pressed={kind === tab.value} onClick={() => updateQuery({ kind: tab.value, page: 1 })} className={`-mb-px flex items-center gap-2 border-b-2 px-1 pb-2.5 pt-1 text-body-medium transition-colors ${kind === tab.value ? "border-primary text-primary" : "border-transparent text-muted-foreground hover:text-foreground"}`}><span>{tab.label}</span><span className="text-caption tabular-nums">{tab.count}</span></button>)}
        </section>

        {canUseGroups && groups.length > 0 ? <section aria-label="按智能体组筛选" className="clinical-ability-groups">
          <span className="clinical-ability-groups-label">智能体组</span>
          <button type="button" aria-pressed={!agentGroup} onClick={() => updateQuery({ group: null, page: 1 })} className="clinical-ability-group">全部</button>
          {groups.map((group) => (
            <button key={group.id} type="button" aria-pressed={agentGroup === group.id} onClick={() => updateQuery({ group: group.id, page: 1 })} className="clinical-ability-group" title={group.description || undefined}>{group.name}<span className="clinical-ability-group-count">{group.member_count ?? 0}</span></button>
          ))}
        </section> : null}

        <section aria-label="能力筛选">
          <form onSubmit={applySearch} className="grid gap-3 xl:grid-cols-[minmax(220px,1fr)_170px_170px_190px_auto]">
            <div className="relative"><Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" /><Input aria-label="搜索能力" value={queryInput} onChange={(event) => setQueryInput(event.target.value)} className="pl-9" placeholder="搜索名称、说明" /></div>
            <Select value={processingTarget || "all"} onValueChange={(value) => updateQuery({ processing_target: value, page: 1 })}><SelectTrigger aria-label="处理什么"><SelectValue /></SelectTrigger><SelectContent><SelectItem value="all">处理什么：全部</SelectItem>{["病历", "表格", "文档", "文字"].map(value => <SelectItem key={value} value={value}>{value}</SelectItem>)}</SelectContent></Select>
            <Select value={relation} onValueChange={(value) => updateQuery({ relation: value as CapabilityRelation, page: 1 })}><SelectTrigger aria-label="按归属筛选"><SelectValue /></SelectTrigger><SelectContent>{RELATION_OPTIONS.map((option) => <SelectItem key={option.value} value={option.value}>{option.label}</SelectItem>)}</SelectContent></Select>
            <Select value={lifecycle} onValueChange={(value) => updateQuery({ lifecycle: value as CapabilityLifecycleFilter, page: 1 })}><SelectTrigger aria-label="按状态筛选"><SelectValue /></SelectTrigger><SelectContent><SelectItem value="active">当前有效</SelectItem><SelectItem value="draft">个人草稿</SelectItem><SelectItem value="published">已发布</SelectItem><SelectItem value="archived">已归档</SelectItem></SelectContent></Select>
            <Button type="submit">搜索</Button>
          </form>
          {hasFilters ? <div role="status" aria-label="当前能力筛选" className="mt-3 flex justify-end border-t border-faint pt-3"><Button type="button" size="sm" variant="outline" onClick={clearFilters} aria-label="清除筛选，查看全部能力">清除筛选</Button></div> : null}
        </section>

        {permissionDenied ? <Alert variant="destructive"><AlertDescription>当前账号无权访问能力。请重新登录或联系管理员核对账号角色。</AlertDescription></Alert>
          : error ? <Alert variant="destructive"><AlertDescription className="flex flex-wrap items-center justify-between gap-3"><span>能力列表加载失败：{error}</span><Button size="sm" variant="outline" onClick={() => setReloadKey((value) => value + 1)}>重新加载</Button></AlertDescription></Alert>
            : loading ? <section aria-label="正在加载能力" className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,280px),1fr))] items-start gap-4">{Array.from({ length: 6 }).map((_, index) => <Skeleton key={index} className="h-[128px] rounded-lg" />)}</section>
              : result && result.items.length > 0 ? <>
                <div className="flex items-center justify-between text-caption text-muted-foreground"><span>共 {result.total} 个能力</span><span>第 {result.page} / {totalPages} 页</span></div>
                <section aria-label="能力列表" className="clinical-ability-grid">{result.items.map((item) => <CapabilityCard key={item.skill_id} item={item} tone={toneByGlyph.get(initialGlyph(item.display.name) ?? "")} returnTo={returnTo} storeScroll={storeScroll} onShare={(value) => void handleShare(value)} onLifecycle={requestLifecycle} />)}</section>
                {totalPages > 1 ? <nav aria-label="能力分页" className="flex items-center justify-center gap-2"><Button variant="outline" disabled={page <= 1} onClick={() => updateQuery({ page: Math.max(1, page - 1) })}><ChevronLeft className="size-4" />上一页</Button><Button variant="outline" disabled={page >= totalPages} onClick={() => updateQuery({ page: Math.min(totalPages, page + 1) })}>下一页<ChevronRight className="size-4" /></Button></nav> : null}
              </> : <section className="rounded-md border border-border bg-surface">{hasFilters ? <EmptyState icon={<Search />} title="没有符合条件的能力" description="调整类型、归属、状态、分类或关键词后重试。" action={<Button variant="outline" onClick={clearFilters}>清除筛选</Button>} /> : <EmptyState icon={<Sparkles />} title="暂时没有可用能力" description="当前账号还没有可用的能力。" action={canCreate && flags.skill_studio ? <Button asChild variant="outline"><Link href="/skill-studio">去创作中心创建</Link></Button> : undefined} />}</section>}
      </Main>
      <LifecycleConfirmDialog op={pendingOp} executing={executing} isAdmin={isAdmin} onCancel={() => !executing && setPendingOp(null)} onConfirm={() => void executeLifecycle()} />
    </>
  );
}

"use client";
import { capabilityEditorLabel, capabilityEditorBlockedLabel } from '@/lib/capability-editor';

import Link from "next/link";
import { Fragment, type FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import {
  Archive,
  ArrowRight,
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
import { getSkillPrimaryRunHref } from "@/lib/skill-launch";
import { getPageScrollTop, scrollPageTo } from "@/lib/page-scroll";
import { ProductMobileNavTrigger } from "@/components/layout/product-mobile-nav-trigger";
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

const CAPABILITY_MANAGEMENT_SECTIONS: { label: string; items: { label: string; href: string; flag?: "product_registry_v1" }[] }[] = [
  {
    label: "管理与交付",
    items: [
      { label: "能力管理", href: "/skills" },
      { label: "市场管理", href: "/admin-market" },
      { label: "内容发布", href: "/skill-assets" },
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

export function CapabilityManagementToolsMenu({ role, productRegistryEnabled, className }: { role?: string; productRegistryEnabled: boolean; className?: string }) {
  if (role !== "admin") return null;
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild><Button variant="outline" aria-label="能力管理工具" className={className}><Wrench className="size-[19px]" />能力管理工具</Button></DropdownMenuTrigger>
      <DropdownMenuContent align="end" aria-label="能力管理工具菜单">
        {CAPABILITY_MANAGEMENT_SECTIONS.map((section, index) => {
          const items = section.items.filter((item) => item.flag !== "product_registry_v1" || productRegistryEnabled);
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
  tone: assignedTone,
}: {
  item: CapabilityLibraryItem;
  returnTo: string;
  storeScroll: () => void;
  onShare: (item: CapabilityLibraryItem) => void;
  onLifecycle: (action: LifecycleAction, item: CapabilityLibraryItem) => void;
  /** 首字配色，由列表按出现顺序统一分配（见 buildToneMap）；Workflow 不用这个值。 */
  tone?: AvatarTone;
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
  // 色块/字形：Workflow 与 Skill 分开（用户口径 2026-09-27："他工作流和 Skills 是不同的图标吧"）——
  // Workflow 用 Workflow 字形 + 浅紫底；Skill 用标题首字/首字母，配色由列表分配（口径 2026-09-28）。
  const isWorkflow = item.ability_kind === "workflow";
  const initial = isWorkflow ? null : initialGlyph(item.display.name);
  const tone = isWorkflow ? WORKFLOW_TONE : (assignedTone ?? FALLBACK_TONE);
  /* 每张卡片都有「查看详情」，指向能力详情页 `/skills/<skill_id>`（上游 PR5
     `55e603fb` 的口径，合并前 HEAD 与 origin/main 都是这一行）。
     本地改造稿这里写成了"只有 agent_detail_available 才显示、且指向 /agents/<id>"，
     于是 14 张 skill 卡片一个「查看详情」都不渲染 —— 用户 2026-10-12 报回：
     "我的能力页面，卡片列表是不是有个查看详情，我们没展示出来？" */
  const detailHref = `/skills/${encodeURIComponent(item.skill_id)}?returnTo=${encodeURIComponent(returnTo)}`;
  /* 用户口径（2026-10-12）："查看详情，改为版本，黑色，然后再上面加一行编辑，跳转到专业编辑页面，
     版本详情里面有个专业编辑按钮，你看下转跳链接" ——
     目标逐字对齐版本详情页那颗「专业编辑」按钮（`SkillDetailPage.tsx:193`）：
       `/skills/<skillId>/edit?version_id=<当前版本>`，并带 `returnTo=<版本详情页自己>`。
     `/skills/<id>/edit` 是通用入口页，会按能力类型再跳到流程/工作台/编辑对应的专业编辑器
     （`getLegacySkillStudioEntryHref`），所以它覆盖了原先那条 `authoring.editor_url`。
     版本号取 `resolved_version_id`（后端选定的可运行版本，等于详情页默认选中的那个），
     没有就退回 `editable_version_id`；两个都没有就不给「编辑」入口。 */
  const editVersionId = item.resolved_version_id || item.lifecycle.editable_version_id || null;
  /* 「专业编辑」按钮的 returnTo 是**带 version_id 的详情页**（SkillDetailPage 里的 selfHref），
     所以这里照抄两层：编辑 → /skills/<id>/edit?version_id=<v>，其 returnTo = 带 version_id 的详情页。
     实测那条按钮的 href 形如
       /skills/<id>/edit?version_id=<v>&returnTo=%2Fskills%2F<id>%3Fversion_id%3D<v>%26returnTo%3D%252Fmy-skills */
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
  const showEditorAction = Boolean(
    item.authoring.editor_url
    && (!item.lifecycle.has_published_version || item.lifecycle.has_unpublished_changes || item.authoring.editor_kind === 'form'),
  );
  const showEditMenuItem = Boolean(
    item.authoring.editor_url
    && item.authoring.editor_kind !== 'form'
    && item.lifecycle.has_published_version
    && !item.lifecycle.has_unpublished_changes,
  );
  /* 「查看详情」挪进行尾 ⋮ 之后，⋮ 必须恒在：detailHref 现在是无条件的，
     所以这里把它并进 hasMenu，否则草稿/无管理动作的卡片会连 ⋮ 一起消失，
     「查看详情」就没入口了（用户口径 2026-10-12："卡片列表的查看详情放到下拉里就行"）。 */
  const hasMenu = Boolean(detailHref) || showEditMenuItem || item.lifecycle.can_share || item.lifecycle.can_archive || item.lifecycle.can_delete || item.lifecycle.can_uninstall || item.lifecycle.status === "archived";
  const kindLabel = isWorkflow ? "Workflow" : "Skill";
  const metadataLabel = `${kindLabel}${item.presentation === "agent" ? " · 智能体" : ""} · ${statusLabel(item)} · ${formatUpdatedAt(item.updated_at)}`;

  return (
    /* 用户口径（2026-09-27）："我让 GPT 帮我优化的列表样式，给它抄过来" ——
       照参考 HTML 的 .card / .card-top / .card-bottom 重排：
       圆角 18、min-height 128、hover 上浮 2px；
       左上 42×42 圆角色块（13px 圆角）放通用字形，标题+两行说明排在它右边；
       底部一行：[Skill][状态][更新于…] + 右侧「运行」胶囊按钮（76×38、圆角 20）。
       **口径变更（2026-10-02）**：用户"卡片的边框去掉，用阴影来代替" ——
       去掉浅蓝描边（原来要压 ui-base-v2.css 的 border-color，所以带 `!`），
       改成只靠阴影分层：默认一层近距离柔和阴影，hover 加深并上浮。
       阴影前面的 `!` 仍然必须：ui-base-v2.css 里有
       `html body [data-slot="card"]{background:#fff;border-color:var(--ui-line);box-shadow:var(--ui-shadow-card)}`，
       优先级比类选择器高，不加 !important 会被压回 `0 12px 32px` 那套 token（实测过）。 */
    <Card className="group flex min-h-[128px] flex-col rounded-[18px] !border-0 !bg-white px-[16px] pb-[13px] pt-[14px] !shadow-[0_2px_8px_rgba(41,83,140,0.07),0_10px_24px_-12px_rgba(41,83,140,0.18)] transition-[transform,box-shadow] duration-200 hover:-translate-y-[2px] hover:!shadow-[0_6px_16px_rgba(41,83,140,0.10),0_18px_36px_-14px_rgba(41,83,140,0.26)]">
      <div className="flex min-w-0 items-start gap-[11px]">
        <span
          className="grid size-[42px] shrink-0 place-items-center rounded-[13px] border text-[20px] font-semibold leading-none"
          style={{ background: tone.background, borderColor: AVATAR_BORDER, color: tone.fg }}
        >
          {isWorkflow
            ? <Workflow className="size-[22px]" aria-hidden="true" />
            : initial
              ? <span aria-hidden="true">{initial}</span>
              : <Sparkles className="size-[22px]" aria-hidden="true" />}
        </span>
        <div className="min-w-0 flex-1">
          {/* 标题字号：16px（与参考 HTML 在**同一浏览器**里渲染出来的计算值一致：
              .card-title 字号 16 / 行高 21.6 / 字重 700）。
              颜色：用户口径（2026-09-28）"my-skills，下面的卡片列表，卡片列表里面的标题，颜色 #000000"
              —— 由参考稿的深蓝 #172c55（rgb(23,44,85)）改成纯黑。 */}
          <h2 className="line-clamp-1 text-[16px] font-bold leading-[1.35] text-[#000000]">{item.display.name}</h2>
          {/* 说明固定占两行的高度（12px × 1.55 × 2 = 37.2 → 38px）：
              用户口径（2026-09-27）："怎么人家的高度都是统一的，你做的这个高度有高有低？" ——
              一行说明的卡片原来是 128（min-height），两行的是 143，同排里高矮不一。
              固定两行高度 + 网格不再用 items-start（默认 stretch），所有卡片就是同一个高度。
              字号：用户口径（2026-09-28）"标题下面的描述字号减小，说的是卡片儿列表" ——
              13px → 12px，两行高度随之 41 → 38px（否则同一排卡片又会高矮不一）。 */}
          <p className="mt-[5px] line-clamp-2 min-h-[38px] text-[12px] leading-[1.55] text-[#7386a3]">{item.display.description || "暂无说明"}</p>
        </div>
        {hasMenu ? (
          <DropdownMenu>
            <DropdownMenuTrigger asChild><Button variant="ghost" size="icon" className="-mr-1 size-7 shrink-0 text-[#6f84a5]" aria-label={`管理 ${item.display.name}`}><MoreHorizontal className="size-4" /></Button></DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              {/* 用户口径（2026-10-12）："查看详情，改为版本，黑色，然后再上面加一行编辑，
                  跳转到专业编辑页面" —— 菜单前两行固定是「编辑 / 版本」，文字取黑色。
                  黑色必须显式写在 <Link> 上：⋮ 菜单里的 <a> 继承 globals.css 的链接色
                  （实测计算值 rgb(14,165,183) 青色，旁边「分享/归档」是 rgb(15,28,46)），
                  而 `a:hover` 的优先级高于普通工具类，所以 hover 也要一起写。
                  `title={capabilityEditorLabel(item.authoring)}` 是上游 2026-10-13（入口审计）
                  补的：悬停能看出这一条到底会跳到哪种编辑表单。 */}
              {editHref ? <DropdownMenuItem asChild><Link className="text-[#000000] hover:text-[#000000]" href={editHref} title={capabilityEditorLabel(item.authoring)} onClick={storeScroll}><Pencil className="mr-2 size-4" />编辑</Link></DropdownMenuItem> : null}
              {/* 图标：原来沿用「查看详情」的 Eye，改名成「版本」之后语义就不对了
                  （用户口径 2026-10-12："把版本的图标改一下"）—— 换成 History（逆时针时钟）。 */}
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

      {/* 卡片底部这行元信息保持本地 UI v2 的胶囊样式（上游把它改成了 Badge + 网格布局，
          并按上游位置再渲染一次描述 —— 描述在本文件第 326 行已经渲染过，照上游并入会重复）。 */}
      <div className="mt-[9px] flex min-w-0 flex-wrap items-center gap-[7px]" title={metadataLabel}>
        <span className="inline-flex h-[23px] items-center rounded-full border border-[#e1edff] bg-[#edf5ff] px-[9px] text-[12px] leading-none text-[#2878e9]">{kindLabel}</span>
        {item.presentation === "agent" ? <span className="inline-flex h-[23px] items-center rounded-full border border-[#eee1ff] bg-[#f5edff] px-[9px] text-[12px] leading-none text-[#7439dc]">智能体</span> : null}
        <span className={`inline-flex h-[23px] items-center rounded-full border px-[9px] text-[12px] leading-none ${statusPillClass(item)}`}>{statusLabel(item)}</span>
        <span className="whitespace-nowrap text-[12px] text-[#788aa4]">{formatUpdatedAt(item.updated_at)}</span>
        <div className="ml-auto flex shrink-0 items-center gap-[7px]">
          {item.authoring.view_url ? <Button asChild size="sm" variant="outline" className="h-8 px-3 text-xs"><Link href={item.authoring.view_url} onClick={storeScroll}>查看</Link></Button> : null}
          {showEditorAction && item.authoring.editor_url ? (
            <Button asChild size="sm" variant="ghost" className="h-[32px] px-[8px] text-[12px] text-[#5b6b85]"><Link href={item.authoring.editor_url} title={capabilityEditorLabel(item.authoring)} onClick={storeScroll}><Pencil className="size-3.5" />继续编辑</Link></Button>
          ) : null}
          {item.availability.can_launch ? (
            <Button asChild size="sm" variant="outline" className="h-[38px] min-w-[76px] rounded-full border-[#d9e7f8] bg-white px-[13px] text-[13px] font-semibold text-[#183a70] shadow-none hover:border-[#bdd8fb] hover:bg-[#f5f9ff] hover:text-[#183a70]"><Link href={launchHref} onClick={storeScroll}><Play className="size-4 fill-[#1680ff] text-[#1680ff]" />运行</Link></Button>
          ) : null}
          {!item.availability.can_launch && !showEditorAction ? (
            <span className="rounded-full bg-surface-subtle px-[10px] py-[6px] text-[12px] text-muted-foreground">
              {item.authoring.blocked_reason === "admin_editor_only" ? "该类型需管理员编辑" : capabilityUnavailableLabel(item.availability.reason)}
            </span>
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
  const page = parseCapabilityPage(searchParams.get("page"));
  const returnTo = useMemo(() => capabilityCurrentHref(pathname, queryString), [pathname, queryString]);
  const [queryInput, setQueryInput] = useState(query);
  const [result, setResult] = useState<CapabilityLibraryResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [permissionDenied, setPermissionDenied] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);
  const [flags, setFlags] = useState({ skill_studio: false, product_registry_v1: false });
  const [pendingOp, setPendingOp] = useState<PendingLifecycleOp | null>(null);
  const [executing, setExecuting] = useState(false);
  const isAdmin = user?.role === "admin";
  const canCreate = user?.role === "member" || isAdmin;
  // 横幅 h1 文案。2026-09-27 曾经按用户口径从"我的能力"改成"能力广场"，2026-09-28 用户又要求改回
  // （"能力广场改成我的能力"）—— 注意 /market 那个页面才叫"能力广场"（见 product-capability-registry.json
  // 的 agents.market），这里改回"我的能力"后两个页面不再重名。
  const title = "我的能力";

  useEffect(() => { setQueryInput(query); }, [query]);
  useEffect(() => {
    let active = true;
    void getFeatureFlagsResult().then((response) => {
      if (active) setFlags({ skill_studio: response.flags.skill_studio, product_registry_v1: response.flags.product_registry_v1 });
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
    { value: "all", label: "全部", count: result?.kind_facets.all ?? 0 },
    { value: "skill", label: "Skill", count: result?.kind_facets.skill ?? 0 },
    { value: "workflow", label: "Workflow", count: result?.kind_facets.workflow ?? 0 },
  ];

  return (
    <>
      {/* 手机端「打开产品导航」按钮。历史：
          2026-09-26 用户口径："我已经把展开按钮的标准制定好了，为什么到新的页面你又重复写轮子"
            —— 于是改用全站唯一实现 `ProductMobileNavTrigger`（标准写在那个文件里）。
          2026-09-27 用户口径："能力广场，展开图标不要加背景，也不要单独加一行，
            和新建对话展开图标一致即可" —— 于是做成和 /chat 完全一样的写法：
            绝对定位 left:12 / top:10、`bare`（无底色）、浮在横幅上，不再单独占一行。
            （对照 chat/layout.tsx:108-113 的写法。） */}
      <div className="absolute left-[12px] top-[10px] z-30 md:hidden">
        <ProductMobileNavTrigger bare />
      </div>
      {/* 用户口径（2026-09-27）："人家的参考 UI 里面那个切换的工具栏明明是在背景图上面的，
          到你这儿就变到背景图下面去了" —— 所以工具栏（类型切换 + 页面级动作）作为 children
          传给横幅，压在横幅内部靠底；背景底仍然不带（用户口径："这个工具栏的背景…可以去掉"）。
          这一条仍然是 DOM 里第一个 <section>：actions.dom.test.tsx 的 header() 取的就是它。 */}
      <CapabilityLibraryHero
        title={title}
        description="统一查看你能使用或继续编辑的 Skill 与 Workflow。"
        query={queryInput}
        onQueryChange={setQueryInput}
        onSubmit={applySearch}
        className="caplib-hero"
      >
        {/* 用户口径（2026-09-27）："重点把工具栏和排序栏按这个样式搬过来，其他的不要动"。
            工具栏照参考 HTML（index.html）的 .tabs / .hero-actions 原值：
            · 类型标签：18px 文字 + 计数（计数 #7084a7），选中项蓝色加粗 + 底部 3px 蓝下划线
              （不是实心胶囊了），间距 34px，贴横幅底边（下划线离底 6px）；
            · 右侧动作：50px 高、圆角 12px、16px/600，前者白底浅边（#dce6f2 / #17366f）、
              后者蓝底白字（#1677ff），离横幅底 42px。
            这一条仍是 DOM 里第一个 <section>（actions.dom.test.tsx 的 header() 取它）。 */}
        <section className="relative w-full">
          {/* 用户口径（2026-09-27）："那个管理能力工具那一栏，稍稍往下一丢丢" ——
              底部内边距 32px → 26px，两个按钮整体下移 6px（导航条与按钮都还在横幅底边之上）。
              随后（同日）："能力管理工具右间距加大；创作者中心的右间距和它（中间间距）一样；
              创作者中心的右间距太大了，需要减小一点" —— 实测改前：中间间距 20px、到横幅右边界 64px；
              当时两者都取 40px：中间 gap 20→40（加大），右边界用 -mr-[24px] 从 64 收到 40（减小）。
              再后（同日）："能力管理工具的右边距缩小一半" —— 只把**两按钮之间的间距** 40 → 20；
              「进入创作中心」到横幅右边界的 40px 未动（用户若指的是它，改这里即可）。
              手机端单独处理（用户口径 2026-09-27："手机端的这几块儿也要单独优化一下"）：
              · gap 20 → 10、不再用 -mr-[24px]（否则按钮被推出内容右边界：实测 431 视口下右边缘跑到 431，
                而内容右界是 407）；
              · 页签不再 absolute（见下），所以这里留一点底部间距即可。
              2026-09-28（用户口径："创作者中心按钮是不是也得对齐" → 选择"对齐到列表右界"）：
              `sm:-mr-[24px]` 已删除，按钮行右边缘回到内容右界（桌面 1332 / 右距 64），
              与页签行、排序栏、卡片网格同一条竖线。注意这一条**回退了 9-27"右间距太大，减小一点"
              那次的 40px**，也和参考 HTML（.hero-actions right:28 vs .content padding 48，故意凸出 20px）
              不同 —— 是用户 2026-09-28 重新选的。 */}
          <div className="flex flex-wrap items-center justify-end gap-[10px] pb-[10px] sm:gap-[20px] sm:pb-[26px]">
            <CapabilityManagementToolsMenu
              role={user?.role}
              productRegistryEnabled={flags.product_registry_v1}
              className="h-[42px] gap-[8px] rounded-[12px] border-[color:#dce6f2] bg-white/95 px-[22px] text-[14px] font-semibold text-[#17366f] !shadow-[0_2px_8px_rgba(41,83,140,0.10),0_10px_24px_-12px_rgba(41,83,140,0.22)] transition-shadow hover:bg-white hover:!shadow-[0_6px_16px_rgba(41,83,140,0.14),0_18px_36px_-14px_rgba(41,83,140,0.30)]"
            />
            {/* 用户口径（2026-09-27）："鼠标一过去，它那个字儿就变黑了" —— 因为 Button asChild 渲染成
                <a>，globals.css:273 的 `a:hover{color:var(--accent-hover)}`（元素+伪类，优先级 0,1,1）
                压过了 `text-white`（0,1,0）。所以这里显式加 `hover:text-white`（0,2,0）把它盖回去；
                阴影也换成蓝色辉光版，鼠标悬停再加深一档。 */}
            {/* 用户口径（2026-10-13）："把能力库页面，创建能力按钮和进入创作者中心按钮位置、颜色、图标对调一下"
                —— 两颗按钮整体互换（标签与 href 不换，只换位次与外观）：
                  原来是「创建能力」白底无图标在左、「进入创作中心」蓝底 + ArrowRight 在右；
                  现在是「进入创作中心」白底无图标在左、「创建能力」蓝底 + ArrowRight 在右。
                href 两条都保持原样：CapabilityLibraryPage.actions.dom.test.tsx:222-223 断言的就是
                /skill-studio 与 /skill-studio/create?returnTo=%2Fmy-skills（并按标签取，不看顺序）。
                蓝底那颗要把主色留给自己，所以左边的 `hover:text-white` 规则只跟着蓝底走。 */}
            {canCreate && flags.skill_studio ? <Button asChild className="h-[42px] gap-[8px] rounded-[12px] border-[color:#dce6f2] bg-white/95 px-[22px] text-[14px] font-semibold text-[#17366f] !shadow-[0_2px_8px_rgba(41,83,140,0.10),0_10px_24px_-12px_rgba(41,83,140,0.22)] transition-shadow hover:bg-white hover:!shadow-[0_6px_16px_rgba(41,83,140,0.14),0_18px_36px_-14px_rgba(41,83,140,0.30)]"><Link href="/skill-studio">进入创作中心</Link></Button> : null}
            {canCreate && flags.skill_studio ? <Button asChild className="h-[42px] gap-[8px] rounded-[12px] border-[color:#1677ff] bg-[#1677ff] px-[22px] text-[14px] font-semibold text-white !shadow-[0_2px_10px_rgba(22,119,255,0.30),0_12px_28px_-12px_rgba(22,119,255,0.60)] transition-shadow hover:bg-[#1677ff]/90 hover:text-white hover:!shadow-[0_6px_18px_rgba(22,119,255,0.38),0_20px_40px_-16px_rgba(22,119,255,0.72)]"><Link href={withStudioReturnTo("/skill-studio/create", returnTo)}>创建能力<ArrowRight className="size-[19px]" /></Link></Button> : null}
          </div>
          {/* 页签：桌面端 absolute 贴在横幅底边（下划线离底 6px）；**手机端回到正常文档流**，
              排在按钮行下面，否则按钮换行后会和页签重叠（实测 431 视口：按钮 281–323、页签 303–359，
              重叠 20px，正是用户截图里被压住的那块）。gap 也收窄到 24px 以适配窄屏。
              2026-10-13 用户报"创建能力等三个按钮点不动，只有点字才能点动" —— 根因就在这行：
              桌面端它是 `inset-x-0` 的 absolute 容器（实测 1242×56，y 283–339），右侧那一大片
              **空区**正好压住右上三颗按钮的下半 20px（按钮 y 261–303）；它自己是透明的、没有 handler，
              于是点在按钮下半截就落在它身上（只有中间那条文字带 y≈272–282 在 283 之上，所以"点字才行"）。
              页签本身在左侧（实测 x 294–540），与右侧按钮（x 1084–1536）没有水平重叠，
              所以这里只要让"容器不吃点击"即可，不必动任何位置/视觉：
              容器 pointer-events-none，页签按钮自己 pointer-events-auto。 */}
          <div role="group" aria-label="能力类型" className="pointer-events-none flex flex-wrap items-center gap-[24px] sm:absolute sm:inset-x-0 sm:-bottom-[10px] sm:gap-[34px]">
            {kindTabs.map((tab) => (
              <button
                key={tab.value}
                type="button"
                aria-label={`${tab.label}：${tab.count} 个能力`}
                aria-pressed={kind === tab.value}
                onClick={() => updateQuery({ kind: tab.value, page: 1 })}
                className={`pointer-events-auto relative flex h-[56px] items-center text-[14px] transition-colors ${kind === tab.value ? "font-bold text-[#1677ff]" : "text-[#1e427c] hover:text-[#1677ff]"}`}
              >
                <span>{tab.label}</span>
                <span className={`ml-[7px] ${kind === tab.value ? "text-[#1677ff]" : "text-[#7084a7]"}`}>{tab.count}</span>
                {kind === tab.value ? <span aria-hidden="true" className="absolute inset-x-0 bottom-[6px] h-[3px] rounded-[3px] bg-[#1677ff]" /> : null}
              </button>
            ))}
          </div>
        </section>
      </CapabilityLibraryHero>
      {/* 背景：用户口径（2026-09-27）"去看对话详情那个页面的背景色，把那个背景色拿到能力库来"。
          实测对话详情页（/chat/<id>）：正文区是**纯白 #ffffff**（chat-hero.css 里
          [data-slot=sidebar-inset].ch-session-canvas 与 html body .ch-session-page 都写死 #ffffff），
          那一层彩色光晕只属于**新建会话页**（/chat，.chat-canvas-glow）。
          能力库这里底层本来就是纯白（SidebarInset = rgb(255,255,255)），故不再叠加任何背景，
          与对话详情页保持一致。 */}
      {/* 列表板块水平边距：用户口径（2026-09-28）"能力列表整个列表板块的左右间距加大"。
          Main 自带 `px-4 md:px-6 xl:px-8`，在本机 14px 根字号下等于 14/21/28px，比横幅内容列
          （CapabilityLibraryHero 的 `px-[24px] sm:px-[48px] lg:px-[64px]`）窄 36px —— 实测桌面下
          卡片左边 258 而标题/页签左边 294、右侧 28 vs 64，卡片往外凸出去。这里用同一套断点覆盖，
          让卡片网格、排序栏与横幅标题/页签在同一条竖线上。
          底部留白：用户口径（2026-09-29）"我的能力页面底部加空白间距" —— 原来卡片贴着滚动区底边，
          加 `!pb-[88px]`；数值与「管理中心」页一致（那里也是 `!pb-[88px]`），要调只改这一个类。 */}
      <Main className="space-y-5 !px-[24px] !pb-[88px] sm:!px-[48px] lg:!px-[64px]">
        <section aria-label="能力筛选" className="caplib-filters flex flex-wrap items-center justify-start gap-x-4 gap-y-3 sm:justify-end">
          {/* 用户口径（2026-09-27）："能力列表 / 共 13 个能力 把这俩去掉" —— 这一行左侧的区块标题
              和总数都删掉了，只留右侧三个筛选（整行右对齐）。
              关键词搜索在顶部横幅里（同一个 queryInput / applySearch），这里不放第二个搜索框。 */}
          <div className="flex flex-wrap items-center gap-[2px]">
            {hasFilters ? <div role="status" aria-label="当前能力筛选"><Button type="button" size="sm" variant="ghost" className="text-muted-foreground" onClick={clearFilters} aria-label="清除筛选，查看全部能力">清除筛选</Button></div> : null}
            {/* 边框：用户口径（2026-09-27）"把那个排序栏儿，就那 3 个排序的边框去掉，不要边框了"。
                注意 ui-base-v2.css 有一条 `html body [data-slot="select-trigger"]{border-color:var(--ui-line)}`
                的全局规则（优先级高于类选择器），所以这里用行内 `borderWidth: 0` 直接去掉边框宽度；
                底色仍是白色（参考 HTML 的 #dce6f2 描边已按用户要求移除）。 */}
            <Select value={relation} onValueChange={(value) => updateQuery({ relation: value as CapabilityRelation, page: 1 })}><SelectTrigger aria-label="按归属筛选" style={{ borderWidth: 0, boxShadow: "none" }} className="relative h-[28px] w-[104px] justify-center rounded-[10px] bg-white px-[10px] text-[12px] text-[#334155] [&>svg]:absolute [&>svg]:right-[10px]"><SelectValue /></SelectTrigger><SelectContent>{RELATION_OPTIONS.map((option) => <SelectItem key={option.value} value={option.value}>{option.label}</SelectItem>)}</SelectContent></Select>
            <Select value={lifecycle} onValueChange={(value) => updateQuery({ lifecycle: value as CapabilityLifecycleFilter, page: 1 })}><SelectTrigger aria-label="按状态筛选" style={{ borderWidth: 0, boxShadow: "none" }} className="relative h-[28px] w-[104px] justify-center rounded-[10px] bg-white px-[10px] text-[12px] text-[#334155] [&>svg]:absolute [&>svg]:right-[10px]"><SelectValue /></SelectTrigger><SelectContent><SelectItem value="active">当前有效</SelectItem><SelectItem value="draft">个人草稿</SelectItem><SelectItem value="published">已发布</SelectItem><SelectItem value="archived">已归档</SelectItem></SelectContent></Select>
            <Select value={category || "all"} onValueChange={(value) => updateQuery({ category: value, page: 1 })}><SelectTrigger aria-label="按分类筛选" style={{ borderWidth: 0, boxShadow: "none" }} className="relative h-[28px] w-[104px] justify-center rounded-[10px] bg-white px-[10px] text-[12px] text-[#334155] [&>svg]:absolute [&>svg]:right-[10px]"><SelectValue /></SelectTrigger><SelectContent>{categoryOptions.map((option) => <SelectItem key={option.value} value={option.value}>{option.label}</SelectItem>)}</SelectContent></Select>
          </div>
        </section>

        {permissionDenied ? <Alert variant="destructive"><AlertDescription>当前账号无权访问能力中心。请重新登录或联系管理员核对账号角色。</AlertDescription></Alert>
          : error ? <Alert variant="destructive"><AlertDescription className="flex flex-wrap items-center justify-between gap-3"><span>能力列表加载失败：{error}</span><Button size="sm" variant="outline" onClick={() => setReloadKey((value) => value + 1)}>重新加载</Button></AlertDescription></Alert>
            : loading ? <section aria-label="正在加载能力" className="caplib-list grid grid-cols-[repeat(auto-fill,minmax(min(100%,320px),1fr))] gap-[14px_18px]">{Array.from({ length: 6 }).map((_, index) => <Skeleton key={index} className="h-[128px] rounded-[18px]" />)}</section>
              : result && result.items.length > 0 ? <>
                {/* 「共 N 个能力」已经挪到上面筛选栏那一行（在「能力列表」标题右边），
                    这里只在多页时留页码。 */}
                {totalPages > 1 ? <div className="flex items-center justify-end text-caption text-muted-foreground"><span>第 {result.page} / {totalPages} 页</span></div> : null}
                <section aria-label="能力列表" className="caplib-list grid grid-cols-[repeat(auto-fill,minmax(min(100%,320px),1fr))] gap-[14px_18px]">{result.items.map((item) => <CapabilityCard key={item.skill_id} item={item} tone={toneByGlyph.get(initialGlyph(item.display.name) ?? "")} returnTo={returnTo} storeScroll={storeScroll} onShare={(value) => void handleShare(value)} onLifecycle={requestLifecycle} />)}</section>
                {totalPages > 1 ? <nav aria-label="能力分页" className="flex items-center justify-center gap-2"><Button variant="outline" disabled={page <= 1} onClick={() => updateQuery({ page: Math.max(1, page - 1) })}><ChevronLeft className="size-4" />上一页</Button><Button variant="outline" disabled={page >= totalPages} onClick={() => updateQuery({ page: Math.min(totalPages, page + 1) })}>下一页<ChevronRight className="size-4" /></Button></nav> : null}
              </> : <section className="rounded-md border border-border bg-surface">{hasFilters ? <EmptyState icon={<Search />} title="没有符合条件的能力" description="调整类型、归属、状态、分类或关键词后重试。" action={<Button variant="outline" onClick={clearFilters}>清除筛选</Button>} /> : <EmptyState icon={<Sparkles />} title="暂时没有可用能力" description="当前账号还没有可用的 Skill 或 Workflow。" action={canCreate && flags.skill_studio ? <Button asChild variant="outline"><Link href={withStudioReturnTo("/skill-studio/create", returnTo)}>创建能力</Link></Button> : undefined} />}</section>}
      </Main>
      <LifecycleConfirmDialog op={pendingOp} executing={executing} isAdmin={isAdmin} onCancel={() => !executing && setPendingOp(null)} onConfirm={() => void executeLifecycle()} />
    </>
  );
}

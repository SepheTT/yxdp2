"use client";

import Link from "next/link";
import { ChevronDown, Settings } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  canAccessProductCapability,
  getProductCapability,
  type ProductRole,
} from "@/lib/product-capabilities";
import type { DocumentTargetActivitySummary } from "@/lib/api";
import { landingTabForCounts } from "@/lib/document-distillation-workbench";

// The knowledge governance pages the management directory no longer lists.
// Visibility follows the registry audience, so member keeps 资料提交与审批 and
// 规则工作台 instead of losing them to an admin-only menu.
const GOVERNANCE_ENTRY_IDS = [
  "knowledge.submissions",
  "knowledge.rule_assets",
  "knowledge_admin.kb",
];

/**
 * 顶栏「管理 / 上传文件」这对按钮**共用**的几何样式。
 *
 * 用户口径（2026-09-29）："管理和上传按钮优化一下，参考能力库里面的能力管理工具和创作者中心的按钮"
 * + "管理按钮最好和那个上传按钮的宽度是一样的"。两个按钮分别在这个文件和 page.tsx 里渲染，
 * 所以几何样式只写这一份、由 page.tsx 引过去，避免以后各改各的又不一样。
 *
 * 宽度用 min-w 而不是固定 w：管理按钮在有未完成任务时会多挂一个计数徽标，
 * 那种情况下允许它自己撑宽（常态下两个按钮都是 132px，实测一致）。
 */
export const LIBRARY_TOPBAR_BUTTON_CLASS =
  "h-[42px] min-w-[132px] gap-[8px] rounded-[12px] px-[22px] text-[14px] font-semibold transition-shadow";

/**
 * 资料库 header 的唯一「管理」入口。
 *
 * The page header used to carry five competing buttons on two rows. They are one
 * menu now, but the *visibility* rules are unchanged and deliberately per-entry:
 * governance follows the capability registry's own audience (member keeps two of
 * the three), 文档知识任务 and 存储完整性 stay admin-only, and 重复文件管理 stays
 * admin/member. A viewer with nothing to manage gets no trigger at all rather
 * than an empty menu.
 *
 * The unfinished-task count lives on the trigger as a compact badge instead of a
 * separate button. It links to the tab that actually has rows — sending every
 * click to 进行中 shows an empty table whenever the outstanding work is review or
 * attention.
 */
export function LibraryManagementMenu({
  role,
  taskActivity,
  onOpenStorageIntegrity,
  onOpenDuplicateManager,
  onOpenDocumentTasks,
}: {
  role?: string;
  /** Unfinished *task* counts, from the same projection the file table reads. */
  taskActivity?: DocumentTargetActivitySummary | null;
  onOpenStorageIntegrity: () => void;
  onOpenDuplicateManager: () => void;
  onOpenDocumentTasks: (tab: string) => void;
}) {
  if (role !== "admin" && role !== "member" && role !== "viewer") return null;
  const isAdmin = role === "admin";
  const canManage = role === "admin" || role === "member";
  const context = { role: role as ProductRole, accessProfile: "standard" as const };
  const governance = GOVERNANCE_ENTRY_IDS
    .map((id) => getProductCapability(id))
    .filter((entry): entry is NonNullable<typeof entry> => Boolean(entry))
    .filter((entry) => canAccessProductCapability(entry, context));
  if (governance.length === 0 && !isAdmin && !canManage) return null;

  const unfinished = Number(taskActivity?.total_count || 0);
  const showBadge = isAdmin && unfinished > 0;

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        {/* 用户口径（2026-09-29）："管理和上传按钮优化一下，参考能力库里面的能力管理工具和创作者中心的按钮"
            —— 逐字照抄能力库「能力管理工具」的样式（CapabilityLibraryPage.tsx:542 传进菜单的 className）：
            42px 高 / 12px 圆角 / #dce6f2 浅边 / 白底 / 14px 600 字 / #17366f 字色 + 两级浅蓝投影。
            随后（同日）："管理你肯定要有箭头啊，下拉箭头啊，管理按钮最好和那个上传按钮的宽度是一样的"
            —— 箭头加回来，几何样式改走共用常量以便与上传按钮等宽。
            再后（同日）："把管理的图标去了" —— 左侧的 Landmark 图标删除，只留「管理 + 下拉箭头」。
            再后（同日）："给管理换个图标" —— 换成 Settings（齿轮，最直白的"管理/设置"字形；
            不用能力库那个 Wrench，避免和「能力管理工具」看起来是同一个按钮），恢复 19px。 */}
        <Button
          variant="outline"
          className={`${LIBRARY_TOPBAR_BUTTON_CLASS} border-[color:#dce6f2] bg-white/95 text-[#17366f] shadow-[0_6px_18px_-8px_rgba(20,60,120,0.35)] hover:bg-white hover:shadow-[0_10px_24px_-10px_rgba(20,60,120,0.45)]`}
          aria-label="管理"
          data-testid="library-management-trigger"
        >
          <Settings className="size-[19px]" aria-hidden="true" />
          管理
          {showBadge ? (
            <span
              className="ml-0.5 inline-flex h-4 min-w-4 items-center justify-center rounded-full bg-primary px-1 text-[10px] font-medium leading-none text-primary-foreground"
              data-testid="library-management-task-badge"
            >
              {unfinished}
            </span>
          ) : null}
          <ChevronDown className="size-[19px] opacity-60" aria-hidden="true" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-56" aria-label="管理菜单">
        {isAdmin ? (
          <>
            <DropdownMenuLabel className="text-xs font-normal text-muted-foreground">文档知识</DropdownMenuLabel>
            <DropdownMenuItem
              data-testid="library-management-document-tasks"
              onSelect={() => onOpenDocumentTasks(landingTabForCounts(taskActivity))}
            >
              <span className="flex-1">文档知识任务</span>
              {unfinished > 0 ? (
                <span className="text-xs tabular-nums text-muted-foreground">{unfinished}</span>
              ) : null}
            </DropdownMenuItem>
            {unfinished > 0 ? (
              <div
                className="px-2 pb-1.5 text-[11px] leading-4 text-muted-foreground"
                data-testid="library-management-task-counts"
              >
                进行中 {taskActivity?.running_count ?? 0} · 等待审核 {taskActivity?.review_pending_count ?? 0} · 需要处理{" "}
                {taskActivity?.attention_count ?? 0}
              </div>
            ) : null}
            <DropdownMenuSeparator />
          </>
        ) : null}
        {governance.length > 0 ? (
          <>
            {governance.map((entry) => (
              <DropdownMenuItem key={entry.id} asChild>
                <Link href={entry.route}>{entry.label}</Link>
              </DropdownMenuItem>
            ))}
            {isAdmin || canManage ? <DropdownMenuSeparator /> : null}
          </>
        ) : null}
        {isAdmin ? (
          <DropdownMenuItem data-testid="library-management-storage" onSelect={onOpenStorageIntegrity}>
            存储完整性
          </DropdownMenuItem>
        ) : null}
        {canManage ? (
          <DropdownMenuItem data-testid="library-management-duplicates" onSelect={onOpenDuplicateManager}>
            重复文件管理
          </DropdownMenuItem>
        ) : null}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

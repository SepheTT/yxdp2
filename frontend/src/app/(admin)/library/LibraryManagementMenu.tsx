"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { getSupplementQueue } from "@/lib/api";
import { TextSupplementQueue } from "@/components/library/text-supplement/TextSupplementQueue";
import { ChevronDown, Landmark } from "lucide-react";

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

const GOVERNANCE_ENTRY_IDS = ["knowledge.rule_assets", "knowledge_admin.kb"];

export function LibraryManagementMenu({
  role,
  isClinicalReviewer,
  accessProfile,
  taskActivity,
  onOpenStorageIntegrity,
  onOpenDocumentTasks,
}: {
  role?: string;
  isClinicalReviewer?: boolean;
  accessProfile?: "standard" | "chat_first";
  /** Unfinished *task* counts, from the same projection the file table reads. */
  taskActivity?: DocumentTargetActivitySummary | null;
  onOpenStorageIntegrity: () => void;
  onOpenDocumentTasks: (tab: string) => void;
}) {
  const [supplementOpen, setSupplementOpen] = useState(false);
  const [supplementCount, setSupplementCount] = useState(0);
  const refreshSupplementCount = () => {
    if (role === "admin")
      void getSupplementQueue(
        new URLSearchParams({ ui_state: "pending", limit: "1", only_mine: "false" }),
      )
        .then((r) => setSupplementCount(r.actionable_pending_count))
        .catch(() => {});
  };
  useEffect(refreshSupplementCount, [role]);
  if (role !== "admin" && role !== "member" && role !== "viewer") return null;
  const isAdmin = role === "admin";
  const context = { role: role as ProductRole, accessProfile, isClinicalReviewer };
  const governance = GOVERNANCE_ENTRY_IDS.map((id) => getProductCapability(id))
    .filter((entry): entry is NonNullable<typeof entry> => Boolean(entry))
    .filter((entry) => canAccessProductCapability(entry, context));
  if (governance.length === 0 && !isAdmin ) return null;

  const unfinished = Number(taskActivity?.total_count || 0);
  const showBadge = isAdmin && unfinished > 0;

  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            variant="outline"
            className="h-9 gap-1.5 px-3"
            aria-label="管理"
            data-testid="library-management-trigger"
          >
            <Landmark className="h-4 w-4" aria-hidden="true" />
            管理
            {showBadge ? (
              <span
                className="ml-0.5 inline-flex h-4 min-w-4 items-center justify-center rounded-full bg-primary px-1 text-[10px] font-medium leading-none text-primary-foreground"
                data-testid="library-management-task-badge"
              >
                {unfinished}
              </span>
            ) : null}
            <ChevronDown className="h-3.5 w-3.5 opacity-60" aria-hidden="true" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-56" aria-label="管理菜单">
          {isAdmin ? (
            <>
              <DropdownMenuLabel className="text-xs font-normal text-muted-foreground">
                文档知识
              </DropdownMenuLabel>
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
                  进行中 {taskActivity?.running_count ?? 0} · 等待审核{" "}
                  {taskActivity?.review_pending_count ?? 0} · 需要处理{" "}
                  {taskActivity?.attention_count ?? 0}
                </div>
              ) : null}
              <DropdownMenuSeparator />
            </>
          ) : null}
          {isAdmin ? (
            <>
              <DropdownMenuItem onSelect={() => setSupplementOpen(true)}>
                <span className="flex-1">正文补录待确认</span>
                {supplementCount > 0 ? (
                  <span className="rounded-full bg-warning-bg px-2 py-0.5 text-xs text-warning-fg">
                    {supplementCount}
                  </span>
                ) : null}
              </DropdownMenuItem>
              <p className="px-2 py-1 text-xs text-muted-foreground">
                仅管理员可见；数字=你有权确认的条数
              </p>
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
              {isAdmin ? <DropdownMenuSeparator /> : null}
            </>
          ) : null}
          {isAdmin ? (
            <DropdownMenuItem
              data-testid="library-management-storage"
              onSelect={onOpenStorageIntegrity}
            >
              存储完整性
            </DropdownMenuItem>
          ) : null}
        </DropdownMenuContent>
      </DropdownMenu>
      {isAdmin ? (
        <TextSupplementQueue
          open={supplementOpen}
          onOpenChange={setSupplementOpen}
          onChanged={refreshSupplementCount}
        />
      ) : null}
    </>
  );
}

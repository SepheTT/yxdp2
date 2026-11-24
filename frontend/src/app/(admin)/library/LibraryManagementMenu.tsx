"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { getSupplementQueue } from "@/lib/api";
import { TextSupplementQueue } from "@/components/library/text-supplement/TextSupplementQueue";
import { ChevronDown } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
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
  submissionsHref,
  onFindDuplicates,
  onOpenStorageIntegrity,
  onOpenDocumentTasks,
}: {
  role?: string;
  isClinicalReviewer?: boolean;
  accessProfile?: "standard" | "chat_first";
  /** Unfinished *task* counts, from the same projection the file table reads. */
  taskActivity?: DocumentTargetActivitySummary | null;
  submissionsHref?: string;
  onFindDuplicates?: () => void;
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
  if (!governance.length && !isAdmin && !submissionsHref && !onFindDuplicates) return null;

  const unfinished = Number(taskActivity?.total_count || 0);

  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            variant="outline"
            className="h-9 gap-1.5 px-3"
            aria-label="更多"
            data-testid="library-management-trigger"
          >
            更多
            <ChevronDown className="h-3.5 w-3.5 opacity-60" aria-hidden="true" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-56" aria-label="资料库更多操作">
          {submissionsHref && <DropdownMenuItem asChild><Link href={submissionsHref}>资料上传审批</Link></DropdownMenuItem>}
          {onFindDuplicates && <DropdownMenuItem onSelect={onFindDuplicates}>查找重复文件</DropdownMenuItem>}
          {isAdmin ? (
            <>
              <DropdownMenuItem
                data-testid="library-management-document-tasks"
                onSelect={() => onOpenDocumentTasks(landingTabForCounts(taskActivity))}
              >
                <span className="flex-1">处理资料整理任务</span>
                {unfinished > 0 ? (
                  <span className="text-xs tabular-nums text-muted-foreground">{unfinished}</span>
                ) : null}
              </DropdownMenuItem>
              <DropdownMenuSeparator />
            </>
          ) : null}
          {isAdmin ? (
            <>
              <DropdownMenuItem onSelect={() => setSupplementOpen(true)}>
                <span className="flex-1">确认正文补录</span>
                {supplementCount > 0 ? (
                  <span className="rounded-full bg-warning-bg px-2 py-0.5 text-xs text-warning-fg">
                    {supplementCount}
                  </span>
                ) : null}
              </DropdownMenuItem>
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
              检查原文件是否齐全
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

"use client";

import Link from "next/link";
import { Landmark } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  canAccessProductCapability,
  getProductCapability,
  type ProductRole,
} from "@/lib/product-capabilities";

// The knowledge governance pages the management directory no longer lists.
// Visibility follows the registry audience, so member keeps 资料提交与审批 and
// 规则工作台 instead of losing them to an admin-only menu.
const GOVERNANCE_ENTRY_IDS = [
  "knowledge.submissions",
  "knowledge.rule_assets",
  "knowledge_admin.kb",
];

export function LibraryGovernanceActions({ role }: { role?: string }) {
  if (role !== "admin" && role !== "member" && role !== "viewer") return null;
  const context = { role: role as ProductRole, accessProfile: "standard" as const };
  const entries = GOVERNANCE_ENTRY_IDS
    .map((id) => getProductCapability(id))
    .filter((entry): entry is NonNullable<typeof entry> => Boolean(entry))
    .filter((entry) => canAccessProductCapability(entry, context));
  if (entries.length === 0) return null;
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="outline" className="h-10 px-4" aria-label="知识治理">
          <Landmark className="mr-2 h-4 w-4" aria-hidden="true" />
          知识治理
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" aria-label="知识治理菜单">
        {entries.map((entry) => (
          <DropdownMenuItem key={entry.id} asChild>
            <Link href={entry.route}>{entry.label}</Link>
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

"use client";

import Link from "next/link";
import {
  Activity,
  AppWindow,
  Box,
  BookOpen,
  Building2,
  Download,
  FileSearch,
  KeyRound,
  Network,
  PackageOpen,
  Plug,
  Settings,
  Share2,
  Stethoscope,
  User,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";

import { canAccessProductCapability, PRODUCT_CAPABILITIES } from "@/lib/product-capabilities";
import type { ProductAccessContext, ProductCapabilityEntry } from "@/lib/product-capabilities";

type ShelfItem = {
  key: string;
  label: string;
  description: string;
  route: string;
  icon: LucideIcon;
};

// Icons are a presentation concern of this page, exactly like sidebar-data.ts:
// the registry owns label/description/route and stays the single source of the
// first three groups' copy.
const ENTRY_ICONS: Record<string, LucideIcon> = {
  "people.users": User,
  "people.departments": Network,
  "platform.branding": AppWindow,
  "platform.settings": Settings,
  "platform.external_connections": Plug,
  "platform.external_apis": Share2,
  "platform.external_tenants": KeyRound,
  "operations.audits": FileSearch,
  "operations.runtime_diagnostics": Stethoscope,
  "operations.api_readiness": Activity,
  "operations.offline_delivery": Download,
  "agent_admin.sandbox_settings": Box,
  "agent_admin.assets": PackageOpen,
  "agent_admin.skills": Building2,
  "agent_admin.exposure": FileSearch,
  "agent_admin.market": PackageOpen,
  "knowledge_admin.kb": BookOpen,
  "knowledge.rule_assets": FileSearch,
  "knowledge_admin.distillation": BookOpen,
};

// Frozen IA order. Registry order is an implementation detail of the JSON file
// and must not decide what an administrator reads first.
const REGISTRY_GROUPS: { id: string; title: string; entryIds: string[] }[] = [
  {
    id: "people",
    title: "人员与权限",
    entryIds: ["people.users", "people.departments"],
  },
  {
    id: "agent_admin",
    title: "能力管理",
    entryIds: ["agent_admin.skills", "agent_admin.exposure", "agent_admin.assets", "agent_admin.market"],
  },
  {
    id: "knowledge_admin",
    title: "知识管理",
    entryIds: ["knowledge_admin.kb", "knowledge.rule_assets", "knowledge_admin.distillation"],
  },
  {
    id: "platform",
    title: "平台与集成",
    entryIds: [
      "platform.branding",
      "platform.settings",
      "platform.external_connections",
      "platform.external_apis",
      "platform.external_tenants",
    ],
  },
  {
    id: "operations",
    title: "运维与审计",
    entryIds: [
      "operations.audits",
      "operations.runtime_diagnostics",
      "operations.api_readiness",
      "operations.offline_delivery",
      "agent_admin.sandbox_settings",
    ],
  },
];

const DIRECTORY_ENTRY_IDS = new Set(REGISTRY_GROUPS.flatMap(({ entryIds }) => entryIds));
const DIAGNOSTIC_LABELS: Record<string, {label: string; description: string}> = {
  "agent_admin.exposure": { label: "对话展示检查", description: "查看能力能否用于对话展示" },
  "knowledge_admin.distillation": { label: "文档知识任务", description: "查看任务与待审核文档" },
};

export function managementDirectoryEntries(context: ProductAccessContext) {
  if (context.role !== "admin") return [];
  return PRODUCT_CAPABILITIES.filter((entry) =>
    entry.id !== "knowledge_admin.vocabulary" &&
    (entry.showInManagementDirectory || DIRECTORY_ENTRY_IDS.has(entry.id)) &&
    canAccessProductCapability(entry, context),
  );
}

function toShelfItems(entries: ProductCapabilityEntry[], group: { id: string; entryIds: string[] }): ShelfItem[] {
  const byId = new Map(entries.map((entry) => [entry.id, entry]));
  const ordered = group.entryIds
    .map((id) => byId.get(id))
    .filter((entry): entry is ProductCapabilityEntry => Boolean(entry));
  const orderedIds = new Set(ordered.map((entry) => entry.id));
  // Anything newly routed into this group still renders instead of silently
  // disappearing because it is missing from the frozen order above.
  const remaining = entries.filter((entry) => (
    !orderedIds.has(entry.id) && (entry.managementGroup ?? entry.ownerDomain) === group.id
  ));
  return [...ordered, ...remaining].map((entry) => ({
    key: entry.id,
    label: DIAGNOSTIC_LABELS[entry.id]?.label ?? entry.label,
    description: DIAGNOSTIC_LABELS[entry.id]?.description ?? entry.description,
    route: entry.route,
    icon: ENTRY_ICONS[entry.id] ?? Settings,
  }));
}

function ShelfSection({ title, items }: { title: string; items: ShelfItem[] }) {
  if (items.length === 0) return null;
  return (
    <section aria-label={title} data-management-section={title}>
      <div className="flex items-center gap-4">
        <h2 className="shrink-0 text-base font-semibold text-foreground">{title}</h2>
        <span aria-hidden="true" className="h-px flex-1 bg-border-faint" />
      </div>
      <div className="mt-4 grid grid-cols-1 gap-x-6 gap-y-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5">
        {items.map((item) => {
          const Icon = item.icon;
          return (
            <Link
              key={item.key}
              href={item.route}
              data-management-entry={item.key}
              className="group flex items-start gap-3 py-1 transition-colors"
            >
              <Icon className="mt-0.5 size-5 shrink-0 text-primary" aria-hidden="true" />
              <span className="min-w-0">
                <span className="block text-body-medium text-foreground group-hover:text-primary">{item.label}</span>
                <span className="mt-0.5 block text-caption-light text-muted-foreground">{item.description}</span>
              </span>
            </Link>
          );
        })}
      </div>
    </section>
  );
}

export function ManagementCenterSections({ capabilities }: { capabilities: ProductCapabilityEntry[] }) {
  return (
    <div className="space-y-12 lg:space-y-14">
      {REGISTRY_GROUPS.map((group) => {
        const items = toShelfItems(capabilities, group);
        if (group.id === "agent_admin" && items.length) {
          items.push({
            key: "encounter_trials",
            label: "待核对的病历能力试跑",
            description: "核对试跑结果与出处",
            route: "/platform-config/encounter-trials",
            icon: FileSearch,
          });
        }
        return <ShelfSection key={group.id} title={group.title} items={items} />;
      })}
    </div>
  );
}

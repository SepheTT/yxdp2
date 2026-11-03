"use client";

import Link from "@/components/layout/navigation-link";
import { MANAGEMENT_NAV_GROUPS, managementGroupEntries } from "@/components/layout/management-navigation";
import {
  Activity,
  AppWindow,
  Box,
  BookOpen,
  Building2,
  Download,
  FileSearch,
  KeyRound,
  MessagesSquare,
  Network,
  Plug,
  Settings,
  Share2,
  Stethoscope,
  User,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";

import type { ProductCapabilityEntry } from "@/lib/product-capabilities";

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
  "platform.nanobot": MessagesSquare,
  "operations.audits": FileSearch,
  "operations.runtime_diagnostics": Stethoscope,
  "operations.api_readiness": Activity,
  "operations.offline_delivery": Download,
  "agent_admin.sandbox_settings": Box,
};

function toShelfItems(entries: ProductCapabilityEntry[], group: { id: string; entryIds: string[] }): ShelfItem[] {
  return managementGroupEntries(entries, group).map((entry) => ({
    key: entry.id,
    label: entry.label,
    description: entry.description,
    route: entry.route,
    icon: ENTRY_ICONS[entry.id] ?? Settings,
  }));
}

function ShelfSection({ title, items }: { title: string; items: ShelfItem[] }) {
  if (items.length === 0) return null;
  return (
    <section aria-label={title} data-management-section={title}>
      <div className="clinical-management-heading">
        <h2 className="shrink-0 text-base font-semibold text-foreground">{title}</h2>

      </div>
      <div className="clinical-management-entries">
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
    <div className="clinical-management">
      {MANAGEMENT_NAV_GROUPS.map((group) => (
        <ShelfSection key={group.id} title={group.title} items={toShelfItems(capabilities, group)} />
      ))}

    </div>
  );
}

"use client";

import { usePathname } from "next/navigation";
import { useAuth } from "@/lib/auth-context";
import { getManagementCapabilities } from "@/lib/product-capabilities";
import { DropdownMenuGroup, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator } from "@/components/ui/dropdown-menu";
import { HoverNavigationMenu } from "./hover-navigation-menu";
import NavigationLink from "./navigation-link";
import { MANAGEMENT_NAV_GROUPS, managementGroupEntries } from "./management-navigation";

export function ManagementMenu({ active, open, onOpenChange }: { active: boolean; open: boolean; onOpenChange: (open: boolean) => void }) {
  const { user } = useAuth();
  const path = usePathname();
  if (user?.role !== "admin" || user.access_profile === "chat_first") return null;
  const entries = getManagementCapabilities({ role: "admin", accessProfile: "standard" });
  return <HoverNavigationMenu label="管理中心" active={active} open={open} onOpenChange={onOpenChange} menuClassName="clinical-management-menu">{close => <>
      <DropdownMenuItem asChild><NavigationLink href="/platform-config" onClick={close}>管理总览</NavigationLink></DropdownMenuItem>
      <DropdownMenuSeparator />
      <div className="clinical-management-menu-grid">{MANAGEMENT_NAV_GROUPS.map(group => <DropdownMenuGroup key={group.id} aria-label={group.title}>
        <DropdownMenuLabel>{group.title}</DropdownMenuLabel>
        {managementGroupEntries(entries, group).map(entry => <DropdownMenuItem asChild key={entry.id}><NavigationLink href={entry.route} aria-current={path === entry.route ? "page" : undefined} onClick={close}>{entry.label}</NavigationLink></DropdownMenuItem>)}
      </DropdownMenuGroup>)}</div>
  </>}</HoverNavigationMenu>;
}

"use client";

import { useEffect, useMemo, useState } from "react";
import { usePathname, useSearchParams } from "next/navigation";
import { ChevronDown } from "lucide-react";
import { Sidebar, useSidebar } from "@/components/ui/sidebar";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { useBranding, workstationName } from "@/lib/branding-context";
import { useAuth } from "@/lib/auth-context";
import { getFeatureFlagsResult, type FeatureFlags } from "@/lib/api";
import { getHospitalNav } from "@/config/hospital-menu";
import { isNavGroup, resolveClinicalNav, type ClinicalNavEntry } from "./clinical-nav";
import NavigationLink from "./navigation-link";

/**
 * 院内固定菜单：按当前用户角色与功能开关过滤。
 * 开关接口失败时 getFeatureFlagsResult 已按既有策略回退（缓存或默认值），直接用它的 flags。
 */
function useHospitalNav(): ClinicalNavEntry[] {
  const { user } = useAuth();
  const [flags, setFlags] = useState<FeatureFlags | null>(null);
  useEffect(() => {
    let active = true;
    void getFeatureFlagsResult().then(
      (result) => { if (active) setFlags(result.flags); },
      () => { if (active) setFlags(null); },
    );
    return () => { active = false; };
  }, []);
  return useMemo(() => getHospitalNav({
    role: user?.role === "admin" || user?.role === "member" ? user.role : "viewer",
    accessProfile: user?.access_profile === "chat_first" ? "chat_first" : "standard",
    isClinicalReviewer: user?.is_clinical_reviewer,
    featureFlags: (flags ?? {}) as Record<string, boolean>,
  }), [user?.role, user?.access_profile, user?.is_clinical_reviewer, flags]);
}

/**
 * 左侧一级导航。
 *
 * 桌面：常驻侧栏，可收成 64px 图标栏（状态写 sidebar_state cookie）。
 * 手机：整条侧栏变成抽屉，由顶栏按钮打开（shadcn Sidebar 的 Sheet 形态）。
 * 层级：只渲染一级入口和它的二级列表，没有第三级。
 */
export function ClinicalSidebar() {
  const path = usePathname() || "/";
  const search = useSearchParams().toString();
  const { branding } = useBranding();
  const { state, isMobile, setOpenMobile } = useSidebar();
  const nav = useHospitalNav();
  const { entry: activeEntry, childHref } = resolveClinicalNav(path, nav, search);
  const collapsed = state === "collapsed" && !isMobile;
  // 二级列表默认只展开当前所在组；用户点开后保持自己的选择。
  const [openGroups, setOpenGroups] = useState<Record<string, boolean>>({});
  useEffect(() => {
    if (!activeEntry || !isNavGroup(activeEntry)) return;
    setOpenGroups((current) => current[activeEntry.id] ? current : { ...current, [activeEntry.id]: true });
  }, [activeEntry]);

  const toggleGroup = (id: string) => setOpenGroups((current) => ({ ...current, [id]: !current[id] }));
  const closeDrawer = () => { if (isMobile) setOpenMobile(false); };

  return <Sidebar collapsible="icon" className="clinical-sidebar">
    <div className="cs-panel" data-collapsed={collapsed ? "true" : undefined}>
      <div className="cs-brand">
        {collapsed
          ? <NavigationLink href="/" className="cs-brand-mark" aria-label={workstationName(branding.app_name)} title={workstationName(branding.app_name)} onClick={closeDrawer}>{workstationName(branding.app_name).slice(0, 1)}</NavigationLink>
          : <NavigationLink href="/" className="cs-brand-name" onClick={closeDrawer}>{workstationName(branding.app_name)}</NavigationLink>}
      </div>

      <nav aria-label="工作站导航" className="cs-nav">
        {nav.map((item) => isNavGroup(item)
          ? <NavGroupEntry
              key={item.id}
              entry={item}
              active={activeEntry?.id === item.id}
              activeChildHref={activeEntry?.id === item.id ? childHref : null}
              collapsed={collapsed}
              open={Boolean(openGroups[item.id])}
              onToggle={() => toggleGroup(item.id)}
              onNavigate={closeDrawer}
            />
          : <NavLeaf key={item.id} entry={item} active={activeEntry?.id === item.id} collapsed={collapsed} onNavigate={closeDrawer} />)}
      </nav>
    </div>
  </Sidebar>;
}

function NavLeaf({ entry, active, collapsed, onNavigate }: {
  entry: Extract<ClinicalNavEntry, { href: string }>;
  active: boolean;
  collapsed: boolean;
  onNavigate: () => void;
}) {
  const Icon = entry.icon;
  return <NavigationLink
    href={entry.href}
    className={`cs-item${collapsed ? " is-icon" : ""}`}
    data-active={active ? "true" : undefined}
    aria-current={active ? "page" : undefined}
    aria-label={entry.label}
    title={collapsed ? entry.label : undefined}
    onClick={onNavigate}
  >
    <Icon className="cs-item-icon" size={17} aria-hidden="true" />
    {collapsed ? null : <span className="cs-item-label">{entry.label}</span>}
  </NavigationLink>;
}

function NavGroupEntry({ entry, active, activeChildHref, collapsed, open, onToggle, onNavigate }: {
  entry: Extract<ClinicalNavEntry, { children: unknown }>;
  active: boolean;
  activeChildHref: string | null;
  collapsed: boolean;
  open: boolean;
  onToggle: () => void;
  onNavigate: () => void;
}) {
  const Icon = entry.icon;

  // 图标栏：一级项点开右侧浮层，列出的仍是同一份二级入口（不会出现第三级）。
  if (collapsed) {
    return <DropdownMenu modal={false}>
      <DropdownMenuTrigger asChild>
        <button type="button" className="cs-item is-icon" data-active={active ? "true" : undefined} aria-label={entry.label} aria-current={active ? "page" : undefined} title={entry.label}>
          <Icon className="cs-item-icon" size={17} aria-hidden="true" />
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent side="right" align="start" sideOffset={8} collisionPadding={12} className="cs-flyout" aria-label={entry.label}>
        <DropdownMenuLabel>{entry.label}</DropdownMenuLabel>
        <DropdownMenuSeparator />
        {entry.children.map((child) => <DropdownMenuItem asChild key={child.href}>
          <NavigationLink href={child.href} aria-current={activeChildHref === child.href ? "page" : undefined} onClick={onNavigate}>{child.label}</NavigationLink>
        </DropdownMenuItem>)}
      </DropdownMenuContent>
    </DropdownMenu>;
  }

  return <div className="cs-group" data-open={open ? "true" : undefined}>
    <button type="button" className="cs-item cs-group-trigger" data-active={active ? "true" : undefined} aria-expanded={open} onClick={onToggle}>
      <Icon className="cs-item-icon" size={17} aria-hidden="true" />
      <span className="cs-item-label">{entry.label}</span>
      <ChevronDown className="cs-chevron" size={14} aria-hidden="true" />
    </button>
    {open ? <div className="cs-subnav">
      {entry.children.map((child) => <NavigationLink
        key={child.href}
        href={child.href}
        className="cs-subitem"
        data-active={activeChildHref === child.href ? "true" : undefined}
        aria-current={activeChildHref === child.href ? "page" : undefined}
        onClick={onNavigate}
      >{child.label}</NavigationLink>)}
    </div> : null}
  </div>;
}

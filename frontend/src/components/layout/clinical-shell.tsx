"use client";

import Link from "./navigation-link";
import { ClinicalNavigationProvider, useClinicalNavigation } from "./navigation-context";
import { ClinicalSidebar } from "./clinical-sidebar";
import { RouteLoading } from "./route-loading";
import { usePathname } from "next/navigation";
import { Suspense, useEffect, useRef, useState } from "react";
import { LogOut, Menu, MessageSquare, PanelLeftClose, PanelLeftOpen, Search, Settings, UserRound } from "lucide-react";
import { workstationName, useBranding } from "@/lib/branding-context";
import { useAuth } from "@/lib/auth-context";
import { getFeatureFlagsResult } from "@/lib/api";
import { dispatchOpenGlobalSearch } from "@/components/search/global-search-events";
import { SidebarProvider, useSidebar } from "@/components/ui/sidebar";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";

/**
 * 顶栏只留导航开关、品牌（手机）和账户操作；导航入口全部在左侧栏。
 * 收起/展开的状态由 SidebarProvider 管，手机端同一个按钮打开抽屉。
 */
export function ClinicalHeader() {
  const { user, logout } = useAuth();
  const { branding } = useBranding();
  const { state, isMobile, toggleSidebar } = useSidebar();
  const [flags, setFlags] = useState({ scheduler: false, chat: false, skill_studio: false, skill_market: false });
  useEffect(() => { let active = true; void getFeatureFlagsResult().then(result => { if (active) setFlags(result.flags); }); return () => { active = false; }; }, []);
  const [accountOpen, setAccountOpen] = useState(false);
  const path = usePathname() || "/";
  useEffect(() => { setAccountOpen(false); }, [path]);
  const canWrite = user?.role === "admin" || user?.role === "member";
  const triggerLabel = isMobile ? "打开导航" : state === "collapsed" ? "展开导航" : "收起导航";
  const TriggerIcon = isMobile ? Menu : state === "collapsed" ? PanelLeftOpen : PanelLeftClose;
  return <header className="clinical-header">
    <button type="button" className="clinical-nav-trigger" aria-label={triggerLabel} title={triggerLabel} aria-expanded={isMobile ? undefined : state === "expanded"} onClick={toggleSidebar}>
      <TriggerIcon size={19} />
    </button>
    <Link href="/" className="clinical-brand clinical-mobile-brand">{workstationName(branding.app_name)}</Link>
    <div className="clinical-account">
      <button type="button" onClick={dispatchOpenGlobalSearch} aria-label="打开全局搜索" title="全局搜索"><Search size={17} /></button>
      <DropdownMenu open={accountOpen} onOpenChange={setAccountOpen} modal={false}>
        <DropdownMenuTrigger asChild><button type="button" aria-label="账户菜单"><UserRound size={18} /><span>{user?.display_name || user?.username || "药师"}</span></button></DropdownMenuTrigger>
        <DropdownMenuContent align="end"><div className="px-2 py-2 text-sm"><strong>{user?.display_name || user?.username}</strong><p className="text-xs text-muted-foreground">{user?.department || "药学工作站"}</p></div><DropdownMenuSeparator />{canWrite && flags.chat ? <DropdownMenuItem asChild><Link href="/chat" onClick={() => setAccountOpen(false)}><MessageSquare className="mr-2 size-4" />药学助手</Link></DropdownMenuItem> : null}<DropdownMenuItem asChild><Link href="/settings" onClick={() => setAccountOpen(false)}><Settings className="mr-2 size-4" />个人设置</Link></DropdownMenuItem><DropdownMenuSeparator /><DropdownMenuItem onSelect={() => logout()}><LogOut className="mr-2 size-4" />退出登录</DropdownMenuItem></DropdownMenuContent>
      </DropdownMenu>
    </div>
  </header>;
}

/** The shell stays mounted during every standard workspace route change. */
export type ClinicalShellVariant = "standard" | "workspace" | "workspace_rail";

export function ClinicalShell({ children, variant = "standard" }: { children: React.ReactNode; variant?: ClinicalShellVariant }) {
  return <ClinicalNavigationProvider><ClinicalFrame variant={variant}>{children}</ClinicalFrame></ClinicalNavigationProvider>;
}

function ClinicalFrame({ children, variant }: { children: React.ReactNode; variant: ClinicalShellVariant }) {
  const path = usePathname();
  const scrollRef = useRef<HTMLDivElement>(null);
  const sceneRef = useRef<HTMLDivElement>(null);
  const navigation = useClinicalNavigation();
  useEffect(() => {
    scrollRef.current?.scrollTo?.({ top: 0 });
    if (typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const animation = sceneRef.current?.animate?.([{ opacity: 0.88 }, { opacity: 1 }], { duration: 120, easing: "ease-out" });
    return () => animation?.cancel();
  }, [path]);
  // 导航在左、内容在右：不做 SidebarInset 的内缩，页面内容仍是整块白色工作区。
  return <SidebarProvider
    defaultOpen
    className="clinical-shell"
    style={{ "--sidebar-width": "236px", "--sidebar-width-icon": "64px" } as React.CSSProperties}
  >
    <Suspense fallback={null}><ClinicalSidebar /></Suspense>
    <div className="clinical-main-column">
      <ClinicalHeader />
      <div ref={scrollRef} className="clinical-content" data-shell-variant={variant} data-page-scroll-container aria-busy={navigation?.pending || undefined}>
        <div ref={sceneRef} className="clinical-route-scene" data-navigation-hidden={navigation?.pending ? "true" : undefined} aria-hidden={navigation?.pending || undefined}>{children}</div>
        {navigation?.pending ? <div className="clinical-navigation-loading"><div className="clinical-navigation-progress" aria-hidden="true" /><RouteLoading /></div> : null}
      </div>
    </div>
  </SidebarProvider>;
}

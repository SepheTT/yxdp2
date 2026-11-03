"use client";

import Link from "./navigation-link";
import { ClinicalNavigationProvider, useClinicalNavigation } from "./navigation-context";
import { HoverNavigationMenu } from "./hover-navigation-menu";
import { ManagementMenu } from "./management-menu";
import { RouteLoading } from "./route-loading";
import { usePathname } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { LogOut, Search, Settings, UserRound } from "lucide-react";
import { useBranding, workstationName } from "@/lib/branding-context";
import { useAuth } from "@/lib/auth-context";
import { getFeatureFlagsResult } from "@/lib/api";
import { dispatchOpenGlobalSearch } from "@/components/search/global-search-events";
import { SidebarProvider } from "@/components/ui/sidebar";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";

const knowledgeRoutes = ["/library", "/kb", "/kb-submissions", "/rule-assets", "/vocabulary", "/document-distillation"];
const abilityRoutes = ["/my-skills", "/skills", "/agents", "/admin-market", "/market", "/skill-assets", "/skill-studio"];
const managementRoutes = ["/platform-config", "/users", "/departments", "/admin-settings", "/sandbox-settings", "/external-apis", "/external-tenants", "/nanobot-config", "/audits"];
const within = (path: string, roots: string[]) => roots.some(root => path === root || path.startsWith(root + "/"));

export function ClinicalHeader() {
  const path = usePathname() || "/";
  const { user, logout } = useAuth();
  const { branding } = useBranding();
  const [flags, setFlags] = useState({ scheduler: false, chat: false, skill_studio: false, skill_market: false });
  useEffect(() => { let active = true; void getFeatureFlagsResult().then(result => { if (active) setFlags(result.flags); }); return () => { active = false; }; }, []);
  const [openNavMenu, setOpenNavMenu] = useState<"patient" | "management" | null>(null);
  const setMenuOpen = (name: "patient" | "management", next: boolean) => setOpenNavMenu(current => next ? name : current === name ? null : current);
  const [accountOpen, setAccountOpen] = useState(false);
  useEffect(() => { setOpenNavMenu(null); setAccountOpen(false); }, [path]);
  const canWrite = user?.role === "admin" || user?.role === "member";
  const admin = user?.role === "admin";
  const knowledge = within(path, knowledgeRoutes);
  const abilities = within(path, abilityRoutes);
  const management = within(path, managementRoutes);
  const primary: { href: string; label: string; active: boolean }[] = [
    { href: "/", label: "患者工作台", active: path === "/" || path.startsWith("/patient-records") },
    { href: "/my-skills", label: "智能体中心", active: abilities },
    ...(canWrite && flags.scheduler ? [{ href: "/scheduled-tasks", label: "定时任务", active: path.startsWith("/scheduled-tasks") }] : []),
    { href: "/skill-runs", label: "运行记录", active: path.startsWith("/skill-runs") },
    { href: "/library", label: "知识库", active: knowledge },
    ...(admin ? [{ href: "/platform-config", label: "管理中心", active: management }] : []),
  ];
  return <>
    <header className="clinical-header">
      <Link href="/" className="clinical-brand">{workstationName(branding.app_name)}</Link>
      <nav aria-label="工作站导航" className="clinical-primary-nav">{primary.map(item => item.href === "/platform-config" ? <ManagementMenu key={item.href} active={item.active} open={openNavMenu === "management"} onOpenChange={next => setMenuOpen("management", next)} /> : item.href === "/" ?
        <HoverNavigationMenu key={item.href} label="患者工作台" active={item.active} open={openNavMenu === "patient"} onOpenChange={next => setMenuOpen("patient", next)} menuClassName="clinical-patient-menu">{close => <><DropdownMenuItem asChild><Link href="/" aria-current={path === "/" ? "page" : undefined} onClick={close}>患者工作台</Link></DropdownMenuItem><DropdownMenuItem asChild><Link href="/patient-records" aria-current={path === "/patient-records" ? "page" : undefined} onClick={close}>患者病历</Link></DropdownMenuItem></>}</HoverNavigationMenu>
        : <div key={item.href} className="clinical-nav-entry"><Link href={item.href} aria-current={item.active ? "page" : undefined}>{item.label}</Link></div>)}</nav>
      <div className="clinical-account">
        <button type="button" onClick={dispatchOpenGlobalSearch} aria-label="打开全局搜索" title="全局搜索"><Search size={17} /></button>
        <DropdownMenu open={accountOpen} onOpenChange={setAccountOpen} modal={false}>
          <DropdownMenuTrigger asChild><button type="button" aria-label="账户菜单"><UserRound size={18} /><span>{user?.display_name || user?.username || "药师"}</span></button></DropdownMenuTrigger>
          <DropdownMenuContent align="end"><div className="px-2 py-2 text-sm"><strong>{user?.display_name || user?.username}</strong><p className="text-xs text-muted-foreground">{user?.department || "药学工作站"}</p></div><DropdownMenuSeparator /><DropdownMenuItem asChild><Link href="/settings" onClick={() => setAccountOpen(false)}><Settings className="mr-2 size-4" />个人设置</Link></DropdownMenuItem><DropdownMenuSeparator /><DropdownMenuItem onSelect={() => logout()}><LogOut className="mr-2 size-4" />退出登录</DropdownMenuItem></DropdownMenuContent>
        </DropdownMenu>
      </div>
    </header>

  </>;
}

/** The shell stays mounted during every standard workspace route change. */
export function ClinicalShell({ children }: { children: React.ReactNode }) {
  return <ClinicalNavigationProvider><ClinicalFrame>{children}</ClinicalFrame></ClinicalNavigationProvider>;
}

function ClinicalFrame({ children }: { children: React.ReactNode }) {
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
  return <SidebarProvider defaultOpen={false} persistState={false} className="clinical-shell">
    <ClinicalHeader />
    <div ref={scrollRef} className="clinical-content" data-page-scroll-container aria-busy={navigation?.pending || undefined}>
      <div ref={sceneRef} className="clinical-route-scene" data-navigation-hidden={navigation?.pending ? "true" : undefined} aria-hidden={navigation?.pending || undefined}>{children}</div>
      {navigation?.pending ? <div className="clinical-navigation-loading"><div className="clinical-navigation-progress" aria-hidden="true" /><RouteLoading /></div> : null}
    </div>
  </SidebarProvider>;
}

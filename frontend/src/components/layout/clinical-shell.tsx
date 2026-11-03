"use client";

import Link from "./navigation-link";
import { ClinicalNavigationProvider, useClinicalNavigation } from "./navigation-context";
import { HoverNavigationMenu } from "./hover-navigation-menu";
import { ManagementMenu } from "./management-menu";
import { RouteLoading } from "./route-loading";
import { usePathname } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { LogOut, MessageSquare, Search, Settings, UserRound } from "lucide-react";
import { useBranding, workstationName } from "@/lib/branding-context";
import { useAuth } from "@/lib/auth-context";
import { getFeatureFlagsResult } from "@/lib/api";
import { dispatchOpenGlobalSearch } from "@/components/search/global-search-events";
import { SidebarProvider } from "@/components/ui/sidebar";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";

const knowledgeRoutes = ["/library", "/kb", "/kb-submissions", "/rule-assets", "/vocabulary", "/document-distillation"];
/* 本地独有入口（上游没有这些页面）：并入「患者工作台」「智能体中心」两个下拉，
   顶栏仍是上游那 5~6 项。工作台总览 /workbench 是本地的功能枢纽页。 */
const patientMenuItems: { href: string; label: string }[] = [
  { href: "/", label: "患者工作台" },
  { href: "/patient-records", label: "患者病历" },
  { href: "/med-cases", label: "病历管理" },
  { href: "/med-cases/jobs", label: "智能体任务" },
  { href: "/task-center", label: "任务中心" },
  { href: "/workbench", label: "工作台总览" },
];
const abilityMenuItems: { href: string; label: string }[] = [
  { href: "/my-skills", label: "智能体中心" },
  { href: "/med-cases/agent-groups", label: "设置智能体组" },
  { href: "/pharmacist-workbench", label: "药师工作台" },
];
const abilityRoutes = ["/my-skills", "/skills", "/agents", "/admin-market", "/market", "/skill-assets", "/skill-studio", "/med-cases/agent-groups", "/pharmacist-workbench"];
const managementRoutes = ["/platform-config", "/users", "/departments", "/admin-settings", "/sandbox-settings", "/external-apis", "/external-tenants", "/nanobot-config", "/audits"];
const within = (path: string, roots: string[]) => roots.some(root => path === root || path.startsWith(root + "/"));

export function ClinicalHeader() {
  const path = usePathname() || "/";
  const { user, logout } = useAuth();
  const { branding } = useBranding();
  const [flags, setFlags] = useState({ scheduler: false, chat: false, skill_studio: false, skill_market: false });
  useEffect(() => { let active = true; void getFeatureFlagsResult().then(result => { if (active) setFlags(result.flags); }); return () => { active = false; }; }, []);
  const [openNavMenu, setOpenNavMenu] = useState<"patient" | "ability" | "management" | null>(null);
  const setMenuOpen = (name: "patient" | "ability" | "management", next: boolean) => setOpenNavMenu(current => next ? name : current === name ? null : current);
  const [accountOpen, setAccountOpen] = useState(false);
  useEffect(() => { setOpenNavMenu(null); setAccountOpen(false); }, [path]);
  const canWrite = user?.role === "admin" || user?.role === "member";
  const admin = user?.role === "admin";
  const knowledge = within(path, knowledgeRoutes);
  const abilities = within(path, abilityRoutes);
  const management = within(path, managementRoutes);
  const primary: { href: string; label: string; active: boolean }[] = [
    { href: "/", label: "患者工作台", active: path === "/" || path.startsWith("/patient-records") || within(path, ["/med-cases", "/task-center", "/workbench"]) },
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
        <HoverNavigationMenu key={item.href} label="患者工作台" active={item.active} open={openNavMenu === "patient"} onOpenChange={next => setMenuOpen("patient", next)} menuClassName="clinical-patient-menu">{close => <>{patientMenuItems.map(entry => <DropdownMenuItem asChild key={entry.href}><Link href={entry.href} aria-current={path === entry.href ? "page" : undefined} onClick={close}>{entry.label}</Link></DropdownMenuItem>)}</>}</HoverNavigationMenu>
        : item.href === "/my-skills" ?
        <HoverNavigationMenu key={item.href} label="智能体中心" active={item.active} open={openNavMenu === "ability"} onOpenChange={next => setMenuOpen("ability", next)} menuClassName="clinical-patient-menu">{close => <>{abilityMenuItems.map(entry => <DropdownMenuItem asChild key={entry.href}><Link href={entry.href} aria-current={path === entry.href ? "page" : undefined} onClick={close}>{entry.label}</Link></DropdownMenuItem>)}</>}</HoverNavigationMenu>
        : <div key={item.href} className="clinical-nav-entry"><Link href={item.href} aria-current={item.active ? "page" : undefined}>{item.label}</Link></div>)}</nav>
      <div className="clinical-account">
        <button type="button" onClick={dispatchOpenGlobalSearch} aria-label="打开全局搜索" title="全局搜索"><Search size={17} /></button>
        <DropdownMenu open={accountOpen} onOpenChange={setAccountOpen} modal={false}>
          <DropdownMenuTrigger asChild><button type="button" aria-label="账户菜单"><UserRound size={18} /><span>{user?.display_name || user?.username || "药师"}</span></button></DropdownMenuTrigger>
          <DropdownMenuContent align="end"><div className="px-2 py-2 text-sm"><strong>{user?.display_name || user?.username}</strong><p className="text-xs text-muted-foreground">{user?.department || "药学工作站"}</p></div><DropdownMenuSeparator />{canWrite && flags.chat ? <DropdownMenuItem asChild><Link href="/chat" onClick={() => setAccountOpen(false)}><MessageSquare className="mr-2 size-4" />药学助手</Link></DropdownMenuItem> : null}<DropdownMenuItem asChild><Link href="/settings" onClick={() => setAccountOpen(false)}><Settings className="mr-2 size-4" />个人设置</Link></DropdownMenuItem><DropdownMenuSeparator /><DropdownMenuItem onSelect={() => logout()}><LogOut className="mr-2 size-4" />退出登录</DropdownMenuItem></DropdownMenuContent>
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

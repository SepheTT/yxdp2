import {
  BookOpen, Bot, Clock, FileText, History, LayoutDashboard, MessageSquare,
  Settings, Warehouse,
  type LucideIcon,
} from "lucide-react";
import {
  canAccessProductCapability, matchProductCapability,
  type ProductAccessContext, type ProductRole,
} from "@/lib/product-capabilities";
import type { ClinicalNavEntry } from "@/components/layout/clinical-nav";

/**
 * 院内固定左侧菜单（替代同事分叉里的 GET /menus + 菜单/角色管理）。
 *
 * 内容按同事菜单种子（menu_service.py）整理：去掉数据字典、菜单管理、角色管理、
 * IM 助手、单点登录；补上主线入口（新创建助手、内容发布、对话）。
 * 每一项按“接口实际可读的角色”显示：
 * - minimumRole：院内接口与病历类接口的最低角色（病历类不对 viewer 显示）；
 * - 主线产品能力表里登记过的路由，再按能力表的角色、功能开关与 access_profile 过滤；
 * - chat_first 用户不套工作站外壳，也不显示任何菜单。
 */
type HospitalMenuLink = {
  label: string;
  href: string;
  minimumRole?: ProductRole;
  /** 不在菜单里、但归属该项高亮的页面路由。 */
  relatedRoutes?: string[];
};

type HospitalMenuItem = { id: string; icon: LucideIcon } & (
  HospitalMenuLink | { label: string; children: HospitalMenuLink[] }
);

const HOSPITAL_MENU: HospitalMenuItem[] = [
  {
    id: "workspace", label: "药师工作站", icon: LayoutDashboard,
    children: [
      { label: "工作台", href: "/pharmacist-workstation", minimumRole: "member", relatedRoutes: ["/patient-workspace"] },
      { label: "患者病历", href: "/patient-records", minimumRole: "member" },
      { label: "病历管理", href: "/med-cases", minimumRole: "member" },
      { label: "病案导入", href: "/med-cases/import", minimumRole: "member" },
      { label: "智能体报告", href: "/med-cases/reports", minimumRole: "member" },
      { label: "智能体任务", href: "/med-cases/jobs", minimumRole: "member", relatedRoutes: ["/case-analysis"] },
      { label: "任务中心", href: "/task-center", minimumRole: "member" },
      { label: "工作台总览", href: "/workbench", minimumRole: "member" },
    ],
  },
  {
    id: "agents", label: "智能体中心", icon: Bot,
    children: [
      { label: "智能体中心", href: "/my-skills" },
      { label: "设置智能体组", href: "/med-cases/agent-groups", minimumRole: "member" },
      { label: "药师工作台", href: "/pharmacist-workbench", minimumRole: "member" },
      { label: "新创建助手", href: "/skill-studio" },
    ],
  },
  {
    id: "pharmacy", label: "药库管理", icon: Warehouse,
    children: [
      { label: "药品近效期分析", href: "/pharmacy/expiry-analysis", minimumRole: "member" },
      { label: "维护药房基础数据", href: "/pharmacy/rooms", minimumRole: "member" },
    ],
  },
  { id: "scheduler", label: "定时任务", href: "/scheduled-tasks", icon: Clock },
  { id: "runs", label: "运行记录", href: "/skill-runs", icon: History },
  { id: "knowledge", label: "资料库", href: "/library", icon: BookOpen },
  { id: "office", label: "办公文档管理", href: "/office-documents", icon: FileText },
  { id: "chat", label: "对话", href: "/chat", icon: MessageSquare },
  {
    id: "management", label: "管理中心", icon: Settings,
    children: [
      { label: "管理总览", href: "/platform-config", minimumRole: "admin" },
      { label: "用户管理", href: "/users", minimumRole: "admin" },
      { label: "科室管理", href: "/departments", minimumRole: "admin" },
      { label: "品牌与登录页", href: "/platform-config/branding", minimumRole: "admin" },
      { label: "系统设置", href: "/admin-settings", minimumRole: "admin" },
      { label: "外部系统连接", href: "/platform-config/external-connections", minimumRole: "admin" },
      { label: "外部 API", href: "/external-apis", minimumRole: "admin" },
      { label: "API 调用方", href: "/external-tenants", minimumRole: "admin" },
      { label: "运行审计", href: "/audits", minimumRole: "admin" },
      { label: "运行诊断", href: "/platform-config/runtime-diagnostics", minimumRole: "admin" },
      { label: "API 可调用状态", href: "/platform-config/api-readiness", minimumRole: "admin" },
      { label: "离线交付状态", href: "/platform-config/offline-delivery", minimumRole: "admin" },
      { label: "运行环境", href: "/sandbox-settings", minimumRole: "admin" },
      { label: "内容发布", href: "/skill-assets", minimumRole: "admin" },
    ],
  },
];

const ROLE_LEVEL: Record<ProductRole, number> = { viewer: 0, member: 1, admin: 2 };

/** 当前用户能看到的两级导航（已按角色、功能开关过滤）。 */
export function getHospitalNav(context: ProductAccessContext): ClinicalNavEntry[] {
  if (context.accessProfile === "chat_first") return [];

  const canRead = (link: HospitalMenuLink): boolean => {
    if (link.minimumRole && ROLE_LEVEL[context.role] < ROLE_LEVEL[link.minimumRole]) return false;
    const capability = matchProductCapability(link.href);
    return !capability || canAccessProductCapability(capability, context);
  };
  const routesOf = (link: HospitalMenuLink): string[] => [link.href, ...(link.relatedRoutes ?? [])];

  return HOSPITAL_MENU.flatMap((item): ClinicalNavEntry[] => {
    if (!("children" in item)) {
      return canRead(item) ? [{ id: item.id, label: item.label, icon: item.icon, href: item.href, routes: routesOf(item) }] : [];
    }
    const children = item.children.filter(canRead);
    if (children.length === 0) return [];
    return [{
      id: item.id,
      label: item.label,
      icon: item.icon,
      routes: Array.from(new Set(children.flatMap(routesOf))),
      children: children.map(child => ({ href: child.href, label: child.label })),
    }];
  });
}

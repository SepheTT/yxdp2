import {
  BookOpen,
  Bot,
  Briefcase,
  Building2,
  ClipboardCheck,
  ClipboardList,
  Clock,
  Database,
  FileText,
  FolderOpen,
  History,
  KeyRound,
  LayoutDashboard,
  ListTree,
  Network,
  PackageCheck,
  Palette,
  Search,
  Server,
  Settings,
  Shield,
  Users,
  Warehouse,
  Pill,
  type LucideIcon,
} from 'lucide-react'

/**
 * 左侧导航的数据模型（最多两级）。
 *
 * 一级是入口本身：带 children 的入口在展开态显示二级列表，收起态用浮层展开；
 * 不带 children 的入口直接跳转。院内分支的菜单数据来自固定配置
 * config/hospital-menu.ts（getHospitalNav）；下面按扁平行组装的函数保留自同事分叉，
 * 院内分支未接 GET /menus。
 */
export type ClinicalNavLink = { href: string; label: string }

export type ClinicalNavGroup = {
  id: string
  label: string
  icon: LucideIcon
  /** 整组拥有的路由：组内任一页面命中时一级项高亮。 */
  routes: string[]
  children: ClinicalNavLink[]
}

export type ClinicalNavLinkItem = {
  id: string
  label: string
  icon: LucideIcon
  href: string
  routes: string[]
}

export type ClinicalNavEntry = ClinicalNavGroup | ClinicalNavLinkItem

/** GET /menus 返回的扁平菜单行。 */
export type ClinicalNavMenuRow = {
  menu_id: string
  parent_id: string | null
  name: string
  path: string
  icon: string
  visible?: boolean
  starred?: boolean
  sort_order: number
}

export const isNavGroup = (entry: ClinicalNavEntry): entry is ClinicalNavGroup => 'children' in entry

const NAV_ICONS: Record<string, LucideIcon> = {
  'layout-dashboard': LayoutDashboard,
  'file-text': FileText,
  'folder': FolderOpen,
  'folder-open': FolderOpen,
  'clipboard-check': ClipboardCheck,
  'clipboard-list': ClipboardList,
  'building-2': Building2,
  'key-round': KeyRound,
  'list-tree': ListTree,
  'database': Database,
  'package-check': PackageCheck,
  'book-open': BookOpen,
  'network': Network,
  'palette': Palette,
  'briefcase': Briefcase,
  'history': History,
  'settings': Settings,
  'shield': Shield,
  'server': Server,
  'search': Search,
  'clock': Clock,
  'users': Users,
  'bot': Bot,
  'warehouse': Warehouse,
  'pill': Pill,
}

export function navIcon(key: string): LucideIcon {
  return NAV_ICONS[key] ?? LayoutDashboard
}

/** 菜单链接可以带查询参数（例如 /case-analysis?group=xxx），路由匹配只看路径。 */
const routePath = (href: string): string => href.split('?')[0] || '/'

const routeMatches = (path: string, route: string): boolean => {
  const target = routePath(route)
  return target === '/' ? path === '/' : path === target || path.startsWith(`${target}/`)
}

/** href 带的每个查询参数都必须在当前地址里同值出现。 */
const queryMatches = (search: string, href: string): boolean => {
  const index = href.indexOf('?')
  if (index < 0) return true
  const expected = new URLSearchParams(href.slice(index + 1))
  const actual = new URLSearchParams(search)
  for (const [key, value] of expected) {
    if (!actual.getAll(key).includes(value)) return false
  }
  return true
}

export const matchesAnyRoute = (path: string, routes: string[]): boolean =>
  routes.some((route) => routeMatches(path, route))

/** 命中的最长路由：用来在重叠的路由段之间判定归属。 */
function bestMatchingRoute(path: string, routes: string[]): string | null {
  let best: string | null = null
  for (const route of routes) {
    if (!routeMatches(path, route)) continue
    if (!best || routePath(route).length > routePath(best).length) best = route
  }
  return best
}

/**
 * 最具体的二级项胜出：/med-cases/jobs 属于智能体任务，不属于病历管理。
 * 同一路径、不同查询参数的多个入口（药学全场景的 10 个智能体组）再按查询参数区分。
 */
function activeChild(path: string, search: string, children: ClinicalNavLink[]): ClinicalNavLink | null {
  const matching = children.filter((child) => routeMatches(path, child.href))
  const exact = matching.filter((child) => queryMatches(search, child.href))
  if (!exact.length) return null
  return exact.reduce((best, child) =>
    routePath(child.href).length > routePath(best.href).length ? child : best, exact[0])
}

/**
 * 解析当前路由的归属。按"命中路由最长"判定，避免 /med-cases 把
 * /med-cases/agent-groups 抢到「药师工作站」；同长度时按展示顺序取胜。
 * 组内二级项也取最长匹配（/med-cases/jobs 属于智能体任务）。
 */
export function resolveClinicalNav(
  path: string,
  entries: ClinicalNavEntry[],
  search = '',
): { entry: ClinicalNavEntry | null; childHref: string | null } {
  let owner: ClinicalNavEntry | null = null
  let ownerRouteLength = -1
  for (const entry of entries) {
    const route = bestMatchingRoute(path, entry.routes)
    if (!route) continue
    if (routePath(route).length > ownerRouteLength) {
      owner = entry
      ownerRouteLength = routePath(route).length
    }
  }
  if (!owner) return { entry: null, childHref: null }
  if (isNavGroup(owner)) {
    return { entry: owner, childHref: activeChild(path, search, owner.children)?.href ?? null }
  }
  return { entry: owner, childHref: owner.href }
}

const byOrder = (a: ClinicalNavMenuRow, b: ClinicalNavMenuRow): number =>
  a.sort_order - b.sort_order || a.name.localeCompare(b.name, 'zh-CN')

/**
 * 把后端菜单行组装成两级导航。后端已经按当前用户角色和功能开关过滤过，
 * 这里不再内置任何菜单文案或路由。
 */
export function buildClinicalNavFromMenus(menus: ClinicalNavMenuRow[]): ClinicalNavEntry[] {
  const visible = menus.filter((menu) => menu.visible !== false)
  const roots = visible.filter((menu) => menu.parent_id === null).sort(byOrder)
  return roots.map((root) => {
    const children = visible
      .filter((menu) => menu.parent_id === root.menu_id)
      .sort(byOrder)
    const icon = navIcon(root.icon)
    if (children.length > 0) {
      const routes = Array.from(new Set([root.path, ...children.map((child) => child.path)]))
      return {
        id: root.menu_id,
        label: root.name,
        icon,
        routes,
        children: children.map((child) => ({ href: child.path, label: child.name })),
      }
    }
    return {
      id: root.menu_id,
      label: root.name,
      icon,
      href: root.path,
      routes: [root.path],
    }
  })
}

import {
  FileText,
  FolderOpen,
  MessageSquare,
  Layers,
  BarChart3,
  BookOpen,
  Briefcase,
  Shield,
  Bot,
  Home,
  Settings,
  Users,
  Container,
  Building2,
  ClipboardCheck,
  PenLine,
  Search,
  Boxes,
  Network,
  ArchiveRestore,
  PackageCheck,
  FileCheck2,
  Plus,
  Wrench,
} from 'lucide-react'
import type { SidebarData } from './types'
import { getProductCapability } from '@/lib/product-capabilities'
import { glyphIcon } from '@/components/icons/ui-glyphs'

// Product copy and routes come from the canonical capability registry. Icons
// remain a presentation concern here and are deliberately not part of the
// backend policy mapping.

function capabilityItem(id: string, icon: React.ElementType, title?: string) {
  const capability = getProductCapability(id)
  if (!capability) {
    throw new Error(`Unknown product capability: ${id}`)
  }
  return {
    title: title ?? capability.label,
    url: capability.route,
    icon,
  }
}

// ─── Member-level items (member + admin) ──────────────────────────

export const MEMBER_ITEMS = [
  capabilityItem('tasks.runs', FileText),
  capabilityItem('knowledge.library', FolderOpen),
]

// ─── Viewer-level items (viewer can only browse, not create) ──────

export const VIEWER_ITEMS = [
  capabilityItem('tasks.runs', FileText),
  capabilityItem('knowledge.library', FolderOpen),
]

export const CHAT_ITEM = {
  ...capabilityItem('agents.chat', MessageSquare),
}

export const SEARCH_ITEM = capabilityItem('home.search', Search)

export const WRITING_ITEM = capabilityItem('agents.writing', PenLine)

export const MY_SKILLS_ITEM = capabilityItem('agents.my_skills', Briefcase)

export const MARKET_ITEM = capabilityItem('agents.market', BookOpen)

export const SKILL_STUDIO_ITEM = capabilityItem('agent_admin.studio', Layers)

export const MEMBER_SKILL_STUDIO_ITEM = capabilityItem('agent_admin.ai_create', Layers)

export const CAPABILITY_MATRIX_ITEM = capabilityItem('agent_admin.capability_matrix', Boxes)
export const AGENT_EXPOSURE_ITEM = capabilityItem('agent_admin.exposure', Search)

// ─── Admin-only items ─────────────────────────────────────────────

export const EXTERNAL_APIS_ITEM = capabilityItem('platform.external_apis', Network)

export const EXTERNAL_TENANTS_ITEM = capabilityItem('platform.external_tenants', Building2)

// Read-only offline delivery receipts status page (no actions, no polling).
export const OFFLINE_DELIVERY_ITEM = capabilityItem('operations.offline_delivery', PackageCheck)

export const EXTERNAL_API_READINESS_ITEM = capabilityItem('operations.api_readiness', Network)

export const RUNTIME_DIAGNOSTICS_ITEM = capabilityItem('operations.runtime_diagnostics', Search)

export const DOCUMENT_DISTILLATION_ITEM = capabilityItem('knowledge_admin.distillation', FileCheck2)

export const VOCABULARY_ITEM = capabilityItem('knowledge_admin.vocabulary', BookOpen)

export const RULE_ASSETS_ITEM = capabilityItem('knowledge.rule_assets', Shield)
export const KB_SUBMISSIONS_ITEM = capabilityItem('knowledge.submissions', ClipboardCheck)

export const ADMIN_ITEMS = [
  OFFLINE_DELIVERY_ITEM,
  EXTERNAL_API_READINESS_ITEM,
  RUNTIME_DIAGNOSTICS_ITEM,
  DOCUMENT_DISTILLATION_ITEM,
  capabilityItem('people.users', Users),
  capabilityItem('people.departments', Building2),
  capabilityItem('agent_admin.skills', BarChart3),
  capabilityItem('agent_admin.prompt', FileText),
  capabilityItem('agent_admin.flow', Network),
  capabilityItem('agent_admin.chart', ClipboardCheck),
  capabilityItem('agent_admin.packages', PackageCheck),
  capabilityItem('agent_admin.assets', ArchiveRestore),
  AGENT_EXPOSURE_ITEM,
  CAPABILITY_MATRIX_ITEM,
  capabilityItem('agent_admin.type_registry', Boxes),
  capabilityItem('agent_admin.capability_catalog', BookOpen),
  capabilityItem('agent_admin.nl_author', PenLine),
  capabilityItem('agent_admin.market', Briefcase),
  capabilityItem('agent_admin.releases', PackageCheck),
  capabilityItem('agent_admin.sandbox', Container),
  capabilityItem('agent_admin.sandbox_settings', Settings),
  capabilityItem('knowledge_admin.kb', BookOpen),
  RULE_ASSETS_ITEM,
  VOCABULARY_ITEM,
  EXTERNAL_APIS_ITEM,
  EXTERNAL_TENANTS_ITEM,
  capabilityItem('platform.branding', Settings),
  capabilityItem('platform.settings', Settings),
  capabilityItem('operations.audits', Shield),
  capabilityItem('platform.nanobot', Bot),
]

export function getVisibleAdminItems(flags: { productRegistryEnabled?: boolean }) {
  return ADMIN_ITEMS.filter((item) => (
    item.url !== CAPABILITY_MATRIX_ITEM.url || flags.productRegistryEnabled === true
  ))
}

// ─── Member+ management items (visible to member and admin, not viewer) ──

export const MEMBER_MGMT_ITEMS = [
  KB_SUBMISSIONS_ITEM,
  RULE_ASSETS_ITEM,
]

export const SETTINGS_ITEM = capabilityItem('people.personal_settings', Settings)

// ── 产品壳（product shell）的导航项：UI v2 起名称与图标都换成新设计那一套 ──
//    名称走第三个参数（覆盖注册表 label，注册表名保持不动，搜索/管理中心仍在用）；
//    跳转仍由注册表的 route 决定（见 capabilityItem）。
export const HOME_ITEM = capabilityItem('home.dashboard', Home)
export const PRODUCT_TASK_ITEM = {
  ...capabilityItem('agents.chat', glyphIcon('chat'), '新建会话'),
  // 只在 /chat 本页高亮；进入 /chat/{id} 后不再保持选中（见 nav-group 的 chat_new 分支）
  activeMatch: 'chat_new' as const,
}
export const PRODUCT_CAPABILITY_ITEM = {
  ...capabilityItem('agents.my_skills', glyphIcon('skills'), '能力库'),
  activeMatch: 'capability_group' as const,
}
export const PRODUCT_KNOWLEDGE_ITEM = {
  ...capabilityItem('knowledge.library', glyphIcon('knowledge'), '知识库'),
  activeMatch: 'knowledge_group' as const,
}
// 运行记录已从产品壳菜单移除（按需求：不留）。tasks.runs 仍用于旧工作台壳的 MEMBER_ITEMS。
// 工作台（用户口径 2026-10-02）：侧栏第一项指向**新的工作台页面** `/workbench`；
// 页面里的「病例管理」再进 `/patient-records`。所以高亮走 `workbench_group`（两个路径都算这一项）。
// 注册表里仍然保留 `patient_records.list`（全局搜索 / 管理中心照旧用）。
export const PRODUCT_WORKBENCH_ITEM = {
  ...capabilityItem('home.workbench', glyphIcon('workbench'), '工作台'),
  activeMatch: 'workbench_group' as const,
}
export const WORKSPACE_PATIENT_RECORDS_ITEM = capabilityItem('patient_records.list', glyphIcon('records'), '病历中心')
export const PRODUCT_RUNS_ITEM = capabilityItem('tasks.runs', FileText, '运行记录')
export const MANAGEMENT_CENTER_ITEM = {
  ...capabilityItem('platform.directory', glyphIcon('settings'), '管理中心'),
  activeMatch: 'management_group' as const,
}

// Backward compat: old name used by some components
export const REVIEWER_ITEMS = MEMBER_ITEMS

/**
 * Build sidebar data with feature flags and role applied.
 *
 * Role filtering:
 * - viewer: browse-only items (no create/edit), AI chat
 * - member: all workspace items + chat + studio
 * - admin: member + admin management items
 *
 * 2026-09-28 用户口径："把定时任务隐藏左侧栏的" —— 「定时任务」不再进侧栏
 * （下面两处插入点都删了）。页面 /scheduled-tasks 本身不变，入口改到**新建会话页输入框下面的
 * 快捷标签**（NewTaskComposer 的 QUICK_CHIPS）。schedulerEnabled 这个开关仍照旧解析并传入
 * （app-sidebar 用它算 isSchedulerNavigationEnabled，快捷标签也用它），只是不再往侧栏塞这一项。
 */

export function buildSidebarData(flags: {
  chatEnabled: boolean
  studioEnabled: boolean
  marketEnabled?: boolean
  schedulerEnabled?: boolean
  productRegistryEnabled?: boolean
  productShellEnabled?: boolean
  agentCatalogEnabled?: boolean
  accessProfile?: string
  isClinicalReviewer?: boolean
  role?: string  // "admin" | "member" | "viewer"
}): SidebarData {
  const role = flags.role || 'member'
  const isAdmin = role === 'admin'
  const isMember = role === 'member' || isAdmin
  const vocabularyVisible = flags.accessProfile !== 'chat_first' && (isAdmin || (role === 'member' && flags.isClinicalReviewer === true))

  if (flags.productShellEnabled && flags.accessProfile !== 'chat_first') {
    return {
      navGroups: [
        {
          title: '导航',
          items: [
            // 用户口径（2026-10-02）："把侧边栏的工作台放到第二个吧，新建会话放在第一个" ——
            // 第一项 = 新建会话（chatEnabled 关掉时自然消失），第二项 = 工作台。
            ...(flags.chatEnabled ? [PRODUCT_TASK_ITEM] : []),
            PRODUCT_WORKBENCH_ITEM,
            PRODUCT_CAPABILITY_ITEM,
            PRODUCT_KNOWLEDGE_ITEM,
            // 定时任务已从侧栏移除（用户口径 2026-09-28），见文件头注释。
            // 管理中心不再放在顶部导航：UI v2 把它放到侧栏底部（由 ProductSidebarBody
            // 单独渲染 MANAGEMENT_CENTER_ITEM），与 /portal 新设计一致。
            // 运行记录同样不进产品壳菜单（本地口径：不留；导出仍保留）。
            // 上游（2026-10 合并）在这四项之后还加了「病历 / 定时执行 / 运行记录 / 用药写法词库 /
            // 管理中心」，本地 UI v2 的顶部导航刻意只保留四项（新建会话 / 工作台 / 能力库 / 知识库），
            // 所以这里不并入；要恢复其中某项，按上游那几行加回来即可。
          ],
        },
      ],
    }
  }

  // ── 工作台 ──
  const workspaceBase = isMember ? [...MEMBER_ITEMS] : [...VIEWER_ITEMS]
  const workspaceItems = [
    HOME_ITEM,
    ...(flags.chatEnabled ? [CHAT_ITEM, SEARCH_ITEM] : []),
    ...workspaceBase,
    ...(flags.accessProfile !== 'chat_first' ? [WORKSPACE_PATIENT_RECORDS_ITEM] : []),
    // 定时任务已从侧栏移除（用户口径 2026-09-28），见文件头注释。
  ]

  const groups: SidebarData['navGroups'] = [
    {
      title: '工作台',
      items: workspaceItems,
    },
  ]

  // ── 实验室 ──
  if (isMember) {
    const labItems = [
      MY_SKILLS_ITEM,
      ...(flags.marketEnabled ? [MARKET_ITEM] : []),
      ...(flags.studioEnabled ? [isAdmin ? SKILL_STUDIO_ITEM : MEMBER_SKILL_STUDIO_ITEM] : []),
    ]
    groups.push({
      title: '实验室',
      items: labItems,
    })
  }

  if (isMember) {
    groups.push({
      title: '职责与治理',
      items: [...MEMBER_MGMT_ITEMS, ...(vocabularyVisible ? [VOCABULARY_ITEM] : [])],
    })
  }

  if (isAdmin) {
    const responsibilityRoutes = new Set([...MEMBER_MGMT_ITEMS, VOCABULARY_ITEM].map((item) => item.url))
    groups.push({
      title: '管理',
      items: [
        {
          title: '平台管理',
          icon: Settings,
          // Responsibility shortcuts stay in their own group; the management
          // directory itself still uses the complete ADMIN_ITEMS collection.
          items: getVisibleAdminItems(flags).filter((item) => !responsibilityRoutes.has(item.url)),
        },
      ],
    })
  }

  return { navGroups: groups }
}

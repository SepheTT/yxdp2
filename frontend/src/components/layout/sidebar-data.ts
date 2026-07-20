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
  Clock,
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
  collapseSidebarOnClick: true,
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

export const HOME_ITEM = capabilityItem('home.dashboard', Home)
export const PRODUCT_AGENT_ITEM = capabilityItem('agents.catalog', Bot, '智能体')
export const PRODUCT_AGENT_LEGACY_ITEM = capabilityItem('agents.my_skills', Bot, '智能体')
export const PRODUCT_TASKS_ITEM = capabilityItem('tasks.runs', FileText, '任务')
export const PRODUCT_KNOWLEDGE_ITEM = capabilityItem('knowledge.library', FolderOpen, '知识')
export const MANAGEMENT_CENTER_ITEM = capabilityItem('platform.directory', Settings, '管理中心')

function buildCapabilityCenterItem(flags: {
  role: string
  marketEnabled?: boolean
  studioEnabled: boolean
  agentCatalogEnabled?: boolean
}) {
  const isAdmin = flags.role === 'admin'
  const canManage = flags.role === 'member' || isAdmin
  return {
    title: '能力',
    icon: Briefcase,
    activeMatch: 'capability_group' as const,
    items: [
      {
        title: flags.role === 'viewer' ? '可用能力' : '我的能力',
        url: '/my-skills',
        icon: Briefcase,
        activeMatch: 'capability_root' as const,
      },
      ...(flags.agentCatalogEnabled ? [{
        title: '智能体',
        url: '/my-skills?presentation=agent',
        icon: Bot,
        activeMatch: 'capability_agent' as const,
      }] : []),
      {
        title: '技能',
        url: '/my-skills?presentation=skill',
        icon: Wrench,
        activeMatch: 'capability_skill' as const,
      },
      ...(canManage && flags.marketEnabled ? [{
        title: '能力广场',
        url: '/market',
        icon: BookOpen,
        activeMatch: 'capability_market' as const,
      }] : []),
      ...(canManage && flags.studioEnabled ? [{
        title: '创建能力',
        url: isAdmin ? '/skill-studio' : '/skill-studio/ai-create?returnTo=%2Fmy-skills',
        icon: Plus,
        activeMatch: 'capability_create' as const,
      }] : []),
    ],
  }
}

const MANAGEMENT_CENTER_GROUP = {
  title: '管理中心',
  icon: Settings,
  activeMatch: 'management_group' as const,
  items: [
    { title: '管理首页', url: '/platform-config', icon: Home, activeMatch: 'management_home' as const },
    { title: '人员与权限', url: '/users', icon: Users, activeMatch: 'management_people' as const },
    { title: '能力治理与发布', url: '/skills', icon: Layers, activeMatch: 'management_capabilities' as const },
    { title: '知识与规则', url: '/kb', icon: BookOpen, activeMatch: 'management_knowledge' as const },
    { title: '平台与集成', url: '/admin-settings', icon: Settings, activeMatch: 'management_platform' as const },
    { title: '运维与审计', url: '/audits', icon: Shield, activeMatch: 'management_operations' as const },
  ],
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
 */
export const SCHEDULED_TASKS_ITEM = capabilityItem('tasks.scheduled', Clock)

export function buildSidebarData(flags: {
  chatEnabled: boolean
  studioEnabled: boolean
  marketEnabled?: boolean
  schedulerEnabled?: boolean
  productRegistryEnabled?: boolean
  productShellEnabled?: boolean
  agentCatalogEnabled?: boolean
  accessProfile?: string
  role?: string  // "admin" | "member" | "viewer"
}): SidebarData {
  const role = flags.role || 'member'
  const isAdmin = role === 'admin'
  const isMember = role === 'member' || isAdmin

  if (flags.productShellEnabled && flags.accessProfile !== 'chat_first') {
    return {
      navGroups: [
        {
          title: '导航',
          items: [
            HOME_ITEM,
            buildCapabilityCenterItem({
              role,
              marketEnabled: flags.marketEnabled,
              studioEnabled: flags.studioEnabled,
              agentCatalogEnabled: flags.agentCatalogEnabled,
            }),
            ...(flags.chatEnabled ? [CHAT_ITEM] : []),
            PRODUCT_TASKS_ITEM,
            PRODUCT_KNOWLEDGE_ITEM,
          ],
        },
        ...(isAdmin ? [{ title: '管理', items: [MANAGEMENT_CENTER_GROUP] }] : []),
      ],
    }
  }

  // ── 工作台 ──
  const workspaceBase = isMember ? [...MEMBER_ITEMS] : [...VIEWER_ITEMS]
  const workspaceItems = [
    HOME_ITEM,
    ...(flags.chatEnabled ? [CHAT_ITEM, SEARCH_ITEM] : []),
    ...workspaceBase,
    ...(isMember && flags.schedulerEnabled ? [SCHEDULED_TASKS_ITEM] : []),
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
      items: MEMBER_MGMT_ITEMS,
    })
  }

  if (isAdmin) {
    const responsibilityRoutes = new Set(MEMBER_MGMT_ITEMS.map((item) => item.url))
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

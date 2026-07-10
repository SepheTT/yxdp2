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
  Wrench,
  ArchiveRestore,
  PackageCheck,
  FileCheck2,
} from 'lucide-react'
import type { SidebarData } from './types'

// Feature-flag + role–aware sidebar data is built at runtime by useSidebarData() hook.
// This file exports the static structure; dynamic items are injected in the hook.

// ─── Member-level items (member + admin) ──────────────────────────

export const MEMBER_ITEMS = [
  {
    title: '任务看板',
    url: '/skill-runs',
    icon: FileText,
  },
  {
    title: '资料库',
    url: '/library',
    icon: FolderOpen,
  },
]

// ─── Viewer-level items (viewer can only browse, not create) ──────

export const VIEWER_ITEMS = [
  {
    title: '任务看板',
    url: '/skill-runs',
    icon: FileText,
  },
  {
    title: '资料库',
    url: '/library',
    icon: FolderOpen,
  },
]

export const CHAT_ITEM = {
  title: '新建对话',
  url: '/chat',
  icon: MessageSquare,
  collapseSidebarOnClick: true,
}

export const SEARCH_ITEM = {
  title: '搜索',
  url: '/search',
  icon: Search,
}

export const WRITING_ITEM = {
  title: 'AI 写作',
  url: '/writing',
  icon: PenLine,
}

export const MY_SKILLS_ITEM = {
  title: '我的能力',
  url: '/my-skills',
  icon: Briefcase,
}

export const MARKET_ITEM = {
  title: '能力广场',
  url: '/market',
  icon: BookOpen,
}

export const SKILL_STUDIO_ITEM = {
  title: '创作中心',
  url: '/skill-studio',
  icon: Layers,
}

export const MEMBER_SKILL_STUDIO_ITEM = {
  ...SKILL_STUDIO_ITEM,
  url: '/skill-studio/ai-create',
}

export const CAPABILITY_MATRIX_ITEM = {
  title: '能力矩阵',
  url: '/skill-platform/capabilities',
  icon: Boxes,
}

// ─── Admin-only items ─────────────────────────────────────────────

export const EXTERNAL_APIS_ITEM = {
  title: '外部 API',
  url: '/external-apis',
  icon: Network,
}

export const EXTERNAL_TENANTS_ITEM = {
  title: '租户管理',
  url: '/external-tenants',
  icon: Building2,
}

export const PLATFORM_CONFIG_ITEM = {
  title: '平台配置',
  url: '/platform-config',
  icon: Wrench,
}

// Read-only offline delivery receipts status page (no actions, no polling).
export const OFFLINE_DELIVERY_ITEM = {
  title: '离线交付状态',
  url: '/platform-config/offline-delivery',
  icon: PackageCheck,
}

export const EXTERNAL_API_READINESS_ITEM = {
  title: 'API 可调用状态',
  url: '/platform-config/api-readiness',
  icon: Network,
}

export const RUNTIME_DIAGNOSTICS_ITEM = {
  title: '运行诊断',
  url: '/platform-config/runtime-diagnostics',
  icon: Search,
}

export const DOCUMENT_DISTILLATION_ITEM = {
  title: '文档蒸馏',
  url: '/document-distillation',
  icon: FileCheck2,
}

export const ADMIN_ITEMS = [
  PLATFORM_CONFIG_ITEM,
  OFFLINE_DELIVERY_ITEM,
  EXTERNAL_API_READINESS_ITEM,
  RUNTIME_DIAGNOSTICS_ITEM,
  DOCUMENT_DISTILLATION_ITEM,
  {
    title: '用户管理',
    url: '/users',
    icon: Users,
  },
  {
    title: '部门管理',
    url: '/departments',
    icon: Building2,
  },
  {
    title: '能力管理',
    url: '/skills',
    icon: BarChart3,
  },
  {
    title: '能力资产',
    url: '/skill-assets',
    icon: ArchiveRestore,
  },
  EXTERNAL_APIS_ITEM,
  EXTERNAL_TENANTS_ITEM,
  {
    title: '知识库',
    url: '/kb',
    icon: BookOpen,
  },
  {
    title: '市场管理',
    url: '/admin-market',
    icon: Briefcase,
  },
  {
    title: '系统设置',
    url: '/admin-settings',
    icon: Settings,
  },
  {
    title: '运行时镜像',
    url: '/sandbox-settings',
    icon: Container,
  },
  {
    title: '运行审计',
    url: '/audits',
    icon: Shield,
  },
  {
    title: 'IM 助手',
    url: '/nanobot-config',
    icon: Bot,
  },
]

// ─── Member+ management items (visible to member and admin, not viewer) ──

export const MEMBER_MGMT_ITEMS = [
  {
    title: '资料审批',
    url: '/kb-submissions',
    icon: ClipboardCheck,
  },
]

export const SETTINGS_ITEM = {
  title: '个人中心',
  url: '/settings',
  icon: Settings,
}

export const HOME_ITEM = {
  title: '仪表盘',
  url: '/',
  icon: Home,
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
export const SCHEDULED_TASKS_ITEM = {
  title: '计划执行',
  url: '/scheduled-tasks',
  icon: Clock,
}

export function buildSidebarData(flags: {
  chatEnabled: boolean
  studioEnabled: boolean
  marketEnabled?: boolean
  schedulerEnabled?: boolean
  productRegistryEnabled?: boolean
  role?: string  // "admin" | "member" | "viewer"
}): SidebarData {
  const role = flags.role || 'member'
  const isAdmin = role === 'admin'
  const isMember = role === 'member' || isAdmin

  // ── 工作台 ──
  const workspaceBase = isMember ? [...MEMBER_ITEMS] : [...VIEWER_ITEMS]
  const workspaceItems = [
    HOME_ITEM,
    ...(flags.chatEnabled ? [CHAT_ITEM, SEARCH_ITEM] : []),
    ...(isMember ? [WRITING_ITEM] : []),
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
      ...(flags.productRegistryEnabled ? [CAPABILITY_MATRIX_ITEM] : []),
    ]
    groups.push({
      title: '实验室',
      items: labItems,
    })
  }

  // Approval sidebar group intentionally hidden — KB submissions can still be
  // reached directly at /kb-submissions until the feature is re-enabled.

  if (isAdmin) {
    groups.push({
      title: '管理',
      items: [
        {
          title: '平台管理',
          icon: Settings,
          items: ADMIN_ITEMS,
        },
      ],
    })
  }

  return { navGroups: groups }
}

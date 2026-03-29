import {
  Plus,
  FileText,
  ShoppingCart,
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
  Component,
  Users,
  Clock,
  Container,
  Building2,
  ClipboardCheck,
  PenLine,
} from 'lucide-react'
import type { SidebarData } from './types'

// Feature-flag + role–aware sidebar data is built at runtime by useSidebarData() hook.
// This file exports the static structure; dynamic items are injected in the hook.

// ─── Member-level items (member + admin) ──────────────────────────

export const MEMBER_ITEMS = [
  {
    title: '专项任务',
    url: '/reviews/new',
    icon: Plus,
  },
  {
    title: '任务看板',
    url: '/reviews',
    icon: FileText,
  },
  {
    title: '我的技能',
    url: '/my-skills',
    icon: Component,
  },
  {
    title: '技能市场',
    url: '/market',
    icon: ShoppingCart,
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
    url: '/reviews',
    icon: FileText,
  },
  {
    title: '资料库',
    url: '/library',
    icon: FolderOpen,
  },
]

export const CHAT_ITEM = {
  title: 'AI 对话',
  url: '/chat',
  icon: MessageSquare,
}

export const WRITING_ITEM = {
  title: 'AI 创作',
  url: '/writing',
  icon: PenLine,
}

export const SKILL_STUDIO_ITEM = {
  title: 'Skill Studio',
  url: '/skill-studio',
  icon: Layers,
}

// ─── Admin-only items ─────────────────────────────────────────────

export const ADMIN_ITEMS = [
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
    title: 'Skill 管理',
    url: '/skills',
    icon: BarChart3,
  },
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
    title: '沙箱环境',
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
    title: 'KB 审批',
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
  title: '定时任务',
  url: '/scheduled-tasks',
  icon: Clock,
}

export function buildSidebarData(flags: {
  chatEnabled: boolean
  studioEnabled: boolean
  schedulerEnabled?: boolean
  role?: string  // "admin" | "member" | "viewer"
}): SidebarData {
  const role = flags.role || 'member'
  const isAdmin = role === 'admin'
  const isMember = role === 'member' || isAdmin

  // Workspace items based on role
  const workspaceBase = isMember ? [...MEMBER_ITEMS] : [...VIEWER_ITEMS]
  const workspaceItems = [
    ...(flags.chatEnabled ? [CHAT_ITEM] : []),
    ...(isMember ? [WRITING_ITEM] : []),
    ...workspaceBase,
    ...(isMember && flags.schedulerEnabled ? [SCHEDULED_TASKS_ITEM] : []),
    ...(isMember && flags.studioEnabled ? [SKILL_STUDIO_ITEM] : []),
    SETTINGS_ITEM,
  ]

  const groups = [
    {
      title: '工作台',
      items: workspaceItems,
    },
  ]

  // Member+ management items (visible to member and admin)
  if (isMember && MEMBER_MGMT_ITEMS.length > 0) {
    groups.push({
      title: '审批',
      items: [...MEMBER_MGMT_ITEMS],
    })
  }

  // Admin management group (admin only)
  if (isAdmin) {
    groups.push({
      title: '管理',
      items: [
        ...ADMIN_ITEMS,
        ...(flags.studioEnabled ? [SKILL_STUDIO_ITEM] : []),
      ],
    })
  }

  groups.push({
    title: '',
    items: [HOME_ITEM],
  })

  return { navGroups: groups }
}

import {
  Plus,
  FileText,
  Wrench,
  ShoppingCart,
  FolderOpen,
  MessageSquare,
  Layers,
  BarChart3,
  BookOpen,
  FlaskConical,
  CheckCircle2,
  Briefcase,
  Shield,
  Bot,
  Home,
} from 'lucide-react'
import type { SidebarData } from './types'

// Feature-flag–aware sidebar data is built at runtime by useSidebarData() hook.
// This file exports the static structure; dynamic items are injected in the hook.

export const REVIEWER_ITEMS = [
  {
    title: '开始任务',
    url: '/reviews/new',
    icon: Plus,
  },
  {
    title: '任务看板',
    url: '/reviews',
    icon: FileText,
  },
  {
    title: '通用任务',
    url: '/general-tasks',
    icon: Wrench,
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

export const CHAT_ITEM = {
  title: 'AI 对话',
  url: '/chat',
  icon: MessageSquare,
}

export const SKILL_STUDIO_ITEM = {
  title: 'Skill Studio',
  url: '/skill-studio',
  icon: Layers,
}

export const ADMIN_ITEMS = [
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
    title: '沙箱测试',
    url: '/sandbox',
    icon: FlaskConical,
  },
  {
    title: '发布中心',
    url: '/releases',
    icon: CheckCircle2,
  },
  {
    title: '市场管理',
    url: '/admin-market',
    icon: Briefcase,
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

export const HOME_ITEM = {
  title: '仪表盘',
  url: '/',
  icon: Home,
}

/**
 * Build sidebar data with feature flags applied.
 */
export function buildSidebarData(flags: {
  chatEnabled: boolean
  studioEnabled: boolean
}): SidebarData {
  const reviewerItems = [
    ...REVIEWER_ITEMS,
    ...(flags.chatEnabled ? [CHAT_ITEM] : []),
    ...(flags.studioEnabled ? [SKILL_STUDIO_ITEM] : []),
  ]

  const adminItems = [
    ...ADMIN_ITEMS,
    ...(flags.studioEnabled ? [SKILL_STUDIO_ITEM] : []),
  ]

  return {
    navGroups: [
      {
        title: '工作台',
        items: reviewerItems,
      },
      {
        title: '管理',
        items: adminItems,
      },
      {
        title: '',
        items: [HOME_ITEM],
      },
    ],
  }
}

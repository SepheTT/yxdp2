type BaseNavItem = {
  title: string
  badge?: string
  icon?: React.ElementType
  collapseSidebarOnClick?: boolean
  activeMatch?:
    | 'chat_new'
    | 'capability_group'
    | 'capability_root'
    | 'capability_agent'
    | 'capability_skill'
    | 'capability_market'
    | 'capability_create'
    | 'knowledge_group'
    | 'management_group'
    | 'management_home'
    | 'management_people'
    | 'management_capabilities'
    | 'management_knowledge'
    | 'management_platform'
    | 'management_operations'
    // 工作台项：/workbench 与其下的「病例管理」(/patient-records) 都算这一项
    | 'workbench_group'
}

type NavLink = BaseNavItem & {
  url: string
  items?: never
}

type NavCollapsible = BaseNavItem & {
  items: (BaseNavItem & { url: string })[]
  url?: never
}

type NavItem = NavCollapsible | NavLink

type NavGroup = {
  title: string
  items: NavItem[]
}

type SidebarData = {
  navGroups: NavGroup[]
}

export type { SidebarData, NavGroup, NavItem, NavCollapsible, NavLink }

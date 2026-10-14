"use client"

import { type ReactNode } from 'react'
import Link from 'next/link'
import { usePathname, useSearchParams } from 'next/navigation'
import { ChevronRight } from 'lucide-react'
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from '@/components/ui/collapsible'
import {
  SidebarGroup,
  SidebarGroupLabel,
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarMenuSub,
  SidebarMenuSubButton,
  SidebarMenuSubItem,
  useSidebar,
} from '@/components/ui/sidebar'
import { Badge } from '@/components/ui/badge'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import {
  type NavCollapsible,
  type NavItem,
  type NavLink,
  type NavGroup as NavGroupProps,
} from './types'

export function NavGroup({
  title,
  items,
  selectionStyle = 'default',
}: NavGroupProps & { selectionStyle?: 'default' | 'band' }) {
  const { state, isMobile } = useSidebar()
  const pathname = usePathname()
  const query = useSearchParams().toString()
  return (
    <SidebarGroup>
      {/* title 为空时不渲染分组标题：UI v2 用空标题的 NavGroup 渲染底部「管理中心」 */}
      {title ? <SidebarGroupLabel>{title}</SidebarGroupLabel> : null}
      <SidebarMenu className={selectionStyle === 'band' ? 'gap-1.5' : undefined}>
        {items.map((item) => {
          const key = `${item.title}-${item.url}`

          if (!item.items)
            return (
              <SidebarMenuLink
                key={key}
                item={item}
                pathname={pathname}
                query={query}
                selectionStyle={selectionStyle}
              />
            )

          if (state === 'collapsed' && !isMobile)
            return (
              <SidebarMenuCollapsedDropdown key={key} item={item} pathname={pathname} query={query} />
            )

          return <SidebarMenuCollapsible key={key} item={item} pathname={pathname} query={query} />
        })}
      </SidebarMenu>
    </SidebarGroup>
  )
}

function NavBadge({ children }: { children: ReactNode }) {
  return <Badge className='rounded-full px-1 py-0 text-xs'>{children}</Badge>
}

function SidebarMenuLink({
  item,
  pathname,
  query,
  selectionStyle,
}: {
  item: NavLink
  pathname: string
  query: string
  selectionStyle: 'default' | 'band'
}) {
  const { isMobile, state, setOpen, setOpenMobile } = useSidebar()

  function handleLinkClick() {
    if (isMobile) {
      setOpenMobile(false)
      return
    }
    if (item.collapseSidebarOnClick) {
      setOpen(false)
      return
    }
    if (state === 'collapsed') {
      setOpen(true)
    }
  }

  return (
    <SidebarMenuItem>
      <SidebarMenuButton
        asChild
        isActive={checkIsActive(pathname, query, item)}
        tooltip={item.title}
        className={selectionStyle === 'band' ? 'h-10 product-shell-nav-item' : undefined}
      >
        <Link href={item.url} onClick={handleLinkClick}>
          {item.icon && <item.icon />}
          <span>{item.title}</span>
          {item.badge && <NavBadge>{item.badge}</NavBadge>}
        </Link>
      </SidebarMenuButton>
    </SidebarMenuItem>
  )
}

function SidebarMenuCollapsible({
  item,
  pathname,
  query,
}: {
  item: NavCollapsible
  pathname: string
  query: string
}) {
  const { isMobile, setOpen, setOpenMobile } = useSidebar()

  function handleSubItemClick(subItem: { url: string; collapseSidebarOnClick?: boolean }) {
    if (isMobile) {
      setOpenMobile(false)
      return
    }
    if (subItem.collapseSidebarOnClick) {
      setOpen(false)
    }
  }

  return (
    <Collapsible
      asChild
      defaultOpen
      className='group/collapsible'
    >
      <SidebarMenuItem>
        <CollapsibleTrigger asChild>
          <SidebarMenuButton tooltip={item.title}>
            {item.icon && <item.icon />}
            <span>{item.title}</span>
            {item.badge && <NavBadge>{item.badge}</NavBadge>}
            <ChevronRight className='ms-auto transition-transform duration-200 group-data-[state=open]/collapsible:rotate-90' />
          </SidebarMenuButton>
        </CollapsibleTrigger>
        <CollapsibleContent className='CollapsibleContent'>
          <SidebarMenuSub>
            {item.items.map((subItem) => (
              <SidebarMenuSubItem key={subItem.title}>
                <SidebarMenuSubButton
                  asChild
                  isActive={checkIsActive(pathname, query, subItem)}
                >
                  <Link href={subItem.url} onClick={() => handleSubItemClick(subItem)}>
                    {subItem.icon && <subItem.icon />}
                    <span>{subItem.title}</span>
                    {subItem.badge && <NavBadge>{subItem.badge}</NavBadge>}
                  </Link>
                </SidebarMenuSubButton>
              </SidebarMenuSubItem>
            ))}
          </SidebarMenuSub>
        </CollapsibleContent>
      </SidebarMenuItem>
    </Collapsible>
  )
}

function SidebarMenuCollapsedDropdown({
  item,
  pathname,
  query,
}: {
  item: NavCollapsible
  pathname: string
  query: string
}) {
  const { setOpen } = useSidebar()
  return (
    <SidebarMenuItem>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <SidebarMenuButton
            tooltip={item.title}
            isActive={checkIsActive(pathname, query, item, true)}
          >
            {item.icon && <item.icon />}
            <span>{item.title}</span>
            {item.badge && <NavBadge>{item.badge}</NavBadge>}
            <ChevronRight className='ms-auto transition-transform duration-200 [[data-state=open]_&]:rotate-90' />
          </SidebarMenuButton>
        </DropdownMenuTrigger>
        <DropdownMenuContent side='right' align='start' sideOffset={4}>
          <DropdownMenuLabel>
            {item.title} {item.badge ? `(${item.badge})` : ''}
          </DropdownMenuLabel>
          <DropdownMenuSeparator />
          {item.items.map((sub) => (
            <DropdownMenuItem key={`${sub.title}-${sub.url}`} asChild>
              <Link
                href={sub.url}
                onClick={() => setOpen(true)}
                className={`${checkIsActive(pathname, query, sub) ? 'bg-secondary' : ''}`}
              >
                {sub.icon && <sub.icon />}
                <span className='max-w-52 text-wrap'>{sub.title}</span>
                {sub.badge && (
                  <span className='ms-auto text-xs'>{sub.badge}</span>
                )}
              </Link>
            </DropdownMenuItem>
          ))}
        </DropdownMenuContent>
      </DropdownMenu>
    </SidebarMenuItem>
  )
}

function isSkillRuntimePath(pathname: string): boolean {
  return /^\/skills\/[^/]+\/(chat|run|case|workspace)(?:\/|$)/.test(pathname)
}

function matchesRoute(pathname: string, routes: string[]): boolean {
  return routes.some((route) => pathname === route || pathname.startsWith(`${route}/`))
}

// Primary-nav ownership of every professional route. The three sets are
// disjoint on purpose: a page belongs to the 能力 workspace, the 知识 workspace
// or the management directory, never to two of them at once.
const CAPABILITY_GROUP_ROUTES = [
  '/my-skills',
  '/agents',
  '/market',
  '/skill-studio',
  '/skills',
  '/admin-market',
  '/skill-assets',
  '/skill-packages',
  '/releases',
  '/sandbox',
  '/skill-platform',
]

const KNOWLEDGE_GROUP_ROUTES = [
  '/library',
  '/kb',
  '/rule-assets',
  '/kb-submissions',
  '/document-distillation',
]

const MANAGEMENT_GROUP_ROUTES = [
  '/platform-config',
  '/users',
  '/departments',
  '/admin-settings',
  '/external-apis',
  '/external-tenants',
  '/nanobot-config',
  '/audits',
  '/sandbox-settings',
]

export function checkIsActive(pathname: string, query: string, item: NavItem, mainNav = false) {
  const cleanPath = pathname.split('?')[0] || '/'
  const params = new URLSearchParams(query)
  const presentation = params.get('presentation')

  switch (item.activeMatch) {
    case 'chat_new':
      // 「新建会话」只在 /chat 本页高亮：进入某个会话（/chat/{id}）后不能再保持选中，
      // 否则左侧会同时"新建会话 + 该会话"两条都高亮。
      return cleanPath === '/chat'
    case 'capability_group':
      return matchesRoute(cleanPath, CAPABILITY_GROUP_ROUTES)
    case 'knowledge_group':
      return matchesRoute(cleanPath, KNOWLEDGE_GROUP_ROUTES)
    case 'capability_root':
      return cleanPath === '/my-skills' && presentation !== 'agent' && presentation !== 'skill'
    case 'capability_agent':
      return (cleanPath === '/my-skills' && presentation === 'agent')
        || cleanPath === '/agents'
        || cleanPath.startsWith('/agents/')
    case 'capability_skill':
      return cleanPath === '/my-skills' && presentation === 'skill'
    case 'capability_market':
      return cleanPath === '/market' || cleanPath.startsWith('/market/')
    case 'capability_create':
      return cleanPath === '/skill-studio' || cleanPath.startsWith('/skill-studio/')
    case 'workbench_group':
      // 用户口径（2026-10-02）：侧栏第一项是「工作台」（/workbench），
      // 病例入口在工作台页里点进去（/patient-records）—— 两者都算「工作台」这一项高亮。
      return cleanPath === '/workbench' || cleanPath === '/patient-records' || cleanPath.startsWith('/patient-records/')
    case 'management_group':
      return matchesRoute(cleanPath, MANAGEMENT_GROUP_ROUTES)
    case 'management_home':
      return cleanPath === '/platform-config'
    case 'management_people':
      return ['/users', '/departments'].some((route) => cleanPath === route || cleanPath.startsWith(`${route}/`))
    case 'management_capabilities':
      return ['/skills', '/skill-platform', '/releases', '/sandbox'].some((route) => cleanPath === route || cleanPath.startsWith(`${route}/`))
        && !isSkillRuntimePath(cleanPath)
    case 'management_knowledge':
      return ['/kb', '/rule-assets', '/kb-submissions', '/document-distillation'].some((route) => cleanPath === route || cleanPath.startsWith(`${route}/`))
    case 'management_platform':
      return ['/admin-settings', '/branding', '/external-apis', '/external-tenants', '/nanobot'].some((route) => cleanPath === route || cleanPath.startsWith(`${route}/`))
    case 'management_operations':
      return ['/audits', '/offline-delivery', '/api-readiness', '/runtime-diagnostics'].some((route) => cleanPath === route || cleanPath.startsWith(`${route}/`))
  }

  if (!item.items && item.url) {
    const parsed = new URL(item.url, 'http://local')
    if (cleanPath === parsed.pathname) {
      return [...parsed.searchParams].every(([key, value]) => params.get(key) === value)
    }
    if (cleanPath.startsWith(`${parsed.pathname}/`)) return true
  }

  if (item.items?.some((child) => checkIsActive(cleanPath, query, child))) return true
  if (mainNav && 'url' in item && item.url) {
    const itemPath = new URL(item.url, 'http://local').pathname
    return cleanPath.split('/')[1] === itemPath.split('/')[1]
  }
  return false
}

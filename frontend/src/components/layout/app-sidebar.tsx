"use client"

import Link from 'next/link'
import { useEffect, useState } from 'react'
import { LogOut, PanelLeftClose, PanelLeftOpen, Plus, Settings, User, Wrench } from 'lucide-react'
import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarHeader,
  SidebarRail,
  useSidebar,
} from '@/components/ui/sidebar'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { NavGroup } from './nav-group'
import { buildSidebarData } from './sidebar-data'
import { getFeatureFlagsResult } from '@/lib/api'
import { useAuth } from '@/lib/auth-context'
import { useBranding } from '@/lib/branding-context'
import type { SidebarData } from './types'
import { Button } from '@/components/ui/button'
import { ChatSessionSidebarNav } from '@/components/chat/ChatSessionSidebarNav'

const ROLE_LABELS: Record<string, string> = {
  admin: '管理员',
  member: '成员',
  viewer: '只读用户',
}

export function isSchedulerNavigationEnabled(result: {
  statusUnknown: boolean
  flags: { scheduler: boolean }
}): boolean {
  return !result.statusUnknown && result.flags.scheduler
}

export function isEmbeddedTaskListVisible(input: {
  productShellEnabled: boolean
  chatEnabled: boolean
  isMobile: boolean
  sidebarState: 'expanded' | 'collapsed'
}): boolean {
  return input.productShellEnabled
    && input.chatEnabled
    && (input.isMobile || input.sidebarState === 'expanded')
}

export function AppSidebar({
  collapsible = 'icon',
}: {
  /**
   * How the sidebar collapses. `icon` — a permanent 48px rail — is what every
   * standard route has always used and stays the default. The full-width
   * workspace routes pass `offcanvas` so the collapsed state occupies no width
   * at all and the same navigation is pulled out as a drawer instead.
   */
  collapsible?: 'offcanvas' | 'icon' | 'none'
} = {}) {
  const { user, logout } = useAuth()
  const { branding } = useBranding()
  const { isMobile, setOpen, setOpenMobile, state } = useSidebar()
  const role = user?.role || 'member'

  const [data, setData] = useState<SidebarData>(() =>
    buildSidebarData({ chatEnabled: false, studioEnabled: false, role, isClinicalReviewer: user?.is_clinical_reviewer, accessProfile: user?.access_profile })
  )
  const [featureStatusUnknown, setFeatureStatusUnknown] = useState(false)
  const [productShellEnabled, setProductShellEnabled] = useState(false)
  const [chatEnabled, setChatEnabled] = useState(false)

  useEffect(() => {
    getFeatureFlagsResult()
      .then((result) => {
        const flags = result.flags
        setFeatureStatusUnknown(result.statusUnknown)
        setProductShellEnabled(flags.product_shell_v1)
        setChatEnabled(flags.chat)
        setData(
          buildSidebarData({
            chatEnabled: flags.chat,
            studioEnabled: flags.skill_studio,
            marketEnabled: flags.skill_market,
            schedulerEnabled: isSchedulerNavigationEnabled(result),
            productRegistryEnabled: flags.product_registry_v1,
            productShellEnabled: flags.product_shell_v1,
            agentCatalogEnabled: flags.agent_catalog_v1,
            accessProfile: user?.access_profile,
            role,
            isClinicalReviewer: user?.is_clinical_reviewer,
          })
        )
      })
      .catch(() => {
        setFeatureStatusUnknown(true)
        setProductShellEnabled(false)
        setChatEnabled(false)
        setData(buildSidebarData({ chatEnabled: false, studioEnabled: false, role, isClinicalReviewer: user?.is_clinical_reviewer, accessProfile: user?.access_profile }))
      })
  }, [role, user?.access_profile, user?.is_clinical_reviewer])

  function handleSidebarModeToggle() {
    if (isMobile) {
      setOpenMobile(false)
      return
    }
    setOpen(state !== 'expanded')
  }

  const showEmbeddedTasks = isEmbeddedTaskListVisible({
    productShellEnabled,
    chatEnabled,
    isMobile,
    sidebarState: state,
  })
  const brandHref = productShellEnabled && chatEnabled ? '/chat' : '/'

  return (
    <Sidebar collapsible={collapsible}>
      <SidebarHeader>
        <div className='flex items-center gap-2 px-2 py-1.5'>
          <Link href={brandHref} className="flex min-w-0 items-center gap-2" onClick={() => setOpenMobile(false)}>
            <div className='flex size-7 items-center justify-center rounded-sm border border-[rgba(224,169,72,0.34)] bg-[rgba(224,169,72,0.14)] text-[11px] font-semibold text-[#E9B667] shadow-sm'>
              M
            </div>
            <span className='truncate text-nav font-semibold text-sidebar-accent-foreground group-data-[collapsible=icon]:hidden'>
              {branding.app_name}
            </span>
          </Link>
          <Button
            type='button'
            variant='ghost'
            size='icon'
            className='ml-auto size-7 text-sidebar-foreground hover:bg-sidebar-accent hover:text-sidebar-accent-foreground group-data-[collapsible=icon]:hidden'
            onClick={handleSidebarModeToggle}
            title='精简侧边栏'
            aria-label='精简侧边栏'
          >
            <PanelLeftClose className='size-4' />
          </Button>
        </div>
        <div className='hidden justify-center px-2 pb-1 group-data-[collapsible=icon]:flex'>
          <Button
            type='button'
            variant='ghost'
            size='icon'
            className='size-7 text-sidebar-foreground hover:bg-sidebar-accent hover:text-sidebar-accent-foreground'
            onClick={handleSidebarModeToggle}
            title='展开侧边栏'
            aria-label='展开侧边栏'
          >
            <PanelLeftOpen className='size-4' />
          </Button>
        </div>
        {productShellEnabled && chatEnabled ? (
          <Button
            asChild
            className='h-9 w-full justify-start rounded-lg px-2.5 shadow-none group-data-[collapsible=icon]:size-8 group-data-[collapsible=icon]:justify-center group-data-[collapsible=icon]:px-0'
          >
            <Link href='/chat' onClick={() => setOpenMobile(false)} title='新建任务'>
              <Plus className='size-4 shrink-0' />
              <span className='group-data-[collapsible=icon]:hidden'>新建任务</span>
            </Link>
          </Button>
        ) : null}
      </SidebarHeader>
      <SidebarContent>
        {featureStatusUnknown ? (
          <div className="mx-2 mb-2 rounded-md border border-warning-border bg-warning-bg px-2.5 py-2 text-[11px] leading-4 text-warning-fg group-data-[collapsible=icon]:hidden">
            部分功能开关状态暂时无法确认，当前使用安全默认设置。
          </div>
        ) : null}
        {data.navGroups.map((props) => (
          <NavGroup
            key={props.title}
            {...props}
            selectionStyle={productShellEnabled ? 'band' : 'default'}
          />
        ))}
        {showEmbeddedTasks ? (
          <div className='min-h-[220px] flex-1 border-t border-sidebar-border'>
            <ChatSessionSidebarNav
              embedded
              featureEnabled
              showOnlyPersistedTasks
            />
          </div>
        ) : null}
      </SidebarContent>
      <SidebarFooter className="border-t border-sidebar-border p-2">
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <button
              type="button"
              className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left hover:bg-sidebar-accent transition-colors outline-none"
            >
              <div className="flex size-7 shrink-0 items-center justify-center rounded-full border border-sidebar-border bg-[rgba(148,178,214,0.14)] text-sidebar-foreground">
                <User className="size-4" />
              </div>
              <span className="text-caption text-sidebar-foreground truncate group-data-[collapsible=icon]:hidden">
                {user?.display_name || user?.username || '未登录'}
              </span>
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="start" side="top" className="w-56">
            <div className="px-2 py-1.5 text-sm">
              <div className="font-medium">{user?.display_name || user?.username}</div>
              <div className="text-xs text-muted-foreground">{user?.username} · {ROLE_LABELS[user?.role || ''] || user?.role}</div>
            </div>
            <DropdownMenuSeparator />
            <DropdownMenuItem asChild>
              <a href="/settings" className="cursor-pointer">
                <Settings className="mr-2 h-4 w-4" />
                个人设置
              </a>
            </DropdownMenuItem>
            {role === 'admin' && (
              <DropdownMenuItem asChild>
                <a href="/platform-config" className="cursor-pointer">
                  <Wrench className="mr-2 h-4 w-4" />
                  管理中心
                </a>
              </DropdownMenuItem>
            )}
            <DropdownMenuSeparator />
            <DropdownMenuItem
              onClick={() => logout()}
              className="cursor-pointer text-red-600 focus:text-red-600 focus:bg-red-50"
            >
              <LogOut className="mr-2 h-4 w-4" />
              退出登录
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </SidebarFooter>
      <SidebarRail />
    </Sidebar>
  )
}

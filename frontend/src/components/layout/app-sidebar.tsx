"use client"

import { useEffect, useState } from 'react'
import { LogOut, Settings, User, ChevronsUpDown, Wrench } from 'lucide-react'
import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarHeader,
  SidebarRail,
} from '@/components/ui/sidebar'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { Badge } from '@/components/ui/badge'
import { NavGroup } from './nav-group'
import { buildSidebarData } from './sidebar-data'
import { getFeatureFlags } from '@/lib/api'
import { useAuth } from '@/lib/auth-context'
import type { SidebarData } from './types'

const ROLE_LABELS: Record<string, string> = {
  admin: '管理员',
  member: '成员',
  viewer: '只读',
}

export function AppSidebar() {
  const { user, logout } = useAuth()
  const role = user?.role || 'member'

  const [data, setData] = useState<SidebarData>(() =>
    buildSidebarData({ chatEnabled: false, studioEnabled: false, role })
  )

  useEffect(() => {
    getFeatureFlags()
      .then((flags) => {
        setData(
          buildSidebarData({
            chatEnabled: flags.chat,
            studioEnabled: flags.skill_studio,
            schedulerEnabled: flags.scheduler,
            role,
          })
        )
      })
      .catch(() => {
        setData(buildSidebarData({ chatEnabled: false, studioEnabled: false, role }))
      })
  }, [role])

  return (
    <Sidebar collapsible='icon'>
      <SidebarHeader>
        <div className='flex items-center gap-3 px-2 py-1.5'>
          <div className='flex h-8 w-8 items-center justify-center rounded-[6px] bg-primary text-sm font-bold text-primary-foreground'>
            M
          </div>
          <span className='truncate text-sm font-semibold tracking-tight group-data-[collapsible=icon]:hidden'>
            MedAI OS
          </span>
        </div>
      </SidebarHeader>
      <SidebarContent>
        {data.navGroups.map((props) => (
          <NavGroup key={props.title} {...props} />
        ))}
      </SidebarContent>
      <SidebarFooter className="border-t border-sidebar-border p-2">
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <button
              type="button"
              className="flex w-full items-center gap-3 rounded-md px-2 py-2 text-left hover:bg-sidebar-accent transition-colors outline-none"
            >
              <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-zinc-200 dark:bg-zinc-700 text-sm font-medium">
                <User className="h-4 w-4" />
              </div>
              <div className="flex flex-1 flex-col text-sm leading-tight min-w-0 group-data-[collapsible=icon]:hidden">
                <span className="truncate font-medium">
                  {user?.display_name || user?.username || '未登录'}
                </span>
                <span className="truncate text-xs text-muted-foreground">
                  {ROLE_LABELS[user?.role || ''] || user?.role || ''}
                </span>
              </div>
              <ChevronsUpDown className="h-4 w-4 shrink-0 opacity-50 group-data-[collapsible=icon]:hidden" />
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
                  平台配置
                </a>
              </DropdownMenuItem>
            )}
            <DropdownMenuSeparator />
            <DropdownMenuItem
              onClick={() => logout()}
              className="cursor-pointer text-red-600 focus:text-red-600 focus:bg-red-50 dark:focus:bg-red-950"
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

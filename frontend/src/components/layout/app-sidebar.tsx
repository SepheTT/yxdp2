"use client"

import { useEffect, useState } from 'react'
import { LogOut, Settings, User, Wrench } from 'lucide-react'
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
        <div className='flex items-center gap-2 px-2 py-1.5'>
          <div className='flex size-7 items-center justify-center rounded-sm bg-primary text-white text-badge font-bold'>
            M
          </div>
          <span className='text-nav text-foreground group-data-[collapsible=icon]:hidden'>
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
              className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left hover:bg-[rgba(0,0,0,0.04)] transition-colors outline-none"
            >
              <div className="flex size-7 shrink-0 items-center justify-center rounded-full bg-zinc-200 dark:bg-zinc-700">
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

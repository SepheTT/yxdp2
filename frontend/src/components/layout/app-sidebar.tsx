"use client"

import { useEffect, useState } from 'react'
import {
  Sidebar,
  SidebarContent,
  SidebarHeader,
  SidebarRail,
} from '@/components/ui/sidebar'
import { NavGroup } from './nav-group'
import { buildSidebarData } from './sidebar-data'
import { getFeatureFlags } from '@/lib/api'
import type { SidebarData } from './types'

export function AppSidebar() {
  const [data, setData] = useState<SidebarData>(() =>
    buildSidebarData({ chatEnabled: false, studioEnabled: false })
  )

  useEffect(() => {
    getFeatureFlags()
      .then((flags) => {
        setData(
          buildSidebarData({
            chatEnabled: flags.chat,
            studioEnabled: flags.skill_studio,
          })
        )
      })
      .catch(() => {
        // Keep defaults (no chat, no studio)
      })
  }, [])

  return (
    <Sidebar collapsible='icon'>
      <SidebarHeader>
        <div className='flex items-center gap-3 px-2 py-1.5'>
          <div className='flex h-8 w-8 items-center justify-center rounded-lg bg-gradient-to-br from-primary to-slate-600 text-sm font-bold text-white'>
            智
          </div>
          <span className='truncate text-sm font-semibold group-data-[collapsible=icon]:hidden'>
            智能体开发应用平台
          </span>
        </div>
      </SidebarHeader>
      <SidebarContent>
        {data.navGroups.map((props) => (
          <NavGroup key={props.title} {...props} />
        ))}
      </SidebarContent>
      <SidebarRail />
    </Sidebar>
  )
}

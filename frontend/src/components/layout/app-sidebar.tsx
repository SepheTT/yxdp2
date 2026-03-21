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
import { useAuth } from '@/lib/auth-context'
import type { SidebarData } from './types'

export function AppSidebar() {
  const { user } = useAuth()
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
        // Keep defaults
        setData(buildSidebarData({ chatEnabled: false, studioEnabled: false, role }))
      })
  }, [role])

  return (
    <Sidebar collapsible='icon'>
      <SidebarHeader>
        <div className='flex items-center gap-3 px-2 py-1.5'>
          <div className='flex h-8 w-8 items-center justify-center rounded-lg bg-gradient-to-br from-teal-600 to-teal-800 text-sm font-bold text-white'>
            M
          </div>
          <span className='truncate text-sm font-semibold group-data-[collapsible=icon]:hidden'>
            MedAI OS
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

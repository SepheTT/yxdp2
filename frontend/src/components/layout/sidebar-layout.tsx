"use client"

import { useEffect, useState } from 'react'
import { SidebarInset, SidebarProvider } from '@/components/ui/sidebar'
import { AppSidebar } from './app-sidebar'
import { MobilePrimaryNav } from './mobile-primary-nav'
import { getFeatureFlagsResult } from '@/lib/api'
import { useAuth } from '@/lib/auth-context'
import { cn } from '@/lib/utils'

export type SidebarShellVariant = 'standard' | 'workspace' | 'workspace_rail'

export function SidebarLayout({ children }: {
  children: React.ReactNode
  // Root layout callers can keep passing route metadata until the shell is consolidated.
  variant?: SidebarShellVariant
  routeKey?: string
}) {
  const { user } = useAuth()
  const [productShellEnabled, setProductShellEnabled] = useState(false)
  const [chatEnabled, setChatEnabled] = useState(false)
  useEffect(() => {
    let active = true
    void getFeatureFlagsResult().then((result) => {
      if (active) {
        setProductShellEnabled(result.flags.product_shell_v1)
        setChatEnabled(result.flags.chat)
      }
    })
    return () => { active = false }
  }, [])

  const mobileNavEnabled = Boolean(
    productShellEnabled
    && user?.access_profile !== 'chat_first'
    && user?.role !== 'admin'
  )
  return (
    <SidebarProvider>
      <AppSidebar />
      <SidebarInset className={cn(mobileNavEnabled && 'pb-[calc(64px+env(safe-area-inset-bottom))] md:pb-0')}>
        {children}
      </SidebarInset>
      <MobilePrimaryNav enabled={mobileNavEnabled} chatEnabled={chatEnabled} />
    </SidebarProvider>
  )
}

"use client"

import { useEffect, useState } from 'react'
import { SidebarInset, SidebarProvider } from '@/components/ui/sidebar'
import { AppSidebar } from './app-sidebar'
import { MobilePrimaryNav } from './mobile-primary-nav'
import { getFeatureFlagsResult } from '@/lib/api'
import { useAuth } from '@/lib/auth-context'
import { cn } from '@/lib/utils'

/**
 * Client Component wrapper that provides the sidebar context.
 * Needed because SidebarProvider uses React hooks, but layout.tsx is a Server Component.
 */
export function SidebarLayout({ children }: { children: React.ReactNode }) {
  const { user } = useAuth()
  const [productShellEnabled, setProductShellEnabled] = useState(false)
  const [agentCatalogEnabled, setAgentCatalogEnabled] = useState(false)

  useEffect(() => {
    let active = true
    void getFeatureFlagsResult().then((result) => {
      if (active) {
        setProductShellEnabled(result.flags.product_shell_v1)
        setAgentCatalogEnabled(result.flags.agent_catalog_v1)
      }
    })
    return () => { active = false }
  }, [])

  const mobileNavEnabled = Boolean(
    productShellEnabled
    && user?.access_profile !== 'chat_first'
    && user?.role !== 'admin'
  )
  const agentHref = agentCatalogEnabled
    ? "/agents"
    : user?.role === "member"
      ? "/my-skills"
      : null

  return (
    <SidebarProvider>
      <AppSidebar />
      <SidebarInset className={cn(mobileNavEnabled && 'pb-[calc(64px+env(safe-area-inset-bottom))] md:pb-0')}>
        {children}
      </SidebarInset>
      <MobilePrimaryNav enabled={mobileNavEnabled} agentHref={agentHref} />
    </SidebarProvider>
  )
}

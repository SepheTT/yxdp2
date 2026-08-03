"use client"

import { useEffect, useState } from 'react'
import { SidebarInset, SidebarProvider } from '@/components/ui/sidebar'
import { AppSidebar } from './app-sidebar'
import { MobilePrimaryNav } from './mobile-primary-nav'
import { getFeatureFlagsResult } from '@/lib/api'
import { useAuth } from '@/lib/auth-context'
import { cn } from '@/lib/utils'

export type SidebarShellVariant = 'standard' | 'workspace' | 'workspace_rail'

/**
 * Client Component wrapper that provides the sidebar context.
 * Needed because SidebarProvider uses React hooks, but layout.tsx is a Server Component.
 *
 * `workspace` is the full-width drawer used by 文档知识任务. `workspace_rail` keeps
 * the same collapsed-by-default, cookie-isolated behaviour, but leaves the
 * compact icon rail visible for 资料库. Neither variant removes navigation — the
 * header's SidebarTrigger still opens the identical AppSidebar.
 */
export function SidebarLayout({
  children,
  variant = 'standard',
  /** Route identity. Re-entering a workspace route re-collapses the drawer. */
  routeKey,
}: {
  children: React.ReactNode
  variant?: SidebarShellVariant
  routeKey?: string
}) {
  const { user } = useAuth()
  const [productShellEnabled, setProductShellEnabled] = useState(false)
  const [chatEnabled, setChatEnabled] = useState(false)
  // Workspace routes own their open state instead of reading the cookie.
  // `defaultOpen` alone is not enough: the existing `sidebar_state=true` cookie
  // would override it, and the page would load with the dark rail expanded.
  const [workspaceOpen, setWorkspaceOpen] = useState(false)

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

  // Every entry into a workspace route starts collapsed, including a move from
  // 资料库 to 文档知识任务 while its compact rail happened to be expanded.
  useEffect(() => {
    if (variant !== 'standard') setWorkspaceOpen(false)
  }, [variant, routeKey])

  const mobileNavEnabled = Boolean(
    productShellEnabled
    && user?.access_profile !== 'chat_first'
    && user?.role !== 'admin'
  )
  const isWorkspace = variant !== 'standard'
  const workspaceCollapsible = variant === 'workspace_rail' ? 'icon' as const : 'offcanvas' as const
  return (
    <SidebarProvider
      {...(isWorkspace
        ? { open: workspaceOpen, onOpenChange: setWorkspaceOpen, defaultOpen: false, persistState: false }
        : {})}
    >
      <AppSidebar {...(isWorkspace ? { collapsible: workspaceCollapsible } : {})} />
      <SidebarInset className={cn(mobileNavEnabled && 'pb-[calc(64px+env(safe-area-inset-bottom))] md:pb-0')}>
        {children}
      </SidebarInset>
      <MobilePrimaryNav enabled={mobileNavEnabled} chatEnabled={chatEnabled} />
    </SidebarProvider>
  )
}

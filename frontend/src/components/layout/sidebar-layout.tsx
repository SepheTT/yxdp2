"use client"

import { SidebarInset, SidebarProvider } from '@/components/ui/sidebar'
import { AppSidebar } from './app-sidebar'

/**
 * Client Component wrapper that provides the sidebar context.
 * Needed because SidebarProvider uses React hooks, but layout.tsx is a Server Component.
 */
export function SidebarLayout({ children }: { children: React.ReactNode }) {
  return (
    <SidebarProvider>
      <AppSidebar />
      <SidebarInset>{children}</SidebarInset>
    </SidebarProvider>
  )
}

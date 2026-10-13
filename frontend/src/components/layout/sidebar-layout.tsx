"use client"

import { useEffect, useState } from 'react'
import { usePathname } from 'next/navigation'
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

  // 只有 offcanvas 抽屉（文档知识任务）保持"每次进入都收起"。
  // 2026-09-28 用户口径："知识库的侧边栏，不要一进去就自动收起" ——
  // 资料库（workspace_rail）原来和它共用这套策略（defaultOpen:false + 进入即 setWorkspaceOpen(false)），
  // 所以一进 /library 就被收成 66px 窄栏。现在两者拆开：抽屉策略不变，资料库改成**默认展开**
  // （仍不读不写全局 sidebar_state，见下面 persistState:false —— cookie 隔离那条约束不动）。
  useEffect(() => {
    if (variant === 'workspace') setWorkspaceOpen(false)
  }, [variant, routeKey])

  const mobileNavEnabled = Boolean(
    productShellEnabled
    && user?.access_profile !== 'chat_first'
    && user?.role !== 'admin'
  )
  const isWorkspace = variant !== 'standard'
  const workspaceCollapsible = variant === 'workspace_rail' ? 'icon' as const : 'offcanvas' as const
  // 画布光晕（侧栏背后那层彩色光）**只给新建会话页**（/chat）。用户口径：
  // "侧边栏的彩色光晕只有在新建会话的时候才有，其他时候通通不要有" ——
  // 所以 /chat/{id} 不渲染光晕层，侧栏就是干净的玻璃白，没有彩色。
  // 会话页内容区的实色白见 chat-hero.css 的 .ch-session-canvas。
  const pathnameForGlow = usePathname() || ''
  const isNewChatPage = pathnameForGlow === '/chat'
  const isSessionPage = pathnameForGlow.startsWith('/chat/')
  const showCanvasGlow = isNewChatPage
  return (
    <SidebarProvider
      {...(variant === 'workspace'
        ? { open: workspaceOpen, onOpenChange: setWorkspaceOpen, defaultOpen: false, persistState: false }
        // 资料库（workspace_rail）：默认展开、且不读不写全局 sidebar_state。
        // 用户口径（2026-09-28）："知识库的侧边栏，不要一进去就自动收起"。
        // 这里刻意不读 cookie：读了就会被别的页面留下的 collapsed 状态带成窄栏，
        // 又变成"一进去就收起"。手动收起仍然有效，只是不跨页记住（进资料库总是展开）。
        : variant === 'workspace_rail'
        ? { defaultOpen: true, persistState: false }
        // UI v2：标准路由也改成"默认收起成 66px 窄栏"，与 /portal 设计稿一致——
        // 预览页桌面首次打开就是窄栏（useState(true)），应用原来是展开的。
        // cookie 仍然照读照写（用户手动展开的选择会被记住、跨页生效），
        // 变的只是"还没做过选择"时的初值。
        // 要连记忆也不要（每次都从窄栏开始，和预览页一样无状态），
        // 把这里也加上 persistState: false 即可。
        // 2026-09-25 修正：只有"新建会话页"（/chat）用窄栏初值；其它标准路由（含 /chat/{id}）
        // 默认展开。用户口径："侧边栏只有在新建会话的时候才触发收起；我从任务列表进去（历史
        // 会话）不应该收。" 之前这里对所有标准路由都用 defaultOpen:false，没做过手动选择的
        // 机器从任何页面进来都是窄栏，看起来就像"点历史会话把侧栏收进去了"。
        // cookie 仍然优先：用户手动收起/展开过的选择照旧跨页生效。
        : { defaultOpen: !isNewChatPage })}
    >
      {showCanvasGlow ? <div aria-hidden='true' className='chat-canvas-glow chat-canvas-fabric' /> : null}
      <AppSidebar {...(isWorkspace ? { collapsible: workspaceCollapsible } : {})} />
      <SidebarInset
        className={cn(
          // 新建会话页：内容区必须透明，否则 SidebarInset 自带的 bg-background
          // 会把画布光晕整片盖掉（覆盖规则见 chat-hero.css 的 .ch-canvas-page）
          isNewChatPage && 'ch-canvas-page',
          // 会话页：给一层实色白，把光晕挡在会话区之外（见 chat-hero.css 的 .ch-session-canvas）
          isSessionPage && 'ch-session-canvas',
          mobileNavEnabled && 'pb-[calc(64px+env(safe-area-inset-bottom))] md:pb-0'
        )}
      >
        {children}
      </SidebarInset>
      <MobilePrimaryNav enabled={mobileNavEnabled} chatEnabled={chatEnabled} />
    </SidebarProvider>
  )
}

"use client"

/**
 * UI v2 · 产品侧栏内容（ProductSidebarBody）
 *
 * 为什么单独写一份、不用 shadcn 的 SidebarHeader/Content/Footer + NavGroup：
 *   设计稿（/portal）是"面板一支 padding + 项一支 padding"的扁平结构，而 shadcn 是
 *   "容器 padding + 分组 padding + 项 padding"三层叠加，靠工具类顶不干净
 *   （品牌行/导航项会各偏 3~8px）。这里按设计稿结构直接渲染，数值全部落在
 *   src/app/product-sidebar.css（.ps-*），改尺寸只改那一个文件。
 *
 * 保留的仍然是 shadcn 的能力：外层 <Sidebar>（SidebarProvider 提供的 state/cookie/
 * 移动端抽屉、data-state/data-collapsible 钩子）与 <SidebarInset> 都不动；
 * 旧工作台壳（product_shell_v1 关闭）继续走 NavGroup，避免动到未迁移的导航形态。
 */

import Link from 'next/link'
import { usePathname, useRouter, useSearchParams } from 'next/navigation'
import { useCallback, useEffect, useRef, useState } from 'react'
import { ChevronRight, Loader2, LogOut, PanelLeftClose, PanelLeftOpen, Pencil, Settings, Trash2, User } from 'lucide-react'

import {
  CHAT_SESSION_LIST_INVALIDATED_EVENT,
  CHAT_SESSION_UPDATED_EVENT,
  dispatchChatSessionUpdated,
} from '@/components/chat/chat-session-events'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { useSidebar } from '@/components/ui/sidebar'
import {
  deleteChatSession,
  getChatLifecycleOperation,
  listChatSessions,
  updateChatSession,
  type ChatSession,
} from '@/lib/api'
import { useAuth } from '@/lib/auth-context'
import { useBranding } from '@/lib/branding-context'
import { DEFAULT_PRODUCT_LOGO_SRC } from '@/lib/product-logo'
import { toast } from 'sonner'
import { NavGroup, checkIsActive } from './nav-group'
import { MANAGEMENT_CENTER_ITEM } from './sidebar-data'
import type { NavLink, SidebarData } from './types'

const ROLE_LABELS: Record<string, string> = {
  admin: '管理员',
  member: '成员',
  viewer: '只读用户',
}

/** 会话记录一次拉多少条（与设计稿一致，不做分页） */
const RECENT_SESSION_LIMIT = 12

export function ProductSidebarBody({
  data,
  productShellEnabled,
  showFlagNotice,
  showHistory,
  brandHref,
  onToggle,
}: {
  data: SidebarData
  productShellEnabled: boolean
  showFlagNotice: boolean
  showHistory: boolean
  brandHref: string
  onToggle: () => void
}) {
  const { state, isMobile, setOpenMobile } = useSidebar()
  const { user, logout } = useAuth()
  const { branding } = useBranding()
  const pathname = usePathname() || '/'
  const query = useSearchParams().toString()
  const router = useRouter()

  const role = user?.role || 'member'
  const collapsed = state === 'collapsed' && !isMobile
  const {
    sessions,
    setSessions,
    reload: reloadSessions,
    loadMore: loadMoreSessions,
    hasMore: hasMoreSessions,
    loadingMore: loadingMoreSessions,
  } = useRecentSessions(showHistory)
  const activeSessionId = /^\/chat\/([^/]+)/.exec(pathname)?.[1] ?? null

  // 会话记录列表滚到底自动翻页：哨兵进入视口即 loadMore（见下面 .ps-history-more）
  const historyListRef = useRef<HTMLDivElement | null>(null)
  const historySentinelRef = useRef<HTMLDivElement | null>(null)
  const loadMoreSessionsRef = useRef(loadMoreSessions)
  loadMoreSessionsRef.current = loadMoreSessions
  useEffect(() => {
    const sentinel = historySentinelRef.current
    if (!sentinel || !hasMoreSessions) return undefined
    if (typeof IntersectionObserver === 'undefined') return undefined
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) void loadMoreSessionsRef.current()
      },
      { root: historyListRef.current, rootMargin: '160px 0px' },
    )
    observer.observe(sentinel)
    return () => observer.disconnect()
  }, [hasMoreSessions, sessions?.length])

  // 会话记录行上的改名/删除（与 /chat 那一列同一套语义：同一个接口 + 同一个异步生命周期确认）
  const [editingSessionId, setEditingSessionId] = useState<string | null>(null)
  const [editingTitle, setEditingTitle] = useState('')
  const [savingRenameId, setSavingRenameId] = useState<string | null>(null)

  // 换页就退出编辑态，避免编辑框挂在别的会话上
  useEffect(() => {
    setEditingSessionId(null)
    setEditingTitle('')
  }, [pathname])

  const startRename = useCallback((session: ChatSession) => {
    setEditingSessionId(session.session_id)
    setEditingTitle(session.title || '')
  }, [])

  const cancelRename = useCallback(() => {
    setEditingSessionId(null)
    setEditingTitle('')
  }, [])

  const saveRename = useCallback(
    async (session: ChatSession) => {
      const nextTitle = editingTitle.trim()
      if (!nextTitle) {
        toast.error('会话标题不能为空')
        return
      }
      if (nextTitle === (session.title || '').trim()) {
        setEditingSessionId(null)
        setEditingTitle('')
        return
      }
      try {
        setSavingRenameId(session.session_id)
        const updated = await updateChatSession(session.session_id, { title: nextTitle })
        setSessions((current) =>
          (current ?? []).map((item) =>
            item.session_id === session.session_id ? { ...item, ...updated } : item
          )
        )
        // 广播给 /chat 那一列（它监听这个事件）
        dispatchChatSessionUpdated(updated)
        setEditingSessionId(null)
        setEditingTitle('')
      } catch (error) {
        toast.error(error instanceof Error ? error.message : '会话重命名失败')
      } finally {
        setSavingRenameId(null)
      }
    },
    [editingTitle, setSessions]
  )

  const deleteSession = useCallback(
    async (session: ChatSession) => {
      if (!window.confirm('确定要删除这个会话吗？')) return
      try {
        const operation = await deleteChatSession(session.session_id)
        setSessions((current) =>
          (current ?? []).filter((item) => item.session_id !== session.session_id)
        )
        if (operation) {
          // 删除是异步生命周期操作：后台确认结果，失败就把列表拉回来并提示
          void (async () => {
            for (let attempt = 0; attempt < 120; attempt += 1) {
              const current = await getChatLifecycleOperation(
                session.session_id,
                operation.operation_id
              )
              if (current.state === 'succeeded') return
              if (current.state === 'lifecycle_failed') {
                await reloadSessions()
                toast.error(current.error_code || '删除会话失败')
                return
              }
              await new Promise((resolve) => window.setTimeout(resolve, 500))
            }
            await reloadSessions()
          })()
        }
        // 删的正是当前正打开的那个会话，就得离开它
        if (pathname.includes(session.session_id)) {
          router.push('/chat')
        }
      } catch (error) {
        toast.error(error instanceof Error ? error.message : '删除会话失败')
      }
    },
    [pathname, reloadSessions, router, setSessions]
  )

  const userName = user?.display_name || user?.username || '未登录'
  // 第二行：部门优先，没有就退回角色名（与 /portal 预览页同一套规则）
  const userMetaLine = user?.department || ROLE_LABELS[role] || role
  // 产品 logo：后台配了自定义 logo 就用它，否则用内置默认图（默认图带投影）
  const customLogo = branding.product_logo_mode === 'custom' ? branding.product_logo_url : null
  const managementActive = productShellEnabled && role === 'admin'
    && checkIsActive(pathname, query, MANAGEMENT_CENTER_ITEM)

  return (
    <div className='ps-sidebar' data-collapsed={collapsed ? 'true' : 'false'}>
      {/* 品牌行：只有产品标识 + 收起/展开按钮（按设计稿不显示应用名） */}
      <div className='ps-brand'>
        <Link
          href={brandHref}
          className='ps-brand-logo'
          onClick={() => setOpenMobile(false)}
          aria-label={branding.app_name}
          title={branding.app_name}
        >
          {customLogo ? (
            <img src={customLogo} alt='' className='ps-brand-logo-img' />
          ) : (
            <img
              src={DEFAULT_PRODUCT_LOGO_SRC}
              alt=''
              className='ps-brand-logo-img ps-logo-art'
            />
          )}
        </Link>
        <button
          type='button'
          className='ps-brand-toggle'
          onClick={onToggle}
          aria-label={isMobile ? '关闭菜单' : collapsed ? '展开侧边栏' : '收起侧边栏'}
          aria-expanded={isMobile ? undefined : !collapsed}
          title={isMobile ? '关闭菜单' : collapsed ? '展开侧边栏' : '收起侧边栏'}
        >
          {collapsed ? <PanelLeftOpen aria-hidden='true' /> : <PanelLeftClose aria-hidden='true' />}
        </button>
      </div>

      {/* 功能开关接口失败时的唯一提示；设计稿没有这条（设计稿没有失败路径），
          只在真出问题时出现，收起成窄栏时不显示。 */}
      {showFlagNotice && !collapsed ? (
        <div className='mb-2 rounded-md border border-warning-border bg-warning-bg px-2.5 py-2 text-[11px] leading-4 text-warning-fg'>
          部分功能开关状态暂时无法确认，当前使用安全默认设置。
        </div>
      ) : null}

      {productShellEnabled ? (
        <nav className='ps-nav' aria-label='产品导航'>
          {data.navGroups.flatMap((group) => group.items).map((item) => (
            'items' in item && item.items ? (
              <NavGroup key={item.title} title='' items={[item]} selectionStyle='band' />
            ) : (
              <ProductNavLink
                key={`${item.title}-${item.url}`}
                item={item}
                pathname={pathname}
                query={query}
              />
            )
          ))}
        </nav>
      ) : (
        /* 旧工作台壳：分组标题 + 可折叠子项仍走 NavGroup，形态不变 */
        data.navGroups.map((group) => <NavGroup key={group.title} {...group} />)
      )}

      {showHistory ? (
        <div className='ps-history'>
          <div className='ps-history-head'>会话记录</div>
          <div className='ps-history-divider' />
          <div className='ps-history-list' ref={historyListRef}>
            {sessions === null ? null : sessions.length === 0 ? (
              <div className='ps-history-empty'>暂无会话记录</div>
            ) : (
              sessions.map((session) => {
                const sessionTitle = session.title || '未命名对话'
                const isEditing = editingSessionId === session.session_id
                const isSaving = savingRenameId === session.session_id
                if (isEditing) {
                  return (
                    <div className='ps-history-row' key={session.session_id}>
                      <input
                        className='ps-history-input'
                        value={editingTitle}
                        autoFocus
                        maxLength={80}
                        disabled={isSaving}
                        aria-label={`重命名 ${sessionTitle}`}
                        onChange={(event) => setEditingTitle(event.target.value)}
                        onKeyDown={(event) => {
                          if (event.key === 'Enter') {
                            event.preventDefault()
                            void saveRename(session)
                          } else if (event.key === 'Escape') {
                            event.preventDefault()
                            cancelRename()
                          }
                        }}
                        onBlur={() => {
                          // 用户口径（2026-09-26）："任务栏编辑历史会话名称失焦事件不保存" ——
                          // 失焦要**保存**（与顶部标题那条一致）。空标题或没改动就直接退出编辑态，不弹错。
                          if (isSaving) return
                          const nextTitle = editingTitle.trim()
                          if (!nextTitle || nextTitle === (session.title || '').trim()) {
                            cancelRename()
                            return
                          }
                          void saveRename(session)
                        }}
                      />
                    </div>
                  )
                }
                return (
                  <div className='ps-history-row' key={session.session_id}>
                    <Link
                      href={`/chat/${session.session_id}`}
                      className={
                        session.session_id === activeSessionId
                          ? 'ps-history-item is-active'
                          : 'ps-history-item'
                      }
                      title={sessionTitle}
                      onClick={() => setOpenMobile(false)}
                      onDoubleClick={() => startRename(session)}
                    >
                      {/* 标题单独一层：省略号 + hover 时右侧渐隐（给按钮让位但不占布局） */}
                      <span className='ps-history-title'>{sessionTitle}</span>
                    </Link>
                    {/* 鼠标经过（或键盘 Tab 进来）才出现：重命名 / 删除 */}
                    <div className='ps-history-actions'>
                      <button
                        type='button'
                        className='ps-history-action'
                        onClick={() => startRename(session)}
                        title='重命名'
                        aria-label={`重命名 ${sessionTitle}`}
                      >
                        <Pencil aria-hidden='true' />
                      </button>
                      <button
                        type='button'
                        className='ps-history-action is-danger'
                        onClick={() => void deleteSession(session)}
                        title='删除'
                        aria-label={`删除 ${sessionTitle}`}
                      >
                        <Trash2 aria-hidden='true' />
                      </button>
                    </div>
                  </div>
                )
              })
            )}
            {/* 滚到底自动加载下一页的哨兵（IntersectionObserver 监听它进入视口） */}
            {hasMoreSessions ? (
              <div className='ps-history-more' ref={historySentinelRef} aria-hidden='true'>
                {loadingMoreSessions ? <Loader2 className='size-3.5 animate-spin' /> : null}
              </div>
            ) : null}
          </div>
        </div>
      ) : null}

      <div className='ps-divider' />

      <div className='ps-bottom'>
        {productShellEnabled && role === 'admin' ? (
          <Link
            href={MANAGEMENT_CENTER_ITEM.url}
            className={`ps-nav-item ps-nav-secondary${managementActive ? ' is-active' : ''}`}
            title={MANAGEMENT_CENTER_ITEM.title}
          >
            <span className='ps-icon'>
              <MANAGEMENT_CENTER_ITEM.icon />
            </span>
            <span>{MANAGEMENT_CENTER_ITEM.title}</span>
          </Link>
        ) : null}

        {/* 账号区：个人设置 + 退出登录（管理中心已经在上面，菜单里不重复放） */}
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <button type='button' className='ps-profile'>
              <span className='ps-avatar'>
                <User aria-hidden='true' />
              </span>
              <span className='ps-profile-text'>
                <span className='ps-profile-name'>{userName}</span>
                <span className='ps-profile-role'>{userMetaLine}</span>
              </span>
              <ChevronRight className='ps-chevron' aria-hidden='true' />
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align='start' side='top' className='ps-menu'>
            <DropdownMenuItem asChild className='ps-menu-item'>
              <a href='/settings'>
                <Settings aria-hidden='true' />
                个人设置
              </a>
            </DropdownMenuItem>
            <DropdownMenuSeparator className='ps-menu-sep' />
            <DropdownMenuItem className='ps-menu-item is-danger' onClick={() => logout()}>
              <LogOut aria-hidden='true' />
              退出登录
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
    </div>
  )
}

function ProductNavLink({
  item,
  pathname,
  query,
}: {
  item: NavLink
  pathname: string
  query: string
}) {
  const { isMobile, setOpen, setOpenMobile } = useSidebar()
  const active = checkIsActive(pathname, query, item)

  function handleLinkClick() {
    if (isMobile) {
      setOpenMobile(false)
      return
    }
    // 收起（窄栏）状态下点导航不再自动展开。两个原因：
    //   1. 新 UI 默认就是窄栏，点一下就展开等于"默认收起"形同虚设；
    //   2. 那次 setOpen(true) 会把 sidebar_state 写成"展开"，之后每个页面都变展开。
    // 只有显式要求"点击后收起"的项才动侧栏状态（旧工作台壳在用）。
    if (item.collapseSidebarOnClick) {
      setOpen(false)
    }
  }

  return (
    <Link
      href={item.url}
      onClick={handleLinkClick}
      className={active ? 'ps-nav-item is-active' : 'ps-nav-item'}
      title={item.title}
      aria-current={active ? 'page' : undefined}
    >
      {item.icon ? (
        <span className='ps-icon'>
          <item.icon />
        </span>
      ) : null}
      <span>{item.title}</span>
      {item.badge ? <span className='ps-badge'>{item.badge}</span> : null}
    </Link>
  )
}

/**
 * 会话记录列表：复用 /chat 的会话接口。失败当作空列表（侧栏不因为接口异常而崩），
 * 每次路由变化重新拉一次，保证刚建的会话立刻出现。返回 null 表示"还没拿到结果"，
 * 此时不渲染"暂无会话记录"，避免闪一下空态。
 */
function useRecentSessions(enabled: boolean): {
  sessions: ChatSession[] | null
  setSessions: React.Dispatch<React.SetStateAction<ChatSession[] | null>>
  reload: () => Promise<void>
  loadMore: () => Promise<void>
  hasMore: boolean
  loadingMore: boolean
} {
  const pathname = usePathname()
  const [sessions, setSessions] = useState<ChatSession[] | null>(null)
  const [total, setTotal] = useState(0)
  const [loadedLimit, setLoadedLimit] = useState(RECENT_SESSION_LIMIT)
  const [loadingMore, setLoadingMore] = useState(false)
  const loadingMoreRef = useRef(false)

  const reload = useCallback(async () => {
    try {
      const result = await listChatSessions(RECENT_SESSION_LIMIT, 0)
      setSessions(result.items ?? [])
      setTotal(result.total ?? 0)
      setLoadedLimit(RECENT_SESSION_LIMIT)
    } catch {
      setSessions([])
    }
  }, [])

  // 用户口径（2026-09-25）："侧边栏的对话历史给他做个加载分页，就是下拉到底部的话，自动加载"。
  // 侧栏原来固定只取 RECENT_SESSION_LIMIT 条、没有翻页；这里按同样大小继续往后取，
  // 由列表底部的哨兵（IntersectionObserver）触发。
  const loadMore = useCallback(async () => {
    if (loadingMoreRef.current) return
    loadingMoreRef.current = true
    setLoadingMore(true)
    try {
      const next = loadedLimit + RECENT_SESSION_LIMIT
      const result = await listChatSessions(next, 0)
      setSessions(result.items ?? [])
      setTotal(result.total ?? 0)
      setLoadedLimit(next)
    } catch {
      // 侧栏不因为翻页失败而报错/清空已有列表
    } finally {
      loadingMoreRef.current = false
      setLoadingMore(false)
    }
  }, [loadedLimit])

  useEffect(() => {
    if (!enabled) {
      setSessions(null)
      return
    }
    let cancelled = false
    listChatSessions(RECENT_SESSION_LIMIT, 0)
      .then((result) => {
        if (cancelled) return
        setSessions(result.items ?? [])
        setTotal(result.total ?? 0)
        setLoadedLimit(RECENT_SESSION_LIMIT)
      })
      .catch(() => {
        if (!cancelled) setSessions([])
      })
    return () => {
      cancelled = true
    }
  }, [enabled, pathname])

  // /chat 那一列改名/删除后会广播这个事件，侧栏跟着刷新
  useEffect(() => {
    if (!enabled) return
    const handleInvalidated = () => {
      void reload()
    }
    window.addEventListener(CHAT_SESSION_LIST_INVALIDATED_EVENT, handleInvalidated)
    return () => {
      window.removeEventListener(CHAT_SESSION_LIST_INVALIDATED_EVENT, handleInvalidated)
    }
  }, [enabled, reload])

  // 用户口径（2026-09-26）："在历史会话内容页的顶部编辑标题，保存之后左侧菜单栏不跟着刷新" ——
  // 这里**局部**更新：只把这一条会话合并进现有列表（保留当前已加载的分页、滚动位置），
  // 不做全量重拉（列表可能已经翻到第 2、3 页，重拉会把用户翻出来的内容收回去）。
  useEffect(() => {
    if (!enabled) return undefined
    const handleUpdated = (event: Event) => {
      const detail = (event as CustomEvent<ChatSession>).detail
      if (!detail || typeof detail.session_id !== 'string') return
      setSessions((current) =>
        (current ?? []).map((item) =>
          item.session_id === detail.session_id ? { ...item, ...detail } : item
        )
      )
    }
    window.addEventListener(CHAT_SESSION_UPDATED_EVENT, handleUpdated as EventListener)
    return () => {
      window.removeEventListener(CHAT_SESSION_UPDATED_EVENT, handleUpdated as EventListener)
    }
  }, [enabled, setSessions])

  return {
    sessions,
    setSessions,
    reload,
    loadMore,
    hasMore: (sessions?.length ?? 0) < total,
    loadingMore,
  }
}

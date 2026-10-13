"use client"

/**
 * 产品侧栏外壳
 *
 * 这里只负责"数据 + 状态"：读功能开关、按角色/access_profile 构建导航数据、
 * 处理收起/展开。视觉与 DOM 结构在 ProductSidebarBody（配 src/app/product-sidebar.css，
 * 数值逐条对齐 /portal 设计稿）。
 *
 * 外层仍然用 shadcn 的 <Sidebar>：SidebarProvider 提供的 state/cookie/移动端抽屉
 * 以及 data-state / data-collapsible 钩子（workspace 壳的路由级布局依赖它们）都不动。
 */

import { useEffect, useRef, useState } from 'react'
import { Sidebar, useSidebar } from '@/components/ui/sidebar'
import { buildSidebarData } from './sidebar-data'
import { getFeatureFlagsResult, peekFeatureFlagsResult } from '@/lib/api'
import { useAuth } from '@/lib/auth-context'
import { ProductSidebarBody } from './product-sidebar-body'
import type { SidebarData } from './types'

export function isSchedulerNavigationEnabled(result: {
  statusUnknown: boolean
  flags: { scheduler: boolean }
}): boolean {
  return !result.statusUnknown && result.flags.scheduler
}

export function isEmbeddedTaskListVisible(input: {
  productShellEnabled: boolean
  chatEnabled: boolean
  isMobile: boolean
  sidebarState: 'expanded' | 'collapsed'
}): boolean {
  return input.productShellEnabled
    && input.chatEnabled
    && (input.isMobile || input.sidebarState === 'expanded')
}

export function AppSidebar({
  collapsible = 'icon',
}: {
  /**
   * How the sidebar collapses. `icon` — a permanent 48px rail — is what every
   * standard route has always used and stays the default. The full-width
   * workspace routes pass `offcanvas` so the collapsed state occupies no width
   * at all and the same navigation is pulled out as a drawer instead.
   */
  collapsible?: 'offcanvas' | 'icon' | 'none'
} = {}) {
  const { user } = useAuth()
  const { isMobile, setOpen, setOpenMobile, state } = useSidebar()
  const role = user?.role || 'member'

  // 首帧就用"上一次拿到的开关"（内存缓存 / 本次会话快照）：刷新会重置模块缓存，
  // 不给这个垫片，侧栏就会先按默认开关画一版菜单（老壳结构、没有会话记录），
  // 等 /features 回来再替换 —— 就是刷新时看到的"左侧菜单栏加载会闪"。
  // 真实取值仍由下面的 effect 拉一次覆盖。
  const [initialFlagsResult] = useState(() => peekFeatureFlagsResult())
  const [data, setData] = useState<SidebarData>(() =>
    buildSidebarData({
      chatEnabled: initialFlagsResult?.flags.chat ?? false,
      studioEnabled: initialFlagsResult?.flags.skill_studio ?? false,
      marketEnabled: initialFlagsResult?.flags.skill_market,
      schedulerEnabled: initialFlagsResult ? isSchedulerNavigationEnabled(initialFlagsResult) : false,
      productRegistryEnabled: initialFlagsResult?.flags.product_registry_v1,
      productShellEnabled: initialFlagsResult?.flags.product_shell_v1,
      agentCatalogEnabled: initialFlagsResult?.flags.agent_catalog_v1,
      // 上游新增（2026-10 合并）：首帧也带上临床审阅者身份，否则首帧菜单与 /features 回来后的不一致。
      isClinicalReviewer: user?.is_clinical_reviewer,
      accessProfile: user?.access_profile,
      role,
    })
  )
  const [featureStatusUnknown, setFeatureStatusUnknown] = useState(false)
  const [productShellEnabled, setProductShellEnabled] = useState(
    () => initialFlagsResult?.flags.product_shell_v1 ?? false
  )
  const [chatEnabled, setChatEnabled] = useState(() => initialFlagsResult?.flags.chat ?? false)

  useEffect(() => {
    getFeatureFlagsResult()
      .then((result) => {
        const flags = result.flags
        setFeatureStatusUnknown(result.statusUnknown)
        setProductShellEnabled(flags.product_shell_v1)
        setChatEnabled(flags.chat)
        setData(
          buildSidebarData({
            chatEnabled: flags.chat,
            studioEnabled: flags.skill_studio,
            marketEnabled: flags.skill_market,
            schedulerEnabled: isSchedulerNavigationEnabled(result),
            productRegistryEnabled: flags.product_registry_v1,
            productShellEnabled: flags.product_shell_v1,
            agentCatalogEnabled: flags.agent_catalog_v1,
            accessProfile: user?.access_profile,
            role,
            isClinicalReviewer: user?.is_clinical_reviewer,
          })
        )
      })
      .catch(() => {
        setFeatureStatusUnknown(true)
        setProductShellEnabled(false)
        setChatEnabled(false)
        setData(buildSidebarData({ chatEnabled: false, studioEnabled: false, role, isClinicalReviewer: user?.is_clinical_reviewer, accessProfile: user?.access_profile }))
      })
  }, [role, user?.access_profile, user?.is_clinical_reviewer])

  function handleSidebarModeToggle() {
    if (isMobile) {
      setOpenMobile(false)
      return
    }
    setOpen(state !== 'expanded')
  }

  const showEmbeddedTasks = isEmbeddedTaskListVisible({
    productShellEnabled,
    chatEnabled,
    isMobile,
    sidebarState: state,
  })
  const brandHref = productShellEnabled && chatEnabled ? '/chat' : '/'

  // 设计稿的平板档：781–1100px 时侧栏自动收成 66px 窄栏（/portal 里 apply() 的同一条规则）。
  // 只对 icon 型（标准路由）生效——offcanvas（工作台抽屉）"收起"等于把侧栏移出屏幕，不适用。
  // 不污染 cookie：只在"本来展开、被我们收起来"时动 setOpen，并记住是我们收的；
  // 离开这一档时只在确实是我们收的情况下恢复，用户手动设置不被覆盖。
  const stateRef = useRef(state)
  stateRef.current = state
  // setOpen 必须走 ref，不能进下面 effect 的依赖数组：
  // SidebarProvider 的 setOpen 是 `useCallback(..., [setOpenProp, open, persistState])`（ui/sidebar.tsx:98-112），
  // **open 一变它的引用就变**。而 effect 里 apply(matches=true) 的语义是"平板档本来展开就收起来"。
  // 于是用户点展开 → open 变 true → setOpen 换引用 → effect 重跑 → 看到 state 已是 expanded → 又 setOpen(false)。
  // 用户口径（2026-09-28）："屏幕窄的时候，侧边栏展不开，展开就自动收回去"（实测 1000px/860px 面板恒为 66px）。
  // 所以这里改成只在 collapsible 变化（挂载）时跑一次 + 监听媒体查询变化，同档位内不再干预手动展开。
  const setOpenRef = useRef(setOpen)
  setOpenRef.current = setOpen
  const autoCollapsedRef = useRef(false)
  useEffect(() => {
    if (collapsible !== 'icon') return
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return
    const query = window.matchMedia('(min-width: 768px) and (max-width: 1100px)')
    const apply = (matches: boolean) => {
      if (matches) {
        if (stateRef.current === 'expanded') {
          autoCollapsedRef.current = true
          setOpenRef.current(false)
        }
        return
      }
      if (autoCollapsedRef.current) {
        autoCollapsedRef.current = false
        setOpenRef.current(true)
      }
    }
    apply(query.matches)
    const handleChange = (event: MediaQueryListEvent) => apply(event.matches)
    query.addEventListener('change', handleChange)
    return () => query.removeEventListener('change', handleChange)
  }, [collapsible])

  return (
    <Sidebar
      collapsible={collapsible}
      className='ps-container'
      /* shadcn 容器自带 border-e（1px）。它由 group-data 变体生成，选择器权重压过
         .ps-container 这类单类规则，用 CSS 覆盖不掉；而面板的 1px 边框画在 .ps-sidebar 上，
         留着这条边框会从 230px 里吃掉 1px（实测面板只有 229px）。内联样式权重最高，最稳。 */
      style={{ borderInlineEndWidth: 0 }}
    >
      <ProductSidebarBody
        data={data}
        productShellEnabled={productShellEnabled}
        showFlagNotice={featureStatusUnknown}
        showHistory={showEmbeddedTasks}
        brandHref={brandHref}
        onToggle={handleSidebarModeToggle}
      />
    </Sidebar>
  )
}

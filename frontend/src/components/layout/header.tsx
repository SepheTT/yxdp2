"use client"

import { useEffect, useState } from 'react'
import { usePathname, useRouter } from 'next/navigation'
import { ChevronLeft, MessageSquarePlus, Search } from 'lucide-react'
import { cn } from '@/lib/utils'
import { SidebarTrigger } from '@/components/ui/sidebar'
import { Button } from '@/components/ui/button'
import { dispatchOpenGlobalSearch } from '@/components/search/global-search-events'
import { getFeatureFlagsResult } from '@/lib/api'
import { getProductCapability, matchProductCapability } from '@/lib/product-capabilities'

type BreadcrumbItem = {
  label: string
  href?: string
}

type HeaderProps = React.HTMLAttributes<HTMLElement> & {
  fixed?: boolean
  breadcrumbs?: BreadcrumbItem[]
  /**
   * 明确的「返回上一页」目标。给了它就**按目标走**，不看浏览器历史 ——
   * 用于页面自带 returnTo 的内页（例如能力版本详情 /skills/<id>）。
   * 为什么必须这样：2026-10-12 用户报「版本→专业编辑→返回（回版本）→再返回又回专业编辑」，
   * 因为编辑器那颗「返回」是 push 回本页（ChartSkillWorkbenchV2:959 等），
   * 历史里编辑器仍在本页下面，router.back() 就会在两页之间来回弹。给死目标即断环。
   */
  backHref?: string
}

export function Header({ className, fixed = true, breadcrumbs, backHref, children, ...props }: HeaderProps) {
  const router = useRouter()
  const pathname = usePathname() || ''
  const [shortcutLabel, setShortcutLabel] = useState('Ctrl K')
  const [chatEnabled, setChatEnabled] = useState(false)

  /**
   * 用户口径（2026-10-08）："我发现二级页面左上角都有个展开图标，能不能换成返回图标，
   * 点击返回上一页" —— 渲染标准 <Header> 的都是内页（/chat、/workbench、/my-skills、
   * /library 四个主页面各自有自己的顶栏，不走这里），所以左上角统一改成「返回上一页」。
   * 图标用 ChevronLeft：同日用户又说"你的返回图标换一个"，于是从 ArrowLeft 换成这个尖角 ‹
   * （与卡片右端的 › 对称、视觉更轻）。全站其它地方原有的长箭头 ArrowLeft 一概不动。
   *
   * 手机端仍然保留一个导航入口（`md:hidden`）：手机上的侧边栏是抽屉，而底部主导航只对
   * 非管理员成员开启（见 sidebar-layout.tsx 的 mobileNavEnabled），管理员在手机上除了
   * 这个按钮没有别的办法打开侧边栏。桌面端不需要它 —— 侧边栏自带「收起/展开侧边栏」按钮
   * （product-sidebar-body.tsx 的 .ps-brand-toggle）。
   *
   * 回退目标：没有站内历史时（直接从外部链接/新标签打开）退到登记表里的父页面，
   * 没有父页面（例如 /vocabulary 这种挂在知识管理下、却没有 parentId 的页面）就退到工作台。
   */
  const fallbackHref = (() => {
    const parentId = matchProductCapability(pathname)?.parentId
    const parentRoute = parentId ? getProductCapability(parentId)?.route : undefined
    return parentRoute && !parentRoute.includes('[') ? parentRoute : '/workbench'
  })()

  const handleBack = () => {
    if (backHref) {
      router.push(backHref)
      return
    }
    if (typeof window !== 'undefined' && window.history.length > 1) {
      router.back()
      return
    }
    router.push(fallbackHref)
  }

  useEffect(() => {
    if (typeof navigator === 'undefined') {
      return
    }
    const platform = navigator.platform.toLowerCase()
    const ua = navigator.userAgent.toLowerCase()
    const isApple = platform.includes('mac') || platform.includes('iphone') || platform.includes('ipad') || ua.includes('mac os')
    setShortcutLabel(isApple ? '⌘K' : 'Ctrl K')
  }, [])

  useEffect(() => {
    let cancelled = false
    void getFeatureFlagsResult()
      .then((result) => {
        if (!cancelled) setChatEnabled(result.flags.chat)
      })
      .catch(() => {
        if (!cancelled) setChatEnabled(false)
      })
    return () => {
      cancelled = true
    }
  }, [])

  return (
    <header
      className={cn(
        'flex h-[60px] shrink-0 items-center gap-2 border-b border-faint bg-surface-raised transition-[width,height] ease-linear',
        fixed && 'sticky top-0 z-50',
        className
      )}
      {...props}
    >
      <div className='flex w-full items-center gap-2 px-4 md:px-6 xl:px-8'>
        <Button
          type='button'
          variant='ghost'
          size='icon'
          className='-ml-1 size-8'
          onClick={handleBack}
          aria-label='返回上一页'
          title='返回上一页'
        >
          {/* 大小按用户口径（2026-10-08）："返回图标可以大点" —— 原来是 size-4（14px），
              比紧邻的侧栏开关图标（product-sidebar.css 的 .ps-brand-toggle svg = 22px）小一圈；
              改成 20px，按钮同时从 size-7（24.5px）放到 size-8（28px），留出点击区。 */}
          <ChevronLeft className='size-[20px]' />
        </Button>
        <SidebarTrigger className='md:hidden' />
        {breadcrumbs && breadcrumbs.length > 0 && (
          <nav className='flex items-center gap-1.5 text-caption'>
            {breadcrumbs.map((item, i) => (
              <span key={i} className='flex items-center gap-1.5'>
                {i > 0 && <span className='text-muted-foreground'>/</span>}
                {item.href ? (
                  <a href={item.href} className='text-muted-foreground hover:text-foreground transition-colors'>
                    {item.label}
                  </a>
                ) : (
                  <span className='font-medium text-foreground'>{item.label}</span>
                )}
              </span>
            ))}
          </nav>
        )}
        <div className='ml-auto flex items-center gap-2'>
          {chatEnabled ? (
            <Button
              type='button'
              size='sm'
              className='h-8 rounded-sm px-2.5'
              onClick={() => router.push('/chat')}
              aria-label='新建任务'
            >
              <MessageSquarePlus className='size-4' />
              <span className='sm:hidden'>任务</span>
              <span className='hidden sm:inline'>新建任务</span>
            </Button>
          ) : null}
          <Button
            type='button'
            variant='outline'
            size='sm'
            className='h-8 rounded-sm px-2.5 text-muted-foreground'
            onClick={dispatchOpenGlobalSearch}
            aria-label='打开全局搜索'
          >
            <Search className='size-4' />
            <span className='hidden sm:inline'>搜索</span>
            <span className='hidden md:inline text-[11px] text-muted-foreground'>{shortcutLabel}</span>
          </Button>
          {children}
        </div>
      </div>
    </header>
  )
}

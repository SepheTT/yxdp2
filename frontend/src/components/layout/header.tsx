"use client"

import Link from 'next/link'
import { ArrowLeft } from 'lucide-react'
import { cn } from '@/lib/utils'

type BreadcrumbItem = {
  label: string
  href?: string
}

type HeaderProps = React.HTMLAttributes<HTMLElement> & {
  fixed?: boolean
  breadcrumbs?: BreadcrumbItem[]
  /* 本地保留：内页显式指定「返回上一页」的目标（优先于 breadcrumbs 推断）。 */
  backHref?: string
}

export function Header({ className, fixed = true, breadcrumbs, backHref, children, ...props }: HeaderProps) {
  // Only contextual back links and genuine page actions belong here. A location
  // label without an action must not introduce another full-width header row.
  // 工作台/首页/管理 are top-level destinations already in the sidebar, so they
  // never become a "back" link on an inner page.
  const parent = breadcrumbs?.slice(0, -1).reverse().find(item => item.href && item.href !== '/' && item.href !== '/workbench' && item.label !== '管理' && item.label !== '首页' && item.label !== '工作台')
  const back: { href: string; label: string } | undefined = backHref
    ? { href: backHref, label: parent?.label ?? '返回' }
    : parent?.href ? { href: parent.href, label: parent.label } : undefined
  if (!children && !back) return null
  return <header className={cn('clinical-page-header flex min-h-11 shrink-0 items-center gap-3 border-b border-faint bg-white px-5', fixed && 'sticky top-0 z-30', className)} {...props}>
    {back ? <Link href={back.href} className="inline-flex shrink-0 items-center gap-1.5 text-sm"><ArrowLeft size={15} />{back.label}</Link> : null}
    {children ? <div className="flex min-w-0 flex-1 items-center gap-2">{children}</div> : null}
  </header>
}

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
}

export function Header({ className, fixed = true, breadcrumbs, children, ...props }: HeaderProps) {
  // Only contextual back links and genuine page actions belong here. A location
  // label without an action must not introduce another full-width header row.
  const parent = breadcrumbs?.slice(0, -1).reverse().find(item => item.href && item.href !== '/' && item.label !== '管理' && item.label !== '首页')
  if (!children && !parent) return null
  return <header className={cn('clinical-page-header flex min-h-11 shrink-0 items-center gap-3 border-b border-faint bg-white px-5', fixed && 'sticky top-0 z-30', className)} {...props}>
    {parent ? <Link href={parent.href!} className="inline-flex shrink-0 items-center gap-1.5 text-sm"><ArrowLeft size={15} />{parent.label}</Link> : null}
    {children ? <div className="flex min-w-0 flex-1 items-center gap-2">{children}</div> : null}
  </header>
}

"use client"

import { cn } from '@/lib/utils'
import { SidebarTrigger } from '@/components/ui/sidebar'

type BreadcrumbItem = {
  label: string
  href?: string
}

type HeaderProps = React.HTMLAttributes<HTMLElement> & {
  fixed?: boolean
  breadcrumbs?: BreadcrumbItem[]
}

export function Header({ className, fixed, breadcrumbs, children, ...props }: HeaderProps) {
  return (
    <header
      className={cn(
        'flex h-[48px] shrink-0 items-center gap-2 border-b border-border-faint bg-white transition-[width,height] ease-linear',
        fixed && 'sticky top-0 z-50',
        className
      )}
      {...props}
    >
      <div className='flex w-full items-center gap-2 px-4'>
        <SidebarTrigger className='-ml-1' />
        {breadcrumbs && breadcrumbs.length > 0 && (
          <nav className='flex items-center gap-1.5 text-sm'>
            {breadcrumbs.map((item, i) => (
              <span key={i} className='flex items-center gap-1.5'>
                {i > 0 && <span className='text-muted-foreground/50'>/</span>}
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
        {children}
      </div>
    </header>
  )
}

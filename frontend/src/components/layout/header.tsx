"use client"

import { cn } from '@/lib/utils'
import { Separator } from '@/components/ui/separator'
import { SidebarTrigger } from '@/components/ui/sidebar'
import { ThemeSwitch } from '@/components/theme-switch'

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
        'flex h-16 shrink-0 items-center gap-2 shadow-[0_1px_3px_rgba(0,0,0,0.04)] transition-[width,height] ease-linear group-has-[[data-collapsible=icon]]/sidebar-wrapper:h-12',
        fixed && 'sticky top-0 z-50 bg-card/90 backdrop-blur-md',
        !fixed && 'bg-card/90 backdrop-blur-md',
        className
      )}
      {...props}
    >
      <div className='flex w-full items-center gap-2 px-4'>
        <SidebarTrigger className='-ml-1' />
        <Separator orientation='vertical' className='mr-2 h-4' />
        {breadcrumbs && breadcrumbs.length > 0 && (
          <nav className='flex items-center gap-1.5 text-sm'>
            {breadcrumbs.map((item, i) => (
              <span key={i} className='flex items-center gap-1.5'>
                {i > 0 && <span className='text-muted-foreground/50'>&rsaquo;</span>}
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
        <ThemeSwitch />
      </div>
    </header>
  )
}

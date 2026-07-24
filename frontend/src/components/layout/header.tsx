"use client"

import { useEffect, useState } from 'react'
import { useRouter } from 'next/navigation'
import { Loader2, MessageSquarePlus, Search } from 'lucide-react'
import { toast } from 'sonner'
import { cn } from '@/lib/utils'
import { SidebarTrigger } from '@/components/ui/sidebar'
import { Button } from '@/components/ui/button'
import { dispatchOpenGlobalSearch } from '@/components/search/global-search-events'
import { createChatSession, getFeatureFlagsResult } from '@/lib/api'

type BreadcrumbItem = {
  label: string
  href?: string
}

type HeaderProps = React.HTMLAttributes<HTMLElement> & {
  fixed?: boolean
  breadcrumbs?: BreadcrumbItem[]
}

export function Header({ className, fixed = true, breadcrumbs, children, ...props }: HeaderProps) {
  const router = useRouter()
  const [shortcutLabel, setShortcutLabel] = useState('Ctrl K')
  const [chatEnabled, setChatEnabled] = useState(false)
  const [creatingChat, setCreatingChat] = useState(false)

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

  async function handleCreateChat() {
    setCreatingChat(true)
    try {
      const session = await createChatSession()
      router.push(`/chat/${session.session_id}`)
    } catch (error) {
      toast.error(error instanceof Error ? error.message : '新建对话失败')
      setCreatingChat(false)
    }
  }

  return (
    <header
      className={cn(
        'flex h-[60px] shrink-0 items-center gap-2 border-b border-border-faint bg-[rgba(247,251,255,0.85)] backdrop-blur-xl transition-[width,height] ease-linear dark:bg-[rgba(48,55,65,0.84)]',
        fixed && 'sticky top-0 z-50',
        className
      )}
      {...props}
    >
      <div className='flex w-full items-center gap-2 px-4 md:px-6 xl:px-8'>
        <SidebarTrigger className='-ml-1' />
        {breadcrumbs && breadcrumbs.length > 0 && (
          <nav className='flex items-center gap-1.5 text-caption'>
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
        <div className='ml-auto flex items-center gap-2'>
          {chatEnabled ? (
            <Button
              type='button'
              size='sm'
              className='h-8 rounded-sm px-2.5'
              disabled={creatingChat}
              onClick={() => void handleCreateChat()}
              aria-label='新建对话'
            >
              {creatingChat ? <Loader2 className='size-4 animate-spin' /> : <MessageSquarePlus className='size-4' />}
              <span className='sm:hidden'>对话</span>
              <span className='hidden sm:inline'>新建对话</span>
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
            <span className='hidden md:inline text-[11px] text-muted-foreground/80'>{shortcutLabel}</span>
          </Button>
          {children}
        </div>
      </div>
    </header>
  )
}

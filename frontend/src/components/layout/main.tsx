"use client"

import { cn } from '@/lib/utils'

type MainProps = React.HTMLAttributes<HTMLElement> & {
  fixed?: boolean
}

export function Main({ fixed, className, ...props }: MainProps) {
  return (
    <main
      className={cn(
        'mx-auto w-full max-w-[1400px] px-4 py-6 md:px-6 xl:px-8 [&>*+*]:mt-6',
        fixed && 'flex min-h-0 grow flex-col overflow-hidden',
        !fixed && 'overflow-visible',
        className
      )}
      {...props}
    />
  )
}

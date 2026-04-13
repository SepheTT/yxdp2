"use client"

import { cn } from '@/lib/utils'

type MainProps = React.HTMLAttributes<HTMLElement> & {
  fixed?: boolean
}

export function Main({ fixed, className, ...props }: MainProps) {
  return (
    <main
      className={cn(
        'px-[24px] py-[20px]',
        fixed && 'flex grow flex-col overflow-hidden',
        !fixed && 'overflow-auto',
        className
      )}
      {...props}
    />
  )
}

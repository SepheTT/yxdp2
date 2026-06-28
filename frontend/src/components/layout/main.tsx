"use client"

import { cn } from '@/lib/utils'

type MainProps = React.HTMLAttributes<HTMLElement> & {
  fixed?: boolean
}

export function Main({ fixed, className, ...props }: MainProps) {
  return (
    <main
      className={cn(
        'mx-auto w-full max-w-[1400px] px-[24px] py-[24px] sm:px-[32px] [&>*+*]:mt-[24px]',
        fixed && 'flex grow flex-col overflow-hidden',
        !fixed && 'overflow-auto',
        className
      )}
      {...props}
    />
  )
}

"use client"

import { cn } from '@/lib/utils'

type MainProps = React.HTMLAttributes<HTMLElement> & {
  fixed?: boolean
}

export function Main({ fixed, className, ...props }: MainProps) {
  return (
    <main
      className={cn(
        'clinical-main mx-auto w-full max-w-none px-5 py-4 [&>*+*]:mt-4',
        fixed && 'flex min-h-0 grow flex-col overflow-hidden',
        !fixed && 'overflow-visible',
        className
      )}
      {...props}
    />
  )
}

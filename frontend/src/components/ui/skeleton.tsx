import { cn } from '@/lib/utils'

function Skeleton({ className, ...props }: React.ComponentProps<'div'>) {
  return (
    <div
      data-slot='skeleton'
      className={cn('animate-pulse rounded-sm bg-[rgba(205,213,222,0.58)]', className)}
      {...props}
    />
  )
}

export { Skeleton }

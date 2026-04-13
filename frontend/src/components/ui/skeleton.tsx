import { cn } from '@/lib/utils'

function Skeleton({ className, ...props }: React.ComponentProps<'div'>) {
  return (
    <div
      data-slot='skeleton'
      className={cn('animate-pulse rounded-sm bg-[rgba(226,232,240,0.6)]', className)}
      {...props}
    />
  )
}

export { Skeleton }

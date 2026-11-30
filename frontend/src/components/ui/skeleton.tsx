import { cn } from '@/lib/utils'

function Skeleton({ className, ...props }: React.ComponentProps<'div'>) {
  return (
    <div
      data-slot='skeleton'
      aria-hidden='true'
      className={cn('animate-pulse rounded-sm bg-[rgba(148,170,200,0.32)]', className)}
      {...props}
    />
  )
}

export { Skeleton }

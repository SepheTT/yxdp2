import * as React from 'react'
import { Slot } from '@radix-ui/react-slot'
import { cva, type VariantProps } from 'class-variance-authority'
import { cn } from '@/lib/utils'

const badgeVariants = cva(
  'inline-flex items-center justify-center rounded-full border px-[8px] py-[2px] text-badge w-fit gap-1 transition-colors',
  {
    variants: {
      variant: {
        default:
          'border-transparent bg-[rgba(35,131,226,0.08)] text-[#2383e2]',
        secondary:
          'border-border bg-secondary text-muted-foreground',
        destructive:
          'border-transparent bg-destructive text-white',
        outline:
          'border-border text-foreground',
        success:
          'border-success-border bg-success-bg text-success-fg',
        warning:
          'border-warning-border bg-warning-bg text-warning-fg',
        danger:
          'border-danger-border bg-danger-bg text-danger-fg',
        info:
          'border-info-border bg-info-bg text-info-fg',
        accent:
          'border-purple-border bg-purple-bg text-purple-fg',
      },
    },
    defaultVariants: {
      variant: 'default',
    },
  }
)

function Badge({
  className,
  variant,
  asChild = false,
  ...props
}: React.ComponentProps<'span'> &
  VariantProps<typeof badgeVariants> & { asChild?: boolean }) {
  const Comp = asChild ? Slot : 'span'

  return (
    <Comp
      data-slot='badge'
      className={cn(badgeVariants({ variant }), className)}
      {...props}
    />
  )
}

export { Badge, badgeVariants }

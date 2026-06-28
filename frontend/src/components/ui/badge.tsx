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
          'border-[rgba(14,165,183,0.20)] bg-accent text-[#0B8798]',
        secondary:
          'border-[rgba(107,114,128,0.18)] bg-[rgba(107,114,128,0.08)] text-[#5B6570]',
        destructive:
          'border-danger-border bg-danger-bg text-danger-fg',
        outline:
          'border-border bg-surface-raised text-muted-foreground',
        success:
          'border-success-border bg-success-bg text-success-fg',
        warning:
          'border-warning-border bg-warning-bg text-warning-fg',
        danger:
          'border-danger-border bg-danger-bg text-danger-fg',
        info:
          'border-info-border bg-info-bg text-info-fg',
        accent:
          'border-[rgba(14,165,183,0.20)] bg-accent text-[#0B8798]',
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

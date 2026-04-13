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
          'border-transparent bg-[rgba(8,145,178,0.1)] text-[#0891B2]',
        secondary:
          'border-transparent bg-slate-100 text-slate-600',
        destructive:
          'border-transparent bg-destructive text-white',
        outline:
          'border-border text-foreground',
        success:
          'border-emerald-100 bg-emerald-50 text-emerald-700',
        warning:
          'border-amber-100 bg-amber-50 text-amber-700',
        danger:
          'border-rose-100 bg-rose-50 text-rose-700',
        info:
          'border-blue-100 bg-blue-50 text-blue-700',
        accent:
          'border-purple-100 bg-purple-50 text-purple-700',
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

import * as React from 'react'
import { Slot } from '@radix-ui/react-slot'
import { cva, type VariantProps } from 'class-variance-authority'
import { cn } from '@/lib/utils'

const badgeVariants = cva(
  'inline-flex items-center justify-center rounded-[4px] border px-2 py-0.5 text-xs font-medium w-fit whitespace-nowrap shrink-0 [&>svg]:size-3 gap-1 [&>svg]:pointer-events-none transition-colors overflow-hidden',
  {
    variants: {
      variant: {
        default:
          'border-transparent bg-primary text-primary-foreground [a&]:hover:bg-primary/90',
        secondary:
          'border-border bg-secondary text-foreground/70 [a&]:hover:bg-secondary/90',
        destructive:
          'border-transparent bg-destructive text-white [a&]:hover:bg-destructive/90 dark:bg-destructive/60',
        outline:
          'border-border text-foreground/70 [a&]:hover:bg-[rgba(0,0,0,0.02)]',
        success:
          'border-[rgba(66,195,102,0.25)] bg-[rgba(66,195,102,0.1)] text-[#2a7d3f] dark:text-emerald-300',
        warning:
          'border-[rgba(236,183,48,0.25)] bg-[rgba(236,183,48,0.1)] text-[#8a6914] dark:text-amber-300',
        danger:
          'border-[rgba(235,52,36,0.25)] bg-[rgba(235,52,36,0.1)] text-[#b5241a] dark:text-red-300',
        info:
          'border-[rgba(42,109,251,0.25)] bg-[rgba(42,109,251,0.1)] text-[#1d52b8] dark:text-sky-300',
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

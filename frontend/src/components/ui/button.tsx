import * as React from 'react'
import { Slot } from '@radix-ui/react-slot'
import { cva, type VariantProps } from 'class-variance-authority'
import { cn } from '@/lib/utils'

const buttonVariants = cva(
  "inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-sm text-body font-medium transition-colors duration-150 disabled:pointer-events-none disabled:opacity-50 [&_svg]:pointer-events-none [&_svg:not([class*='size-'])]:size-4 shrink-0 [&_svg]:shrink-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[rgba(24,183,200,0.28)]",
  {
    variants: {
      variant: {
        default:
          'bg-primary text-primary-foreground shadow-sm hover:bg-[#1550C4] active:bg-[#1246AE]',
        destructive:
          'text-danger-fg hover:bg-danger-bg',
        outline:
          'border border-border bg-surface-raised text-muted-foreground shadow-sm hover:border-border-loud hover:bg-surface-subtle hover:text-foreground',
        secondary:
          'bg-secondary text-secondary-foreground hover:bg-[#DAE6F6]',
        ghost:
          'text-muted-foreground hover:bg-surface-subtle hover:text-foreground',
        link: 'text-primary underline-offset-4 hover:underline',
        accent:
          'border border-[rgba(14,165,183,0.22)] bg-[#0EA5B7] text-white shadow-sm hover:bg-[#0B8798]',
      },
      size: {
        default: 'h-[40px] px-[16px]',
        sm: 'h-[36px] rounded-sm gap-1.5 px-[12px]',
        lg: 'h-[44px] rounded-sm px-[20px]',
        icon: 'size-[40px]',
      },
    },
    defaultVariants: {
      variant: 'default',
      size: 'default',
    },
  }
)

type ButtonProps = React.ComponentProps<'button'> &
  VariantProps<typeof buttonVariants> & {
    asChild?: boolean
  }

const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant, size, asChild = false, ...props }, ref) => {
    const Comp = asChild ? Slot : 'button'

    return (
      <Comp
        ref={ref}
        data-slot='button'
        className={cn(buttonVariants({ variant, size, className }))}
        {...props}
      />
    )
  }
)
Button.displayName = 'Button'

export { Button, buttonVariants }

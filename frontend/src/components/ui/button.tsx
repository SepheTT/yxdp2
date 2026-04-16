import * as React from 'react'
import { Slot } from '@radix-ui/react-slot'
import { cva, type VariantProps } from 'class-variance-authority'
import { cn } from '@/lib/utils'

const buttonVariants = cva(
  "inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-sm text-body font-medium transition-all duration-200 disabled:pointer-events-none disabled:opacity-50 [&_svg]:pointer-events-none [&_svg:not([class*='size-'])]:size-4 shrink-0 [&_svg]:shrink-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/40",
  {
    variants: {
      variant: {
        default:
          'bg-primary text-primary-foreground shadow-sm hover:bg-primary/90 hover:scale-[1.02] active:scale-[0.97]',
        destructive:
          'text-[#DC2626] hover:bg-[rgba(239,68,68,0.06)] active:scale-[0.97]',
        outline:
          'border border-border text-[#64748B] hover:bg-secondary active:scale-[0.97]',
        secondary:
          'bg-secondary text-secondary-foreground hover:bg-[#E2E8F0] active:scale-[0.97]',
        ghost:
          'text-[#64748B] hover:bg-secondary',
        link: 'text-primary underline-offset-4 hover:underline',
        accent:
          'bg-secondary text-secondary-foreground border border-border hover:bg-[#E2E8F0]',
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

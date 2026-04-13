import * as React from 'react'
import { Slot } from '@radix-ui/react-slot'
import { cva, type VariantProps } from 'class-variance-authority'
import { cn } from '@/lib/utils'

const buttonVariants = cva(
  "inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-sm text-nav font-semibold transition-all duration-200 disabled:pointer-events-none disabled:opacity-50 [&_svg]:pointer-events-none [&_svg:not([class*='size-'])]:size-4 shrink-0 [&_svg]:shrink-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/40",
  {
    variants: {
      variant: {
        default:
          'bg-primary text-primary-foreground shadow-sm hover:bg-[#0E7490] hover:scale-[1.02] active:scale-[0.97] transition-all',
        destructive:
          'bg-destructive text-white shadow-sm hover:bg-destructive/85 active:scale-[0.97] focus-visible:ring-destructive/20',
        outline:
          'border border-border bg-transparent hover:bg-secondary active:scale-[0.97]',
        secondary:
          'bg-[rgba(55,53,47,0.06)] text-foreground hover:bg-[rgba(55,53,47,0.1)] active:scale-[0.97]',
        ghost:
          'hover:bg-[rgba(55,53,47,0.04)] text-foreground',
        link: 'text-primary underline-offset-4 hover:underline',
        accent:
          'bg-secondary text-secondary-foreground border border-border hover:bg-[rgba(55,53,47,0.08)]',
      },
      size: {
        default: 'h-[36px] px-[16px] py-[8px]',
        sm: 'h-[32px] rounded-sm gap-1.5 px-[12px]',
        lg: 'h-[40px] rounded-sm px-[24px]',
        icon: 'size-[36px]',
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

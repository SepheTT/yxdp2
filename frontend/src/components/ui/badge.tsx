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
          'border-faint bg-surface-subtle text-muted-foreground',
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
      // UI v2 基础层按 variant 分别去灰（见 app/ui-base-v2.css），这里把 cva 解析后的
      // 变体名显式输出成属性。cva 的 defaultVariants 只在生成类名时生效，原始 prop 仍是
      // undefined，所以要 `?? 'default'` 补上。
      data-variant={variant ?? 'default'}
      className={cn(badgeVariants({ variant }), className)}
      {...props}
    />
  )
}

export { Badge, badgeVariants }

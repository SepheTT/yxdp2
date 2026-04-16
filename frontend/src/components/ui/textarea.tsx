import * as React from 'react'
import { cn } from '@/lib/utils'

function Textarea({ className, ...props }: React.ComponentProps<'textarea'>) {
  return (
    <textarea
      data-slot='textarea'
      className={cn(
        'field-sizing-content min-h-[80px] w-full rounded-sm border border-[#E2E8F0] bg-[rgba(248,250,252,0.5)] px-[12px] py-[8px] text-body placeholder:text-[#94A3B8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[rgba(8,145,178,0.2)] focus-visible:border-[#0891B2] disabled:cursor-not-allowed disabled:opacity-50 aria-invalid:border-destructive',
        className
      )}
      {...props}
    />
  )
}

export { Textarea }

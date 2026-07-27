"use client"

import { useTheme } from 'next-themes'
import { Toaster as Sonner, ToasterProps } from 'sonner'

export function Toaster({ ...props }: ToasterProps) {
  const { forcedTheme, resolvedTheme } = useTheme()
  const theme = forcedTheme ?? resolvedTheme

  return (
    <Sonner
      theme={theme === 'dark' ? 'dark' : 'light'}
      className='toaster group [&_div[data-content]]:w-full'
      style={
        {
          '--normal-bg': 'var(--popover)',
          '--normal-text': 'var(--popover-foreground)',
          '--normal-border': 'var(--border)',
          '--success-bg': 'var(--success-bg)',
          '--success-text': 'var(--success-fg)',
          '--success-border': 'var(--success-border)',
          '--warning-bg': 'var(--warning-bg)',
          '--warning-text': 'var(--warning-fg)',
          '--warning-border': 'var(--warning-border)',
          '--error-bg': 'var(--danger-bg)',
          '--error-text': 'var(--danger-fg)',
          '--error-border': 'var(--danger-border)',
          '--info-bg': 'var(--info-bg)',
          '--info-text': 'var(--info-fg)',
          '--info-border': 'var(--info-border)',
        } as React.CSSProperties
      }
      {...props}
    />
  )
}

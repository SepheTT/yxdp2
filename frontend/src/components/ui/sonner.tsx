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
          '--normal-bg': '#ffffff',
          '--normal-text': 'rgba(0,0,0,0.95)',
          '--normal-border': 'rgba(0,0,0,0.1)',
        } as React.CSSProperties
      }
      {...props}
    />
  )
}

"use client"

import { ThemeProvider } from "next-themes"

export function AppThemeProvider({ children }: { children: React.ReactNode }) {
  return (
    // Keep the app on the stable light theme until the remaining custom screens are migrated.
    <ThemeProvider attribute="class" defaultTheme="light" enableSystem={false} forcedTheme="light" disableTransitionOnChange>
      {children}
    </ThemeProvider>
  )
}

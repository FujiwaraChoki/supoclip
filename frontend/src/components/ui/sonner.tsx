"use client"

import { useTheme } from "next-themes"
import { Toaster as Sonner, ToasterProps } from "sonner"

const Toaster = ({ ...props }: ToasterProps) => {
  // Marketing pages force light while the saved theme may be dark.
  const { forcedTheme, theme } = useTheme()

  return (
    <Sonner
      theme={(forcedTheme ?? theme ?? "light") as ToasterProps["theme"]}
      className="toaster group"
      // Above the tab bar on phones, which sets this (globals.css).
      mobileOffset={{ bottom: "var(--toast-bottom, 1rem)" }}
      style={
        {
          "--normal-bg": "var(--popover)",
          "--normal-text": "var(--popover-foreground)",
          "--normal-border": "var(--border)",
        } as React.CSSProperties
      }
      {...props}
    />
  )
}

export { Toaster }

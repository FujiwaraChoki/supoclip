import { QueryProvider } from "@/components/query-provider"
import { lazy, Suspense, useEffect } from 'react'
import { createRoot } from 'react-dom/client'
import { NextIntlClientProvider } from 'next-intl'
import { isLocale, negotiateLocale } from '@/i18n/config'
import { loadMessages } from '@/i18n/load-messages'
import { useSession } from '@/lib/auth-client'
import { ThemeProvider } from '@/components/theme-provider'
import { TooltipProvider } from '@/components/ui/tooltip'
import { Toaster } from '@/components/ui/sonner'
import { AppShell } from '@/components/app/app-shell'
import { SignIn } from '@/components/auth/sign-in'
import { SignUp } from '@/components/auth/sign-up'
import { ForgotPassword } from '@/components/auth/forgot-password'
import { ResetPassword } from '@/components/auth/reset-password'
import { usePathname, useRouter } from './navigation'
import '@/app/globals.css'
import { DesktopFrame, DesktopAuth } from './frame'

const Home = lazy(() => import('@/components/home-app'))
const Library = lazy(() => import('@/app/list/page'))
const Task = lazy(() => import('@/app/tasks/[id]/page'))
const Editor = lazy(() => import('@/app/tasks/[id]/edit/page'))
const Settings = lazy(() => import('@/app/settings/page'))
const Agents = lazy(() => import('@/app/settings/api-keys/page'))
const Social = lazy(() => import('@/app/settings/social/page'))
const Creator = lazy(() => import('@/app/settings/creator-program/page'))
const Analytics = lazy(() => import('@/app/analytics/page'))
declare global {
  interface Window {
    workspace: {
      mode: 'hosted' | 'local'
      selfHost: string
      switchMode: () => void
      supports: (path: string) => boolean
      pickVideo: () => void
      onCommand: (callback: (command: string) => void) => () => void
    }
  }
}

const mode = window.workspace.mode

function Workspace() {
  const path = usePathname()
  const router = useRouter()
  const { data, isPending } = useSession()
  useEffect(() => window.workspace.onCommand((command: string) => {
    if (!data?.user) return
    if (command !== 'open') return router.push(command)
    const openVideo = () => window.workspace.pickVideo()
    if (path === '/') return openVideo()
    router.push('/')
    const observer = new MutationObserver(() => {
      if (document.getElementById('video-upload')) {
        observer.disconnect()
        openVideo()
      }
    })
    observer.observe(document.body, { childList: true, subtree: true })
    setTimeout(() => observer.disconnect(), 5000)
  }), [path, data, router])
  const auth = ['/sign-in', '/sign-up', '/forgot-password', '/reset-password'].includes(path)
  useEffect(() => {
    if (!isPending && !data?.user && !auth) {
      const next = path === '/' ? '' : '?' + new URLSearchParams({ next: path + location.search })
      router.replace('/sign-in' + next)
    }
  }, [isPending, data, auth, path, router])
  if (auth) return <DesktopAuth mode={mode}>
    {path === '/sign-up' ? <SignUp /> : path === '/forgot-password' ? <ForgotPassword /> :
      path === '/reset-password' ? <ResetPassword /> : <SignIn />}
  </DesktopAuth>
  if (!data?.user) return <progress aria-label="SupoClip" />
  if (path === '/') return <Home />
  const Page = path === '/list' ? Library : path === '/settings' ? Settings :
    path === '/settings/api-keys' ? Agents : path === '/settings/social' ? Social :
    path === '/settings/creator-program' ? Creator : path === '/analytics' ? Analytics : path.endsWith('/edit') ? Editor : Task
  return <AppShell><Page key={path} /></AppShell>
}

const saved = localStorage.getItem('language')
const locale = isLocale(saved) ? saved : negotiateLocale(navigator.languages.join(','))
document.documentElement.lang = locale
loadMessages(locale).then(messages => {
  createRoot(document.getElementById('root')!).render(
    <ThemeProvider><QueryProvider>
      <NextIntlClientProvider locale={locale} messages={messages}>
        <TooltipProvider>
          <DesktopFrame mode={mode}>
            <Suspense fallback={<progress aria-label="SupoClip" />}><Workspace /></Suspense>
          </DesktopFrame>
          <Toaster />
        </TooltipProvider>
      </NextIntlClientProvider>
    </QueryProvider></ThemeProvider>
  )
})

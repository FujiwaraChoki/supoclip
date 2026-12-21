import { forwardRef, useMemo, useSyncExternalStore } from 'react'
import type { AnchorHTMLAttributes, ImgHTMLAttributes } from 'react'

function listen(callback: () => void) {
  window.addEventListener('popstate', callback)
  return () => window.removeEventListener('popstate', callback)
}

function useURL() {
  const url = useSyncExternalStore(listen, () => location.href)
  return useMemo(() => new URL(url), [url])
}

export const usePathname = () => useURL().pathname
export const useSearchParams = () => useURL().searchParams
export function useParams() {
  const path = usePathname()
  return useMemo(() => ({ id: path.split('/')[2] }), [path])
}

function navigate(href: string, replace = false, options?: { scroll?: boolean }) {
  const url = new URL(href, location.href)
  if (url.origin !== location.origin || !window.workspace.supports(url.pathname)) {
    location.assign(url.href)
    return
  }
  history[replace ? 'replaceState' : 'pushState'](null, '', url)
  window.dispatchEvent(new PopStateEvent('popstate'))
  if (options?.scroll !== false) document.querySelector('.dsk-scroll')?.scrollTo(0, 0)
}

const router = {
  push: (href: string, options?: { scroll?: boolean }) => navigate(href, false, options),
  replace: (href: string, options?: { scroll?: boolean }) => navigate(href, true, options),
  refresh: () => location.reload(),
  back: () => history.back(),
  forward: () => history.forward(),
  prefetch: () => {},
}
export const useRouter = () => router
export async function setUserLocale(locale: string) {
  localStorage.setItem('language', locale)
}

type LinkProps = AnchorHTMLAttributes<HTMLAnchorElement> & {
  href: string; prefetch?: boolean; replace?: boolean; scroll?: boolean
}
export const Link = forwardRef<HTMLAnchorElement, LinkProps>(function Link(
  { href, prefetch, replace, scroll, onClick, ...props }, ref
) {
  return <a {...props} ref={ref} href={href} onClick={event => {
    onClick?.(event)
    if (event.defaultPrevented || event.button || event.metaKey || event.ctrlKey ||
        event.shiftKey || event.altKey || props.target || props.download) return
    event.preventDefault()
    navigate(href, replace, { scroll })
  }} />
})

type ImageProps = ImgHTMLAttributes<HTMLImageElement> & {
  fill?: boolean; priority?: boolean; unoptimized?: boolean; quality?: number
}
export function Image({ fill, priority, unoptimized, quality, style, ...props }: ImageProps) {
  return <img {...props} loading={priority ? 'eager' : props.loading}
    style={fill ? { position: 'absolute', inset: 0, width: '100%', height: '100%', ...style } : style} />
}

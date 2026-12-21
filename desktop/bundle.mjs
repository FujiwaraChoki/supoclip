import path from 'node:path'
import { createRequire } from 'node:module'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { cpSync } from 'node:fs'

const desktop = path.dirname(fileURLToPath(import.meta.url))
const frontend = path.resolve(desktop, '../frontend')
const renderer = path.join(desktop, 'renderer')
const client = path.join(desktop, 'client')
const requireWeb = createRequire(path.join(frontend, 'package.json'))
const { build } = await import(pathToFileURL(requireWeb.resolve('vite')))
const tailwind = requireWeb('@tailwindcss/postcss')

// Resolve shared components using the web app's frozen dependency graph.
process.chdir(frontend)
await build({
  root: renderer,
  configFile: false,
  envFile: false,
  publicDir: false,
  base: '/',
  esbuild: { jsx: 'automatic' },
  resolve: {
    alias: {
      'next/navigation': path.join(renderer, 'navigation.tsx'),
      'next/link': path.join(renderer, 'link.ts'),
      'next/image': path.join(renderer, 'image.ts'),
      '@/i18n/actions': path.join(renderer, 'navigation.tsx'),
      '@': path.join(frontend, 'src'),
    },
  },
  plugins: [{
    name: 'desktop-shared-dependencies',
    enforce: 'pre',
    resolveId(source, importer) {
      if (importer?.startsWith(renderer) && /^(react|react-dom|lucide-react|next-intl)(\/|$)/.test(source)) {
        return this.resolve(source, path.join(frontend, 'src/app/layout.tsx'), { skipSelf: true })
      }
    },
  }],
  css: { postcss: { plugins: [tailwind({ base: frontend })] } },
  define: {
    'process.env.NEXT_PUBLIC_SELF_HOST': 'window.workspace.selfHost',
    'process.env.NEXT_PUBLIC_APP_URL': 'window.location.origin',
  },
  build: { outDir: client, target: 'chrome140', emptyOutDir: true, reportCompressedSize: false },
})
for (const item of ['logo.png', 'billing', 'tours', 'discord-mark.svg']) {
  cpSync(path.join(frontend, 'public', item), path.join(client, item), { recursive: true })
}

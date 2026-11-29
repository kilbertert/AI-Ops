import type { EntryKey } from './lib/manage'
import type { StudioTarget } from './components/aiops-agent-studio'
import { useCallback, useEffect, useState } from 'react'
import AgentStudio from './components/aiops-agent-studio'
import EnvironmentManagement from './components/aiops-environments'
import { LiquidGlassDefs } from './components/liquid-glass'

type PrimaryPage = 'environments' | 'studio'

function readRouteFromLocation(): { page: PrimaryPage; target: StudioTarget | null } {
  if (typeof window === 'undefined') return { page: 'environments', target: null }
  const pathname = window.location.pathname || ''
  if (pathname.startsWith('/aiops/studio')) {
    const params = new URLSearchParams(window.location.search)
    const entryRaw = params.get('entry')
    const entry: EntryKey | undefined =
      entryRaw === 'operator' || entryRaw === 'consumer' ? entryRaw : undefined
    const target: StudioTarget = {
      environment: params.get('environment') || undefined,
      tenantId: params.get('tenant') || undefined,
      appId: params.get('app') || undefined,
      entry,
    }
    const hasAny = Boolean(target.environment || target.tenantId || target.appId || target.entry)
    return { page: 'studio', target: hasAny ? target : null }
  }
  return { page: 'environments', target: null }
}

function buildStudioUrl(target?: StudioTarget | null): string {
  const params = new URLSearchParams()
  if (target?.environment) params.set('environment', target.environment)
  if (target?.tenantId) params.set('tenant', target.tenantId)
  if (target?.appId) params.set('app', target.appId)
  if (target?.entry) params.set('entry', target.entry)
  const qs = params.toString()
  return qs ? `/aiops/studio?${qs}` : '/aiops/studio'
}

export default function App() {
  const [route, setRoute] = useState<{ page: PrimaryPage; target: StudioTarget | null }>(
    readRouteFromLocation,
  )

  const navigate = useCallback((page: PrimaryPage, target: StudioTarget | null = null) => {
    setRoute({ page, target })
    if (typeof window !== 'undefined' && window.history?.pushState) {
      const nextUrl = page === 'studio' ? buildStudioUrl(target) : '/aiops/environments'
      try {
        window.history.pushState(null, '', nextUrl)
      } catch {
        // 忽略受限测试环境下的 history 路径写回限制。
      }
    }
  }, [])

  useEffect(() => {
    if (typeof window === 'undefined') return
    const onPopState = () => setRoute(readRouteFromLocation())
    window.addEventListener('popstate', onPopState)
    return () => window.removeEventListener('popstate', onPopState)
  }, [])

  return (
    <div className="aiops-ambient-shell flex min-h-screen flex-col">
      <LiquidGlassDefs />
      <header className="aiops-glass-toolbar sticky top-0 z-20 border-x-0 border-t-0">
        <div className="mx-auto flex max-w-[1380px] flex-wrap items-center justify-between gap-4 px-6 py-3">
          <div className="flex flex-wrap items-center gap-3">
            <span className="inline-flex size-7 items-center justify-center rounded-lg bg-state-accent-solid system-xs-semibold text-white shadow-xs">
              A
            </span>
            <span className="system-md-semibold text-text-primary">AI-Ops 管理工作台</span>
            <nav
              aria-label="主工作台导航"
              className="aiops-glass-pill inline-flex items-center gap-1 rounded-full p-1"
            >
              <button
                type="button"
                aria-current={route.page === 'environments' ? 'page' : undefined}
                onClick={() => navigate('environments')}
                className={`cursor-pointer rounded-full px-3 py-1 system-xs-semibold transition-colors ${
                  route.page === 'environments'
                    ? 'bg-state-accent-hover text-text-accent shadow-xs'
                    : 'text-text-secondary hover:bg-components-panel-on-panel-item-bg-hover hover:text-text-primary'
                }`}
              >
                环境与租户
              </button>
              <button
                type="button"
                aria-current={route.page === 'studio' ? 'page' : undefined}
                onClick={() => navigate('studio', null)}
                className={`cursor-pointer rounded-full px-3 py-1 system-xs-semibold transition-colors ${
                  route.page === 'studio'
                    ? 'bg-state-accent-hover text-text-accent shadow-xs'
                    : 'text-text-secondary hover:bg-components-panel-on-panel-item-bg-hover hover:text-text-primary'
                }`}
              >
                智能体工作台
              </button>
            </nav>
          </div>
          <nav aria-label="控制台导航" className="flex items-center gap-3">
            <a
              href="/datasets"
              className="rounded-full px-3 py-1.5 system-sm-medium text-text-secondary transition-colors hover:bg-components-panel-on-panel-item-bg-hover hover:text-text-primary"
            >
              知识库
            </a>
            <a
              href="/apps"
              className="rounded-full border border-divider-deep bg-components-panel-bg px-3.5 py-1.5 system-sm-medium text-text-primary transition-colors hover:bg-components-panel-on-panel-item-bg-hover"
            >
              返回 Dify 控制台
            </a>
          </nav>
        </div>
      </header>
      <main className="relative z-10 flex-1">
        {route.page === 'studio' ? (
          <AgentStudio
            initialTarget={route.target}
            onClearTarget={() => navigate('studio', null)}
          />
        ) : (
          <EnvironmentManagement
            onOpenStudio={(target) => navigate('studio', target)}
          />
        )}
      </main>
    </div>
  )
}

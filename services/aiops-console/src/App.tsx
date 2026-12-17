import { logoutConsole, manage, type EntryKey } from './lib/manage'
import type { StudioTarget } from './components/aiops-agent-studio'
import { useCallback, useEffect, useState } from 'react'
import AgentStudio from './components/aiops-agent-studio'
import EnvironmentManagement from './components/aiops-environments'

type PrimaryPage = 'environments' | 'studio'
type ThemeMode = 'light' | 'dark'

const THEME_STORAGE_KEY = 'aiops-console-theme'

function readInitialTheme(): ThemeMode {
  if (typeof window !== 'undefined') {
    try {
      const stored = window.localStorage.getItem(THEME_STORAGE_KEY)
      if (stored === 'dark' || stored === 'light') return stored
    } catch {
      // 忽略受限环境下的 localStorage 读取限制。
    }
  }
  if (typeof document === 'undefined') return 'light'
  return document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light'
}

function readRouteFromLocation(): { page: PrimaryPage; target: StudioTarget | null } {
  if (typeof window === 'undefined') return { page: 'studio', target: null }
  if (window.location.pathname.startsWith('/aiops/environments')) {
    return { page: 'environments', target: null }
  }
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

function buildStudioUrl(target?: StudioTarget | null): string {
  const params = new URLSearchParams()
  if (target?.environment) params.set('environment', target.environment)
  if (target?.tenantId) params.set('tenant', target.tenantId)
  if (target?.appId) params.set('app', target.appId)
  if (target?.entry) params.set('entry', target.entry)
  const qs = params.toString()
  return qs ? `/aiops/studio?${qs}` : '/aiops/studio'
}

function AiOpsEmblem() {
  return (
    <span
      aria-hidden="true"
      className="inline-flex size-9 shrink-0 items-center justify-center rounded-[12px] bg-md-primary-container text-md-on-primary-container"
    >
      <svg
        width="20"
        height="20"
        viewBox="0 0 24 24"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
      >
        <path
          d="M12 3.25L19.5 7.58V16.42L12 20.75L4.5 16.42V7.58L12 3.25Z"
          stroke="currentColor"
          strokeWidth="1.75"
          strokeLinejoin="round"
        />
        <path
          d="M12 7.5L15.9 9.75V14.25L12 16.5L8.1 14.25V9.75L12 7.5Z"
          fill="currentColor"
          fillOpacity="0.22"
          stroke="currentColor"
          strokeWidth="1.5"
          strokeLinejoin="round"
        />
        <circle cx="12" cy="12" r="2" fill="currentColor" />
      </svg>
    </span>
  )
}

export default function App() {
  const [route, setRoute] = useState<{ page: PrimaryPage; target: StudioTarget | null }>(
    readRouteFromLocation,
  )

  const [canManageEnvironments, setCanManageEnvironments] = useState<boolean | null>(null)
  const [platformAccount, setPlatformAccount] = useState<boolean | null>(null)
  const [activeWorkspaceId, setActiveWorkspaceId] = useState<string | null>(null)
  const [knowledgeError, setKnowledgeError] = useState('')
  const [openingRawContainer, setOpeningRawContainer] = useState(false)
  const [loggingOut, setLoggingOut] = useState(false)
  const [scrolled, setScrolled] = useState(false)
  const [theme, setTheme] = useState<ThemeMode>(readInitialTheme)

  useEffect(() => {
    if (typeof document === 'undefined') return
    document.documentElement.dataset.theme = theme
    const metaTheme = document.querySelector<HTMLMetaElement>('meta[name="theme-color"]')
    if (metaTheme) {
      metaTheme.content = theme === 'dark' ? '#111318' : '#f8f9fc'
    }
  }, [theme])

  useEffect(() => {
    if (typeof window === 'undefined') return
    const target = window
    const onScroll = () => setScrolled(target.scrollY > 4)
    onScroll()
    target.addEventListener('scroll', onScroll, { passive: true })
    return () => target.removeEventListener('scroll', onScroll)
  }, [])

  useEffect(() => {
    let active = true
    manage('environments', {}).then(
      () => { if (active) setCanManageEnvironments(true) },
      () => { if (active) setCanManageEnvironments(false) },
    )
    return () => { active = false }
  }, [])

  useEffect(() => {
    if (route.page !== 'environments' || platformAccount !== null) return
    let active = true
    manage('studio-apps', {}).then(
      (result) => { if (active) setPlatformAccount(result.platform_account === true) },
      () => { if (active) setPlatformAccount(false) },
    )
    return () => { active = false }
  }, [route.page, platformAccount])

  async function openKnowledge() {
    setKnowledgeError('')
    try {
      if (activeWorkspaceId) {
        await manage('workspace', { workspace_id: activeWorkspaceId })
        window.location.assign('/__aiops/knowledge-open?workspace=' + encodeURIComponent(activeWorkspaceId))
      } else {
        window.location.assign('/datasets')
      }
    } catch (error) {
      setKnowledgeError(error instanceof Error ? error.message : '切换知识库工作区失败')
    }
  }

  async function openRawContainer() {
    setKnowledgeError('')
    setOpeningRawContainer(true)
    try {
      if (activeWorkspaceId) {
        await manage('workspace', { workspace_id: activeWorkspaceId })
      }
      window.location.assign('/apps?raw=1')
    } catch (error) {
      setKnowledgeError(error instanceof Error ? error.message : '切换排障工作区失败')
    } finally {
      setOpeningRawContainer(false)
    }
  }

  async function handleLogout() {
    setKnowledgeError('')
    setLoggingOut(true)
    try {
      await logoutConsole()
    } catch (error) {
      setKnowledgeError(error instanceof Error ? error.message : '退出登录失败')
    } finally {
      setLoggingOut(false)
    }
  }

  const navigate = useCallback((page: PrimaryPage, target: StudioTarget | null = null) => {
    setKnowledgeError('')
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

  const openEnvironmentDirectory = useCallback(() => navigate('environments'), [navigate])
  const toggleTheme = useCallback(() => {
    setTheme((prev) => {
      const next: ThemeMode = prev === 'dark' ? 'light' : 'dark'
      if (typeof window !== 'undefined') {
        try {
          window.localStorage.setItem(THEME_STORAGE_KEY, next)
        } catch {
          // 忽略受限环境下的 localStorage 写入限制。
        }
      }
      return next
    })
  }, [])

  return (
    <div className="flex min-h-screen flex-col bg-md-surface text-md-on-surface">
      <header
        className={`sticky top-0 z-20 min-h-16 border-b transition-colors duration-200 md:h-16 ${
          scrolled
            ? 'border-md-outline-variant/60 bg-md-surface-container'
            : 'border-transparent bg-md-surface'
        }`}
      >
        <div className="mx-auto flex h-full min-h-16 max-w-[1440px] flex-wrap items-center justify-between gap-x-4 gap-y-2 px-6 py-2 md:flex-nowrap md:py-0">
          <div className="flex flex-wrap items-center gap-4">
            <div className="flex items-center gap-3">
              <AiOpsEmblem />
              <span className="md-title-medium text-md-on-surface">AI-Ops 管理工作台</span>
            </div>
            <nav
              aria-label="主工作台导航"
              className="inline-flex items-center gap-1 rounded-full bg-md-surface-container-low p-1"
            >
              {(canManageEnvironments || (canManageEnvironments === null && route.page === 'environments')) && (
                <button
                  type="button"
                  aria-current={route.page === 'environments' ? 'page' : undefined}
                  onClick={() => navigate('environments')}
                  className={`md-state-layer md-focus-ring inline-flex h-9 cursor-pointer items-center gap-2 rounded-full px-4 md-label-large transition-colors duration-150 ${
                    route.page === 'environments'
                      ? 'bg-md-secondary-container text-md-on-secondary-container shadow-md-0'
                      : 'text-md-on-surface-variant hover:bg-md-on-surface/[0.06] hover:text-md-on-surface'
                  }`}
                >
                  <span aria-hidden="true" className="i-ri-server-line size-4 shrink-0" />
                  环境与租户
                </button>
              )}
              <button
                type="button"
                aria-current={route.page === 'studio' ? 'page' : undefined}
                onClick={() => navigate('studio', null)}
                className={`md-state-layer md-focus-ring inline-flex h-9 cursor-pointer items-center gap-2 rounded-full px-4 md-label-large transition-colors duration-150 ${
                  route.page === 'studio'
                    ? 'bg-md-secondary-container text-md-on-secondary-container shadow-md-0'
                    : 'text-md-on-surface-variant hover:bg-md-on-surface/[0.06] hover:text-md-on-surface'
                }`}
              >
                <span aria-hidden="true" className="i-ri-robot-2-line size-4 shrink-0" />
                智能体工作台
              </button>
            </nav>
          </div>
          <nav aria-label="控制台导航" className="flex items-center gap-2">
            <button
              type="button"
              aria-label="切换深浅色主题"
              aria-pressed={theme === 'dark'}
              title={theme === 'dark' ? '当前：深色模式（点击切换为浅色）' : '当前：浅色模式（点击切换为深色）'}
              onClick={toggleTheme}
              className="md-state-layer md-focus-ring inline-flex size-9 shrink-0 cursor-pointer items-center justify-center rounded-full text-md-on-surface-variant transition-colors hover:bg-md-surface-container-high hover:text-md-on-surface"
            >
              <span
                aria-hidden="true"
                className={theme === 'dark' ? 'i-ri-sun-line size-[18px]' : 'i-ri-moon-line size-[18px]'}
              />
            </button>
            <button
              type="button"
              onClick={openKnowledge}
              className="md-state-layer md-focus-ring inline-flex h-9 cursor-pointer items-center gap-1.5 rounded-full px-3.5 md-label-large text-md-on-surface-variant transition-colors hover:bg-md-secondary-container/60 hover:text-md-on-secondary-container"
            >
              <span aria-hidden="true" className="i-ri-book-2-line size-4 shrink-0" />
              知识库
            </button>
            {platformAccount && (
              <a
                href="/apps?raw=1"
                aria-disabled={openingRawContainer || undefined}
                onClick={(event) => {
                  if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
                  event.preventDefault()
                  if (!openingRawContainer) void openRawContainer()
                }}
                className="md-state-layer md-focus-ring inline-flex items-center gap-1.5 rounded-full border border-md-outline-variant bg-md-surface-container-lowest px-3.5 py-1.5 md-label-medium text-md-on-surface-variant transition-colors hover:border-md-outline hover:text-md-on-surface aria-disabled:cursor-not-allowed aria-disabled:opacity-50"
              >
                <span aria-hidden="true" className="i-ri-terminal-box-line size-3.5 shrink-0" />
                底层容器排障
              </a>
            )}
            <button
              type="button"
              disabled={loggingOut}
              onClick={handleLogout}
              className="md-state-layer md-focus-ring inline-flex h-9 cursor-pointer items-center gap-1.5 rounded-full px-3.5 md-label-large text-md-on-surface-variant transition-colors hover:bg-md-error-container/60 hover:text-md-on-error-container disabled:cursor-not-allowed disabled:opacity-50"
            >
              <span aria-hidden="true" className="i-ri-logout-box-r-line size-4 shrink-0" />
              {loggingOut ? '退出中…' : '退出登录'}
            </button>
          </nav>
        </div>
      </header>
      <main className="flex-1">
        {knowledgeError && (
          <div className="mx-auto mt-4 max-w-[1440px] px-6">
            <div
              role="alert"
              className="flex items-center gap-2.5 rounded-[16px] bg-md-error-container px-4 py-3 md-body-medium text-md-on-error-container"
            >
              <span aria-hidden="true" className="i-ri-error-warning-line size-5 shrink-0 text-md-error" />
              <span className="min-w-0 flex-1">{knowledgeError}</span>
            </div>
          </div>
        )}
        {route.page === 'studio' ? (
          <AgentStudio
            onPlatformDetected={setPlatformAccount}
            onActiveWorkspaceChange={setActiveWorkspaceId}
            onDirectoryRecovery={canManageEnvironments ? openEnvironmentDirectory : undefined}
            initialTarget={route.target}
            onClearTarget={() => navigate('studio', null)}
          />
        ) : (
          <EnvironmentManagement
            canOpenRawContainer={platformAccount === true}
            onOpenStudio={(target) => navigate('studio', target)}
          />
        )}
      </main>
    </div>
  )
}

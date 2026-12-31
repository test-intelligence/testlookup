import './polyfills' // Must run before any other import that may call crypto.randomUUID
import React from 'react'
import ReactDOM from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import { Toaster } from 'react-hot-toast'
import { SWRConfig } from 'swr'
import App from './App'
import { ErrorBoundary } from './components/ErrorBoundary'
import { installGlobalErrorHandlers, setReportContext, setTelemetrySuppressed } from './utils/errorReporting'
import { recentFailedRequestIds } from './services/apiErrorsCore'
import './index.css'
import './store/themeStore' // Apply saved theme on load (before first paint)
import { useAuthStore } from './store/authStore'
import { APP_SWR_CONFIG } from './config/swrConfig'
import { SwrMutateBridge } from './components/SwrMutateBridge'

function SessionCacheBoundary() {
  const generation = useAuthStore((state) => state.cacheGeneration)
  return (
    <SWRConfig key={generation} value={{ ...APP_SWR_CONFIG, provider: () => new Map() }}>
      <SwrMutateBridge />
      <App />
    </SWRConfig>
  )
}

// Install window.onerror + unhandledrejection listeners before anything renders
installGlobalErrorHandlers()
// The public read-only demo refuses telemetry like every other write, so a demo
// session sends none. Wired here, where both modules are already imported: an
// import between them splits the reporter into an eager chunk of its own.
setTelemetrySuppressed(() => useAuthStore.getState().demoSession)
// An error report carries the ids of the last failed API requests, so it can be joined to their server logs.
setReportContext(() => {
  const ids = recentFailedRequestIds()
  return ids.length ? { recent_request_ids: ids } : {}
})

const rootElement = document.getElementById('root');
if (!rootElement) throw new Error('Failed to find the root element');
ReactDOM.createRoot(rootElement).render(
  <React.StrictMode>
    <ErrorBoundary>
      <BrowserRouter>
        <SessionCacheBoundary />
        <Toaster
          position="top-right"
          toastOptions={{
            duration: 4000,
            // W29a UIX-13: the toast follows the theme (it was a dark-slate toast in every theme, Lab and Paper included).
            style: { background: 'var(--color-bg-card)', color: 'var(--color-text)', border: '1px solid var(--color-border-light)' },
          }}
        />
      </BrowserRouter>
    </ErrorBoundary>
  </React.StrictMode>
)

// D-0019: one account per browser profile. The cross-tab listeners (and the note saying why a tab reloaded) load
// after the first render, off the eager bundle; the write guard is already in the auth store.
void import('./store/authCrossTab').then(({ installAuthCrossTab }) => installAuthCrossTab())

// What is only shown when something has failed is not in the eager bundle either: the sentences a failed request
// reads as (issue 983) and the banner for a service that is down. Both load here, after the first render, so they
// are there before anything fails; `api.ts` and `AppLayout` fetch them themselves if something fails sooner.
void import('./services/apiErrors')
void import('./components/layout/DegradedBanner')

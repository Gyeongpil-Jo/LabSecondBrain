import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { RouterProvider } from 'react-router/dom'
import { applyLanguage, applyTheme, watchSystemTheme } from '@/lib/store'
import { bindNavigation } from '@/nav'
import { createAppRouter } from '@/router'
import '@/styles/index.css'

/** 06 2.3: 30 s stale time, no refetch on focus. api/client.ts already retries a GET once on client_network. */
const STALE_TIME_MS = 30_000

const queryClient = new QueryClient({
  defaultOptions: {
    queries: { staleTime: STALE_TIME_MS, refetchOnWindowFocus: false, retry: false },
    mutations: { retry: false },
  },
})

// The CSP forbids an inline script in index.html, so the theme is set here before the first render (06 2.5).
applyTheme()
applyLanguage()
watchSystemTheme()

const router = createAppRouter()
bindNavigation(router)

const rootElement = document.getElementById('root')
if (rootElement === null) {
  throw new Error('Missing #root element in index.html')
}

createRoot(rootElement).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  </StrictMode>,
)

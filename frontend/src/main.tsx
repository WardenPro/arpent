import { QueryCache, QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router'
import { App } from './App'
import { ApiError } from './api/client'
import { listenForInstall } from './lib/install'
import { applyTheme, readTheme } from './lib/theme'
import '@fontsource-variable/inter'
import './styles.css'

applyTheme(readTheme())
listenForInstall()

// The service worker shows push notifications (public/sw.js); registered at
// start so the installed app has it too, not only once push is switched on.
if ('serviceWorker' in navigator) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/sw.js').catch(() => undefined)
  })
}

const queryClient: QueryClient = new QueryClient({
  // A 401 on any request means the session ended (expired, revoked, logged
  // out in another tab): drop to the login page instead of an error per block.
  queryCache: new QueryCache({
    onError: (error) => {
      if (error instanceof ApiError && error.status === 401) queryClient.setQueryData(['me'], null)
    },
  }),
  defaultOptions: {
    queries: {
      // The cache changes when the indexer runs, not every second.
      staleTime: 60_000,
      // A 4xx will not fix itself; retrying only delays the error page.
      retry: (count, error) => !(error instanceof ApiError && error.status < 500) && count < 2,
      refetchOnWindowFocus: false,
    },
  },
})

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <App />
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
)

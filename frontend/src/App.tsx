import { useMemo, useState } from 'react'
import { Navigate, Route, Routes, useLocation } from 'react-router'
import { useMe } from './api/account'
import type { Me } from './api/client'
import { useKeepPushKey } from './api/push'
import { InstallBanner } from './components/InstallBanner'
import { Skeleton, SkeletonGroup } from './components/Skeleton'
import { Sidebar } from './components/Sidebar'
import { AdminPage } from './features/admin/AdminPage'
import { AgentsPage } from './features/agents/AgentsPage'
import { DocumentsPage } from './features/documents/DocumentsPage'
import { ComparePage } from './features/favorites/ComparePage'
import { FavoritesPage } from './features/favorites/FavoritesPage'
import { NotificationsPage } from './features/notifications/NotificationsPage'
import { InvitePage } from './features/auth/InvitePage'
import { ResetPage } from './features/auth/ResetPage'
import { AccountPage } from './features/account/AccountPage'
import { ChatPage } from './features/chat/ChatPage'
import { HomePage } from './features/home/HomePage'
import { LoginPage } from './features/auth/LoginPage'
import { ExplorerPage } from './features/listings/ExplorerPage'
import { ListingPage } from './features/listings/ListingPage'
import { MapPage } from './features/map/MapPage'
import { PricingPage } from './features/pricing/PricingPage'
import { NotFound } from './pages/Placeholder'
import { narrowScreen } from './lib/screen'
import { ShellContext } from './lib/shell'

/** Signed out: only the login and the invite pages exist. */
export function App() {
  const me = useMe()
  if (me.isPending) return <ShellSkeleton />
  if (me.isError) {
    return (
      <div role="alert" className="mx-auto max-w-md px-8 py-16 text-center">
        <p className="font-medium">Le serveur ne répond pas.</p>
        <button
          type="button"
          onClick={() => void me.refetch()}
          className="mt-3 text-accent-fg hover:underline"
        >
          Réessayer
        </button>
      </div>
    )
  }
  if (!me.data) {
    return (
      <Routes>
        <Route path="/invitation/:token" element={<InvitePage />} />
        <Route path="/reinitialiser/:token" element={<ResetPage />} />
        <Route path="*" element={<LoginPage />} />
      </Routes>
    )
  }
  return <Shell me={me.data} />
}

/** The app while the session is checked: the rail and the page, as grey blocks. */
function ShellSkeleton() {
  return (
    <SkeletonGroup label="Chargement de l’application…" className="flex h-full">
      <div className="hidden w-60 shrink-0 flex-col gap-5 border-r border-line bg-panel px-2 py-3 md:flex">
        <Skeleton className="mx-2 h-4 w-16" />
        <div className="space-y-1.5">
          {[0, 1, 2, 3, 4].map((i) => (
            <Skeleton key={i} className="h-7 w-full" />
          ))}
        </div>
        <div className="space-y-2.5 px-2">
          <Skeleton className="h-3 w-24" />
          {[0, 1, 2].map((i) => (
            <Skeleton key={i} className="h-3.5 w-4/5" />
          ))}
        </div>
      </div>
      <div className="min-w-0 flex-1 px-6 py-10">
        <Skeleton className="h-7 w-56" />
        <Skeleton className="mt-3 h-4 w-2/3" />
        <Skeleton className="mt-8 h-14 w-full" />
        <div className="mt-6 grid gap-4 md:grid-cols-2">
          <Skeleton className="h-32" />
          <Skeleton className="h-32" />
        </div>
      </div>
    </SkeletonGroup>
  )
}

function Shell({ me }: { me: Me }) {
  useKeepPushKey()
  const [collapsed, setCollapsed] = useState(true)
  // On phones, close the drawer after navigation.
  const location = useLocation()
  const [seen, setSeen] = useState(location.key)
  if (seen !== location.key) {
    setSeen(location.key)
    if (narrowScreen()) setCollapsed(true)
  }
  const controls = useMemo(() => ({ foldRail: () => setCollapsed(true) }), [])
  return (
    <div className="flex h-full">
      <div className="sidebar-frame" data-collapsed={collapsed}>
        <Sidebar me={me} collapsed={collapsed} onToggle={() => setCollapsed(!collapsed)} />
      </div>
      <main className="@container/workspace min-w-0 flex-1 overflow-y-auto">
        <ShellContext.Provider value={controls}>
          <Routes>
            <Route path="/" element={<HomePage me={me} />} />
            <Route path="/annonces" element={<ExplorerPage />} />
            <Route path="/annonces/:id" element={<ListingPage />} />
            <Route path="/carte" element={<MapPage />} />
            <Route path="/agents" element={<AgentsPage />} />
            <Route path="/documents" element={<DocumentsPage />} />
            <Route path="/favoris" element={<FavoritesPage />} />
            <Route path="/favoris/comparer" element={<ComparePage />} />
            <Route path="/notifications" element={<NotificationsPage />} />
            <Route path="/tarifs" element={<PricingPage plan={me.plan} />} />
            <Route path="/compte" element={<AccountPage me={me} />} />
            {/* A member who types /admin gets « introuvable », as the API answers 403. */}
            {me.is_admin && <Route path="/admin" element={<AdminPage me={me} />} />}
            <Route path="/chat" element={<ChatPage />} />
            <Route path="/chat/:id" element={<ChatPage />} />
            {/* Where a fresh account lands: the invite page unmounts as soon as the
              session exists, so it cannot navigate there itself. */}
            <Route path="/invitation/:token" element={<Navigate to="/annonces" replace />} />
            {/* Same after a reset: the new session replaces the reset page. */}
            <Route path="/reinitialiser/:token" element={<Navigate to="/compte" replace />} />
            <Route path="*" element={<NotFound />} />
          </Routes>
        </ShellContext.Provider>
      </main>
      <InstallBanner />
    </div>
  )
}

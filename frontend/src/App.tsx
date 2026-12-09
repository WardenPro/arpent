import { useState } from 'react'
import { Navigate, Route, Routes } from 'react-router'
import { useMe } from './api/account'
import type { Me } from './api/client'
import { Sidebar } from './components/Sidebar'
import { AdminPage } from './features/admin/AdminPage'
import { AgentsPage } from './features/agents/AgentsPage'
import { DocumentsPage } from './features/documents/DocumentsPage'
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

function narrowScreen(): boolean {
  return typeof window.matchMedia === 'function' && window.matchMedia('(max-width: 767px)').matches
}

/** Signed out: only the login and the invite pages exist. */
export function App() {
  const me = useMe()
  if (me.isPending) return <div aria-busy="true" className="h-full" />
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

function Shell({ me }: { me: Me }) {
  // On a phone the rail would take two thirds of the screen: start folded.
  const [collapsed, setCollapsed] = useState(() => narrowScreen())
  return (
    <div className="flex h-full">
      <Sidebar me={me} collapsed={collapsed} onToggle={() => setCollapsed(!collapsed)} />
      <main className="min-w-0 flex-1 overflow-y-auto">
        <Routes>
          <Route path="/" element={<HomePage me={me} />} />
          <Route path="/annonces" element={<ExplorerPage />} />
          <Route path="/annonces/:id" element={<ListingPage />} />
          <Route path="/carte" element={<MapPage />} />
          <Route path="/agents" element={<AgentsPage />} />
          <Route path="/documents" element={<DocumentsPage />} />
          <Route path="/notifications" element={<NotificationsPage />} />
          <Route path="/tarifs" element={<PricingPage />} />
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
      </main>
    </div>
  )
}

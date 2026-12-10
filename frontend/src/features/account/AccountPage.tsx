import { useState, type FormEvent } from 'react'
import { useChangePassword, useRevokeSession, useSessions } from '../../api/account'
import type { Me, SessionOut } from '../../api/client'
import { Skeleton } from '../../components/Skeleton'
import { browser } from '../../lib/userAgent'
import { Field, FormError, INPUT } from '../auth/AuthLayout'

const MIN_PASSWORD = 10
const WHEN = new Intl.DateTimeFormat('fr-FR', { dateStyle: 'medium', timeStyle: 'short' })
const BUTTON =
  'rounded-md bg-accent-strong px-3 py-2 text-sm font-medium text-white hover:bg-accent-hover disabled:opacity-60'

/** `/compte` — the person's own password and the places they are signed in. */
export function AccountPage({ me }: { me: Me }) {
  return (
    <div className="mx-auto max-w-2xl px-4 pt-14 pb-8 sm:px-8 md:pt-8">
      <h1 className="text-2xl font-semibold tracking-tight">Mon compte</h1>
      <p className="mt-1 text-sm text-muted">
        {me.name} · {me.email}
      </p>
      <PasswordForm />
      <Sessions />
    </div>
  )
}

function PasswordForm() {
  const change = useChangePassword()
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const submit = (e: FormEvent) => {
    e.preventDefault()
    change.mutate(
      { current_password: current, new_password: next },
      {
        onSuccess: () => {
          setCurrent('')
          setNext('')
        },
      },
    )
  }
  return (
    <section aria-labelledby="account-password" className="mt-8">
      <h2 id="account-password" className="text-sm font-semibold text-muted">
        Mot de passe
      </h2>
      <form onSubmit={submit} className="mt-3 space-y-4 rounded-xl border border-line bg-panel p-4">
        <Field label="Mot de passe actuel">
          <input
            type="password"
            autoComplete="current-password"
            required
            maxLength={256}
            value={current}
            onChange={(e) => setCurrent(e.target.value)}
            className={INPUT}
          />
        </Field>
        <Field label={`Nouveau mot de passe (${MIN_PASSWORD} caractères minimum)`}>
          <input
            type="password"
            autoComplete="new-password"
            required
            minLength={MIN_PASSWORD}
            maxLength={256}
            value={next}
            onChange={(e) => setNext(e.target.value)}
            className={INPUT}
          />
        </Field>
        <FormError error={change.error} />
        {change.isSuccess && (
          <p role="status" className="text-sm">
            Mot de passe changé. Vos autres sessions sont fermées.
          </p>
        )}
        <button type="submit" disabled={change.isPending} className={BUTTON}>
          Changer le mot de passe
        </button>
      </form>
    </section>
  )
}

function Sessions() {
  const sessions = useSessions()
  const revoke = useRevokeSession()
  return (
    <section aria-labelledby="account-sessions" className="mt-8">
      <h2 id="account-sessions" className="text-sm font-semibold text-muted">
        Sessions ouvertes
      </h2>
      <p className="mt-1 text-xs text-muted">
        Une session inutilisée pendant 7 jours se ferme d’elle-même.
      </p>
      <ul
        className="mt-3 divide-y divide-line rounded-xl border border-line bg-panel"
        aria-busy={sessions.isPending}
      >
        {sessions.isPending
          ? Array.from({ length: 2 }, (_, i) => <SessionRowSkeleton key={i} />)
          : (sessions.data ?? []).map((s) => (
              <SessionRow key={s.id} s={s} onRevoke={() => revoke.mutate(s.id)} />
            ))}
      </ul>
      <FormError error={revoke.error} />
    </section>
  )
}

/** A session row on its way: the browser's name, the dates, and the close button. */
function SessionRowSkeleton() {
  return (
    <li aria-hidden className="flex animate-pulse flex-wrap items-center gap-x-4 gap-y-1 px-4 py-3">
      <div className="min-w-0 flex-1 space-y-2">
        <Skeleton className="h-3.5 w-1/2" />
        <Skeleton className="h-3 w-3/4" />
      </div>
      <Skeleton className="h-6 w-14" />
    </li>
  )
}

function SessionRow({ s, onRevoke }: { s: SessionOut; onRevoke: () => void }) {
  return (
    <li className="flex flex-wrap items-center gap-x-4 gap-y-1 px-4 py-3">
      <div className="min-w-0 flex-1">
        <p className="truncate text-sm">{browser(s.user_agent)}</p>
        <p className="text-xs text-muted">
          Ouverte le {WHEN.format(new Date(s.created_at * 1000))} · vue le{' '}
          {WHEN.format(new Date(s.last_seen_at * 1000))}
        </p>
      </div>
      {s.current ? (
        <span className="text-xs text-muted">Cette session</span>
      ) : (
        <button
          type="button"
          onClick={onRevoke}
          className="rounded-md border border-line px-2 py-1 text-xs hover:bg-panel-hover"
        >
          Fermer
        </button>
      )}
    </li>
  )
}

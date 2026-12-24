import { KeyRound, Trash2, UserPlus } from 'lucide-react'
import { useState } from 'react'
import {
  useAdminUsers,
  useDeleteUser,
  useEditUser,
  usePendingInvites,
  useRevokeInvite,
} from '../../api/admin'
import type { AdminUser, Me } from '../../api/client'
import { InviteDialog } from '../../components/AccountMenu'
import { Skeleton } from '../../components/Skeleton'
import { BrightDataPanel } from './BrightDataPanel'
import { QuotaDialog } from './QuotaDialog'
import { ResetLinkDialog } from './ResetLinkDialog'
import { ServicePanel } from './ServicePanel'
import { SpendPanel } from './SpendPanel'

const DAY = new Intl.DateTimeFormat('fr-FR', { dateStyle: 'medium' })
const USD = new Intl.NumberFormat('fr-FR', { style: 'currency', currency: 'USD' })
const SMALL = 'rounded-md border border-line px-2 py-1.5 text-xs hover:bg-panel-hover'
/** The boxes of a row: the field, its full name, and its short one on a phone. */
const BOXES = [
  ['subscribed', 'Abonné', 'Abonné'],
  ['is_admin', 'Administrateur', 'Admin'],
  ['disabled', 'Désactivé', 'Désactivé'],
] as const

function UserRow({
  user,
  me,
  onQuota,
  onReset,
}: {
  user: AdminUser
  me: Me
  onQuota: () => void
  onReset: () => void
}) {
  const edit = useEditUser()
  const remove = useDeleteUser()
  const self = user.id === me.id
  const month = user.month
  return (
    // On a phone the row is a block: five columns do not fit in 320 px, and a
    // table wider than the screen pushes the page sideways.
    <tr className="border-t border-line align-top max-md:flex max-md:flex-wrap max-md:items-center max-md:gap-x-4 max-md:gap-y-2 max-md:py-3">
      {/* Long addresses wrap: a table wider than a phone zooms the whole page
          out, and its dialogs then open beyond the screen. */}
      <td className="py-2 pr-3 break-all max-md:basis-full max-md:p-0">
        <span className="block">{user.name}</span>
        <span className="block text-xs text-muted">{user.email}</span>
      </td>
      <td className="py-2 pr-3 max-md:flex max-md:basis-full max-md:items-center max-md:gap-3 max-md:p-0">
        <span className="block whitespace-nowrap">
          {month ? `${Math.round(month.percent)} % · ${USD.format(month.spent_usd)}` : '—'}
        </span>
        <button type="button" onClick={onQuota} className={`${SMALL} mt-1 max-md:mt-0`}>
          Quota
        </button>
      </td>
      {BOXES.map(([field, name, short]) => (
        <td key={field} className="py-2 pr-3 max-md:p-0">
          {/* Without the table's header on a phone, the box carries its name. */}
          <label className="inline-flex items-center gap-2 max-md:py-1">
            <input
              type="checkbox"
              // An admin has everything a subscriber has.
              checked={user[field] || (field === 'subscribed' && user.is_admin)}
              // An admin cannot lock themselves out (the API refuses it too).
              disabled={self || edit.isPending || (field === 'subscribed' && user.is_admin)}
              onChange={(e) => edit.mutate({ id: user.id, body: { [field]: e.target.checked } })}
              aria-label={`${name} : ${user.email}`}
            />
            <span aria-hidden="true" className="text-sm md:hidden">
              {short}
            </span>
          </label>
        </td>
      ))}
      <td className="py-2 whitespace-nowrap max-md:ml-auto max-md:p-0">
        {/* Their own password, an admin changes on « Mon compte ». */}
        {!self && !user.disabled && (
          <button
            type="button"
            aria-label={`Lien de réinitialisation pour ${user.email}`}
            onClick={onReset}
            className="rounded-md p-2 text-muted hover:bg-panel-hover hover:text-fg md:p-1"
          >
            <KeyRound size={15} />
          </button>
        )}
        {!self && (
          <button
            type="button"
            aria-label={`Supprimer ${user.email}`}
            onClick={() => {
              const ask = `Supprimer le compte ${user.email} ? Ses conversations, documents et recherches seront effacés.`
              if (window.confirm(ask)) remove.mutate(user.id)
            }}
            className="rounded-md p-2 text-muted hover:bg-panel-hover hover:text-fg md:p-1"
          >
            <Trash2 size={15} />
          </button>
        )}
      </td>
    </tr>
  )
}

/** An account row on its way: a bar where each cell's text, box or button will be. */
function UserRowSkeleton() {
  return (
    <tr aria-hidden className="animate-pulse border-t border-line align-top">
      <td className="py-2 pr-3">
        <Skeleton className="h-3.5 w-2/3" />
        <Skeleton className="mt-1.5 h-3 w-1/2" />
      </td>
      <td className="py-2 pr-3">
        <Skeleton className="h-3.5 w-20" />
        <Skeleton className="mt-1.5 h-6 w-14" />
      </td>
      {BOXES.map(([field]) => (
        <td key={field} className="py-2 pr-3">
          <Skeleton className="size-4" />
        </td>
      ))}
      <td className="py-2">
        <Skeleton className="h-4 w-14" />
      </td>
    </tr>
  )
}

function Users({ me }: { me: Me }) {
  const query = useAdminUsers()
  const users = query.data ?? []
  // By id, so the dialog shows the row as refetched after a save.
  const [quotaOf, setQuotaOf] = useState<string | null>(null)
  const [resetOf, setResetOf] = useState<string | null>(null)
  const editing = users.find((u) => u.id === quotaOf)
  const resetting = users.find((u) => u.id === resetOf)
  return (
    <section aria-labelledby="admin-users" className="mt-8">
      <h2 id="admin-users" className="text-sm font-semibold text-muted">
        Comptes
      </h2>
      {/* `relative`: the visually hidden « Actions » header is positioned, and
          would otherwise escape this scroller and widen the page on a phone. */}
      <div className="relative mt-3 overflow-x-auto rounded-xl border border-line bg-panel px-4">
        <table className="w-full text-left text-sm max-md:block">
          <thead className="text-xs text-muted max-md:hidden">
            <tr>
              <th className="py-2 pr-3 font-medium">Personne</th>
              <th className="py-2 pr-3 font-medium">Ce mois</th>
              <th className="py-2 pr-3 font-medium">Abonné</th>
              <th className="py-2 pr-3 font-medium">Admin</th>
              <th className="py-2 pr-3 font-medium">Désactivé</th>
              <th className="py-2 font-medium">
                <span className="sr-only">Actions</span>
              </th>
            </tr>
          </thead>
          <tbody aria-busy={query.isPending} className="max-md:block">
            {query.isPending
              ? Array.from({ length: 3 }, (_, i) => <UserRowSkeleton key={i} />)
              : users.map((u) => (
                  <UserRow
                    key={u.id}
                    user={u}
                    me={me}
                    onQuota={() => setQuotaOf(u.id)}
                    onReset={() => setResetOf(u.id)}
                  />
                ))}
          </tbody>
        </table>
      </div>
      {editing && <QuotaDialog user={editing} onClose={() => setQuotaOf(null)} />}
      {resetting && <ResetLinkDialog user={resetting} onClose={() => setResetOf(null)} />}
    </section>
  )
}

/** A pending invite on its way: the address, its expiry and the revoke button. */
function InviteRowSkeleton() {
  return (
    <li aria-hidden className="flex animate-pulse items-center gap-3 px-4 py-2">
      <Skeleton className="h-3.5 min-w-0 flex-1" />
      <Skeleton className="h-3 w-28" />
      <Skeleton className="h-6 w-16" />
    </li>
  )
}

function Invites() {
  const query = usePendingInvites()
  const invites = query.data ?? []
  const revoke = useRevokeInvite()
  const [inviting, setInviting] = useState(false)
  return (
    <section aria-labelledby="admin-invites" className="mt-8">
      <div className="flex items-center justify-between">
        <h2 id="admin-invites" className="text-sm font-semibold text-muted">
          Invitations en attente
        </h2>
        <button type="button" onClick={() => setInviting(true)} className={SMALL}>
          <UserPlus size={13} aria-hidden="true" className="mr-1 inline" />
          Inviter un proche
        </button>
      </div>
      {query.isPending ? (
        <ul aria-busy className="mt-3 divide-y divide-line rounded-xl border border-line bg-panel">
          {[0, 1].map((i) => (
            <InviteRowSkeleton key={i} />
          ))}
        </ul>
      ) : invites.length === 0 ? (
        <p className="mt-2 text-sm text-muted">Aucune invitation en attente.</p>
      ) : (
        <ul className="mt-3 divide-y divide-line rounded-xl border border-line bg-panel">
          {invites.map((i) => (
            <li key={i.id} className="flex items-center gap-3 px-4 py-2 text-sm">
              <span className="min-w-0 flex-1 truncate">{i.email ?? 'Lien ouvert'}</span>
              <span className="text-xs text-muted">
                expire le {DAY.format(new Date(i.expires_at * 1000))}
              </span>
              <button type="button" onClick={() => revoke.mutate(i.id)} className={SMALL}>
                Révoquer
              </button>
            </li>
          ))}
        </ul>
      )}
      {inviting && <InviteDialog onClose={() => setInviting(false)} />}
    </section>
  )
}

/** `/admin` : accounts, subscriptions, quotas, invitations, the site's health and BrightData. */
export function AdminPage({ me }: { me: Me }) {
  return (
    <div className="workspace-page admin-page">
      <h1 className="text-2xl font-semibold tracking-tight">Administration</h1>
      <Users me={me} />
      <Invites />
      <ServicePanel />
      <BrightDataPanel />
      <SpendPanel />
    </div>
  )
}

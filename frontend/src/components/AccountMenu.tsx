import { Copy, KeyRound, LogOut, Settings, UserPlus } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router'
import { useCreateInvite, useLogout } from '../api/account'
import type { Me } from '../api/client'
import { Modal } from './Modal'

/** Name, « Mon compte », « Se déconnecter », and for the admin « Inviter un proche » and « Administration ». */
export function AccountMenu({ me }: { me: Me }) {
  const logout = useLogout()
  const [inviting, setInviting] = useState(false)
  return (
    <div className="mt-3 border-t border-line px-2 pt-3">
      <div className="flex items-center gap-2">
        <span
          aria-hidden
          className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-accent-strong text-xs font-semibold text-white"
        >
          {me.name.slice(0, 1).toUpperCase()}
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm">{me.name}</span>
          <span className="block truncate text-xs text-muted">{me.email}</span>
        </span>
        <button
          type="button"
          onClick={() => logout.mutate()}
          aria-label="Se déconnecter"
          className="rounded-md p-1.5 text-muted hover:bg-panel-hover hover:text-fg"
        >
          <LogOut size={15} />
        </button>
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1">
        <Link
          to="/compte"
          className="-my-1 inline-flex items-center gap-1.5 py-1 text-xs text-muted hover:text-fg"
        >
          <KeyRound size={13} aria-hidden="true" /> Mon compte
        </Link>
      </div>
      {me.is_admin && (
        <div className="mt-2 flex items-center gap-3">
          <button
            type="button"
            onClick={() => setInviting(true)}
            className="-my-1 inline-flex items-center gap-1.5 py-1 text-xs text-muted hover:text-fg"
          >
            <UserPlus size={13} /> Inviter un proche
          </button>
          <Link
            to="/admin"
            className="-my-1 inline-flex items-center gap-1.5 py-1 text-xs text-muted hover:text-fg"
          >
            <Settings size={13} aria-hidden="true" /> Administration
          </Link>
        </div>
      )}
      {inviting && <InviteDialog onClose={() => setInviting(false)} />}
    </div>
  )
}

/** A copyable link and its rule (« valable 7 jours… »): invites and reset links. */
export function LinkField({ url, label }: { url: string; label: string }) {
  const [copied, setCopied] = useState(false)
  return (
    <>
      <div className="flex items-center gap-2">
        <input readOnly value={url} aria-label={label} className={INPUT} />
        <button
          type="button"
          aria-label="Copier le lien"
          onClick={() => void navigator.clipboard?.writeText(url).then(() => setCopied(true))}
          className="rounded-md border border-line p-2 hover:bg-panel-hover"
        >
          <Copy size={14} />
        </button>
      </div>
      {copied && <p role="status">Lien copié.</p>}
    </>
  )
}

export function InviteDialog({ onClose }: { onClose: () => void }) {
  const create = useCreateInvite()
  const [email, setEmail] = useState('')
  const url = create.data?.url
  return (
    <Modal title="Inviter un proche" onClose={onClose}>
      {url ? (
        <div className="space-y-3 text-sm">
          <p>Lien valable 7 jours, utilisable une seule fois :</p>
          <LinkField url={url} label="Lien d’invitation" />
        </div>
      ) : (
        <form
          className="space-y-3 text-sm"
          onSubmit={(e) => {
            e.preventDefault()
            create.mutate(email.trim() || null)
          }}
        >
          <label className="block">
            <span className="text-muted">
              E-mail (facultatif : réserve le lien à cette adresse)
            </span>
            <input
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              className={INPUT}
            />
          </label>
          {create.isError && (
            <p role="alert" className="text-accent-fg">
              {create.error.message}
            </p>
          )}
          <button type="submit" disabled={create.isPending} className={PRIMARY}>
            Créer le lien
          </button>
        </form>
      )}
    </Modal>
  )
}

const INPUT = 'mt-1 w-full rounded-md border border-line bg-bg px-2.5 py-1.5 text-sm'
const PRIMARY =
  'rounded-md bg-accent-strong px-3 py-2 text-sm font-medium text-white hover:bg-accent-hover disabled:opacity-60'

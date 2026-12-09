import { useState } from 'react'
import { useEditUser } from '../../api/admin'
import type { AdminUser } from '../../api/client'
import { Modal } from '../../components/Modal'

const INPUT = 'mt-1 w-full rounded-md border border-line bg-bg px-2.5 py-1.5 text-sm'

/** Empty = the site's default; a number ≥ 0 (0 = no limit). */
function parse(raw: string): number | null | undefined {
  if (raw.trim() === '') return null
  const value = Number(raw.replace(',', '.'))
  return Number.isFinite(value) && value >= 0 ? value : undefined
}

/** A person's monthly quota: cost and tokens, each back to default when empty. */
export function QuotaDialog({ user, onClose }: { user: AdminUser; onClose: () => void }) {
  const edit = useEditUser()
  const [usd, setUsd] = useState(user.quota_usd?.toString() ?? '')
  const [tokens, setTokens] = useState(user.quota_tokens?.toString() ?? '')
  const parsed = { usd: parse(usd), tokens: parse(tokens) }
  const valid = parsed.usd !== undefined && parsed.tokens !== undefined
  const month = user.month
  return (
    <Modal title={`Quota de ${user.name}`} onClose={onClose}>
      <form
        className="space-y-3 text-sm"
        onSubmit={(e) => {
          e.preventDefault()
          if (!valid) return
          const body = {
            quota_usd: parsed.usd ?? null,
            quota_tokens: parsed.tokens === null ? null : Math.round(parsed.tokens ?? 0),
          }
          edit.mutate({ id: user.id, body }, { onSuccess: onClose })
        }}
      >
        <p className="text-muted">
          Vide = la valeur par défaut du site
          {month ? ` (${month.limit_usd} $, ${month.limit_tokens} tokens)` : ''} ; 0 = pas de
          limite.
        </p>
        <label className="block">
          <span>Coût estimé par mois (USD)</span>
          <input
            inputMode="decimal"
            value={usd}
            onChange={(e) => setUsd(e.target.value)}
            className={INPUT}
          />
        </label>
        <label className="block">
          <span>Tokens par mois</span>
          <input
            inputMode="numeric"
            value={tokens}
            onChange={(e) => setTokens(e.target.value)}
            className={INPUT}
          />
        </label>
        {!valid && <p role="alert">Un nombre positif, ou vide.</p>}
        {edit.isError && <p role="alert">{edit.error.message}</p>}
        <button
          type="submit"
          disabled={!valid || edit.isPending}
          className="rounded-md bg-accent-strong px-3 py-2 font-medium text-white hover:bg-accent-hover disabled:opacity-60"
        >
          Enregistrer
        </button>
      </form>
    </Modal>
  )
}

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

/** A person's monthly quota: questions, cost and tokens, each back to default when empty. */
export function QuotaDialog({ user, onClose }: { user: AdminUser; onClose: () => void }) {
  const edit = useEditUser()
  const [questions, setQuestions] = useState(user.quota_questions?.toString() ?? '')
  const [usd, setUsd] = useState(user.quota_usd?.toString() ?? '')
  const [tokens, setTokens] = useState(user.quota_tokens?.toString() ?? '')
  const parsed = { questions: parse(questions), usd: parse(usd), tokens: parse(tokens) }
  const valid = !Object.values(parsed).includes(undefined)
  const month = user.month
  const whole = (n?: number | null) => (n == null ? null : Math.round(n))
  return (
    <Modal title={`Quota de ${user.name}`} onClose={onClose}>
      <form
        className="space-y-3 text-sm"
        onSubmit={(e) => {
          e.preventDefault()
          if (!valid) return
          const body = {
            quota_questions: whole(parsed.questions),
            quota_usd: parsed.usd ?? null,
            quota_tokens: whole(parsed.tokens),
          }
          edit.mutate({ id: user.id, body }, { onSuccess: onClose })
        }}
      >
        <p className="text-muted">
          Vide = la valeur par défaut du site, en gris ; 0 = pas de limite.
        </p>
        <label className="block">
          <span>{month?.once ? 'Questions offertes, une seule fois' : 'Questions par mois'}</span>
          <input
            inputMode="numeric"
            value={questions}
            onChange={(e) => setQuestions(e.target.value)}
            // The month carries the limit that holds: the site's own only where nobody set one.
            placeholder={user.quota_questions === null ? month?.limit_questions.toString() : ''}
            className={INPUT}
          />
        </label>
        <label className="block">
          <span>Coût estimé par mois (USD)</span>
          <input
            inputMode="decimal"
            value={usd}
            onChange={(e) => setUsd(e.target.value)}
            placeholder={user.quota_usd === null ? month?.limit_usd.toString() : ''}
            className={INPUT}
          />
        </label>
        <label className="block">
          <span>Tokens par mois</span>
          <input
            inputMode="numeric"
            value={tokens}
            onChange={(e) => setTokens(e.target.value)}
            placeholder={user.quota_tokens === null ? month?.limit_tokens.toString() : ''}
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

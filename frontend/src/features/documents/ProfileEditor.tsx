import { UserRound } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { PROFILE_MAX, useProfile, useSaveProfile } from '../../api/documents'

const DATE = new Intl.DateTimeFormat('fr-FR', { dateStyle: 'medium' })

const EXAMPLE = [
  'Ex.',
  'Salaire net : 2 650 €/mois, CDI depuis 2019',
  'Conjoint : 2 100 €/mois',
  'Apport : 40 000 €',
  'Crédits en cours : auto, 250 €/mois jusqu’en 2027',
  'Projet : T3 à Bordeaux, résidence principale',
].join('\n')

/**
 * « Votre profil » : what you tell the assistant about yourself, read in every
 * conversation. The assistant writes here too, but only when you ask it to
 * (« retiens que… »); what it wrote shows here, yours to correct.
 */
export function ProfileEditor() {
  const profile = useProfile()
  const save = useSaveProfile()
  // null: not being edited, the stored profile shows (and follows the assistant's writes).
  const [draft, setDraft] = useState<string | null>(null)
  const stored = profile.data?.text ?? ''
  const value = draft ?? stored
  const changed = draft !== null && draft.trim() !== stored
  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (!changed) return
    save.mutate(value, { onSuccess: () => setDraft(null) })
  }
  const updated = profile.data?.updated_at
  return (
    <section
      aria-labelledby="profile-title"
      className="profile-card mt-6 flex flex-col rounded-xl border border-line bg-panel p-4"
    >
      <h2
        id="profile-title"
        className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-sm font-semibold"
      >
        <UserRound size={15} aria-hidden="true" className="text-accent-fg" /> Votre profil
        <span className="text-xs font-normal text-muted">
          lu par l’assistant dans toutes vos conversations
        </span>
      </h2>
      <form onSubmit={submit} className="mt-3 flex flex-1 flex-col" aria-busy={profile.isPending}>
        <textarea
          value={value}
          onChange={(e) => setDraft(e.target.value)}
          maxLength={PROFILE_MAX}
          rows={7}
          disabled={profile.isPending || profile.isError}
          aria-label="Votre profil"
          aria-describedby="profile-help"
          placeholder={EXAMPLE}
          className="min-h-40 w-full flex-1 resize-y rounded-md border border-line bg-bg px-3 py-2 text-sm leading-relaxed outline-none focus:border-accent"
        />
        <p id="profile-help" className="mt-1 text-xs text-muted">
          Revenus, apport, crédits, foyer, projet : l’assistant part de ces chiffres sans vous les
          redemander. Dans une conversation, dites-lui « retiens que… » pour qu’il complète ce
          profil ; il ne garde rien d’autre de lui-même, ni vos captures d’écran.
        </p>
        <div className="mt-2 flex flex-wrap items-center gap-3">
          <button
            type="submit"
            disabled={!changed || save.isPending}
            className="rounded-md bg-accent-strong px-3 py-1.5 text-sm font-medium text-white hover:bg-accent-hover disabled:opacity-50"
          >
            {save.isPending ? 'Enregistrement…' : 'Enregistrer'}
          </button>
          {changed && (
            <button
              type="button"
              onClick={() => setDraft(null)}
              className="rounded-md px-2 py-1.5 text-sm text-muted hover:bg-panel-hover hover:text-fg"
            >
              Annuler
            </button>
          )}
          {/* Announced, but not a page-wide status or alert: the uploads own those. */}
          <p aria-live="polite" className="ml-auto text-xs text-muted">
            {profile.isError
              ? 'Le profil ne se charge pas.'
              : save.isError
                ? `Non enregistré : ${save.error.message}`
                : changed
                  ? `Modifications non enregistrées · ${value.length} / ${PROFILE_MAX}`
                  : updated
                    ? `Enregistré le ${DATE.format(new Date(updated * 1000))}`
                    : ''}
          </p>
        </div>
      </form>
    </section>
  )
}

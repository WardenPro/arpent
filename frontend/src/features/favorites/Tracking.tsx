import { useId, useState, type ReactNode } from 'react'
import { useTrackFavorite } from '../../api/account'
import type { Favorite, FavoritePatch } from '../../api/client'
import { formatPrice } from '../../lib/format'
import {
  formatVisit,
  hasTracking,
  NOTE_MAX,
  readOffer,
  readVisit,
  refusal,
  visitField,
} from '../../lib/tracking'
import { useAutosave } from '../../lib/useAutosave'
import { useOnline } from '../../lib/useOnline'
import { StageSelect } from './StageSelect'

/** What is typed and not saved yet; a field absent from it shows what the server has. */
interface Draft {
  note?: string
  /** As the field holds it, or `HALF_TYPED`. */
  visit?: string
  offer?: string
}

/** A date with a part missing: the field reads as empty, but nobody took the date away. */
const HALF_TYPED = 'half'

/** What a draft changes: the fields that hold a value the server would take. */
function changes(draft: Draft, favorite: Favorite): FavoritePatch {
  const patch: FavoritePatch = {}
  if (draft.note !== undefined && draft.note !== favorite.note) patch.note = draft.note
  const kept = visitField(favorite.visit_at)
  const visit = draft.visit ?? kept
  if (visit !== kept) {
    const at = readVisit(visit)
    if (at !== undefined) patch.visit_at = at
  }
  if (draft.offer !== undefined) {
    const amount = readOffer(draft.offer)
    if (amount !== undefined && amount !== (favorite.offer_amount ?? null))
      patch.offer_amount = amount
  }
  return patch
}

/** The fields as typed, saved without a button, and how the last save went. */
function useTracking(favorite: Favorite) {
  const track = useTrackFavorite(favorite.id)
  const [draft, setDraft] = useState<Draft>({})
  const { later, flush } = useAutosave(save)

  function save() {
    const patch = changes(draft, favorite)
    if (Object.keys(patch).length === 0) return
    track.mutate(patch, {
      // What was typed since stays; the rest now comes from the server.
      onSuccess: () =>
        setDraft((now) =>
          Object.fromEntries(
            Object.entries(now).filter(([field, typed]) => draft[field as keyof Draft] !== typed),
          ),
        ),
    })
  }

  function type(typed: Draft) {
    setDraft((before) => ({ ...before, ...typed }))
    later()
  }

  const waiting = Object.keys(changes(draft, favorite)).length > 0
  return { draft, type, save, flush, waiting, track }
}

type Form = ReturnType<typeof useTracking>

/**
 * Where a favourite stands and what its owner wrote on it: the stage, always
 * at hand, and the visit, the offer and the note, read first and edited at a
 * click. The same block on the « Favoris » page and on the ad's own page.
 */
export function Tracking({ favorite, name }: { favorite: Favorite; name: string }) {
  const [editing, setEditing] = useState(false)
  // Held here, not in the fields: closing them neither drops what failed to
  // save nor hides that it failed.
  const form = useTracking(favorite)
  const id = useId()
  const empty = !hasTracking(favorite)
  return (
    <div className="flex flex-col gap-2 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <StageSelect favorite={favorite} name={name} />
        <button
          type="button"
          aria-expanded={editing}
          aria-controls={id}
          onClick={() => setEditing(!editing)}
          className="min-h-9 rounded-md border border-line px-3 py-1 hover:bg-panel-hover"
        >
          {editing ? 'Terminé' : empty ? 'Ajouter un suivi' : 'Modifier le suivi'}
          <span className="sr-only"> : {name}</span>
        </button>
      </div>
      <div id={id} className="empty:hidden">
        {editing ? (
          <Fields favorite={favorite} form={form} />
        ) : (
          !empty && <Written favorite={favorite} />
        )}
      </div>
      <SaveState form={form} />
    </div>
  )
}

function Written({ favorite }: { favorite: Favorite }) {
  const { visit_at: visit, offer_amount: offer } = favorite
  const note = favorite.note.trim()
  return (
    <div className="flex flex-col gap-1">
      {(visit != null || offer != null) && (
        <dl className="flex flex-wrap gap-x-5 gap-y-1">
          {visit != null && <Fact label="Visite">{formatVisit(visit)}</Fact>}
          {offer != null && <Fact label="Offre">{formatPrice(offer, favorite.kind)}</Fact>}
        </dl>
      )}
      {note && <p className="line-clamp-3 whitespace-pre-line wrap-anywhere text-fg/85">{note}</p>}
    </div>
  )
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex gap-1.5">
      <dt className="text-muted">{label}</dt>
      <dd className="font-medium">{children}</dd>
    </div>
  )
}

// Stryker disable next-line StringLiteral: the look only, no behaviour hangs on it
const INPUT = 'mt-1 w-full rounded-md border border-line bg-bg px-2.5 py-1.5 text-sm'

function Fields({ favorite, form }: { favorite: Favorite; form: Form }) {
  const { draft, type, flush } = form
  const id = useId()
  const badVisit = draft.visit !== undefined && readVisit(draft.visit) === undefined
  const badOffer = draft.offer !== undefined && readOffer(draft.offer) === undefined
  const visit = draft.visit ?? visitField(favorite.visit_at)
  const note = draft.note ?? favorite.note
  const rental = favorite.kind === 'for_rent'
  return (
    <div className="flex flex-col gap-3" onBlur={flush}>
      <div
        // Stryker disable next-line StringLiteral: the look only, no behaviour hangs on it
        className={rental ? '' : 'grid grid-cols-1 gap-3 @sm:grid-cols-2'}
      >
        <div>
          <label className="block">
            <span className="text-muted">Visite</span>
            <input
              type="datetime-local"
              value={visit === HALF_TYPED ? '' : visit}
              onChange={({ target }) =>
                type({ visit: target.validity.badInput ? HALF_TYPED : target.value })
              }
              onBlur={({ target }) => target.validity.badInput && type({ visit: HALF_TYPED })}
              aria-invalid={badVisit}
              aria-describedby={badVisit ? `${id}-visit` : undefined}
              className={INPUT}
            />
          </label>
          {badVisit && (
            <Refusal id={`${id}-visit`}>Date et heure complètes, entre 2000 et 2037.</Refusal>
          )}
        </div>
        {/* A rent is not haggled over with an offer. */}
        {!rental && (
          <div>
            <label className="block">
              <span className="text-muted">Offre (€)</span>
              <input
                type="text"
                inputMode="numeric"
                autoComplete="off"
                value={draft.offer ?? favorite.offer_amount ?? ''}
                onChange={(e) => type({ offer: e.target.value })}
                aria-invalid={badOffer}
                aria-describedby={badOffer ? `${id}-offer` : undefined}
                className={INPUT}
              />
            </label>
            {badOffer && <Refusal id={`${id}-offer`}>Un montant en euros, sans centimes.</Refusal>}
          </div>
        )}
      </div>
      <label className="block">
        <span className="text-muted">Note, visible de vous seul</span>
        <textarea
          rows={4}
          maxLength={NOTE_MAX}
          value={note}
          onChange={(e) => type({ note: e.target.value })}
          className={INPUT}
        />
      </label>
      {/* Said only near the end: nobody counts to 4 000. */}
      {note.length > NOTE_MAX * 0.9 && (
        <p className="text-right text-xs text-muted">
          {note.length} / {NOTE_MAX}
        </p>
      )}
    </div>
  )
}

/** Saved, on its way, or refused and why: what was typed is never lost in silence. */
function SaveState({ form: { track, waiting, save } }: { form: Form }) {
  const online = useOnline()
  let state = ''
  if (!online && waiting) state = 'Hors ligne : enregistrement au retour du réseau.'
  else if (track.isPending || (waiting && !track.isError)) state = 'Enregistrement…'
  else if (track.isSuccess && !waiting) state = 'Enregistré'
  return (
    <>
      <p
        role="status"
        // Stryker disable next-line StringLiteral: the look only, no behaviour hangs on it
        className={state ? 'text-xs text-muted' : 'sr-only'}
      >
        {state}
      </p>
      {track.isError && waiting && (
        <div role="alert" className="flex flex-wrap items-center gap-2 text-accent-fg">
          <span>Non enregistré : {refusal(track.error)}</span>
          <button
            type="button"
            onClick={save}
            className="rounded-md border border-line px-2 py-0.5 text-fg hover:bg-panel-hover"
          >
            Réessayer
          </button>
        </div>
      )}
    </>
  )
}

/** Why a field is refused, named by its `aria-describedby`. */
function Refusal({ id, children }: { id: string; children: ReactNode }) {
  return (
    <p id={id} className="mt-1 text-xs text-accent-fg">
      {children}
    </p>
  )
}

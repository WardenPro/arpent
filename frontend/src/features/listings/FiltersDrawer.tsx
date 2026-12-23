import { X } from 'lucide-react'
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import type { SearchFilters } from '../../api/client'
import { Select } from '../../components/Select'
import {
  formatDistance,
  PROPERTY_LABELS,
  PROXIMITY_CAVEAT,
  SCHOOL_LEVEL_LABELS,
} from '../../lib/format'
import { fromChoice, FURNISHED_CHOICES } from '../../lib/furnished'
import { DRAWER_FIELDS } from '../../lib/searchParams'

interface Props {
  filters: SearchFilters
  onApply: (filters: SearchFilters) => void
  onClose: () => void
}

type Draft = Record<string, string>

function toDraft(filters: SearchFilters): Draft {
  const draft: Draft = {}
  for (const f of DRAWER_FIELDS) draft[f] = filters[f] == null ? '' : String(filters[f])
  return draft
}

const NUMERIC = new Set<string>([
  'price_min',
  'price_max',
  'surface_min',
  'surface_max',
  'rooms_min',
  'seen_days',
  'station_max_m',
  'school_max_m',
])

function fromDraft(filters: SearchFilters, draft: Draft): SearchFilters {
  const next: Record<string, unknown> = { ...filters }
  for (const f of DRAWER_FIELDS) {
    const raw = (draft[f] ?? '').trim()
    const n = Number(raw)
    if (raw === '' || (NUMERIC.has(f) && !(Number.isFinite(n) && n >= 0))) delete next[f]
    else if (f === 'furnished') next[f] = fromChoice(raw)
    else next[f] = NUMERIC.has(f) ? n : raw
  }
  return next as SearchFilters
}

/**
 * The « Filtres » panel, mounted only while open so each opening starts from
 * the current filters. A native <dialog> gives focus trapping, Escape and the
 * backdrop for free; edits stay in a draft until « Appliquer » so the results
 * do not reload on every keystroke.
 */
export function FiltersDrawer({ filters, onApply, onClose }: Props) {
  const ref = useRef<HTMLDialogElement>(null)
  const [draft, setDraft] = useState<Draft>(() => toDraft(filters))

  useEffect(() => {
    const dialog = ref.current
    // jsdom has no showModal; the attribute is enough to render it there.
    if (dialog && !dialog.open) {
      if (typeof dialog.showModal === 'function') dialog.showModal()
      else dialog.setAttribute('open', '')
    }
  }, [])

  const set = (field: string) => (e: { target: { value: string } }) =>
    setDraft((d) => ({ ...d, [field]: e.target.value }))

  const submit = (e: FormEvent) => {
    e.preventDefault()
    onApply(fromDraft(filters, draft))
  }

  return (
    <dialog
      ref={ref}
      onClose={onClose}
      aria-labelledby="filters-title"
      className="m-0 ml-auto h-full max-h-none w-full max-w-sm bg-panel p-0 text-fg backdrop:bg-black/50"
    >
      <form onSubmit={submit} className="flex h-full flex-col">
        <header className="flex items-center justify-between border-b border-line px-4 py-3">
          <h2 id="filters-title" className="font-semibold">
            Filtres
          </h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Fermer"
            className="rounded p-1 text-muted hover:text-fg"
          >
            <X size={18} />
          </button>
        </header>
        <div className="flex-1 space-y-4 overflow-y-auto px-4 py-4">
          <Field label="Type de bien">
            <Select value={draft.property_type} onChange={set('property_type')} className={INPUT}>
              <option value="">Tous</option>
              {Object.entries(PROPERTY_LABELS).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </Select>
          </Field>
          {filters.kind === 'for_rent' && (
            <fieldset className="text-sm">
              <legend className="text-muted">Meublé ou non</legend>
              <div className="mt-1 flex rounded-md border border-line p-0.5">
                {FURNISHED_CHOICES.map(([value, label]) => (
                  <label
                    key={value}
                    className="flex min-h-11 flex-1 cursor-pointer items-center justify-center rounded px-2 text-center text-muted has-checked:bg-panel-hover has-checked:font-medium has-checked:text-fg has-focus-visible:outline-2 has-focus-visible:outline-accent"
                  >
                    <input
                      type="radio"
                      name="furnished"
                      value={value}
                      checked={draft.furnished === value}
                      onChange={set('furnished')}
                      className="sr-only"
                    />
                    {label}
                  </label>
                ))}
              </div>
              {draft.furnished !== '' && (
                <p className="mt-1 text-xs text-muted">
                  Les annonces qui ne le précisent pas sont écartées.
                </p>
              )}
            </fieldset>
          )}
          <Range label="Prix (€)" min="price_min" max="price_max" draft={draft} set={set} />
          <Range label="Surface (m²)" min="surface_min" max="surface_max" draft={draft} set={set} />
          <Field label="Pièces (minimum)">
            <input
              type="number"
              min={0}
              step={1}
              value={draft.rooms_min}
              onChange={set('rooms_min')}
              className={INPUT}
            />
          </Field>
          <Field label="DPE au plus">
            <Select value={draft.dpe_max} onChange={set('dpe_max')} className={INPUT}>
              <option value="">Indifférent</option>
              {'ABCDEFG'.split('').map((l) => (
                <option key={l}>{l}</option>
              ))}
            </Select>
          </Field>
          <Field label="Vendeur">
            <Select value={draft.seller_kind} onChange={set('seller_kind')} className={INPUT}>
              <option value="">Tous</option>
              <option value="private">Particulier</option>
              <option value="pro">Professionnel</option>
            </Select>
          </Field>
          <fieldset className="space-y-2 text-sm">
            <legend className="text-muted">Proximité</legend>
            <Field label="Gare à moins de">
              <DistanceSelect value={draft.station_max_m} onChange={set('station_max_m')} />
            </Field>
            <div className="flex gap-2">
              <Field label="École à moins de" className="flex-1">
                <DistanceSelect value={draft.school_max_m} onChange={set('school_max_m')} />
              </Field>
              <Field label="Niveau" className="flex-1">
                <Select value={draft.school_level} onChange={set('school_level')} className={INPUT}>
                  <option value="">Maternelle ou élémentaire</option>
                  {Object.entries(SCHOOL_LEVEL_LABELS).map(([value, label]) => (
                    <option key={value} value={value}>
                      {label}
                    </option>
                  ))}
                </Select>
              </Field>
            </div>
            <p className="text-xs text-muted">
              Gares SNCF seulement : ni métro ni tram. {PROXIMITY_CAVEAT}
            </p>
          </fieldset>
          <Field label="Vue depuis (jours)">
            <input
              type="number"
              min={0}
              step={DECIMAL}
              value={draft.seen_days}
              onChange={set('seen_days')}
              className={INPUT}
            />
          </Field>
        </div>
        <footer className="flex gap-2 border-t border-line px-4 py-3">
          <button
            type="button"
            onClick={() => setDraft(toDraft({}))}
            className="flex-1 rounded-md border border-line px-3 py-2 text-sm hover:bg-panel-hover"
          >
            Réinitialiser
          </button>
          <button
            type="submit"
            className="flex-1 rounded-md bg-accent-strong px-3 py-2 text-sm font-medium text-white hover:bg-accent-hover"
          >
            Appliquer
          </button>
        </footer>
      </form>
    </dialog>
  )
}

// Without `step`, a number input steps by 1 and the browser refuses
// « 80,5 m² » or « 1,5 jour » at submit, though `fromDraft` reads decimals.
// Only the room count is a whole number (CacheQuery.rooms_min is an int).
const DECIMAL = 'any'

const INPUT = 'mt-1 w-full rounded-md border border-line bg-bg px-2.5 py-1.5 text-sm'

/** The distances offered; one typed in the search box (« 10 min à pied » = 800 m) is added. */
const DISTANCES = [300, 500, 1000, 2000, 5000, 10000]

function DistanceSelect({
  value,
  onChange,
}: {
  value: string | undefined
  onChange: (e: { target: { value: string } }) => void
}) {
  const current = Number(value)
  const options =
    value && Number.isFinite(current) && !DISTANCES.includes(current)
      ? [...DISTANCES, current].sort((a, b) => a - b)
      : DISTANCES
  return (
    <Select value={value ?? ''} onChange={onChange} className={INPUT}>
      <option value="">Indifférent</option>
      {options.map((m) => (
        <option key={m} value={String(m)}>
          {formatDistance(m)}
        </option>
      ))}
    </Select>
  )
}

function Field({
  label,
  children,
  className = '',
}: {
  label: string
  children: ReactNode
  className?: string
}) {
  return (
    <label className={`block text-sm ${className}`}>
      <span className="text-muted">{label}</span>
      {children}
    </label>
  )
}

interface RangeProps {
  label: string
  min: string
  max: string
  draft: Draft
  set: (field: string) => (e: { target: { value: string } }) => void
}

function Range({ label, min, max, draft, set }: RangeProps) {
  return (
    <fieldset className="text-sm">
      <legend className="text-muted">{label}</legend>
      <div className="mt-1 flex gap-2">
        <input
          type="number"
          min={0}
          step={DECIMAL}
          aria-label={`${label} minimum`}
          placeholder="Min"
          value={draft[min]}
          onChange={set(min)}
          className={INPUT}
        />
        <input
          type="number"
          min={0}
          step={DECIMAL}
          aria-label={`${label} maximum`}
          placeholder="Max"
          value={draft[max]}
          onChange={set(max)}
          className={INPUT}
        />
      </div>
    </fieldset>
  )
}

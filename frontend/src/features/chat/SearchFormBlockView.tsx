import { Check, Search } from 'lucide-react'
import { useId, useState, type FormEvent, type ReactNode } from 'react'
import type { SearchField, SearchFormBlock } from '../../api/chats'
import type { SearchCriteria } from '../../api/client'
import { Select } from '../../components/Select'
import { FURNISHED_CHOICES } from '../../lib/furnished'
import {
  asksFurnished,
  FIELD_ORDER,
  fromDraft,
  GOALS,
  MAX_NOTES,
  MAX_PLACE,
  PROPERTY_TYPES,
  RADII,
  summary,
  toDraft,
  TRANSACTIONS,
  type Draft,
  type NumberField,
} from './searchForm'

const input =
  'w-full rounded-md border border-line bg-bg px-3 py-2 text-sm outline-none focus:border-accent aria-invalid:border-red-500 disabled:opacity-70'

interface Props {
  block: SearchFormBlock
  /**
   * How the person answered: the criteria sent from this card, `null` when
   * they answered by typing instead, `undefined` while it waits. Once
   * answered, the card shows what was sent and can no longer change.
   */
  sent?: SearchCriteria | null
  /** An answer is being written: the card waits for it to end. */
  busy?: boolean
  /** Sends the line as the person's message, with the criteria for the model. */
  onSubmit?: (text: string, criteria: SearchCriteria) => void
}

/**
 * The search form the assistant asks the person to fill in
 * (`ui_tools.present_search_form`): the criteria missing from a vague
 * request, what they already said prefilled. « Lancer la recherche » sends
 * them as their next message, in one line people read
 * (« Achat · appartement · Mulhouse (10 km) · 150 000 € max ») and as
 * criteria the model reads.
 */
export function SearchFormBlockView({ block, sent, busy = false, onSubmit }: Props) {
  const [draft, setDraft] = useState<Draft>(() => toDraft(block.values))
  const [errors, setErrors] = useState<Partial<Record<NumberField, string>>>({})
  const [empty, setEmpty] = useState(false)
  const id = useId()
  const answered = sent !== undefined
  // What was sent is what the card shows, also after the page is reloaded.
  const shown = sent ? toDraft(sent) : draft
  // The type may only become known when the person makes their choice.
  const rooms = (type: Draft['property_type']) =>
    type === 'apartment' ||
    type === 'house' ||
    (type !== 'land' && type !== 'parking' && block.fields.includes('rooms_min'))
  // So is a rental. An answered card that never asked says nothing of it.
  const furnished =
    asksFurnished(shown) && (!answered || block.fields.includes('furnished') || !!shown.furnished)
  const fields = FIELD_ORDER.filter((f) => {
    if (f === 'rooms_min') return rooms(shown.property_type)
    return f === 'furnished' ? furnished : block.fields.includes(f)
  })
  const set = (patch: Partial<Draft>) => {
    setDraft((d) => ({ ...d, ...patch }))
    setEmpty(false)
  }

  const submit = (e: FormEvent) => {
    e.preventDefault()
    if (answered || busy || !onSubmit) return
    const { criteria, errors: found } = fromDraft(
      rooms(draft.property_type) ? draft : { ...draft, rooms_min: '' },
    )
    setErrors(found)
    const wrong = Object.keys(found)[0]
    if (wrong) {
      // Stryker disable next-line OptionalChaining: a value in error is one the card shows (the server lists every known value's field), so its input is there
      document.getElementById(`${id}-${wrong}`)?.focus()
      return
    }
    if (Object.keys(criteria).length === 0) {
      setEmpty(true)
      return
    }
    onSubmit(summary(criteria), criteria)
  }

  const err = (key: NumberField) =>
    answered || !errors[key]
      ? {}
      : { 'aria-invalid': true as const, 'aria-describedby': `${id}-${key}-error` }
  const errorLine = (key: NumberField) =>
    !answered &&
    errors[key] && (
      <span id={`${id}-${key}-error`} className="text-xs text-danger-fg">
        {errors[key]}
      </span>
    )

  const renderField = (f: SearchField): ReactNode => {
    switch (f) {
      case 'transaction':
        return (
          <Choices
            key={f}
            legend="Projet"
            name={`${id}-transaction`}
            options={TRANSACTIONS}
            value={shown.transaction}
            onChange={(v) =>
              set({ transaction: v, furnished: v === 'rent' ? draft.furnished : '' })
            }
          />
        )
      case 'property_type':
        return (
          <Choices
            key={f}
            legend="Type de bien"
            name={`${id}-type`}
            options={PROPERTY_TYPES}
            value={shown.property_type}
            onChange={(v) =>
              set({
                property_type: v,
                rooms_min: rooms(v) ? draft.rooms_min : '',
                furnished: v === 'land' || v === 'parking' ? '' : draft.furnished,
              })
            }
          />
        )
      case 'furnished':
        return (
          <Choices
            key={f}
            legend="Meublé ou non"
            name={`${id}-furnished`}
            options={FURNISHED_CHOICES}
            value={shown.furnished}
            onChange={(v) => set({ furnished: v })}
          />
        )
      case 'goal':
        return (
          <Choices
            key={f}
            legend="Objectif"
            name={`${id}-goal`}
            options={GOALS}
            value={shown.goal}
            onChange={(v) => set({ goal: v })}
          />
        )
      case 'place': {
        const radii = RADII.includes(Number(shown.radius_km))
          ? RADII
          : [...RADII, Number(shown.radius_km)].sort((a, b) => a - b)
        return (
          <div key={f} className="grid grid-cols-[1fr_auto] gap-2 sm:col-span-2">
            <label className="grid gap-1 text-xs text-muted">
              Commune ou zone
              <input
                className={input}
                value={shown.place}
                maxLength={MAX_PLACE}
                autoComplete="address-level2"
                placeholder="ex. Mulhouse, Haute-Savoie"
                onChange={(e) => set({ place: e.target.value })}
              />
            </label>
            <label className="grid gap-1 text-xs text-muted">
              Rayon
              {/* The town alone is '' in the draft: matching no option, it shows the first. */}
              <Select
                className={input}
                value={shown.radius_km}
                onChange={(e) => set({ radius_km: e.target.value === '0' ? '' : e.target.value })}
              >
                {radii.map((r) => (
                  <option key={r} value={String(r)}>
                    {r === 0 ? 'Commune seule' : `${r} km`}
                  </option>
                ))}
              </Select>
            </label>
          </div>
        )
      }
      case 'budget_max':
        return (
          <NumberInput
            key={f}
            id={`${id}-budget_max`}
            label={shown.transaction === 'rent' ? 'Loyer max (€ par mois)' : 'Budget max (€)'}
            placeholder={shown.transaction === 'rent' ? 'ex. 900' : 'ex. 150 000'}
            value={shown.budget_max}
            onChange={(v) => set({ budget_max: v })}
            extra={err('budget_max')}
            error={errorLine('budget_max')}
          />
        )
      case 'surface_min':
        return (
          <NumberInput
            key={f}
            id={`${id}-surface_min`}
            label="Surface min (m²)"
            placeholder="ex. 60"
            decimal
            value={shown.surface_min}
            onChange={(v) => set({ surface_min: v })}
            extra={err('surface_min')}
            error={errorLine('surface_min')}
          />
        )
      case 'rooms_min':
        return (
          <NumberInput
            key={f}
            id={`${id}-rooms_min`}
            label="Pièces min"
            placeholder="ex. 3"
            value={shown.rooms_min}
            onChange={(v) => set({ rooms_min: v })}
            extra={err('rooms_min')}
            error={errorLine('rooms_min')}
          />
        )
      case 'notes':
        return (
          <label key={f} className="grid gap-1 text-xs text-muted sm:col-span-2">
            Autres critères
            <textarea
              className={`${input} min-h-16 resize-y`}
              value={shown.notes}
              maxLength={MAX_NOTES}
              rows={2}
              placeholder="ex. balcon, proche gare, sans travaux"
              onChange={(e) => set({ notes: e.target.value })}
            />
          </label>
        )
    }
  }

  return (
    // A group, not a region: a conversation has several, and each would be the same landmark.
    <div
      role="group"
      aria-label={block.title}
      className="max-w-xl rounded-xl border border-line bg-panel p-3"
    >
      <h2 className="text-sm font-semibold">{block.title}</h2>
      {block.subtitle && <p className="text-xs text-muted">{block.subtitle}</p>}
      <form onSubmit={submit} noValidate className="mt-3">
        {/* A disabled fieldset: nothing in an answered card can change, nor be sent again. */}
        <fieldset disabled={answered} className="grid gap-3 sm:grid-cols-2">
          <legend className="sr-only">Critères de recherche</legend>
          {fields.map(renderField)}
        </fieldset>
        <div className="mt-3 flex flex-wrap items-center gap-3">
          {!answered && (
            <button
              type="submit"
              disabled={busy || !onSubmit}
              className="inline-flex items-center gap-1.5 rounded-md bg-accent-strong px-3 py-2 text-sm font-medium text-white hover:bg-accent-hover disabled:opacity-60"
            >
              <Search size={14} aria-hidden="true" />
              Lancer la recherche
            </button>
          )}
          {/* Always there, so a screen reader hears what changes in it. */}
          <p role="status" className="text-xs text-muted">
            {sent ? (
              <span className="inline-flex items-center gap-1 text-success-fg">
                <Check size={14} aria-hidden="true" /> Recherche envoyée
              </span>
            ) : sent === null ? (
              'Vous avez répondu par un message.'
            ) : empty ? (
              'Remplissez au moins un critère.'
            ) : (
              ''
            )}
          </p>
        </div>
      </form>
    </div>
  )
}

/** Radio buttons drawn as chips: one choice, arrows move between them. */
function Choices<K extends string>({
  legend,
  name,
  options,
  value,
  onChange,
}: {
  legend: string
  name: string
  options: [K, string][]
  value: K | ''
  onChange: (v: K) => void
}) {
  return (
    <fieldset className="grid gap-1 sm:col-span-2">
      <legend className="mb-1 text-xs text-muted">{legend}</legend>
      <div className="flex flex-wrap gap-1.5">
        {options.map(([v, l]) => (
          <label
            key={v}
            className="cursor-pointer rounded-full border border-line px-3 py-1.5 text-sm has-checked:border-accent has-checked:bg-accent/10 has-checked:text-accent-fg has-focus-visible:outline-2 has-focus-visible:outline-accent has-disabled:cursor-default"
          >
            <input
              type="radio"
              name={name}
              value={v}
              checked={value === v}
              onChange={() => onChange(v)}
              className="sr-only"
            />
            {l}
          </label>
        ))}
      </div>
    </fieldset>
  )
}

function NumberInput({
  id,
  label,
  placeholder,
  value,
  onChange,
  decimal = false,
  extra,
  error,
}: {
  id: string
  label: string
  placeholder: string
  value: string
  onChange: (v: string) => void
  decimal?: boolean
  extra: Record<string, unknown>
  error: ReactNode
}) {
  // Text, not type=number: « 150 000 » is typed with its spaces, a phone
  // still shows its number pad.
  return (
    <label className="grid gap-1 text-xs text-muted">
      {label}
      <input
        id={id}
        type="text"
        inputMode={decimal ? 'decimal' : 'numeric'}
        className={input}
        value={value}
        placeholder={placeholder}
        onChange={(e) => onChange(e.target.value)}
        {...extra}
      />
      {error}
    </label>
  )
}

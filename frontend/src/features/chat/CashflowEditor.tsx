import { useEffect, useRef, useState, type ReactNode } from 'react'
import type { CashflowFigures, CashflowItem } from '../../api/chats'
import { Select } from '../../components/Select'
import type { FurnishedChoice } from '../../lib/furnished'
import { useDebounced } from '../../lib/useDebounced'
import {
  BRACKETS,
  COSTS,
  draftOf,
  figuresOf,
  FIRST,
  FROM_LOTS,
  KINDS,
  LOAN,
  LOT_KINDS,
  NEW_LOT,
  PROBLEMS,
  problemOf,
  PROPERTY,
  REGIMES,
  text,
  type Amount,
  type Draft,
  type DraftLot,
  type Field,
} from './cashflowDraft'

/** Being computed, kept, or refused with the server's reason. */
type Status = 'busy' | 'saved' | { refused: string }

const refused = (e: unknown): Status => ({ refused: e instanceof Error ? e.message : 'erreur' })

const FIGURE = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 2 })

const STATES: [FurnishedChoice, string][] = [
  ['', 'Inconnu'],
  ['true', 'Meublé'],
  ['false', 'Non meublé'],
]

/** Where the premium left to its default comes from. */
function premiumNote(item: CashflowItem, state: FurnishedChoice): string {
  if (!state) return 'sans effet, état inconnu'
  if (item.furnished_premium?.origin === 'local') return 'mesurée (commune)'
  if (item.furnished_premium?.origin === 'national') return 'moyenne nationale'
  return 'par défaut'
}

/** How a field left empty is computed, said next to its label. */
function defaultNote(name: Amount, used: unknown, item: CashflowItem, lots: boolean): string {
  if (name === 'monthly_payment') return 'calculée'
  if (name === 'rate_pct') return 'indicatif'
  if (name === 'down_payment' && used == null) return 'inutile avec une mensualité'
  if (name === 'property_tax_annual' && item.property_tax_estimate) return 'estimée (commune)'
  if (name === 'units' && lots) return 'selon les lots'
  if (name === 'surface') return 'facultative'
  return 'par défaut'
}

interface Props {
  id: string
  item: CashflowItem
  /** The model's loan and tax terms, for the whole card. */
  terms: Partial<CashflowFigures>
  /** Sends the figures; rejects with the server's refusal. */
  onSave: (figures: CashflowFigures) => Promise<void>
  onReset: () => Promise<void>
}

/**
 * « Modifier » on a cash-flow card: the few figures one changes, then every
 * other one, folded, all filled with those it was computed from. A field the
 * assistant left to its default stays empty and shows that default, marked so;
 * typing in it makes it the person's. Each change is computed again by the
 * server (one request per pause, or on closing), which keeps it in the card for
 * the assistant to read at the next turn.
 */
export function CashflowEditor({ id, item, terms, onSave, onReset }: Props) {
  const [draft, setDraft] = useState(() => draftOf(item.edited ?? { ...terms, ...item.inputs }))
  // The figures the card already shows: nothing to send for them.
  const sent = useRef(JSON.stringify(figuresOf(draft)))
  // Nothing yet, being computed, kept, or refused (and why).
  const [status, setStatus] = useState<Status | null>(null)
  const figures = figuresOf(draft)
  const late = useDebounced(figures, 400)
  const save = useRef(onSave)
  useEffect(() => {
    save.current = onSave
  }, [onSave])

  // Sent when the typing pauses, and only then: a reset puts the draft back
  // at once, and its figures must not come back from the pause before it.
  useEffect(() => {
    const key = JSON.stringify(late)
    if (!late || key === sent.current) return
    sent.current = key
    setStatus('busy')
    save.current(late).then(
      () => setStatus('saved'),
      (e: unknown) => setStatus(refused(e)),
    )
  }, [late])

  // Closed before the pause was over (« Détails », to see the effect): sent all the same.
  const pending = useRef(figures)
  useEffect(() => {
    pending.current = figures
  })
  useEffect(
    () => () => {
      const last = pending.current
      if (last && JSON.stringify(last) !== sent.current) save.current(last).catch(() => {})
    },
    // Stryker disable next-line ArrayDeclaration: a list that never changes, whatever it holds
    [],
  )

  function change(patch: Partial<Draft>) {
    setDraft((d) => ({ ...d, ...patch }))
  }

  function changeLot(n: number, patch: Partial<DraftLot>) {
    setDraft((d) => ({
      ...d,
      lots: d.lots && d.lots.map((lot, i) => (i === n ? { ...lot, ...patch } : lot)),
    }))
  }

  function reset() {
    const theirs = draftOf({ ...terms, ...item.inputs })
    sent.current = JSON.stringify(figuresOf(theirs))
    setDraft(theirs)
    setStatus('busy')
    onReset().then(
      () => setStatus(null),
      (e: unknown) => setStatus(refused(e)),
    )
  }

  const used = item.figures ?? {}
  const problem = problemOf(draft)
  const lots = draft.lots
  const invalid = (which: keyof typeof PROBLEMS) =>
    problem === which ? { 'aria-invalid': true, 'aria-describedby': `${id}-problem` } : {}
  const amount = (f: Field) => {
    if (lots && FROM_LOTS.includes(f.name)) return null
    const empty = draft[f.name] === ''
    const required = f.name === 'price' || f.name === 'rent_monthly'
    const shown = used[f.name]
    return (
      <label key={f.name} className="block">
        <span className="text-muted">
          {f.label}
          {f.unit && ` (${f.unit})`}
        </span>
        {empty && !required && (
          <>
            {' '}
            <span className="rounded bg-panel-hover px-1 text-[10px] whitespace-nowrap text-muted">
              {f.name === 'furnished_premium_pct'
                ? premiumNote(item, draft.furnished)
                : defaultNote(f.name, shown, item, !!lots)}
            </span>
          </>
        )}
        <input
          type="number"
          inputMode="decimal"
          min={0}
          max={f.name === 'furnished_premium_pct' ? 100 : undefined}
          step={f.step}
          required={required}
          value={draft[f.name]}
          placeholder={typeof shown === 'number' ? FIGURE.format(shown) : undefined}
          onChange={(e) => change({ [f.name]: e.target.value })}
          {...(required ? invalid('amounts') : {})}
          {...(f.name === 'furnished_premium_pct' ? invalid('premium') : {})}
          className={INPUT}
        />
      </label>
    )
  }
  const regimeUsed = REGIMES.find(([k]) => k === used.tax_regime)?.[1] ?? ''
  const kindUsed = KINDS.find(([k]) => k === used.property_type)?.[1] ?? ''

  return (
    <form
      id={id}
      aria-label={`Chiffres de ${item.label}`}
      onSubmit={(e) => e.preventDefault()}
      className="mt-4 flex flex-col gap-3 text-xs"
    >
      <Group>{FIRST.map(amount)}</Group>
      {lots && (
        <More title={`Loyers par lot (${lots.length})`}>
          <p className="mb-1 text-muted">
            Un loyer lu dans l’annonce que vous changez devient le vôtre : sa citation n’est plus
            montrée.
          </p>
          <ol className="flex flex-col gap-2">
            {lots.map((lot, n) => (
              // Stryker disable next-line ArithmeticOperator: a key is never shown, only kept unique
              <li key={n} aria-label={`Lot ${n + 1}`} className="grid grid-cols-2 gap-2">
                <label className="block">
                  <span className="text-muted">Nature</span>
                  <Select
                    value={lot.kind}
                    onChange={(e) => changeLot(n, { kind: e.target.value as DraftLot['kind'] })}
                    className={INPUT}
                  >
                    {LOT_KINDS.map(([k, label]) => (
                      <option key={k} value={k}>
                        {label}
                      </option>
                    ))}
                  </Select>
                </label>
                <label className="block">
                  <span className="text-muted">Libellé</span>
                  <input
                    type="text"
                    maxLength={60}
                    value={lot.label}
                    onChange={(e) => changeLot(n, { label: e.target.value })}
                    className={INPUT}
                  />
                </label>
                <label className="block">
                  <span className="text-muted">Loyer hors charges (€/mois)</span>
                  <input
                    type="number"
                    inputMode="decimal"
                    min={0}
                    step={10}
                    required
                    value={lot.rent_monthly}
                    onChange={(e) => changeLot(n, { rent_monthly: e.target.value })}
                    {...invalid('lots')}
                    className={INPUT}
                  />
                </label>
                <label className="block">
                  <span className="text-muted">Charges en plus (€/mois)</span>
                  <input
                    type="number"
                    inputMode="decimal"
                    min={0}
                    step={5}
                    value={lot.charges_monthly}
                    onChange={(e) => changeLot(n, { charges_monthly: e.target.value })}
                    className={INPUT}
                  />
                </label>
                <button
                  type="button"
                  onClick={() => change({ lots: lots.filter((_, i) => i !== n) })}
                  className="col-span-full justify-self-start rounded-md border border-line px-2 py-0.5 hover:bg-panel-hover"
                >
                  Retirer le lot {n + 1}
                </button>
              </li>
            ))}
          </ol>
          <button
            type="button"
            onClick={() => change({ lots: [...lots, NEW_LOT] })}
            className="self-start rounded-md border border-line px-2 py-0.5 hover:bg-panel-hover"
          >
            Ajouter un lot
          </button>
        </More>
      )}
      <More title="Autres réglages">
        <Group legend="Le bien">
          <label className="col-span-full block">
            <span className="text-muted">État du logement pour ce loyer</span>
            <Select
              value={draft.furnished}
              onChange={(e) => change({ furnished: e.target.value as FurnishedChoice })}
              className={INPUT}
            >
              {STATES.map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </Select>
          </label>
          {PROPERTY.map(amount)}
          <label className="block">
            <span className="text-muted">Type de bien</span>
            <Select
              value={draft.property_type}
              onChange={(e) => change({ property_type: e.target.value })}
              className={INPUT}
            >
              <option value="">Par défaut : {kindUsed}</option>
              {KINDS.map(([k, label]) => (
                <option key={k} value={k}>
                  {label}
                </option>
              ))}
            </Select>
          </label>
          <label className="block">
            <span className="text-muted">Commune (code INSEE)</span>
            <input
              type="text"
              inputMode="numeric"
              maxLength={5}
              value={draft.insee}
              onChange={(e) => change({ insee: e.target.value })}
              {...invalid('insee')}
              className={INPUT}
            />
          </label>
          <label className="col-span-full flex items-center gap-2">
            <input
              type="checkbox"
              checked={draft.works_financed}
              onChange={(e) => change({ works_financed: e.target.checked })}
              className="size-4 accent-accent"
            />
            Travaux financés par le prêt (sinon payés comptant)
          </label>
        </Group>
        <Group legend="Charges du propriétaire">{COSTS.map(amount)}</Group>
        <Group legend="Crédit et impôt">
          {LOAN.map(amount)}
          <label className="block">
            <span className="text-muted">Régime fiscal</span>
            <Select
              value={draft.tax_regime}
              onChange={(e) => change({ tax_regime: e.target.value })}
              className={INPUT}
            >
              <option value="">Par défaut : {regimeUsed}</option>
              {REGIMES.map(([k, label]) => (
                <option key={k} value={k}>
                  {label}
                </option>
              ))}
            </Select>
          </label>
          <label className="block">
            <span className="text-muted">Tranche d’imposition</span>
            <Select
              value={draft.tax_bracket_pct}
              onChange={(e) => change({ tax_bracket_pct: e.target.value })}
              className={INPUT}
            >
              <option value="">Par défaut : {text(used.tax_bracket_pct)} %</option>
              {BRACKETS.map((b) => (
                <option key={b} value={b}>
                  {b} %
                </option>
              ))}
            </Select>
          </label>
          <label className="col-span-full flex items-center gap-2">
            <input
              type="checkbox"
              checked={draft.new_build}
              onChange={(e) => change({ new_build: e.target.checked })}
              className="size-4 accent-accent"
            />
            Logement neuf (frais de notaire réduits)
          </label>
        </Group>
      </More>
      {problem && (
        <p id={`${id}-problem`} className="text-accent-fg">
          {PROBLEMS[problem]}
        </p>
      )}
      {typeof status === 'object' && status && (
        <p role="alert" className="text-accent-fg">
          Chiffres refusés : {status.refused}
        </p>
      )}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p role="status" aria-live="polite" className="text-muted">
          {status === 'busy'
            ? 'Recalcul…'
            : status === 'saved'
              ? 'Carte recalculée : l’assistant lira vos chiffres.'
              : ''}
        </p>
        {item.edited && (
          <button
            type="button"
            onClick={reset}
            className="rounded-md border border-line px-2 py-1 hover:bg-panel-hover"
          >
            Revenir au calcul de l’assistant
          </button>
        )}
      </div>
    </form>
  )
}

// Stryker disable next-line StringLiteral: the fields' look only, no behaviour hangs on it
const INPUT =
  'mt-0.5 w-full rounded-md border border-line bg-bg px-2 py-1 text-xs pointer-coarse:min-h-11'

/** Fields few people change, closed until asked for. */
function More({ title, children }: { title: string; children: ReactNode }) {
  return (
    <details>
      <summary className="cursor-pointer font-medium hover:text-accent-fg">{title}</summary>
      <div className="mt-2 flex flex-col gap-3">{children}</div>
    </details>
  )
}

/** Fields two by two, level even when a label takes two lines. */
function Group({ legend, children }: { legend?: string; children: ReactNode }) {
  return (
    <fieldset>
      {legend && <legend className="mb-1 font-medium">{legend}</legend>}
      <div className="grid grid-cols-2 items-end gap-2">{children}</div>
    </fieldset>
  )
}

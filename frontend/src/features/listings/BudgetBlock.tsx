import { useId, useState, type ReactNode } from 'react'
import type { ListingFull, PurchaseBudget, RentBudget } from '../../api/client'
import { useListingBudget } from '../../api/listings'
import { Skeleton, SkeletonGroup } from '../../components/Skeleton'
import {
  DURATIONS,
  MAX_DOWN_PAYMENT,
  MAX_RATE,
  readBudget,
  validDownPayment,
  validRate,
  writeBudget,
  type BudgetSettings,
} from '../../lib/budget'
import { useDebounced } from '../../lib/useDebounced'

const eur = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 0 })
const pct = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 2 })

/** What the reader typed, as typed: an empty field leaves the server's default. */
interface Draft {
  downPayment: string
  years: string
  rate: string
}

const text = (v: number | null): string => (v == null ? '' : String(v))

/** A field's figure; `null` when empty, `NaN` when it is not a figure. */
const figure = (typed: string): number | null => (typed.trim() === '' ? null : Number(typed))

/**
 * The settings a draft stands for. A field out of range keeps its last value
 * in range (`last`), so the other fields go on answering while it is fixed.
 */
function settingsOf(draft: Draft, last: BudgetSettings): BudgetSettings {
  const downPayment = figure(draft.downPayment)
  const ratePct = figure(draft.rate)
  return {
    downPayment: validDownPayment(downPayment ?? 0) ? downPayment : last.downPayment,
    years: figure(draft.years),
    ratePct: validRate(ratePct ?? 0) ? ratePct : last.ratePct,
  }
}

/**
 * « Budget » — what the ad costs to finance. On sale: the monthly payment of a
 * loan, with the down payment, the duration and the rate the reader sets. For
 * rent: the income the rent asks for. Every figure comes from the server (the
 * assistant's own calculation); this block only words them and their
 * assumptions. Nothing for a car, or an ad without a price.
 */
export function BudgetBlock({ listing }: { listing: ListingFull }) {
  if (!listing.price || listing.price <= 0) return null
  if (listing.kind === 'for_sale') return <Purchase key={listing.id} id={listing.id} />
  if (listing.kind === 'for_rent') return <Rent id={listing.id} />
  return null
}

function Frame({ children }: { children: ReactNode }) {
  return (
    <section aria-labelledby="budget-title">
      <h2 id="budget-title" className="mb-2 text-lg font-semibold">
        Budget
      </h2>
      <div className="flex flex-col gap-4 rounded-xl border border-line bg-panel p-4">
        {children}
      </div>
    </section>
  )
}

function Loading() {
  return (
    <SkeletonGroup label="Chargement du budget" className="flex flex-col gap-2">
      <Skeleton className="h-3.5 w-32" />
      <Skeleton className="h-7 w-40" />
      <Skeleton className="h-3.5 w-56 max-w-full" />
    </SkeletonGroup>
  )
}

function Unavailable() {
  return <p className="text-sm text-muted">Budget indisponible pour le moment.</p>
}

function Purchase({ id }: { id: string }) {
  const [stored] = useState(readBudget)
  const [draft, setDraft] = useState<Draft>({
    downPayment: text(stored.downPayment),
    years: text(stored.years),
    rate: text(stored.ratePct),
  })
  // What the fields stand for, a mistyped one aside (see settingsOf).
  const [settings, setSettings] = useState(stored)
  const [newBuild, setNewBuild] = useState(false)
  const query = useListingBudget(id, useDebounced(settings, 250), newBuild)
  const budget = query.data?.purchase
  const errors = useId()

  function change(patch: Partial<Draft>) {
    const next = { ...draft, ...patch }
    setDraft(next)
    const valid = settingsOf(next, settings)
    setSettings(valid)
    writeBudget(valid)
  }
  const badDownPayment = !validDownPayment(figure(draft.downPayment) ?? 0)
  const badRate = !validRate(figure(draft.rate) ?? 0)

  return (
    <Frame>
      {budget ? <Payment budget={budget} /> : query.isPending ? <Loading /> : <Unavailable />}
      <form
        aria-label="Réglages du prêt"
        onSubmit={(e) => e.preventDefault()}
        className="grid grid-cols-2 gap-3 @3xl:grid-cols-3"
      >
        <Field
          label="Apport (€)"
          error={
            badDownPayment && (
              <p id={`${errors}-apport`} className={ERROR}>
                Apport : un montant positif, en euros.
              </p>
            )
          }
        >
          <input
            type="number"
            inputMode="numeric"
            min={0}
            max={MAX_DOWN_PAYMENT}
            step={1000}
            placeholder={budget?.down_payment_assumed ? eur.format(budget.down_payment) : undefined}
            value={draft.downPayment}
            onChange={(e) => change({ downPayment: e.target.value })}
            aria-invalid={badDownPayment}
            aria-describedby={badDownPayment ? `${errors}-apport` : undefined}
            className={INPUT}
          />
        </Field>
        <Field label="Durée">
          <select
            value={draft.years || text(budget?.years ?? null)}
            onChange={(e) => change({ years: e.target.value })}
            className={INPUT}
          >
            {/* Until the server has said its default, no duration is claimed. */}
            {!draft.years && !budget && <option value="">…</option>}
            {DURATIONS.map((years) => (
              <option key={years} value={years}>
                {years} ans
              </option>
            ))}
          </select>
        </Field>
        <Field
          label="Taux (% par an)"
          className="max-@3xl:col-span-2"
          error={
            badRate && (
              <p id={`${errors}-taux`} className={ERROR}>
                Taux : entre 0 et {MAX_RATE} % par an.
              </p>
            )
          }
        >
          <input
            type="number"
            inputMode="decimal"
            min={0}
            max={MAX_RATE}
            step={0.05}
            placeholder={
              budget?.rate_indicative ? `${pct.format(budget.rate_pct)} (indicatif)` : undefined
            }
            value={draft.rate}
            onChange={(e) => change({ rate: e.target.value })}
            aria-invalid={badRate}
            aria-describedby={badRate ? `${errors}-taux` : undefined}
            className={INPUT}
          />
        </Field>
        <label className="col-span-full flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={newBuild}
            onChange={(e) => setNewBuild(e.target.checked)}
            className="size-4 accent-accent"
          />
          Logement neuf (frais de notaire réduits)
        </label>
      </form>
      {budget && <PurchaseDetails budget={budget} />}
    </Frame>
  )
}

const INPUT = 'mt-1 w-full rounded-md border border-line bg-bg px-2.5 py-1.5 text-sm'

const ERROR = 'mt-1 text-xs text-accent-fg'

function Field({
  label,
  children,
  className,
  error,
}: {
  label: string
  children: ReactNode
  className?: string
  /** Why the field is refused: under it, and outside its label. */
  error?: ReactNode
}) {
  return (
    <div className={className}>
      <label className="block text-sm">
        <span className="text-muted">{label}</span>
        {children}
      </label>
      {error}
    </div>
  )
}

/** The answer, read out again when a setting changes it. */
function Payment({ budget }: { budget: PurchaseBudget }) {
  return (
    <p role="status" aria-live="polite" aria-atomic="true">
      <span className="block text-xs text-muted">Mensualité estimée</span>
      <span className="block text-2xl font-semibold">
        {eur.format(budget.monthly_payment)} €/mois
      </span>
      <span className="block text-xs text-muted">
        sur {budget.years} ans à {pct.format(budget.rate_pct)} %, dont{' '}
        {eur.format(budget.monthly_insurance)} € d’assurance
      </span>
    </p>
  )
}

function PurchaseDetails({ budget }: { budget: PurchaseBudget }) {
  const age = budget.new_build ? 'neuf' : 'ancien'
  return (
    <>
      <dl className="grid grid-cols-2 gap-3 text-sm @3xl:grid-cols-4">
        <Stat label="Montant emprunté">{eur.format(budget.loan_amount)} €</Stat>
        <Stat label="Frais de notaire" note={`${age}, ${pct.format(budget.notary_pct)} %`}>
          ≈ {eur.format(budget.notary_fees)} €
        </Stat>
        <Stat label="Coût du crédit" note="intérêts et assurance">
          {eur.format(budget.credit_cost)} €
        </Stat>
        <Stat
          label="Revenu net nécessaire"
          note={`${pct.format(budget.debt_ratio_pct)} % d’endettement au plus`}
        >
          {eur.format(budget.income_required)} €/mois
        </Stat>
      </dl>
      {budget.warnings.length > 0 && (
        <ul aria-label="À savoir sur ce prêt" className="flex flex-col gap-1 text-sm">
          {budget.warnings.map((warning) => (
            <li key={warning}>{warning}</li>
          ))}
        </ul>
      )}
      <ul aria-label="Hypothèses du calcul" className={NOTES}>
        <li>
          Apport de {eur.format(budget.down_payment)} €
          {budget.down_payment_assumed && ' (par défaut, 10 % du prix)'}.
        </li>
        <li>
          Prêt sur {budget.years} ans à {pct.format(budget.rate_pct)} %
          {budget.rate_indicative &&
            ' (taux indicatif, à remplacer par celui d’une banque ou d’un courtier)'}
          , assurance {pct.format(budget.insurance_pct)} % par an du capital emprunté.
        </li>
        <li>
          Frais de notaire {pct.format(budget.notary_pct)} % du prix ({age}) et garantie{' '}
          {pct.format(budget.guarantee_pct)} % du prêt, ajoutés au montant à financer.
        </li>
        <li>
          Revenu nécessaire : une mensualité d’au plus {pct.format(budget.debt_ratio_pct)} % du
          revenu net avant impôt, assurance comprise (règle HCSF).
        </li>
        <li>Estimation, pas une offre de prêt.</li>
      </ul>
    </>
  )
}

const NOTES = 'flex list-disc flex-col gap-1 pl-4 text-xs text-muted'

function Rent({ id }: { id: string }) {
  const query = useListingBudget(id, NO_SETTINGS, false)
  const budget = query.data?.rent
  return (
    <Frame>
      {budget ? <Income budget={budget} /> : query.isPending ? <Loading /> : <Unavailable />}
    </Frame>
  )
}

const NO_SETTINGS: BudgetSettings = { downPayment: null, years: null, ratePct: null }

function Income({ budget }: { budget: RentBudget }) {
  return (
    <>
      <p role="status" aria-live="polite" aria-atomic="true">
        <span className="block text-xs text-muted">Revenu net nécessaire</span>
        <span className="block text-2xl font-semibold">
          {eur.format(budget.income_required)} €/mois
        </span>
        <span className="block text-xs text-muted">
          {budget.income_multiple} fois le loyer de {eur.format(budget.rent)} €
        </span>
      </p>
      <ul aria-label="Hypothèses du calcul" className={NOTES}>
        <li>
          Règle usuelle des bailleurs et des assurances loyers impayés : des revenus nets, avant
          impôt, d’au moins {budget.income_multiple} fois le loyer charges comprises.
        </li>
        <li>Si le loyer affiché ne comprend pas les charges, comptez-les en plus.</li>
        <li>Avec un garant (ou la garantie Visale), un bailleur peut accepter davantage.</li>
        <li>Estimation : chaque bailleur fixe ses propres critères.</li>
      </ul>
    </>
  )
}

function Stat({ label, note, children }: { label: string; note?: string; children: ReactNode }) {
  return (
    <div>
      <dt className="text-xs text-muted">{label}</dt>
      <dd className="mt-0.5 font-medium">
        {children}
        {note && <span className="block text-xs font-normal text-muted">{note}</span>}
      </dd>
    </div>
  )
}

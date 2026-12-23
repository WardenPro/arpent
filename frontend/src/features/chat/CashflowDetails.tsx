import type { ReactNode } from 'react'
import type {
  CashflowBlock,
  CashflowItem,
  CashflowLot,
  CashflowPremium,
  CashflowRegime,
  CashflowWorks,
} from '../../api/chats'
import { eur, PCT, RATE, signed, tone } from './money'

/** One subject of the calculation, closed until asked for. */
function Fold({ title, children }: { title: string; children: ReactNode }) {
  return (
    <details className="group border-t border-line">
      <summary className="flex cursor-pointer list-none items-center justify-between gap-2 py-2.5 text-sm hover:text-accent-fg [&::-webkit-details-marker]:hidden">
        {title}
        <span
          aria-hidden="true"
          className="text-muted transition-transform group-open:rotate-90 motion-reduce:transition-none"
        >
          ›
        </span>
      </summary>
      <div className="flex flex-col gap-2 pb-3 text-xs text-muted">{children}</div>
    </details>
  )
}

function Lines({ label, lines }: { label: string; lines: string[] }) {
  return (
    <ul aria-label={label} className="flex list-disc flex-col gap-1 pl-4">
      {lines.map((line) => (
        <li key={line}>{line}</li>
      ))}
    </ul>
  )
}

/** Where the month goes: five lines, the last one is the card's own figure. */
function Month({ item }: { item: CashflowItem }) {
  const m = item.monthly
  const rows: [string, string][] = [
    ['Loyer', signed(m.rent)],
    ['Crédit', signed(-m.loan_payment)],
    ['Charges et mois vides', signed(m.rent_collected - m.rent - m.owner_costs)],
    [m.income_tax < 0 ? 'Économie d’impôt' : 'Impôt', signed(-m.income_tax)],
  ]
  return (
    <Rows caption="Le mois, en moyenne" rows={rows}>
      <tr className="border-t border-line font-semibold">
        <th scope="row" className="py-1.5 pr-2 text-left">
          Il vous reste
        </th>
        <td className={`py-1.5 text-right tabular-nums ${tone(m.cashflow_after_tax)}`}>
          {signed(m.cashflow_after_tax)}
        </td>
      </tr>
    </Rows>
  )
}

/** A name and its figure per line; `children`: the line that sums them up. */
function Rows({
  caption,
  rows,
  children,
}: {
  caption: string
  rows: [string, string][]
  children?: ReactNode
}) {
  return (
    <table className="w-full">
      <caption className="sr-only">{caption}</caption>
      <tbody>
        {rows.map(([label, value]) => (
          <tr key={label} className="align-top">
            <th scope="row" className="py-1.5 pr-2 text-left font-normal text-muted">
              {label}
            </th>
            <td className="py-1.5 text-right text-fg tabular-nums">{value}</td>
          </tr>
        ))}
        {children}
      </tbody>
    </table>
  )
}

/** What the sums take from the ad, each fact with the passage that proves it. */
function Said({ said }: { said: NonNullable<CashflowItem['said']> }) {
  return (
    <ul aria-label="Passages de l’annonce" className="flex flex-col gap-1.5">
      {said.map((s, i) => (
        // Stryker disable next-line StringLiteral: a key is never shown, only kept unique
        <li key={`${s.what}-${i}`}>
          <span className="inline-block text-fg first-letter:uppercase">{s.what}</span> :{' '}
          <q className="italic">{s.quote}</q>
        </li>
      ))}
    </ul>
  )
}

const ORIGIN: Record<CashflowLot['source'], string> = {
  annonce: 'lu dans l’annonce',
  estime: 'estimé',
  utilisateur: 'donné par vous',
}

/** The rent lot by lot, each with where it comes from and the ad's words. */
function Lots({ lots }: { lots: CashflowLot[] }) {
  return (
    <ul aria-label="Loyers par lot" className="flex flex-col gap-1.5">
      {lots.map((lot, i) => (
        // Stryker disable next-line StringLiteral: a key is never shown, only kept unique
        <li key={`${lot.label}-${i}`}>
          <span className="flex items-baseline justify-between gap-2 text-fg">
            <span className="min-w-0 break-words">{lot.label}</span>
            <span className="shrink-0 tabular-nums">{eur(lot.rent_monthly)}</span>
          </span>
          {ORIGIN[lot.source]}
          {lot.charges_monthly > 0 && `, plus ${eur(lot.charges_monthly)} de charges`}
          {lot.quote && (
            <>
              {' '}
              : <q className="italic">{lot.quote}</q>
            </>
          )}
        </li>
      ))}
    </ul>
  )
}

/** The single rent: what the assistant says it is, and the charges taken out of it. */
function Rent({ item }: { item: CashflowItem }) {
  const charges = item.monthly.rent_charges
  return (
    <>
      <p>
        {eur(item.monthly.rent)} par mois
        {charges ? ` hors charges (${eur(charges)} de charges en plus)` : null}.
      </p>
      {item.rent_note && <p>{item.rent_note}</p>}
    </>
  )
}

/** The same property under each tax regime, the best first; those it cannot have, named last. */
function Regimes({ regimes }: { regimes: CashflowRegime[] }) {
  const open = regimes
    .filter((r) => r.available)
    .sort((a, b) => b.cashflow_after_tax - a.cashflow_after_tax)
  const closed = regimes.filter((r) => !r.available)
  return (
    <>
      {open.length > 0 && (
        <ul aria-label="Reste par mois selon le régime" className="flex flex-col gap-1.5">
          {open.map((r) => (
            <li
              key={r.regime}
              aria-current={r.chosen ? 'true' : undefined}
              className="group flex items-baseline justify-between gap-3"
            >
              <span className="min-w-0">
                <span className="inline-block group-aria-[current=true]:font-medium group-aria-[current=true]:text-fg first-letter:uppercase">
                  {r.label}
                </span>
                {r.chosen && ' (retenu)'}
                {r.rent_adjusted && r.rent_monthly != null && `, loyer ${eur(r.rent_monthly)}`}
              </span>
              <span className={`shrink-0 tabular-nums ${tone(r.cashflow_after_tax)}`}>
                {signed(r.cashflow_after_tax)}
              </span>
            </li>
          ))}
        </ul>
      )}
      {closed.length > 0 && <p>Impossible ici : {closed.map((r) => r.short).join(', ')}.</p>}
    </>
  )
}

const PREMIUM_ORIGIN: Record<CashflowPremium['origin'], string> = {
  local: 'mesurée dans la commune',
  national: 'moyenne nationale',
  given: 'donnée avec le calcul',
}

/** The state the rent stands for, and the premium the other regimes' rent was moved by. */
function Furnishing({ item, regimes }: { item: CashflowItem; regimes: CashflowRegime[] }) {
  // A card stored before the state was asked says nothing of it.
  if (item.furnished === undefined) return null
  if (item.furnished === null) {
    return (
      <p>
        État du logement inconnu : même loyer pour tous les régimes, alors qu’un meublé se loue en
        général plus cher.
      </p>
    )
  }
  const state = item.furnished ? 'meublé' : 'non meublé'
  const premium = item.furnished_premium
  if (!premium || !regimes.some((r) => r.rent_adjusted)) {
    return <p>Loyer d’un logement {state}, le même pour tous les régimes.</p>
  }
  return (
    <p>
      Loyer d’un logement {state} ; ajusté pour les régimes{' '}
      {item.furnished ? 'de location nue' : 'du meublé'}. Prime du meublé :{' '}
      {RATE.format(premium.pct)} %, {PREMIUM_ORIGIN[premium.origin]}
      {premium.origin !== 'given' && (
        <>
          {' '}
          (source : <PremiumSource premium={premium} />)
        </>
      )}
      .{premium.note && <span className="block">{premium.note}</span>}
    </p>
  )
}

function PremiumSource({ premium }: { premium: CashflowPremium }) {
  // Only an https page: whatever a stored card holds, nothing else becomes a link.
  if (!premium.source_url?.startsWith('https://')) return premium.source
  return (
    <a
      href={premium.source_url}
      target="_blank"
      rel="noopener noreferrer"
      className="underline hover:text-fg"
    >
      {premium.source}
    </a>
  )
}

const WORKS_TAX: Record<CashflowWorks['tax'], string> = {
  deducted: 'déduits des loyers la première année',
  depreciated: 'amortis en LMNP au réel',
  none: 'sans effet sur l’impôt en micro',
}

const COSTS: [keyof CashflowItem['owner_costs_detail'], string][] = [
  ['property_tax', 'Taxe foncière'],
  ['co_ownership', 'Copropriété'],
  ['insurance', 'Assurance du propriétaire'],
  ['maintenance', 'Entretien'],
  ['management', 'Gestion'],
]

/** The figures of the purchase and of a year, those the month does not say. */
function figuresOf(item: CashflowItem): [string, string][] {
  const { loan, works, yields: y, annual } = item
  return [
    ['Prix', eur(item.price)],
    ['Prêt', `${eur(loan.amount)} sur ${loan.years} ans à ${RATE.format(loan.rate_pct)}\u00a0%`],
    ...(works ? [['Travaux à l’achat', eur(works.cost)] as [string, string]] : []),
    ...COSTS.filter(([k]) => item.owner_costs_detail[k] > 0).map(([k, label]): [string, string] => [
      label,
      `${eur(item.owner_costs_detail[k])} par an`,
    ]),
    ['Reste avant impôt', `${signed(annual.cashflow_before_tax)} par an`],
    ['Reste après impôt', `${signed(annual.cashflow_after_tax)} par an`],
    ['Rendement brut', `${PCT.format(y.gross_pct)}\u00a0%`],
    ['Rendement net', `${PCT.format(y.net_pct)}\u00a0%`],
    ['Rendement après impôt', `${PCT.format(y.net_after_tax_pct)}\u00a0%`],
  ]
}

/**
 * What stands behind the card's one figure: the month in five lines, then each
 * subject under its own title, closed. `block` holds the lines said of the
 * whole card, shown with each property's own.
 */
export function CashflowDetails({
  id,
  item,
  block,
}: {
  id: string
  item: CashflowItem
  block: CashflowBlock
}) {
  const { changes, checks = [], lots, regimes, said, works } = item
  const alerts = [...checks, ...item.warnings, ...block.warnings]
  return (
    <div id={id} className="mt-4">
      <div className="text-sm">
        <Month item={item} />
      </div>
      <div className="mt-3">
        {changes && changes.length > 0 && (
          <Fold title="Ce que vous avez changé">
            <Lines label="Vos chiffres" lines={changes} />
          </Fold>
        )}
        {alerts.length > 0 && (
          <Fold title="À vérifier et à savoir">
            <Lines label="À vérifier et à savoir" lines={alerts} />
          </Fold>
        )}
        {said && said.length > 0 && (
          <Fold title="Ce que dit l’annonce">
            <Said said={said} />
          </Fold>
        )}
        {lots && lots.length > 0 ? (
          <Fold title="Les loyers">
            <Lots lots={lots} />
          </Fold>
        ) : (
          <Fold title="Le loyer">
            <Rent item={item} />
          </Fold>
        )}
        {regimes && regimes.length > 0 && (
          <Fold title="L’impôt">
            <Regimes regimes={regimes} />
            <Furnishing item={item} regimes={regimes} />
          </Fold>
        )}
        <Fold title="Tous les chiffres">
          <Rows caption="Tous les chiffres" rows={figuresOf(item)} />
          {works && (
            <p>
              Travaux {works.financed ? 'financés par le prêt' : 'payés comptant'},{' '}
              {WORKS_TAX[works.tax]}.
            </p>
          )}
        </Fold>
        <Fold title="Les hypothèses du calcul">
          <Lines
            label="Hypothèses"
            lines={[
              block.subtitle || `Première année, ${block.regime}.`,
              ...item.assumptions,
              ...block.assumptions,
            ]}
          />
        </Fold>
      </div>
    </div>
  )
}

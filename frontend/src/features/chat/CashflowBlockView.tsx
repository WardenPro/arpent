import { useId, useRef, useState } from 'react'
import { Link } from 'react-router'
import {
  saveCashflowFigures,
  useStoreCard,
  type CardPlace,
  type CashflowBlock,
  type CashflowFigures,
  type CashflowItem,
  type CashflowLot,
  type CashflowPremium,
  type CashflowRegime,
  type CashflowWorks,
} from '../../api/chats'
import { useListingOrigin } from '../listings/opener'
import { CashflowEditor } from './CashflowEditor'
import { eur, PCT, RATE, signed } from './money'

function tone(v: number): string {
  return v < 0 ? 'text-red-500' : 'text-success-fg'
}

const COSTS: [keyof CashflowItem['owner_costs_detail'], string][] = [
  ['property_tax', 'taxe foncière'],
  ['co_ownership', 'copropriété'],
  ['insurance', 'assurance PNO'],
  ['maintenance', 'entretien'],
  ['management', 'gestion'],
]

/** The same property under each tax regime: the one chosen is rarely the only
 * one worth seeing, and the furnished let often turns the result around. */
function Regimes({ regimes }: { regimes: CashflowRegime[] }) {
  return (
    <p className="mt-1 text-xs text-muted">
      Après impôt selon le régime :{' '}
      {regimes.map((r, i) => (
        <span key={r.regime} title={r.label}>
          {i > 0 && ' · '}
          {r.short}{' '}
          {r.available ? (
            <strong
              aria-current={r.chosen ? 'true' : undefined}
              className={['tabular-nums', tone(r.cashflow_after_tax), r.chosen && 'underline']
                .filter(Boolean)
                .join(' ')}
            >
              {signed(r.cashflow_after_tax)}
            </strong>
          ) : (
            <span>impossible ici</span>
          )}
        </span>
      ))}
    </p>
  )
}

/** The same comparison once each regime says the rent it was computed on. */
function RegimeRents({ regimes }: { regimes: CashflowRegime[] }) {
  return (
    <table className="mt-2 w-full text-xs">
      <caption className="text-left text-muted">Après impôt selon le régime</caption>
      <thead className="text-muted">
        <tr>
          <th scope="col" className="py-0.5 pr-2 text-left font-normal">
            Régime
          </th>
          <th scope="col" className="py-0.5 pr-2 text-right font-normal">
            Loyer retenu
          </th>
          <th scope="col" className="py-0.5 text-right font-normal">
            Par mois
          </th>
        </tr>
      </thead>
      <tbody>
        {regimes.map((r) => (
          <tr key={r.regime} aria-current={r.chosen ? 'true' : undefined} className="align-top">
            <th scope="row" title={r.label} className="py-0.5 pr-2 text-left font-normal">
              {r.short}
              {r.chosen && <span className="text-muted"> (choisi)</span>}
            </th>
            <td className="py-0.5 pr-2 text-right tabular-nums">
              {r.rent_adjusted && (
                <>
                  <span className="rounded-full bg-accent/15 px-1.5 py-0.5 text-[10px] font-medium text-accent-fg">
                    ajusté
                  </span>{' '}
                </>
              )}
              {r.rent_monthly != null && eur(r.rent_monthly)}
            </td>
            <td className="py-0.5 text-right tabular-nums">
              {r.available ? (
                <strong className={tone(r.cashflow_after_tax)}>
                  {signed(r.cashflow_after_tax)}
                </strong>
              ) : (
                <span className="text-muted">impossible ici</span>
              )}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

const PREMIUM_ORIGIN: Record<CashflowPremium['origin'], string> = {
  local: 'mesurée dans la commune',
  national: 'moyenne nationale',
  given: 'donnée avec le calcul',
}

/** The state the rent stands for, and the premium the other regimes' rent was moved by. */
function Furnishing({ item }: { item: CashflowItem }) {
  // A card stored before the state was asked says nothing of it.
  if (item.furnished === undefined) return null
  if (item.furnished === null) {
    return (
      <p className="mt-1 text-xs text-muted">
        État du logement inconnu : même loyer pour tous les régimes, alors qu’un meublé se loue en
        général plus cher.
      </p>
    )
  }
  const state = item.furnished ? 'meublé' : 'non meublé'
  const premium = item.furnished_premium
  if (!premium || !item.regimes?.some((r) => r.rent_adjusted)) {
    return (
      <p className="mt-1 text-xs text-muted">
        Loyer d’un logement {state}, le même pour tous les régimes.
      </p>
    )
  }
  return (
    <p className="mt-1 text-xs text-muted">
      Loyer d’un logement {state} ; ajusté pour les régimes{' '}
      {item.furnished ? 'de location nue' : 'du meublé'}. Prime du meublé :{' '}
      <strong className="text-fg">{RATE.format(premium.pct)} %</strong>,{' '}
      {PREMIUM_ORIGIN[premium.origin]}
      {premium.origin !== 'given' && (
        <>
          {' '}
          (source : <PremiumSource premium={premium} />)
        </>
      )}
      .{premium.note && <span className="block text-[11px]">{premium.note}</span>}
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

/** Works at purchase are no monthly flow: said under the month, with how
 * they were paid and what the regime does with them. */
function Works({ works }: { works: CashflowWorks }) {
  return (
    <p className="mt-1 text-muted">
      Travaux à l’achat {eur(works.cost)},{' '}
      {works.financed ? 'financés par le prêt' : 'payés comptant'}, {WORKS_TAX[works.tax]}
    </p>
  )
}

/** Where the month goes, from the rent to what is left after tax. */
function Breakdown({ item }: { item: CashflowItem }) {
  const m = item.monthly
  const costs = COSTS.filter(([k]) => item.owner_costs_detail[k] > 0)
    .map(([k, label]) => `${label} ${eur(item.owner_costs_detail[k])}`)
    .join(', ')
  const rows: [string, number, string?][] = [
    ['Loyer', m.rent],
    ['Vacance et impayés', m.rent_collected - m.rent],
    ['Charges du propriétaire', -m.owner_costs, costs ? `par an : ${costs}` : undefined],
    [
      'Mensualité du crédit',
      -m.loan_payment,
      `${eur(item.loan.amount)} sur ${item.loan.years} ans à ${RATE.format(item.loan.rate_pct)} %`,
    ],
  ]
  return (
    <table className="mt-2 w-full text-xs">
      <tbody>
        {rows.map(([label, v, note]) => (
          <tr key={label} className="align-top">
            <th scope="row" className="py-0.5 pr-2 text-left font-normal text-muted">
              {label}
              {note && <span className="block text-[11px] opacity-80">{note}</span>}
            </th>
            <td className="py-0.5 text-right tabular-nums">{signed(v)}</td>
          </tr>
        ))}
        <tr className="border-t border-line font-medium">
          <th scope="row" className="py-0.5 pr-2 text-left">
            Avant impôt
          </th>
          <td className={`py-0.5 text-right tabular-nums ${tone(m.cashflow_before_tax)}`}>
            {signed(m.cashflow_before_tax)}
          </td>
        </tr>
        <tr>
          <th scope="row" className="py-0.5 pr-2 text-left font-normal text-muted">
            {m.income_tax < 0
              ? 'Économie d’impôt (déficit imputé sur le revenu global)'
              : 'Impôt et prélèvements sociaux'}
          </th>
          <td className="py-0.5 text-right tabular-nums">{signed(-m.income_tax)}</td>
        </tr>
        <tr className="border-t border-line font-semibold">
          <th scope="row" className="py-0.5 pr-2 text-left">
            Après impôt
          </th>
          <td className={`py-0.5 text-right tabular-nums ${tone(m.cashflow_after_tax)}`}>
            {signed(m.cashflow_after_tax)}
          </td>
        </tr>
      </tbody>
    </table>
  )
}

const ORIGIN: Record<CashflowLot['source'], [string, string]> = {
  annonce: ['annonce', 'bg-success/15 text-success-fg'],
  estime: ['estimé', 'bg-accent/15 text-accent-fg'],
  utilisateur: ['donné', 'bg-panel-hover text-muted'],
}

/** The rent lot by lot, each with where it comes from: the ad (and its words), an estimate, the person. */
function Lots({ lots }: { lots: CashflowLot[] }) {
  return (
    <ul aria-label="Loyers par lot" className="mt-2 flex flex-col gap-1 text-xs">
      {lots.map((lot, i) => {
        const [origin, colour] = ORIGIN[lot.source]
        return (
          // Stryker disable next-line StringLiteral: a key is never shown, only kept unique
          <li key={`${lot.label}-${i}`} className="flex flex-col">
            <span className="flex items-baseline justify-between gap-2">
              <span className="min-w-0 break-words">{lot.label}</span>
              <span className="shrink-0 tabular-nums">
                {eur(lot.rent_monthly)} HC
                {lot.charges_monthly > 0 && (
                  <span className="text-muted"> + {eur(lot.charges_monthly)} ch.</span>
                )}{' '}
                <span className={`rounded-full px-1.5 py-0.5 text-[10px] font-medium ${colour}`}>
                  {origin}
                </span>
              </span>
            </span>
            {lot.quote && <q className="text-[11px] italic text-muted">{lot.quote}</q>}
          </li>
        )
      })}
    </ul>
  )
}

/** What the ad says and the result does not hold: read before the figures are
 * trusted, so never folded under « Détail du mois ». */
function Checks({ checks }: { checks: string[] }) {
  return (
    <div className="mt-2 rounded-md bg-accent/15 px-2 py-1.5 text-xs">
      <p className="font-medium text-accent-fg">À vérifier avant de s’y fier</p>
      <ul aria-label="À vérifier" className="mt-1 flex list-disc flex-col gap-1 pl-4">
        {checks.map((c) => (
          <li key={c}>{c}</li>
        ))}
      </ul>
    </div>
  )
}

/** What the sums take from the ad: the facts at a glance, their passages one click away. */
function Said({ said }: { said: NonNullable<CashflowItem['said']> }) {
  return (
    <details className="mt-2 text-xs">
      <summary className="cursor-pointer text-muted hover:text-fg">
        Lu dans l’annonce : <span className="text-fg">{said.map((s) => s.what).join(', ')}</span>
      </summary>
      <ul aria-label="Passages de l’annonce" className="mt-1 flex flex-col gap-1 pl-4">
        {said.map((s, i) => (
          // Stryker disable next-line StringLiteral: a key is never shown, only kept unique
          <li key={`${s.what}-${i}`}>
            {s.what} : <q className="italic text-muted">{s.quote}</q>
          </li>
        ))}
      </ul>
    </details>
  )
}

/** Changing a property's figures, when the card is stored and kept them. */
interface Edit {
  terms: Partial<CashflowFigures>
  /** `null`: back to the assistant's figures. */
  save: (figures: CashflowFigures | null) => Promise<void>
}

function Rental({ item, best, edit }: { item: CashflowItem; best: boolean; edit?: Edit }) {
  const [open, setOpen] = useState(false)
  const formId = useId()
  const origin = useListingOrigin()
  const m = item.monthly
  const y = item.yields
  const label = item.listing_id ? (
    <Link
      to={`/annonces/${encodeURIComponent(item.listing_id)}`}
      state={origin}
      className="hover:text-accent hover:underline"
    >
      {item.label}
    </Link>
  ) : (
    item.label
  )
  return (
    <article aria-label={item.label} className="rounded-lg border border-line p-3">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="text-sm font-semibold">{label}</h3>
          <p className="text-xs text-muted">
            {eur(item.price)} · loyer {eur(m.rent)}
            {m.rent_charges ? ` HC (+ ${eur(m.rent_charges)} de charges)` : null}/mois
            {item.rent_note && <span className="block">{item.rent_note}</span>}
          </p>
          {best && (
            <span className="mt-1 inline-block rounded-full bg-success/15 px-2 py-0.5 text-[11px] font-medium text-success-fg">
              Meilleur cash-flow
            </span>
          )}
          {item.changes && item.changes.length > 0 && (
            <div className="mt-1 text-[11px]">
              <span className="inline-block rounded-full bg-accent/15 px-2 py-0.5 font-medium text-accent-fg">
                Modifié par vous
              </span>
              <ul aria-label="Vos chiffres" className="mt-1 list-disc pl-4 text-muted">
                {item.changes.map((c) => (
                  <li key={c}>{c}</li>
                ))}
              </ul>
            </div>
          )}
        </div>
        <div className="shrink-0 text-right">
          <p className={`text-lg font-bold tabular-nums ${tone(m.cashflow_after_tax)}`}>
            {signed(m.cashflow_after_tax)}
            <span className="text-xs font-normal text-muted">/mois</span>
          </p>
          <p className="text-[11px] text-muted">
            après impôt · {signed(item.annual.cashflow_after_tax)}/an
          </p>
        </div>
      </div>

      {item.lots && item.lots.length > 0 && <Lots lots={item.lots} />}
      {item.said && item.said.length > 0 && <Said said={item.said} />}
      {item.checks && item.checks.length > 0 && <Checks checks={item.checks} />}

      <dl className="mt-2 grid grid-cols-3 gap-2 text-center text-xs">
        <div className="rounded-md bg-panel-hover px-1 py-1">
          <dt className="text-muted">Avant impôt</dt>
          <dd className={`font-medium tabular-nums ${tone(m.cashflow_before_tax)}`}>
            {signed(m.cashflow_before_tax)}
          </dd>
        </div>
        <div className="rounded-md bg-panel-hover px-1 py-1">
          <dt className="text-muted">Impôt</dt>
          <dd className="font-medium tabular-nums">{signed(-m.income_tax)}</dd>
        </div>
        <div className="rounded-md bg-panel-hover px-1 py-1">
          <dt className="text-muted">Crédit</dt>
          <dd className="font-medium tabular-nums">{signed(-m.loan_payment)}</dd>
        </div>
      </dl>

      <p className="mt-2 text-xs text-muted">
        Rendement brut <strong className="text-fg">{PCT.format(y.gross_pct)} %</strong> · net{' '}
        <strong className="text-fg">{PCT.format(y.net_pct)} %</strong> · après impôt{' '}
        <strong className="text-fg">{PCT.format(y.net_after_tax_pct)} %</strong>
      </p>

      {item.regimes &&
        item.regimes.length > 0 &&
        (item.regimes.some((r) => r.rent_monthly != null) ? (
          <RegimeRents regimes={item.regimes} />
        ) : (
          <Regimes regimes={item.regimes} />
        ))}
      <Furnishing item={item} />

      <details className="mt-1 text-xs">
        <summary className="cursor-pointer text-muted hover:text-fg">Détail du mois</summary>
        <Breakdown item={item} />
        {item.works && <Works works={item.works} />}
        {[...item.assumptions, ...item.warnings].length > 0 && (
          <ul className="mt-2 list-disc pl-4 text-muted">
            {[...item.assumptions, ...item.warnings].map((a) => (
              <li key={a}>{a}</li>
            ))}
          </ul>
        )}
      </details>

      {edit && (
        <>
          <button
            type="button"
            aria-expanded={open}
            aria-controls={formId}
            onClick={() => setOpen((o) => !o)}
            className="mt-2 rounded-md border border-line px-2 py-1 text-xs hover:bg-panel-hover"
          >
            {open ? 'Fermer' : 'Modifier'}{' '}
            <span className="sr-only">les chiffres de {item.label}</span>
          </button>
          {open && (
            <CashflowEditor
              id={formId}
              item={item}
              terms={edit.terms}
              onSave={edit.save}
              onReset={() => edit.save(null)}
            />
          )}
        </>
      )}
    </article>
  )
}

/**
 * The cash-flow the site computed for one or more rentals
 * (`ui_tools.present_cashflow`): per property, the monthly cash-flow after
 * tax first, its sign in colour, then what makes it, and the shared
 * assumptions once, below. The text of the answer keeps the opinion.
 */
export function CashflowBlockView({ block, chatId }: { block: CashflowBlock; chatId?: string }) {
  const place = block.place
  // A card being streamed, or stored before its figures were kept: shown only.
  if (chatId && place && block.items.every((i) => i.inputs)) {
    return <EditableCard block={block} chatId={chatId} place={place} />
  }
  return <Card block={block} />
}

/** A stored card: each property can be changed, the server computes it again. */
function EditableCard({
  block,
  chatId,
  place,
}: {
  block: CashflowBlock
  chatId: string
  place: CardPlace
}) {
  const store = useStoreCard(chatId)
  // The last change sent wins: an earlier answer arriving late is dropped.
  const latest = useRef(0)
  const editOf = (n: number): Edit => ({
    terms: block.terms ?? {},
    save: async (figures) => {
      // Stryker disable next-line UpdateOperator: only equality with the last one sent counts
      const sent = ++latest.current
      try {
        const card = await saveCashflowFigures(chatId, place, n, figures)
        if (sent === latest.current) store(place, card)
      } catch (e) {
        if (sent === latest.current) throw e
      }
    },
  })
  return <Card block={block} editOf={editOf} />
}

function Card({ block, editOf }: { block: CashflowBlock; editOf?: (n: number) => Edit }) {
  const items = block.items
  const top = Math.max(...items.map((i) => i.monthly.cashflow_after_tax))
  const ties = items.filter((i) => i.monthly.cashflow_after_tax === top).length
  return (
    <section
      aria-label={block.title}
      className="max-w-xl rounded-xl border border-line bg-panel p-3"
    >
      <h2 className="text-sm font-semibold">{block.title}</h2>
      <p className="text-xs text-muted">{block.subtitle || `Première année, ${block.regime}`}</p>
      <div className="mt-3 flex flex-col gap-2">
        {items.map((item, i) => (
          <Rental
            // Stryker disable next-line StringLiteral: a key is never shown, only kept unique
            key={`${item.label}-${i}`}
            item={item}
            edit={editOf?.(i)}
            best={
              items.length > 1 && top > 0 && ties === 1 && item.monthly.cashflow_after_tax === top
            }
          />
        ))}
      </div>
      {block.warnings.length > 0 && (
        <ul className="mt-3 list-disc pl-4 text-xs text-accent-fg">
          {block.warnings.map((w) => (
            <li key={w}>{w}</li>
          ))}
        </ul>
      )}
      {block.assumptions.length > 0 && (
        <details className="mt-2 text-xs">
          <summary className="cursor-pointer text-muted hover:text-fg">
            Hypothèses ({block.assumptions.length})
          </summary>
          <ul className="mt-1 list-disc pl-4 text-muted">
            {block.assumptions.map((a) => (
              <li key={a}>{a}</li>
            ))}
          </ul>
        </details>
      )}
    </section>
  )
}

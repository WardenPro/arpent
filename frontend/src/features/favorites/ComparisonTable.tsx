import { useQueries, type UseQueryResult } from '@tanstack/react-query'
import { Check, X } from 'lucide-react'
import { useState } from 'react'
import { Link, useLocation } from 'react-router'
import { ApiError, imageUrl, type PurchaseBudget } from '../../api/client'
import { budgetQuery, environsQuery, listingQuery } from '../../api/listings'
import { PlaceholderPhoto, SafePhoto } from '../../components/PlaceholderPhoto'
import { Skeleton } from '../../components/Skeleton'
import { readBudget } from '../../lib/budget'
import { bestOf, compareUrl, MIN_COMPARED } from '../../lib/comparison'
import { describe, place } from '../../lib/format'
import { useListingOrigin } from '../listings/opener'
import { NOT_KEPT, rowsFor, type Column, type Row, type Source } from './rows'
import { StageSelect } from './StageSelect'
import type { Compared } from './useCompared'

/** A refusal (404: the ad left the cache, no budget for it) is an answer: there is nothing to know. */
function source<T>(q: UseQueryResult<T>): Source<T> {
  const refused = q.error instanceof ApiError && q.error.status === 404
  return { data: q.data, loading: q.isPending, failed: q.isError && !refused }
}

/**
 * Two to four ads of one kind side by side, with what is known of each: the
 * comparison page, and an answer of the assistant. Their stage, visit, offer
 * and note are the reader's own, on the ads they kept.
 */
export function ComparisonTable({
  ads,
  removable = false,
}: {
  ads: Compared[]
  /** Each ad can be taken out: the page's address then names the others. */
  removable?: boolean
}) {
  // The settings of the reader's own « Budget » block, as on each ad's page.
  const [settings] = useState(readBudget)
  const kind = ads[0]!.card.kind
  const sale = kind === 'for_sale'
  const tracked = ads.some((a) => a.favorite)
  const ids = ads.map((a) => a.card.id)
  const details = useQueries({ queries: ids.map((id) => listingQuery(id)) })
  const budgets = useQueries({
    queries: ids.map((id) => budgetQuery(id, sale ? settings : undefined)),
  })
  const environs = useQueries({ queries: ids.map((id) => environsQuery(id)) })
  const columns: Column[] = ads.map(({ card, favorite }, i) => ({
    favorite,
    card: details[i]!.data?.listing ?? card,
    detail: source(details[i]!),
    budget: source(budgets[i]!),
    environs: source(environs[i]!),
  }))
  const rent = columns.map((c) => c.budget.data?.rent).find(Boolean)
  const loan = columns.map((c) => c.budget.data?.purchase).find(Boolean)

  return (
    <div className="@container/table">
      <div
        // Not a region: a conversation may hold several.
        role="group"
        aria-label="Tableau comparatif"
        // Four ads are wider than a phone: the table scrolls, by keyboard too.
        tabIndex={0}
        className="overflow-x-auto overscroll-x-contain rounded-xl border border-line bg-panel"
      >
        <table className="w-full table-fixed border-separate border-spacing-0 text-sm">
          {/* On a phone the third ad shows its edge: one sees there is more to scroll to. */}
          <colgroup>
            <col className="w-22 @3xl/table:w-48" />
            {
              // Stryker disable next-line ArrowFunction: the columns' widths only, no behaviour hangs on it
              ids.map((id) => (
                <col key={id} className="w-34 @3xl/table:w-52" />
              ))
            }
          </colgroup>
          <thead>
            <tr>
              <td className={LABEL} />
              {columns.map((c) => (
                <th
                  key={c.card.id}
                  scope="col"
                  className="p-2 text-left align-top font-normal @3xl/table:p-3"
                >
                  <AdHead
                    column={c}
                    // Stryker disable next-line ArrayDeclaration: one ad left is as few as none, no way out is shown
                    others={removable ? ids.filter((id) => id !== c.card.id) : []}
                  />
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {tracked && (
              <tr>
                <RowLabel label="Étape" />
                {columns.map((c) => (
                  <td key={c.card.id} className={CELL}>
                    {c.favorite ? (
                      <StageSelect favorite={c.favorite} name={nameOf(c)} bare />
                    ) : (
                      NOT_KEPT
                    )}
                  </td>
                ))}
              </tr>
            )}
            {rowsFor(kind, tracked).map((row) => (
              <CompareRow key={row.label} row={row} columns={columns} />
            ))}
          </tbody>
        </table>
      </div>
      <ul className="mt-3 flex list-disc flex-col gap-1 pl-4 text-xs text-muted">
        <li>
          En vert, un repère et non un conseil : le plus bas, le plus proche ou le mieux classé de
          la ligne. {sale ? 'Un prix' : 'Un loyer'} loin sous le marché a souvent une raison (état,
          travaux, emplacement).
        </li>
        {loan && <li>{assumptions(loan)}</li>}
        {rent && (
          <li>
            Revenu net nécessaire : {pct.format(rent.income_multiple)} fois le loyer, l’usage des
            bailleurs.
          </li>
        )}
        <li>
          Distances depuis une position floutée par le site, à quelques centaines de mètres près.
          Une partie des risques est connue par commune, pas pour le bien lui-même.
        </li>
      </ul>
    </div>
  )
}

const pct = new Intl.NumberFormat('fr-FR')

/** What the payments rest on: the reader's settings, or the server's own. */
function assumptions(loan: PurchaseBudget): string {
  const down = loan.down_payment_assumed
    ? 'apport de 10 % du prix (par défaut)'
    : `apport de ${pct.format(loan.down_payment)} €`
  const rate = `${pct.format(loan.rate_pct)} %${loan.rate_indicative ? ' (taux indicatif)' : ''}`
  return (
    `Mensualité : prêt sur ${loan.years} ans à ${rate}, ${down}, frais de notaire compris. ` +
    'Ces réglages se changent dans le bloc « Budget » d’une annonce.'
  )
}

// The labels stay in place while the ads scroll past them.
const LABEL =
  'sticky left-0 z-10 border-r border-line bg-panel p-2 text-left align-top @3xl/table:p-3'
// Stryker disable next-line StringLiteral: the look only, no behaviour hangs on it
const CELL = 'border-t border-line p-2 align-top wrap-break-word @3xl/table:p-3'

function RowLabel({ label, basis }: { label: string; basis?: string }) {
  return (
    <th scope="row" className={`${LABEL} border-t text-xs font-medium @3xl/table:text-sm`}>
      {label}
      {basis && <span className="block text-xs font-normal text-muted">{basis}</span>}
    </th>
  )
}

function CompareRow({ row, columns }: { row: Row; columns: Column[] }) {
  const best = row.best ? bestOf(columns.map(row.best.value), row.best.is) : []
  return (
    <tr>
      <RowLabel label={row.label} basis={row.basis} />
      {columns.map((c, i) => (
        <td key={c.card.id} className={CELL}>
          <Cell row={row} column={c} />
          {best[i] && <Best word={row.best!.word} />}
        </td>
      ))}
    </tr>
  )
}

function Cell({ row, column }: { row: Row; column: Column }) {
  const content = row.cell(column)
  if (content != null) return content
  const from = row.source && column[row.source]
  if (from?.loading) return <Skeleton className="h-4 w-20 animate-pulse" />
  return (
    <span className="text-muted">
      {from?.failed ? 'Indisponible pour le moment' : (row.missing ?? 'Non renseigné')}
    </span>
  )
}

function Best({ word }: { word: string }) {
  return (
    <span className="mt-1 flex w-fit items-center gap-1 rounded-full bg-success/15 px-2 py-0.5 text-xs font-medium text-success-fg">
      <Check size={12} aria-hidden /> {word}
    </span>
  )
}

const nameOf = ({ card, favorite, detail }: Column) =>
  detail.data ? describe(card) : (favorite?.title ?? describe(card))

// Stryker disable next-line StringLiteral: another word in place of '' adds a class no rule styles
const NO_CLASS = ''

function AdHead({ column, others }: { column: Column; others: string[] }) {
  const { card, detail } = column
  const { state } = useLocation()
  const origin = useListingOrigin()
  const photo = card.images[0]
  const name = nameOf(column)
  const gone = card.removed_at || (!detail.loading && !detail.failed && !detail.data)
  return (
    <div className="flex flex-col gap-1.5">
      <div className="relative aspect-[4/3] max-h-36 overflow-hidden rounded-lg bg-panel-hover @3xl/table:max-h-none">
        {photo ? (
          <SafePhoto
            src={imageUrl(photo)}
            alt=""
            seed={card.id}
            className={`absolute inset-0 size-full object-cover ${gone ? 'opacity-50 grayscale' : NO_CLASS}`}
          />
        ) : (
          <PlaceholderPhoto seed={card.id} label="" className="absolute inset-0 size-full" />
        )}
        {others.length >= MIN_COMPARED && (
          <Link
            to={compareUrl(others)}
            replace
            state={state}
            aria-label={`Ne plus comparer : ${name}`}
            className="absolute top-1.5 right-1.5 rounded-full bg-black/45 p-1.5 text-white backdrop-blur hover:bg-black/65"
          >
            <X size={14} aria-hidden />
          </Link>
        )}
      </div>
      <Link
        to={`/annonces/${encodeURIComponent(card.id)}`}
        state={origin}
        className="font-medium text-balance underline-offset-2 hover:underline"
      >
        {name}
      </Link>
      <span className="text-xs text-muted">{place(card)}</span>
      {gone && (
        <span className="text-xs font-medium text-accent-fg">
          {card.removed_at ? 'Annonce retirée' : 'Annonce introuvable'}
        </span>
      )}
    </div>
  )
}

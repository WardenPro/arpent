import { useQueries, type UseQueryResult } from '@tanstack/react-query'
import { ArrowLeft, Check, X } from 'lucide-react'
import { useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import { cardOf, useFavorites } from '../../api/account'
import { ApiError, imageUrl, type PurchaseBudget } from '../../api/client'
import { budgetQuery, environsQuery, listingQuery } from '../../api/listings'
import { PlaceholderPhoto, SafePhoto } from '../../components/PlaceholderPhoto'
import { Skeleton, SkeletonGroup } from '../../components/Skeleton'
import { readBudget } from '../../lib/budget'
import {
  bestOf,
  comparable,
  compareUrl,
  MAX_COMPARED,
  MIN_COMPARED,
  readIds,
} from '../../lib/comparison'
import { describe, formatCount, place } from '../../lib/format'
import { FAVORITES_PAGE } from '../../lib/nav'
import { rowsFor, type Column, type Row, type Source } from './rows'
import { StageSelect } from './StageSelect'

/**
 * `/favoris/comparer?biens=a,b` — two to four favourites side by side. The
 * address names them, so the comparison can be kept, reopened or shared
 * between one's own devices; an ad that is not a favourite is not shown.
 */
export function ComparePage() {
  const [params] = useSearchParams()
  const query = useFavorites()
  const asked = readIds(params.get('biens'))
  const kept = asked.flatMap((id) => query.data?.find((f) => f.id === id) ?? [])
  const kind = kept.map((f) => f.kind).find(comparable)
  const shown = kept.filter((f) => f.kind === kind).slice(0, MAX_COMPARED)
  const ids = shown.map((f) => f.id)
  const left = asked.length - shown.length

  return (
    <div className="workspace-page">
      <Link
        to={ids.length > 0 ? `${FAVORITES_PAGE}?choix=${ids.join(',')}` : FAVORITES_PAGE}
        className="-my-2 mb-2 inline-flex items-center gap-1 py-2 text-sm text-muted hover:text-fg"
      >
        <ArrowLeft size={15} aria-hidden /> Favoris
      </Link>
      <h1 className="text-2xl font-semibold tracking-tight">Comparer</h1>
      {query.isPending ? (
        <SkeletonGroup label="Chargement de la comparaison…" className="mt-5 space-y-3">
          <Skeleton className="h-40 w-full" />
          <Skeleton className="h-64 w-full" />
        </SkeletonGroup>
      ) : query.isError ? (
        <p role="alert" className="mt-5 text-sm">
          Les favoris ne se chargent pas.
        </p>
      ) : (
        <>
          {left > 0 && (
            <p role="status" className="mt-3 text-sm text-accent-fg">
              {formatCount(left, 'bien laissé', 'biens laissés')} de côté : on compare des favoris,
              ventes entre elles ou locations entre elles, {MAX_COMPARED} au plus.
            </p>
          )}
          {shown.length < MIN_COMPARED ? (
            <p className="mt-5 text-sm text-muted">
              Choisissez au moins deux biens dans vos favoris pour les comparer.
            </p>
          ) : (
            // Its own state per set of ads: nothing of one comparison shows in another.
            <Comparison key={ids.join()} favorites={shown} />
          )}
        </>
      )}
    </div>
  )
}

/** A refusal (404: the ad left the cache, no budget for it) is an answer: there is nothing to know. */
function source<T>(q: UseQueryResult<T>): Source<T> {
  const refused = q.error instanceof ApiError && q.error.status === 404
  return { data: q.data, loading: q.isPending, failed: q.isError && !refused }
}

function Comparison({ favorites }: { favorites: Column['favorite'][] }) {
  // The settings of the reader's own « Budget » block, as on each ad's page.
  const [settings] = useState(readBudget)
  const sale = favorites[0]!.kind === 'for_sale'
  const details = useQueries({ queries: favorites.map((f) => listingQuery(f.id)) })
  const budgets = useQueries({
    queries: favorites.map((f) => budgetQuery(f.id, sale ? settings : undefined)),
  })
  const environs = useQueries({ queries: favorites.map((f) => environsQuery(f.id)) })
  const columns: Column[] = favorites.map((favorite, i) => ({
    favorite,
    card: details[i]!.data?.listing ?? cardOf(favorite),
    detail: source(details[i]!),
    budget: source(budgets[i]!),
    environs: source(environs[i]!),
  }))
  const ids = favorites.map((f) => f.id)
  const rent = columns.map((c) => c.budget.data?.rent).find(Boolean)
  const loan = columns.map((c) => c.budget.data?.purchase).find(Boolean)

  return (
    <>
      <div
        role="region"
        aria-label="Tableau comparatif"
        // Four ads are wider than a phone: the table scrolls, by keyboard too.
        tabIndex={0}
        className="mt-5 overflow-x-auto overscroll-x-contain rounded-xl border border-line bg-panel"
      >
        <table className="w-full table-fixed border-separate border-spacing-0 text-sm">
          <colgroup>
            <col className="w-24 @3xl/workspace:w-48" />
            {
              // Stryker disable next-line ArrowFunction: the columns' widths only, no behaviour hangs on it
              ids.map((id) => (
                <col key={id} className="w-36 @3xl/workspace:w-52" />
              ))
            }
          </colgroup>
          <thead>
            <tr>
              <td className={LABEL} />
              {columns.map((c) => (
                <th
                  key={c.favorite.id}
                  scope="col"
                  className="p-2 text-left align-top font-normal @3xl/workspace:p-3"
                >
                  <AdHead column={c} others={ids.filter((id) => id !== c.favorite.id)} />
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            <tr>
              <RowLabel label="Étape" />
              {columns.map((c) => (
                <td key={c.favorite.id} className={CELL}>
                  <StageSelect favorite={c.favorite} name={nameOf(c)} bare />
                </td>
              ))}
            </tr>
            {rowsFor(favorites[0]!.kind).map((row) => (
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
    </>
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
  'sticky left-0 z-10 border-r border-line bg-panel p-2 text-left align-top @3xl/workspace:p-3'
// Stryker disable next-line StringLiteral: the look only, no behaviour hangs on it
const CELL = 'border-t border-line p-2 align-top wrap-break-word @3xl/workspace:p-3'

function RowLabel({ label, basis }: { label: string; basis?: string }) {
  return (
    <th scope="row" className={`${LABEL} border-t text-xs font-medium @3xl/workspace:text-sm`}>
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
        <td key={c.favorite.id} className={CELL}>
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

// Stryker disable next-line StringLiteral: another word in place of '' adds a class no rule styles
const NO_CLASS = ''

const nameOf = ({ card, favorite, detail }: Column) =>
  detail.data ? describe(card) : (favorite.title ?? describe(card))

function AdHead({ column, others }: { column: Column; others: string[] }) {
  const { card, favorite, detail } = column
  const photo = card.images[0]
  const name = nameOf(column)
  const gone = card.removed_at || (!detail.loading && !detail.failed && !detail.data)
  return (
    <div className="flex flex-col gap-1.5">
      <div className="relative aspect-[4/3] overflow-hidden rounded-lg bg-panel-hover">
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
            aria-label={`Ne plus comparer : ${name}`}
            className="absolute top-1.5 right-1.5 rounded-full bg-black/45 p-1.5 text-white backdrop-blur hover:bg-black/65"
          >
            <X size={14} aria-hidden />
          </Link>
        )}
      </div>
      <Link
        to={`/annonces/${encodeURIComponent(favorite.id)}`}
        className="font-medium underline-offset-2 hover:underline"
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

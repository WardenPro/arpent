import { useId, useState, type ReactNode } from 'react'
import { Link } from 'react-router'
import type { ListingFull, OfferAdvice, OfferLine } from '../../api/client'
import { useListingOffer } from '../../api/listings'
import { usePlan, useTryOffer } from '../../api/plan'
import { Paywall, SeePlan } from '../../components/Paywall'
import { Skeleton, SkeletonGroup } from '../../components/Skeleton'
import { confidenceLabel, formatCount, formatDistance, formatPrice } from '../../lib/format'
import { useDebounced } from '../../lib/useDebounced'
import { Field, INPUT, Notes, Refusal } from './BlockParts'

/** What the server accepts: beyond, it answers 422. */
const MAX_WORKS = 1_000_000_000
const validWorks = (v: number): boolean => v >= 0 && v <= MAX_WORKS

/**
 * « Prix d'offre conseillé » — how much to offer for an ad on sale: a first
 * offer, a target and a ceiling, then every step from the nearby sales to the
 * target. All of it comes from the server (arpent/offer.py), words included,
 * so the page and the assistant say the same thing. When the sales cannot
 * carry a figure, the block says why instead. Nothing for a rental or a car.
 * A free account has it for one ad, the one it chooses.
 */
export function OfferBlock({ listing }: { listing: ListingFull }) {
  const plan = usePlan()
  if (listing.kind !== 'for_sale') return null
  if (plan && !plan.subscriber && plan.offer_listing_id !== listing.id)
    return <Closed key={listing.id} id={listing.id} chosen={plan.offer_listing_id} />
  return <Offer key={listing.id} id={listing.id} />
}

const BRINGS =
  'Une première offre, une offre visée et un plafond, calculés sur les ventes notariées autour du bien, avec chaque ajustement et sa source.'

/** The free account's block: its one offer price to spend, or on which ad it went. */
function Closed({ id, chosen }: { id: string; chosen?: string | null }) {
  const attempt = useTryOffer(id)
  return (
    <section aria-labelledby="offer-title">
      <h2 id="offer-title" className="mb-2 text-lg font-semibold">
        Prix d’offre conseillé
      </h2>
      {chosen ? (
        <Paywall title="Réservé aux abonnés, sur tous les biens">
          {BRINGS} Le vôtre, offert, est sur{' '}
          <Link to={`/annonces/${encodeURIComponent(chosen)}`} className="underline">
            le bien que vous avez choisi
          </Link>
          .
        </Paywall>
      ) : (
        <div className="flex flex-col items-start gap-3 rounded-xl border border-line bg-panel p-4 text-sm">
          <p>{BRINGS}</p>
          {attempt.data ? (
            <Refused reason={`${attempt.data.reason} Votre essai n’est pas utilisé.`} />
          ) : (
            <button
              type="button"
              disabled={attempt.isPending}
              onClick={() => attempt.mutate()}
              className="rounded-md bg-accent-strong px-3 py-1.5 font-medium text-white hover:bg-accent-hover disabled:opacity-60"
            >
              Voir le prix d’offre de ce bien
            </button>
          )}
          {attempt.isError && (
            <p role="alert" className="text-accent-fg">
              {attempt.error.message}
            </p>
          )}
          <p className="text-xs text-muted">
            Offert pour un seul bien, celui de votre choix. <SeePlan className="text-xs" />
          </p>
        </div>
      )}
    </section>
  )
}

function Offer({ id }: { id: string }) {
  // The works of this home: never carried over to the next ad.
  const [typed, setTyped] = useState('')
  const [works, setWorks] = useState<number | null>(null)
  const query = useListingOffer(id, useDebounced(works, 250))
  const error = useId()
  const offer = query.data
  const advice = offer?.advice
  const bad = !validWorks(Number(typed))

  function change(value: string) {
    setTyped(value)
    // An amount out of range keeps the last good answer while it is fixed.
    if (validWorks(Number(value))) setWorks(value === '' ? null : Number(value))
  }

  return (
    <section aria-labelledby="offer-title">
      <h2 id="offer-title" className="mb-2 text-lg font-semibold">
        Prix d’offre conseillé
      </h2>
      <div className="flex flex-col gap-4 rounded-xl border border-line bg-panel p-4">
        {advice ? (
          <Range advice={advice} />
        ) : offer ? (
          <Refused reason={offer.reason} />
        ) : query.isPending ? (
          <Loading />
        ) : (
          <p className="text-sm text-muted">Prix d’offre indisponible pour le moment.</p>
        )}
        {/* Kept once an amount is typed: too much works is a refusal the field undoes. */}
        {(advice || typed !== '') && (
          <form
            aria-label="Travaux à prévoir"
            onSubmit={(e) => e.preventDefault()}
            className="max-w-xs"
          >
            <Field
              label="Travaux à prévoir (€)"
              error={bad && <Refusal id={error}>Travaux : un montant positif, en euros.</Refusal>}
            >
              <input
                type="number"
                inputMode="numeric"
                min={0}
                max={MAX_WORKS}
                step={1000}
                placeholder="Montant d’un devis"
                value={typed}
                onChange={(e) => change(e.target.value)}
                aria-invalid={bad}
                aria-describedby={bad ? error : undefined}
                className={INPUT}
              />
            </Field>
          </form>
        )}
        {advice && <Details advice={advice} />}
      </div>
    </section>
  )
}

function Loading() {
  return (
    <SkeletonGroup label="Chargement du prix d’offre" className="flex flex-col gap-2">
      <Skeleton className="h-3.5 w-32" />
      <Skeleton className="h-7 w-40" />
      <Skeleton className="h-3.5 w-56 max-w-full" />
    </SkeletonGroup>
  )
}

function Refused({ reason }: { reason?: string | null }) {
  return (
    <p role="status" aria-live="polite" aria-atomic="true" className="text-sm">
      <span className="block font-medium">Pas de prix conseillé pour ce bien</span>
      <span className="mt-0.5 block text-muted">{reason}</span>
    </p>
  )
}

/** The answer, read out again when the works change it. */
function Range({ advice }: { advice: OfferAdvice }) {
  // One figure when nothing separates the three: most often, the asking price itself.
  const single = advice.opening === advice.ceiling
  return (
    <div role="status" aria-live="polite" aria-atomic="true" className="flex flex-col gap-3">
      {single ? (
        <Figure label="Offre visée" main note={advice.target === advice.price && 'le prix affiché'}>
          {formatPrice(advice.target)}
        </Figure>
      ) : (
        <div className="grid grid-cols-2 items-end gap-x-3 gap-y-2 @3xl:grid-cols-3">
          <Figure label="Offre visée" main className="@max-3xl:col-span-2 @3xl:order-2">
            {formatPrice(advice.target)}
          </Figure>
          <Figure label="Première offre" className="@3xl:order-1">
            {formatPrice(advice.opening)}
          </Figure>
          <Figure label="À ne pas dépasser" className="@3xl:order-3">
            {formatPrice(advice.ceiling)}
          </Figure>
        </div>
      )}
      <p className="text-sm">{advice.verdict}</p>
      <p className="text-xs text-muted">
        Estimation, pas une expertise · confiance {confidenceLabel(advice.confidence)} ·{' '}
        {formatCount(advice.n_sales, 'vente comparable', 'ventes comparables')} à moins de{' '}
        {formatDistance(advice.radius_m)}
      </p>
    </div>
  )
}

function Figure({
  label,
  note,
  main,
  // Stryker disable next-line StringLiteral: another word in place of '' adds a class no rule styles
  className = '',
  children,
}: {
  label: string
  note?: ReactNode
  main?: boolean
  className?: string
  children: ReactNode
}) {
  return (
    <p className={className}>
      <span className="block text-xs text-muted">{label}</span>
      <span
        // Stryker disable next-line StringLiteral: the look only, no behaviour hangs on it
        className={`block font-semibold ${main ? 'text-2xl' : 'text-lg'}`}
      >
        {children}
      </span>
      {note && <span className="block text-xs text-muted">{note}</span>}
    </p>
  )
}

// Stryker disable next-line ObjectLiteral: only −0 would read otherwise, and the amounts are rounded to integers
const signed = new Intl.NumberFormat('fr-FR', { signDisplay: 'negative' })

/** « −20 000 € », « 410 808 € », or that nothing is counted (a cut is in the asking price). */
function amountOf(line: OfferLine): string {
  if (line.key === 'cuts') return 'déjà compté'
  if (line.amount == null) return 'non compté'
  return `${signed.format(line.amount).replace('-', '−')} €`
}

function Details({ advice }: { advice: OfferAdvice }) {
  return (
    <>
      <div>
        <h3 className="text-sm font-medium">Comment on y arrive</h3>
        <ul aria-label="Détail du calcul" className="mt-1 divide-y divide-line text-sm">
          {advice.lines.map((line) => (
            <li key={line.key} className="flex items-baseline justify-between gap-4 py-2">
              <div className="min-w-0">
                <p className="font-medium">
                  {line.label}
                  {line.assumed && (
                    <span className="ml-2 rounded bg-panel-hover px-1.5 py-0.5 text-xs font-normal text-muted">
                      hypothèse
                    </span>
                  )}
                </p>
                <p className="text-xs text-muted">
                  {line.detail}
                  {line.source && (
                    <>
                      {' '}
                      <span className="whitespace-nowrap">Source : {line.source}.</span>
                    </>
                  )}
                </p>
              </div>
              <span
                // Stryker disable next-line StringLiteral,ConditionalExpression,EqualityOperator: the look only, no behaviour hangs on it
                className={`shrink-0 tabular-nums ${line.amount == null ? 'text-xs text-muted' : 'font-medium'}`}
              >
                {amountOf(line)}
              </span>
            </li>
          ))}
          <li className="flex items-baseline justify-between gap-4 py-2 font-semibold">
            <span>Offre visée</span>
            <span className="tabular-nums">{formatPrice(advice.target)}</span>
          </li>
        </ul>
      </div>
      {advice.checks.length > 0 && (
        <div>
          <h3 id="offer-checks" className="text-sm font-medium">
            À vérifier avant d’offrir
          </h3>
          <ul
            aria-labelledby="offer-checks"
            className="mt-1 flex list-disc flex-col gap-1 pl-4 text-sm"
          >
            {advice.checks.map((check) => (
              <li key={check}>{check}</li>
            ))}
          </ul>
        </div>
      )}
      <Notes>
        {advice.assumptions.map((assumption) => (
          <li key={assumption}>{assumption}</li>
        ))}
      </Notes>
    </>
  )
}

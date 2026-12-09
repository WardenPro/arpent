import { ArrowLeft, ExternalLink } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Link, useParams } from 'react-router'
import { ApiError, imageUrl, type ListingFull } from '../../api/client'
import { useRecordView } from '../../api/account'
import { useListing } from '../../api/listings'
import { describe, formatPpsqm, formatPrice, opportunity, place } from '../../lib/format'
import { DpeBadge } from './DpeBadge'
import { FavoriteButton } from './FavoriteButton'
import { Facts } from './ListingFacts'
import { MarketBlock } from './MarketBlock'

/** `/annonces/:id` — the detail page: photos, facts, and the market behind the score. */
export function ListingPage() {
  const { id = '' } = useParams()
  const query = useListing(id)
  const listing = query.data?.listing
  const { mutate: recordView } = useRecordView()
  const recorded = useRef('')

  useEffect(() => {
    // Once per ad opened, not on every refetch of it.
    if (listing && recorded.current !== listing.id) {
      recorded.current = listing.id
      recordView(listing)
    }
  }, [listing, recordView])

  if (query.isPending) {
    return (
      <div
        aria-busy="true"
        aria-label="Chargement de l’annonce"
        className="mx-auto h-96 max-w-5xl animate-pulse px-8 py-8"
      />
    )
  }
  if (query.isError || !listing) {
    const missing = query.error instanceof ApiError && query.error.status === 404
    return (
      <div className="mx-auto max-w-5xl px-8 py-16">
        <h1 className="text-2xl font-semibold">
          {missing ? 'Annonce introuvable' : 'Annonce indisponible'}
        </h1>
        <BackLink />
      </div>
    )
  }
  const deal = listing.kind === 'for_sale' ? opportunity(listing.market?.decote_pct) : null
  return (
    <article className="mx-auto flex max-w-5xl flex-col gap-6 px-4 py-6 sm:px-8">
      <BackLink />
      <Gallery listing={listing} />
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div className="flex flex-col gap-1">
          <h1 className="text-2xl font-semibold tracking-tight">{describe(listing)}</h1>
          <p className="text-muted">{place(listing)}</p>
          {listing.title && <p className="text-sm text-fg/75">{listing.title}</p>}
          {deal && <p className="font-medium text-success-fg">{deal}</p>}
        </div>
        <div className="flex flex-col items-end gap-1">
          <p className="text-2xl font-semibold">{formatPrice(listing.price, listing.kind)}</p>
          {listing.kind !== 'for_rent' && (
            <p className="text-sm text-muted">{formatPpsqm(listing.price_per_sqm)}</p>
          )}
          <div className="flex items-center gap-2">
            <DpeBadge value={listing.dpe} />
            <FavoriteButton card={listing} className="bg-panel-hover text-fg" />
          </div>
        </div>
      </header>
      <SourceLink listing={listing} />
      <Facts listing={listing} />
      <MarketBlock detail={query.data} />
      {listing.description && (
        <section>
          <h2 className="mb-2 text-lg font-semibold">Description</h2>
          <p className="text-sm leading-relaxed whitespace-pre-line text-fg/85">
            {listing.description}
          </p>
        </section>
      )}
    </article>
  )
}

function BackLink() {
  return (
    <Link
      to="/annonces"
      className="inline-flex items-center gap-1 text-sm text-muted hover:text-fg"
    >
      <ArrowLeft size={15} /> Annonces
    </Link>
  )
}

function Gallery({ listing }: { listing: ListingFull }) {
  const [index, setIndex] = useState(0)
  const images = listing.images
  if (images.length === 0) return null
  const current = images[Math.min(index, images.length - 1)] ?? ''
  return (
    <section aria-label="Photos" className="flex flex-col gap-2">
      <img
        src={imageUrl(current)}
        alt={listing.title ?? ''}
        className="max-h-[480px] w-full rounded-xl bg-panel object-cover"
      />
      {images.length > 1 && (
        <div className="flex gap-2 overflow-x-auto pb-1">
          {images.map((url, i) => (
            <button
              key={url}
              type="button"
              onClick={() => setIndex(i)}
              aria-label={`Photo ${i + 1} sur ${images.length}`}
              aria-current={i === index}
              className={`shrink-0 overflow-hidden rounded-md border-2 ${i === index ? 'border-accent' : 'border-transparent'}`}
            >
              <img src={imageUrl(url)} alt="" loading="lazy" className="h-16 w-24 object-cover" />
            </button>
          ))}
        </div>
      )}
    </section>
  )
}

const SITES: Record<string, string> = { leboncoin: 'leboncoin', seloger: 'SeLoger' }

function SourceLink({ listing }: { listing: ListingFull }) {
  // Only an https link to the ad itself; a stored `javascript:` URL must never become a link.
  if (!listing.url?.startsWith('https://')) return null
  return (
    <a
      href={listing.url}
      target="_blank"
      rel="noopener noreferrer"
      className="inline-flex w-fit items-center gap-1.5 rounded-md bg-accent-strong px-4 py-2 text-sm font-medium text-white hover:bg-accent-hover"
    >
      Voir l’annonce sur {SITES[listing.site] ?? listing.site}
      <ExternalLink size={14} />
    </a>
  )
}

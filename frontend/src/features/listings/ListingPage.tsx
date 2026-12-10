import { ArrowLeft, ExternalLink } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Link, useParams } from 'react-router'
import { ApiError, imageUrl, type ListingFull } from '../../api/client'
import { useRecordView } from '../../api/account'
import { useListing } from '../../api/listings'
import { PlaceholderPhoto, SafePhoto } from '../../components/PlaceholderPhoto'
import { Skeleton, SkeletonGroup, SkeletonText } from '../../components/Skeleton'
import { describe, formatPpsqm, formatPrice, opportunity, place } from '../../lib/format'
import { DpeBadge } from './DpeBadge'
import { EnvironsBlocks } from './EnvironsBlocks'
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

  if (query.isPending) return <ListingSkeleton />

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
    <article className="mx-auto flex max-w-5xl flex-col gap-6 px-4 pt-14 pb-6 sm:px-8 md:pt-6">
      <TopRow />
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
      {/* Schools and flood zones say nothing about a used car. */}
      {listing.kind !== 'car' && <EnvironsBlocks listingId={listing.id} />}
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

/** The page as it will be, while the ad loads: the layout holds still when it arrives. */
function ListingSkeleton() {
  return (
    <div className="mx-auto flex max-w-5xl flex-col gap-6 px-4 py-6 sm:px-8">
      <TopRow />
      <SkeletonGroup label="Chargement de l’annonce" className="flex flex-col gap-6">
        <Skeleton className="aspect-[4/3] max-h-[480px] w-full rounded-xl" />
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="flex flex-col gap-2">
            <Skeleton className="h-7 w-72 max-w-full" />
            <Skeleton className="h-4 w-40" />
          </div>
          <div className="flex flex-col items-end gap-2">
            <Skeleton className="h-7 w-36" />
            <Skeleton className="h-4 w-24" />
          </div>
        </div>
        <div className="grid grid-cols-1 gap-x-8 gap-y-3 rounded-xl border border-line bg-panel p-4 sm:grid-cols-2">
          {Array.from({ length: 6 }, (_, i) => (
            <div key={i} className="flex justify-between gap-4">
              <Skeleton className="h-4 w-24" />
              <Skeleton className="h-4 w-20" />
            </div>
          ))}
        </div>
        <div className="flex flex-col gap-2">
          <Skeleton className="h-5 w-28" />
          <SkeletonText lines={4} />
        </div>
      </SkeletonGroup>
    </div>
  )
}

/**
 * « ← Annonces », and on a phone the app's mark at the other end of the line:
 * there the rail that carries the name is folded away, and the line would
 * otherwise read as empty. A wide screen has it in the rail already.
 */
function TopRow() {
  return (
    <div className="flex items-center justify-between">
      <BackLink />
      <Link to="/" aria-label="Arpent, accueil" className="-my-2 -mr-1 rounded-md p-1 md:hidden">
        <img src="/favicon.svg" alt="" width={24} height={24} className="size-6" />
      </Link>
    </div>
  )
}

function BackLink() {
  return (
    <Link
      to="/annonces"
      className="-my-2 inline-flex items-center gap-1 py-2 text-sm text-muted hover:text-fg"
    >
      <ArrowLeft size={15} /> Annonces
    </Link>
  )
}

function Gallery({ listing }: { listing: ListingFull }) {
  const [index, setIndex] = useState(0)
  const images = listing.images
  // No photo at all: a stand-in in the hero's frame, as for a photo that fails.
  if (images.length === 0) {
    return <PlaceholderPhoto seed={`${listing.id}-0`} className="max-h-[480px] w-full rounded-xl" />
  }
  const shown = Math.min(index, images.length - 1)
  const current = images[shown] ?? ''
  return (
    <section aria-label="Photos" className="flex flex-col gap-2">
      <SafePhoto
        src={imageUrl(current)}
        alt={listing.title ?? ''}
        seed={`${listing.id}-${shown}`}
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
              <SafePhoto
                src={imageUrl(url)}
                alt=""
                seed={`${listing.id}-${i}`}
                loading="lazy"
                className="h-16 w-24 object-cover"
              />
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

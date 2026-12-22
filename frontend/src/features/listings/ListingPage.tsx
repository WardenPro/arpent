import { ArrowLeft, ExternalLink, Maximize2 } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Link, useLocation, useParams } from 'react-router'
import { ApiError, imageUrl, type ListingFull } from '../../api/client'
import { useFavorites, useRecordView } from '../../api/account'
import { useListing } from '../../api/listings'
import { PlaceholderPhoto, SafePhoto } from '../../components/PlaceholderPhoto'
import { Skeleton, SkeletonGroup, SkeletonText } from '../../components/Skeleton'
import { describe, formatPpsqm, formatPrice, opportunity, place } from '../../lib/format'
import { Tracking } from '../favorites/Tracking'
import { BudgetBlock } from './BudgetBlock'
import { DpeBadge } from './DpeBadge'
import { EnvironsBlocks } from './EnvironsBlocks'
import { FavoriteButton } from './FavoriteButton'
import { FurnishedTag } from './FurnishedTag'
import { Facts } from './ListingFacts'
import { LocationBlock } from './LocationBlock'
import { MarketBlock, MarketVerdict } from './MarketBlock'
import { ListingChat, useListingOrigin, type ListingOrigin } from './opener'
import { OfferBlock } from './OfferBlock'
import { PhotoViewer } from './PhotoViewer'
import { PriceHistoryBlock } from './PriceHistoryBlock'
import { ProfileBlock } from './ProfileBlock'
import { RentalMarket } from './RentalMarket'

/** `/annonces/:id` — the detail page: photos, facts, and the market behind the score. */
export function ListingPage() {
  const { id = '' } = useParams()
  // Passed on, so an ad reached from this one still goes back to the conversation.
  const origin = useLocation().state as ListingOrigin | null
  return (
    <ListingChat.Provider value={origin?.chat ?? null}>
      <ListingView id={id} />
    </ListingChat.Provider>
  )
}

/**
 * An ad, on its page or in the split view's panel. There `onBack` returns to
 * the list it was opened from, and the conversation stays beside it.
 */
export function ListingView({ id, onBack }: { id: string; onBack?: () => void }) {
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

  if (query.isPending) return <ListingSkeleton onBack={onBack} />

  if (query.isError || !listing) {
    const missing = query.error instanceof ApiError && query.error.status === 404
    return (
      <div className="mx-auto max-w-[1600px] px-8 py-16">
        <h1 className="text-2xl font-semibold">
          {missing ? 'Annonce introuvable' : 'Annonce indisponible'}
        </h1>
        <BackLink onBack={onBack} />
      </div>
    )
  }
  const deal = listing.kind === 'for_sale' ? opportunity(listing.market?.decote_pct) : null
  const car = listing.kind === 'car'
  const furnished = car ? null : listing.furnished
  return (
    // The page is laid out by the room it really has (a container query), not
    // by the screen: the rail open or folded, it takes two columns only when
    // both stay readable.
    // On its page, room at the top for the phone's menu button; the panel has its own bar.
    <article className={`@container ${FRAME} pb-6 ${onBack ? 'pt-5' : 'pt-14 md:pt-6'}`}>
      <TopRow onBack={onBack} />
      <div className={COLUMNS}>
        <div className="@5xl:col-start-1">
          <Gallery listing={listing} />
        </div>
        <header className="flex flex-col gap-1 @5xl:col-start-1">
          <h1 className="text-2xl font-semibold tracking-tight @5xl:text-3xl">
            {describe(listing)}
          </h1>
          <p className="text-muted">{place(listing)}</p>
          {listing.title && <p className="text-sm text-fg/75">{listing.title}</p>}
        </header>
        {/* Beside the content on a wide page, and in view while it scrolls;
            under the title on a narrow one. Taller than the window, it scrolls
            by itself. */}
        <aside
          aria-label="Prix et localisation"
          className="mosaic-warm flex flex-col gap-5 rounded-3xl border border-line p-4 @5xl:p-5 @5xl:sticky @5xl:top-6 @5xl:col-start-2 @5xl:row-span-3 @5xl:row-start-1 @5xl:max-h-[calc(100dvh-3rem)] @5xl:self-start @5xl:overflow-y-auto"
        >
          <div className="flex items-start justify-between gap-3">
            <div>
              <p className="text-3xl font-semibold tracking-tight">
                {formatPrice(listing.price, listing.kind)}
              </p>
              {listing.price_warning ? (
                <p className="text-sm font-medium text-accent-fg">
                  {listing.price_warning} · montant non comparable à une vente classique. Décote et
                  mensualité non calculées.
                </p>
              ) : (
                listing.kind !== 'for_rent' && (
                  <p className="text-sm text-muted">
                    {formatPpsqm(listing.price_per_sqm, listing.kind)}
                  </p>
                )
              )}
            </div>
            <FavoriteButton card={listing} className="bg-panel-hover p-2.5 text-fg" />
          </div>
          {(listing.dpe || deal || furnished != null) && (
            <div className="flex flex-wrap items-center gap-2">
              <DpeBadge value={listing.dpe} />
              <FurnishedTag furnished={furnished} />
              {deal && <p className="font-medium text-success-fg">{deal}</p>}
            </div>
          )}
          <SourceLink listing={listing} />
          <FavoriteTracking listing={listing} />
          {/* A map of schools and stations says nothing about a used car. */}
          {!car && <LocationBlock listing={listing} />}
          <MarketVerdict listing={listing} />
        </aside>
        <div className="flex min-w-0 flex-col gap-6 @5xl:col-start-1">
          {listing.description && (
            <section>
              <h2 className="mb-2 text-lg font-semibold">Description</h2>
              <p className="max-w-[75ch] text-sm leading-relaxed whitespace-pre-line text-fg/85">
                {listing.description}
              </p>
            </section>
          )}
          <Facts listing={listing} />
          <PriceHistoryBlock detail={query.data} />
          <OfferBlock listing={listing} />
          {!listing.price_warning && <BudgetBlock listing={listing} />}
          {!car && <ProfileBlock listing={listing} />}
          {listing.kind === 'for_rent' ? (
            <RentalMarket key={listing.id} detail={query.data} />
          ) : (
            <MarketBlock detail={query.data} />
          )}
          {/* Schools and flood zones say nothing about a used car. */}
          {!car && <EnvironsBlocks listingId={listing.id} />}
        </div>
      </div>
    </article>
  )
}

// Wide enough for two columns on a large screen, and never edge to edge.
const FRAME = 'mx-auto flex max-w-[1600px] flex-col gap-6 px-4 sm:px-8'
// One column, then the content and a fixed column for the price beside it.
// The last row takes what is left, so a tall price column never spreads the
// photos and the title apart.
const COLUMNS =
  'grid grid-cols-1 gap-6 @5xl:grid-cols-[minmax(0,1fr)_minmax(400px,40%)] @5xl:grid-rows-[auto_auto_1fr] @5xl:gap-x-8 @7xl:grid-cols-[minmax(0,1fr)_minmax(480px,39%)]'

/** The page as it will be, while the ad loads: the layout holds still when it arrives. */
function ListingSkeleton({ onBack }: { onBack?: () => void }) {
  return (
    <div className={`${FRAME} py-6`}>
      <TopRow onBack={onBack} />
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
function TopRow({ onBack }: { onBack?: () => void }) {
  return (
    <div className="flex items-center justify-between">
      <BackLink onBack={onBack} />
      {!onBack && (
        <Link to="/" aria-label="Arpent, accueil" className="-my-2 -mr-1 rounded-md p-1 md:hidden">
          <img src="/favicon.svg" alt="" width={24} height={24} className="size-6" />
        </Link>
      )}
    </div>
  )
}

const BACK = '-my-2 inline-flex items-center gap-1 py-2 text-sm text-muted hover:text-fg'

/**
 * « ← Annonces »: the explorer, or in the split view the list the ad came from.
 * An ad opened from a conversation goes back to that conversation instead.
 */
function BackLink({ onBack }: { onBack?: () => void }) {
  const origin = useListingOrigin()
  if (onBack) {
    return (
      <button type="button" onClick={onBack} className={BACK}>
        <ArrowLeft size={15} /> Annonces
      </button>
    )
  }
  return (
    <Link to={origin ? `/chat/${origin.chat}` : '/annonces'} className={BACK}>
      <ArrowLeft size={15} /> {origin ? 'Retour à la conversation' : 'Annonces'}
    </Link>
  )
}

/**
 * The large photo and its thumbnails, which change it. A click on the large one
 * opens it in full screen; back from there, the gallery shows the last photo seen.
 */
function Gallery({ listing }: { listing: ListingFull }) {
  const [index, setIndex] = useState(0)
  const [open, setOpen] = useState(false)
  const enlarge = useRef<HTMLButtonElement>(null)
  const images = listing.images
  // No photo at all: a stand-in in the hero's frame, as for a photo that fails.
  if (images.length === 0) {
    return <PlaceholderPhoto seed={`${listing.id}-0`} className="max-h-[480px] w-full rounded-xl" />
  }
  const shown = Math.min(index, images.length - 1)
  const current = images[shown] ?? ''
  return (
    <section aria-label="Photos" className="flex flex-col gap-2 @7xl:flex-row">
      <div className="relative @7xl:min-w-0 @7xl:flex-1">
        <SafePhoto
          src={imageUrl(current)}
          alt={listing.title ?? ''}
          seed={`${listing.id}-${shown}`}
          className="max-h-[480px] w-full rounded-xl bg-panel object-cover @7xl:h-[480px]"
        />
        {/* Over the photo rather than around it, as on the map: its text stays read as a picture's. */}
        <button
          ref={enlarge}
          type="button"
          onClick={() => setOpen(true)}
          aria-label="Agrandir la photo"
          aria-haspopup="dialog"
          className="absolute inset-0 cursor-zoom-in rounded-xl"
        >
          {/* A phone has no cursor to say it. White on its own dark disc: legible on any photo. */}
          <span className="absolute top-2 right-2 flex size-8 items-center justify-center rounded-full bg-black/60 text-white">
            <Maximize2 size={16} aria-hidden />
          </span>
        </button>
      </div>
      {images.length > 1 && (
        <div className="flex gap-2 overflow-x-auto pb-1 @7xl:grid @7xl:max-h-[480px] @7xl:w-64 @7xl:shrink-0 @7xl:grid-cols-2 @7xl:content-start @7xl:overflow-x-visible @7xl:overflow-y-auto @7xl:pb-0">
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
                className="h-16 w-24 object-cover @7xl:aspect-[3/2] @7xl:h-auto @7xl:w-full"
              />
            </button>
          ))}
        </div>
      )}
      {open && (
        <PhotoViewer
          images={images}
          index={shown}
          seed={listing.id}
          onIndex={setIndex}
          onClose={() => {
            setOpen(false)
            // Safari does not focus a clicked button, so the browser has nothing to give back.
            enlarge.current!.focus({ preventScroll: true })
          }}
        />
      )}
    </section>
  )
}

/** The stage and the note of an ad kept in the favourites, right under its heart. */
function FavoriteTracking({ listing }: { listing: ListingFull }) {
  const favorite = useFavorites().data?.find((f) => f.id === listing.id)
  if (!favorite) return null
  return (
    <section aria-label="Suivi de ce favori" className="rounded-xl border border-line bg-panel p-3">
      {/* Another ad in the same panel starts its own block: nothing typed carries over. */}
      <Tracking key={listing.id} favorite={favorite} name={describe(listing)} />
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
      className="flex items-center justify-center gap-1.5 rounded-md bg-accent-strong px-4 py-2.5 text-sm font-medium text-white hover:bg-accent-hover"
    >
      Voir l’annonce sur {SITES[listing.site] ?? listing.site}
      <ExternalLink size={14} />
    </a>
  )
}

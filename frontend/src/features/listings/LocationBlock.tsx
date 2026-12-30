import { Maximize2 } from 'lucide-react'
import { Suspense, useCallback, useMemo, useState } from 'react'
import type { ListingFull } from '../../api/client'
import { useMapPois } from '../../api/map'
import { Modal } from '../../components/Modal'
import { Skeleton } from '../../components/Skeleton'
import { formatDistance, place, poiLabel } from '../../lib/format'
import { lazyMap } from '../map/lazyMap'
import { MapUnavailable } from '../map/MapUnavailable'
import { boxAround, nearest } from './location'

const LocationMap = lazyMap(
  () => import('./LocationMap'),
  () => <MapUnavailable failed />,
)

/**
 * « Localisation » — the ad on a map with its nearest station and schools, to
 * place it at a glance. A click on the map opens it large, where it zooms and
 * pans. An ad without coordinates has no such block.
 */
export function LocationBlock({ listing }: { listing: ListingFull }) {
  const { lat, lng } = listing
  if (lat == null || lng == null) return null
  return <Located listing={listing} lat={lat} lng={lng} />
}

function Located({ listing, lat, lng }: { listing: ListingFull; lat: number; lng: number }) {
  const [open, setOpen] = useState(false)
  // No map (no WebGL2, or its code missing): nothing to enlarge.
  const [noMap, setNoMap] = useState(false)
  // Stryker disable next-line ArrayDeclaration: any constant list keeps the same callback
  const stop = useCallback(() => setNoMap(true), [])
  const found = useMapPois(boxAround(lat, lng), true).data?.places
  // The same list from one render to the next: the map redraws its pins only for a new one.
  const places = useMemo(() => {
    // Stryker disable next-line ArrayDeclaration: nearest keeps stations and schools only, a stand-in entry is neither
    const { station, schools } = nearest(found ?? [], lat, lng)
    return station ? [station, ...schools] : schools
  }, [found, lat, lng])
  const map = (interactive: boolean) => (
    <Suspense fallback={<Skeleton className="h-full w-full" />}>
      <LocationMap
        lat={lat}
        lng={lng}
        places={places}
        interactive={interactive}
        onUnavailable={stop}
      />
    </Suspense>
  )
  return (
    <section aria-labelledby="localisation" className="flex flex-col gap-2">
      <h2 id="localisation" className="text-lg font-semibold">
        Localisation
      </h2>
      <div className="relative h-72 @5xl:h-[clamp(320px,40dvh,460px)] overflow-hidden rounded-xl border border-line bg-panel-hover">
        {map(false)}
        {!noMap && (
          <button
            type="button"
            onClick={() => setOpen(true)}
            aria-label="Agrandir la carte"
            className="group absolute inset-0 cursor-zoom-in"
          >
            <span className="absolute top-2 right-2 inline-flex items-center gap-1 rounded-md bg-bg/90 px-2 py-1 text-xs font-medium text-fg shadow group-hover:bg-bg">
              <Maximize2 size={12} aria-hidden /> Agrandir
            </span>
          </button>
        )}
      </div>
      {places.length > 0 && (
        <ul aria-label="Gare et écoles les plus proches" className="flex flex-col gap-1 text-xs">
          {places.map((p, i) => (
            <li key={i} className="flex justify-between gap-4">
              <span className="truncate text-fg/85">{poiLabel(p)}</span>
              <span className="shrink-0 text-muted">{formatDistance(p.distance_m)}</span>
            </li>
          ))}
        </ul>
      )}
      <p className="text-xs text-muted">
        Position donnée par l’annonce, souvent approximative ; distances à vol d’oiseau.
      </p>
      {open && (
        <Modal title={`Localisation · ${place(listing)}`} onClose={() => setOpen(false)} wide>
          <div className="h-[70dvh] overflow-hidden rounded-lg">{map(true)}</div>
        </Modal>
      )}
    </section>
  )
}

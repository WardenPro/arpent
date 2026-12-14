import { Maximize2 } from 'lucide-react'
import { lazy, Suspense, useMemo, useState } from 'react'
import type { ListingFull } from '../../api/client'
import { useMapPois } from '../../api/map'
import { Modal } from '../../components/Modal'
import { Skeleton } from '../../components/Skeleton'
import { formatDistance, place, poiLabel } from '../../lib/format'
import { boxAround, nearest } from './location'

const LocationMap = lazy(() => import('./LocationMap'))

/**
 * « Localisation » — the ad on a map with its nearest station and schools, to
 * place it at a glance. A click on the map opens it large, where it zooms and
 * pans. An ad without coordinates has no such block.
 */
export function LocationBlock({ listing }: { listing: ListingFull }) {
  const { lat, lng } = listing
  const [open, setOpen] = useState(false)
  const box = useMemo(() => (lat != null && lng != null ? boxAround(lat, lng) : null), [lat, lng])
  const pois = useMapPois(box, true)
  const found = pois.data?.places
  const near = useMemo(
    () => (found && lat != null && lng != null ? nearest(found, lat, lng) : null),
    [found, lat, lng],
  )
  const places = useMemo(
    () => (near ? [...(near.station ? [near.station] : []), ...near.schools] : []),
    [near],
  )
  if (lat == null || lng == null) return null
  const map = (interactive: boolean) => (
    <Suspense fallback={<Skeleton className="h-full w-full" />}>
      <LocationMap lat={lat} lng={lng} places={places} interactive={interactive} />
    </Suspense>
  )
  return (
    <section aria-labelledby="localisation" className="flex flex-col gap-2">
      <h2 id="localisation" className="text-lg font-semibold">
        Localisation
      </h2>
      <div className="relative h-56 overflow-hidden rounded-xl border border-line bg-panel-hover">
        {map(false)}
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
      </div>
      {places.length > 0 && (
        <ul aria-label="Gare et écoles les plus proches" className="flex flex-col gap-1 text-xs">
          {places.map((p) => (
            <li key={`${p.kind}-${p.name}-${p.lat}`} className="flex justify-between gap-4">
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

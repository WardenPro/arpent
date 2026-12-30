import { WifiOff } from 'lucide-react'
import { FRANCE } from './basemap'
import { BORDERS, LAND } from './franceOutline'
import { MapUnavailable } from './MapUnavailable'
import { viewBox } from './mercator'

// How long the picture of France waits for the tiles once the style is up.
export const TILES_PATIENCE_MS = 3000

type Props = {
  /** No network link: the basemap will not come, say so. */
  offline?: boolean
  /** The map has drawn underneath: fade out, and stop announcing a load. */
  leaving?: boolean
  /** MapLibre could not start (no WebGL2): the picture stays, with why. */
  unavailable?: boolean
  /** The map's code could not be fetched: the picture stays, with a way to retry. */
  failed?: boolean
}

/**
 * A map that opens on France (the Carte page's, the Annonces page's) before it
 * can draw: its code, its style and its first tiles are still on the way. A
 * picture of what it opens on (France, its neighbours, the sea), in the
 * basemap's colours and projection, so the map lands on it without a jump; the
 * prices then come on top as they do on the map. A search framed before the
 * first draw (Annonces) lands on its own ads: the picture fades into them.
 * Its land reaches past France, for a screen wider or taller than the box.
 */
export function MapPlaceholder({
  offline = false,
  leaving = false,
  unavailable = false,
  failed = false,
}: Props) {
  const stopped = unavailable || failed
  const loading = !leaving && !offline && !stopped
  return (
    <div
      role={leaving || stopped ? undefined : 'status'}
      aria-busy={loading || undefined}
      aria-label={loading ? 'Chargement de la carte' : undefined}
      aria-hidden={leaving || undefined}
      className={`pointer-events-none absolute inset-0 z-10 overflow-hidden bg-map-water motion-safe:transition-[opacity,visibility] motion-safe:duration-300 ${leaving ? 'invisible opacity-0' : 'visible opacity-100'}`}
    >
      <svg
        aria-hidden="true"
        viewBox={viewBox(FRANCE)}
        preserveAspectRatio="xMidYMid meet"
        overflow="visible"
        className="h-full w-full"
      >
        <path d={LAND} fillRule="evenodd" className="fill-map-land" />
        <path
          d={BORDERS}
          vectorEffect="non-scaling-stroke"
          strokeLinejoin="round"
          className="fill-none stroke-map-border"
        />
      </svg>
      {stopped ? (
        <MapUnavailable failed={failed} />
      ) : (
        offline && (
          <div className="absolute inset-0 grid place-items-center p-4">
            <p className="flex items-center gap-2 rounded-md bg-bg/95 px-3 py-1.5 text-sm text-muted shadow">
              <WifiOff size={16} aria-hidden="true" />
              Carte indisponible hors connexion
            </p>
          </div>
        )
      )}
    </div>
  )
}

/** The same picture for a map whose code never arrived (see `lazyMap`). */
export function MapNotLoaded() {
  return <MapPlaceholder failed />
}

import { WifiOff } from 'lucide-react'
import { SkeletonGroup } from './Skeleton'

type Props = {
  /** Sizes it: `h-full w-full` by default, or `absolute inset-0` over a positioned parent. */
  className?: string
  /** No network link: say so, and stop pulsing, since an offline map is not loading. */
  offline?: boolean
}

/**
 * Stands in for a map that has not drawn yet: MapLibre is still fetching its
 * style and tiles, or the browser is offline and they will not arrive. The
 * shapes sketch land, communes and ads, not geography. Never interactive.
 */
export function MapSkeleton({ className = 'h-full w-full', offline = false }: Props) {
  const frame = `pointer-events-none overflow-hidden bg-panel ${className}`
  const caption = offline ? (
    <p className="flex items-center gap-2 rounded-md bg-bg/95 px-3 py-1.5 text-sm text-muted shadow">
      <WifiOff size={16} aria-hidden="true" />
      Carte indisponible hors connexion
    </p>
  ) : (
    <p className="rounded-md bg-bg/95 px-3 py-1.5 text-sm text-muted shadow">
      Chargement de la carte…
    </p>
  )
  // A positioned layer, so the shapes below fill whatever size `className` gives the frame.
  const sketch = (
    <div className="relative h-full w-full">
      <div aria-hidden="true" className="absolute inset-0">
        {/* Land and communes. */}
        <div className="absolute top-[10%] left-[6%] h-[38%] w-[36%] rounded-[45%_55%_60%_40%] bg-panel-hover" />
        <div className="absolute top-[18%] right-[8%] h-[28%] w-[26%] rounded-[55%_45%_40%_60%] bg-panel-hover" />
        <div className="absolute bottom-[8%] left-[34%] h-[30%] w-[30%] rounded-[50%_50%_45%_55%] bg-panel-hover" />
        <div className="absolute bottom-[12%] left-[6%] h-[16%] w-[18%] rounded-[60%_40%_50%_50%] bg-panel-hover" />
        {/* Markers, where the ads will be. */}
        <div className="absolute top-[22%] left-[60%] h-2.5 w-8 rounded-full bg-accent-strong/30" />
        <div className="absolute top-[30%] left-[24%] h-2.5 w-9 rounded-full bg-accent-strong/30" />
        <div className="absolute top-[46%] right-[30%] h-2.5 w-7 rounded-full bg-accent-strong/30" />
        <div className="absolute top-[60%] left-[52%] h-3 w-3 rounded-full bg-accent-strong/30" />
      </div>
      <div className="absolute inset-0 grid place-items-center p-4">{caption}</div>
    </div>
  )
  if (offline) {
    return (
      <div role="status" className={frame}>
        {sketch}
      </div>
    )
  }
  return (
    <SkeletonGroup label="Chargement de la carte" className={frame}>
      {sketch}
    </SkeletonGroup>
  )
}

/**
 * Once the map has drawn — on its plain fallback background when the basemap
 * could not be fetched — losing the link leaves the data but no streets:
 * a discreet note says why, without covering the prices.
 */
export function MapOfflineNotice({ className = '' }: { className?: string }) {
  return (
    <p
      role="status"
      className={`pointer-events-none inline-flex items-center gap-2 rounded-md bg-bg/95 px-3 py-1.5 text-sm text-muted shadow ${className}`}
    >
      <WifiOff size={16} aria-hidden="true" />
      Hors connexion : la carte ne se met plus à jour
    </p>
  )
}

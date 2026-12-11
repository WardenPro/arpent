import { WifiOff } from 'lucide-react'

/**
 * Once the map has drawn — on its plain fallback background when the basemap
 * could not be fetched — losing the link leaves the data but no streets:
 * a discreet note says why, without covering the prices. Where it sits over
 * the map is the caller's: `className`.
 */
export function MapOfflineNotice({ className }: { className: string }) {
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

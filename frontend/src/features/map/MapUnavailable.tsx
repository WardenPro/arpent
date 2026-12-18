import { MapPinOff } from 'lucide-react'

export const MAP_UNAVAILABLE = "Cette carte demande WebGL2, que ce navigateur n'offre pas."

/**
 * What stands in for a map MapLibre could not start (see `startMap`): one
 * line, centred over the space the map would have taken. The rest of the
 * page goes on without it.
 */
export function MapUnavailable() {
  return (
    <div className="absolute inset-0 z-10 grid place-items-center p-4">
      <p
        role="status"
        className="flex items-center gap-2 rounded-md bg-bg/95 px-3 py-1.5 text-center text-sm text-muted shadow"
      >
        <MapPinOff size={16} aria-hidden="true" className="shrink-0" />
        {MAP_UNAVAILABLE}
      </p>
    </div>
  )
}

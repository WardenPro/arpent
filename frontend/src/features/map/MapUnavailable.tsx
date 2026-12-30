import { MapPinOff } from 'lucide-react'

export const MAP_UNAVAILABLE = "Cette carte demande WebGL2, que ce navigateur n'offre pas."

export const MAP_FAILED = 'La carte n’a pas pu se charger.'

/**
 * What stands in for a map MapLibre could not start (see `startMap`), or
 * whose code never arrived (`failed`, see `lazyMap`): one line, centred over
 * the space the map would have taken. The rest of the page goes on without it.
 */
export function MapUnavailable({ failed = false }: { failed?: boolean }) {
  return (
    <div className="pointer-events-auto absolute inset-0 z-10 grid place-content-center justify-items-center gap-2 p-4">
      <p
        role="status"
        className="flex items-center gap-2 rounded-md bg-bg/95 px-3 py-1.5 text-center text-sm text-muted shadow"
      >
        <MapPinOff size={16} aria-hidden="true" className="shrink-0" />
        {failed ? MAP_FAILED : MAP_UNAVAILABLE}
      </p>
      {/* A reload fetches the page afresh, with the names of the files deployed since. */}
      {failed && (
        <button
          type="button"
          onClick={() => window.location.reload()}
          className="rounded-md bg-bg/95 px-3 py-1.5 text-sm text-accent-fg shadow hover:underline"
        >
          Recharger la page
        </button>
      )}
    </div>
  )
}

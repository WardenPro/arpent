import { lazy, useEffect, type ComponentType } from 'react'

/** What a map's stand-in shares with the map: its way to tell the page there is none. */
type Stoppable = { onUnavailable?: () => void }

/**
 * A map whose code is fetched on demand (MapLibre and its stylesheet with it).
 * The fetch can fail: a link down for a moment, or a new version deployed
 * while the tab is open, which removes the files this one asks for. Uncaught,
 * that failure takes the whole app down; here `Failed` takes the map's place
 * and the rest of the page goes on. No reload of our own: a file gone for
 * good would make a loop of it, so the reader asks for it (`MapUnavailable`).
 */
export function lazyMap<P extends object>(
  load: () => Promise<{ default: ComponentType<P> }>,
  Failed: ComponentType,
) {
  function Missing(props: P) {
    const { onUnavailable } = props as Stoppable
    // As a browser without WebGL2: the page drops what only a map can fill.
    useEffect(() => onUnavailable?.(), [onUnavailable])
    return <Failed />
  }
  return lazy(() =>
    load().catch((error: unknown) => {
      console.warn('La carte ne se charge pas :', error)
      return { default: Missing as ComponentType<P> }
    }),
  )
}

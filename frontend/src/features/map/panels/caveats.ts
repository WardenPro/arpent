import type { Zone } from '../../../api/map'

/**
 * The caveats of each zone, and apart those several zones share word for word:
 * said once under the list rather than again and again.
 */
export function sortCaveats(zones: Zone[], of: (z: Zone) => string[] | undefined) {
  const all = zones.flatMap((z) => of(z) ?? [])
  const shared = [...new Set(all.filter((line, i) => all.indexOf(line) !== i))]
  return { shared, own: (z: Zone) => (of(z) ?? []).filter((line) => !shared.includes(line)) }
}

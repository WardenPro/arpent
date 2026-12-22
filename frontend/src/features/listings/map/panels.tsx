import { useState } from 'react'
import type { LatLng } from '../../../api/map'
import { BuildingPanel } from '../../map/panels/BuildingPanel'
import { ZoneComparePanel } from '../../map/panels/ZoneComparePanel'
import type { MapSlots, MapZone } from './slots'
import { ZoneCard } from './ZoneCard'

/** « Zones comparables » sets two to four zones side by side: no more. */
export const MAX_ZONES = 4

/**
 * From this zoom a plain click opens the building sheet: a building is then
 * a few dozen pixels wide, and the click was meant for it. Further out, a
 * click only names the zone under it; a right click (a long press on a
 * phone) opens the sheet at any zoom.
 */
export const BUILDING_ZOOM = 17

/** Which market a clicked zone was read in. */
type Rentals = { rental: boolean; furnished?: boolean }

/**
 * The panels of the explorer's map, plugged into its slots (`map/slots.ts`):
 *
 * - a click on a commune or a section names it, with « Comparer »: up to
 *   four zones fill « Zones comparables », the first being the reference;
 *   the scale in the tools bar counts them and folds the panel away;
 * - a right click, a long press, or a click at street level opens the
 *   « Fiche bâtiment » of the point; pinned, it stays put through the next
 *   clicks, until unpinned.
 *
 * The state lives as long as the map view: a new page or a new filter keeps it.
 */
export function useMapPanels(rental: boolean, furnished?: boolean): MapSlots {
  const [codes, setCodes] = useState<string[]>([])
  const [folded, setFolded] = useState(false)
  const [zone, setZone] = useState<(MapZone & Rentals) | null>(null)
  // Its figures are those of the rentals it was clicked with.
  if (zone && (zone.rental !== rental || zone.furnished !== furnished)) setZone(null)
  const [point, setPoint] = useState<LatLng | null>(null)
  const [pinned, setPinned] = useState(false)

  const add = (code: string) => {
    setCodes((c) => (c.includes(code) || c.length >= MAX_ZONES ? c : [...c, code]))
    setFolded(false)
  }
  const openSheet = ({ lat, lng }: LatLng) => {
    if (!(pinned && point)) setPoint({ lat, lng })
  }
  const closeSheet = () => {
    setPoint(null)
    setPinned(false)
  }

  return {
    comparables: () =>
      zone || (codes.length > 0 && !folded) ? (
        <div className="flex flex-col items-start gap-2">
          {zone && (
            <ZoneCard
              zone={zone}
              rental={rental}
              codes={codes}
              max={MAX_ZONES}
              onCompare={() => {
                add(zone.code)
                setZone(null)
              }}
              onClose={() => setZone(null)}
            />
          )}
          {codes.length > 0 && !folded && (
            <ZoneComparePanel
              codes={codes}
              furnished={furnished}
              onCodesChange={setCodes}
              onClose={() => setCodes([])}
            />
          )}
        </div>
      ) : null,
    building: () =>
      point && (
        <BuildingPanel
          point={point}
          pinned={pinned}
          onPinnedChange={setPinned}
          onClose={closeSheet}
          // On a phone the sheet would cover the comparison: unpinned, it gives way.
          onCompareSection={(code) => {
            add(code)
            if (!pinned) closeSheet()
          }}
        />
      ),
    comparedCount: codes.length,
    compared: codes,
    onCompare: () => setFolded((f) => !f),
    onMapClick: (click) => {
      setZone(click.zone ? { ...click.zone, rental, furnished } : null)
      if (click.zoom >= BUILDING_ZOOM) openSheet(click)
    },
    onMapInspect: openSheet,
  }
}

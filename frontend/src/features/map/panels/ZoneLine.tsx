import type { ReactNode } from 'react'
import type { Zone } from '../../../api/map'
import { ZONE_COLORS } from './format'

// Which source of a zone feeds which tab (the keys of `zone.errors`).
const SOURCE: Record<string, string> = {
  prix: 'dvf',
  evolution: 'dvf',
  dpe: 'dpe',
  loyers: 'loyers',
  rendement: 'loyers',
  cadre_de_vie: 'living',
  securite: 'living',
  // « Santé » has two sources: it says itself which one is missing.
}

export function Heading({ children }: { children: ReactNode }) {
  return (
    <h3 className="mb-2 text-[11px] font-semibold tracking-wider text-muted uppercase">
      {children}
    </h3>
  )
}

/** The colour a zone has all over the panel. */
export function ZoneDot({ index }: { index: number }) {
  return (
    <span
      aria-hidden
      className="h-2.5 w-2.5 shrink-0 rounded-full"
      style={{ background: ZONE_COLORS[index] }}
    />
  )
}

/** One zone's line: colour, name, then the tab's figure — or why there is none. */
export function ZoneLine({
  zone,
  index,
  tab,
  children,
}: {
  zone: Zone
  index: number
  tab: string
  children: ReactNode
}) {
  // Stryker disable next-line StringLiteral: no source is called '', nor by the mutant's word
  const failed = zone.errors[SOURCE[tab] ?? '']
  return (
    <li className="text-sm">
      <div className="flex items-center gap-2">
        <ZoneDot index={index} />
        <span className="min-w-0 flex-1 truncate">{zone.label}</span>
      </div>
      <div className="mt-1 pl-4.5">
        {!zone.found ? (
          <span className="text-muted italic">zone inconnue</span>
        ) : failed ? (
          <span className="text-muted italic">source indisponible</span>
        ) : (
          children
        )}
      </div>
    </li>
  )
}

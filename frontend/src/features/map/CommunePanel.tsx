import { X } from 'lucide-react'
import { Link } from 'react-router'
import type { Commune } from '../../api/client'
import type { MapKind } from '../../api/map'
import { explorerHref } from './links'
import { formatPpsqm } from '../../lib/format'

const count = new Intl.NumberFormat('fr-FR')

type Props = {
  commune: Commune
  kind: MapKind
  filters: Record<string, string>
  onClose: () => void
  /** Adds the commune to « Zones comparables »; no button without it. */
  onCompare?: () => void
}

/** A clicked commune: its market and a way into its ads. */
export function CommunePanel({ commune, kind, filters, onClose, onCompare }: Props) {
  const name = commune.commune ?? commune.code_commune
  return (
    <aside
      aria-label={`Commune : ${name}`}
      className="w-80 max-w-full rounded-xl border border-line bg-bg/95 p-4 shadow-lg backdrop-blur"
    >
      <div className="flex items-start justify-between gap-2">
        <h2 className="text-lg font-semibold">{name}</h2>
        <button
          type="button"
          onClick={onClose}
          aria-label="Fermer"
          className="rounded p-1 text-muted hover:bg-panel-hover"
        >
          <X size={16} />
        </button>
      </div>
      <dl className="mt-3 grid grid-cols-2 gap-y-1 text-sm">
        <dt className="text-muted">Prix de vente</dt>
        <dd>{formatPpsqm(commune.median_ppsqm) ?? '—'}</dd>
        <dt className="text-muted">Ventes (DVF)</dt>
        <dd>{count.format(commune.sales)}</dd>
        <dt className="text-muted">{kind === 'for_rent' ? 'Locations' : 'Ventes'} en ligne</dt>
        <dd>{count.format(commune.ads)}</dd>
      </dl>
      <div className="mt-4 flex flex-wrap items-center gap-2">
        <Link
          to={explorerHref(commune, kind, filters)}
          className="inline-block rounded-md bg-accent-strong px-3 py-1.5 text-sm font-medium text-white hover:bg-accent-hover"
        >
          Voir les {count.format(commune.ads)} annonces
        </Link>
        {onCompare && (
          <button
            type="button"
            onClick={onCompare}
            className="rounded-md border border-line px-3 py-1.5 text-sm hover:bg-panel-hover"
          >
            Comparer
          </button>
        )}
      </div>
    </aside>
  )
}

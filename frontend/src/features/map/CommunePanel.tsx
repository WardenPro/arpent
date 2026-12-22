import { X } from 'lucide-react'
import { Link } from 'react-router'
import type { Commune } from '../../api/client'
import type { MapKind } from '../../api/map'
import { Caveats, FurnishingSplit } from './FurnishingSplit'
import { explorerHref } from './links'
import { formatPpsqm } from '../../lib/format'

const count = new Intl.NumberFormat('fr-FR')

type Props = {
  commune: Commune
  kind: MapKind
  filters: Record<string, string>
  /** The rentals counted: all of them when unset. */
  furnished?: boolean
  /** What a side of the rentals leaves out. */
  caveats?: string[]
  onClose: () => void
}

/** A clicked commune: its market and a way into its ads. */
export function CommunePanel({ commune, kind, filters, furnished, caveats = [], onClose }: Props) {
  const name = commune.commune ?? commune.code_commune
  const renting = kind === 'for_rent'
  const filtered = Object.keys(filters).length > 0 || furnished !== undefined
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
        <dt className="text-muted">{renting ? 'Loyer médian' : 'Prix de vente'}</dt>
        <dd>{formatPpsqm(commune.median_ppsqm, kind) ?? '—'}</dd>
        <dt className="text-muted">{renting ? 'Loyers retenus' : 'Ventes (DVF)'}</dt>
        <dd>{count.format(renting ? (commune.rents ?? 0) : commune.sales)}</dd>
        <dt className="text-muted">{renting ? 'Locations' : 'Ventes'} en ligne</dt>
        <dd>{count.format(commune.ads)}</dd>
      </dl>
      {renting && commune.by_furnishing && (commune.rents ?? 0) > 0 && (
        <FurnishingSplit split={commune.by_furnishing} total={commune.rents ?? 0} />
      )}
      <p className="mt-2 text-xs text-muted">
        Total de la commune dans la zone affichée,{' '}
        {furnished === undefined
          ? 'tous critères confondus'
          : `locations ${furnished ? 'meublées' : 'non meublées'} seulement`}
        .
      </p>
      <Caveats lines={caveats} />
      <Link
        to={explorerHref(commune, kind, filters, furnished)}
        className="mt-4 inline-block rounded-md bg-accent-strong px-3 py-1.5 text-sm font-medium text-white hover:bg-accent-hover"
      >
        {filtered ? 'Voir les annonces filtrées' : 'Voir les annonces de la commune'}
      </Link>
    </aside>
  )
}

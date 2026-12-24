import { X } from 'lucide-react'
import { Link } from 'react-router'
import type { Commune, MapReference } from '../../api/client'
import type { MapKind } from '../../api/map'
import { CoverageBlock } from '../coverage/CoverageBlock'
import { Caveats, FurnishingSplit } from './FurnishingSplit'
import { FoldedCaveats, FromOurAds } from './LegendRents'
import { LivingBlock } from './LivingBlock'
import { explorerHref } from './links'
import { sourceLine } from './rents'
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
  /** Rentals: the national estimates the map is coloured with; none, our ads alone. */
  reference?: MapReference | null
  onClose: () => void
}

/** A clicked commune: its market, what living there is like and a way into its ads. */
export function CommunePanel(props: Props) {
  const { commune, kind, filters, furnished, caveats, reference, onClose } = props
  const name = commune.commune ?? commune.code_commune
  const renting = kind === 'for_rent'
  const { reference_ppsqm: estimate, median_ppsqm: median } = commune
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
        {reference && (
          <>
            <dt className="text-muted">Loyer estimé</dt>
            <dd className="font-medium">{formatPpsqm(estimate, kind) ?? '—'}</dd>
          </>
        )}
        {(!reference || median != null) && (
          <>
            <dt className="text-muted">
              {reference ? 'Nos annonces' : renting ? 'Loyer médian' : 'Prix de vente'}
            </dt>
            <dd>{formatPpsqm(median, kind) ?? '—'}</dd>
          </>
        )}
        <dt className="text-muted">{renting ? 'Loyers retenus' : 'Ventes (DVF)'}</dt>
        <dd>{count.format(renting ? (commune.rents ?? 0) : commune.sales)}</dd>
        <dt className="text-muted">{renting ? 'Locations' : 'Ventes'} en ligne</dt>
        <dd>{count.format(commune.ads)}</dd>
      </dl>
      {reference &&
        (estimate != null ? (
          <p className="mt-2 text-[11px] text-muted">{sourceLine(reference)}.</p>
        ) : (
          median != null && <FromOurAds />
        ))}
      {renting && commune.by_furnishing && (commune.rents ?? 0) > 0 && (
        <FurnishingSplit split={commune.by_furnishing} total={commune.rents ?? 0} />
      )}
      <p className="mt-2 text-xs text-muted">
        {reference ? 'Nos annonces : total' : 'Total'} de la commune dans la zone affichée,{' '}
        {furnished === undefined
          ? 'tous critères confondus'
          : `locations ${furnished ? 'meublées' : 'non meublées'} seulement`}
        .
      </p>
      {reference ? <FoldedCaveats lines={caveats} /> : <Caveats lines={caveats} />}
      <CoverageBlock insee={commune.code_commune} kind={kind} />
      <LivingBlock insee={commune.code_commune} />
      <Link
        to={explorerHref(commune, kind, filters, furnished)}
        className="mt-4 inline-block rounded-md bg-accent-strong px-3 py-1.5 text-sm font-medium text-white hover:bg-accent-hover"
      >
        {filtered ? 'Voir les annonces filtrées' : 'Voir les annonces de la commune'}
      </Link>
    </aside>
  )
}

import type { ListingFull } from '../../api/client'
import { formatDate, onlineFor, PROPERTY_LABELS, sellerLabel } from '../../lib/format'

const n = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 0 })

function rows(l: ListingFull): [string, string | number | null | undefined][] {
  const common: [string, string | null | undefined][] = [
    ['Vendeur', sellerLabel(l.seller_kind)],
    ['Département', l.department],
    ['Région', l.region],
    // The site's own publication date when the file has it; else our first
    // sighting, which may be later than the real start.
    l.posted_at
      ? ['Publiée le', formatDate(l.posted_at)]
      : ['Publiée ou vue pour la première fois', formatDate(l.first_seen_at)],
    ['Vue pour la dernière fois', formatDate(l.last_seen_at)],
    ['Retirée du site le', formatDate(l.removed_at)],
    [l.removed_at ? 'Restée en ligne' : 'En ligne depuis', onlineFor(l.days_online)],
  ]
  if (l.kind === 'car') {
    return [
      ['Marque', l.brand],
      ['Modèle', l.model],
      ['Année', l.year],
      ['Kilométrage', l.mileage_km != null ? `${n.format(l.mileage_km)} km` : null],
      ['Carburant', l.fuel],
      ['Boîte', l.gearbox],
      ['Type de véhicule', l.vehicle_type],
      ...common,
    ]
  }
  return [
    ['Type', PROPERTY_LABELS[l.property_type ?? '']],
    ['Surface', l.surface ? `${n.format(l.surface)} m²` : null],
    ['Pièces', l.rooms],
    ['Chambres', l.bedrooms],
    ['DPE', l.dpe],
    ['GES', l.ges],
    ['Code INSEE de la commune', l.insee_code],
    ...common,
  ]
}

/** « Caractéristiques »: only what the ad actually states — no « — » rows. */
export function Facts({ listing }: { listing: ListingFull }) {
  const shown = rows(listing).filter(([, v]) => v != null && v !== '')
  if (shown.length === 0) return null
  return (
    <section>
      <h2 className="mb-2 text-lg font-semibold">Caractéristiques</h2>
      <dl className="grid grid-cols-1 gap-x-8 gap-y-2 rounded-xl border border-line bg-panel p-4 text-sm sm:grid-cols-2 @7xl:grid-cols-3">
        {shown.map(([label, value]) => (
          <div key={label} className="flex justify-between gap-4">
            <dt className="text-muted">{label}</dt>
            <dd className="text-right">{value}</dd>
          </div>
        ))}
      </dl>
    </section>
  )
}

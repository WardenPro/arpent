import { useEffect, useRef } from 'react'
import { useNavigate } from 'react-router'
import type { ListingCard } from '../../api/client'
import { formatPrice } from '../../lib/format'
import { maplibregl } from '../../lib/maplibre'
import { readTheme } from '../../lib/theme'

// Same keyless basemaps as the legacy map (mcp_scraper/web/static/map.js).
const STYLES = {
  dark: 'https://tiles.openfreemap.org/styles/dark',
  light: 'https://tiles.openfreemap.org/styles/liberty',
}

const FRANCE: [number, number, number, number] = [-5.2, 41.3, 9.6, 51.1]

/**
 * The « Carte » view of the explorer: the loaded results as price pills.
 * Only what the list has loaded is drawn — the full choropleth map, with
 * every commune, is the Carte page (Lot 6). Loaded lazily, so the list view
 * never downloads MapLibre.
 */
export default function ResultsMap({ listings }: { listings: ListingCard[] }) {
  const container = useRef<HTMLDivElement>(null)
  const navigate = useNavigate()

  useEffect(() => {
    if (!container.current) return
    const map = new maplibregl.Map({
      container: container.current,
      style: STYLES[readTheme() === 'light' ? 'light' : 'dark'],
      bounds: FRANCE,
      attributionControl: { compact: true },
    })
    map.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-right')
    const placed = listings.filter((l) => l.lat != null && l.lng != null)
    const markers = placed.map((l) => {
      const el = document.createElement('button')
      el.type = 'button'
      el.className =
        'rounded-full bg-accent-strong px-2 py-0.5 text-xs font-semibold text-white shadow hover:bg-accent-hover'
      el.textContent = formatPrice(l.price, l.kind)
      el.setAttribute('aria-label', `${l.title ?? 'Annonce'} — ${el.textContent}`)
      el.addEventListener('click', () => navigate(`/annonces/${encodeURIComponent(l.id)}`))
      return new maplibregl.Marker({ element: el }).setLngLat([l.lng!, l.lat!]).addTo(map)
    })
    if (placed.length) {
      const bounds = new maplibregl.LngLatBounds()
      for (const l of placed) bounds.extend([l.lng!, l.lat!])
      map.fitBounds(bounds, { padding: 60, maxZoom: 14, duration: 0 })
    }
    return () => {
      markers.forEach((m) => m.remove())
      map.remove()
    }
  }, [listings, navigate])

  return (
    <div
      ref={container}
      data-testid="results-map"
      className="h-full min-h-[480px] w-full rounded-xl border border-line"
    />
  )
}

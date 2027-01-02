import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { FRANCE } from './basemap'
import { BORDERS, LAND } from './franceOutline'
import { MapPlaceholder } from './MapPlaceholder'
import { viewBox } from './mercator'

describe('MapPlaceholder', () => {
  const svg = () => document.querySelector('svg[viewBox]')!

  it('draws France as the map frames it, and announces a load', () => {
    render(<MapPlaceholder />)
    const picture = screen.getByRole('status', { name: 'Chargement de la carte' })
    expect(picture).toHaveAttribute('aria-busy', 'true')
    expect(picture).not.toHaveAttribute('aria-hidden')
    expect(picture).toHaveClass('absolute', 'inset-0', 'bg-map-water', 'visible', 'opacity-100')
    // Fitted like MapLibre's `bounds`, and drawn past the box on a wider screen.
    expect(svg()).toHaveAttribute('viewBox', viewBox(FRANCE))
    expect(svg()).toHaveAttribute('preserveAspectRatio', 'xMidYMid meet')
    expect(svg()).toHaveAttribute('overflow', 'visible')
    expect(svg()).toHaveAttribute('aria-hidden', 'true')
    const [land, borders] = svg().querySelectorAll('path')
    expect(land).toHaveAttribute('d', LAND)
    expect(land).toHaveAttribute('fill-rule', 'evenodd')
    expect(land).toHaveClass('fill-map-land')
    expect(borders).toHaveAttribute('d', BORDERS)
    expect(borders).toHaveAttribute('vector-effect', 'non-scaling-stroke')
    expect(borders).toHaveAttribute('stroke-linejoin', 'round')
    expect(borders).toHaveClass('fill-none', 'stroke-map-border')
    expect(screen.queryByText('Carte indisponible hors connexion')).not.toBeInTheDocument()
  })

  it('says the map is unavailable offline, without announcing a load', () => {
    render(<MapPlaceholder offline />)
    const picture = screen.getByRole('status')
    expect(picture).toHaveTextContent('Carte indisponible hors connexion')
    expect(picture).not.toHaveAttribute('aria-busy')
    expect(picture).not.toHaveAttribute('aria-label')
    expect(picture.querySelector('p svg')).toHaveAttribute('aria-hidden', 'true')
  })

  it('says why when MapLibre cannot start, offline or not, without announcing a load', () => {
    const { container } = render(<MapPlaceholder unavailable offline />)
    const picture = container.firstElementChild!
    expect(picture).not.toHaveAttribute('role')
    expect(picture).not.toHaveAttribute('aria-busy')
    expect(picture).not.toHaveAttribute('aria-label')
    expect(picture).toHaveClass('visible', 'opacity-100')
    expect(screen.getByRole('status')).toHaveTextContent(
      "Cette carte demande WebGL2, que ce navigateur n'offre pas.",
    )
    expect(screen.queryByText('Carte indisponible hors connexion')).not.toBeInTheDocument()
  })

  it('says the map’s code never came, offline or not, with a reload that can be clicked', () => {
    const { container } = render(<MapPlaceholder failed offline />)
    const picture = container.firstElementChild!
    expect(picture).not.toHaveAttribute('role')
    expect(picture).not.toHaveAttribute('aria-busy')
    expect(picture).not.toHaveAttribute('aria-label')
    expect(screen.getByRole('status')).toHaveTextContent('La carte n’a pas pu se charger.')
    expect(screen.queryByText('Carte indisponible hors connexion')).not.toBeInTheDocument()
    // The picture lets the pointer through: what holds the button takes it back.
    const button = screen.getByRole('button', { name: 'Recharger la page' })
    expect(button.parentElement).toHaveClass('pointer-events-auto')
  })

  it('offers no reload to a browser without WebGL2: it would change nothing', () => {
    render(<MapPlaceholder unavailable />)
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
  })

  it('fades out once the map has drawn, hidden from assistive technology', () => {
    const { container } = render(<MapPlaceholder leaving />)
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
    const picture = container.firstElementChild!
    expect(picture).toHaveAttribute('aria-hidden', 'true')
    expect(picture).not.toHaveAttribute('aria-busy')
    expect(picture).not.toHaveAttribute('aria-label')
    expect(picture).toHaveClass('invisible', 'opacity-0')
    expect(picture).not.toHaveClass('visible')
  })
})

import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { MapOfflineNotice, MapSkeleton } from './MapSkeleton'

describe('MapSkeleton', () => {
  it('is a pulsing status named after the map while it loads', () => {
    const { container } = render(<MapSkeleton />)
    const status = screen.getByRole('status', { name: 'Chargement de la carte' })
    expect(status).toHaveAttribute('aria-busy', 'true')
    expect(status).toHaveClass('animate-pulse', 'pointer-events-none', 'h-full', 'w-full')
    expect(status).toHaveTextContent('Chargement de la carte…')
    expect(container.querySelector('svg')).toBeNull()
  })

  it('says the map is unavailable offline, and stops pulsing', () => {
    const { container } = render(<MapSkeleton offline />)
    const status = screen.getByRole('status')
    expect(status).toHaveTextContent('Carte indisponible hors connexion')
    expect(status).not.toHaveTextContent('Chargement')
    expect(status).not.toHaveAttribute('aria-busy')
    expect(status).not.toHaveClass('animate-pulse')
    expect(status).toHaveClass('pointer-events-none')
    expect(container.querySelector('svg')).not.toBeNull()
  })

  it('takes its size from the caller', () => {
    render(<MapSkeleton className="h-[480px] rounded-xl" />)
    const status = screen.getByRole('status')
    expect(status).toHaveClass('h-[480px]', 'rounded-xl')
    expect(status).not.toHaveClass('h-full')
  })

  it('has a discreet offline note for a map that has already drawn', () => {
    render(<MapOfflineNotice className="absolute top-3" />)
    const note = screen.getByRole('status')
    expect(note).toHaveTextContent('Hors connexion : la carte ne se met plus à jour')
    expect(note).toHaveClass('absolute', 'top-3', 'pointer-events-none')
  })
})

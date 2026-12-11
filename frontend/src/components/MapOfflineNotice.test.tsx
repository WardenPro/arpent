import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { MapOfflineNotice } from './MapOfflineNotice'

describe('MapOfflineNotice', () => {
  it('has a discreet offline note for a map that has already drawn', () => {
    render(<MapOfflineNotice className="absolute top-3" />)
    const note = screen.getByRole('status')
    expect(note).toHaveTextContent('Hors connexion : la carte ne se met plus à jour')
    expect(note).toHaveClass('absolute', 'top-3', 'pointer-events-none')
  })
})

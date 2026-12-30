import { screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type { ListingFull } from '../../api/client'
import { renderPage, stubApi } from '../../test/utils'
import { LocationBlock } from './LocationBlock'

// The map's code never arrives: a link down, or files replaced by a deploy.
vi.mock('./LocationMap', () => {
  throw new Error('gone')
})

const listing = { id: 'a1', lat: 43.17, lng: 5.6, city: 'La Ciotat' } as ListingFull

describe('LocationBlock, its map not loaded', () => {
  it('says so in the map’s place, with nothing left to enlarge', async () => {
    vi.spyOn(console, 'warn').mockImplementation(() => {})
    stubApi()
    renderPage(<LocationBlock listing={listing} />)
    expect(await screen.findByRole('status')).toHaveTextContent('La carte n’a pas pu se charger.')
    expect(screen.getByRole('button', { name: 'Recharger la page' })).toBeInTheDocument()
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: 'Agrandir la carte' })).not.toBeInTheDocument(),
    )
    expect(screen.getByRole('heading', { name: 'Localisation' })).toBeInTheDocument()
  })
})

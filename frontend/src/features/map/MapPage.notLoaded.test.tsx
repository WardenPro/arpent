import { screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { renderPage, stubApi } from '../../test/utils'
import { MapPage } from './MapPage'

// The map's code never arrives: a link down, or files replaced by a deploy.
vi.mock('./CommuneMap', () => {
  throw new Error('gone')
})

describe('MapPage, its map not loaded', () => {
  it('keeps the page, says so over France, and drops the legend', async () => {
    vi.spyOn(console, 'warn').mockImplementation(() => {})
    stubApi()
    renderPage(<MapPage />)
    expect(await screen.findByText('La carte n’a pas pu se charger.')).toBeInTheDocument()
    expect(document.querySelector('svg[viewBox]')).toBeInTheDocument()
    await waitFor(() =>
      expect(screen.queryByRole('region', { name: 'Légende' })).not.toBeInTheDocument(),
    )
    expect(screen.getByRole('textbox', { name: 'Décrire le bien' })).toBeInTheDocument()
  })
})

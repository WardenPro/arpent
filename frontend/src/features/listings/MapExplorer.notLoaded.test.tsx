import { screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { makeCard, makePage, renderPage, stubApi } from '../../test/utils'
import { ExplorerPage } from './ExplorerPage'

// The map's code never arrives: a link down, or files replaced by a deploy.
vi.mock('./ResultsMap', () => {
  throw new Error('gone')
})

describe('the explorer, its map not loaded', () => {
  it('keeps the results beside a picture of France saying why', async () => {
    vi.spyOn(console, 'warn').mockImplementation(() => {})
    stubApi({ '/api/v1/listings': () => ({ body: makePage([makeCard('a1')]) }) })
    renderPage(<ExplorerPage />, { path: '/annonces?city=La+Ciotat&vue=carte' })
    expect(await screen.findByText('La carte n’a pas pu se charger.')).toBeInTheDocument()
    expect(document.querySelector('svg[viewBox]')).toBeInTheDocument()
    expect(await screen.findByText('1 bien')).toBeInTheDocument()
  })
})

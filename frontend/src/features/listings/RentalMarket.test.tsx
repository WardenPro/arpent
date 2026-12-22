import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { expect, it } from 'vitest'
import type { ListingDetail } from '../../api/client'
import { makeCard } from '../../test/utils'
import { RentalMarket } from './RentalMarket'

it.each([
  ['no sale nor scale', {}, false],
  ['empty lists', { sales: [], cells: [] }, false],
  ['sales only', { sales: [{ ppsqm: 1 }] }, true],
  ['scales only', { cells: [{ res: 8 }] }, true],
])('offers the sales view only when there is one: %s', (_name, market, offered) => {
  const detail = { listing: makeCard('a1', { kind: 'for_rent' }), ...market } as ListingDetail
  render(<RentalMarket detail={detail} />, { wrapper: MemoryRouter })
  expect(screen.getByRole('region', { name: 'Loyers aux alentours' })).toBeInTheDocument()
  expect(screen.queryAllByRole('group', { name: 'Prix affichés' })).toHaveLength(offered ? 1 : 0)
})

import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { expect, it } from 'vitest'
import type { Commune } from '../../api/client'
import { SPLIT } from '../../test/mapFixtures'
import { CommunePanel } from './CommunePanel'
import { FurnishingSplit } from './FurnishingSplit'

const NANCY: Commune = {
  code_commune: '54395',
  commune: 'Nancy',
  sales: 0,
  rents: 20,
  ads: 20,
  median_ppsqm: 15,
  lat: 48.69,
  lng: 6.18,
  by_furnishing: SPLIT,
}

function show(commune: Commune, furnished?: boolean) {
  render(
    <CommunePanel
      commune={commune}
      kind="for_rent"
      filters={{}}
      furnished={furnished}
      onClose={() => {}}
    />,
    { wrapper: MemoryRouter },
  )
  return screen.getByRole('complementary')
}

it.each([
  [undefined, 'tous critères confondus'],
  [true, 'locations meublées seulement'],
  [false, 'locations non meublées seulement'],
])('says which rentals it counts (%s)', (furnished, which) => {
  show(NANCY, furnished)
  expect(screen.getByText(/^Total de la commune/)).toHaveTextContent(
    `Total de la commune dans la zone affichée, ${which}.`,
  )
})

it('splits no rents when there are none', () => {
  expect(show({ ...NANCY, rents: 0 })).not.toHaveTextContent(/meublé/i)
})

it('counts the ads of each side, and those of neither', () => {
  const split = { ...SPLIT, unfurnished: { ...SPLIT.unfurnished, n: 1, rent_ppsqm: 14 } }
  const { container, rerender } = render(<FurnishingSplit split={split} total={14} />)
  // No monthly rent known: the €/m² alone.
  expect(screen.getByText('Non meublé').nextElementSibling).toHaveTextContent(
    /^14 €\/m²\/mois1 annonce$/,
  )
  expect(container).toHaveTextContent('1 annonce ne précise pas : dans le total seulement.')
  rerender(<FurnishingSplit split={split} total={13} />)
  expect(container).not.toHaveTextContent('dans le total')
  rerender(<FurnishingSplit split={split} />)
  expect(container).not.toHaveTextContent('dans le total')
})

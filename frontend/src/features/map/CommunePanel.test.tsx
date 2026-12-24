import { render, screen } from '@testing-library/react'
import { beforeEach, expect, it } from 'vitest'
import type { Commune } from '../../api/client'
import { LIVING, SPLIT, VILLAGE } from '../../test/mapFixtures'
import { PanelProviders } from '../../test/PanelProviders'
import { holdReplies, renderPage, sent, stubApi } from '../../test/utils'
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

beforeEach(() => {
  stubApi()
})

function show(commune: Commune, furnished?: boolean) {
  render(
    <CommunePanel
      commune={commune}
      kind="for_rent"
      filters={{}}
      furnished={furnished}
      onClose={() => {}}
    />,
    { wrapper: PanelProviders },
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

const ROUTE = 'GET /api/v1/map/living/54395'
const living = () => screen.getByRole('region', { name: 'Cadre de vie' })

it('says what living there is like: rank, criteria, burglaries, emergencies', async () => {
  // The burglaries are found by their key, not by their place.
  const safety = { ...LIVING.safety, indicators: [...LIVING.safety.indicators].reverse() }
  const spy = stubApi({ [ROUTE]: () => ({ body: { ...LIVING, safety } }) })
  show(NANCY)
  expect(await screen.findByText('49/100')).toBeVisible()
  expect(sent(spy)).toEqual(['GET /api/v1/map/coverage/54395?kind=for_rent', ROUTE])
  expect(living()).toHaveTextContent(
    '49/100 · 23e sur 39parmi les communes de plus de 100 000 habitants, selon Arpent',
  )
  const criteria = screen.getByRole('list', { name: 'Détail du score' })
  expect([...criteria.children].map((li) => li.textContent)).toEqual([
    'Sécurité12',
    'Santé76',
    'Commerces et restaurants100',
    'Sport, culture et loisirs3',
    'Gare53',
  ])
  expect(criteria.querySelector<HTMLElement>('[style]')!.style.width).toBe('12%')
  const line = (label: string) => screen.getByText(label).closest('div')
  expect(line('Cambriolages')).toHaveTextContent(
    'Cambriolages8,4 pour 1 000 logements (comparables : 5,2)',
  )
  expect(line('Urgences')).toHaveTextContent('UrgencesHôpital Saint-André · 0,6 km')
})

it('sets the rankings of mafrance.app apart, under its name', async () => {
  stubApi({ [ROUTE]: () => ({ body: LIVING }) })
  show(NANCY)
  const link = await screen.findByRole('link', { name: 'mafrance.app' })
  expect(link).toHaveAttribute('href', 'https://mafrance.app/classements')
  expect(link.closest('div')).toHaveTextContent(
    'mafrance.appSécurité : 29e sur 39Environnement : 1er sur 39',
  )
  expect(screen.getByText('Comment lire ces chiffres').closest('details')).toHaveTextContent(
    'Comment lire ces chiffresclassement calculé par Arpent.faits enregistrés.un site indépendant.',
  )
})

it('says why a village has no rank, and which figures are estimates', async () => {
  stubApi({ [ROUTE]: () => ({ body: VILLAGE }) })
  show(NANCY)
  expect(await screen.findByText('Pas de classement : moins de 2 000 habitants.')).toBeVisible()
  expect(living()).toHaveTextContent('Cambriolages≈ 4 pour 1 000 logementsUrgencesnon renseigné')
  expect(living()).not.toHaveTextContent(/comparables|mafrance|\/100|parmi/)
  expect(screen.getByRole('group')).toHaveTextContent(
    /^Comment lire ces chiffresfaits enregistrés\.non publié ici\.$/,
  )
  expect(screen.queryByRole('list', { name: 'Détail du score' })).toBeNull()
})

it.each([[[]], [[{ ...LIVING.safety.indicators[0]!, rate: null }]]])(
  'leaves out a burglary rate it was not given (%#)',
  async (indicators) => {
    const safety = { ...LIVING.safety, indicators }
    stubApi({ [ROUTE]: () => ({ body: { ...LIVING, safety } }) })
    show(NANCY)
    expect(await screen.findByText('49/100')).toBeVisible()
    expect(living()).not.toHaveTextContent('Cambriolages')
  },
)

it('keeps the figures of each commune under its own key', async () => {
  stubApi({ '/api/v1/map/living/*': () => ({ body: LIVING }) })
  const { client } = renderPage(
    <CommunePanel commune={NANCY} kind="for_sale" filters={{}} onClose={() => {}} />,
  )
  await screen.findByText('49/100')
  expect(
    client
      .getQueryCache()
      .getAll()
      .map((q) => q.queryKey),
  ).toEqual([
    ['coverage', 'insee', '54395', 'for_sale'],
    ['map', 'living', '54395'],
  ])
})

it('holds the place of the figures, then says when there are none', async () => {
  const hold = holdReplies()
  stubApi({ [ROUTE]: hold.reply(LIVING) })
  const { unmount } = render(
    <CommunePanel commune={NANCY} kind="for_sale" filters={{}} onClose={() => {}} />,
    { wrapper: PanelProviders },
  )
  expect(screen.getByRole('status', { name: 'Chargement du cadre de vie…' })).toBeVisible()
  hold.release()
  expect(await screen.findByText('49/100')).toBeVisible()
  expect(screen.queryByRole('status')).toBeNull()
  unmount()
  stubApi({ [ROUTE]: () => ({ status: 404, body: { detail: 'commune inconnue' } }) })
  show(NANCY)
  expect(await screen.findByText('Indisponible pour cette commune.')).toBeVisible()
})

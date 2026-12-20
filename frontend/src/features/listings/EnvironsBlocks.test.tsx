import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { makeEnvirons, renderPage, stubApi } from '../../test/utils'
import { EnvironsBlocks, PlacesBlock, RisksBlock } from './EnvironsBlocks'

function blocks(id = 'a1') {
  return renderPage(<EnvironsBlocks listingId={id} />)
}

describe('EnvironsBlocks', () => {
  it('shows its own skeleton while it loads', () => {
    stubApi({ '/api/v1/listings/a1/environs': () => new Promise<never>(() => {}) })
    blocks()
    expect(screen.getByRole('status', { name: 'Chargement des environs' })).toHaveAttribute(
      'aria-busy',
      'true',
    )
  })

  it('says it is unavailable, quietly, when the endpoint fails', async () => {
    stubApi({ '/api/v1/listings/a1/environs': () => ({ status: 503, body: {} }) })
    blocks()
    expect(
      await screen.findByText('Risques et lieux à proximité indisponibles pour le moment.'),
    ).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Environs' })).toBeInTheDocument()
  })

  it('lists risks, transport, schools, health and shops with their distances', async () => {
    stubApi({ '/api/v1/listings/a1/environs': () => ({ body: makeEnvirons('a1') }) })
    blocks()

    const risks = await screen.findByRole('region', { name: 'Risques (Géorisques)' })
    const clay = within(risks).getByText('Retrait-gonflement des argiles').closest('li')!
    expect(within(clay).getByText('À regarder')).toBeInTheDocument()
    expect(within(clay).getByText('Exposition forte')).toBeInTheDocument()
    expect(within(clay).getByText('(autour de la position approximative)')).toBeInTheDocument()
    const flood = within(risks).getByText('Atlas des zones inondables').closest('li')!
    expect(within(flood).getByText('Rien de recensé')).toBeInTheDocument()
    expect(within(flood).getByText('(donnée communale)')).toBeInTheDocument()
    expect(
      within(risks).getByText('Inondations et/ou Coulées de Boue (23/10/2019)'),
    ).toBeInTheDocument()
    const radon = within(risks).getByText('Potentiel radon').closest('li')!
    expect(within(radon).getByText('Indisponible')).toBeInTheDocument()

    const transports = screen.getByRole('region', { name: 'Transports à proximité' })
    const bus = within(transports).getByRole('list', { name: 'Arrêt de bus les plus proches' })
    expect(
      within(bus)
        .getAllByRole('listitem')
        .map((li) => li.textContent),
    ).toEqual(['Guérin Mairie152 m', 'Kennedy410 m'])
    expect(within(transports).getByText(/^2 à moins de 500/)).toBeInTheDocument()
    expect(within(transports).getByText('Gare de La Ciotat').nextSibling).toHaveTextContent(
      /^2,4\skm$/,
    )
    expect(within(transports).getByText(/^Rien à moins de 1\skm$/)).toBeInTheDocument()

    const schools = screen.getByRole('region', { name: 'Écoles à proximité' })
    expect(within(schools).getByText('Lycée Lumière')).toBeInTheDocument()
    expect(within(schools).getByText(/1,3\skm/)).toBeInTheDocument()

    const services = screen.getByRole('region', { name: 'Santé et commerces' })
    expect(within(services).getByText('Pharmacie Jouve')).toBeInTheDocument()
    expect(within(services).getByText('Boulangerie')).toBeInTheDocument()

    expect(screen.getByRole('list', { name: 'À savoir' })).toHaveTextContent(/floutée/)
  })

  it('tells a missing position from a source that did not answer', async () => {
    stubApi({
      '/api/v1/listings/a1/environs': () => ({
        body: makeEnvirons('a1', {
          risks: [],
          transports: [],
          schools: [],
          health: [],
          shops: [],
          notes: [],
          // A risk that failed otherwise comes first: the places read their own source.
          sources: [
            { name: 'radon', ok: false, error: 'timeout after 12s' },
            { name: 'places', ok: false, error: 'annonce sans coordonnées' },
          ],
        }),
      }),
    })
    blocks()
    expect(
      await screen.findByText(/Ni position ni commune connues pour cette annonce/),
    ).toBeInTheDocument()
    expect(
      screen.getAllByText('Position inconnue : pas de lieux à proximité à chercher.'),
    ).toHaveLength(3)
    expect(screen.queryByRole('list', { name: 'À savoir' })).not.toBeInTheDocument()
  })
})

describe('PlacesBlock and RisksBlock', () => {
  it('says the places are unavailable when they are missing', () => {
    render(
      <PlacesBlock
        id="t"
        title="Transports à proximité"
        categories={[]}
        source={{ name: 'places', ok: false, error: 'timeout after 30s' }}
      />,
    )
    expect(
      screen.getByText('Lieux à proximité indisponibles pour le moment ; réessayez plus tard.'),
    ).toBeInTheDocument()
  })

  it('names an unnamed place and shows a low risk without details', () => {
    render(
      <>
        <PlacesBlock
          id="t"
          title="Transports à proximité"
          categories={[
            {
              key: 'bus_stop',
              label: 'Arrêt de bus',
              radius_m: 500,
              count: 1,
              nearest: [{ name: null, distance_m: 90 }],
            },
          ]}
        />
        <RisksBlock
          risks={[
            {
              kind: 'sismicite',
              label: 'Zone sismique',
              scope: 'commune',
              status: 'low',
              level: '2 - FAIBLE',
              count: null,
              details: [],
              error: null,
            },
            {
              kind: 'radon',
              label: 'Potentiel radon',
              scope: 'commune',
              status: 'unknown',
              details: [],
            },
          ]}
        />
      </>,
    )
    expect(screen.getByText('Sans nom')).toBeInTheDocument()
    expect(screen.getByText('90 m')).toBeInTheDocument()
    expect(screen.getByText('Faible')).toBeInTheDocument()
    expect(screen.getByText('2 - FAIBLE')).toBeInTheDocument()
    expect(screen.getByText('Non renseigné')).toBeInTheDocument()
  })
})

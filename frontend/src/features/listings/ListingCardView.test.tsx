import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import type { ListingCard } from '../../api/client'
import { makeCard, renderPage, sent, stubApi } from '../../test/utils'
import { FurnishedTag } from './FurnishedTag'
import { ListingCardView } from './ListingCardView'

const nbsp = (s: string | null) => (s ?? '').replace(/[\u202f\u00a0]/g, ' ')

function show(card: ListingCard) {
  const spy = stubApi()
  renderPage(<ListingCardView card={card} />)
  return { spy, article: within(screen.getByRole('article')) }
}

describe('ListingCardView', () => {
  it('a sale: price, €/m², description link, place, badges, excerpt, seller', () => {
    const { article } = show(
      makeCard('a1', { market: { decote_pct: 27.6 }, is_new: true, seller_kind: 'pro' }),
    )
    expect(nbsp(article.getByText(/250.000 €/).textContent)).toBe('250 000 €')
    expect(nbsp(article.getByText(/€\/m²/).textContent)).toBe('4 000 €/m²')
    expect(article.getByRole('link', { name: 'Appartement, 3 pièces, 63 m²' })).toHaveAttribute(
      'href',
      '/annonces/a1',
    )
    expect(article.getByText('La Ciotat (13600)')).toBeInTheDocument()
    expect(article.getByText('Opportunité, 28 % sous le marché')).toBeInTheDocument()
    expect(article.getByText('Nouvelle annonce')).toBeInTheDocument()
    expect(article.getByText('Bel appartement vue mer.')).toBeInTheDocument()
    // Tagged, so the chat's deck can leave them out on a phone (styles.css).
    expect(article.getByText('Bel appartement vue mer.')).toHaveAttribute('data-part', 'excerpt')
    expect(article.getByText('Professionnel')).toHaveAttribute('data-part', 'seller')
    expect(article.getByTitle('Diagnostic de performance énergétique : C')).toHaveTextContent(
      'DPE C',
    )
  })

  it('an id with reserved characters is encoded in the link', () => {
    const { article } = show(makeCard('lbc:12/34 x'))
    expect(article.getByRole('link')).toHaveAttribute('href', '/annonces/lbc%3A12%2F34%20x')
  })

  it('a rental: monthly price, no €/m², no opportunity even under the market', () => {
    const { article } = show(
      makeCard('r1', {
        kind: 'for_rent',
        price: 900,
        market: { decote_pct: 40 },
        seller_kind: null,
      }),
    )
    expect(nbsp(article.getByText(/€ \/mois|€\s\/mois/).textContent)).toBe('900 € /mois')
    expect(article.queryByText(/€\/m²/)).not.toBeInTheDocument()
    expect(article.queryByText(/Opportunité/)).not.toBeInTheDocument()
    // No seller known: no empty line for it.
    expect(screen.getByRole('article').querySelector("[data-part='seller']")).toBeNull()
  })

  it('the furnished tag is nothing at all when the ad does not say', () => {
    expect(render(<FurnishedTag furnished={null} />).container).toBeEmptyDOMElement()
  })

  it.each([
    [true, 'Meublé'],
    [false, 'Non meublé'],
  ])('a rental says whether it is furnished (%s)', (furnished, label) => {
    const { article } = show(makeCard('r1', { kind: 'for_rent', furnished }))
    expect(article.getByText(label)).toBeInTheDocument()
  })

  it.each([
    ['a rental that does not say', { kind: 'for_rent', furnished: null }],
    ['a rental from before the field', { kind: 'for_rent' }],
    ['a sale', { kind: 'for_sale', furnished: true }],
  ])('%s shows no furnished label', (_, extra) => {
    const { article } = show(makeCard('r1', extra))
    expect(article.queryByText(/meublé/i)).not.toBeInTheDocument()
    // Nor an empty row where the badges go.
    expect(screen.getByRole('article').querySelector('.gap-1\\.5')).toBeNull()
  })

  it('a new ad without a deal still says it is new', () => {
    const { article } = show(makeCard('r1', { kind: 'for_rent', is_new: true, furnished: null }))
    expect(article.getByText('Nouvelle annonce')).toBeInTheDocument()
  })

  it('a car: described by make, model, year and mileage, never an opportunity', () => {
    const { article } = show(
      makeCard('c1', {
        kind: 'car',
        brand: 'Peugeot',
        model: '208',
        year: 2019,
        mileage_km: 45000,
        price: 9000,
        price_per_sqm: null,
        property_type: null,
        dpe: null,
        market: { decote_pct: 30 },
      }),
    )
    expect(nbsp(article.getByRole('link').textContent)).toBe('Peugeot 208, 2019, 45 000 km')
    expect(article.queryByText(/€\/m²/)).not.toBeInTheDocument()
    expect(article.queryByText(/Opportunité/)).not.toBeInTheDocument()
    expect(article.queryByTitle(/Diagnostic/)).not.toBeInTheDocument()
  })

  it('no price, no badge, no excerpt, no seller: nothing invented', () => {
    const { article } = show(
      makeCard('n1', {
        price: null,
        price_per_sqm: null,
        market: { decote_pct: 4.9 },
        is_new: false,
        excerpt: '',
        seller_kind: null,
        dpe: 'Z',
        city: null,
        zipcode: '54000',
      }),
    )
    expect(article.getByText('Prix non communiqué')).toBeInTheDocument()
    expect(article.queryByText(/Opportunité|Nouvelle annonce/)).not.toBeInTheDocument()
    expect(article.queryByText(/Particulier|Professionnel/)).not.toBeInTheDocument()
    expect(article.queryByTitle(/Diagnostic/)).not.toBeInTheDocument()
    expect(article.getByText('54000')).toBeInTheDocument()
  })

  it('a lower-case DPE letter is shown upper-case', () => {
    const { article } = show(makeCard('d1', { dpe: 'g' }))
    expect(article.getByTitle('Diagnostic de performance énergétique : G')).toBeInTheDocument()
  })

  it('the heart is its own button and adds a favourite', async () => {
    const { spy } = show(makeCard('f1'))
    const heart = screen.getByRole('button', { name: 'Ajouter aux favoris' })
    expect(heart).toHaveAttribute('aria-pressed', 'false')
    expect(heart.closest('a')).toBeNull()
    await userEvent.click(heart)
    await waitFor(() => expect(sent(spy)).toContain('PUT /api/v1/me/favorites/f1'))
  })
})

describe('ListingCardView, proximité', () => {
  const proximity = {
    station_m: 452,
    station_name: 'Nancy-Ville',
    ecole_m: 198,
    maternelle_m: 198,
    elementaire_m: 260,
    college_m: 830,
    lycee_m: 2400,
  }

  it('one line: the nearest station and école, the caveat as its title', () => {
    const { article } = show(makeCard('p1', { proximity }))
    const line = article.getByTestId('proximity')
    expect(nbsp(line.textContent)).toBe('Gare 450 m · École 200 m')
    expect(line).toHaveAttribute(
      'title',
      expect.stringMatching(/^Gare la plus proche : Nancy-Ville\. Distances approximatives/),
    )
  })

  it('the level searched for', () => {
    stubApi()
    renderPage(<ListingCardView card={makeCard('p2', { proximity })} schoolLevel="lycee" />)
    expect(nbsp(screen.getByTestId('proximity').textContent)).toBe('Gare 450 m · Lycée 2,4 km')
  })

  it('no distance computed: no line', () => {
    const { article } = show(makeCard('p3', { proximity: null }))
    expect(article.queryByTestId('proximity')).not.toBeInTheDocument()
  })
})

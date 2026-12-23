import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { COMPARE, SPLIT, VILLAGE, zone } from '../../../test/mapFixtures'
import { holdReplies, renderPage, sent, stubApi } from '../../../test/utils'
import { ZoneComparePanel } from './ZoneComparePanel'

const CODES = ['33063000HT', '33281']

function show(codes = CODES, props: Partial<Parameters<typeof ZoneComparePanel>[0]> = {}) {
  const onCodesChange = vi.fn()
  const onClose = vi.fn()
  renderPage(
    <ZoneComparePanel codes={codes} onCodesChange={onCodesChange} onClose={onClose} {...props} />,
  )
  return { onCodesChange, onClose }
}

describe('ZoneComparePanel', () => {
  it('asks for the zones and shows the price bars', async () => {
    const spy = stubApi({ 'GET /api/v1/map/zones/compare': () => ({ body: COMPARE }) })
    show()
    const panel = screen.getByRole('region', { name: 'Zones comparables' })
    expect(within(panel).getByRole('heading', { name: 'Zones comparables' })).toBeInTheDocument()
    expect(await within(panel).findByText('Prix ventes €/m² · P25 · médiane · P75')).toBeVisible()
    expect(sent(spy)).toContain('GET /api/v1/map/zones/compare?codes=33063000HT%2C33281&kind=all')
    expect(within(panel).getByText(/4\s975 €\/m²/)).toBeInTheDocument()
    expect(within(panel).getByText(/3\s100 €\/m²/)).toBeInTheDocument()
    // The two ranges share one scale: Mérignac's sits left of Bordeaux's.
    const ranges = within(panel).getAllByTestId('price-range')
    expect(ranges).toHaveLength(2)
    expect(parseFloat(ranges[1]!.style.left)).toBeLessThan(parseFloat(ranges[0]!.style.left))
    expect(within(panel).getAllByTestId('price-median')[0]!.style.left).toMatch(/%$/)
    expect(within(panel).getByLabelText(/P25 4\s400 €\/m², médiane 4\s975/)).toBeInTheDocument()
    // The chips: names from the API, the first marked as the reference.
    const chips = within(panel).getByRole('list', { name: 'Zones comparées' })
    expect(within(chips).getAllByRole('listitem')[0]).toHaveTextContent(
      'Bordeaux · section HT (réf.)',
    )
  })

  it('enables only the tabs a dataset backs', async () => {
    stubApi({ 'GET /api/v1/map/zones/compare': () => ({ body: COMPARE }) })
    show()
    const tabs = await screen.findAllByRole('tab')
    expect(tabs.map((t) => t.textContent)).toEqual([
      'Prix',
      'Évolution',
      'Loyers',
      'Rendement',
      'Cadre de vie',
      'Sécurité',
      'Santé',
      'Négociation',
      'Tension',
      'DPE',
      'Vacance',
      'Revenus',
      'Taxe foncière',
    ])
    await screen.findByText('Prix ventes €/m² · P25 · médiane · P75')
    for (const name of ['Négociation', 'Tension', 'Vacance', 'Revenus']) {
      const tab = screen.getByRole('tab', { name: new RegExp(name) })
      expect(tab).toBeDisabled()
      expect(tab).toHaveAttribute('title', 'donnée non disponible')
      expect(tab).toHaveAccessibleName(`${name} (donnée non disponible)`)
    }
    expect(screen.getByRole('tab', { name: /Taxe foncière/ })).toBeDisabled()
    expect(screen.getByRole('tab', { name: 'Prix' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByText('Barrés : donnée non disponible.')).toBeInTheDocument()
  })

  it('draws one curve per zone and the change', async () => {
    stubApi({ 'GET /api/v1/map/zones/compare': () => ({ body: COMPARE }) })
    show()
    await userEvent.click(await screen.findByRole('tab', { name: 'Évolution' }))
    expect(screen.getByText('Évolution du prix · médiane annuelle')).toBeInTheDocument()
    const lines = screen.getAllByTestId('evolution-line')
    expect(lines.map((l) => l.getAttribute('data-zone'))).toEqual(CODES)
    expect(lines[0]!.querySelector('polyline')!.getAttribute('points')!.split(' ')).toHaveLength(3)
    expect(screen.getByRole('img', { name: 'Médiane annuelle de 2021 à 2024' })).toBeInTheDocument()
    expect(screen.getByText('−12 %')).toBeInTheDocument()
    expect(screen.getByText('de 2021 à 2024')).toBeInTheDocument()
    expect(screen.getByText('pas assez de ventes par année')).toBeInTheDocument()
  })

  it('stacks the DPE labels with the official colours and the share of F+G', async () => {
    stubApi({ 'GET /api/v1/map/zones/compare': () => ({ body: COMPARE }) })
    show()
    await userEvent.click(await screen.findByRole('tab', { name: 'DPE' }))
    expect(screen.getByText('DPE · répartition A → G · % passoires')).toBeInTheDocument()
    const g = screen.getAllByTestId('dpe-G')
    expect(g).toHaveLength(1) // Mérignac has no G: no empty segment
    expect(g[0]!.style.width).toBe('8%')
    expect(g[0]!.style.background).toBe('rgb(227, 6, 19)')
    expect(screen.getByText('20 % F+G')).toBeInTheDocument()
    expect(screen.getByText('0 % F+G')).toBeInTheDocument()
    expect(screen.getByText(/emprise de la section/)).toBeInTheDocument()
    expect(screen.getByText(/toute la commune/)).toBeInTheDocument()
    expect(screen.getByRole('img', { name: /^A 1 %, B 4 %, C 20 %/ })).toBeInTheDocument()
  })

  it('shows rents, yields and doctors, and says when there are none', async () => {
    stubApi({ 'GET /api/v1/map/zones/compare': () => ({ body: COMPARE }) })
    show()
    await userEvent.click(await screen.findByRole('tab', { name: 'Loyers' }))
    expect(screen.getByText('16,5 €/m²')).toBeInTheDocument()
    expect(screen.getByText('aucune location en cache')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('tab', { name: 'Rendement' }))
    expect(screen.getByText('4,2 %')).toBeInTheDocument()
    expect(screen.getByText('pas assez de données (0 loyer, 3 ventes)')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('tab', { name: 'Santé' }))
    expect(screen.getByText(/^7 médecins à moins de 650 m du centre/)).toBeInTheDocument()
    expect(screen.getByText(/^1 médecin à moins de 2 000 m du centre/)).toBeInTheDocument()
  })

  const open = async (tab: string, zones: ReturnType<typeof zone>[]) => {
    stubApi({ '/api/v1/map/zones/compare': () => ({ body: { ...COMPARE, zones } }) })
    show(zones.map((z) => z.code))
    await userEvent.click(await screen.findByRole('tab', { name: tab }))
    return screen.getByRole('tabpanel')
  }
  const lines = (panel: HTMLElement) =>
    [...panel.querySelectorAll('ul > li')].map((li) => li.textContent)
  const cells = (table: HTMLElement) =>
    within(table)
      .getAllByRole('row')
      .map((r) => [...r.children].map((c) => c.textContent))

  it('ranks the zones on what living there is like', async () => {
    const panel = await open('Cadre de vie', [
      zone('33063', { label: 'Bordeaux' }),
      zone('01001', { label: 'Le village', living: VILLAGE }),
      zone('33281', { label: 'Mérignac', living: null }),
      zone('99999', { label: 'Ailleurs', living: null, errors: { living: 'indisponible' } }),
    ])
    expect(lines(panel)).toEqual([
      'Bordeaux49/100 · 23e sur 39communes de plus de 100 000 habitants',
      'Le villagepas de classement : moins de 2 000 habitants',
      'Mérignacpas de donnée pour cette commune',
      'Ailleurssource indisponible',
    ])
    const [ours, theirs] = within(panel).getAllByRole('table')
    expect(ours).toHaveAccessibleName('Ce qui fait le score, chaque critère sur 100')
    expect(cells(ours!)).toEqual([
      ['', 'Bordeaux', 'Le village', 'Mérignac', 'Ailleurs'],
      ['Sécurité', '12', '—', '—', '—'],
      ['Santé', '76', '—', '—', '—'],
      ['Commerces et restaurants', '100', '—', '—', '—'],
      ['Sport, culture et loisirs', '3', '—', '—', '—'],
      ['Gare', '53', '—', '—', '—'],
    ])
    expect(theirs).toHaveAccessibleName('Selon mafrance.app, le 1er est le mieux classé')
    expect(cells(theirs!).slice(1)).toEqual([
      ['Sécurité', '29e sur 39', '—', '—', '—'],
      ['Environnement', '1er sur 39', '—', '—', '—'],
    ])
    expect(within(panel).getByRole('group')).toHaveTextContent(
      'Comment lire ces chiffresclassement calculé par Arpent.un site indépendant.',
    )
  })

  it('takes the criteria from a ranked zone, wherever it stands', async () => {
    const panel = await open('Cadre de vie', [
      zone('01001', { label: 'Le village', living: VILLAGE }),
      zone('33063', { label: 'Bordeaux' }),
    ])
    const [ours, theirs] = within(panel).getAllByRole('table')
    expect(cells(ours!)[1]).toEqual(['Sécurité', '—', '12'])
    expect(cells(theirs!)[1]).toEqual(['Sécurité', '—', '29e sur 39'])
  })

  it.each([
    ['Prix', 'dvf'],
    ['Évolution', 'dvf'],
    ['Loyers', 'loyers'],
    ['Rendement', 'loyers'],
    ['Cadre de vie', 'living'],
    ['Sécurité', 'living'],
    ['DPE', 'dpe'],
  ])('says the source of « %s » is down when %s failed', async (tab, source) => {
    const failed = zone('33063', { label: 'Bordeaux', errors: { [source]: 'délai dépassé' } })
    const panel = await open(tab, [
      failed,
      zone('33281', { label: 'Mérignac', errors: { x: 'y' } }),
    ])
    const [first, second] = lines(panel)
    expect(first).toBe('Bordeauxsource indisponible')
    expect(second).not.toContain('source indisponible')
  })

  it('gives each zone one colour, in the list, the lines and the tables', async () => {
    const panel = await open('Cadre de vie', [zone('33063'), zone('33281')])
    const dots = (within_: Element) =>
      [...within_.querySelectorAll<HTMLElement>('span.rounded-full')].map((d) => d.style.background)
    const colours = ['rgb(240, 97, 45)', 'rgb(42, 157, 143)']
    expect(dots(screen.getByRole('list', { name: 'Zones comparées' }))).toEqual(colours)
    expect(dots(panel.querySelector('ul')!)).toEqual(colours)
    expect(dots(within(panel).getAllByRole('table')[0]!)).toEqual(colours)
  })

  it('has no table and no caveat when no zone is ranked', async () => {
    const panel = await open('Cadre de vie', [zone('01001', { living: VILLAGE })])
    expect(within(panel).queryByRole('table')).toBeNull()
    expect(within(panel).queryByRole('group')).toBeNull()
  })

  it('says each caveat of the ranking once', async () => {
    const panel = await open('Cadre de vie', [zone('33063'), zone('33281')])
    expect([...panel.querySelectorAll('p')].map((p) => p.textContent)).toEqual([
      'classement calculé par Arpent.',
      'un site indépendant.',
    ])
  })

  it('sets the recorded crime beside that of the communes of the same size', async () => {
    const panel = await open('Sécurité', [
      zone('99999', { label: 'Ailleurs', living: null }),
      zone('33063', { label: 'Bordeaux' }),
      zone('01001', { label: 'Le village', living: VILLAGE }),
    ])
    expect(within(panel).getByRole('heading')).toHaveTextContent(
      'Délinquance enregistrée · moyenne 2023-2025',
    )
    expect(lines(panel)).toEqual([
      'Ailleurspas de donnée pour cette commune',
      'Bordeauxcommunes de plus de 100 000 habitants',
      // Its own caveat under it; the one both have, under the table.
      'Le villagecommune de moins de 2 000 habitantsnon publié ici.',
    ])
    expect(cells(within(panel).getByRole('table')).slice(1)).toEqual([
      ['Cambriolages de logementpour 1 000 logements', '—', '8,45,2', '≈ 4'],
      ['Vols sans violencepour 1 000 habitants', '—', '36,4', '—'],
    ])
    expect(within(panel).getByText('faits enregistrés.').closest('li')).toBeNull()
  })

  it('has no crime table without any figure', async () => {
    const panel = await open('Sécurité', [zone('33063', { living: null })])
    expect(within(panel).getByRole('heading')).toHaveTextContent(/^Délinquance enregistrée$/)
    expect(within(panel).queryByRole('table')).toBeNull()
  })

  it('names the nearest hospitals and counts the doctors, each source on its own', async () => {
    const lost = { living: null, doctors: null }
    const panel = await open('Santé', [
      zone('33063', { label: 'Bordeaux' }),
      zone('01001', { label: 'Le village', living: VILLAGE, doctors: { radius_m: 900, n: 1 } }),
      zone('33281', { label: 'Mérignac', ...lost, errors: { living: 'x', medecins: 'y' } }),
      zone('33318', { label: 'Pessac', ...lost }),
    ])
    expect(lines(panel)).toEqual([
      'BordeauxUrgencesHôpital Saint-André · 0,6 kmMaternité11,1 km' +
        'Généralistes16,9 pour 10 000 habitants (comparables : 11,4)' +
        'Autour7 médecins à moins de 650 m du centre (OpenStreetMap)',
      'Le villageUrgencesnon renseignéMaterniténon renseigné' +
        'Généralistes0 pour 10 000 habitants' +
        'Autour1 médecin à moins de 900 m du centre (OpenStreetMap)',
      'MérignacHôpitauxsource indisponibleAutoursource indisponible',
      'PessacHôpitauxpas de donnée pour cette communeAutourcentre de la zone inconnu',
    ])
  })

  it('sets furnished and unfurnished side by side, each caveat said once', async () => {
    const own = 'loyer mêlé : 12 meublées'
    const shared = 'loyer pris dans la carte des loyers'
    const of = (code: string, caveats: string[]) => {
      const z = zone(code)
      const extra = { by_furnishing: SPLIT, caveats }
      return zone(code, { rents: { ...z.rents!, ...extra }, yield: { ...z.yield!, ...extra } })
    }
    const zones = [of('33063000HT', [own, shared]), of('33281', [shared])]
    stubApi({ '/api/v1/map/zones/compare': () => ({ body: { ...COMPARE, zones } }) })
    show()
    await userEvent.click(await screen.findByRole('tab', { name: 'Loyers' }))
    const side = (label: string) => screen.getAllByText(label)[0]!.nextElementSibling
    expect(side('Meublé')).toHaveTextContent(/18,2 €\/m²\/mois.*12 annonces/)
    expect(side('Non meublé')).toHaveTextContent('pas assez d’annonces2 annonces')
    expect(screen.getAllByText(`${own}.`)).toHaveLength(1)
    expect(screen.getAllByText(`${shared}.`)).toHaveLength(1)
    // A zone's own caveat under it, the shared one under the list.
    expect(screen.getByText(`${own}.`).closest('li')).toHaveTextContent('33063000HT')
    expect(screen.getByText(`${shared}.`).closest('li')).toBeNull()
    await userEvent.click(screen.getByRole('tab', { name: 'Rendement' }))
    expect(side('Meublé')).toHaveTextContent('5,1 % brutventes : appartements12 annonces')
    expect(side('Non meublé')).toHaveTextContent('pas assez d’annonces2 annonces')
    expect(screen.getAllByText(`${shared}.`)).toHaveLength(1)
  })

  it('has no caveat and no split for zones without rents', async () => {
    const none = { rents: null, yield: null }
    const counted = { ...zone('33281').yield!, n_rents: 0, by_furnishing: SPLIT }
    const zones = [zone('33063000HT', none), zone('33063', none), zone('33281', { yield: counted })]
    stubApi({ '/api/v1/map/zones/compare': () => ({ body: { ...COMPARE, zones } }) })
    show(['33063000HT', '33063', '33281'], { furnished: true })
    const panel = screen.getByRole('region', { name: 'Zones comparables' })
    const paragraphs = () => [...panel.querySelectorAll('ul.space-y-2 p, ul.space-y-2 ~ p')]
    await userEvent.click(await screen.findByRole('tab', { name: 'Loyers' }))
    expect(screen.getAllByText('aucune location meublée en cache')).toHaveLength(2)
    const count = paragraphs().length
    expect(paragraphs().filter((p) => p.className.includes('first-letter:uppercase'))).toEqual([])
    await userEvent.click(screen.getByRole('tab', { name: 'Rendement' }))
    expect(paragraphs()).toHaveLength(count)
    expect(screen.queryByText('Meublé')).toBeNull()
  })

  it('blames the sales, not the ads, for a rent without a yield', async () => {
    const by_furnishing = {
      ...SPLIT,
      furnished: { ...SPLIT.furnished, yield_pct: null, sale_basis: null },
    }
    const zones = [zone('33281', { yield: { ...zone('33281').yield!, by_furnishing } })]
    stubApi({ '/api/v1/map/zones/compare': () => ({ body: { ...COMPARE, zones } }) })
    show(['33281'])
    await userEvent.click(await screen.findByRole('tab', { name: 'Rendement' }))
    expect(screen.getByText('Meublé').nextElementSibling).toHaveTextContent(
      'pas assez de ventes12 annonces',
    )
  })

  it('compares one side of the rentals only, and says which', async () => {
    const spy = stubApi({ '/api/v1/map/zones/compare': () => ({ body: COMPARE }) })
    show(CODES, { furnished: false })
    await userEvent.click(await screen.findByRole('tab', { name: 'Loyers' }))
    expect(sent(spy)).toEqual([
      'GET /api/v1/map/zones/compare?codes=33063000HT%2C33281&kind=all&furnished=false',
    ])
    expect(
      screen.getByText('Loyers demandés €/m²/mois · annonces non meublées en cache'),
    ).toBeVisible()
    expect(screen.getByText('aucune location non meublée en cache')).toBeVisible()
    expect(screen.queryByText('Meublé')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('tab', { name: 'Rendement' }))
    expect(screen.getByText(/loyers demandés \(locations non meublées\)/)).toBeVisible()
  })

  it('moves between enabled tabs with the arrow keys, skipping the disabled ones', async () => {
    stubApi({ 'GET /api/v1/map/zones/compare': () => ({ body: COMPARE }) })
    show()
    const rent = await screen.findByRole('tab', { name: 'Santé' })
    await userEvent.click(rent)
    await userEvent.keyboard('{ArrowRight}')
    expect(screen.getByRole('tab', { name: 'DPE' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('tab', { name: 'DPE' })).toHaveFocus()
    await userEvent.keyboard('{ArrowRight}')
    expect(screen.getByRole('tab', { name: 'Prix' })).toHaveAttribute('aria-selected', 'true')
    await userEvent.keyboard('{ArrowLeft}')
    expect(screen.getByRole('tab', { name: 'DPE' })).toHaveAttribute('aria-selected', 'true')
    await userEvent.keyboard('{Home}')
    expect(screen.getByRole('tab', { name: 'DPE' })).toHaveAttribute('aria-selected', 'true')
  })

  it('recomputes price gaps and percentage point differences when the reference moves', async () => {
    const zones = [2325, 2248].map((median, i) =>
      zone(CODES[i]!, {
        prices: { n: 12, p25: 2000, p75: 2500, median },
        evolution: { years: [], change_pct: i ? 3 : -1, from_year: 2020, to_year: 2024 },
      }),
    )
    stubApi({ 'GET /api/v1/map/zones/compare': () => ({ body: { ...COMPARE, zones } }) })
    function Panel() {
      const [codes, change] = useState(CODES)
      return <ZoneComparePanel codes={codes} onCodesChange={change} onClose={vi.fn()} />
    }
    renderPage(<Panel />)
    expect(await screen.findByText(/−3,31 % par rapport/)).toBeVisible()
    expect(screen.getAllByText(/par rapport à la réf/)).toHaveLength(1)
    await userEvent.click(screen.getByRole('tab', { name: 'Évolution' }))
    expect(screen.getByText(/\+4,00 points par rapport/)).toBeVisible()
    expect(screen.getAllByText(/par rapport à la réf/)).toHaveLength(1)
    await userEvent.click(screen.getByRole('button', { name: 'Prendre 33281 comme référence' }))
    expect(screen.getByText(/−4,00 points par rapport/)).toBeVisible()
    await userEvent.click(screen.getByRole('tab', { name: 'Prix' }))
    expect(screen.getByText(/\+3,43 % par rapport/)).toBeVisible()
  })

  it.each([
    [2022, 2024],
    [2021, 2023],
  ])('skips a zero reference and a different period (%i–%i)', async (from_year, to_year) => {
    const zones = [
      zone(CODES[0]!, { prices: { n: 0, median: 0 } }),
      zone(CODES[1]!, { evolution: { years: [], change_pct: 10, from_year, to_year } }),
    ]
    stubApi({ 'GET /api/v1/map/zones/compare': () => ({ body: { ...COMPARE, zones } }) })
    show()
    await screen.findByText('pas de vente retenue')
    expect(screen.queryByText(/par rapport/)).toBeNull()
    await userEvent.click(screen.getByRole('tab', { name: 'Évolution' }))
    expect(screen.getByText(/Période différente/)).toBeVisible()
  })

  it.each([
    {
      name: 'no price for the reference',
      zones: [zone(CODES[0]!, { prices: null }), zone(CODES[1]!)],
    },
    {
      name: 'no price for the other zone',
      zones: [zone(CODES[0]!), zone(CODES[1]!, { prices: null })],
    },
    {
      name: 'no median for the other zone',
      zones: [zone(CODES[0]!), zone(CODES[1]!, { prices: { n: 0 } })],
    },
    { name: 'incomplete response', zones: [] },
    { name: 'reference not found', zones: [zone(CODES[0]!, { found: false }), zone(CODES[1]!)] },
    {
      name: 'reference source failed',
      zones: [zone(CODES[0]!, { errors: { dvf: 'indisponible' } }), zone(CODES[1]!)],
    },
  ])('does not infer price gaps with $name', async ({ zones }) => {
    stubApi({ '/api/v1/map/zones/compare': () => ({ body: { ...COMPARE, zones } }) })
    show()
    await screen.findByText(/Prix ventes €/i)
    expect(screen.queryByText(/par rapport/)).toBeNull()
    await userEvent.click(screen.getByRole('tab', { name: 'Évolution' }))
    expect(await screen.findByText(/Évolution du prix/)).toBeVisible()
    if (!zones[0]?.found || zones[0].errors.dvf)
      expect(screen.queryByText(/par rapport/)).toBeNull()
  })

  it('makes a zone the reference, removes one, and closes on the last', async () => {
    stubApi({ 'GET /api/v1/map/zones/compare': () => ({ body: COMPARE }) })
    const { onCodesChange, onClose } = show()
    await screen.findByText(/4\s975 €\/m²/)
    expect(
      screen.getByRole('button', { name: 'Prendre Bordeaux · section HT comme référence' }),
    ).toBeDisabled()
    await userEvent.click(screen.getByRole('button', { name: 'Prendre Mérignac comme référence' }))
    expect(onCodesChange).toHaveBeenLastCalledWith(['33281', '33063000HT'])
    await userEvent.click(screen.getByRole('button', { name: 'Retirer Bordeaux · section HT' }))
    expect(onCodesChange).toHaveBeenLastCalledWith(['33281'])
    await userEvent.click(screen.getByRole('button', { name: 'Fermer la comparaison' }))
    expect(onClose).toHaveBeenCalledTimes(1)
  })

  it('closes when its only zone is removed', async () => {
    stubApi({ 'GET /api/v1/map/zones/compare': () => ({ body: { ...COMPARE, zones: [] } }) })
    const { onCodesChange, onClose } = show(['33063'])
    await userEvent.click(await screen.findByRole('button', { name: 'Retirer 33063' }))
    expect(onClose).toHaveBeenCalled()
    expect(onCodesChange).not.toHaveBeenCalled()
  })

  it('names unknown zones and failed sources, zone by zone', async () => {
    const body = {
      ...COMPARE,
      zones: [
        zone('99999', { found: false, label: '99999', prices: null }),
        zone('33063', { label: 'Bordeaux', errors: { dvf: 'source indisponible' } }),
        zone('33281', { label: 'Mérignac', prices: { n: 0 } }),
      ],
    }
    stubApi({ 'GET /api/v1/map/zones/compare': () => ({ body }) })
    show(['99999', '33063', '33281'])
    expect(await screen.findByText('zone inconnue')).toBeInTheDocument()
    expect(screen.getByText('source indisponible')).toBeInTheDocument()
    expect(screen.getByText('pas de vente retenue')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('tab', { name: 'Santé' }))
    expect(screen.getAllByText(/à moins de/)).toHaveLength(2)
    await userEvent.click(screen.getByRole('tab', { name: 'Évolution' }))
    expect(screen.getAllByTestId('evolution-line')).toHaveLength(3)
  })

  it('says when a zone has no DPE, no centre or no evolution', async () => {
    const body = {
      ...COMPARE,
      zones: [zone('33063', { dpe: null, doctors: null, evolution: null, yield: null })],
    }
    stubApi({ 'GET /api/v1/map/zones/compare': () => ({ body }) })
    show(['33063'])
    await userEvent.click(await screen.findByRole('tab', { name: 'DPE' }))
    expect(screen.getByText('aucun DPE')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('tab', { name: 'Santé' }))
    expect(screen.getByText('centre de la zone inconnu')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('tab', { name: 'Évolution' }))
    expect(screen.queryByRole('img')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('tab', { name: 'Rendement' }))
    expect(screen.getByText('pas assez de données (0 loyer, 0 vente)')).toBeInTheDocument()
  })

  it('shows a skeleton while loading, then a discreet error with a retry', async () => {
    const hold = holdReplies()
    let fail = false
    stubApi({
      'GET /api/v1/map/zones/compare': () =>
        fail ? { status: 503, body: { detail: 'x' } } : hold.reply(COMPARE)(),
    })
    const view = show()
    expect(screen.getByRole('status', { name: 'Chargement de la comparaison…' })).toBeVisible()
    // Before the API answers, the twelve tabs are listed and all off.
    expect(screen.getAllByRole('tab').every((t) => (t as HTMLButtonElement).disabled)).toBe(true)
    hold.release()
    expect(await screen.findByText(/4\s975 €\/m²/)).toBeInTheDocument()
    view.onClose.mockClear()
    fail = true
    renderPage(<ZoneComparePanel codes={CODES} onCodesChange={vi.fn()} onClose={vi.fn()} />)
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Comparaison indisponible pour le moment.')
    fail = false
    await userEvent.click(within(alert).getByRole('button', { name: 'Réessayer' }))
    expect(await screen.findAllByText(/4\s975 €\/m²/)).toHaveLength(2)
  })

  it('passes the property type along', async () => {
    const spy = stubApi({ 'GET /api/v1/map/zones/compare': () => ({ body: COMPARE }) })
    show(CODES, { kind: 'house' })
    await screen.findByText(/4\s975 €\/m²/)
    expect(sent(spy)).toContain('GET /api/v1/map/zones/compare?codes=33063000HT%2C33281&kind=house')
  })
})

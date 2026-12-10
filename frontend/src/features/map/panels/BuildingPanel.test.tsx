import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { BuildingSheet } from '../../../api/map'
import { SHEET } from '../../../test/mapFixtures'
import { holdReplies, renderPage, sent, stubApi } from '../../../test/utils'
import { BuildingPanel } from './BuildingPanel'

const POINT = { lat: 44.8350004, lng: -0.5750004 }

function show(props: Partial<Parameters<typeof BuildingPanel>[0]> = {}) {
  const onClose = vi.fn()
  renderPage(<BuildingPanel point={POINT} onClose={onClose} {...props} />)
  return { onClose }
}

function withSheet(sheet: Partial<BuildingSheet> = {}) {
  return stubApi({ 'GET /api/v1/map/building': () => ({ body: { ...SHEET, ...sheet } }) })
}

describe('BuildingPanel', () => {
  it('asks for the rounded point and shows the medians and the facts', async () => {
    const spy = withSheet()
    show()
    const panel = screen.getByRole('complementary', { name: 'Fiche bâtiment' })
    expect(within(panel).getByRole('heading', { name: 'Fiche bâtiment' })).toBeInTheDocument()
    expect(await within(panel).findByText('HVGQ9N7XQHN5')).toBeInTheDocument()
    expect(sent(spy)).toContain('GET /api/v1/map/building?lat=44.835&lng=-0.575')
    expect(within(panel).getByText('84 Rue du Loup, 33000 Bordeaux')).toBeInTheDocument()
    expect(within(panel).getByText(/4\s932 €\/m²/)).toBeInTheDocument()
    expect(within(panel).getByText('Médiane section')).toBeInTheDocument()
    expect(within(panel).getByText(/4\s240 €\/m²/)).toBeInTheDocument()
    expect(within(panel).getByText('Médiane commune')).toBeInTheDocument()
    const facts = Object.fromEntries(
      within(panel)
        .getAllByRole('term')
        .map((dt) => [dt.textContent, dt.nextElementSibling?.textContent]),
    )
    expect(facts).toEqual({
      Logements: '12',
      Niveaux: '5',
      'Période de construction': 'avant 1948 (1930)',
      'Parcelle (m²)': '412',
      'Zone PLU': 'UA · Zone urbaine',
    })
  })

  it('reads « non renseigné » for every fact no source fills', async () => {
    withSheet({ building: null, parcel: null, zoning: null, section_median: null })
    show()
    await screen.findByText('Médiane commune')
    expect(screen.getAllByText('non renseigné')).toHaveLength(5)
    expect(screen.getByText('—', { selector: 'p' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Comparer la section' })).not.toBeInTheDocument()
  })

  it('groups the DPE by floor, folded, one line per dwelling', async () => {
    withSheet()
    show()
    const dpe = await screen.findByRole('region', { name: 'Biens (DPE)' })
    expect(within(dpe).getByRole('heading')).toHaveTextContent('3 biens (DPE)')
    const ground = within(dpe).getByRole('button', { name: 'Rez-de-chaussée · 2 logements' })
    expect(ground).toHaveAttribute('aria-expanded', 'false')
    expect(within(dpe).getByRole('button', { name: '2e étage · 1 logement' })).toBeInTheDocument()
    await userEvent.click(ground)
    expect(ground).toHaveAttribute('aria-expanded', 'true')
    const line = within(dpe).getByText('25 m²').closest('li')!
    expect(line).toHaveTextContent('25 m²277 kWh/m²ÉlectricitéDPE août 2025')
    expect(within(line).getByLabelText('DPE D')).toHaveStyle({ background: '#fdea14' })
    expect(within(line).getByLabelText('GES B')).toBeInTheDocument()
    // Missing values: a dash, never a guess.
    const second = within(dpe).getByText('40 m²').closest('li')!
    expect(second).toHaveTextContent('—non renseigné')
    await userEvent.click(ground)
    expect(within(dpe).queryByText('25 m²')).not.toBeInTheDocument()
  })

  it('lists the parcel sales by year, the latest open', async () => {
    withSheet()
    show()
    const sales = await screen.findByRole('region', { name: 'Ventes de la parcelle' })
    expect(within(sales).getByRole('heading')).toHaveTextContent('3 ventes')
    const y2025 = within(sales).getByRole('button', {
      name: /^2025 · 1 vente · médiane 4\s500 €\/m²$/,
    })
    expect(y2025).toHaveAttribute('aria-expanded', 'true')
    expect(within(sales).getByText('20 août 2025').closest('li')).toHaveTextContent(
      /20 août 2025117\s000 €4\s500 €\/m²26 m²Appartement/,
    )
    const y2024 = within(sales).getByRole('button', { name: /^2024 · 2 ventes/ })
    await userEvent.click(y2024)
    expect(within(sales).getByText(/Appartement, Dépendance · 2 lots/)).toBeInTheDocument()
    const bare = within(sales).getByText('11 avril 2024').closest('li')!
    expect(bare).toHaveTextContent(/50\s000 €——non renseigné$/)
  })

  it('says when DVF has no parcel ids, no sale or no DPE here', async () => {
    withSheet({
      sales: { total: 0, years: [], available: false },
      dpe: { total: 0, floors: [] },
    })
    const first = renderPage(<BuildingPanel point={POINT} onClose={vi.fn()} />)
    expect(await screen.findByText(/n’a pas encore les identifiants de parcelle/)).toBeVisible()
    expect(screen.getByText('Aucun DPE à cette adresse.')).toBeInTheDocument()
    first.unmount()
    withSheet({ sales: { total: 0, years: [], available: true } })
    show()
    expect(await screen.findByText('Aucune vente DVF sur cette parcelle.')).toBeVisible()
  })

  it('names the sources that failed', async () => {
    withSheet({ errors: { rnb: 'source indisponible', dpe: 'délai dépassé', other: 'x' } })
    show()
    expect(await screen.findByText('Sources indisponibles : RNB, DPE, other.')).toBeVisible()
  })

  it('pins itself, or follows a controlled pin', async () => {
    withSheet()
    const onPinnedChange = vi.fn()
    const first = renderPage(
      <BuildingPanel point={POINT} onClose={vi.fn()} onPinnedChange={onPinnedChange} />,
    )
    const pin = await screen.findByRole('button', { name: 'Épingler la fiche' })
    expect(pin).toHaveAttribute('aria-pressed', 'false')
    await userEvent.click(pin)
    expect(screen.getByRole('button', { name: 'Détacher la fiche' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    expect(onPinnedChange).toHaveBeenLastCalledWith(true)
    first.unmount()
    show({ pinned: true, onPinnedChange })
    await userEvent.click(await screen.findByRole('button', { name: 'Détacher la fiche' }))
    expect(onPinnedChange).toHaveBeenLastCalledWith(false)
  })

  it('offers to compare the section and closes', async () => {
    withSheet()
    const onCompareSection = vi.fn()
    const { onClose } = show({ onCompareSection })
    await userEvent.click(await screen.findByRole('button', { name: 'Comparer la section' }))
    expect(onCompareSection).toHaveBeenCalledWith('33063000HT')
    await userEvent.click(screen.getByRole('button', { name: 'Fermer la fiche' }))
    expect(onClose).toHaveBeenCalled()
  })

  it('shows a skeleton with the coordinates, then a discreet error with a retry', async () => {
    const hold = holdReplies()
    let fail = true
    stubApi({
      'GET /api/v1/map/building': () =>
        fail ? { status: 503, body: { detail: 'x' } } : hold.reply(SHEET)(),
    })
    show()
    expect(screen.getByRole('status', { name: 'Chargement de la fiche…' })).toBeVisible()
    expect(screen.getByText('44.83500, -0.57500')).toBeInTheDocument()
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Fiche indisponible pour le moment.')
    fail = false
    hold.release()
    await userEvent.click(within(alert).getByRole('button', { name: 'Réessayer' }))
    expect(await screen.findByText('HVGQ9N7XQHN5')).toBeInTheDocument()
  })
})

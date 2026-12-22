import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { SearchFilters } from '../../api/client'
import { FiltersDrawer } from './FiltersDrawer'

function open(filters: SearchFilters = {}) {
  const onApply = vi.fn()
  const onClose = vi.fn()
  render(<FiltersDrawer filters={filters} onApply={onApply} onClose={onClose} />)
  const dialog = screen.getByRole('dialog', { name: 'Filtres' })
  return { onApply, onClose, dialog, d: within(dialog) }
}

describe('FiltersDrawer', () => {
  it('opens on the current filters', () => {
    const { d } = open({
      property_type: 'land',
      price_min: 0,
      price_max: 300000,
      surface_min: 500,
      rooms_min: 2,
      dpe_max: 'C',
      seller_kind: 'pro',
      seen_days: 7,
    })
    expect(d.getByLabelText('Type de bien')).toHaveValue('land')
    expect(d.getByLabelText('Prix (€) minimum')).toHaveValue(0)
    expect(d.getByLabelText('Prix (€) maximum')).toHaveValue(300000)
    expect(d.getByLabelText('Surface (m²) minimum')).toHaveValue(500)
    expect(d.getByLabelText('Surface (m²) maximum')).toHaveValue(null)
    expect(d.getByLabelText('Pièces (minimum)')).toHaveValue(2)
    expect(d.getByLabelText('DPE au plus')).toHaveValue('C')
    expect(d.getByLabelText('Vendeur')).toHaveValue('pro')
    expect(d.getByLabelText('Vue depuis (jours)')).toHaveValue(7)
  })

  it('offers every property type and every DPE letter', () => {
    const { d } = open()
    const types = within(d.getByLabelText('Type de bien')).getAllByRole('option')
    expect(types.map((o) => o.textContent)).toEqual([
      'Tous',
      'Appartement',
      'Maison',
      'Immeuble',
      'Terrain',
      'Parking',
      'Autre',
    ])
    const letters = within(d.getByLabelText('DPE au plus')).getAllByRole('option')
    expect(letters.map((o) => o.textContent)).toEqual(['Indifférent', ...'ABCDEFG'])
  })

  it('asks a rental whether it is furnished, by keyboard too', async () => {
    const { d, onApply } = open({ kind: 'for_rent', furnished: false })
    const group = within(d.getByRole('group', { name: 'Meublé ou non' }))
    expect(group.getAllByRole('radio').map((r) => (r as HTMLInputElement).value)).toEqual([
      '',
      'true',
      'false',
    ])
    expect(group.getByRole('radio', { name: 'Non meublé' })).toBeChecked()
    expect(group.getByText(/ne le précisent pas sont écartées/)).toBeVisible()
    group.getByRole('radio', { name: 'Non meublé' }).focus()
    await userEvent.keyboard('{ArrowUp}')
    expect(group.getByRole('radio', { name: 'Meublé' })).toBeChecked()
    await userEvent.click(d.getByRole('button', { name: 'Appliquer' }))
    expect(onApply).toHaveBeenLastCalledWith({ kind: 'for_rent', furnished: true })
    await userEvent.click(group.getByRole('radio', { name: 'Tous' }))
    expect(group.queryByText(/sont écartées/)).not.toBeInTheDocument()
    await userEvent.click(d.getByRole('button', { name: 'Appliquer' }))
    expect(onApply).toHaveBeenLastCalledWith({ kind: 'for_rent' })
  })

  it('does not ask it of a sale', () => {
    const { d } = open()
    expect(d.queryByRole('group', { name: 'Meublé ou non' })).not.toBeInTheDocument()
  })

  it('applies numbers as numbers and keeps the filters it does not edit', async () => {
    const { d, onApply, onClose } = open({
      city: 'Nancy',
      q: 'balcon',
      kind: 'for_rent',
      sort: 'discount',
      near: '48.69,6.18',
      radius_km: 5,
    })
    await userEvent.type(d.getByLabelText('Prix (€) minimum'), '0')
    await userEvent.type(d.getByLabelText('Surface (m²) maximum'), '80')
    await userEvent.type(d.getByLabelText('Vue depuis (jours)'), '7')
    await userEvent.selectOptions(d.getByLabelText('Vendeur'), 'private')
    await userEvent.click(d.getByRole('button', { name: 'Appliquer' }))
    expect(onApply).toHaveBeenCalledWith({
      city: 'Nancy',
      q: 'balcon',
      kind: 'for_rent',
      sort: 'discount',
      near: '48.69,6.18',
      radius_km: 5,
      price_min: 0,
      surface_max: 80,
      seen_days: 7,
      seller_kind: 'private',
    })
    expect(onClose).not.toHaveBeenCalled()
  })

  it('a cleared field removes its filter', async () => {
    const { d, onApply } = open({ price_max: 300000, rooms_min: 3, dpe_max: 'D', city: 'Nancy' })
    await userEvent.clear(d.getByLabelText('Prix (€) maximum'))
    await userEvent.clear(d.getByLabelText('Pièces (minimum)'))
    await userEvent.selectOptions(d.getByLabelText('DPE au plus'), '')
    await userEvent.click(d.getByRole('button', { name: 'Appliquer' }))
    expect(onApply).toHaveBeenCalledWith({ city: 'Nancy' })
  })

  it('a negative value is refused by the form itself', async () => {
    const { d, onApply } = open()
    await userEvent.type(d.getByLabelText('Pièces (minimum)'), '-2')
    await userEvent.click(d.getByRole('button', { name: 'Appliquer' }))
    expect(onApply).not.toHaveBeenCalled()
    expect(d.getByLabelText('Pièces (minimum)')).toBeInvalid()
  })

  // Sans `step`, le pas par défaut (1) faisait refuser « 80,5 m² » ou
  // « 1,5 jour » par le navigateur, alors que `fromDraft` sait lire une décimale.
  it('accepts a decimal surface', async () => {
    const { d, onApply } = open()
    await userEvent.type(d.getByLabelText('Surface (m²) maximum'), '80.5')
    await userEvent.click(d.getByRole('button', { name: 'Appliquer' }))
    expect(onApply).toHaveBeenCalledWith({ surface_max: 80.5 })
  })

  it('accepts decimals for the surface floor, the prices and the days', async () => {
    const { d, onApply } = open()
    await userEvent.type(d.getByLabelText('Surface (m²) minimum'), '45.25')
    await userEvent.type(d.getByLabelText('Prix (€) minimum'), '99999.5')
    await userEvent.type(d.getByLabelText('Prix (€) maximum'), '150000.5')
    await userEvent.type(d.getByLabelText('Vue depuis (jours)'), '1.5')
    await userEvent.click(d.getByRole('button', { name: 'Appliquer' }))
    expect(onApply).toHaveBeenCalledWith({
      surface_min: 45.25,
      price_min: 99999.5,
      price_max: 150000.5,
      seen_days: 1.5,
    })
  })

  it('a room count stays a whole number', async () => {
    const { d, onApply } = open()
    await userEvent.type(d.getByLabelText('Pièces (minimum)'), '2.5')
    await userEvent.click(d.getByRole('button', { name: 'Appliquer' }))
    expect(onApply).not.toHaveBeenCalled()
    expect(d.getByLabelText('Pièces (minimum)')).toBeInvalid()
  })

  it('« Réinitialiser » empties the drawer only, until « Appliquer »', async () => {
    const { d, onApply } = open({ property_type: 'house', price_max: 1, city: 'Nancy' })
    await userEvent.click(d.getByRole('button', { name: 'Réinitialiser' }))
    expect(d.getByLabelText('Type de bien')).toHaveValue('')
    expect(d.getByLabelText('Prix (€) maximum')).toHaveValue(null)
    expect(onApply).not.toHaveBeenCalled()
    await userEvent.click(d.getByRole('button', { name: 'Appliquer' }))
    expect(onApply).toHaveBeenCalledWith({ city: 'Nancy' })
  })

  it('« Fermer » discards the draft', async () => {
    const { d, onApply, onClose } = open({ price_max: 1 })
    await userEvent.type(d.getByLabelText('Prix (€) minimum'), '5')
    await userEvent.click(d.getByRole('button', { name: 'Fermer' }))
    expect(onClose).toHaveBeenCalledTimes(1)
    expect(onApply).not.toHaveBeenCalled()
  })

  it('submits with Enter from a field', async () => {
    const { d, onApply } = open()
    await userEvent.type(d.getByLabelText('Prix (€) maximum'), '250000{Enter}')
    expect(onApply).toHaveBeenCalledWith({ price_max: 250000 })
  })
})

describe('FiltersDrawer, proximité', () => {
  it('sets a station and a school distance, with a level', async () => {
    const { d, onApply } = open({ city: 'Nancy' })
    await userEvent.selectOptions(d.getByLabelText('Gare à moins de'), '1000')
    await userEvent.selectOptions(d.getByLabelText('École à moins de'), '500')
    await userEvent.selectOptions(d.getByLabelText('Niveau'), 'college')
    await userEvent.click(d.getByRole('button', { name: 'Appliquer' }))
    expect(onApply).toHaveBeenCalledWith({
      city: 'Nancy',
      station_max_m: 1000,
      school_max_m: 500,
      school_level: 'college',
    })
  })

  it('keeps a distance typed in the search box among the choices', () => {
    const { d } = open({ station_max_m: 800 })
    const select = d.getByLabelText('Gare à moins de')
    expect(select).toHaveValue('800')
    expect(within(select).getByRole('option', { name: '800 m' })).toBeInTheDocument()
  })

  it('« Indifférent » clears it, and says what the distances are worth', async () => {
    const { d, onApply } = open({ station_max_m: 500, school_level: 'lycee' })
    expect(d.getByText(/Gares SNCF seulement : ni métro ni tram/)).toHaveTextContent(
      /position de l’annonce floutée de quelques centaines de mètres/,
    )
    await userEvent.selectOptions(d.getByLabelText('Gare à moins de'), '')
    await userEvent.selectOptions(d.getByLabelText('Niveau'), '')
    await userEvent.click(d.getByRole('button', { name: 'Appliquer' }))
    expect(onApply).toHaveBeenCalledWith({})
  })
})

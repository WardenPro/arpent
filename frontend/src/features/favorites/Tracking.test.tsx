import { act, fireEvent, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { useFavorites } from '../../api/account'
import type { Favorite } from '../../api/client'
import { makeFavorite, renderPage, stubApi } from '../../test/utils'
import { Tracking } from './Tracking'

/** The block over the cached list, as both pages use it. */
function Followed() {
  const favorite = useFavorites().data?.[0]
  return favorite ? <Tracking favorite={favorite} name="T3" /> : null
}

/** A server that keeps what it is sent; `refuse` makes it answer 422. */
function server(extra: Partial<Favorite> = {}) {
  const state = { favorite: makeFavorite('a1', extra), refuse: false, patches: [] as unknown[] }
  stubApi({
    'GET /api/v1/me/favorites': () => ({ body: [state.favorite] }),
    'PATCH /api/v1/me/favorites/a1': async (_u, req) => {
      const patch = (await req.json()) as Partial<Favorite>
      state.patches.push(patch)
      if (state.refuse) return { status: 422, body: { detail: 'note trop longue' } }
      state.favorite = { ...state.favorite, ...patch }
      return { body: state.favorite }
    },
  })
  return state
}

const open = async (name: RegExp) => userEvent.click(await screen.findByRole('button', { name }))

describe('Tracking', () => {
  it('saves the note, the visit and the offer without a button, and says so', async () => {
    const state = server()
    renderPage(<Followed />)
    await open(/^Ajouter un suivi/)
    const note = screen.getByLabelText('Note, visible de vous seul')
    await userEvent.type(note, 'Vue mer')
    expect(screen.getByText('Enregistrement…')).toBeInTheDocument()
    await userEvent.tab()
    expect(await screen.findByText('Enregistré')).toBeInTheDocument()
    expect(state.patches).toEqual([{ note: 'Vue mer' }])

    fireEvent.change(screen.getByLabelText('Visite'), { target: { value: '2027-01-09T14:30' } })
    await userEvent.type(screen.getByLabelText('Offre (€)'), '230 000')
    await userEvent.tab()
    await waitFor(() => expect(state.favorite.offer_amount).toBe(230_000))
    expect(state.favorite.visit_at).toBe(new Date('2027-01-09T14:30').getTime() / 1000)

    await open(/^Terminé/)
    expect(await screen.findByText(/9 janv\. 2027/)).toBeInTheDocument()
    expect(screen.getByText(/^230\s000\s€$/)).toBeInTheDocument()
    expect(screen.getByText('Vue mer')).toBeInTheDocument()
  })

  it('keeps what was typed when the save fails, closed or not, and tries again', async () => {
    const state = server({ note: 'ancienne' })
    state.refuse = true
    renderPage(<Followed />)
    await open(/^Modifier le suivi/)
    await userEvent.type(screen.getByLabelText('Note, visible de vous seul'), ' + neuve')
    await open(/^Terminé/)
    expect(await screen.findByRole('alert')).toHaveTextContent('Non enregistré : note trop longue')
    state.refuse = false
    await userEvent.click(screen.getByRole('button', { name: 'Réessayer' }))
    expect(await screen.findByText('Enregistré')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(state.favorite.note).toBe('ancienne + neuve')
  })

  it('never sends an amount or a date that is not one, and clears an emptied field', async () => {
    const state = server({ offer_amount: 200_000 })
    renderPage(<Followed />)
    await open(/^Modifier le suivi/)
    const offer = screen.getByLabelText('Offre (€)')
    await userEvent.clear(offer)
    await userEvent.type(offer, '12,5')
    await userEvent.tab()
    expect(offer).toBeInvalid()
    expect(offer).toHaveAccessibleDescription('Un montant en euros, sans centimes.')
    fireEvent.change(screen.getByLabelText('Visite'), { target: { value: '1987-01-09T14:30' } })
    expect(screen.getByLabelText('Visite')).toHaveAccessibleDescription(/entre 2000 et 2037/)
    fireEvent.blur(screen.getByLabelText('Visite'))
    expect(state.patches).toEqual([])

    await userEvent.clear(offer)
    await userEvent.tab()
    await waitFor(() => expect(state.patches).toEqual([{ offer_amount: null }]))
  })

  it('has no offer on a rental, and counts only near the limit', async () => {
    server({ kind: 'for_rent' })
    renderPage(<Followed />)
    await open(/^Ajouter un suivi/)
    expect(screen.queryByLabelText('Offre (€)')).not.toBeInTheDocument()
    const note = screen.getByLabelText('Note, visible de vous seul')
    expect(note).toHaveAttribute('maxlength', '4000')
    fireEvent.change(note, { target: { value: 'x'.repeat(3600) } })
    expect(screen.queryByText('3600 / 4000')).not.toBeInTheDocument()
    fireEvent.change(note, { target: { value: 'x'.repeat(3601) } })
    expect(screen.getByText('3601 / 4000')).toBeInTheDocument()
  })

  it('says a note waits for the network', async () => {
    server()
    renderPage(<Followed />)
    await open(/^Ajouter un suivi/)
    const line = Object.getOwnPropertyDescriptor(Navigator.prototype, 'onLine')!
    Object.defineProperty(Navigator.prototype, 'onLine', { configurable: true, get: () => false })
    try {
      act(() => void window.dispatchEvent(new Event('offline')))
      await userEvent.type(screen.getByLabelText('Note, visible de vous seul'), 'a')
      expect(screen.getByText(/^Hors ligne/)).toBeInTheDocument()
    } finally {
      Object.defineProperty(Navigator.prototype, 'onLine', line)
      act(() => void window.dispatchEvent(new Event('online')))
    }
  })
})

describe('StageSelect', () => {
  it('saves a stage picked from the list at once', async () => {
    const state = server()
    renderPage(<Followed />)
    const stage = await screen.findByRole('combobox', { name: 'Étape : T3' })
    expect(stage).toHaveDisplayValue('À étudier')
    await userEvent.selectOptions(stage, 'Offre')
    expect(await screen.findByText('Étape enregistrée')).toBeInTheDocument()
    expect(stage).toHaveDisplayValue('Offre')
    expect(state.patches).toEqual([{ stage: 'offer' }])
  })

  it('waits for Enter, or for the field to be left, when arrows step through it', async () => {
    const state = server()
    renderPage(<Followed />)
    const stage = await screen.findByRole('combobox', { name: 'Étape : T3' })
    stage.focus()
    fireEvent.keyDown(stage, { key: 'ArrowDown' })
    fireEvent.change(stage, { target: { value: 'to_contact' } })
    fireEvent.keyDown(stage, { key: 'ArrowDown' })
    fireEvent.change(stage, { target: { value: 'visit' } })
    expect(state.patches).toEqual([])
    fireEvent.keyDown(stage, { key: 'Enter' })
    await waitFor(() => expect(state.patches).toEqual([{ stage: 'visit' }]))
    expect(await screen.findByText('Étape enregistrée')).toBeInTheDocument()

    fireEvent.keyDown(stage, { key: 'ArrowDown' })
    fireEvent.change(stage, { target: { value: 'offer' } })
    fireEvent.blur(stage)
    await waitFor(() => expect(state.patches).toHaveLength(2))
  })

  it('goes back to the stage the server has when it refuses', async () => {
    const state = server()
    state.refuse = true
    renderPage(<Followed />)
    const stage = await screen.findByRole('combobox', { name: 'Étape : T3' })
    await userEvent.selectOptions(stage, 'Écarté')
    expect(await screen.findByRole('alert')).toHaveTextContent('Étape non enregistrée')
    expect(stage).toHaveDisplayValue('À étudier')
  })
})

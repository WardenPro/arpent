import { act, fireEvent, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { useFavorites } from '../../api/account'
import type { Favorite } from '../../api/client'
import { makeFavorite, renderPage, stubApi } from '../../test/utils'
import { StageSelect } from './StageSelect'
import { Tracking } from './Tracking'

/** The block over the cached list, as both pages use it. */
function Followed() {
  const favorite = useFavorites().data?.[0]
  return favorite ? <Tracking favorite={favorite} name="T3" /> : null
}

/** A server that keeps what it is sent; `refuse` makes it answer 422, `held` makes it wait. */
function server(extra: Partial<Favorite> = {}) {
  const state = {
    favorite: makeFavorite('a1', extra),
    refuse: false,
    patches: [] as unknown[],
    keepalive: false,
    held: undefined as Promise<void> | undefined,
  }
  stubApi({
    'GET /api/v1/me/favorites': () => ({ body: [state.favorite] }),
    'PATCH /api/v1/me/favorites/a1': async (_u, req) => {
      const patch = (await req.json()) as Partial<Favorite>
      state.patches.push(patch)
      state.keepalive = req.keepalive
      await state.held
      if (state.refuse) return { status: 422, body: { detail: 'note trop longue' } }
      state.favorite = { ...state.favorite, ...patch }
      return { body: state.favorite }
    },
  })
  return state
}

/** Makes the server wait, until the function returned is called. */
function hold(state: ReturnType<typeof server>) {
  let release = () => {}
  state.held = new Promise((resolve) => (release = resolve))
  return () => release()
}

/** A visit as the field holds it, and as the server keeps it. */
const VISIT = '2027-01-09T14:30'
const VISIT_AT = new Date(VISIT).getTime() / 1000

const noteField = () => screen.getByLabelText('Note, visible de vous seul')
const visitInput = () => screen.getByLabelText('Visite')

/** As a browser reports a date with a part missing: an empty value, marked as bad input. */
const halfTyped = (badInput: boolean) =>
  Object.defineProperty(visitInput(), 'validity', { configurable: true, value: { badInput } })

/** The line that says how the save went (the other one is the stage's). */
const saveState = () => screen.getAllByRole('status').at(-1)

const open = async (name: RegExp) => userEvent.click(await screen.findByRole('button', { name }))

describe('Tracking', () => {
  it('saves the note, the visit and the offer without a button, and says so', async () => {
    const state = server()
    renderPage(<Followed />)
    await open(/^Ajouter un suivi/)
    expect(saveState()).toBeEmptyDOMElement()
    expect(visitInput()).toBeValid()
    expect(screen.getByLabelText('Offre (€)')).toBeValid()
    await userEvent.type(noteField(), 'Vue mer')
    expect(screen.getByText('Enregistrement…')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    await userEvent.tab()
    expect(await screen.findByText('Enregistré')).toBeInTheDocument()
    expect(state.patches).toEqual([{ note: 'Vue mer' }])
    // The last words typed still leave when the tab closes on them.
    expect(state.keepalive).toBe(true)

    fireEvent.change(visitInput(), { target: { value: VISIT } })
    fireEvent.blur(visitInput())
    expect(visitInput()).toHaveValue(VISIT)
    expect(visitInput()).toBeValid()
    const offer = screen.getByLabelText('Offre (€)')
    await userEvent.type(offer, '230 000')
    expect(offer).toBeValid()
    await userEvent.tab()
    // Saved, the field shows what the server holds.
    await waitFor(() => expect(offer).toHaveValue('230000'))
    expect(state.patches.slice(1)).toEqual([{ visit_at: VISIT_AT }, { offer_amount: 230_000 }])

    await open(/^Terminé/)
    expect(await screen.findByText(/9 janv\. 2027/)).toBeInTheDocument()
    expect(screen.getByText(/^230\s000\s€$/)).toBeInTheDocument()
    expect(screen.getByText('Vue mer')).toBeInTheDocument()
  })

  it('reads only what is written: a visit, an offer or a note', async () => {
    const read = async (extra: Partial<Favorite>) => {
      server(extra)
      const { container, unmount } = renderPage(<Followed />)
      await screen.findByRole('button', { name: /^Modifier le suivi/ })
      const facts = screen.queryAllByRole('term').map((t) => t.textContent)
      const list = container.querySelector('dl') !== null
      const note = screen.queryByText(/Vue/)
      unmount()
      return { facts, list, note }
    }
    expect(await read({ visit_at: VISIT_AT })).toEqual({
      facts: ['Visite'],
      list: true,
      note: null,
    })
    expect(await read({ offer_amount: 1 })).toEqual({ facts: ['Offre'], list: true, note: null })
    const { facts, list, note } = await read({ note: '\nVue mer\nClair\n' })
    expect({ facts, list }).toEqual({ facts: [], list: false })
    // The lines one wrote, without the blank ones around them.
    expect(note?.textContent).toBe('Vue mer\nClair')
    expect(note).toHaveClass('whitespace-pre-line')
  })

  it('sends only what differs from what the server has', async () => {
    const state = server({ note: 'vu', visit_at: VISIT_AT, offer_amount: 200_000 })
    renderPage(<Followed />)
    await open(/^Modifier le suivi/)
    const retype = (field: HTMLElement, typed: string, back: string) => {
      fireEvent.change(field, { target: { value: typed } })
      fireEvent.change(field, { target: { value: back } })
      fireEvent.blur(field)
    }
    retype(noteField(), 'vu !', 'vu')
    retype(visitInput(), '2027-01-10T14:30', VISIT)
    retype(screen.getByLabelText('Offre (€)'), '1', '200 000')
    fireEvent.change(noteField(), { target: { value: 'revu' } })
    fireEvent.blur(noteField())
    expect(await screen.findByText('Enregistré')).toBeInTheDocument()
    expect(state.patches).toEqual([{ note: 'revu' }])
  })

  it('keeps what is typed while a save is on its way, and saves it next', async () => {
    const state = server()
    const release = hold(state)
    renderPage(<Followed />)
    await open(/^Ajouter un suivi/)
    fireEvent.change(noteField(), { target: { value: 'Vue' } })
    fireEvent.change(screen.getByLabelText('Offre (€)'), { target: { value: '230 000' } })
    fireEvent.blur(noteField())
    fireEvent.change(noteField(), { target: { value: 'Vue mer' } })
    release()
    await waitFor(() => expect(screen.getByLabelText('Offre (€)')).toHaveValue('230000'))
    expect(noteField()).toHaveValue('Vue mer')
    fireEvent.blur(noteField())
    expect(await screen.findByText('Enregistré')).toBeInTheDocument()
    expect(state.patches).toEqual([{ note: 'Vue', offer_amount: 230_000 }, { note: 'Vue mer' }])
  })

  it('takes a date with a part missing for a mistake, not for an emptied field', async () => {
    const state = server({ visit_at: VISIT_AT })
    renderPage(<Followed />)
    await open(/^Modifier le suivi/)
    halfTyped(true)
    fireEvent.change(visitInput(), { target: { value: '' } })
    fireEvent.blur(visitInput())
    expect(visitInput()).toHaveAccessibleDescription(/^Date et heure complètes/)
    // Any text written in the field would wipe the parts already typed.
    expect(visitInput()).toHaveAttribute('value', '')
    halfTyped(false)
    fireEvent.change(visitInput(), { target: { value: '2027-02-01T09:00' } })
    fireEvent.blur(visitInput())
    expect(await screen.findByText('Enregistré')).toBeInTheDocument()
    const at = new Date('2027-02-01T09:00').getTime() / 1000
    expect(state.patches).toEqual([{ visit_at: at }])
  })

  it('says so too when the date begun was empty: the browser tells of no change', async () => {
    server()
    renderPage(<Followed />)
    await open(/^Ajouter un suivi/)
    halfTyped(true)
    fireEvent.blur(visitInput())
    expect(visitInput()).toHaveAccessibleDescription(/^Date et heure complètes/)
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

  it('has its label, unless the table around it says it', async () => {
    server()
    const favorite = makeFavorite('a1')
    const { unmount } = renderPage(<StageSelect favorite={favorite} name="T3" />)
    expect(screen.getByText('Étape')).toBeInTheDocument()
    unmount()
    renderPage(<StageSelect favorite={favorite} name="T3" bare />)
    expect(screen.queryByText('Étape')).not.toBeInTheDocument()
    expect(screen.getByRole('combobox', { name: 'Étape : T3' })).toBeInTheDocument()
  })

  it('saves at once a choice made without the keyboard, as on a phone', async () => {
    // The favourites are not loaded here: the save stands without their list.
    const state = server()
    renderPage(<StageSelect favorite={makeFavorite('a1')} name="T3" />)
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'visit' } })
    expect(await screen.findByText('Étape enregistrée')).toBeInTheDocument()
    expect(state.patches).toEqual([{ stage: 'visit' }])
  })

  it.each([
    ['Space', (el: Element) => fireEvent.keyDown(el, { key: ' ' })],
    ['Enter', (el: Element) => fireEvent.keyDown(el, { key: 'Enter' })],
    [
      'Alt and an arrow',
      (el: Element) => fireEvent.keyDown(el, { key: 'ArrowDown', altKey: true }),
    ],
    ['the pointer', (el: Element) => fireEvent.pointerDown(el)],
  ])(
    'saves at once a choice in the list opened by %s, even after an arrow',
    async (_by, openList) => {
      const state = server()
      renderPage(<Followed />)
      const stage = await screen.findByRole('combobox')
      fireEvent.keyDown(stage, { key: 'ArrowDown' })
      openList(stage)
      fireEvent.change(stage, { target: { value: 'offer' } })
      expect(await screen.findByText('Étape enregistrée')).toBeInTheDocument()
      expect(state.patches).toEqual([{ stage: 'offer' }])
    },
  )

  it('sends nothing when the field is left as it was, nor twice the same choice', async () => {
    const state = server()
    const release = hold(state)
    renderPage(<Followed />)
    const stage = await screen.findByRole('combobox')
    fireEvent.blur(stage)
    fireEvent.change(stage, { target: { value: 'offer' } })
    await waitFor(() => expect(state.patches).not.toEqual([]))
    fireEvent.blur(stage)
    release()
    expect(await screen.findByText('Étape enregistrée')).toBeInTheDocument()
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

import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { holdReplies, makeDocument, renderPage, sent, stubApi } from '../../test/utils'
import { DocumentsPage } from './DocumentsPage'
import { formatSize, memorySummary, readability } from './format'

afterEach(() => vi.restoreAllMocks())

describe('DocumentsPage', () => {
  it('lists documents with what the assistant can read, and deletes one', async () => {
    let docs = [
      makeDocument('compromis', { pages: 12, size: 2_400_000 }),
      makeDocument('scan', { chars: 0 }),
      makeDocument('secret', { error: 'PDF protégé par un mot de passe' }),
    ]
    const spy = stubApi({
      'GET /api/v1/documents': () => ({ body: docs }),
      'DELETE /api/v1/documents/*': () => {
        docs = docs.slice(1)
        return { status: 204 }
      },
    })
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    renderPage(<DocumentsPage />)
    const list = await screen.findByRole('list', { name: 'Autres' })
    expect(within(list).getByText(/12 pages · 2,3 Mo/)).toBeInTheDocument()
    expect(within(list).getByText(/Aucun texte lisible/)).toBeInTheDocument()
    expect(within(list).getByText(/mot de passe/)).toBeInTheDocument()
    // Only a readable document offers « Analyser ».
    expect(screen.getAllByRole('link', { name: /^Analyser/ })).toHaveLength(1)
    expect(
      screen.getByRole('link', { name: 'Analyser compromis.pdf avec l’assistant' }),
    ).toHaveAttribute('href', `/chat?document=${'compromis'.padEnd(32, '0')}`)
    expect(screen.getByRole('link', { name: 'Télécharger scan.pdf' })).toHaveAttribute(
      'href',
      `/api/v1/documents/${'scan'.padEnd(32, '0')}/file`,
    )
    await userEvent.click(screen.getByRole('button', { name: 'Supprimer compromis.pdf' }))
    await waitFor(() => expect(screen.queryByText('compromis.pdf')).not.toBeInTheDocument())
    expect(sent(spy)).toContain(`DELETE /api/v1/documents/${'compromis'.padEnd(32, '0')}`)
  })

  it('uploads a PDF and says what came out of it, or why not', async () => {
    let docs: unknown[] = []
    let calls = 0
    stubApi({
      'GET /api/v1/documents': () => ({ body: docs }),
      'POST /api/v1/documents': async (_u, req) => {
        expect(req.headers.get('X-CSRF-Token')).not.toBeNull()
        const form = await req.formData()
        expect((form.get('file') as File).name).toBe(calls === 0 ? 'compromis.pdf' : 'image.png')
        // Kept in memory unless the box is unticked.
        expect(form.get('memory')).toBe(calls === 0 ? 'true' : 'false')
        // A document of the page, never one that stays in a conversation.
        expect(form.get('chat_only')).toBeNull()
        calls += 1
        if (calls > 1) return { status: 400, body: { detail: 'ce fichier n’est pas un PDF' } }
        const doc = makeDocument('compromis', { pages: 3 })
        docs = [doc]
        return { status: 201, body: doc }
      },
    })
    renderPage(<DocumentsPage />)
    expect(await screen.findByText(/aucun document/)).toBeInTheDocument()
    const input = screen.getByLabelText('Choisir un PDF')
    await userEvent.upload(
      input,
      new File(['%PDF-1.4'], 'compromis.pdf', { type: 'application/pdf' }),
    )
    expect(await screen.findByRole('status')).toHaveTextContent('compromis.pdf : 3 pages.')
    expect(await screen.findByRole('list', { name: 'Autres' })).toBeInTheDocument()
    await userEvent.click(
      screen.getByRole('checkbox', { name: 'Garder en mémoire pour toutes les conversations' }),
    )
    await userEvent.upload(input, new File(['x'], 'image.png', { type: 'image/png' }), {
      applyAccept: false,
    })
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'image.png : ce fichier n’est pas un PDF',
    )
  })

  it('takes a PDF dropped on the page, and says where to drop it', async () => {
    const spy = stubApi({
      'POST /api/v1/documents': () => ({ status: 201, body: makeDocument('dpe', { pages: 3 }) }),
    })
    renderPage(<DocumentsPage />)
    const zone = screen.getByText('ou déposez-le ici · 10 Mo au plus').parentElement!
    expect(zone).toHaveClass('border-line')
    // Refusing the browser's own answer is what lets the page take the file.
    expect(fireEvent.dragOver(zone)).toBe(false)
    expect(zone).toHaveClass('border-accent')
    expect(zone).not.toHaveClass('border-line')
    fireEvent.dragLeave(zone)
    expect(zone).toHaveClass('border-line')
    const files = [new File(['%PDF-1.4'], 'dpe.pdf', { type: 'application/pdf' })]
    fireEvent.drop(zone, { dataTransfer: { files } })
    expect(await screen.findByRole('status')).toHaveTextContent('dpe.pdf : 3 pages.')
    expect(sent(spy)).toContain('POST /api/v1/documents')
  })

  it('opens the choice of files from its button', async () => {
    stubApi()
    renderPage(<DocumentsPage />)
    const opened = vi.fn()
    screen.getByLabelText('Choisir un PDF').addEventListener('click', opened)
    await userEvent.click(screen.getByRole('button', { name: 'Envoyer un PDF' }))
    expect(opened).toHaveBeenCalledOnce()
  })

  it('refuses a file over 10 Mo before sending it', async () => {
    const spy = stubApi()
    renderPage(<DocumentsPage />)
    const big = new File(['x'], 'gros.pdf', { type: 'application/pdf' })
    Object.defineProperty(big, 'size', { value: 11 * 1024 * 1024 })
    await userEvent.upload(screen.getByLabelText('Choisir un PDF'), big)
    expect(await screen.findByRole('alert')).toHaveTextContent('trop gros')
    expect(sent(spy)).not.toContain('POST /api/v1/documents')
  })

  it('sorts documents by category, keeps them in memory, and takes a note', async () => {
    let docs = [
      makeDocument('paie', { category: 'revenus', memory: true, pages: 2 }),
      makeDocument('pret', { category: 'financement', note: 'offre de la banque' }),
      makeDocument('scan', { chars: 0 }),
    ]
    const patches: unknown[] = []
    const spy = stubApi({
      'GET /api/v1/documents': () => ({ body: docs }),
      'PATCH /api/v1/documents/*': async (url, req) => {
        const patch = (await req.json()) as Record<string, unknown>
        patches.push(patch)
        const id = url.pathname.split('/').pop()
        docs = docs.map((d) => (d.id === id ? { ...d, ...patch } : d))
        return { body: docs.find((d) => d.id === id) }
      },
    })
    renderPage(<DocumentsPage />)
    expect(await screen.findByRole('heading', { name: /Revenus/ })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: /Financement/ })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: /Bien immobilier/ })).not.toBeInTheDocument()
    expect(screen.getByText(/1 document en mémoire · 2 pages/)).toBeInTheDocument()
    expect(screen.getByText('offre de la banque')).toBeInTheDocument()

    const keep = screen.getByRole('switch', { name: /^En mémoire ?: pret\.pdf$/ })
    expect(keep).not.toBeChecked()
    expect(screen.getByRole('switch', { name: /^En mémoire ?: paie\.pdf$/ })).toBeChecked()
    // Nothing readable: nothing to remember.
    expect(screen.getByRole('switch', { name: /^En mémoire ?: scan\.pdf$/ })).toBeDisabled()
    await userEvent.click(keep)
    await waitFor(() =>
      expect(screen.getByRole('switch', { name: /^En mémoire ?: pret\.pdf$/ })).toBeChecked(),
    )
    expect(screen.getByText(/2 documents en mémoire/)).toBeInTheDocument()

    await userEvent.selectOptions(screen.getByLabelText('Catégorie de pret.pdf'), 'bien')
    expect(await screen.findByRole('heading', { name: /Bien immobilier/ })).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Écrire une note sur paie.pdf' }))
    await userEvent.type(screen.getByLabelText('Note sur paie.pdf'), 'mars, Julie{Enter}')
    expect(await screen.findByText('mars, Julie')).toBeInTheDocument()
    // Escape leaves the note as it was.
    await userEvent.click(screen.getByRole('button', { name: 'Écrire une note sur pret.pdf' }))
    await userEvent.type(screen.getByLabelText('Note sur pret.pdf'), ' modifiée{Escape}')
    expect(screen.getByText('offre de la banque')).toBeInTheDocument()

    expect(patches).toEqual([{ memory: true }, { category: 'bien' }, { note: 'mars, Julie' }])
    expect(sent(spy)).toContain(`PATCH /api/v1/documents/${'pret'.padEnd(32, '0')}`)
  })

  it('draws placeholder rows while the list loads, not the empty sentence', async () => {
    const hold = holdReplies()
    stubApi({ 'GET /api/v1/documents': hold.reply([makeDocument('paie')]) })
    renderPage(<DocumentsPage />)
    expect(screen.getByRole('status', { name: 'Chargement des documents…' })).toHaveAttribute(
      'aria-busy',
      'true',
    )
    expect(screen.queryByText(/aucun document/)).not.toBeInTheDocument()

    hold.release()
    expect(await screen.findByRole('list', { name: 'Autres' })).toBeInTheDocument()
    expect(
      screen.queryByRole('status', { name: 'Chargement des documents…' }),
    ).not.toBeInTheDocument()
  })

  it('formats sizes and states', () => {
    expect([formatSize(900), formatSize(2048), formatSize(5 * 1024 * 1024)]).toEqual([
      '900 o',
      '2 Ko',
      '5 Mo',
    ])
    expect(readability(makeDocument('a', { pages: 1, truncated: true })).text).toBe(
      '1 page, texte tronqué',
    )
    expect(memorySummary([makeDocument('a')])).toBe('Aucun document en mémoire pour l’instant.')
    // An image has no text: the assistant sees it, as an image.
    const image = makeDocument('capture', { media_type: 'image/png', chars: 0, pages: 0 })
    expect(readability(image)).toEqual({ ok: true, text: 'Image' })
  })

  it('lists a pasted image, which never goes into memory', async () => {
    stubApi({
      'GET /api/v1/documents': () => ({
        body: [
          makeDocument('capture', { name: 'capture.png', media_type: 'image/png', chars: 0 }),
          makeDocument('paie'),
        ],
      }),
    })
    renderPage(<DocumentsPage />)
    const keep = await screen.findByRole('switch', { name: /^En mémoire ?: capture\.png$/ })
    expect(keep).toBeDisabled()
    expect(keep).toHaveAttribute(
      'title',
      'Une image ne se met pas en mémoire : seuls les PDF y vont',
    )
    expect(screen.getByText(/^Image ·/)).toBeInTheDocument()
    const pdf = screen.getByRole('switch', { name: /^En mémoire ?: paie\.pdf$/ })
    expect(pdf).toBeEnabled()
    expect(pdf.getAttribute('title')).toMatch(/^En mémoire : /)
  })

  it('shows the profile the assistant reads, and saves it', async () => {
    // Noon UTC: the same day in every time zone the tests may run in.
    let profile = { text: 'Salaire net : 2 650 €', updated_at: 1_765_972_800 }
    const puts: unknown[] = []
    stubApi({
      'GET /api/v1/me/profile': () => ({ body: profile }),
      'PUT /api/v1/me/profile': async (_u, req) => {
        const body = (await req.json()) as { text: string }
        puts.push(body)
        profile = { text: body.text.trim(), updated_at: 1_766_100_000 }
        return { body: profile }
      },
    })
    renderPage(<DocumentsPage />)
    const box = await screen.findByRole('textbox', { name: 'Votre profil' })
    await waitFor(() => expect(box).toHaveValue('Salaire net : 2 650 €'))
    expect(box).toHaveAttribute('maxLength', '4000')
    expect(box).toHaveAttribute(
      'placeholder',
      'Ex.\nSalaire net : 2 650 €/mois, CDI depuis 2019\nConjoint : 2 100 €/mois\n' +
        'Apport : 40 000 €\nCrédits en cours : auto, 250 €/mois jusqu’en 2027\n' +
        'Projet : T3 à Bordeaux, résidence principale',
    )
    expect(screen.getByText('Enregistré le 17 déc. 2025')).toBeInTheDocument()
    const save = screen.getByRole('button', { name: 'Enregistrer' })
    expect(save).toBeDisabled() // nothing changed yet
    await userEvent.type(box, '\nApport : 40 000 €')
    expect(screen.getByText(/^Modifications non enregistrées · 39 \/ 4000$/)).toBeInTheDocument()
    // « Annuler » goes back to what is stored.
    await userEvent.click(screen.getByRole('button', { name: 'Annuler' }))
    expect(box).toHaveValue('Salaire net : 2 650 €')
    await userEvent.type(box, '\nApport : 40 000 €  ')
    await userEvent.click(save)
    await waitFor(() => expect(save).toBeDisabled())
    expect(puts).toEqual([{ text: 'Salaire net : 2 650 €\nApport : 40 000 €  ' }])
    expect(box).toHaveValue('Salaire net : 2 650 €\nApport : 40 000 €')
  })

  it('saves nothing that did not change, and says nothing of a profile never saved', async () => {
    const spy = stubApi({
      'GET /api/v1/me/profile': () => ({ body: { text: 'Apport : 40 000 €', updated_at: null } }),
    })
    renderPage(<DocumentsPage />)
    const box = await screen.findByRole('textbox', { name: 'Votre profil' })
    await waitFor(() => expect(box).toHaveValue('Apport : 40 000 €'))
    const status = box.closest('form')!.querySelector('[aria-live]')!
    expect(status).toHaveTextContent(/^$/)
    const save = screen.getByRole('button', { name: 'Enregistrer' })
    // Spaces at the end, or a letter typed then erased: nothing to save.
    await userEvent.type(box, '  ')
    expect(save).toBeDisabled()
    expect(status).toHaveTextContent(/^$/)
    await userEvent.type(box, 'x{Backspace}')
    expect(save).toBeDisabled()
    // Enter in a form, or any other submit, sends nothing either, and leaves the page.
    expect(fireEvent.submit(box.closest('form')!)).toBe(false)
    await new Promise((resolve) => setTimeout(resolve, 50)) // a save would be on its way
    expect(sent(spy)).not.toContain('PUT /api/v1/me/profile')
  })

  it('shows an empty profile while it loads, and says when it is saving', async () => {
    const load = holdReplies()
    const saving = holdReplies()
    stubApi({
      'GET /api/v1/me/profile': load.reply({ text: 'Apport : 40 000 €', updated_at: null }),
      'PUT /api/v1/me/profile': saving.reply({ text: 'Apport : 50 000 €', updated_at: 2 }),
    })
    renderPage(<DocumentsPage />)
    const box = await screen.findByRole('textbox', { name: 'Votre profil' })
    expect(box).toHaveValue('')
    expect(box).toBeDisabled()
    load.release()
    await waitFor(() => expect(box).toHaveValue('Apport : 40 000 €'))
    await userEvent.clear(box)
    await userEvent.type(box, 'Apport : 50 000 €')
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    expect(await screen.findByRole('button', { name: 'Enregistrement…' })).toBeDisabled()
    saving.release()
    expect(await screen.findByRole('button', { name: 'Enregistrer' })).toBeDisabled()
  })

  it('says when the profile cannot be loaded or saved', async () => {
    stubApi({
      'PUT /api/v1/me/profile': () => ({ status: 422, body: { detail: 'trop long' } }),
    })
    renderPage(<DocumentsPage />)
    const box = await screen.findByRole('textbox', { name: 'Votre profil' })
    await waitFor(() => expect(box).toBeEnabled())
    await userEvent.type(box, 'x')
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    expect(await screen.findByText(/^Non enregistré : /)).toBeInTheDocument()
    expect(box).toHaveValue('x') // what was typed is not lost
  })

  it('says when the profile does not load', async () => {
    stubApi({ 'GET /api/v1/me/profile': () => ({ status: 500, body: { detail: 'panne' } }) })
    renderPage(<DocumentsPage />)
    expect(await screen.findByText('Le profil ne se charge pas.')).toBeInTheDocument()
    expect(screen.getByRole('textbox', { name: 'Votre profil' })).toBeDisabled()
  })
})

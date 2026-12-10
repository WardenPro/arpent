import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { Recognition } from '../../lib/speech'
import { SearchBox } from './SearchBox'

class FakeRecognition implements Partial<Recognition> {
  static last: FakeRecognition
  onresult: Recognition['onresult'] = null
  onerror: Recognition['onerror'] = null
  onend: Recognition['onend'] = null
  start = vi.fn()
  stop = vi.fn(() => this.onend?.())
  constructor() {
    FakeRecognition.last = this
  }
}

describe('SearchBox', () => {
  it('hides the mic where the browser cannot dictate', () => {
    render(<SearchBox onSearch={vi.fn()} />)
    expect(screen.queryByRole('button', { name: 'Dicter la recherche' })).not.toBeInTheDocument()
  })

  it('searches a settled dictation, and reports a refused mic', async () => {
    vi.stubGlobal('SpeechRecognition', FakeRecognition)
    const onSearch = vi.fn()
    render(<SearchBox onSearch={onSearch} />)
    await userEvent.click(screen.getByRole('button', { name: 'Dicter la recherche' }))
    const rec = FakeRecognition.last
    rec.onresult?.({
      resultIndex: 0,
      results: [{ 0: { transcript: 'maison avec jardin' }, isFinal: true }],
    })
    await vi.waitFor(() => expect(onSearch).toHaveBeenCalledWith('maison avec jardin'))
    await userEvent.click(screen.getByRole('button', { name: 'Arrêter la dictée' }))
    expect(rec.stop).toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: 'Dicter la recherche' }))
    FakeRecognition.last.onerror?.({ error: 'not-allowed' })
    expect(await screen.findByRole('alert')).toHaveTextContent('Micro refusé')
    FakeRecognition.last.onerror?.({ error: 'network' })
    expect(await screen.findByRole('alert')).toHaveTextContent('Micro indisponible')
  })

  it('ignores an empty query', async () => {
    const onSearch = vi.fn()
    render(<SearchBox onSearch={onSearch} />)
    await userEvent.type(screen.getByRole('searchbox'), '   {Enter}')
    expect(onSearch).not.toHaveBeenCalled()
  })

  // Régression : la saisie, l'attente et la dictée.
  it('sends the trimmed text and empties the box once the search is done', async () => {
    let done: () => void = () => {}
    const onSearch = vi.fn(
      () =>
        new Promise<void>((resolve) => {
          done = resolve
        }),
    )
    render(<SearchBox onSearch={onSearch} />)
    const box = screen.getByRole('searchbox')
    await userEvent.type(box, '  maison à Rennes  {Enter}')
    expect(onSearch).toHaveBeenCalledWith('maison à Rennes')
    // Le texte reste affiché tant que la recherche n'a pas répondu…
    expect(box).toHaveValue('  maison à Rennes  ')
    done()
    // … puis la boîte se vide pour la phrase suivante.
    await vi.waitFor(() => expect(box).toHaveValue(''))
  })

  it('a synchronous handler empties the box too', async () => {
    const onSearch = vi.fn()
    render(<SearchBox onSearch={onSearch} />)
    await userEvent.type(screen.getByRole('searchbox'), 'piscine{Enter}')
    expect(onSearch).toHaveBeenCalledTimes(1)
    await vi.waitFor(() => expect(screen.getByRole('searchbox')).toHaveValue(''))
  })

  it('is a labelled search form capped at 300 characters', () => {
    render(<SearchBox onSearch={vi.fn()} placeholder="Où ?" />)
    expect(screen.getByRole('search')).toBeInTheDocument()
    const box = screen.getByRole('searchbox', { name: 'Rechercher des annonces' })
    expect(box).toHaveAttribute('maxlength', '300')
    expect(box).toHaveAttribute('placeholder', 'Où ?')
  })

  it('an interim dictation fills the box without searching', async () => {
    vi.stubGlobal('SpeechRecognition', FakeRecognition)
    const onSearch = vi.fn()
    render(<SearchBox onSearch={onSearch} />)
    await userEvent.click(screen.getByRole('button', { name: 'Dicter la recherche' }))
    expect(FakeRecognition.last.start).toHaveBeenCalled()
    FakeRecognition.last.onresult?.({
      resultIndex: 0,
      results: [{ 0: { transcript: 'appartement ' }, isFinal: false }],
    })
    await vi.waitFor(() => expect(screen.getByRole('searchbox')).toHaveValue('appartement'))
    expect(onSearch).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Arrêter la dictée' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    // La fin de la dictée rend le bouton, sans rechercher.
    FakeRecognition.last.onend?.()
    expect(await screen.findByRole('button', { name: 'Dicter la recherche' })).toHaveAttribute(
      'aria-pressed',
      'false',
    )
    expect(onSearch).not.toHaveBeenCalled()
  })

  it('uses the prefixed webkit constructor too', () => {
    vi.stubGlobal('webkitSpeechRecognition', FakeRecognition)
    render(<SearchBox onSearch={vi.fn()} />)
    expect(screen.getByRole('button', { name: 'Dicter la recherche' })).toBeInTheDocument()
  })
})

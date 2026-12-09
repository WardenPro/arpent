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
})

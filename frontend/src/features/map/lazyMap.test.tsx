import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Suspense } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { lazyMap } from './lazyMap'
import { MapNotLoaded } from './MapPlaceholder'

type Props = { name: string; onUnavailable?: () => void }

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

describe('lazyMap', () => {
  it('gives the map once its code arrives, and leaves the page alone', async () => {
    const Map = lazyMap<Props>(
      async () => ({ default: ({ name }: Props) => <p>carte de {name}</p> }),
      MapNotLoaded,
    )
    const stopped = vi.fn()
    render(
      <Suspense fallback={null}>
        <Map name="Nancy" onUnavailable={stopped} />
      </Suspense>,
    )
    expect(await screen.findByText('carte de Nancy')).toBeInTheDocument()
    expect(stopped).not.toHaveBeenCalled()
  })

  it('says the map could not load, tells the page, and offers a reload', async () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
    const error = new Error('Unable to preload CSS for /assets/maplibre.css')
    const Map = lazyMap<Props>(() => Promise.reject(error), MapNotLoaded)
    const stopped = vi.fn()
    render(
      <Suspense fallback={null}>
        <Map name="Nancy" onUnavailable={stopped} />
      </Suspense>,
    )
    expect(await screen.findByRole('status')).toHaveTextContent('La carte n’a pas pu se charger.')
    expect(stopped).toHaveBeenCalledTimes(1)
    expect(warn).toHaveBeenCalledWith('La carte ne se charge pas :', error)

    // Never on its own: a file gone for good would reload for ever.
    const reload = vi.fn()
    vi.stubGlobal('location', { reload })
    expect(reload).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: 'Recharger la page' }))
    expect(reload).toHaveBeenCalledTimes(1)
  })

  it('tells the callback the page holds now, not only the first one', async () => {
    vi.spyOn(console, 'warn').mockImplementation(() => {})
    const Map = lazyMap<Props>(() => Promise.reject(new Error('gone')), MapNotLoaded)
    const page = (stopped: () => void) => (
      <Suspense fallback={null}>
        <Map name="Nancy" onUnavailable={stopped} />
      </Suspense>
    )
    const first = vi.fn()
    const next = vi.fn()
    const view = render(page(first))
    await screen.findByRole('status')
    view.rerender(page(next))
    expect(first).toHaveBeenCalledTimes(1)
    expect(next).toHaveBeenCalledTimes(1)
  })

  it('stands in for a map whose page has nothing to be told', async () => {
    vi.spyOn(console, 'warn').mockImplementation(() => {})
    const Map = lazyMap<Props>(() => Promise.reject(new Error('gone')), MapNotLoaded)
    render(
      <Suspense fallback={null}>
        <Map name="Nancy" />
      </Suspense>,
    )
    expect(await screen.findByRole('status')).toHaveTextContent('La carte n’a pas pu se charger.')
  })
})

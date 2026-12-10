import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useStickToBottom } from './useStickToBottom'

/** A scroller 100 px tall whose content height the test sets. */
let height = 100
let resized: () => void = () => {}

class FakeResizeObserver {
  constructor(cb: () => void) {
    resized = cb
  }
  observe() {}
  disconnect() {}
}

function Box({ followKey, lines }: { followKey: string; lines: number }) {
  const { scroller, content, onScroll, atBottom, toBottom } = useStickToBottom(followKey)
  return (
    <div ref={scroller} onScroll={onScroll} data-testid="scroller">
      <div ref={content}>{'x'.repeat(lines)}</div>
      {!atBottom && (
        <button type="button" onClick={toBottom}>
          Aller en bas
        </button>
      )}
    </div>
  )
}

function scroller(): HTMLElement {
  const el = screen.getByTestId('scroller')
  Object.defineProperty(el, 'scrollHeight', { configurable: true, get: () => height })
  Object.defineProperty(el, 'clientHeight', { configurable: true, get: () => 100 })
  return el
}

/** The reader scrolls to `top`, as the wheel would. */
function scrollTo(el: HTMLElement, top: number) {
  el.scrollTop = top
  fireEvent.scroll(el)
}

beforeEach(() => {
  height = 100
  vi.stubGlobal('ResizeObserver', FakeResizeObserver)
})
afterEach(() => vi.unstubAllGlobals())

describe('useStickToBottom', () => {
  it('follows the answer as it grows, also between renders', () => {
    const { rerender } = render(<Box followKey="a" lines={1} />)
    const el = scroller()
    height = 500
    rerender(<Box followKey="a" lines={2} />)
    expect(el.scrollTop).toBe(500)
    // A photo loading: no render, the content's size changes.
    height = 900
    act(() => resized())
    expect(el.scrollTop).toBe(900)
  })

  it('lets go when the reader scrolls up, and offers to come back down', () => {
    const { rerender } = render(<Box followKey="a" lines={1} />)
    const el = scroller()
    height = 1000
    rerender(<Box followKey="a" lines={2} />)
    expect(el.scrollTop).toBe(1000)
    fireEvent.scroll(el)
    scrollTo(el, 400)
    height = 1500
    rerender(<Box followKey="a" lines={3} />)
    act(() => resized())
    expect(el.scrollTop).toBe(400)

    fireEvent.click(screen.getByRole('button', { name: 'Aller en bas' }))
    expect(el.scrollTop).toBe(1500)
    fireEvent.scroll(el)
    expect(screen.queryByRole('button', { name: 'Aller en bas' })).toBeNull()
    height = 1800
    act(() => resized())
    expect(el.scrollTop).toBe(1800)
  })

  it('follows again once a new message is sent', () => {
    const { rerender } = render(<Box followKey="a" lines={1} />)
    const el = scroller()
    height = 1000
    rerender(<Box followKey="a" lines={2} />)
    fireEvent.scroll(el)
    scrollTo(el, 200)
    height = 1200
    rerender(<Box followKey="b" lines={3} />)
    expect(el.scrollTop).toBe(1200)
  })
})

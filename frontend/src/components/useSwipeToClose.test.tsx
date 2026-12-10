import { fireEvent, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ME, renderPage, stubApi } from '../test/utils'
import { Sidebar } from './Sidebar'

function screenIs(phone: boolean) {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: phone && query === '(max-width: 767px)',
    media: query,
    addEventListener: () => {},
    removeEventListener: () => {},
  }))
}

function openDrawer() {
  stubApi()
  const onToggle = vi.fn()
  renderPage(<Sidebar me={ME} collapsed={false} onToggle={onToggle} />, { path: '/' })
  return { onToggle, rail: screen.getByRole('complementary', { name: 'Navigation principale' }) }
}

/** One finger from (x0, y0) to (x1, y1), in four moves, then lifted. */
function drag(el: HTMLElement, [x0, y0]: number[], [x1, y1]: number[], lift = true) {
  fireEvent.touchStart(el, { touches: [{ clientX: x0, clientY: y0 }] })
  for (let i = 1; i <= 4; i++) {
    const at = { clientX: x0! + ((x1! - x0!) * i) / 4, clientY: y0! + ((y1! - y0!) * i) / 4 }
    fireEvent.touchMove(el, { touches: [at] })
  }
  if (lift) fireEvent.touchEnd(el, { touches: [] })
}

describe('swiping the phone drawer', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('follows the finger to the left, then folds once let go far enough', () => {
    screenIs(true)
    const { onToggle, rail } = openDrawer()
    drag(rail, [200, 300], [100, 305], false)
    expect(rail.style.transform).toBe('translateX(-100px)')
    fireEvent.touchEnd(rail, { touches: [] })
    expect(onToggle).toHaveBeenCalledOnce()
    expect(rail.style.transform).toBe('')
  })

  it('springs back on a short drag', () => {
    screenIs(true)
    const { onToggle, rail } = openDrawer()
    drag(rail, [200, 300], [170, 300])
    expect(onToggle).not.toHaveBeenCalled()
    expect(rail.style.transform).toBe('')
  })

  it('never drags right of where it sits', () => {
    screenIs(true)
    const { rail } = openDrawer()
    drag(rail, [100, 300], [250, 300], false)
    expect(rail.style.transform).toBe('')
  })

  it('leaves a vertical drag to the list scrolling', () => {
    screenIs(true)
    const { onToggle, rail } = openDrawer()
    // Mostly down, with some drift to the left on the way.
    drag(rail, [200, 500], [120, 200])
    expect(onToggle).not.toHaveBeenCalled()
  })

  it('does nothing on a wide screen, where the rail is not a drawer', () => {
    screenIs(false)
    const { onToggle, rail } = openDrawer()
    drag(rail, [200, 300], [20, 300])
    expect(onToggle).not.toHaveBeenCalled()
  })
})

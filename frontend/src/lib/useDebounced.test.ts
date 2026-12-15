import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useDebounced } from './useDebounced'

describe('useDebounced', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  it('gives the first value at once, and the next only after the pause', () => {
    const hook = renderHook(({ v }) => useDebounced(v, 250), { initialProps: { v: 'a' } })
    expect(hook.result.current).toBe('a')
    hook.rerender({ v: 'b' })
    act(() => void vi.advanceTimersByTime(249))
    expect(hook.result.current).toBe('a')
    act(() => void vi.advanceTimersByTime(1))
    expect(hook.result.current).toBe('b')
  })

  it('skips the values typed on the way: only the last one comes out', () => {
    const seen: string[] = []
    const hook = renderHook(
      ({ v }) => {
        const late = useDebounced(v, 250)
        seen.push(late)
        return late
      },
      { initialProps: { v: 'a' } },
    )
    hook.rerender({ v: 'b' })
    act(() => void vi.advanceTimersByTime(200))
    hook.rerender({ v: 'c' })
    act(() => void vi.advanceTimersByTime(200))
    expect(hook.result.current).toBe('a')
    act(() => void vi.advanceTimersByTime(50))
    expect(hook.result.current).toBe('c')
    expect(seen).not.toContain('b')
  })

  it('follows a change of the pause itself', () => {
    const hook = renderHook(({ v, ms }) => useDebounced(v, ms), {
      initialProps: { v: 'a', ms: 1000 },
    })
    hook.rerender({ v: 'b', ms: 1000 })
    hook.rerender({ v: 'b', ms: 10 })
    act(() => void vi.advanceTimersByTime(10))
    expect(hook.result.current).toBe('b')
  })
})

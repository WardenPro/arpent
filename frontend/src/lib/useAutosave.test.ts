import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { AUTOSAVE_MS, useAutosave } from './useAutosave'

beforeEach(() => void vi.useFakeTimers())
afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
})

it('saves once typing pauses, with what the last render holds', () => {
  const first = vi.fn()
  const last = vi.fn()
  const { result, rerender } = renderHook(({ save }) => useAutosave(save), {
    initialProps: { save: first },
  })
  act(() => result.current.later())
  act(() => void vi.advanceTimersByTime(AUTOSAVE_MS - 1))
  act(() => result.current.later())
  rerender({ save: last })
  act(() => void vi.advanceTimersByTime(AUTOSAVE_MS - 1))
  expect(last).not.toHaveBeenCalled()
  act(() => void vi.advanceTimersByTime(1))
  expect(last).toHaveBeenCalledTimes(1)
  expect(first).not.toHaveBeenCalled()
})

it('gives what is typed after a flush its own pause', () => {
  const save = vi.fn()
  const { result } = renderHook(() => useAutosave(save))
  act(() => result.current.later())
  act(() => result.current.flush())
  act(() => void vi.advanceTimersByTime(AUTOSAVE_MS / 2))
  act(() => result.current.later())
  act(() => void vi.advanceTimersByTime(AUTOSAVE_MS - 1))
  expect(save).toHaveBeenCalledTimes(1)
  act(() => void vi.advanceTimersByTime(1))
  expect(save).toHaveBeenCalledTimes(2)
})

it('stops listening to the page once the form is gone', () => {
  const add = vi.spyOn(document, 'addEventListener')
  const remove = vi.spyOn(document, 'removeEventListener')
  const { unmount } = renderHook(() => useAutosave(vi.fn()))
  const onHide = add.mock.calls.find(([type]) => type === 'visibilitychange')![1]
  unmount()
  expect(remove).toHaveBeenCalledWith('visibilitychange', onHide)
})

it('saves at once what waits when the field is left, the page hidden or the form gone', () => {
  const save = vi.fn()
  const { result, unmount } = renderHook(() => useAutosave(save))
  act(() => result.current.flush())
  expect(save).not.toHaveBeenCalled()
  act(() => result.current.later())
  act(() => result.current.flush())
  expect(save).toHaveBeenCalledTimes(1)

  act(() => result.current.later())
  document.dispatchEvent(new Event('visibilitychange'))
  expect(save).toHaveBeenCalledTimes(1)
  vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden')
  document.dispatchEvent(new Event('visibilitychange'))
  expect(save).toHaveBeenCalledTimes(2)

  act(() => result.current.later())
  unmount()
  expect(save).toHaveBeenCalledTimes(3)
  vi.advanceTimersByTime(AUTOSAVE_MS)
  expect(save).toHaveBeenCalledTimes(3)
})

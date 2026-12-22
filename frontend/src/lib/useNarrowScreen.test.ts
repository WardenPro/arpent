import { renderHook } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { useNarrowScreen } from './useNarrowScreen'

it('stops listening to the window once its screen is gone', () => {
  const add = vi.spyOn(window, 'addEventListener')
  const remove = vi.spyOn(window, 'removeEventListener')
  const { unmount } = renderHook(() => useNarrowScreen())
  const listener = add.mock.calls.find(([type]) => type === 'resize')?.[1]
  expect(listener).toBeDefined()
  expect(remove).not.toHaveBeenCalledWith('resize', listener)
  unmount()
  expect(remove).toHaveBeenCalledWith('resize', listener)
})

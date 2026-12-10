import { describe, expect, it } from 'vitest'
import { pageItems } from './pagination'

describe('pageItems', () => {
  it('reads like the mockup: ‹ 1 2 … 7 ›', () => {
    expect(pageItems(1, 7)).toEqual([1, 2, 'gap', 7])
  })

  it('keeps the current page and its neighbours, first and last', () => {
    expect(pageItems(5, 10)).toEqual([1, 'gap', 4, 5, 6, 'gap', 10])
    expect(pageItems(10, 10)).toEqual([1, 'gap', 9, 10])
  })

  it('shows a lone hidden page rather than « … » for it', () => {
    expect(pageItems(4, 8)).toEqual([1, 2, 3, 4, 5, 'gap', 8])
    expect(pageItems(4, 7)).toEqual([1, 2, 3, 4, 5, 6, 7])
    expect(pageItems(3, 5)).toEqual([1, 2, 3, 4, 5])
  })

  it('has nothing to number for zero or one page', () => {
    expect(pageItems(1, 0)).toEqual([])
    expect(pageItems(1, 1)).toEqual([1])
    expect(pageItems(1, 2)).toEqual([1, 2])
  })
})

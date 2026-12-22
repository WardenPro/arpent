import { describe, expect, it } from 'vitest'
import { bestOf, comparable, compareUrl, readIds } from './comparison'
import { marketGap } from './format'

describe('the ads of a comparison, in its address', () => {
  it('reads each once, in order, and writes them back', () => {
    expect(readIds('b2,a1,,b2')).toEqual(['b2', 'a1'])
    expect(readIds(null)).toEqual([])
    expect(compareUrl(['a1', 'x/é'])).toBe('/favoris/comparer?biens=a1,x%2F%C3%A9')
  })

  it('takes sales and rentals, nothing else', () => {
    expect(comparable('for_sale')).toBe(true)
    expect(comparable('for_rent')).toBe(true)
    expect(comparable('car')).toBe(false)
  })
})

describe('bestOf', () => {
  it('marks the lowest or the highest, ties included', () => {
    expect(bestOf([3, 1, 1], 'low')).toEqual([false, true, true])
    expect(bestOf([3, 1, null], 'high')).toEqual([true, false, false])
  })

  it('marks nothing when there is nothing to tell apart', () => {
    expect(bestOf([2, 2], 'low')).toEqual([false, false])
    expect(bestOf([2, null], 'low')).toEqual([false, false])
    expect(bestOf([null, null], 'high')).toEqual([false, false])
  })
})

it('words a gap to the market, however small', () => {
  expect(marketGap(12.4)).toBe('12 % sous le marché')
  expect(marketGap(-3.6)).toBe('4 % au-dessus du marché')
  expect(marketGap(-0.4)).toBe('Au prix du marché')
  expect(marketGap(null)).toBeNull()
  expect(marketGap(undefined)).toBeNull()
})

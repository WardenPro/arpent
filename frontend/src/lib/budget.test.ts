import { describe, expect, it } from 'vitest'
import {
  DURATIONS,
  MAX_DOWN_PAYMENT,
  MAX_RATE,
  readBudget,
  validDownPayment,
  validRate,
  writeBudget,
} from './budget'

const NONE = { downPayment: null, years: null, ratePct: null }

describe('budget settings', () => {
  it('leaves everything to the server until something is stored', () => {
    expect(readBudget()).toEqual(NONE)
  })

  it('keeps what was written, under its own key', () => {
    writeBudget({ downPayment: 40000, years: 20, ratePct: 3.1 })
    expect(localStorage.getItem('arpent.budget')).toBe(
      '{"downPayment":40000,"years":20,"ratePct":3.1}',
    )
    expect(readBudget()).toEqual({ downPayment: 40000, years: 20, ratePct: 3.1 })
  })

  it('keeps a zero: no down payment and a free loan are settings', () => {
    writeBudget({ downPayment: 0, years: 10, ratePct: 0 })
    expect(readBudget()).toEqual({ downPayment: 0, years: 10, ratePct: 0 })
  })

  it('offers the durations the server has a rate for', () => {
    expect(DURATIONS).toEqual([10, 15, 20, 25])
    expect(MAX_DOWN_PAYMENT).toBe(1e9)
    expect(MAX_RATE).toBe(15)
  })

  it.each([
    ['not json', '{oops'],
    ['not an object', '42'],
    ['null', 'null'],
    ['a list', '[1]'],
    ['other types', '{"downPayment":"40000","years":"20","ratePct":true}'],
    ['out of range', '{"downPayment":-1,"years":30,"ratePct":15.5}'],
    ['too large', '{"downPayment":1000000001,"years":12,"ratePct":-0.1}'],
  ])('ignores a stored value that is %s', (_name, raw) => {
    localStorage.setItem('arpent.budget', raw)
    expect(readBudget()).toEqual(NONE)
  })

  it('keeps the valid settings beside an invalid one', () => {
    localStorage.setItem('arpent.budget', '{"downPayment":5000,"years":7,"ratePct":15}')
    expect(readBudget()).toEqual({ downPayment: 5000, years: null, ratePct: 15 })
    localStorage.setItem('arpent.budget', '{"downPayment":1000000000,"years":25,"ratePct":99}')
    expect(readBudget()).toEqual({ downPayment: 1e9, years: 25, ratePct: null })
  })

  it('survives a storage that refuses to read or write', () => {
    const blocked = {
      getItem: () => {
        throw new Error('blocked')
      },
      setItem: () => {
        throw new Error('full')
      },
    }
    expect(readBudget(blocked)).toEqual(NONE)
    expect(() => writeBudget(NONE, blocked)).not.toThrow()
  })

  it('reads and writes the storage it is given', () => {
    const kept = new Map<string, string>()
    const storage = {
      getItem: (k: string) => kept.get(k) ?? null,
      setItem: (k: string, v: string) => void kept.set(k, v),
    }
    writeBudget({ downPayment: 1, years: 15, ratePct: 2 }, storage)
    expect([...kept.keys()]).toEqual(['arpent.budget'])
    expect(readBudget(storage)).toEqual({ downPayment: 1, years: 15, ratePct: 2 })
    expect(localStorage.getItem('arpent.budget')).toBeNull()
  })

  it('says what is an amount and what is a rate', () => {
    expect([0, 1e9, 12.5].every(validDownPayment)).toBe(true)
    expect([-1, 1e9 + 1, NaN, '5', null].some(validDownPayment)).toBe(false)
    expect([0, 15, 3.45].every(validRate)).toBe(true)
    expect([-0.01, 15.01, NaN, '3', null].some(validRate)).toBe(false)
  })
})

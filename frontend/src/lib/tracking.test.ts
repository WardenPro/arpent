import { describe, expect, it } from 'vitest'
import { ApiError } from '../api/client'
import {
  formatVisit,
  hasTracking,
  readOffer,
  readVisit,
  refusal,
  STAGES,
  visitField,
} from './tracking'

const NOTHING = { note: '', visit_at: null, offer_amount: null }

it('a favourite goes through every stage the server knows, in the order of a purchase', () => {
  expect(STAGES).toEqual([
    ['to_review', 'À étudier'],
    ['to_contact', 'À contacter'],
    ['visit', 'Visite'],
    ['offer', 'Offre'],
    ['agreement', 'Compromis'],
    ['discarded', 'Écarté'],
  ])
})

describe('hasTracking', () => {
  it('is what removing the favourite would delete, and blanks are nothing', () => {
    expect(hasTracking(NOTHING)).toBe(false)
    expect(hasTracking({ ...NOTHING, note: ' \n' })).toBe(false)
    expect(hasTracking({ ...NOTHING, note: 'vu' })).toBe(true)
    expect(hasTracking({ ...NOTHING, visit_at: 0 })).toBe(true)
    expect(hasTracking({ ...NOTHING, offer_amount: 1 })).toBe(true)
  })
})

describe('a visit', () => {
  it('goes from the field to the server and back, on the reader’s clock', () => {
    const at = readVisit('2027-01-09T14:05')!
    expect(new Date(at * 1000).getHours()).toBe(14)
    expect(visitField(at)).toBe('2027-01-09T14:05')
    expect(formatVisit(at)).toMatch(/^sam\. 9 janv\. 2027.*14:05$/)
    expect(visitField(null)).toBe('')
  })

  it('tells an emptied field from a date still being typed', () => {
    expect(readVisit('')).toBeNull()
    expect(readVisit('half')).toBeUndefined()
    expect(readVisit('0202-01-09T14:05')).toBeUndefined()
    expect(readVisit('1999-12-31T23:59')).toBeUndefined()
    expect(readVisit('2000-01-01T00:00')).toBeTypeOf('number')
    expect(readVisit('2037-12-31T23:59')).toBeTypeOf('number')
    expect(readVisit('2038-01-01T00:00')).toBeUndefined()
  })
})

describe('readOffer', () => {
  it('takes an amount as one writes it, and refuses what is not one', () => {
    expect(readOffer('230 000 €')).toBe(230_000)
    expect(readOffer('230\u202f000')).toBe(230_000)
    expect(readOffer('1')).toBe(1)
    expect(readOffer(' € ')).toBeNull()
    for (const bad of ['0', '-5', '12,5', '1e5', 'cher', '1000000001'])
      expect(readOffer(bad), bad).toBeUndefined()
    expect(readOffer('1000000000')).toBe(1_000_000_000)
  })
})

it('says what the server answered, or that it did not', () => {
  expect(refusal(new ApiError(422, 'trop long'))).toBe('trop long')
  expect(refusal(new TypeError('Failed to fetch'))).toBe('le serveur ne répond pas')
})

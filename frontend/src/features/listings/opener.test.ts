import { describe, expect, it } from 'vitest'
import { listingIdOf } from './opener'

describe('listingIdOf', () => {
  it('reads the ad of an ad link', () => {
    expect(listingIdOf('/annonces/a1')).toBe('a1')
    expect(listingIdOf('/annonces/lbc%3A12')).toBe('lbc:12')
  })

  it('leaves every other link alone', () => {
    expect(listingIdOf('/annonces')).toBeNull()
    expect(listingIdOf('/annonces/')).toBeNull()
    expect(listingIdOf('/annonces?city=Nancy')).toBeNull()
    expect(listingIdOf('/annonces/a1/environs')).toBeNull()
    expect(listingIdOf('/annonces/a1?x=1')).toBeNull()
    expect(listingIdOf('/annonces/a1#photos')).toBeNull()
    expect(listingIdOf('/carte/annonces/a1')).toBeNull()
    expect(listingIdOf('https://www.leboncoin.fr/annonces/a1')).toBeNull()
    expect(listingIdOf('/annonces/%E0%A4%A')).toBeNull()
  })
})

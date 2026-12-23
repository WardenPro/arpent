import { expect, it } from 'vitest'
import { figure, hospital, rankOf } from './living'

it('writes a figure with one decimal, and a dash for none', () => {
  expect(figure(7.24)).toBe('7,2')
  expect(figure(0)).toBe('0')
  expect(figure(null)).toBe('—')
  expect(figure(undefined)).toBe('—')
})

it('writes a rank as it is said', () => {
  expect(rankOf(1, 39)).toBe('1er sur 39')
  expect(rankOf(2, 39)).toBe('2e sur 39')
  expect(rankOf(1120, 1203)).toMatch(/^1\s120e sur 1\s203$/)
  expect(rankOf(null, 39)).toBe('—')
  expect(rankOf(3, null)).toBe('—')
})

it('names a hospital and how far it is', () => {
  expect(hospital({ name: 'Hôpital Central', distance_km: 0.64 })).toBe('Hôpital Central · 0,6 km')
  expect(hospital({ name: null, distance_km: 12 })).toBe('12 km')
  expect(hospital(null)).toBe('non renseigné')
})

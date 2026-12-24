import { expect, it } from 'vitest'
import { ApiError, isRefusal } from './client'

it('takes a 4xx for a no, and a server that failed or a network out of reach for a maybe', () => {
  expect(isRefusal(new ApiError(404, 'introuvable'))).toBe(true)
  expect(isRefusal(new ApiError(499, ''))).toBe(true)
  expect(isRefusal(new ApiError(500, 'Erreur 500'))).toBe(false)
  expect(isRefusal(new TypeError('Failed to fetch'))).toBe(false)
})

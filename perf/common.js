// Shared by load.js and soak.js: one login in setup(), then the read paths a
// person hits most (search, map, query parsing). Run against e2e/server.py
// over the demo world, so the numbers compare night to night.
import http from 'k6/http'
import { check, group } from 'k6'

export const BASE = __ENV.ARPENT_BASE || 'http://127.0.0.1:8010'
const EMAIL = __ENV.ARPENT_EMAIL || 'demo@arpent.test'
const PASSWORD = __ENV.ARPENT_PASSWORD || 'demo password 2026'

// Logging in from every virtual user would trip the login rate limit (5 per
// quarter hour): one session, shared.
export function login() {
  const res = http.post(`${BASE}/api/v1/auth/login`, JSON.stringify({ email: EMAIL, password: PASSWORD }), {
    headers: { 'Content-Type': 'application/json' },
  })
  check(res, { 'login 200': (r) => r.status === 200 })
  const cookie = res.cookies.arpent_session
  if (!cookie || cookie.length === 0) throw new Error(`login failed: ${res.status}`)
  return { session: cookie[0].value }
}

const TOWNS = ['Nancy', 'La Ciotat', 'Boulogne-Billancourt']
const BOXES = ['6.10,48.65,6.26,48.73', '5.55,43.14,5.66,43.21', '2.20,48.81,2.32,48.86']

export function browse(data) {
  const params = { cookies: { arpent_session: data.session }, tags: {} }
  const i = Math.floor(Math.random() * TOWNS.length)
  group('search', () => {
    params.tags.name = 'listings'
    const r = http.get(`${BASE}/api/v1/listings?city=${encodeURIComponent(TOWNS[i])}&sort=discount`, params)
    check(r, { 'search 200': (x) => x.status === 200 })
  })
  group('map', () => {
    params.tags.name = 'communes'
    const r = http.get(`${BASE}/api/v1/map/communes?bbox=${BOXES[i]}`, params)
    check(r, { 'map 200': (x) => x.status === 200 })
  })
  group('parse', () => {
    params.tags.name = 'parse'
    const q = `appartement 3 pièces ${TOWNS[i]} moins de 300000`
    const r = http.get(`${BASE}/api/v1/listings/parse?text=${encodeURIComponent(q)}`, params)
    check(r, { 'parse 200': (x) => x.status === 200 })
  })
}

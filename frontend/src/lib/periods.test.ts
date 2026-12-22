import { describe, expect, it } from 'vitest'
import { byPeriod } from './periods'

const NOW = new Date(2026, 11, 22, 10, 0)
const at = (day: number, hour = 0, minute = 0, second = 0) => ({
  updated_at: new Date(2026, 11, day, hour, minute, second).getTime() / 1000,
})

describe('byPeriod', () => {
  it('cuts at local midnight, both sides of each limit', () => {
    const today = at(22)
    const lateYesterday = at(21, 23, 59, 59)
    const yesterday = at(21)
    const lateSunday = at(20, 23, 59, 59)
    const weekAgo = at(15)
    const older = at(14, 23, 59, 59)
    expect(byPeriod([today, lateYesterday, yesterday, lateSunday, weekAgo, older], NOW)).toEqual([
      { label: 'Aujourd’hui', items: [today] },
      { label: 'Hier', items: [lateYesterday, yesterday] },
      { label: '7 derniers jours', items: [lateSunday, weekAgo] },
      { label: 'Plus anciennes', items: [older] },
    ])
  })

  it('leaves out the empty periods', () => {
    expect(byPeriod([at(1)], NOW)).toEqual([{ label: 'Plus anciennes', items: [at(1)] }])
    expect(byPeriod([], NOW)).toEqual([])
  })
})
